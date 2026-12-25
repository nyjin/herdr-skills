"""Tests for scripts/hooks/entry.py, run as the agents run it (stdin, `python3 -S`), from the recorded hook inputs in
fixtures/hook-inputs/ and a temporary DATA_DIR. Run from the repo root:
python3 -m unittest discover -s tests/herdr-parallel-worktree -v
"""
import glob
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
REPORT = os.path.join(SCRIPTS, "hooks", "entry.py")
FIXTURES = os.path.join(HERE, "fixtures", "hook-inputs")
sys.path.insert(0, SCRIPTS)
import tabs  # noqa: E402


def fixture(name, **changes):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as f:
        data = json.load(f)
    data.update(changes)
    return data


class ReportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERDR_")}
        self.env = dict(env, HERDR_ENV="1", HERDR_SKILLS_DATA_HOME=self.tmp, HERDR_PW_WORKER="w")
        self.data = os.path.join(self.tmp, "herdr-parallel-worktree")
        self.old = os.environ.get("HERDR_SKILLS_DATA_HOME")
        os.environ["HERDR_SKILLS_DATA_HOME"] = self.tmp
        self.addCleanup(self.restore)

    def restore(self):
        if self.old is None:
            os.environ.pop("HERDR_SKILLS_DATA_HOME", None)
        else:
            os.environ["HERDR_SKILLS_DATA_HOME"] = self.old

    def worker(self, agent="claude", session=None, marker_until=None):
        tabs.record({"name": "w", "agent": agent, "session": session, "hooks_live": None,
                     "marker_until": marker_until})

    def report(self, agent, arg, event, **env):
        r = subprocess.run([sys.executable, "-S", REPORT, "--agent", agent, arg], input=json.dumps(event),
                           env=dict(self.env, **env), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")
        return r.stdout

    def events(self):
        out = []
        for path in sorted(glob.glob(os.path.join(self.data, "events", "*.json"))):
            with open(path) as f:
                out.append(json.load(f))
        return out

    def test_pre_upgrade_worker_settings(self):
        """A worker already running reads the same settings path after an update.

        Both commands are installed together. Losing the end report leaves the original
        pane waiting forever, while losing the question guard opens an unattended dialog.
        """
        self.worker()
        old = os.path.join(SCRIPTS, "hooks", "report.py")
        cmd = [sys.executable, "-S", old, "--agent", "claude"]
        payload = json.dumps(fixture("claude-stop-result.json"))
        subprocess.run(cmd + ["stop"], input=payload, env=self.env, capture_output=True, text=True, check=True)
        self.assertEqual(self.events()[0]["kind"], "done")
        ask = json.dumps({"tool_name": "AskUserQuestion"})
        r = subprocess.run(cmd + ["ask"], input=ask, env=self.env, capture_output=True, text=True, check=True)
        self.assertIn("deny", r.stdout)

    def test_claude_result_is_done(self):
        self.worker()
        # The process may inherit a different pane id. Only its launch record tells us
        # where the orchestrator actually started this worker.
        tabs.update("w", orchestrator_pane="A")
        transcript = os.path.join(self.tmp, "t.jsonl")
        with open(transcript, "w") as f:
            f.write(json.dumps({"type": "user", "message": {"content": "go"}}) + "\n")
            f.write(json.dumps({"type": "assistant", "message": {"usage": {
                "input_tokens": 5, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 20,
                "output_tokens": 7}}}) + "\n")
        self.assertEqual(self.report("claude", "stop", fixture("claude-stop-result.json",
                                                               transcript_path=transcript)), "")
        [event] = self.events()
        self.assertEqual(event["orchestrator_pane"], "A")
        self.assertEqual({k: event[k] for k in ("name", "agent", "kind", "excerpt", "session", "context_tokens",
                                                "reason")},
                         {"name": "w", "agent": "claude", "kind": "done", "excerpt": "## Result\nready",
                          "session": "29a1aedb-425c-45f1-8132-14234a56bf44", "context_tokens": 125,
                          "reason": None})
        self.assertEqual(os.path.dirname(event["result"]), os.path.join(self.data, "results"))
        with open(event["result"]) as f:
            self.assertEqual(f.read(), "## Result\nready")
        self.assertEqual(os.path.basename(event["result"])[:-3],
                         os.path.basename(glob.glob(os.path.join(self.data, "events", "*.json"))[0])[:-5])

    def test_question_and_stopped(self):
        self.worker()
        self.report("claude", "stop", fixture("claude-stop-result.json",
                                              last_assistant_message="Done part.\n\n## Question\nWhich port?"))
        self.report("claude", "stop", fixture("claude-stop-result.json", last_assistant_message="Rate limited."))
        self.report("claude", "stop-failure", {"session_id": "29a1aedb-425c-45f1-8132-14234a56bf44",
                                               "hook_event_name": "StopFailure", "error": "rate_limit"})
        kinds = [(e["kind"], e["excerpt"], e["reason"]) for e in self.events()]
        self.assertEqual(kinds, [("question", "## Question\nWhich port?", None), ("stopped", "Rate limited.", None),
                                 ("stopped", "", "rate_limit")])

    def test_claude_background_turn_reports_nothing(self):
        # Review focus 4: the worker wakes itself when its background task ends; a later turn end reports
        self.worker()
        self.report("claude", "stop", fixture("claude-stop-background.json"))
        self.assertEqual(self.events(), [])
        self.assertTrue(tabs.get("w")["background"])
        self.report("claude", "stop", fixture("claude-stop-result.json"))
        self.assertEqual(len(self.events()), 1)
        self.assertFalse(tabs.get("w")["background"])

    def test_background_turn_with_a_result_reports_it(self):
        # a worker that leaves a server running and ends with ## Result would never wake itself
        self.worker()
        self.report("claude", "stop", fixture("claude-stop-background.json", last_assistant_message="## Result\nok"))
        self.assertEqual([e["kind"] for e in self.events()], ["done"])
        self.assertFalse(tabs.get("w").get("background"))

    def test_codex_stop_prints_json(self):
        self.worker("codex")
        self.assertEqual(json.loads(self.report("codex", "stop", fixture("codex-stop-result.json"))), {})
        [event] = self.events()
        self.assertEqual((event["kind"], event["context_tokens"]), ("done", None))
        # codex needs JSON on Stop whoever ran it: a nested run and a run outside a worker get it too
        self.assertEqual(json.loads(self.report("codex", "stop", fixture("codex-stop-result.json"),
                                                HERDR_PW_WORKER="")), {})

    def test_agy_reply_from_transcript(self):
        self.worker("agy")
        transcript = os.path.join(self.tmp, "agy.jsonl")
        with open(transcript, "w") as f:
            f.write(json.dumps({"type": "PLANNER_RESPONSE", "content": "## Result\nready"}) + "\n")
            f.write(json.dumps({"type": "USER_INPUT", "content": "x", "input_tokens": 40,
                                "cache_read_tokens": 2}) + "\n")
        self.report("agy", "stop", fixture("agy-stop.json", transcriptPath=transcript))
        self.assertEqual(self.events()[0]["kind"], "done")
        # Reuse the exact same transcript. Only the stop payload distinguishes the second turn.
        self.report("agy", "stop", fixture("agy-stop.json", transcriptPath=transcript,
                                           terminationReason="MAX_STEPS", error="quota"))
        event = self.events()[-1]
        self.assertEqual((event["kind"], event["excerpt"], event["context_tokens"], event["reason"],
                          event["session"]),
                         ("stopped", "## Result\nready", 42, "MAX_STEPS: quota", "766ebb34-d1a8-4a54-a6bb-d13c93751b40"))

    def test_other_agent_or_session_reports_nothing(self):
        # Review focus 3: an agy or codex run started inside a claude worker carries the worker's name
        self.worker("claude")
        transcript = os.path.join(self.tmp, "agy.jsonl")
        with open(transcript, "w") as f:
            f.write(json.dumps({"type": "PLANNER_RESPONSE", "content": "## Result\nx"}) + "\n")
        self.report("agy", "stop", fixture("agy-stop.json", transcriptPath=transcript))
        self.assertEqual(self.report("agy", "session-start", fixture("agy-session-start.json")), "")
        self.worker("codex", session="01a265c2-0000-0000-0000-000000000000")
        self.report("codex", "stop", fixture("codex-stop-result.json"))   # same time prefix, another session
        self.assertEqual(self.events(), [])

    def test_start_records_marker_without_context(self):
        # The marker is a registry write only. Any stdout here would be visible to the agent.
        self.worker(marker_until=int(time.time() * 1000) + 30000)
        self.assertEqual(self.report("claude", "session-start", {"session_id": "s"}), "")
        self.assertEqual(tabs.get("w")["session"], "s")

    def test_marker_once(self):
        now = int(time.time() * 1000)
        self.worker("codex", marker_until=now + 20000)
        # The second event is a resume. It must neither claim the marker again nor supply role text.
        self.assertEqual(self.report("codex", "session-start", fixture("codex-session-start.json")), "")
        self.report("codex", "session-start", fixture("codex-session-start.json", session_id="other"))
        entry = tabs.get("w")
        self.assertEqual((entry["session"], entry["hooks_live"]), ("01a265c2-474c-7fc2-bfbd-24e453fd16df", True))
        self.worker("agy", marker_until=now - 1)   # the start script stopped waiting
        self.assertEqual(self.report("agy", "session-start", fixture("agy-session-start.json")), "")
        self.assertIsNone(tabs.get("w")["session"])

    def test_ask_is_denied_with_the_question_rule(self):
        self.worker()
        out = json.loads(self.report("claude", "pre-tool-use", {"session_id": "s", "hook_event_name": "PreToolUse",
                                                       "tool_name": "AskUserQuestion", "tool_input": {}}))
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("## Question", out["hookSpecificOutput"]["permissionDecisionReason"])

    def test_reports_only_inside_herdr_and_outlive_off(self):
        self.worker()
        # A nested session can inherit the registry path, worker name and even session id.
        # Neither it nor a process outside herdr should finish the parent's turn.
        event = fixture("claude-stop-result.json")
        self.report("claude", "stop", event, HERDR_ENV="")
        self.report("claude", "stop", dict(event, agent_id="sub"))
        self.report("claude", "stop", event, HERDR_PW_WORKER="")
        self.assertFalse(self.events())
        # The user switch controls routing. A worker waiting on its report file must
        # still finish even when the switch changes during its turn.
        os.makedirs(self.data, exist_ok=True)
        with open(os.path.join(self.data, "config.json"), "w") as f:
            json.dump({"hooks": "off"}, f)
        self.report("claude", "stop", event)
        self.assertEqual(len(self.events()), 1)

    def test_no_worker_env_does_nothing(self):
        self.worker()
        for arg, event in (("stop", fixture("claude-stop-result.json")), ("pre-tool-use", {"tool_name": "AskUserQuestion"}),
                           ("session-start", fixture("claude-session-start.json"))):
            self.assertEqual(self.report("claude", arg, event, HERDR_PW_WORKER=""), "")
        self.assertEqual(self.report("claude", "stop", "not json"), "")
        self.assertEqual(self.events(), [])
        self.assertFalse(os.path.exists(os.path.join(self.data, "results")))


if __name__ == "__main__":
    unittest.main()
