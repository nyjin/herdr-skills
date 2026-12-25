"""Orchestrator waits with temporary worker records and synthetic herdr listings."""
import io
import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from skill_paths import SKILL_DIR

sys.path.insert(0, os.path.join(SKILL_DIR, "scripts"))
import tabs
import wait


class InboxTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, HERDR_SKILLS_DATA_HOME=tmp.name, HERDR_PANE_ID="w0:p1")
        env.start()
        self.addCleanup(env.stop)
        self.events = os.path.join(tabs.data_dir(), "events")
        os.makedirs(self.events)
        for name in ("a", "b"):
            tabs.record({"name": name, "agent": "claude", "hooks_live": True,
                         "started_at": int(time.time() * 1000) - 1000})

    def event(self, name, stamp, kind="done", **extra):
        path = os.path.join(self.events, f"{name}-{stamp}.json")
        with open(path, "w") as f:
            report = {"name": name, "agent": "claude", "kind": kind, "time": stamp, "session": "s1"}
            json.dump({**report, **extra}, f)
        return path

    def owned_wait(self, *, known=("a", "b")):
        agents = [{"name": name, "agent_status": "done"} for name in known]
        with (patch.object(wait.herdr_cli, "call", return_value=({"agents": agents}, None)),
              patch.object(wait, "worker_event", return_value=None)):
            return wait.poll(None, {}, 60000)

    def test_unread_questions_and_stops_collapse(self):
        tabs.update("a", orchestrator_pane="w0:p1", session="s1")
        paths = [self.event("a", f"20261212-010000-00000{i}", kind)
                 for i, kind in enumerate(("question", "stopped", "question"))]
        out = self.owned_wait()
        self.assertEqual((out["kind"], out["time"], out["replaces"]), ("question", "20261212-010000-000002", 2))
        self.assertTrue(all(os.path.isfile(os.path.join(self.events, "seen", os.path.basename(p))) for p in paths))
        self.assertIsNone(self.owned_wait())

    def test_unread_results_are_never_collapsed(self):
        tabs.update("a", orchestrator_pane="w0:p1", session="s1")
        for i, kind in enumerate(("done", "done", "stopped")):
            self.event("a", f"20261212-010000-00000{i}", kind)
        self.assertEqual([self.owned_wait()["kind"] for _ in range(3)], ["done", "done", "stopped"])

    def test_reused_name_routes_reports_to_original_pane(self):
        tabs.update("a", orchestrator_pane="B", session="s2")
        self.event("a", "01", orchestrator_pane="A")
        self.event("a", "02", session="s2", orchestrator_pane="B")
        for pane, session in (("B", "s2"), ("A", "s1")):
            with patch.dict(os.environ, HERDR_PANE_ID=pane):
                self.assertEqual(self.owned_wait()["session"], session)
                self.assertIsNone(self.owned_wait())

    def test_stop_only_codex_counts_the_current_report_without_a_marker(self):
        tabs.update("a", agent="codex", orchestrator_pane="w0:p1", hooks_live=None, session=None, started_at=10000)
        for stamp, mtime, current in (("01", 9.999, False), ("02", 10, True)):
            with self.subTest(stamp=stamp):
                path = self.event("a", stamp, agent="codex", session="stop-only")
                os.utime(path, (mtime, mtime))
                self.assertEqual(self.owned_wait()["kind"], "done")
                self.assertEqual(bool(tabs.get("a").get("reported")), current)
                agent = {"agent": {"agent_status": "done"}}
                with (patch.object(wait.herdr_cli, "call", return_value=(agent, None)),
                      patch.object(wait, "focused", return_value=False)):
                    notice = wait.worker_event("a", {}, 0)
                self.assertEqual(notice is None, current)
        self.assertIsNone(tabs.get("a")["session"])
        self.assertIsNone(tabs.get("a")["hooks_live"])
        self.assertTrue(tabs.take_marker("a", "stop-only"))

    def test_other_session_cannot_satisfy_the_current_turn(self):
        tabs.update("a", orchestrator_pane="w0:p1", session="current")
        self.event("a", "01", session="other")
        self.assertEqual(self.owned_wait()["kind"], "done")
        self.assertFalse(tabs.get("a").get("reported"))

    def test_sessions_under_one_name_keep_their_reports(self):
        tabs.update("a", orchestrator_pane="w0:p1", session="s2")
        old = self.event("a", "20261212-010000-000001", "question", session="s1")
        past = time.time() - 3600
        os.utime(old, (past, past))
        self.event("a", "20261212-010000-000002", "question", session="s2")
        first, second = self.owned_wait(), self.owned_wait()
        self.assertEqual([(e["session"], e["replaces"]) for e in (first, second)], [("s1", 0), ("s2", 0)])

    def test_unnamed_wait_also_claims_closed_workers_of_its_pane(self):
        tabs.update("a", orchestrator_pane="w0:p1", orchestrator_session="older")
        tabs.update("b", orchestrator_pane="w0:p2")
        tabs.record({"name": "legacy"})
        tabs.record({"name": "gone", "orchestrator_pane": "w0:p1"})
        other = [self.event(name, "20261212-010000-000001") for name in ("b", "legacy")]
        self.event("gone", "20261212-010000-000001")
        self.assertEqual(self.owned_wait(known=("a", "b"))["name"], "gone")
        self.event("a", "20261212-010000-000002")
        self.assertEqual(self.owned_wait(known=("a", "b", "legacy"))["name"], "a")
        self.assertIsNone(self.owned_wait(known=("a", "b", "legacy")))
        self.assertTrue(all(os.path.exists(path) for path in other))
        self.assertEqual(wait.take_event(["legacy"])["kind"], "done")

    def test_outside_start_cannot_be_claimed_by_a_later_owner(self):
        tabs.update("a", orchestrator_pane="w0:p1")
        self.event("a", "01", orchestrator_pane=None)
        self.assertIsNone(self.owned_wait())
        self.assertEqual(wait.take_event(["a"])["kind"], "done")

    def test_unnamed_wait_uses_the_same_quiet_rule_without_a_marker(self):
        tabs.update("a", orchestrator_pane="w0:p1", hooks_live=None)
        listed = {"agents": [{"name": "a"}]}
        active = {"agent": {"agent_status": "working"}}
        idle = {"agent": {"agent_status": "idle"}}
        replies = [(listed, None), (active, None), (listed, None), (idle, None), ({"pane": {"focused": False}}, None)]
        with patch.object(wait.herdr_cli, "call", side_effect=replies):
            state = {}
            self.assertIsNone(wait.poll(None, state, 0))
            self.assertEqual(wait.poll(None, state, 0),
                             {"name": "a", "kind": "stopped", "reason": "report hooks are not live"})

    def test_idle_trust_screen_does_not_start_the_quiet_timer(self):
        screen = os.path.join(os.path.dirname(__file__), "fixtures", "screens", "claude-add-dir-trust.txt")
        with open(screen) as f:
            trust = f.read()
        for worked in (False, True):
            with self.subTest(worked=worked):
                tabs.update("a", pane="w1:p1", start_dialog=False, session=None, hooks_live=None, quiet=False)
                state = {}
                agent = {"agent_status": "idle"}
                with (patch.object(wait.herdr_cli, "call", return_value=({"agent": agent}, None)),
                      patch.object(wait.herdr_cli, "pane_text", side_effect=[trust, "", trust, "Task complete"]) as read,
                      patch.object(wait, "focused", return_value=False),
                      patch.object(wait, "now_ms") as clock):
                    def poll(ms, status="idle"):
                        clock.return_value = ms
                        agent["agent_status"] = status
                        return wait.poll(["a"], state, 120000)

                    self.assertIsNone(poll(-120000))
                    tabs.update("a", start_dialog=True)
                    for ms in (0, 120000, 240000):
                        self.assertIsNone(poll(ms))
                    self.assertFalse(tabs.get("a").get("quiet"))
                    self.assertNotIn("since", state["a"])
                    self.assertTrue(tabs.take_marker("a", "trusted"))
                    if worked:
                        self.assertIsNone(poll(241000, "working"))
                    self.assertIsNone(poll(242000, "done"))
                    self.assertIsNone(poll(361999, "done"))
                    self.assertEqual(poll(362000, "done")["reason"], "no report")
                    self.assertIsNone(poll(362001, "done"))
                    self.assertEqual(read.call_count, 4)
                    self.assertFalse(tabs.get("a")["start_dialog"])

    def test_dialog_can_close_without_a_start_marker(self):
        tabs.update("a", start_dialog=True, pane="w1:p1", hooks_live=None)
        agent = {"agent": {"agent_status": "idle"}}
        with (patch.object(wait.herdr_cli, "call", return_value=(agent, None)),
              patch.object(wait.herdr_cli, "pane_text", return_value="Ready"),
              patch.object(wait, "focused", return_value=False)):
            self.assertEqual(wait.poll(["a"], {}, 0)["reason"], "report hooks are not live")

    def test_replacement_gets_its_whole_grace_in_an_unnamed_wait(self):
        listed = {"agents": [{"name": "a"}]}
        idle = {"agent": {"agent_status": "idle"}}
        for change in ({"started_at": 121000}, {"tab": "t2"}, {"started_at": 121000, "tab": "t2"}):
            with self.subTest(change=change):
                tabs.update("a", orchestrator_pane="w0:p1", tab="t1", started_at=1000, hooks_live=True,
                            session="old", quiet=False, reported=True)
                state = {}
                with (patch.object(wait.herdr_cli, "call", side_effect=[(listed, None), (idle, None)] * 5),
                      patch.object(wait, "focused", return_value=False),
                      patch.object(wait, "now_ms") as clock):
                    clock.return_value = 2000
                    self.assertIsNone(wait.poll(None, state, 120000))
                    clock.return_value = 122000
                    self.assertIsNone(wait.poll(None, state, 120000))
                    tabs.update("a", session=None, reported=False, hooks_live=None, **change)
                    self.assertIsNone(wait.poll(None, state, 120000))
                    self.assertTrue(tabs.take_marker("a", "new"))
                    clock.return_value = 241999
                    self.assertIsNone(wait.poll(None, state, 120000))
                    clock.return_value = 242000
                    self.assertEqual(wait.poll(None, state, 120000)["reason"], "no report")

    def test_work_counts_only_for_the_start_that_was_seen_working(self):
        for change in ({}, {"started_at": 2000}, {"tab": "t2"}):
            with self.subTest(change=change):
                tabs.update("a", tab="t1", started_at=1000, quiet=False, reported=True)
                working = {"agent": {"agent_status": "working"}}
                done = {"agent": {"agent_status": "done"}}
                with (patch.object(wait.herdr_cli, "call", side_effect=[(working, None), (done, None)]),
                      patch.object(wait, "focused", return_value=False)):
                    state = {}
                    self.assertIsNone(wait.poll(["a"], state, 0))
                    tabs.update("a", **change)
                    notice = wait.poll(["a"], state, 0)
                    if change:
                        self.assertIsNone(notice)
                    else:
                        self.assertEqual(notice["reason"], "no report")

    def test_gone_again_after_recovery(self):
        state = {}
        for _ in range(2):
            with patch.object(wait.herdr_cli, "call", return_value=(None, "agent_not_found")):
                events = [wait.poll(["a"], state, 60000) for _ in range(4)]
            self.assertEqual(events, [None, None, {"name": "a", "kind": "gone"}, None])
            with patch.object(wait.herdr_cli, "call", return_value=({"agent": {"agent_status": "working"}}, None)):
                self.assertIsNone(wait.poll(["a"], state, 60000))

    def test_worker_disappears_after_wait_starts(self):
        """A missing marker needs a running worker. Failed lookups must reach gone first.

        Start with a live session so the poll tracks the name even after the agent listing loses it.
        """
        tabs.update("a", orchestrator_pane="w0:p1")
        state = {}
        listed = {"agents": [{"name": "a"}]}
        active = {"agent": {"agent_status": "working"}}
        with patch.object(wait.herdr_cli, "call", side_effect=[(listed, None), (active, None)]):
            self.assertIsNone(wait.poll(None, state, 60000))
        tabs.update("a", hooks_live=False)
        # The list no longer includes a. Only its individual get replies count toward the threshold.
        with patch.object(wait.herdr_cli, "call", return_value=(None, "agent_not_found")):
            self.assertIsNone(wait.poll(None, state, 60000))
            self.assertIsNone(wait.poll(None, state, 60000))
            self.assertEqual(wait.poll(None, state, 60000)["kind"], "gone")

    def test_focused_stop_cannot_supersede_a_pending_question(self):
        """The user's focus suppresses a stop, while the question still needs a reply.

        Use the same agent and session so both files would normally collapse into one.
        The stop must be seen without taking the question with it, and must stay seen
        after focus returns to the orchestrator. Neither report supersedes the other.
        """
        tabs.update("a", orchestrator_pane="w0:p1", session="s1")
        self.event("a", "01", kind="question")
        self.event("a", "02", kind="stopped")
        with patch.object(wait, "focused", return_value=True):
            answer = self.owned_wait()
        self.assertEqual((answer["kind"], answer["replaces"]), ("question", 0))
        with patch.object(wait, "focused", return_value=False):
            self.assertIsNone(self.owned_wait())

    def test_focused_stop_is_consumed_without_waking(self):
        tabs.update("a", orchestrator_pane="w0:p1", session="s1")
        self.event("a", "01", kind="stopped")
        self.event("a", "02")
        with patch.object(wait, "focused", return_value=True):
            self.assertEqual(self.owned_wait()["kind"], "done")
        self.assertIsNone(self.owned_wait())

    def test_unnamed_cli_returns_a_report_from_an_idle_worker(self):
        tabs.update("a", orchestrator_pane="w0:p1", session="s1")
        self.event("a", "20261212-010000-000001")
        agents = {"agents": [{"name": "a", "agent_status": "idle"}]}
        with patch.object(wait.herdr_cli, "call", return_value=(agents, None)), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(wait.main(["--timeout-ms", "0"]), 0)
        self.assertEqual(json.loads(out.getvalue())["name"], "a")

    def test_named_wait_leaves_other_owned_reports_for_the_unnamed_wait(self):
        for name in ("a", "b"):
            tabs.update(name, orchestrator_pane="w0:p1", session="s1")
            self.event(name, "20261212-010000-000001")
        self.assertEqual(wait.take_event(["a"])["name"], "a")
        self.assertEqual(self.owned_wait()["name"], "b")


if __name__ == "__main__":
    unittest.main()
