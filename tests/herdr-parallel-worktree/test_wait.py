"""Tests for scripts/wait.py against fake_herdr.py, with a temporary DATA_DIR. Nothing reaches a real herdr.
Run from the repo root: python3 -m unittest discover -s tests/herdr-parallel-worktree -v
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from session_stores import Stores
from skill_paths import SKILL_DIR

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(SKILL_DIR, "scripts")
WAIT = os.path.join(SCRIPTS, "wait.py")
sys.path.insert(0, HERE)
sys.path.insert(0, SCRIPTS)
import fake_herdr
import metadata
import steps
import tabs
import wait


class WaitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.fake = os.path.join(self.tmp, "fake")
        os.makedirs(self.fake)
        self.path = os.path.join(self.fake, "state.json")
        self.panes = {"wf1:p1": {"tokens": {"hpw_live": "s1"}}}
        self.publish()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HERDR_", "FAKE_HERDR_", "CLAUDE_CONFIG_DIR", "CODEX_HOME"))}
        self.env = dict(env, FAKE_HERDR_PANE_STATUS="idle", HOME=self.tmp, HERDR_PANE_ID="w0:p1", HERDR_SKILLS_DATA_HOME=self.tmp, FAKE_HERDR_DIR=self.fake,
                        PATH=fake_herdr.install(os.path.join(self.tmp, "bin")) + os.pathsep + os.environ["PATH"])
        env_patch = patch.dict(os.environ, self.env, clear=True)
        env_patch.start()
        self.addCleanup(env_patch.stop)
        for name in ("a", "b"):
            tabs.record({"name": name, "agent": "claude", "pane": "wf1:p1", "home": self.tmp,
                         "started_at": int(time.time() * 1000) - 1000})
        Stores(self.tmp).claude_session(self.tmp, "s1", time.time(), [
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "Ready."}]}}])

    def publish(self, **tokens):
        self.panes["wf1:p1"]["tokens"].update({metadata.key(k, metadata.sequence(tokens)): v for k, v in tokens.items()})
        with open(self.path, "w") as f:
            json.dump({"panes": self.panes}, f)

    def wait(self, *names, timeout=3000, grace=60000, **env):
        args = [a for n in names for a in ("--name", n)]
        r = subprocess.run([sys.executable, WAIT, *args, "--timeout-ms", str(timeout), "--grace-ms", str(grace),
                            "--poll-ms", "50"], env=dict(self.env, **env), capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_named_then_owned_wait_after_settling(self):
        tabs.update("a", orchestrator_pane="host")
        tabs.update("b", orchestrator_pane="host", pane="wf1:p2")
        self.panes["wf1:p2"] = {"tokens": {"hpw_13_kind": "question", "hpw_13_seq": "13"}}
        self.publish(kind="result", seq="12", replaces="2", file="output.txt")
        self.assertEqual(self.wait("a", timeout=0, FAKE_HERDR_AGENT_STATUS="working"), {"kind": "timeout"})
        out = self.wait("a", FAKE_HERDR_AGENT_STATUS="done")
        self.assertEqual((out["kind"], out["reply"], out["file"], out["replaces"]), ("result", "Ready.", "output.txt", 2))
        self.assertEqual(self.wait("a", grace=0, timeout=0), {"kind": "timeout"})
        agents = json.dumps([{"name": n, "pane_id": f"wf1:p{i}", "agent_status": "idle"} for i, n in enumerate("ab", 1)])
        out = self.wait(HERDR_PANE_ID="host", FAKE_HERDR_AGENTS=agents)
        self.assertEqual((out["name"], out["kind"], out["reply"]), ("b", "question", "Ready."))
        with open(self.path) as f:
            panes = json.load(f)["panes"]
        self.assertEqual(panes["wf1:p1"]["tokens"], {"hpw_live": "s1"})
        self.assertEqual(panes["wf1:p2"]["tokens"], {})

    def test_step_age_uses_the_declaration_clock_not_an_advanced_retry_number(self):
        self.publish(kind="question", seq="10001", declared="5000")
        tab = tabs.get("a")
        agent = {"pane_id": tab["pane"], "agent_status": "idle"}
        pending = metadata.tokens(tab["pane"])
        self.assertIsNone(wait.take_report(tab, agent, pending, 5001))
        self.assertEqual(wait.take_report(tab, agent, pending, 5000)["kind"], "question")

    def test_new_question_survives_an_older_reports_clear(self):
        self.publish(kind="result", seq="2000", file="old")
        clear = metadata.consume

        def interleave(pane, original):
            metadata.publish(pane, {"kind": "question", "seq": "4000", "file": "new"}, original)
            clear(pane, original)

        with patch.object(metadata, "consume", side_effect=interleave):
            self.assertEqual(wait.poll(["a"], {}, 0)["seq"], 2000)
        new = self.wait("a")
        self.assertEqual((new["kind"], new["seq"], new["file"]), ("question", 4000, "new"))
        self.assertEqual(self.wait("a", timeout=0, grace=0), {"kind": "timeout"})

    def test_registry_write_failure_after_consumption_cannot_drop_the_reply(self):
        self.publish(kind="result", seq="66")
        with patch.object(tabs.os, "replace", side_effect=OSError(28, "no space")), patch("sys.stderr") as err:
            report = wait.poll(["a"], {}, 0)
            self.assertTrue(err.write.called)
        self.assertEqual((report["kind"], report["seq"]), ("result", 66))
        self.assertNotIn("kind", metadata.tokens("wf1:p1"))

    def test_one_failed_note_write_suppresses_only_the_already_returned_turn(self):
        self.publish(kind="result", seq="500")
        replace = tabs.os.replace
        failures = []

        def once(src, dst):
            if not failures:
                failures.append(dst)
                raise OSError(28, "no space")
            return replace(src, dst)

        with patch.object(tabs.os, "replace", side_effect=once), patch("sys.stderr"):
            self.assertEqual(wait.poll(["a"], {}, 0)["seq"], 500)
        self.assertEqual(len(failures), 1)
        self.assertEqual(self.wait("a", grace=0, timeout=0), {"kind": "timeout"})
        self.assertTrue(tabs.get("a")["reported"])
        self.wait("a", timeout=0, FAKE_HERDR_AGENT_STATUS="working")
        self.assertEqual(self.wait("a", grace=0)["reason"], "no report")

    def test_work_seen_immediately_after_note_failure_starts_a_new_turn(self):
        self.publish(kind="question", seq="501")
        with patch.object(tabs.os, "replace", side_effect=OSError(28, "full")), patch("sys.stderr"):
            self.assertEqual(wait.poll(["a"], {}, 0)["seq"], 501)
        self.wait("a", timeout=0, FAKE_HERDR_AGENT_STATUS="working")
        self.assertEqual(self.wait("a", grace=0)["reason"], "no report")

    def test_lock_failure_before_consumption_keeps_the_reply(self):
        self.publish(kind="question", seq="77")
        with patch.object(tabs, "_locked", side_effect=OSError(28, "no space")), self.assertRaises(OSError):
            wait.poll(["a"], {}, 0)
        self.assertEqual(self.wait("a")["seq"], 77)

    def test_a_new_working_turn_at_either_pane_read_defers_the_declaration(self):
        self.publish(kind="result", seq="900")
        info = {"agent": {"pane_id": "wf1:p1", "agent_status": "idle"}}
        pending = metadata.tokens("wf1:p1")
        busy = {"tokens": pending, "agent_status": "working"}
        idle = dict(busy, agent_status="idle")
        for snapshots in ([busy], [idle, busy]):
            with self.subTest(read=len(snapshots)), patch.object(wait.herdr_cli, "call", return_value=(info, None)), \
                    patch.object(metadata, "pane", side_effect=snapshots):
                self.assertIsNone(wait.poll(["a"], {}, 0))
            self.assertEqual(metadata.tokens("wf1:p1"), pending)
        with patch.object(metadata, "pane", return_value=busy):
            self.assertIsNone(steps.settled_outcome("a", info["agent"], steps.Turn(0, True), True))
        self.assertEqual(self.wait("a", FAKE_HERDR_PANE_STATUS="done")["seq"], 900)

    def test_foreign_and_incomplete_tokens_cannot_report_or_suppress_a_stop(self):
        foreign = {"kind": "build", "seq": "x", "file": "other", "background": "1", "stop": "hold",
                   "hpw_kind": "question", "hpw_seq": "bad"}
        raw = self.panes["wf1:p1"]["tokens"]
        raw.update(foreign)
        self.publish()
        self.assertEqual(self.wait("a", grace=0)["reason"], "no report")
        with open(self.path) as stream:
            self.assertEqual(json.load(stream)["panes"]["wf1:p1"]["tokens"], raw)
        self.publish(kind="question", seq="22")
        self.assertEqual(self.wait("a")["kind"], "question")
        with open(self.path) as stream:
            left = json.load(stream)["panes"]["wf1:p1"]["tokens"]
        for name in ("kind", "seq", "file", "background", "stop"):
            self.assertEqual(left[name], foreign[name])

    def test_reported_stop_with_reason_is_cleared(self):
        self.publish(stop="limit", stop_seq="100")
        self.assertEqual(self.wait("a")["reason"], "limit")
        self.assertEqual(self.wait("a", grace=0, timeout=0), {"kind": "timeout"})

    def test_a_declaration_reaches_wait_without_heading_or_hook_file(self):
        script = os.path.join(SCRIPTS, "declare.py")
        env = dict(self.env, HERDR_PW_WORKER="a", HERDR_PANE_ID="wf1:p1", TMPDIR=self.tmp)
        for kind in ("question", "result"):
            run = subprocess.run([sys.executable, script, "--kind", kind], env=env,
                                 capture_output=True, text=True, check=True)
            self.assertIn("delivered", run.stdout)
        out = self.wait("a", grace=0)
        self.assertEqual((out["kind"], out["replaces"]), ("result", 1))
        self.assertEqual(self.wait("a", grace=0, timeout=0), {"kind": "timeout"})

    def test_codex_prefers_herdr_session_and_selects_declaring_turn(self):
        store = Stores(self.tmp)
        tabs.update("a", agent="codex")
        store.codex_rollout("wanted", self.tmp, 1, [
            {"timestamp": "2020-01-01T00:00:00Z", "payload": {"type": "task_complete", "last_agent_message": "old"}},
            {"payload": {"type": "agent_message", "phase": "commentary", "message": "working"}},
            {"payload": {"phase": "final_answer", "content": [{"type": "output_text", "text": "actual"}]}},
            {"payload": {"type": "task_complete"}}, {"payload": {"type": "task_complete", "last_agent_message": "new"}}])
        store.codex_rollout("other", self.tmp, 2)
        self.publish(seq="1700000000000", kind="result")
        agents = [{"name": "a", "agent_status": "idle", "pane_id": "wf1:p1", "agent_session": {"value": "wanted"}}]
        out = self.wait("a", FAKE_HERDR_AGENTS=json.dumps(agents))
        self.assertEqual((out["session"], out["reply"]), ("wanted", "actual"))

    def test_agy_transcript_and_session_store(self):
        store = Stores(self.tmp)
        tabs.update("a", agent="agy")
        self.panes["wf1:p1"]["tokens"].clear()   # exercise the store fallback without a session marker
        store.agy_conversation("conv", self.tmp, 1)
        path = store.write_jsonl("logs/transcript.jsonl", [
            {"type": "PLANNER_RESPONSE", "content": "old"},
            {"type": "PLANNER_RESPONSE", "content": "new", "input_tokens": 20, "cache_read_tokens": 2}])
        self.publish(seq="12", kind="question", transcript=path, transcript_seq="11")
        self.assertEqual(self.wait("a", timeout=0), {"kind": "timeout"})
        self.publish(transcript_seq="13")
        out = self.wait("a")
        self.assertEqual((out["session"], out["reply"], out["context_tokens"]), ("conv", "new", 22))

    def test_declaration_waits_for_late_final_message(self):
        self.publish(seq="1700000000000", kind="result")
        Stores(self.tmp).claude_session(self.tmp, "s1", 1, [
            {"timestamp": "2021-01-01T00:00:00Z", "type": "assistant", "message": {"content": "old"}}])
        self.assertEqual(self.wait("a", timeout=0), {"kind": "timeout"})
        Stores(self.tmp).claude_session(self.tmp, "s1", 2, [
            {"timestamp": "2025-01-01T00:00:00Z", "type": "assistant", "message": {"content": "new"}},
            {"type": "user"}, {"type": "assistant", "message": {"content": "later"}}])
        self.assertEqual(self.wait("a")["reply"], "new")

    def test_approval(self):
        screen = os.path.join(HERE, "fixtures", "screens", "claude-proceed.txt")
        out = self.wait("a", FAKE_HERDR_AGENT_STATUS="blocked", FAKE_HERDR_SCREEN=screen)
        self.assertEqual((out["name"], out["kind"]), ("a", "approval"))
        self.assertIn("Do you want to proceed?", out["screen"])
        # told once: the same approval does not wake the next wait
        self.assertEqual(self.wait("a", timeout=300, FAKE_HERDR_AGENT_STATUS="blocked"), {"kind": "timeout"})

    def test_missing_lookup_or_startup_cannot_claim_a_working_question(self):
        tabs.update("a", orchestrator_pane="w0:p1")
        self.publish(kind="question", seq="80")
        pending = metadata.tokens(tabs.get("a")["pane"])
        busy = {**self.panes["wf1:p1"], "agent_status": "working"}
        for args, error in ((None, "herdr_unavailable"), (["a"], "agent_not_found"), (None, None)):
            with self.subTest(args=args, error=error):
                state = {}

                def call(*cmd, error=error, **_):
                    if cmd[:2] == ("agent", "list"):
                        return (None, error) if error else ({"agents": []}, None)
                    if cmd[:2] == ("agent", "get"):
                        return None, "agent_not_found"
                    return {"pane": busy}, None

                with patch.object(wait.herdr_cli, "call", side_effect=call):
                    for _ in range(4):
                        self.assertIsNone(wait.poll(args, state, 0))
        self.assertEqual(metadata.tokens(tabs.get("a")["pane"]), pending)
        self.assertEqual(self.wait("a")["reply"], "Ready.")

    def test_one_missing_lookup_does_not_drain_a_settled_pane(self):
        self.publish(kind="result", seq="82")
        state = {}
        with patch.object(wait.herdr_cli, "call", return_value=(None, "agent_not_found")):
            self.assertIsNone(wait.poll(["a"], state, 0))
        self.assertEqual(wait.poll(["a"], state, 0)["seq"], 82)

    def test_exited_agent_reports_before_gone_by_name_and_by_owner(self):
        tabs.update("a", orchestrator_pane="host")
        for names in (["a"], []):
            with self.subTest(names=names):
                tabs.update("a", gone_told=False, gone_pending=False)
                self.publish(kind="result", seq="33")
                env = {"FAKE_HERDR_AGENTS": "[]", "HERDR_PANE_ID": "host"}
                report = self.wait(*names, **env)
                self.assertEqual((report["kind"], report["reply"]), ("result", "Ready."))
                self.assertNotIn("kind", metadata.tokens(tabs.get("a")["pane"]))
                self.assertEqual(self.wait(*names, **env)["kind"], "gone")
                self.assertEqual(self.wait(*names, timeout=0, **env)["kind"], "timeout")

    def test_another_worker_in_the_same_pane_keeps_its_own_question(self):
        pane = tabs.get("a")["pane"]
        tabs.update("a", orchestrator_pane="old", tab="wf1:t1")
        tabs.update("b", orchestrator_pane="new")
        self.publish(kind="question", seq="55", file="for-b.md")
        agents = json.dumps([{"name": "b", "pane_id": pane, "agent_status": "idle"}])
        self.assertEqual(self.wait(HERDR_PANE_ID="old", FAKE_HERDR_AGENTS=agents, timeout=600)["kind"], "timeout")
        self.assertEqual(self.wait("a", FAKE_HERDR_AGENTS=agents)["kind"], "gone")
        self.assertEqual(metadata.tokens(pane)["file"], "for-b.md")
        result = self.wait(HERDR_PANE_ID="new", FAKE_HERDR_AGENTS=agents)
        self.assertEqual((result["name"], result["kind"], result["file"]), ("b", "question", "for-b.md"))

    def test_tab_label_change_blocks_recovery_even_after_both_agents_exit(self):
        tabs.update("a", tab="wf1:t1")
        self.publish(kind="question", seq="56")
        with open(self.path) as stream:
            data = json.load(stream)
        data["labels"] = {"wf1:t1": "b"}
        with open(self.path, "w") as stream:
            json.dump(data, stream)
        self.assertEqual(self.wait("a", FAKE_HERDR_AGENTS="[]")["kind"], "gone")
        self.assertEqual(metadata.tokens(tabs.get("a")["pane"])["seq"], "56")
        data["labels"]["wf1:t1"] = "a"
        with open(self.path, "w") as stream:
            json.dump(data, stream)
        self.assertEqual(self.wait("a", FAKE_HERDR_AGENTS="[]")["kind"], "question")

    def test_stop_survives_agent_exit_without_a_reply(self):
        self.publish(stop="quota", stop_seq="44")
        out = self.wait("a", FAKE_HERDR_AGENT_GET="agent_not_found")
        self.assertEqual((out["kind"], out["reason"]), ("stopped", "quota"))
        self.assertEqual(self.wait("a", FAKE_HERDR_AGENT_GET="agent_not_found")["kind"], "gone")

    def test_unlisted_worker_with_no_pending_report_stays_out_of_scope(self):
        tabs.update("a", orchestrator_pane="host")
        self.assertEqual(self.wait(FAKE_HERDR_AGENTS="[]", HERDR_PANE_ID="host", timeout=600),
                         {"kind": "timeout"})

    def test_gone(self):
        """Without a live agent, a missing marker gives way to the usual disappearance check."""
        self.assertEqual(self.wait("a", FAKE_HERDR_AGENT_GET="agent_not_found"), {"name": "a", "kind": "gone"})
        # told once: the next wait that still names it does not return it again
        self.assertEqual(self.wait("a", timeout=500, FAKE_HERDR_AGENT_GET="agent_not_found"), {"kind": "timeout"})

    def test_gone_needs_repeated_errors(self):
        # one poll with an error is not enough (a passing herdr error)
        r = subprocess.run([sys.executable, WAIT, "--name", "a", "--timeout-ms", "100", "--poll-ms", "2000"],
                           env=dict(self.env, FAKE_HERDR_AGENT_GET="agent_not_found"), capture_output=True, text=True, check=False)
        self.assertEqual(json.loads(r.stdout), {"kind": "timeout"})

    def test_gone_reset_cannot_switch_to_a_new_launch_during_agent_lookup(self):
        pane = "wf1:p2"
        for owner, launch in (("other", 1000), ("host", 3000), ("other", 3000)):
            with self.subTest(owner=owner, launch=launch):
                tabs.update("a", orchestrator_pane="host", started_at=1000, gone_pending=True)
                replacement = dict(tabs.get("a"), orchestrator_pane=owner, started_at=launch, pane=pane,
                                   gone_pending=True)
                metadata.publish(pane, {"kind": "question", "seq": "4000"}, {})
                active = {"agent": {"name": "a", "agent_status": "done", "pane_id": pane}}
                real = wait.herdr_cli.call

                def transfer(*cmd, replacement=replacement, active=active, real=real, **kwargs):
                    if cmd[:2] == ("agent", "list"):
                        return {"agents": [{"name": "a"}]}, None
                    if cmd[:2] == ("agent", "get"):
                        tabs.record(replacement)
                        return active, None
                    return real(*cmd, **kwargs)

                with (patch.dict(os.environ, HERDR_PANE_ID="host"),
                      patch.object(wait.herdr_cli, "call", side_effect=transfer)):
                    self.assertIsNone(wait.poll(None, {}, 0))
                self.assertEqual(tabs.get("a"), replacement)
                self.assertEqual(metadata.tokens(pane)["kind"], "question")
                env = {"HERDR_PANE_ID": owner, "FAKE_HERDR_AGENTS": json.dumps([active["agent"]])}
                self.assertEqual(self.wait(**env)["kind"], "question")

    def test_unnamed_wait_loses_ownership_between_listing_and_claim(self):
        tabs.update("a", orchestrator_pane="old")
        self.publish(kind="question", seq="700")

        def transfer(_):
            tabs.update("a", orchestrator_pane="new")
            return [("a", True)]

        with patch.dict(os.environ, HERDR_PANE_ID="old"), patch.object(wait, "owned_workers", side_effect=transfer):
            self.assertIsNone(wait.poll(None, {}, 0))
        with patch.dict(os.environ, HERDR_PANE_ID="new"), patch.object(wait, "owned_workers", return_value=[("a", True)]):
            self.assertEqual(wait.poll(None, {}, 0)["seq"], 700)
        metadata.publish(tabs.get("a")["pane"], {"kind": "result", "seq": "701"}, {})
        self.assertEqual(self.wait("a")["seq"], 701)   # an explicit name still works across panes

    def test_a_name_never_started_is_not_gone(self):
        # dispatch.md's wait may name <plan>-rev before the reviewer tab exists
        self.assertEqual(self.wait("never", timeout=500, FAKE_HERDR_AGENT_GET="agent_not_found"), {"kind": "timeout"})

    def test_quiet_worker_is_stopped_without_report(self):
        out = self.wait("a", grace=200, FAKE_HERDR_AGENT_STATUS="idle")
        self.assertEqual(out, {"name": "a", "kind": "stopped", "reason": "no report"})
        # once per quiet spell
        self.assertEqual(self.wait("a", timeout=500, grace=200, FAKE_HERDR_AGENT_STATUS="idle"), {"kind": "timeout"})

    def test_reported_worker_at_rest_is_not_a_stop(self):
        # a worker whose turn end was already returned stays idle until it gets more work: no false stop
        self.publish(kind="result", seq="10")
        self.wait("a")
        self.assertEqual(self.wait("a", timeout=300, grace=0), {"kind": "timeout"})
        self.wait("a", timeout=0, FAKE_HERDR_AGENT_STATUS="working")
        self.assertEqual(self.wait("a", grace=0)["reason"], "no report")

    def test_background_turn_is_not_a_stop(self):
        self.publish(background="1")
        self.assertEqual(self.wait("a", timeout=300, grace=0), {"kind": "timeout"})

    def test_missing_marker_uses_the_quiet_grace_and_can_arrive_later(self):
        self.panes["wf1:p1"]["tokens"].clear()
        self.publish()
        self.assertEqual(self.wait("a", timeout=0, grace=3000), {"kind": "timeout"})
        self.assertEqual(self.wait("a", grace=0)["reason"], "report hooks are not live")
        self.publish(hpw_live="late")
        self.assertEqual(self.wait("a", grace=0, timeout=0), {"kind": "timeout"})
        self.wait("a", timeout=0, FAKE_HERDR_AGENT_STATUS="working")
        self.assertEqual(self.wait("a", grace=0)["reason"], "no report")

    def test_focused_worker_still_returns_a_hook_failure(self):
        self.publish(stop="rate limit", stop_seq="100")
        report = self.wait("a", grace=0, FAKE_HERDR_FOCUSED="1")
        self.assertEqual((report["kind"], report["reason"]), ("stopped", "rate limit"))
        self.assertEqual(self.wait("a", grace=0, timeout=0, FAKE_HERDR_FOCUSED="1"), {"kind": "timeout"})

    def test_quiet_while_focused_does_not_wake(self):
        # the user is working in the worker's tab: its quiet turn is theirs
        self.assertEqual(self.wait("a", timeout=500, grace=100, FAKE_HERDR_FOCUSED="1"), {"kind": "timeout"})

    def test_timeout(self):
        self.assertEqual(self.wait("a", timeout=300, FAKE_HERDR_AGENT_STATUS="working"), {"kind": "timeout"})

    def test_idle_trust_screen_does_not_start_the_quiet_timer(self):
        screen = os.path.join(os.path.dirname(__file__), "fixtures", "screens", "claude-add-dir-trust.txt")
        with open(screen) as f:
            trust = f.read()
        for worked in (False, True):
            with self.subTest(worked=worked):
                tabs.update("a", pane="w1:p1", start_dialog=False, quiet=False)
                state = {}
                agent = {"agent_status": "idle"}
                with (patch.object(wait.herdr_cli, "call", return_value=({"agent": agent}, None)),
                      patch.object(wait.herdr_cli, "pane_text", side_effect=[trust, "", trust, "Task complete", "Ready"]) as read,
                      patch.object(wait.metadata, "pane", return_value=self.panes["wf1:p1"]),
                      patch.object(wait, "now_ms") as clock):
                    def poll(ms, status="idle", agent=agent, state=state):
                        clock.return_value = ms
                        agent["agent_status"] = status
                        return wait.poll(["a"], state, 120000)

                    self.assertIsNone(poll(-120000))
                    tabs.update("a", start_dialog=True)
                    for ms in (0, 120000, 240000):
                        self.assertIsNone(poll(ms))
                    self.assertFalse(tabs.get("a").get("quiet"))
                    self.assertNotIn("since", state["a"])
                    self.panes["wf1:p1"]["tokens"]["hpw_live"] = "trusted"
                    if worked:
                        self.assertIsNone(poll(241000, "working"))
                    self.assertIsNone(poll(242000, "done"))
                    self.assertIsNone(poll(361999, "done"))
                    self.assertEqual(poll(362000, "done")["reason"], "no report")
                    self.assertIsNone(poll(362001, "done"))
                    self.assertEqual(read.call_count, 5)
                    self.assertFalse(tabs.get("a")["start_dialog"])

    def test_dialog_can_close_without_a_start_marker(self):
        tabs.update("a", start_dialog=True, pane="w1:p1")
        self.panes["wf1:p1"]["tokens"].clear()
        agent = {"agent": {"agent_status": "idle"}}
        with (patch.object(wait.herdr_cli, "call", return_value=(agent, None)),
              patch.object(wait.herdr_cli, "pane_text", return_value="Ready"),
              patch.object(wait.metadata, "pane", return_value=self.panes["wf1:p1"])):
            self.assertEqual(wait.poll(["a"], {}, 0)["reason"], "report hooks are not live")

    def test_replacement_gets_its_whole_grace_in_an_unnamed_wait(self):
        listed = {"agents": [{"name": "a"}]}
        idle = {"agent": {"agent_status": "idle"}}
        for change in ({"started_at": 121000}, {"tab": "t2"}, {"started_at": 121000, "tab": "t2"}):
            with self.subTest(change=change):
                tabs.update("a", orchestrator_pane="w0:p1", tab="t1", started_at=1000, quiet=False, reported=True)
                state = {}
                with (patch.object(wait.herdr_cli, "call", side_effect=[(listed, None), (idle, None)] * 5),
                      patch.object(wait.metadata, "pane", return_value=self.panes["wf1:p1"]),
                      patch.object(wait, "now_ms") as clock):
                    clock.return_value = 2000
                    self.assertIsNone(wait.poll(None, state, 120000))
                    clock.return_value = 122000
                    self.assertIsNone(wait.poll(None, state, 120000))
                    tabs.update("a", reported=False, **change)
                    self.assertIsNone(wait.poll(None, state, 120000))
                    self.panes["wf1:p1"]["tokens"]["hpw_live"] = "new"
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
                      patch.object(wait.metadata, "pane", return_value=self.panes["wf1:p1"])):
                    state = {}
                    self.assertIsNone(wait.poll(["a"], state, 0))
                    tabs.update("a", **change, reported=bool(change))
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
        # The list no longer includes a. Only its individual get replies count toward the threshold.
        def absent(*args, **_):
            if args[:2] == ("agent", "list"):
                return {"agents": []}, None
            return None, "agent_not_found"

        with patch.object(wait.herdr_cli, "call", side_effect=absent):
            self.assertIsNone(wait.poll(None, state, 60000))
            self.assertIsNone(wait.poll(None, state, 60000))
            self.assertEqual(wait.poll(None, state, 60000)["kind"], "gone")


if __name__ == "__main__":
    unittest.main()
