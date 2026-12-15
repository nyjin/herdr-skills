"""Tests for scripts/runs.py, the workers derived from the briefs, git and herdr, with a temporary DATA_DIR,
throwaway git repositories and a fake `herdr` on PATH. Nothing here touches the real data folder or a real worktree.
Run from the repo root: python3 -m unittest discover -s skills/herdr-parallel-worktree/tests -v
"""
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")
RUNS_PY = os.path.join(SCRIPTS, "runs.py")
sys.path.insert(0, HERE)
import brief_files  # noqa: E402

# A fake herdr: logs every call to $CALLS. `worktree list --cwd R` lists R's real linked worktrees, open as the
# workspace $OPEN_WS ({path: workspace}) names. $TABS ([{"tab_id", "label", "cwd", "agent_status", "focused"}], pane
# `<ws>:p<n>` for tab `<ws>:t<n>`) answers `tab list`, `pane list` and `tab get`; `workspace get` reports $WS_STATUS
# (default idle), per workspace $WS_STATUS_MAP ({workspace: status or null}), focused when listed in $FOCUSED_WS.
# `agent list` reports $AGENTS. $HERDR_DOWN makes every call print something that is not JSON.
FAKE_HERDR = r"""#!/usr/bin/env python3
import json, os, subprocess, sys
args = sys.argv[1:]
with open(os.environ["CALLS"], "a") as f:
    f.write(json.dumps(args) + "\n")
if os.environ.get("HERDR_DOWN"):
    print("herdr: cannot connect to the server"); sys.exit(1)
def out(result):
    print(json.dumps({"id": "x", "result": result})); sys.exit(0)
def err(code):
    print(json.dumps({"id": "x", "error": {"code": code}}), file=sys.stderr); sys.exit(1)
cmd = args[:2]
tabs = json.loads(os.environ.get("TABS") or "[]")
pane = lambda t: t["tab_id"].replace(":t", ":p")
if cmd == ["tab", "get"]:
    t = next((t for t in tabs if t["tab_id"] == args[2]), None)
    if not t:
        err("tab_not_found")
    out({"tab": {"tab_id": t["tab_id"], "label": t["label"], "agent_status": t.get("agent_status", "idle"),
                 "focused": t.get("focused", False)}})
if cmd == ["tab", "list"]:
    out({"tabs": [{"tab_id": t["tab_id"], "label": t["label"]} for t in tabs]})
if cmd == ["pane", "list"]:
    out({"panes": [{"pane_id": pane(t), "tab_id": t["tab_id"], "workspace_id": t["tab_id"].split(":")[0],
                    "cwd": t["cwd"]} for t in tabs]})
if cmd == ["workspace", "get"]:
    by_ws = json.loads(os.environ.get("WS_STATUS_MAP") or "{}")
    status = by_ws[args[2]] if args[2] in by_ws else os.environ.get("WS_STATUS", "idle")
    out({"workspace": {"workspace_id": args[2], "agent_status": status,
                       "focused": args[2] in os.environ.get("FOCUSED_WS", "").split()}})
if cmd == ["agent", "list"]:   # $AGENTS: [{"pane_id", "tab_id", "workspace_id", "cwd", "agent_status", "name"?}]
    out({"agents": json.loads(os.environ.get("AGENTS") or "[]")})
if cmd == ["worktree", "list"]:
    root = args[args.index("--cwd") + 1]
    listed = subprocess.run(["git", "-C", root, "worktree", "list", "--porcelain"], capture_output=True, text=True)
    paths = [l[len("worktree "):] for l in listed.stdout.splitlines() if l.startswith("worktree ")]
    open_ws = json.loads(os.environ.get("OPEN_WS") or "{}")
    out({"worktrees": [{"path": p, "is_linked_worktree": i > 0, "open_workspace_id": open_ws.get(p)}
                       for i, p in enumerate(paths)]})
err("unsupported")
"""


class RunsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        bin_dir = os.path.join(self.tmp, "bin")
        os.makedirs(bin_dir)
        with open(os.path.join(bin_dir, "herdr"), "w") as f:
            f.write(FAKE_HERDR.replace("/usr/bin/env python3", sys.executable, 1))
        os.chmod(os.path.join(bin_dir, "herdr"), 0o755)
        self.calls_file = os.path.join(self.tmp, "calls.jsonl")
        empty = os.path.join(self.tmp, "gitconfig")
        with open(empty, "w") as f:
            f.write("[core]\n\tlogAllRefUpdates = true\n")
        self.data = os.path.join(self.tmp, "data")
        self.env = dict(os.environ, HERDR_SKILLS_DATA_HOME=self.data, CALLS=self.calls_file,
                        PATH=bin_dir + os.pathsep + os.environ["PATH"], GIT_CONFIG_GLOBAL=empty,
                        GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                        GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t", HOME=self.tmp)
        for k in ("HERDR_DOWN", "WS_STATUS", "WS_STATUS_MAP", "FOCUSED_WS", "TABS", "OPEN_WS", "AGENTS",
                  "CLAUDE_CONFIG_DIR", "CODEX_HOME"):
            self.env.pop(k, None)
        self.tabs, self.open_ws = [], {}
        self.repo = self.make_repo("repo")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # --- helpers -------------------------------------------------------------------------------------------------

    def runs(self, *args, ok=True, tabs=(), **env):
        env = dict(self.env, TABS=json.dumps(self.tabs + list(tabs)), OPEN_WS=json.dumps(self.open_ws), **env)
        r = subprocess.run([sys.executable, RUNS_PY, *args], capture_output=True, text=True, env=env)
        if ok:
            self.assertEqual(r.returncode, 0, r.stderr)
            return json.loads(r.stdout)
        self.assertNotEqual(r.returncode, 0)
        return r.stderr

    def git(self, *args, cwd=None, **env):
        return subprocess.run(["git", "-C", cwd or self.repo, *args], capture_output=True, text=True, check=True,
                              env=dict(self.env, **env)).stdout.strip()

    def make_repo(self, name):
        path = os.path.join(self.tmp, name)
        subprocess.run(["git", "init", "-q", "-b", "main", path], check=True, env=self.env)
        self.write(path, "a", "a\n")
        self.git("add", "a", cwd=path)
        self.git("commit", "-q", "-m", "init", cwd=path)
        return path

    def write(self, cwd, path, text):
        with open(os.path.join(cwd, path), "w") as f:
            f.write(text)

    def commit(self, cwd, path, text, msg=None, **env):
        self.write(cwd, path, text)
        self.git("add", path, cwd=cwd)
        self.git("commit", "-q", "-m", msg or f"change {path}", cwd=cwd, **env)
        return self.git("rev-parse", "HEAD", cwd=cwd)

    def brief(self, name, wt, branch, **kw):
        return brief_files.write_brief(self.data, name, wt, branch, **kw)

    def place(self, name, wt, placement, **where):
        """Place a worker in herdr: its workspace (`workspace`, default w1, with its tab `<workspace>:t1`), a tab
        (`tab`, default `<workspace>:t5`) or nowhere (None)."""
        workspace = where.get("workspace", "w1")
        if placement == "workspace":
            self.open_ws[wt] = workspace
            self.tabs.append({"tab_id": f"{workspace}:t1", "label": name, "cwd": wt})
        elif placement == "tab":
            self.tabs.append({"tab_id": where.get("tab") or f"{workspace}:t5", "label": name, "cwd": wt})

    def worker(self, name="w", repo=None, placement="workspace", **kw):
        """A linked worktree on a new branch `name` from `start` (default main), named by a brief unless
        `brief=False` (other keywords go to the brief), placed by place() (`workspace`, `tab`)."""
        repo = repo or self.repo
        wt = os.path.join(self.tmp, f"{os.path.basename(repo)}-{name}")
        self.git("worktree", "add", "-q", "-b", name, wt, kw.pop("start", "main"), cwd=repo)
        where = {k: kw.pop(k) for k in ("workspace", "tab") if k in kw}
        if kw.pop("brief", True):
            self.brief(name, wt, name, **kw)
        self.place(name, wt, placement, **where)
        return wt

    def scan(self, *args, **env):
        return self.runs("scan", *(args or ("--root", self.repo)), **env)

    def show(self, name=None, **env):
        return self.runs("show", "--root", self.repo, *(["--name", name] if name else []), **env)

    def entry(self, name="w", *args, **env):
        out = self.scan(*args, **env)
        hits = [w for w in out["workers"] if w["name"] == name]
        self.assertEqual(len(hits), 1, out)
        return hits[0]

    def called(self, *prefix):
        if not os.path.exists(self.calls_file):
            return []
        with open(self.calls_file) as f:
            calls = [json.loads(line) for line in f if line.strip()]
        return [c for c in calls if c[:len(prefix)] == list(prefix)]

    def remove(self, wt, repo=None):
        self.git("worktree", "remove", wt, cwd=repo)
        self.open_ws.pop(wt, None)
        self.tabs = [t for t in self.tabs if t["cwd"] != wt]

    def no_subcommand(self, sub):
        r = subprocess.run([sys.executable, RUNS_PY, sub, "--root", self.repo, "--name", "w"], capture_output=True,
                           text=True, env=self.env)
        return r.returncode != 0 and "invalid choice" in r.stderr

    # --- the derived view across states (show, and the scan entry) ---------------------------------------------

    def test_open_with_its_workspace(self):
        wt = self.worker(summary="Fix the `flaky` test")
        [s] = self.show("w")
        self.assertEqual({k: s[k] for k in ("name", "names", "state", "worktree", "branch", "placement", "workspace",
                                            "pane", "summary", "root")},
                         {"name": "w", "names": ["w"], "state": "open", "worktree": wt, "branch": "w",
                          "placement": "workspace", "workspace": "w1", "pane": "w1:p1",
                          "summary": "Fix the `flaky` test", "root": self.repo})
        e = self.entry()
        self.assertEqual((e["cleanable"], e["remove_command"], e["placement"]),
                         (True, "herdr worktree remove --workspace w1", "workspace"))

    def test_open_with_its_workspace_closed(self):
        wt = self.worker(placement=None)
        [s] = self.show("w")
        self.assertEqual((s["state"], s["placement"], s["workspace"], s["pane"]), ("open", None, None, None))
        e = self.entry()
        self.assertEqual((e["cleanable"], e["remove_command"], e["agent_status"]),
                         (True, f"git -C {self.repo} worktree remove {wt}", None))
        self.assertEqual(self.called("workspace", "get"), [])

    def test_open_as_a_tab(self):
        wt = self.worker(placement="tab", tab="w9:t5")
        [s] = self.show("w")
        self.assertEqual((s["placement"], s["workspace"], s["pane"]), ("tab", "w9", "w9:p5"))
        e = self.entry()
        self.assertEqual((e["placement"], e["tab"], e["cleanable"]), ("tab", "w9:t5", True))
        self.assertEqual(e["remove_command"], f"git -C {self.repo} worktree remove {wt} && herdr tab close w9:t5")

    def test_worktree_gone_with_the_branch_kept_is_cleaned(self):
        wt = self.worker()
        self.remove(wt)
        [s] = self.show("w")
        self.assertEqual((s["state"], s["worktree"], s["branch"], s["placement"]), ("cleaned", wt, "w", None))
        out = self.scan()
        self.assertEqual((out["workers"], out["untracked_worktrees"]), ([], []))

    def test_worktree_and_branch_gone_is_nothing(self):
        wt = self.worker()
        self.remove(wt)
        self.git("branch", "-D", "w")
        self.assertEqual(self.show("w"), [])
        self.assertEqual(self.scan()["workers"], [])

    def test_two_briefs_naming_one_worktree(self):
        wt = self.worker("p-impl", placement="tab", mtime=1)
        self.brief("p-rev", wt, "p-impl", mtime=2)                     # a --tab-of tab beside it
        self.tabs.append({"tab_id": "w1:t7", "label": "p-rev", "cwd": os.path.join(wt, "sub")})
        os.makedirs(os.path.join(wt, "sub"))
        with open(os.path.join(self.data, "herdr-parallel-worktree", "agents.json"), "w") as f:
            json.dump({"p-rev": {"name": "p-rev", "mode": "tab-of", "home": wt}}, f)
        [e] = self.scan()["workers"]
        self.assertEqual((e["name"], e["names"]), ("p-impl", ["p-impl", "p-rev"]))
        self.assertEqual(e["remove_command"],
                         f"git -C {self.repo} worktree remove {wt} && herdr tab close w1:t5 && herdr tab close w1:t7")
        self.assertEqual([s["name"] for s in self.show("p-rev")], ["p-impl"])   # found by either name

    def test_a_brief_without_a_worktree_line_names_nothing(self):
        wt = self.worker(brief=False, placement=None)
        brief_files.write_brief(self.data, "w")                         # no Environment line
        out = self.scan()
        self.assertEqual(out["workers"], [])
        self.assertEqual(out["untracked_worktrees"], [{"root": self.repo, "path": wt, "branch": "w"}])

    def test_a_linked_worktree_no_brief_names_is_untracked(self):
        wt = self.worker(brief=False)
        out = self.scan()
        self.assertEqual((out["workers"], out["untracked_worktrees"]),
                         ([], [{"root": self.repo, "path": wt, "branch": "w"}]))
        self.assertEqual(self.show(), [])

    def test_a_dir_workers_brief_is_never_a_candidate(self):
        wt = self.worker(brief=False, placement=None)
        brief_files.write_brief(self.data, "d", workdir=wt)
        out = self.scan()
        self.assertEqual((out["workers"], [u["path"] for u in out["untracked_worktrees"]]), ([], [wt]))

    def test_a_cleaned_workers_brief_never_claims_a_later_worktree_at_its_path(self):
        wt = self.worker("old", placement=None)
        self.remove(wt)
        self.git("worktree", "add", "-q", "-b", "new", wt, "main")       # the same path, another branch
        out = self.scan()
        self.assertEqual((out["workers"], out["untracked_worktrees"]),
                         ([], [{"root": self.repo, "path": wt, "branch": "new"}]))
        self.assertEqual(self.show("old"), [])                          # not open, and its path is taken
        self.git("checkout", "-q", "--detach", cwd=wt)                   # nor while no branch is checked out
        self.assertEqual(self.scan()["workers"], [])

    def test_a_brief_without_a_worker_line_goes_by_its_title(self):
        self.worker("t", worker_line=False, file="renamed-later.md")
        self.assertEqual(self.entry("t")["name"], "t")
        self.worker("u", worker_line=False, title=False, placement=None)
        out = self.scan()
        nameless = [w for w in out["workers"] if w["name"] is None]
        self.assertEqual([(w["names"], w["branch"], w["summary"]) for w in nameless], [([], "u", None)])

    def test_a_brief_outside_the_briefs_folder_is_not_read(self):
        wt = self.worker(brief=False)
        self.brief("w", wt, "w", folder=os.path.join(self.tmp, "elsewhere"))
        self.brief("w", wt, "w", folder=os.path.join(brief_files.briefs_dir(self.data), "plan"))
        out = self.scan()
        self.assertEqual((out["workers"], [u["path"] for u in out["untracked_worktrees"]]), ([], [wt]))

    def test_an_agent_under_another_name_in_the_worktree(self):
        wt = self.worker()
        agents = json.dumps([{"pane_id": "w9:p3", "tab_id": "w9:t3", "workspace_id": "w9", "name": "writer",
                              "agent": "codex", "agent_status": "working", "cwd": wt}])
        e = self.entry(AGENTS=agents)
        self.assertEqual((e["cleanable"], e["blockers"]), (False, ["writer is working in its worktree"]))
        [s] = self.show("w", AGENTS=agents)
        self.assertEqual(s["agent"], "codex")                           # herdr's agent in the worktree

    # --- base and from_branch from the reflog ---------------------------------------------------------------------

    def source(self, name="w"):
        [s] = self.show(name)
        return s["base"], s["from_branch"]

    def test_reflog_with_a_branch_name(self):
        self.git("branch", "dev")
        dev = self.commit(self.repo, "d", "d\n")                        # main moves on; dev stays behind
        self.git("branch", "-f", "dev", "HEAD~1")
        self.worker(start="dev")
        self.assertEqual(self.source(), (self.git("rev-parse", "dev"), "dev"))
        self.assertNotEqual(dev, self.git("rev-parse", "dev"))

    def test_reflog_with_a_commit_or_head(self):
        sha = self.git("rev-parse", "main")
        self.worker("c", start=sha)
        self.assertEqual(self.source("c"), (sha, "main"))               # a commit names no branch: the default
        self.worker("h", start="HEAD")
        self.assertEqual(self.source("h"), (sha, "main"))

    def test_no_reflog_falls_back_to_the_default_branch(self):
        wt = self.worker()
        own = self.commit(wt, "f", "1\n")
        self.git("reflog", "expire", "--expire=all", "--all")
        self.assertEqual(self.source(), (self.git("merge-base", "main", "w"), "main"))
        self.assertNotEqual(own, self.source()[0])
        self.git("merge", "-q", "--no-ff", "--no-edit", "w")             # merged: the merge-base is the tip itself
        self.assertEqual(self.source(), (None, "main"))
        self.assertEqual(self.entry()["work"]["state"], "merged")

    def test_the_default_branch_is_origin_head_first(self):
        self.git("branch", "trunk")
        self.git("update-ref", "refs/remotes/origin/trunk", "trunk")
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
        self.worker("c", start=self.git("rev-parse", "main"))
        self.assertEqual(self.source("c")[1], "trunk")

    # --- cleanup -------------------------------------------------------------------------------------------------

    def test_remove_command_quotes_paths_and_ids(self):
        repo = self.make_repo("my repo")
        wt = self.worker("q", repo=repo, placement="tab", tab="w 1:t5")
        [e] = self.scan("--root", repo)["workers"]
        self.assertEqual(shlex.split(e["remove_command"]),
                         ["git", "-C", repo, "worktree", "remove", wt, "&&", "herdr", "tab", "close", "w 1:t5"])
        self.open_ws[wt] = "w;1"
        [e] = self.scan("--root", repo)["workers"]
        self.assertEqual(shlex.split(e["remove_command"]), ["herdr", "worktree", "remove", "--workspace", "w;1"])

    @staticmethod
    def cleanup_text():
        with open(os.path.join(os.path.dirname(HERE), "references", "cleanup.md")) as f:
            return f.read()

    def test_cleanup_reads_only_keys_the_scan_prints_and_its_table_names_them(self):
        import re
        text = self.cleanup_text()
        self.worker("t", placement="tab")
        self.worker("w")
        out = self.scan()
        entry = {k for w in out["workers"] for k in w}
        sub = {f"{k}.{s}" for w in out["workers"] for k in ("work", "ignored") for s in w[k]}
        read = set(re.findall(r"`([a-z_]+(?:\.[a-z_]+)?)`", text))
        table = text[text.index("| Field | Meaning |"):text.index("`work.state` is the first")]
        in_table = set(re.findall(r"`([a-z_]+)`", table))
        self.assertEqual((in_table & (entry | set(out))) - entry, set())   # nothing the table names is missing
        self.assertEqual((read & entry) - in_table, set())                  # every entry key it reads is described
        self.assertEqual({r for r in read if r.split(".")[0] in ("work", "ignored") and "." in r} - sub, set())
        self.assertTrue({"workers", "open_elsewhere", "untracked_worktrees"} <= set(out) & read)

    def test_the_marking_subcommands_are_gone(self):
        for sub in ("add", "mark-cleaned", "mark-open", "relocate"):
            with self.subTest(sub=sub):
                self.assertTrue(self.no_subcommand(sub))

    def test_agy_trust_goes_by_path_at_cleanup(self):
        agy = os.path.join(self.tmp, "agy-settings.json")
        with open(agy, "w") as f:
            json.dump({"model": "m", "trustedWorkspaces": ["/x", "/w/a"]}, f)
        trust = [sys.executable, os.path.join(SCRIPTS, "agy_trust.py"), "remove"]
        env = dict(self.env, HERDR_PW_AGY_SETTINGS=agy)
        for path, removed in (("/w/a", True), ("/w/a", False), ("/w/b", False)):
            r = subprocess.run(trust + [path], capture_output=True, text=True, env=env)
            self.assertEqual((r.returncode, json.loads(r.stdout)), (0, {"removed": removed}), r.stderr)
        with open(agy) as f:
            self.assertEqual(json.load(f), {"model": "m", "trustedWorkspaces": ["/x"]})
        gone = dict(env, HERDR_PW_AGY_SETTINGS=os.path.join(self.tmp, "none", "settings.json"))
        r = subprocess.run(trust + ["/w/a"], capture_output=True, text=True, env=gone)
        self.assertEqual(json.loads(r.stdout), {"removed": False})
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "none")))   # no folder made for nothing

    # --- which repositories --------------------------------------------------------------------------------------

    def test_scan_needs_root_or_all(self):
        self.assertIn("--root", self.runs("scan", ok=False))
        self.assertIn("not allowed with", self.runs("scan", "--root", self.repo, "--all", ok=False))

    def test_scan_root_lists_its_repository_and_counts_the_others(self):
        other = self.make_repo("other")
        self.worker("a1", workspace="wa")
        self.worker("b1", repo=other, workspace="wb1")
        self.worker("b2", repo=other, workspace="wb2")
        self.remove(self.worker("b3", repo=other, workspace="wb3"), other)      # cleaned workers are not open
        out = self.scan()
        self.assertEqual([w["name"] for w in out["workers"]], ["a1"])
        self.assertEqual(out["open_elsewhere"], 2)
        out = self.scan("--all")
        self.assertEqual(sorted((w["name"], w["root"]) for w in out["workers"]),
                         [("a1", self.repo), ("b1", other), ("b2", other)])
        self.assertEqual(out["open_elsewhere"], 0)

    def test_scan_from_a_linked_worktree_lists_the_main_checkouts_workers(self):
        orch = self.linked()
        self.worker("a1")
        other = self.make_repo("other")
        self.worker("b1", repo=other, workspace="wb")
        out = self.scan("--root", orch)
        self.assertEqual([(w["name"], w["root"]) for w in out["workers"]], [("a1", self.repo)])
        self.assertEqual(out["open_elsewhere"], 1)
        self.assertEqual([w["name"] for w in self.runs("show", "--root", orch)], ["a1"])

    def test_scan_all_skips_a_repository_that_is_gone(self):
        other = self.make_repo("other")
        self.worker("b1", repo=other, workspace="wb")
        self.worker("a1")
        shutil.rmtree(other)
        shutil.rmtree(os.path.join(self.tmp, "other-b1"))
        self.assertEqual([w["name"] for w in self.scan("--all")["workers"]], ["a1"])

    # --- the repository, by its main checkout --------------------------------------------------------------------

    def linked(self, name="orch"):
        """A linked worktree of self.repo on a new branch, like an orchestrator session working in one."""
        wt = os.path.join(self.tmp, name)
        self.git("worktree", "add", "-q", "-b", name, wt, "main")
        return wt

    def test_root_names_the_main_checkout_and_the_checkout(self):
        orch = self.linked()
        os.makedirs(os.path.join(orch, "sub"))
        self.assertEqual(self.runs("root", "--path", os.path.join(orch, "sub")),
                         {"root": self.repo, "checkout": orch})
        self.assertEqual(self.runs("root", "--path", self.repo), {"root": self.repo, "checkout": self.repo})

    def test_a_root_that_is_gone_is_not_its_parent_repository(self):
        # a missing path inside a checkout is not that checkout
        gone = os.path.join(self.repo, ".worktrees", "gone")
        self.assertIn("not a git repository", self.runs("show", "--root", gone, ok=False))
        self.assertIn("not a git repository", self.runs("root", "--path", os.path.join(self.tmp, "bin"), ok=False))

    def test_a_bare_repository_has_no_root(self):
        bare, bwt = os.path.join(self.tmp, "bare.git"), os.path.join(self.tmp, "bwt")
        subprocess.run(["git", "clone", "-q", "--bare", self.repo, bare], check=True, env=self.env)
        self.git("worktree", "add", "-q", bwt, "main", cwd=bare)
        for path in (bwt, bare):
            for cmd in (("root", "--path", path), ("show", "--root", path), ("scan", "--root", path)):
                with self.subTest(cmd=cmd):
                    self.assertIn("bare repository", self.runs(*cmd, ok=False))

    def test_separate_git_dir_keeps_the_helpers_answers(self):
        # owners.main_checkout_of: the main checkout names itself; from its linked worktree git lists the git
        # directory as the main worktree, so there is no main checkout to name
        sep, sepdir = os.path.join(self.tmp, "sep"), os.path.join(self.tmp, "sep.gitdir")
        subprocess.run(["git", "init", "-q", "-b", "main", "--separate-git-dir", sepdir, sep], check=True,
                       env=self.env)
        self.commit(sep, "a", "a\n")
        sepwt = os.path.join(self.tmp, "sepwt")
        self.git("worktree", "add", "-q", "-b", "s", sepwt, cwd=sep)
        self.assertEqual(self.runs("root", "--path", sep), {"root": sep, "checkout": sep})
        self.assertIn("cannot tell the main checkout", self.runs("root", "--path", sepwt, ok=False))

    def work(self, name="w", *args):
        return self.entry(name, *args)["work"]

    def test_work_no_commits(self):
        self.worker()
        e = self.entry()
        self.assertEqual((e["work"]["state"], e["work"]["text"], e["work"]["commits"]), ("no_commits", "no commits", 0))
        self.assertEqual(e["last_activity"], e["created_at"])
        self.assertTrue(e["cleanable"])

    def test_work_merged(self):
        wt = self.worker()
        self.commit(wt, "f", "1\n")
        self.git("merge", "-q", "--no-ff", "--no-edit", "w")
        w = self.work()
        self.assertEqual((w["state"], w["into"], w["text"]), ("merged", "main", "merged into main"))

    def test_work_merged_into_origin_only(self):
        origin = os.path.join(self.tmp, "origin.git")
        subprocess.run(["git", "init", "-q", "--bare", origin], check=True, env=self.env)
        self.git("remote", "add", "origin", origin)
        self.git("push", "-q", "origin", "main")
        wt = self.worker()
        self.commit(wt, "f", "1\n")
        self.git("push", "-q", "origin", "w:main")                     # merged on the remote; local main is behind
        w = self.work()
        self.assertEqual((w["state"], w["into"], w["pushed"]), ("merged", "origin/main", False))

    def test_work_cherry_picked(self):
        wt = self.worker()
        self.commit(wt, "f1", "1\n")
        self.commit(wt, "f2", "2\n")
        self.commit(self.repo, "z", "z\n")                             # main moved on
        self.git("cherry-pick", "w~1", "w")
        w = self.work()
        self.assertEqual((w["state"], w["into"], w["text"], w["commits"]),
                         ("same_patches", "main", "in main by patch (cherry-pick or rebase)", 2))

    def test_work_one_commit_squash_is_by_patch(self):
        wt = self.worker()
        self.commit(wt, "f1", "1\n")
        self.git("merge", "-q", "--squash", "w")
        self.git("commit", "-q", "-m", "squash")
        self.assertEqual(self.work()["state"], "same_patches")

    def squash(self):
        wt = self.worker()
        self.commit(wt, "f1", "1\n")
        self.commit(wt, "f2", "2\n")
        self.commit(self.repo, "z", "z\n")
        self.git("merge", "-q", "--squash", "w")
        self.git("commit", "-q", "-m", "squash")
        return wt

    def test_work_squash_merged_is_by_content(self):
        self.squash()
        w = self.work()
        self.assertEqual((w["state"], w["into"], w["text"]),
                         ("same_content", "main", "in main by content (squash merge)"))

    def test_work_squash_then_main_changed_the_file(self):
        self.squash()
        self.commit(self.repo, "f1", "changed later\n")
        w = self.work()
        self.assertEqual((w["state"], w["text"]), ("not_merged", "not merged (2 commits)"))

    def test_work_cherry_picked_then_main_merged_back(self):
        # git cherry sees the picked copies on the branch side now and prints "+"; the content still matches
        wt = self.worker()
        self.commit(wt, "f1", "1\n")
        self.commit(wt, "f2", "2\n")
        self.commit(self.repo, "z", "z\n")
        self.git("cherry-pick", "w~1", "w")
        self.git("merge", "-q", "--no-edit", "main", cwd=wt)
        self.assertEqual(self.work()["state"], "same_content")

    def test_work_empty_commits_are_not_claimed_by_content(self):
        wt = self.worker()
        self.git("commit", "-q", "--allow-empty", "-m", "nothing", cwd=wt)
        w = self.work()
        self.assertEqual((w["state"], w["text"]), ("not_merged", "not merged (1 commit)"))

    def test_work_pushed_not_merged(self):
        origin = os.path.join(self.tmp, "origin.git")
        subprocess.run(["git", "init", "-q", "--bare", origin], check=True, env=self.env)
        self.git("remote", "add", "origin", origin)
        wt = self.worker()
        self.commit(wt, "f", "1\n")
        self.git("push", "-q", "origin", "w")
        w = self.work()
        self.assertEqual((w["state"], w["text"], w["pushed"]), ("pushed", "pushed, not merged", True))
        self.commit(wt, "g", "2\n")                                     # one commit not pushed
        w = self.work()
        self.assertEqual((w["state"], w["text"], w["pushed"]), ("not_merged", "not merged (2 commits)", False))

    def test_work_not_merged_is_cleanable(self):
        wt = self.worker()
        self.commit(wt, "f1", "1\n", GIT_COMMITTER_DATE="2026-10-12T10:00:00+09:00")
        self.commit(wt, "f2", "2\n", GIT_COMMITTER_DATE="2026-10-12T11:30:00+09:00")
        e = self.entry()
        self.assertEqual((e["work"]["state"], e["work"]["commits"], e["work"]["text"]),
                         ("not_merged", 2, "not merged (2 commits)"))
        self.assertEqual(e["last_activity"], "2026-10-12T11:30:00+09:00")
        self.assertEqual((e["cleanable"], e["blockers"]), (True, []))
        self.assertEqual(e["remove_command"], "herdr worktree remove --workspace w1")

    def test_work_partly_cherry_picked_is_not_merged(self):
        wt = self.worker()
        self.commit(wt, "f1", "1\n")
        self.commit(wt, "f2", "2\n")
        self.commit(self.repo, "z", "z\n")                             # so the pick is a new commit, not w~1
        self.git("cherry-pick", "w~1")
        self.assertEqual(self.work()["text"], "not merged (2 commits)")

    # --- what blocks cleanup -------------------------------------------------------------------------------------

    def test_working_or_blocked_worker_is_not_cleanable(self):
        self.worker()
        for status in ("working", "blocked"):
            with self.subTest(status=status):
                e = self.entry(WS_STATUS=status)
                self.assertEqual((e["cleanable"], e["blockers"], e["agent_status"]), (False, [status], status))

    def test_viewed_workspace_is_not_cleanable(self):
        self.worker()
        e = self.entry(FOCUSED_WS="w1")
        self.assertEqual(e["blockers"], ["user is viewing its workspace"])

    def test_uncommitted_changes_block(self):
        wt = self.worker()
        self.write(wt, "a", "edited\n")
        self.write(wt, "new", "x\n")
        self.assertEqual(self.entry()["blockers"], ["2 uncommitted changes"])
        os.remove(os.path.join(wt, "new"))
        self.assertEqual(self.entry()["blockers"], ["1 uncommitted change"])

    def test_git_status_failure_blocks(self):
        wt = self.worker()
        with open(os.path.join(wt, ".git"), "w") as f:
            f.write("gitdir: /nonexistent\n")                       # git cannot read this checkout any more
        self.assertEqual(self.entry()["blockers"], ["git status failed"])

    def test_a_detached_worktree_is_no_longer_a_worker(self):
        # mid-rebase or checked out by hand: untracked, so never removed with commits only its HEAD holds
        wt = self.worker()
        self.git("checkout", "-q", "--detach", cwd=wt)
        self.commit(wt, "f", "1\n")
        out = self.scan()
        self.assertEqual((out["workers"], out["untracked_worktrees"]),
                         ([], [{"root": self.repo, "path": wt, "branch": None}]))

    def test_herdr_unavailable_blocks(self):
        self.worker()
        e = self.entry(HERDR_DOWN="1")
        self.assertEqual(e["blockers"], ["herdr could not be queried (herdr_unavailable)"])
        self.assertEqual((e["cleanable"], e["remove_command"]), (False, None))
        self.assertEqual(e["work"]["state"], "no_commits")              # git facts are still reported

    def agents(self, wt, *specs):
        """$AGENTS for herdr's agent list: (pane, status, cwd) each, the pane's tab and workspace from its id."""
        return json.dumps([{"pane_id": p, "tab_id": p.replace(":p", ":t"), "workspace_id": p.split(":")[0],
                            "agent_status": st, "cwd": cwd, "foreground_cwd": cwd} for p, st, cwd in specs])

    def test_an_agent_the_briefs_do_not_name_working_in_the_worktree_blocks(self):
        # another session's agent in this worktree: its directory would be pulled away
        wt = self.worker()
        os.makedirs(os.path.join(wt, "sub"))
        mine = [{"tab_id": "w9:t3", "label": "notes", "cwd": self.tmp}]
        for status, blocks in (("working", True), ("blocked", True), ("idle", False), ("done", False)):
            with self.subTest(status=status):
                e = self.entry(tabs=mine, AGENTS=self.agents(wt, ("w9:p3", status, os.path.join(wt, "sub"))))
                self.assertEqual(e["blockers"], [f"notes is {status} in its worktree"] if blocks else [])
        e = self.entry(AGENTS=self.agents(wt, ("w9:p4", "working", wt)))
        self.assertEqual(e["blockers"], ["pane w9:p4 is working in its worktree"])
        e = self.entry(AGENTS=self.agents(wt, ("w9:p3", "working", self.tmp),        # elsewhere
                                          ("w9:p4", "working", wt + "-other")))      # a sibling, not inside
        self.assertTrue(e["cleanable"], e)

    def test_agents_the_worker_already_judged_are_not_counted_again(self):
        wt = self.worker()
        # the worker's own pane is its workspace's status; another agent in that workspace is named on its own
        e = self.entry(WS_STATUS="working", AGENTS=self.agents(wt, ("w1:p1", "working", wt)))
        self.assertEqual(e["blockers"], ["working"])
        e = self.entry(WS_STATUS="working", AGENTS=self.agents(wt, ("w1:p1", "working", wt), ("w1:p2", "working", wt)))
        self.assertEqual(e["blockers"], ["working", "pane w1:p2 is working in its worktree"])
        # a tab worker's own tab and its plan's reviewer tab are judged by their tabs
        twt = self.plan()
        rev = [{"tab_id": "w1:t7", "label": "p-rev", "cwd": twt}]
        c = self.entry("p-impl", tabs=rev, AGENTS=self.agents(twt, ("w1:p5", "working", twt), ("w1:p7", "working", twt)))
        self.assertEqual((c["cleanable"], c["blockers"]), (True, []))

    def test_herdr_listing_failure_blocks_like_any_herdr_failure(self):
        wt = self.worker()
        e = self.entry(AGENTS="not json")
        self.assertEqual((e["cleanable"], e["remove_command"]), (False, None))
        self.assertEqual(len(e["blockers"]), 1, e)
        self.assertTrue(e["blockers"][0].startswith("herdr could not be queried"), e)
        self.assertTrue(os.path.isdir(wt))

    # --- what goes with the worktree -----------------------------------------------------------------------------

    def test_ignored_files_are_reported_not_blocking(self):
        # the worker's own notes in ignored files go with the worktree; caches are counted apart so they don't
        # bury them, and untracked files that are not ignored stay an "uncommitted change" blocker
        self.commit(self.repo, ".gitignore", ".superpowers/\n.env\n*.md\n__pycache__/\n.venv/\nnode_modules/\n")
        self.commit(self.repo, "m.py", "x\n")
        wt = self.worker()
        self.assertEqual(self.entry()["ignored"],
                         {"files": 0, "bytes": 0, "paths": [], "caches": [], "text": None})
        for path, text in ((".superpowers/sdd/ledger.md", "0123456789"), (".superpowers/sdd/node_modules/x", "y"),
                           (".env", "abc"), ("café.md", "e"), ("__pycache__/m.pyc", "c"), (".venv/lib/y", "d")):
            os.makedirs(os.path.dirname(os.path.join(wt, path)), exist_ok=True)
            self.write(wt, path, text)
        e = self.entry()
        self.assertEqual((e["cleanable"], e["blockers"]), (True, []))
        ig = e["ignored"]
        self.assertEqual((ig["files"], ig["bytes"]), (3, 14))
        self.assertEqual(sorted(ig["paths"]), [".env", ".superpowers/", "café.md"])
        self.assertEqual(sorted(ig["caches"]), [".superpowers/sdd/node_modules/", ".venv/", "__pycache__/"])
        self.assertRegex(ig["text"], r"^3 ignored files \(14 B\): ")
        self.write(wt, "new.txt", "x\n")
        self.assertEqual(self.entry()["blockers"], ["1 uncommitted change"])

    def test_scan_sorts_by_status(self):
        # the cleanup list shows done first, then working, then idle, then anything else; creation order within one
        statuses = {"a": "idle", "b": "blocked", "c": "done", "d": "working", "e": None, "f": "done", "g": "idle"}
        for name in statuses:
            self.worker(name, workspace=f"ws-{name}")
        out = self.scan(WS_STATUS_MAP=json.dumps({f"ws-{n}": s for n, s in statuses.items()}))
        got = [(w["name"], w["agent_status"]) for w in out["workers"]]
        self.assertEqual([s for _, s in got], ["done", "done", "working", "idle", "idle", "blocked", None])

    def test_scan_all_sorts_across_repositories(self):
        other = self.make_repo("other")
        self.worker("a1", workspace="wa")
        self.worker("b1", repo=other, workspace="wb")
        out = self.scan("--all", WS_STATUS_MAP=json.dumps({"wa": "idle", "wb": "done"}))
        self.assertEqual([w["name"] for w in out["workers"]], ["b1", "a1"])

    # --- tab workers ---------------------------------------------------------------------------------------------

    def test_scan_tab_worker_is_judged_by_its_tab(self):
        self.worker("t1", placement="tab")
        c = self.entry("t1")
        self.assertTrue(c["cleanable"], c)
        self.assertEqual((c["placement"], c["tab"]), ("tab", "w1:t5"))
        self.assertEqual(self.called("workspace", "get"), [])

    def test_scan_never_closes_a_tab_that_does_not_carry_a_workers_name(self):
        # a tab labelled otherwise (an id reused after a herdr restart, or a tab the user took over) is neither
        # judged nor closed
        wt = self.worker("t1", placement=None)
        c = self.entry("t1", tabs=[{"tab_id": "w1:t5", "label": "notes", "cwd": wt, "focused": True}])
        self.assertEqual((c["remove_command"], c["placement"], c["cleanable"]),
                         (f"git -C {self.repo} worktree remove {wt}", None, True))

    def test_scan_focused_tab_is_kept(self):
        self.worker("t1", placement=None)
        wt = os.path.join(self.tmp, "repo-t1")
        c = self.entry("t1", tabs=[{"tab_id": "w1:t5", "label": "t1", "cwd": wt, "focused": True}])
        self.assertEqual((c["cleanable"], c["blockers"]), (False, ["user is viewing its tab"]))

    def plan_tabs(self, wt, status="idle", focused=False):
        return [
            {"tab_id": "w1:t7", "label": "p-rev", "cwd": os.path.join(wt, "sub"), "agent_status": status,
             "focused": focused},                                                  # the plan's reviewer tab
            {"tab_id": "w1:t8", "label": "notes", "cwd": wt, "agent_status": "idle"},   # the user's own tab
            {"tab_id": "w1:t9", "label": "p-rev", "cwd": self.tmp, "agent_status": "idle"},  # elsewhere
        ]

    def plan(self):
        wt = self.worker("p-impl", placement="tab", mtime=1)
        self.brief("p-rev", wt, "p-impl", mtime=2)
        os.makedirs(os.path.join(wt, "sub"))
        with open(os.path.join(self.data, "herdr-parallel-worktree", "agents.json"), "w") as f:
            json.dump({"p-rev": {"name": "p-rev", "mode": "tab-of", "home": wt}}, f)
        return wt

    def test_scan_tab_plan_keeps_a_working_reviewer_tab(self):
        wt = self.plan()
        for status, focused, reason in (("working", False, "p-rev is working"),
                                        ("blocked", False, "p-rev is blocked"),
                                        ("idle", True, "user is viewing p-rev")):
            with self.subTest(status=status, focused=focused):
                c = self.entry("p-impl", tabs=self.plan_tabs(wt, status, focused))
                self.assertEqual((c["cleanable"], c["blockers"]), (False, [reason]))

    def test_scan_tab_plan_closes_its_reviewer_tab_too(self):
        wt = self.plan()
        c = self.entry("p-impl", tabs=self.plan_tabs(wt))
        self.assertEqual(c["remove_command"],
                         f"git -C {self.repo} worktree remove {wt} && herdr tab close w1:t5 && herdr tab close w1:t7")


if __name__ == "__main__":
    unittest.main()
