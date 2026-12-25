"""Cleanup with disposable repositories, fake herdr and isolated settings."""
import json
import os
import re
import shlex
import shutil
import subprocess
import sys

from runs_fixture import RUNS_PY, RunsCase


class CleanTest(RunsCase):
    def clean(self, wt, expected=0, **env):
        name, branch = env.pop("name", "w"), env.pop("branch", "w")
        env = dict(self.env, TABS=json.dumps(self.tabs), OPEN_WS=json.dumps(self.open_ws), **env)
        cmd = [sys.executable, RUNS_PY, "clean", "--root", self.repo, "--worktree", wt]
        result = subprocess.run(cmd + ["--name", name, "--branch", branch],
                                env=env, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, expected, result.stderr or result.stdout)
        if not result.stdout:
            self.assertTrue(result.stderr.strip())
            return {"error": result.stderr}
        return json.loads(result.stdout)

    def data_file(self, name, content):
        folder = os.path.join(self.data, "herdr-parallel-worktree")
        os.makedirs(folder, exist_ok=True)
        self.write(folder, name, json.dumps(content))

    def events(self, steps):
        self.data_file("config.json", {"events": {"pre-cleanup": steps}})

    def test_missing_clues_and_skipped_prompt_do_not_stop_cleanup(self):
        wt = self.worker(placement="tab")
        self.events([{"prompt": "Agent only"}, {"run": "test \"$HERDR_PW_BRANCH\" = w"}])
        out = self.clean(wt)
        self.assertEqual((out["agent"], out["session"], out["resume"]), (None, None, None))
        self.assertEqual([s["result"] for s in out["steps"]], ["skipped", "ok"])
        self.assertTrue(out["removed"])
        self.assertFalse(os.path.exists(wt))
        self.assertEqual(self.called("tab", "close"), [["tab", "close", "w1:t5"]])
        self.assertEqual(self.show("w")[0]["state"], "cleaned")

    def test_incomplete_owner_lookup_is_retried_before_refusing_cleanup(self):
        wt = self.worker(placement="tab")
        self.events([{"prompt": "Stop service."}, {"run": "touch after"}])
        base = {"name": "w", "agent": "claude", "pane_id": "w1:p5"}
        for missing in ({"cwd": wt, "agent_status": "unknown"}, {"agent_status": "idle"}):
            with self.subTest(missing=missing):
                out = self.clean(wt, expected=1, AGENTS=json.dumps([{**base, **missing}]))
                self.assertEqual(out["steps"][0]["result"], "failed")
                self.assertFalse(out["removed"])
                self.assertTrue(os.path.isdir(wt))
                self.assertFalse(os.path.exists(os.path.join(wt, "after")))

    def test_unknown_agent_state_fails_prompt_and_keeps_worktree(self):
        """The list and workspace queries still work; only the lookup used by the prompt fails.

        That makes the checkout otherwise removable, just like the absent-agent case.
        Check the step output as well as the untouched directory: the caller needs to know
        whether to retry the prompt or repair the checkout.
        """
        wt = self.worker()
        self.events([{"prompt": "Stop the service."}, {"run": "touch forbidden"}])
        out = self.clean(wt, expected=1, AGENT_GET_ERROR="server_unavailable")
        self.assertEqual(out["steps"][0]["result"], "failed")
        self.assertIn("server_unavailable", out["steps"][0]["error"])
        self.assertEqual(self.called("worktree", "remove"), [])
        self.assertTrue(os.path.isdir(wt))
        self.assertFalse(os.path.exists(os.path.join(wt, "forbidden")))

    def test_cleanup_uses_known_checkout_even_when_rediscovery_fails(self):
        wt = self.worker()
        # Only discovery from the linked checkout fails. The main checkout is still fully usable
        # and a clean scan alone would authorize removal.
        key = re.sub(r"[^A-Za-z0-9]", "-", self.repo)
        folder = os.path.join(self.data, "herdr-parallel-worktree", "repos", key)
        os.makedirs(folder)
        self.write(folder, "config.json", json.dumps({"events": {"pre-cleanup": [{"run": "exit 9"}]}}))
        self.block_config_probe(wt)
        out = self.clean(wt, expected=1)
        self.assertIn("exit 9", out["steps"][0]["error"])
        self.assertTrue(os.path.isdir(wt))

    def block_config_probe(self, wt):
        """Let worktree list and the scan work from the root. Fail Git's second lookup from the linked path."""
        real_git = shutil.which("git", path=self.env["PATH"])
        path = os.path.join(self.tmp, "bin", "git")
        wrapper = f"""#!/bin/sh
if [ "$2" = {shlex.quote(wt)} ]; then
    case "$3:$4" in
        rev-parse:--path-format=absolute|worktree:list) exit 1 ;;
    esac
fi
exec {shlex.quote(real_git)} "$@"
"""
        self.write(self.tmp, path, wrapper)
        os.chmod(path, 0o755)

    def test_failure_in_step_keeps_worktree_and_clues(self):
        wt = self.worker()
        self.data_file("agents.json", {"w": {"mode": "worktree", "home": wt, "agent": "codex", "session": "s1"}})
        self.events([{"name": "first", "run": "echo failed >&2; exit 9"}, {"run": "touch forbidden"}])
        out = self.clean(wt, expected=1)
        self.assertEqual((out["agent"], out["session"], out["resume"]), ("codex", "s1", "codex resume s1"))
        self.assertEqual(out["failures"][0]["stage"], "pre-cleanup")
        self.assertIn("exit 9: failed", out["steps"][0]["error"])
        self.assertFalse(out["removed"])
        self.assertTrue(os.path.isdir(wt))
        self.assertFalse(os.path.exists(os.path.join(wt, "forbidden")))
        self.assertEqual(self.called("worktree", "remove"), [])

    def test_cleanup_waits_for_prompt_and_runs_steps_in_order(self):
        wt = self.worker(placement="tab")
        agent = {"name": "w", "agent": "claude", "cwd": wt, "pane_id": "w1:p5", "agent_status": "idle",
                 "agent_session": {"value": "session-1"}}
        self.events([{"prompt": "Close the service."}, {"run": "test -f \"$HERDR_SKILLS_DATA_HOME/herdr-parallel-worktree/events/seen/w-turn.json\""}])
        out = self.clean(wt, AGENTS=json.dumps([agent]), PARTIAL_OWNER="1")
        self.assertGreaterEqual(len(self.called("agent", "get", "w")), 3)
        self.assertEqual([s["result"] for s in out["steps"]], ["ok", "ok"])
        self.assertEqual(out["session"], "session-1")
        self.assertEqual(out["resume"], "claude --resume session-1")
        self.assertEqual(self.called("agent", "prompt"), [["agent", "prompt", "w", "Close the service."]])

    def test_failure_reason_overrides_a_previous_result(self):
        """An earlier hook could publish done and a failure reason together.

        Exercise the consumer separately from the current agy hook. The event is already
        on disk during upgrades, so changing the producer cannot protect this removal.
        """
        wt = self.worker(placement="tab")
        agent = {"name": "w", "agent": "agy", "cwd": wt, "pane_id": "w1:p5", "agent_status": "idle"}
        self.events([{"prompt": "Close service."}])
        out = self.clean(wt, expected=1, AGENTS=json.dumps([agent]), TURN_REASON="MAX_STEPS: quota")
        self.assertIn("quota", out["steps"][0]["error"])
        self.assertTrue(os.path.isdir(wt))

    def test_question_fails_prompt_and_keeps_worktree(self):
        wt = self.worker(placement="tab")
        agent = {"name": "w", "agent": "claude", "cwd": wt, "pane_id": "w1:p5", "agent_status": "idle"}
        self.events([{"prompt": "Close service."}, {"run": "touch after"}])
        out = self.clean(wt, expected=1, AGENTS=json.dumps([agent]), TURN_KIND="question")
        self.assertIn("step response", out["steps"][0]["error"])
        self.assertEqual(len(out["steps"]), 1)
        self.assertFalse(os.path.exists(os.path.join(wt, "after")))

    def test_unreadable_prompt_file_keeps_worktree(self):
        wt = self.worker()
        prompt = os.path.join(self.tmp, "prompt.txt")
        with open(prompt, "wb") as f:
            f.write(b"\xff")
        self.events([{"prompt_file": prompt}])
        out = self.clean(wt, expected=1)
        self.assertFalse(out["removed"])
        self.assertIn("cannot read", out["failures"][0]["error"])
        self.assertTrue(os.path.isdir(wt))

    def test_failure_after_removal_reports_trust_error(self):
        wt = self.worker()
        self.write(self.tmp, "agy-settings.json", "invalid")
        out = self.clean(wt, expected=3)
        self.assertTrue(out["removed"])
        self.assertFalse(os.path.exists(wt))
        self.assertEqual(out["failures"][0]["stage"], "agy-trust")
        self.assertIsNone(out["agy_trust_removed"])

    def test_remove_failure_keeps_worktree_and_trust(self):
        wt = self.worker()
        self.write(self.tmp, "agy-settings.json", json.dumps({"trustedWorkspaces": [wt]}))
        out = self.clean(wt, expected=1, REMOVE_FAIL="1")
        self.assertFalse(out["removed"])
        self.assertEqual(out["failures"][0]["stage"], "remove")
        self.assertTrue(os.path.isdir(wt))
        with open(self.env["HERDR_PW_AGY_SETTINGS"]) as f:
            self.assertEqual(json.load(f)["trustedWorkspaces"], [wt])

    def test_tab_close_failure_is_reported_and_trust_removed(self):
        wt = self.worker(placement="tab")
        self.write(self.tmp, "agy-settings.json", json.dumps({"trustedWorkspaces": [wt]}))
        out = self.clean(wt, expected=3, TAB_CLOSE_FAIL="1")
        self.assertTrue(out["removed"])
        self.assertTrue(out["agy_trust_removed"])
        self.assertEqual(out["failures"][0]["stage"], "remove")

    def test_nameless_selection_still_requires_the_branch(self):
        wt = self.worker(worker_line=False, title=False, placement=None)
        self.assertIsNone(self.scan()["workers"][0]["name"])
        rejected = self.clean(wt, expected=1, name="", branch="other")
        self.assertIn("scan again", rejected["error"])
        self.assertTrue(self.clean(wt, name="")["removed"])

    def test_empty_name_checks_only_path_and_branch_when_a_name_appears(self):
        wt = self.worker()
        self.assertTrue(self.clean(wt, name="")["removed"])

    def test_stale_selection_never_runs_steps(self):
        wt = self.worker()
        self.events([{"run": "touch forbidden"}])
        for name, branch in (("other", "w"), ("w", "other")):
            out = self.clean(wt, expected=1, name=name, branch=branch)
            self.assertEqual(set(out), {"error"})  # refusal before a step is stderr only
            self.assertIn("scan again", out["error"])
        self.assertFalse(os.path.exists(os.path.join(wt, "forbidden")))
        self.assertEqual(self.called("worktree", "remove"), [])

    def test_step_changes_the_branch_and_owner(self):
        """A clean tree on the wrong branch passes every dirty-file check.

        The initial selection is valid, so a prompt or command can start normally.
        A preexisting brief for the other branch becomes current during that command.
        Re-reading only the tab record or only Git status would silently remove it.
        """
        wt = self.worker()
        self.brief("other", wt, "other")
        self.events([{"run": "git checkout -qb other"}])
        out = self.clean(wt, expected=1)
        self.assertEqual([step["result"] for step in out["steps"]], ["ok"])
        self.assertFalse(out["removed"])
        self.assertEqual(out["failures"][0]["stage"], "check")
        self.assertIn("scan again", out["failures"][0]["error"])
        self.assertEqual(self.git("branch", "--show-current", cwd=wt), "other")
        self.assertEqual(self.called("worktree", "remove"), [])

    def test_recheck_blocks_a_dirty_worktree(self):
        wt = self.worker(placement="tab")
        self.events([{"run": "touch dirty"}])
        out = self.clean(wt, expected=1)
        self.assertEqual(out["failures"][0]["stage"], "check")
        self.assertTrue(os.path.isdir(wt))

    def test_companion_tabs_go_with_owner(self):
        wt = self.worker(placement="tab")
        self.brief("reviewer", wt, "w")
        self.data_file("agents.json", {"w": {"mode": "worktree"}, "reviewer": {"mode": "tab-of"}})
        self.place("reviewer", wt, "tab", tab="w1:t6")
        out = self.clean(wt)
        self.assertEqual(out["name"], "w")
        self.assertEqual(self.called("tab", "close"), [["tab", "close", "w1:t5"], ["tab", "close", "w1:t6"]])
