"""Unit tests for scripts/hpw/state/owners.py. Run from the repo root:
uv run --no-project --python 3.15 python -m unittest discover -s tests/herdr-parallel-worktree
"""
import os
import subprocess
import tempfile
import unittest

import brief_files
import skill_paths  # noqa: F401
from hpw.state import owners

# A fake layout: repo R (main checkout /r, linked worktrees /w/a /w/b /w/ab), repo S (main /s, linked /x/s1).
PROBE = {top: owners.Checkout(*info) for top, info in {
    "/r": ("/r/.git", "/r/.git", "/r"),
    "/w/a": ("/r/.git/worktrees/a", "/r/.git", "/w/a"),
    "/w/ab": ("/r/.git/worktrees/ab", "/r/.git", "/w/ab"),
    "/w/b": ("/r/.git/worktrees/b", "/r/.git", "/w/b"),
    "/w/b/sub": ("/r/.git/modules/sub", "/r/.git/modules/sub", "/w/b/sub"),   # a submodule inside /w/b
    "/s": ("/s/.git", "/s/.git", "/s"),
    "/x/s1": ("/s/.git/worktrees/s1", "/s/.git", "/x/s1"),
}.items()}


def fake_probe(path):
    best = None
    for top, info in PROBE.items():
        if (path == top or path.startswith(top + "/")) and (best is None or len(top) > len(best[0])):
            best = (top, info)
    return best[1] if best else None


def owner(path):
    return owners.owner_of(path, fake_probe, writer_common="/r/.git", writer_main="/r", realpath=lambda p: p)


class OwnerTest(unittest.TestCase):
    def test_three_kinds(self):
        self.assertEqual(owner("/w/b/f.py"), ("none", None, "/w/b"))
        self.assertEqual(owner("/r/f.py"), ("main-checkout", None, "/r"))
        self.assertIsNone(owner("/tmp/f.py"))

    def test_path_boundary(self):
        self.assertEqual(owner("/w/ab/f.py"), ("none", None, "/w/ab"))   # not worktree a

    def test_submodule_inside_a_worktree_is_another_repository(self):
        self.assertIsNone(owner("/w/b/sub/f.c"))

    def test_other_repos_are_out_of_scope(self):
        self.assertIsNone(owner("/s/f.py"))       # another repo's main checkout
        self.assertIsNone(owner("/x/s1/f.py"))    # another repo's linked worktree

    def test_new_file_path_is_normalised(self):
        self.assertEqual(owner("/w/a/../b/new/f.py"), ("none", None, "/w/b"))


class BriefTest(unittest.TestCase):
    def setUp(self):
        self.data = tempfile.mkdtemp()
        self.env = {"HERDR_SKILLS_DATA_HOME": self.data}

    def tearDown(self):
        subprocess.run(["rm", "-rf", self.data], check=False)

    def test_legacy_modes_and_latest_home(self):
        for line in ("- Worktree: `/w`", "- Working directory: `/d`"):
            for tail in ("", "You are a read-only worker", "- Mode: `unknown`"):
                with self.subTest(line=line, tail=tail):
                    path = os.path.join(self.data, "w.md")
                    with open(path, "w") as f:
                        f.write(f"# [w] Task\n## Environment\n{line}\n\n{tail}")
                    brief = owners.read_brief(path, include_tabs=True)
                    self.assertEqual((brief["mode"], brief["agent"]), (None, None))
        with open(path, "w") as f:
            f.write("# [w] Task\n## Environment\n- Working directory: `/d` (no branch)\n"
                    "- Mode: `read-only`\n- Agent: `agy`")
        brief = owners.read_brief(path, include_tabs=True)
        self.assertEqual((brief["mode"], brief["agent"], brief["workdir"]), ("tab-of", "agy", "/d"))

    def test_latest_skips_a_newer_title_without_a_home(self):
        from unittest.mock import patch
        brief = brief_files.write_brief(self.data, "w", "/shared", "topic")
        with open(brief, "a") as f:
            f.write("You are a read-only worker.\n")
        os.utime(brief, (1, 1))
        ticket = os.path.join(brief_files.briefs_dir(self.data), "ticket.md")
        with open(ticket, "w") as f:
            f.write("# [w] Ticket\n")
        os.utime(ticket, (2, 2))
        with patch.dict(os.environ, self.env):
            latest = owners.latest("w")
            self.assertEqual((latest["home"], latest["mode"]), ("/shared", None))

    def test_latest_ignores_dispatch_drafts(self):
        from unittest.mock import patch

        from hpw.hooks import route

        for name in ("api", "dispatch", "dispatch-api"):
            with self.subTest(name=name), patch.dict(os.environ, self.env):
                home = f"/assigned/{name}"
                brief_files.write_brief(self.data, name, home, "topic", mtime=1)
                prompt = f"# [{name}] Task\n## Environment\n- Worktree: `/other`"
                draft = route.save_draft(self.env, name, {"prompt": prompt})
                self.assertTrue(draft)
                self.assertTrue(owners.named(home, self.env))
                self.assertEqual(owners.latest(name)["home"], home)
                self.assertIsNone(owners.read_brief(draft, include_tabs=True))

    def test_latest_by_worker(self):
        from unittest.mock import patch
        brief_files.write_brief(self.data, "w", "/old", "a", mtime=1)
        brief_files.write_brief(self.data, "w", workdir="/new", file="later.md", mtime=2)
        brief_files.write_brief(self.data, "ww", "/other", "b", mtime=3)
        with patch.dict(os.environ, self.env):
            self.assertEqual(owners.latest("w")["home"], "/new")
            self.assertEqual(owners.latest("ww")["home"], "/other")
            self.assertIsNone(owners.latest("missing"))

    def test_worker_overrides_title(self):
        lines = ["# [old] Task", "## Environment", "- Worker: `new`"]
        self.assertEqual(owners.brief_worker(lines), "new")
        self.assertEqual(owners.brief_worker(lines[:1]), "old")

    def test_worker_line_title_or_no_name(self):
        brief_files.write_brief(self.data, "a", "/w/a", "a", summary="Fix a")
        brief_files.write_brief(self.data, "b", "/w/b", "b", worker_line=False, file="other-name.md")
        brief_files.write_brief(self.data, "c", "/w/c", "c", worker_line=False, title=False)
        got = {b["worktree"]: (b["name"], b["summary"], b["branch"]) for b in owners.worktree_briefs(self.env)}
        self.assertEqual(got, {"/w/a": ("a", "Fix a", "a"), "/w/b": ("b", "Do the task", "b"),
                               "/w/c": (None, None, "c")})

    def test_only_worktree_briefs_directly_in_the_folder(self):
        brief_files.write_brief(self.data, "d", workdir="/d")                       # a --dir worker
        brief_files.write_brief(self.data, "n")                                       # no Environment line
        brief_files.write_brief(self.data, "p", "/w/p", "p",
                                folder=os.path.join(brief_files.briefs_dir(self.data), "plan"))
        with open(os.path.join(brief_files.briefs_dir(self.data), "notes.txt"), "w") as f:
            f.write("- Worktree: `/w/x` (branch `x`)\n")
        self.assertEqual(owners.worktree_briefs(self.env), [])
        self.assertEqual(owners.worktree_briefs({"HERDR_SKILLS_DATA_HOME": "/nonexistent"}), [])

    def test_a_worktree_line_outside_environment_does_not_count(self):
        path = brief_files.write_brief(self.data, "a")
        with open(path, "a") as f:
            f.write("## Notes\n\n- Worktree: `/w/a` (branch `a`)\n")
        self.assertEqual(owners.worktree_briefs(self.env), [])

    def test_naming_needs_the_branch_on_the_line(self):
        briefs = [brief_files.write_brief(self.data, n, "/w/a", br, mtime=t)
                  for n, br, t in (("old", "x", 1), ("a", "a", 2), ("nobranch", None, 3))]
        self.assertTrue(briefs)
        found = owners.worktree_briefs(self.env)
        self.assertEqual([b["name"] for b in owners.naming(found, "/w/a", "a", lambda p: p)], ["a"])
        self.assertEqual(owners.naming(found, "/w/a", None, lambda p: p), [])        # detached

    def test_main_name_prefers_explicit_owners_then_the_oldest_unmarked_worker(self):
        for first, second, expected in ((None, None, "impl"), (None, "worktree", "rev"), (None, "dir", "rev"),
                                        (None, "tab-of", "impl"), ("tab-of", "tab-of", "rev"),
                                        ("worktree", None, "impl"), ("worktree", "worktree", "rev")):
            with self.subTest(first=first, second=second):
                briefs = [{"name": "impl", "mode": first}, {"name": "rev", "mode": second}]
                self.assertEqual(owners.main_name(briefs), expected)
        self.assertIsNone(owners.main_name([]))

    def test_unmarked_names_use_their_first_brief_for_seniority(self):
        briefs = [{"name": "a", "mode": None}, {"name": "b", "mode": None}, {"name": "a", "mode": None}]
        self.assertEqual(owners.main_name(briefs), "a")
        briefs[-1]["mode"] = "tab-of"
        self.assertEqual(owners.main_name(briefs), "b")

    def test_newest_mode_of_each_name(self):
        briefs = [{"name": "a", "mode": "worktree"}, {"name": "b", "mode": "worktree"},
                  {"name": "a", "mode": "tab-of"}]
        self.assertEqual(owners.main_name(briefs), "b")
        briefs[1]["mode"] = "tab-of"
        self.assertEqual(owners.main_name(briefs), "a")


class WorktreeListTest(unittest.TestCase):
    def test_parse_porcelain_z(self):
        data = ("worktree /r\0HEAD 1111\0branch refs/heads/main\0\0"
                "worktree /w/a\0HEAD 2222\0detached\0locked\0\0"
                "worktree /w/gone\0HEAD 3333\0branch refs/heads/g\0prunable gitdir file points to non-existent location\0\0")
        got = owners.parse_worktree_list_z(data)
        self.assertEqual([e["path"] for e in got], ["/r", "/w/a", "/w/gone"])
        self.assertTrue(got[2]["prunable"])
        self.assertFalse(got[0]["bare"])
        self.assertEqual([e["branch"] for e in got], ["main", None, "g"])

    def test_parse_bare(self):
        got = owners.parse_worktree_list_z("worktree /bare.git\0bare\0\0worktree /w/a\0HEAD 1\0branch refs/heads/a\0\0")
        self.assertTrue(got[0]["bare"])

    def test_empty_or_garbage(self):
        self.assertEqual(owners.parse_worktree_list_z(""), [])
        self.assertEqual(owners.parse_worktree_list_z("\0\0junk\0"), [])


class RealGitTest(unittest.TestCase):
    """Real repositories: plain, --separate-git-dir, and a bare repository with a linked worktree."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()   # unresolved /var/... on macOS on purpose
        g = ["git", "-c", "user.email=t@example.com", "-c", "user.name=t"]

        def sh(*args):
            subprocess.run(list(args), check=True, capture_output=True)

        cls.repo, cls.wt = os.path.join(cls.tmp, "repo"), os.path.join(cls.tmp, "wt")
        sh("git", "init", "-q", cls.repo)
        sh(*g, "-C", cls.repo, "commit", "-q", "--allow-empty", "-m", "i")
        sh("git", "-C", cls.repo, "worktree", "add", "-q", cls.wt, "-b", "w")
        cls.sep, cls.sepdir = os.path.join(cls.tmp, "sep"), os.path.join(cls.tmp, "sep.gitdir")
        sh("git", "init", "-q", "--separate-git-dir", cls.sepdir, cls.sep)
        sh(*g, "-C", cls.sep, "commit", "-q", "--allow-empty", "-m", "i")
        cls.sepwt = os.path.join(cls.tmp, "sepwt")
        sh("git", "-C", cls.sep, "worktree", "add", "-q", cls.sepwt, "-b", "s")
        cls.bare, cls.bwt = os.path.join(cls.tmp, "bare.git"), os.path.join(cls.tmp, "bwt")
        sh("git", "clone", "-q", "--bare", cls.repo, cls.bare)
        sh("git", "-C", cls.bare, "worktree", "add", "-q", cls.bwt, "w")

    @classmethod
    def tearDownClass(cls):
        subprocess.run(["rm", "-rf", cls.tmp], check=False)

    def real(self, p):
        return os.path.realpath(p)

    def test_repository_root_boundary(self):
        self.assertIsNone(owners.repository_root(self.tmp, allow_target=True))
        with self.assertRaises(owners.RootError):
            owners.repository_root(self.tmp)
        self.assertEqual(owners.repository_root(self.wt), self.real(self.repo))

    def test_main_checkout_of_plain_repo_from_either_checkout(self):
        self.assertEqual(owners.main_checkout_of(self.repo, owners.git), self.real(self.repo))
        self.assertEqual(owners.main_checkout_of(os.path.join(self.wt, "x.py"), owners.git), self.real(self.repo))

    def test_main_checkout_of_separate_git_dir(self):
        self.assertEqual(owners.main_checkout_of(self.sep, owners.git), self.real(self.sep))

    def test_separate_git_dir_seen_from_a_linked_worktree_is_unknown(self):
        # git lists the git directory, not the checkout, as the main worktree here; unknown is the safe answer
        self.assertIsNone(owners.main_checkout_of(self.sepwt, owners.git))

    def test_bare_repository_has_no_main_checkout(self):
        self.assertIsNone(owners.main_checkout_of(self.bwt, owners.git))

    def test_outside_git(self):
        self.assertIsNone(owners.main_checkout_of(self.tmp, owners.git))

    def test_owner_of_with_real_probe(self):
        common = self.real(os.path.join(self.repo, ".git"))
        main = self.real(self.repo)
        own = lambda p: owners.owner_of(p, owners.probe, common, main)
        self.assertEqual(own(os.path.join(self.wt, "new", "f.py")), ("none", None, self.real(self.wt)))
        self.assertEqual(own(os.path.join(self.repo, "f.py")), ("main-checkout", None, main))
        self.assertIsNone(own(os.path.join(self.sep, "f.py")))   # another repository

    def test_owner_name_prefers_counted_brief_then_falls_back_to_all_naming_path(self):
        data = os.path.join(self.tmp, "data")
        env = {"HERDR_SKILLS_DATA_HOME": data}
        self.assertIsNone(owners.owner_name(self.wt, env))
        self.assertFalse(owners.named(self.wt, env))
        brief_files.write_brief(data, "old", self.wt, "gone", mtime=1)     # a cleaned worker's, another branch
        self.assertEqual(owners.owner_name(self.wt, env), "old")
        self.assertTrue(owners.named(self.real(self.wt), env))
        brief_files.write_brief(data, "w", self.wt, "w", mtime=2)          # unresolved path, branch checked out
        self.assertEqual(owners.owner_name(self.real(self.wt), env), "w")

        brief_files.write_brief(data, "other", self.wt, "other", mtime=3, mode="worktree")
        self.assertEqual(owners.owner_name(self.wt, env), "w")
        for branch in (None, "unrelated"):
            with self.subTest(branch=branch):
                git = lambda args, branch=branch: branch
                self.assertEqual(owners.owner_name(self.wt, env, git=git), "other")
                self.assertTrue(owners.named(self.wt, env))

    def test_named_without_a_worker_or_branch_and_path_boundary(self):
        with tempfile.TemporaryDirectory() as data:
            env = {"HERDR_SKILLS_DATA_HOME": data}
            brief_files.write_brief(data, "x", self.wt + "-other", "w")
            self.assertFalse(owners.named(self.wt, env))
            brief_files.write_brief(data, "x", self.wt, None, worker_line=False, title=False, file="unnamed.md")
            self.assertTrue(owners.named(self.wt, env))
            self.assertIsNone(owners.owner_name(self.wt, env))


if __name__ == "__main__":
    unittest.main()
