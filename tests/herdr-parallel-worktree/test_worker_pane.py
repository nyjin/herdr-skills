"""Tests for scripts/worker-pane.py, with a scripted fake `herdr` on PATH.
Run from the repo root: python3 -m unittest discover -s tests/herdr-parallel-worktree -v
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from pure_support import PureCase
from skill_paths import SKILL_DIR

SCRIPT = os.path.join(SKILL_DIR, "scripts", "worker-pane.py")

# Answers come from $FAKE/plan.json: {"logs": [[...], [...]], "ready": [false, true]}. Each `plugin log list`
# pops the next logs snapshot (the last one repeats), each `pane process-info` the next readiness ("ready_by"
# holds a pane id's fixed readiness). The root tab w1:t1 holds "root_panes" panes, w1:p1 among them, with cwd
# /wt; `pane split` adds w1:p2 and closing w1:p1 removes one. "late_logs" replace "logs" once the split ran;
# "root_vanishes" closes w1:p1 by itself at the split.
FAKE = r'''#!/usr/bin/env python3
import json, os, sys
d = os.environ["FAKE"]
args = sys.argv[1:]
with open(os.path.join(d, "calls.jsonl"), "a") as f:
    f.write(json.dumps(args) + "\n")
with open(os.path.join(d, "plan.json")) as f:
    plan = json.load(f)
def pop(key):
    seq = plan[key]
    v = seq.pop(0) if len(seq) > 1 else seq[0]
    with open(os.path.join(d, "plan.json"), "w") as f:
        json.dump(plan, f)
    return v
if args[:3] == ["plugin", "log", "list"]:
    logs = plan["late_logs"] if plan.get("split") and "late_logs" in plan else pop("logs")
    if logs == "unsupported":   # a herdr without plugin logs: clap rejects the subcommand
        print("error: unrecognized subcommand 'plugin'", file=sys.stderr); sys.exit(2)
    if logs == "error":
        print(json.dumps({"error": {"code": "server_unavailable"}}), file=sys.stderr); sys.exit(1)
    print(json.dumps({"result": {"logs": logs}})); sys.exit(0)
if args[:2] == ["tab", "create"]:
    if plan.get("tab_error"):
        print(json.dumps({"error": {"code": "workspace_not_found"}}), file=sys.stderr); sys.exit(1)
    print(json.dumps({"result": {"tab": {"tab_id": "w1:t9"}, "root_pane": {"pane_id": "w1:p9"}}})); sys.exit(0)
def fail(key):
    if plan.get(key):
        print(json.dumps({"error": {"code": key}}), file=sys.stderr); sys.exit(1)
def ok(result):
    with open(os.path.join(d, "plan.json"), "w") as f:
        json.dump(plan, f)
    print(json.dumps({"result": result})); sys.exit(0)
if args[:2] == ["tab", "get"]:
    ok({"tab": {"tab_id": args[2], "workspace_id": "w1", "label": "1", "pane_count": plan["root_panes"]}})
if args[:2] == ["pane", "get"]:
    if args[2] in (plan.get("gone"), plan.get("gone_new") and "w1:p2"):
        print(json.dumps({"error": {"code": "pane_not_found"}}), file=sys.stderr); sys.exit(1)
    pane = {"pane_id": args[2], "tab_id": "w1:t1", "workspace_id": "w1", "cwd": "/wt", "agent_status": "unknown"}
    if plan.get("agent"):
        pane["agent"] = plan["agent"]
    ok({"pane": pane})
if args[:2] == ["pane", "split"]:
    fail("split_error")
    plan["split"] = True
    if plan.get("root_vanishes"):
        plan["gone"] = "w1:p1"
    else:
        plan["root_panes"] += 1
    ok({"pane": {"pane_id": "w1:p2", "tab_id": "w1:t1", "workspace_id": "w1"}})
if args[:2] == ["pane", "close"]:
    fail("close_error")
    plan["root_panes"] -= 1
    ok({"type": "pane_closed", "pane_id": args[2], "workspace_id": "w1"})
if args[:2] == ["tab", "rename"]:
    fail("rename_error")
    ok({"type": "tab_renamed", "tab_id": args[2], "label": args[3]})
if args[:2] == ["pane", "process-info"]:
    pane = args[args.index("--pane") + 1]
    ready = pop("ready") if pane not in plan.get("ready_by", {}) else plan["ready_by"][pane][0]   # true: only the shell; "hook": a prompt hook in the shell's group; false: a program
    procs = [{"pid": 10, "name": "zsh"}] + ([{"pid": 12, "name": "mise"}] if ready == "hook" else [])
    print(json.dumps({"result": {"process_info": {"shell_pid": 10, "foreground_process_group_id": 11 if ready is False else 10,
                                                  "foreground_processes": procs if ready is not False else [{"pid": 11, "name": "claude"}]}}}))
    sys.exit(0)
print(json.dumps({"error": {"code": "unsupported"}}), file=sys.stderr); sys.exit(1)
'''


from hpw.start import worker_pane as worker


class PaneDecisionTest(PureCase):
    def test_place_unfit_boundaries(self):
        with tempfile.TemporaryDirectory() as worktree:
            link = os.path.join(worktree, "link")
            os.symlink(worktree, link)
            tab = {"workspace_id": "w", "pane_count": 1}
            pane = {"tab_id": "t", "workspace_id": "w", "cwd": link, "agent": ""}
            for tab_change, pane_change, reason in [
                ({}, {}, None),
                ({"workspace_id": "other"}, {}, "tab-changed"),
                ({"pane_count": 2}, {"agent": "codex"}, "tab-changed"),
                ({}, {"tab_id": "other"}, "pane-changed"),
                ({}, {"workspace_id": "other"}, "pane-changed"),
                ({}, {"cwd": os.path.dirname(worktree), "agent": "codex"}, "pane-changed"),
                ({}, {"agent": "codex"}, "agent-running"),
            ]:
                with self.subTest(tab=tab_change, pane=pane_change):
                    self.assertEqual(worker.place_unfit(tab | tab_change, pane | pane_change, "w", "t", worktree), reason)

    def test_undo_choice_lost(self):
        self.assertEqual(worker.undo_choice(False, False), "lost")
        self.assertEqual(worker.undo_choice(False, True), "lost")

    def test_undo_choice_keep(self):
        self.assertEqual(worker.undo_choice(True, False), "keep")

    def test_undo_choice_close(self):
        self.assertEqual(worker.undo_choice(True, True), "close")

    def test_undo_choice_skips_root_check_when_lost(self):
        with patch.object(worker, "pane_exists", return_value=False), patch.object(worker, "root_remains") as remains:
            self.assertEqual(worker.undo_split(None, "new", "root-changed", True), (None, "root-changed", False))
            remains.assert_not_called()


def log(plugin, status, started=2000, event="worktree.created"):
    return {"plugin_id": plugin, "event": event, "status": status, "started_unix_ms": started,
            "finished_unix_ms": None if status == "running" else started + 500}


class WorkerPaneTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        bin_dir = os.path.join(self.tmp, "bin")
        os.makedirs(bin_dir)
        with open(os.path.join(bin_dir, "herdr"), "w") as f:
            f.write(FAKE)
        os.chmod(os.path.join(bin_dir, "herdr"), 0o755)
        self.env = dict(os.environ, FAKE=self.tmp, PATH=bin_dir + os.pathsep + os.environ["PATH"])

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # Each fake `herdr` call starts a Python process: ~30 ms idle, past 400 ms on a loaded machine. A test that must
    # settle gets a timeout no machine reaches; only a test that waits for the timeout itself passes a short one.
    def run_script(self, logs, ready=(True,), tab_error=False, timeout_ms=30000, root=False, home=None, **plan):
        with open(os.path.join(self.tmp, "plan.json"), "w") as f:
            json.dump({"logs": logs, "ready": list(ready), "tab_error": tab_error, "root_panes": 1, **plan}, f)
        extra = (["--root-tab", "w1:t1", "--root-pane", "w1:p1"] if root else []) + \
            (["--home", home] if home is not None else [])
        r = subprocess.run([sys.executable, SCRIPT, "--workspace", "w1", "--worktree", "/wt", "--name", "proj-1",
                            "--since", "1000", "--poll-ms", "10", "--quiet-ms", "50", "--timeout-ms", str(timeout_ms),
                            *extra], capture_output=True, text=True, env=self.env, check=False)
        return r.returncode, json.loads(r.stdout) if r.stdout.strip() else None, r.stderr

    def calls(self):
        with open(os.path.join(self.tmp, "calls.jsonl")) as f:
            return [json.loads(line) for line in f]

    def tab_create(self):
        return [c for c in self.calls() if c[:2] == ["tab", "create"]]

    def test_waits_for_running_handlers_then_creates_the_tab(self):
        rc, out, err = self.run_script([[log("a", "running"), log("b", "running")],
                                        [log("a", "succeeded"), log("b", "running")],
                                        [log("a", "succeeded"), log("b", "failed")]])
        self.assertEqual(rc, 0, err)
        self.assertTrue(out["settled"])
        self.assertEqual(out["pane"], "w1:p9")
        self.assertEqual(sorted(h["plugin"] for h in out["handlers"]), ["a", "b"])
        names = [c[:3] if c[0] == "plugin" else c[:2] for c in self.calls()]
        self.assertLess(max(i for i, c in enumerate(names) if c == ["plugin", "log", "list"]),
                        names.index(["tab", "create"]))

    def test_a_handler_that_appears_after_another_finished_is_waited_for(self):
        # two plugins: the first finishes before the second shows up in the log
        rc, out, err = self.run_script([[log("a", "succeeded")],
                                        [log("a", "succeeded"), log("b", "running")],
                                        [log("a", "succeeded"), log("b", "running")],
                                        [log("a", "succeeded"), log("b", "succeeded")]])
        self.assertEqual(rc, 0, err)
        self.assertTrue(out["settled"])
        self.assertEqual(sorted(h["plugin"] for h in out["handlers"]), ["a", "b"])

    def test_older_herdr_without_plugin_logs_has_nothing_to_wait_for(self):
        rc, out, err = self.run_script(["unsupported"])
        self.assertEqual(rc, 0, err)
        self.assertTrue(out["settled"])
        self.assertEqual(out["handlers"], [])

    def test_a_failing_log_query_is_not_read_as_no_plugins(self):
        rc, out, err = self.run_script(["error"], timeout_ms=400)
        self.assertEqual(rc, 0, err)
        self.assertFalse(out["settled"])
        self.assertIn("server_unavailable", out["log_error"])
        self.assertEqual(len(self.tab_create()), 1)

    def test_a_passing_log_error_does_not_stick(self):
        rc, out, err = self.run_script(["error", [log("a", "succeeded")]])
        self.assertEqual(rc, 0, err)
        self.assertTrue(out["settled"])
        self.assertIsNone(out["log_error"])

    def test_tab_carries_the_worker_variable_cwd_and_label(self):
        rc, _out, err = self.run_script([[log("a", "succeeded")]])
        self.assertEqual(rc, 0, err)
        tab = self.tab_create()[0]
        self.assertIn("HERDR_PW_WORKER=proj-1", tab)
        self.assertIn("HERDR_PW_DIR=/wt", tab)
        self.assertEqual(tab[tab.index("--workspace") + 1], "w1")
        self.assertEqual(tab[tab.index("--cwd") + 1], "/wt")
        self.assertEqual(tab[tab.index("--label") + 1], "proj-1")
        self.assertIn("--no-focus", tab)

    def test_home_variable_set_empty_or_absent(self):
        # the hooks' own worktree for the worker: its worktree, none (a tab beside another worker), or not set
        for home, want in (("/wt", "HERDR_PW_HOME=/wt"), ("", "HERDR_PW_HOME="), (None, None)):
            with self.subTest(home=home):
                open(os.path.join(self.tmp, "calls.jsonl"), "w").close()
                rc, _, err = self.run_script([[log("a", "succeeded")]], home=home)
                self.assertEqual(rc, 0, err)
                env = [v for c in self.tab_create() for v in c if v.startswith("HERDR_PW_HOME")]
                self.assertEqual(env, [want] if want else [])

    def test_a_data_home_reaches_the_workers_hooks(self):
        # the worker's hooks read the same config as start.py: a HERDR_SKILLS_DATA_HOME set for start.py goes along
        self.env["HERDR_SKILLS_DATA_HOME"] = "/d"
        for root in (False, True):
            with self.subTest(root=root):
                rc, _, err = self.run_script([[]] if root else [[log("a", "succeeded")]], root=root)
                self.assertEqual(rc, 0, err)
                made = (self.called("pane", "split") if root else self.tab_create())[-1]
                self.assertIn("HERDR_SKILLS_DATA_HOME=/d", made)

    def test_no_plugins_settles_after_the_quiet_window(self):
        rc, out, err = self.run_script([[]])
        self.assertEqual(rc, 0, err)
        self.assertTrue(out["settled"])
        self.assertEqual(out["handlers"], [])

    def test_ignores_handlers_from_before_since_and_other_events(self):
        rc, out, err = self.run_script([[log("old", "running", started=500), log("x", "running", event="tab.focused")]])
        self.assertEqual(rc, 0, err)
        self.assertEqual(out["handlers"], [])

    def test_counts_worktree_opened_too(self):
        rc, out, err = self.run_script([[log("a", "running", event="worktree.opened")],
                                        [log("a", "succeeded", event="worktree.opened")]])
        self.assertEqual(rc, 0, err)
        self.assertEqual([h["plugin"] for h in out["handlers"]], ["a"])

    def test_timeout_still_creates_the_tab_and_names_the_running_handler(self):
        rc, out, err = self.run_script([[log("slow", "running")]], timeout_ms=400)
        self.assertEqual(rc, 0, err)
        self.assertFalse(out["settled"])
        self.assertEqual(out["still_running"], ["slow"])
        self.assertEqual(len(self.tab_create()), 1)

    def test_waits_until_the_new_shell_is_idle_twice_in_a_row(self):
        rc, out, err = self.run_script([[]], (False, True, False, True, True))
        self.assertEqual(rc, 0, err)
        self.assertTrue(out["shell_ready"])
        self.assertEqual(sum(c[:2] == ["pane", "process-info"] for c in self.calls()), 5)

    def test_a_prompt_hook_in_the_shells_group_is_not_idle(self):
        # `mise` from the prompt hook shares the shell's group, and herdr then answers agent_pane_busy
        rc, out, err = self.run_script([[]], ("hook", "hook", True, True))
        self.assertEqual(rc, 0, err)
        self.assertTrue(out["shell_ready"])
        self.assertEqual(sum(c[:2] == ["pane", "process-info"] for c in self.calls()), 4)

    def test_shell_never_ready_is_reported_not_hidden(self):
        rc, out, err = self.run_script([[]], (False,), timeout_ms=400)
        self.assertEqual(rc, 0, err)
        self.assertFalse(out["shell_ready"])

    def called(self, *prefix):
        return [c for c in self.calls() if c[:len(prefix)] == list(prefix)]

    def assert_new_tab(self, out, reason):
        self.assertEqual((out["tab"], out["pane"], out["reused_root_tab"], out["reuse_skipped"]),
                         ("w1:t9", "w1:p9", False, reason))
        self.assertEqual(self.called("pane", "close", "w1:p1"), [])

    def test_no_plugin_reacted_and_an_idle_root_shell_reuses_the_root_tab(self):
        rc, out, err = self.run_script([[]], root=True)
        self.assertEqual(rc, 0, err)
        self.assertEqual((out["tab"], out["pane"], out["reused_root_tab"], out["reuse_skipped"], out["shell_ready"]),
                         ("w1:t1", "w1:p2", True, None, True))
        split = self.called("pane", "split")[0]
        self.assertEqual(split[2], "w1:p1")
        self.assertIn("HERDR_PW_DIR=/wt", split)
        self.assertIn("HERDR_PW_WORKER=proj-1", split)
        self.assertEqual(split[split.index("--cwd") + 1], "/wt")
        self.assertEqual(self.tab_create(), [])
        names = [c[:3] for c in self.calls() if c[:2] in (["pane", "split"], ["pane", "close"], ["tab", "rename"])]
        self.assertEqual(names, [["pane", "split", "w1:p1"], ["pane", "close", "w1:p1"],
                                 ["tab", "rename", "w1:t1"]])
        self.assertEqual(self.called("tab", "rename")[0][3], "proj-1")

    def test_a_plugin_that_reacted_keeps_the_root_tab(self):
        rc, out, err = self.run_script([[log("a", "succeeded")]], root=True)
        self.assertEqual(rc, 0, err)
        self.assert_new_tab(out, "plugins-reacted")
        self.assertEqual(self.called("pane", "split"), [])

    def test_without_root_ids_a_tab_is_created(self):
        rc, out, err = self.run_script([[]])
        self.assertEqual(rc, 0, err)
        self.assert_new_tab(out, "not-offered")

    def test_no_plugin_log_is_not_evidence_that_no_plugin_reacted(self):
        rc, out, err = self.run_script(["unsupported"], root=True)
        self.assertEqual(rc, 0, err)
        self.assert_new_tab(out, "no-plugin-log")

    def test_a_busy_root_pane_keeps_the_root_tab(self):
        rc, out, err = self.run_script([[]], root=True, ready_by={"w1:p1": [False]}, timeout_ms=400)
        self.assertEqual(rc, 0, err)
        self.assert_new_tab(out, "shell-busy")
        self.assertEqual(self.called("pane", "split"), [])

    def test_a_handler_of_any_other_event_keeps_the_root_tab(self):
        # a plugin may lay out a new workspace on workspace.created, which the settle wait does not watch
        rc, out, err = self.run_script([[log("a", "succeeded", event="workspace.created")]], root=True)
        self.assertEqual(rc, 0, err)
        self.assert_new_tab(out, "plugins-reacted")

    def test_a_handler_that_appears_after_the_split_keeps_the_root_pane(self):
        rc, out, err = self.run_script([[]], root=True, late_logs=[log("a", "running", started=10**13,
                                                                        event="workspace.created")])
        self.assertEqual(rc, 0, err)
        self.assert_new_tab(out, "root-changed")
        self.assertEqual(self.called("pane", "close"), [["pane", "close", "w1:p2"]])

    def test_a_root_pane_that_went_away_leaves_the_new_pane_as_the_worker(self):
        # closing the new pane then would close the tab's last pane
        rc, out, err = self.run_script([[]], root=True, root_vanishes=True)
        self.assertEqual(rc, 0, err)
        self.assertEqual((out["tab"], out["pane"], out["reused_root_tab"], out["shell_ready"]),
                         ("w1:t1", "w1:p2", True, True))
        self.assertEqual(self.called("pane", "close"), [])
        self.assertEqual(self.tab_create(), [])

    def test_a_new_pane_that_never_got_ready_is_closed_and_a_tab_created(self):
        rc, out, err = self.run_script([[]], root=True, ready_by={"w1:p2": [False]}, timeout_ms=400)
        self.assertEqual(rc, 0, err)
        self.assert_new_tab(out, "new-shell-not-ready")
        self.assertEqual(self.called("pane", "close"), [["pane", "close", "w1:p2"]])

    def test_a_new_pane_that_vanished_is_not_taken_for_the_worker(self):
        # the root pane is alone again: it must not be renamed as the worker's tab
        rc, out, err = self.run_script([[]], root=True, ready_by={"w1:p2": [False]}, gone_new=True,
                                       root_vanishes=False, timeout_ms=400)
        self.assertEqual(rc, 0, err)
        self.assert_new_tab(out, "new-shell-not-ready")
        self.assertEqual(self.called("tab", "rename"), [])

    def test_a_failed_close_of_the_root_pane_falls_back(self):
        rc, out, err = self.run_script([[]], root=True, close_error=True)
        self.assertEqual(rc, 0, err)
        self.assertEqual((out["tab"], out["reuse_skipped"]), ("w1:t9", "close-failed"))
        self.assertEqual(self.called("tab", "rename"), [])

    def test_pane_events_from_the_split_itself_do_not_count(self):
        rc, out, err = self.run_script([[]], root=True, late_logs=[log("a", "succeeded", started=10**13,
                                                                        event="pane.created")])
        self.assertEqual(rc, 0, err)
        self.assertTrue(out["reused_root_tab"])

    def test_a_failed_rename_keeps_the_reused_pane(self):
        rc, out, err = self.run_script([[]], root=True, rename_error=True)
        self.assertEqual(rc, 0, err)
        self.assertEqual((out["tab"], out["pane"], out["reused_root_tab"], out["reuse_skipped"]),
                         ("w1:t1", "w1:p2", True, "rename-failed"))
        self.assertEqual(self.tab_create(), [])

    def test_a_root_tab_with_two_panes_is_kept(self):
        rc, out, err = self.run_script([[]], root=True, root_panes=2)
        self.assertEqual(rc, 0, err)
        self.assert_new_tab(out, "tab-changed")

    def test_a_failed_split_falls_back_to_a_new_tab(self):
        rc, out, err = self.run_script([[]], root=True, split_error=True)
        self.assertEqual(rc, 0, err)
        self.assert_new_tab(out, "split-failed")

    def test_herdr_error_on_tab_create_fails(self):
        rc, _out, err = self.run_script([[]], tab_error=True)
        self.assertEqual(rc, 1)
        self.assertIn("workspace_not_found", err)


if __name__ == "__main__":
    unittest.main()
