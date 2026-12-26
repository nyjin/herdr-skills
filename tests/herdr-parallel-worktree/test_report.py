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

    def test_retry_only_own_pane_and_only_delete_on_success(self):
        self.worker("codex")
        stop = fixture("codex-stop-result.json")
        self.assertIn("queued", self.declare("result", PATH=""))
        self.declare("question", "--file", "/work/a", PATH="")
        queued = json.loads(self.queue.read_text())
        self.assertEqual(queued["replaces"], "1")
        self.hook("codex", "stop", stop, HERDR_PANE_ID="wf1:p2")
        self.hook("codex", "stop", stop, PATH="")
        self.assertEqual(json.loads(self.queue.read_text()), queued)
        self.assertEqual(json.loads(self.hook("codex", "stop", stop)), {})
        self.assertEqual(self.tokens(), dict(queued, hpw_ack=queued["seq"]))
        self.assertFalse(self.queue.exists())
        self.assertEqual(json.loads(self.hook("codex", "stop", stop, HERDR_PW_WORKER="")), {})

    def test_ack_survives_consumption_before_retry(self):
        self.worker("codex")
        self.declare("question", PATH="")
        pending = json.loads(self.queue.read_text())
        # The write landed and wait consumed it, but the CLI never got its reply.
        state = {"panes": {PANE: {"tokens": {"hpw_ack": pending["seq"]}}}}
        (self.root / "state.json").write_text(json.dumps(state))
        self.hook("codex", "stop", fixture("codex-stop-result.json"))
        self.assertEqual(self.tokens(), {"hpw_ack": pending["seq"]})
        self.assertFalse(self.queue.exists())
        self.declare("result")
        self.assertEqual(self.tokens()["hpw_ack"], self.tokens()["seq"])
        self.assertEqual(self.tokens()["kind"], "result")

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
        self.assertEqual(self.tokens(), {"background": "1"})
        self.hook("claude", "stop", fixture("claude-stop-result.json"))
        self.assertEqual(self.tokens(), {})

    def test_failure_replaces_declaration(self):
        self.worker()
        self.declare("result")
        self.hook("claude", "stop-failure", {"session_id": "s", "error": "rate limit"})
        facts = self.tokens()
        self.assertEqual((facts["stop"], facts["replaces"]), ("rate limit", "1"))
        self.assertTrue(facts["stop_seq"].isdigit())
        self.assertNotIn("kind", facts)
        self.assertNotIn("state_labels", self.pane())

    def test_agy_stop_and_normal_end(self):
        self.worker("agy")
        event = fixture("agy-stop.json")
        self.hook("agy", "stop", event)
        self.assertEqual(self.tokens()["transcript"], event["transcriptPath"])
        self.assertTrue(self.tokens()["transcript_seq"].isdigit())
        self.assertNotIn("stop", self.tokens())
        self.hook("agy", "stop", dict(event, terminationReason="MAX_STEPS", error="quota"))
        self.assertEqual(self.tokens()["stop"], "MAX_STEPS: quota")

    def test_old_commands_still_dispatch(self):
        self.worker()
        self.hook("claude", "stop", fixture("claude-stop-background.json"), "report.py")
        self.assertEqual(self.tokens(), {"background": "1"})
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
        self.assertEqual(self.tokens(), {"background": "1"})
        self.assertFalse((data / "results").exists())
        self.assertFalse((data / "events").exists())
