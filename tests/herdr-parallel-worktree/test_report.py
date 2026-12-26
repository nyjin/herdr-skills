"""Worker CLI and hook commands against a temporary registry and simulated herdr."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import fake_herdr
from skill_paths import SKILL_DIR

SCRIPTS = Path(SKILL_DIR) / "scripts"
FIXTURES = Path(__file__).parent / "fixtures" / "hook-inputs"
PANE = "wf1:p1"


def fixture(name, **changes):
    return dict(json.loads((FIXTURES / name).read_text()), **changes)


class ReportTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.queue = self.root / "herdr-pw" / "wf1_p1.json"
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERDR_")}
        self.env = dict(env, HERDR_ENV="1", HERDR_SKILLS_DATA_HOME=tmp.name, HERDR_PW_WORKER="w",
                        HERDR_PANE_ID=PANE, TMPDIR=tmp.name, FAKE_HERDR_DIR=tmp.name,
                        PATH=fake_herdr.install(tmp.name))

    def worker(self, agent="claude"):
        data = self.root / "herdr-parallel-worktree"
        data.mkdir(exist_ok=True)
        record = {"name": "w", "agent": agent, "pane": PANE}
        (data / "agents.json").write_text(json.dumps({"w": record}))

    def run_script(self, script, *args, payload=None, code=0, **env):
        result = subprocess.run([sys.executable, "-S", SCRIPTS / script, *args], input=json.dumps(payload),
                                env=dict(self.env, **env), capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, code, result.stderr)
        return result.stdout

    def hook(self, agent, event, payload, script="entry.py", **env):
        return self.run_script("hooks/" + script, "--agent", agent, event, payload=payload, **env)

    def declare(self, kind, *args, **env):
        return self.run_script("declare.py", "--kind", kind, *args, **env)

    def pane(self):
        return json.loads((self.root / "state.json").read_text())["panes"][PANE]

    def tokens(self):
        return {re.sub(r"^hpw_(?:[0-9]+_)?", "", key) if key not in ("hpw_live", "hpw_ack") else key: value
                for key, value in self.pane()["tokens"].items()}

    def test_declaration_replaces_pending_and_drops_old_file(self):
        self.assertIn("delivered", self.declare("result", "--file", "/work/a b"))
        first = self.tokens()
        self.assertEqual(first["file"], "/work/a b")
        self.assertEqual(first["replaces"], "0")
        self.assertEqual(self.pane()["state_labels"]["idle"], "result")
        self.declare("question")
        second = self.tokens()
        self.assertGreater(int(second["seq"]), int(first["seq"]))
        self.assertNotIn("file", second)
        self.assertEqual(second["replaces"], "1")
        self.assertEqual(second["kind"], "question")
        self.assertEqual(self.pane()["state_labels"]["done"], "question")
        self.assertFalse(self.queue.exists())

    def test_invalid_or_outside_worker(self):
        self.declare("unknown", code=2)
        self.declare("result", HERDR_PW_WORKER="", code=2)
        self.declare("result", HERDR_PANE_ID="", code=2)
        self.assertFalse(fake_herdr.calls(self.root))
        self.assertFalse(self.queue.exists())

    def codex_stop(self, output):
        event = fixture("codex-stop-result.json")
        log = self.root / "codex.jsonl"
        rows = [{"payload": {"type": "task_started", "turn_id": event["turn_id"]}},
                {"payload": {"type": "function_call_output", "output": output}}]
        log.write_text("".join(json.dumps(r) + "\n" for r in rows))
        return dict(event, transcript_path=str(log))

    def test_missed_stop_cannot_attach_the_next_turn_to_the_previous_question(self):
        self.worker("codex")
        stop = self.codex_stop(self.declare("question"))
        self.hook("codex", "stop", dict(stop, turn_id="new"))
        facts = self.tokens()
        self.assertEqual(facts["declaration"], facts["seq"])
        self.assertEqual(facts["reply_ref"], "")

    def test_retry_only_own_pane_and_only_delete_on_success(self):
        self.worker("codex")
        self.assertIn("queued", self.declare("result", PATH=""))
        stop = self.codex_stop(self.declare("question", "--file", "/work/a", PATH=""))
        queued = json.loads(self.queue.read_text())
        self.assertEqual([item["kind"] for item in queued], ["result", "question"])
        self.hook("codex", "stop", stop, HERDR_PANE_ID="wf1:p2")
        self.hook("codex", "stop", stop, PATH="")
        self.assertEqual(json.loads(self.queue.read_text())[:2], queued)
        self.assertEqual(json.loads(self.hook("codex", "stop", stop)), {})
        facts = self.tokens()
        self.assertEqual(facts["kind"], "question")
        self.assertEqual(facts["replaces"], "1")
        self.assertEqual(facts["hpw_ack"], queued[1]["seq"])
        self.assertEqual(facts["reply_ref"], stop["turn_id"])
        self.assertEqual(facts["declaration"], "")
        self.assertFalse(self.queue.exists())
        self.assertEqual(json.loads(self.hook("codex", "stop", stop, HERDR_PW_WORKER="")), {})

    def test_ack_survives_consumption_before_retry(self):
        self.worker("codex")
        self.declare("question", PATH="")
        pending = json.loads(self.queue.read_text())[0]
        # The write landed and wait consumed it, but the CLI never got its reply.
        state = {"panes": {PANE: {"tokens": {"hpw_ack": pending["seq"]}}}}
        (self.root / "state.json").write_text(json.dumps(state))
        self.hook("codex", "stop", fixture("codex-stop-result.json"))
        self.assertEqual(self.tokens()["hpw_ack"], pending["seq"])
        self.assertNotIn("kind", self.tokens())
        self.assertFalse(self.queue.exists())
        self.declare("result")
        self.assertEqual(self.tokens()["hpw_ack"], self.tokens()["seq"])
        self.assertEqual(self.tokens()["kind"], "result")

    def replace_tokens(self, raw):
        (self.root / "state.json").write_text(json.dumps({"panes": {PANE: {"tokens": raw}}}))

    def test_accepted_copy_counts_once_only_while_still_pending(self):
        for consumed in (True, False):
            with self.subTest(consumed=consumed):
                self.declare("result")
                accepted = self.tokens()["seq"]
                self.queue.parent.mkdir(exist_ok=True)
                self.queue.write_text(json.dumps([{"seq": accepted, "kind": "result"}]))
                if consumed:
                    self.replace_tokens({"hpw_ack": accepted})
                self.declare("question", PATH="")
                self.worker("codex")
                self.hook("codex", "stop", fixture("codex-stop-result.json"))
                self.assertEqual(self.tokens()["kind"], "question")
                self.assertEqual(self.tokens()["replaces"], "0" if consumed else "1")
                self.replace_tokens({})

    def test_stale_retry_is_counted_without_overwriting_the_new_declaration(self):
        self.worker("codex")
        self.declare("question", PATH="")
        old = json.loads(self.queue.read_text())[0]["seq"]
        latest = str(int(old) + 1)
        self.replace_tokens({"hpw_ack": latest, f"hpw_{latest}_kind": "result", f"hpw_{latest}_seq": latest})
        self.hook("codex", "stop", fixture("codex-stop-result.json"))
        self.assertEqual(self.tokens()["kind"], "result")
        self.assertEqual(self.tokens()["replaces"], "1")
        self.assertEqual(self.tokens()["declaration"], latest)
        self.assertFalse(self.queue.exists())

    def test_failed_hook_replays_its_stop_and_mark_before_the_next_turn(self):
        self.worker()
        self.hook("claude", "stop-failure", {"session_id": "s", "error": "quota"}, PATH="")
        saved = json.loads(self.queue.read_text())[0]
        self.assertEqual(saved["stop"], "quota")
        self.hook("claude", "stop", {"session_id": "s"})
        facts = self.tokens()
        self.assertEqual(facts["stop_seq"], saved["mark"])
        self.assertGreater(int(facts["mark"]), int(saved["mark"]))
        self.assertEqual(facts["stop"], "quota")
        self.assertFalse(self.queue.exists())
        writes = [args for args in fake_herdr.calls(self.root) if args[:2] == ["pane", "report-metadata"]]
        marks = [field for args in writes for field in args if field.startswith("hpw_mark=")]
        self.assertEqual(marks, ["hpw_mark=" + saved["mark"], "hpw_mark=" + facts["mark"]])

    def test_offline_declaration_and_turn_keep_first_reference_on_later_turn(self):
        self.worker("codex")
        stop = self.codex_stop(self.declare("question", PATH=""))
        self.hook("codex", "stop", stop, PATH="")
        self.hook("codex", "stop", dict(stop, turn_id="later"))
        facts = self.tokens()
        self.assertEqual(facts["ref"], "later")
        self.assertEqual(facts["declaration"], "")
        self.assertEqual(facts["reply_ref"], stop["turn_id"])

    def test_foreign_stop_cannot_replay_or_discard_owner_queue(self):
        self.worker()
        self.hook("claude", "session-start", {"session_id": "owner"})
        self.declare("question", PATH="")
        self.hook("claude", "stop-failure", {"session_id": "owner", "error": "quota"}, PATH="")
        saved = self.queue.read_bytes()
        self.hook("claude", "stop", {"session_id": "nested"})
        self.assertEqual(self.queue.read_bytes(), saved)
        self.assertEqual(self.tokens(), {"hpw_live": "owner"})
        self.hook("claude", "stop", {"session_id": "owner"})
        self.assertFalse(self.queue.exists())
        self.assertEqual(self.tokens()["kind"], "question")

    def test_live_marker_rejects_nested_session_and_agent(self):
        self.worker()
        self.assertEqual(self.hook("claude", "session-start", {"session_id": "s"}), "")
        self.hook("claude", "session-start", {"session_id": "other"})
        self.hook("claude", "stop-failure", {"session_id": "other"})
        self.hook("agy", "stop", {"conversationId": "s", "error": "error"})
        self.hook("claude", "stop-failure", {"session_id": "s", "agent_id": "child"})
        self.assertEqual(self.tokens(), {"hpw_live": "s"})

    def test_background_and_no_inferred_declaration(self):
        self.worker()
        self.hook("claude", "stop", fixture("claude-stop-background.json"))
        self.assertEqual(self.tokens()["background"], "1")
        self.hook("claude", "stop", fixture("claude-stop-result.json"))
        self.assertNotIn("background", self.tokens())

    def test_later_failure_preserves_the_question_and_its_own_reference(self):
        self.worker("codex")
        stop = self.codex_stop(self.declare("question"))
        self.hook("codex", "stop", stop)
        self.worker()
        self.hook("claude", "stop-failure", {"session_id":stop["session_id"], "error":"limit"})
        facts = self.tokens()
        self.assertEqual(facts["kind"], "question")
        self.assertEqual(facts["stop"], "limit")
        self.assertIn(stop["turn_id"], self.pane()["tokens"].values())

    def test_failure_attaches_to_same_turn_declaration(self):
        self.worker()
        self.declare("result")
        self.hook("claude", "stop-failure", {"session_id": "s", "error": "rate limit"})
        facts = self.tokens()
        self.assertEqual((facts["stop"], facts["replaces"]), ("rate limit", "0"))
        self.assertTrue(facts["stop_seq"].isdigit())
        self.assertEqual(facts["kind"], "result")
        self.assertEqual(facts["declaration"], facts["seq"])
        self.assertEqual(facts["stop_seq"], facts["mark"])

    def test_agy_stop_and_normal_end(self):
        self.worker("agy")
        event = fixture("agy-stop.json")
        self.hook("agy", "stop", event)
        self.assertEqual(self.tokens()["transcript"], event["transcriptPath"])
        self.assertTrue(self.tokens()["mark"].isdigit())
        self.assertNotIn("stop", self.tokens())
        self.hook("agy", "stop", dict(event, terminationReason="MAX_STEPS", error="quota"))
        self.assertEqual(self.tokens()["stop"], "MAX_STEPS: quota")

    def test_old_commands_still_dispatch(self):
        self.worker()
        self.hook("claude", "stop", fixture("claude-stop-background.json"), "report.py")
        self.assertEqual(self.tokens()["background"], "1")
        self.assertIn("deny", self.hook("claude", "ask", {"tool_name": "AskUserQuestion"}, "report.py"))

    def test_ask_is_denied_only_in_worker(self):
        self.worker()
        event = {"tool_name": "AskUserQuestion", "session_id": "s"}
        output = json.loads(self.hook("claude", "pre-tool-use", event))["hookSpecificOutput"]
        self.assertEqual(output["permissionDecision"], "deny")
        self.assertIn('declare.py" --kind question', output["permissionDecisionReason"])
        self.assertEqual(self.hook("claude", "pre-tool-use", event, HERDR_PW_WORKER=""), "")

    def test_hooks_only_in_herdr_and_independent_of_routing(self):
        self.worker()
        event = fixture("claude-stop-background.json")
        for env in ({"HERDR_ENV": ""}, {"HERDR_PW_WORKER": ""}):
            self.hook("claude", "stop", event, **env)
        self.assertFalse(fake_herdr.calls(self.root))
        data = self.root / "herdr-parallel-worktree"
        (data / "config.json").write_text('{"hooks":"off"}')
        self.hook("claude", "stop", event)
        self.assertEqual(self.tokens()["background"], "1")
        self.assertFalse((data / "results").exists())
        self.assertFalse((data / "events").exists())
