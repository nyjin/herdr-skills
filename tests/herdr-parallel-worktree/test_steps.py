"""Event prompts and ordinary waits racing on simulated worker panes."""
import contextlib
import io
import json
import os
from unittest.mock import patch

import skill_paths  # noqa: F401
from hpw.deliver import steps, wait
from hpw.start import start
from hpw.state import metadata
from hpw.workers import cleanup
from start_fixture import StartFixture


class PromptTurnTest(StartFixture):
    def setUp(self):
        super().setUp()
        env = dict(self.env, HERDR_PANE_ID="caller", FAKE_HERDR_AGENT_STATUS="idle", FAKE_HERDR_PANE_STATUS="idle",
                   FAKE_HERDR_STARTED_ONLY="")
        caller = patch.dict(os.environ, env, clear=True)
        caller.start()
        self.addCleanup(caller.stop)

    def ask_while_wait_polls(self, name, pane):
        """Inject an ordinary poll after the declaration and before the step sees a settled worker."""
        metadata.publish(pane, {"kind": "question", "seq": metadata.counter()}, metadata.tokens(pane))
        self.assertIsNone(wait.poll(wait.watched([name]), {}, 0))
        self.assertIsNone(wait.poll(wait.watched(None), {}, 0))
        self.assertEqual(metadata.tokens(pane)["kind"], "question")

    def assert_released(self, name, pane):
        self.assertNotIn("kind", metadata.tokens(pane))
        metadata.publish(pane, {"kind": "result", "seq": metadata.counter()}, metadata.tokens(pane))
        metadata.update(pane, {"mark": metadata.counter(), "declaration": metadata.tokens(pane)["seq"]})
        self.assertEqual(wait.poll(wait.watched([name]), {}, 0)["kind"], "result")

    def test_pre_cleanup_question_belongs_to_the_step(self):
        name, pane = "w", "wf1:p1"
        self.write_state({"panes": {pane: {"agent": "claude", "agent_status": "idle"}}})
        metadata.mark_worker(pane, name=name, agent="claude", mode="worktree", model=None, effort=None,
                             orchestrator="caller")
        metadata.update(pane, {"hpw_cursor": "t0"})
        worker = {"name": name, "root": self.repo, "worktree": self.repo, "branch": "feature"}
        out = {"agent": "claude", "steps": [], "failures": []}
        self.config({"events": {"pre-cleanup": [{"prompt": "Stop service?"}]}})

        def send(*_):
            since = steps.now_ms()
            self.ask_while_wait_polls(name, pane)
            return since

        with patch.object(cleanup, "cleanup_blocked", return_value=([], None)), \
             patch.object(cleanup, "own_agent", return_value={"agent_status": "idle"}), \
             patch.object(steps, "send_prompt", side_effect=send), patch.object(cleanup, "remove_worker") as remove:
            cleanup.checked_cleanup(worker, out, 1000, None)
        remove.assert_not_called()
        self.assertIn("question", out["failures"][0]["error"])
        self.assertNotIn("settled", metadata.live()[name]["cursor"])
        self.assert_released(name, pane)

    def test_first_post_start_prompt_is_reserved_before_launch(self):
        self.config({"events": {"post-start": [{"prompt": "Check readiness."}]}})
        os.environ["FAKE_HERDR_STARTED_ONLY"] = "1"
        original = start.start_agent

        def start_and_ask(args, agent, pane, argv):
            outcome = original(args, agent, pane, argv)
            self.ask_while_wait_polls(args.name, pane)
            return outcome

        with patch.object(start, "start_agent", side_effect=start_and_ask), \
             patch.object(start.signal, "signal"), contextlib.redirect_stdout(io.StringIO()) as stream:
            code = start.main(["--name", "w", "--summary", "Task", "--brief", self.brief("w"),
                               "--dir", self.repo])
        out = json.loads(stream.getvalue())
        self.assertEqual(code, 4)
        self.assertIn("question", out["failed_step"]["error"])
        self.assertFalse(out["task_sent"])
        self.assert_released("w", out["pane"])
