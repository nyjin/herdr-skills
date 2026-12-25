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
from skill_paths import SKILL_DIR

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(SKILL_DIR, "scripts")
WAIT = os.path.join(SCRIPTS, "wait.py")
sys.path.insert(0, HERE)
sys.path.insert(0, SCRIPTS)
import fake_herdr  # noqa: E402
import tabs  # noqa: E402


class WaitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.fake = os.path.join(self.tmp, "fake")
        os.makedirs(self.fake)
        self.data = os.path.join(self.tmp, "herdr-parallel-worktree")
        self.events = os.path.join(self.data, "events")
        os.makedirs(self.events)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HERDR_", "FAKE_HERDR_"))}
        self.env = dict(env, HERDR_SKILLS_DATA_HOME=self.tmp, FAKE_HERDR_DIR=self.fake,
                        PATH=fake_herdr.install(os.path.join(self.tmp, "bin")) + os.pathsep + os.environ["PATH"])
        old = os.environ.get("HERDR_SKILLS_DATA_HOME")
        os.environ["HERDR_SKILLS_DATA_HOME"] = self.tmp
        self.addCleanup(lambda: os.environ.__setitem__("HERDR_SKILLS_DATA_HOME", old) if old is not None
                        else os.environ.pop("HERDR_SKILLS_DATA_HOME", None))
        for name in ("a", "b"):
            tabs.record({"name": name, "agent": "claude", "pane": f"w1:p{name}", "hooks_live": True,
                         "started_at": int(time.time() * 1000) - 1000})

    def event(self, name, stamp, kind="done"):
        path = os.path.join(self.events, f"{name}-{stamp}.json")
        with open(path, "w") as f:
            json.dump({"name": name, "agent": "claude", "kind": kind, "excerpt": "## Result", "result": "/r"}, f)
        return path

    def wait(self, *names, timeout=3000, grace=60000, **env):
        args = [a for n in names for a in ("--name", n)]
        r = subprocess.run([sys.executable, WAIT, *args, "--timeout-ms", str(timeout), "--grace-ms", str(grace),
                            "--poll-ms", "50"], env=dict(self.env, **env), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_oldest_event_of_a_named_worker(self):
        self.event("b", "20261212-010000-000002")
        first = self.event("a", "20261212-010000-000001")
        self.event("c", "20261212-010000-000000")   # not waited for
        out = self.wait("a", "b")
        self.assertEqual((out["name"], out["kind"]), ("a", "done"))
        self.assertTrue(os.path.exists(os.path.join(self.events, "seen", os.path.basename(first))))
        self.assertFalse(os.path.exists(first))

    def test_seen_events_do_not_return(self):
        self.event("a", "20261212-010000-000001")
        self.assertEqual(self.wait("a")["kind"], "done")
        self.assertEqual(self.wait("a", timeout=300), {"kind": "timeout"})

    def test_approval(self):
        screen = os.path.join(HERE, "fixtures", "screens", "claude-proceed.txt")
        out = self.wait("a", FAKE_HERDR_AGENT_STATUS="blocked", FAKE_HERDR_SCREEN=screen)
        self.assertEqual((out["name"], out["kind"]), ("a", "approval"))
        self.assertIn("Do you want to proceed?", out["screen"])
        # told once: the same approval does not wake the next wait
        self.assertEqual(self.wait("a", timeout=300, FAKE_HERDR_AGENT_STATUS="blocked"), {"kind": "timeout"})

    def test_gone(self):
        """Without a live agent, a missing marker gives way to the usual disappearance check."""
        tabs.update("a", hooks_live=False)
        self.assertEqual(self.wait("a", FAKE_HERDR_AGENT_GET="agent_not_found"), {"name": "a", "kind": "gone"})
        # told once: the next wait that still names it does not return it again
        self.assertEqual(self.wait("a", timeout=500, FAKE_HERDR_AGENT_GET="agent_not_found"), {"kind": "timeout"})

    def test_gone_needs_repeated_errors(self):
        # one poll with an error is not enough (a passing herdr error)
        r = subprocess.run([sys.executable, WAIT, "--name", "a", "--timeout-ms", "100", "--poll-ms", "2000"],
                           env=dict(self.env, FAKE_HERDR_AGENT_GET="agent_not_found"), capture_output=True, text=True)
        self.assertEqual(json.loads(r.stdout), {"kind": "timeout"})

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
        self.event("a", "20261212-010000-000001")
        self.wait("a")
        self.assertEqual(self.wait("a", timeout=500, grace=200), {"kind": "timeout"})

    def test_background_turn_is_not_a_stop(self):
        tabs.update("a", background=True)
        self.assertEqual(self.wait("a", timeout=500, grace=200), {"kind": "timeout"})

    def test_missing_marker_uses_the_quiet_grace_and_can_arrive_later(self):
        # An old registry and reply can survive an upgrade. Only a hook delivers a reply.
        path = os.path.join(self.tmp, "worker.md")
        with open(path, "w") as f:
            f.write("## Result\nold reply")
        tabs.update("a", hooks_live=None, result_path=path)
        idle = {"FAKE_HERDR_AGENT_STATUS": "idle"}
        self.assertEqual(self.wait("a", timeout=300, grace=3000, **idle), {"kind": "timeout"})
        self.assertEqual(self.wait("a", grace=100, **idle),
                         {"name": "a", "kind": "stopped", "reason": "report hooks are not live"})
        self.assertEqual(self.wait("a", grace=0, timeout=300, **idle), {"kind": "timeout"})
        self.assertTrue(tabs.take_marker("a", "late"))
        self.assertEqual(self.wait("a", grace=0, timeout=300, **idle), {"kind": "timeout"})
        self.wait("a", timeout=300, FAKE_HERDR_AGENT_STATUS="working")
        self.assertEqual(self.wait("a", grace=0, **idle)["reason"], "no report")

    def test_missing_marker_respects_quiet_stop_exclusions(self):
        tabs.update("a", hooks_live=None)
        for env in ({"FAKE_HERDR_AGENT_STATUS": "working"}, {"FAKE_HERDR_FOCUSED": "1"}):
            with self.subTest(env=env):
                self.assertEqual(self.wait("a", timeout=400, grace=0, **env), {"kind": "timeout"})
        tabs.update("a", background=True)
        self.assertEqual(self.wait("a", timeout=400, grace=0), {"kind": "timeout"})
        tabs.update("a", background=False, reported=True)
        self.assertEqual(self.wait("a", timeout=400, grace=0), {"kind": "timeout"})

    def test_unmarked_worker_can_stop_again_after_work(self):
        tabs.update("a", hooks_live=None)
        for _ in range(2):
            self.wait("a", timeout=300, FAKE_HERDR_AGENT_STATUS="working")
            stop = self.wait("a", grace=0, FAKE_HERDR_AGENT_STATUS="done")
            self.assertEqual(stop["reason"], "report hooks are not live")
            self.assertEqual(self.wait("a", grace=0, timeout=300), {"kind": "timeout"})

    def test_missing_marker_does_not_preempt_approval(self):
        tabs.update("a", hooks_live=None)
        self.assertEqual(self.wait("a", grace=0, FAKE_HERDR_AGENT_STATUS="blocked")["kind"], "approval")
        self.assertEqual(self.wait("a", grace=0)["reason"], "report hooks are not live")

    def test_quiet_while_focused_does_not_wake(self):
        # the user is working in the worker's tab: its quiet turn is theirs
        self.assertEqual(self.wait("a", timeout=500, grace=100, FAKE_HERDR_FOCUSED="1"), {"kind": "timeout"})

    def test_an_event_another_wait_took_is_skipped(self):
        import wait
        self.assertFalse(wait.mark_seen(os.path.join(self.events, "gone-1.json")))   # another wait took it

    def test_events_before_the_tab_started_are_stale(self):
        # a reused name (--replace, or a cleaned worker's name): events from before the tab are not this tab's
        old = self.event("a", "20261212-010000-000001")
        past = time.time() - 3600
        os.utime(old, (past, past))
        self.assertEqual(self.wait("a", timeout=300), {"kind": "timeout"})
        self.assertTrue(os.path.exists(os.path.join(self.events, "seen", os.path.basename(old))))

    def test_timeout(self):
        self.assertEqual(self.wait("a", timeout=300, FAKE_HERDR_AGENT_STATUS="working"), {"kind": "timeout"})

    def test_focused_stopped_does_not_wake(self):
        # the user's own conversation in the worker's tab ends turns without a heading
        stopped = self.event("a", "20261212-010000-000001", kind="stopped")
        self.assertEqual(self.wait("a", timeout=300, FAKE_HERDR_FOCUSED="1"), {"kind": "timeout"})
        self.assertTrue(os.path.exists(os.path.join(self.events, "seen", os.path.basename(stopped))))
        self.event("a", "20261212-010000-000002", kind="question")
        self.assertEqual(self.wait("a", FAKE_HERDR_FOCUSED="1")["kind"], "question")


if __name__ == "__main__":
    unittest.main()
