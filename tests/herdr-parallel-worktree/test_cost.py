"""Tests for scripts/cost.py with a temporary home holding the agents' session stores and fake_npx.py as npx, which
answers with canned ccusage JSON in the shape `ccusage session --json` 20.1.3 prints. Nothing here reads the real
stores or runs ccusage.
Run from the repo root: python3 -m unittest discover -s tests/herdr-parallel-worktree -v
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from skill_paths import SKILL_DIR

HERE = os.path.dirname(os.path.abspath(__file__))
COST_PY = os.path.join(SKILL_DIR, "scripts", "cost.py")
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(SKILL_DIR, "scripts"))
import brief_files  # noqa: E402
import cost  # noqa: E402
import fake_npx  # noqa: E402
import session_stores  # noqa: E402

CALL = ["-y", f"ccusage@{cost.CCUSAGE}", "session", "--json", "--offline"]


def breakdown(model, tokens, usd, **extra):
    """One entry of a ccusage row's modelBreakdowns; tokens = (input, cache creation, cache read, output)."""
    return {"modelName": model, **dict(zip(cost.FIELDS.values(), tokens)), "cost": usd, **extra}


def row(agent, period, *models):
    """One row of ccusage's `session` list."""
    return {"agent": agent, "period": period, "totalCost": sum(m["cost"] for m in models),
            "modelBreakdowns": list(models)}


def user(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


class CostTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        self.stores = session_stores.Stores(self.home)
        self.data = os.path.join(self.tmp, "data")
        self.ccusage = os.path.join(self.tmp, "ccusage")
        self.dir = os.path.join(self.tmp, "repo", ".worktrees", "w1")   # need not exist: a cleaned worker's
        for d in (self.home, self.ccusage, os.path.join(self.data, "herdr-parallel-worktree")):
            os.makedirs(d)
        self.bin = os.path.join(self.tmp, "bin")
        fake_npx.install(self.bin)
        self.env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CONFIG_DIR", "CODEX_HOME")}
        self.env.update(HOME=self.home, HERDR_SKILLS_DATA_HOME=self.data, FAKE_CCUSAGE_DIR=self.ccusage,
                        PATH=self.bin)   # no real npx can be found

    def listing(self, *rows, text=None, online=False):
        """What the fake ccusage prints (with --offline, or without it when `online`): rows of every agent, as one
        `session` list."""
        with open(os.path.join(self.ccusage, "listing-online.json" if online else "listing.json"), "w") as f:
            f.write(text if text is not None else json.dumps({"session": list(rows), "totals": {}}))

    def calls(self):
        try:
            with open(os.path.join(self.ccusage, "calls.jsonl")) as f:
                return [json.loads(line) for line in f]
        except OSError:
            return []

    def run_cost(self, *args, rc=0, stderr=None):
        p = subprocess.run([sys.executable, COST_PY, *args], capture_output=True, text=True, env=self.env)
        self.assertEqual(p.returncode, rc, p.stderr)
        if stderr is not None:
            self.assertIn(stderr, p.stderr)
        return json.loads(p.stdout) if rc == 0 else p.stderr

    def task_line(self, name, brief):
        return f"[{name}] Do the task. Read the brief at {brief} and follow it."

    def test_every_session_of_the_directory_and_no_other(self):
        self.stores.claude_session(self.dir, "old", 1000)
        self.stores.claude_session(self.dir, "new", 2000)
        self.stores.claude_session(self.dir + "-other", "elsewhere", 3000)
        parent = self.stores.claude_session(self.dir, "parent", 500)
        self.stores.write_jsonl(os.path.join(parent[:-len(".jsonl")], "subagents", "agent-a.jsonl"),
                                   [{"type": "user"}], 4000)
        self.listing(*(row("claude", sid, breakdown("opus", (1, 2, 3, 4), 1.0)) for sid in ("old", "new", "elsewhere")),
                     row("copilot", "old", breakdown("x", (1, 1, 1, 1), 9.0)))
        out = self.run_cost("--dir", self.dir)
        # oldest first, every session rather than the newest; a subagent log is its parent's; copilot is not ours
        self.assertEqual([(s["session"], s["usd"]) for s in out["sessions"]],
                         [("parent", 0), ("old", 1.0), ("new", 1.0)])
        self.assertEqual((out["ccusage"], out["dir"], out["usd"]), (cost.CCUSAGE, self.dir, 2.0))
        # every model in the built-in table: one call, nothing online
        self.assertEqual(out["pricing"], {"table": f"ccusage {cost.CCUSAGE} built-in", "online": [], "online_at": None})
        self.assertEqual(self.calls(), [CALL])

    def test_a_shared_claude_project_folder_keeps_its_own_directory(self):
        mine, theirs = self.dir + "-x", self.dir + "_x"   # both map to the folder ...-w1-x
        self.stores.claude_session(mine, "mine", 1000, [{"type": "user", "cwd": mine}])
        self.stores.claude_session(theirs, "theirs", 2000, [{"type": "user", "cwd": theirs}])
        self.listing()
        self.assertEqual([s["session"] for s in self.run_cost("--dir", mine)["sessions"]], ["mine"])

    def test_name_from_the_first_line_that_names_a_brief(self):
        brief = brief_files.write_brief(self.data, "w1-real", self.dir, "w1")
        gone = os.path.join(self.data, "no-such-brief.md")
        lines = {
            "by-brief": [user(self.task_line("w1", brief))],                   # the brief's Worker line wins
            "by-bracket": [user(self.task_line("w1", gone))],                  # no brief to read: the bracket
            "after-prompt": [{"type": "user", "isMeta": True, "message": {"content": "[x] Read the brief at /a.md"}},
                             user([{"type": "text", "text": "<command-name>/clear</command-name>"}]),
                             user("Install the dependencies with npm ci."),     # a post-start prompt step
                             user(self.task_line("w1", gone))],
            "unnamed": [user("Fix the tests please."), user("[w1] Carry on.")],    # no line names a brief
        }
        for i, (sid, recs) in enumerate(lines.items()):
            self.stores.claude_session(self.dir, sid, 1000 + i, recs)
        self.listing()
        out = self.run_cost("--dir", self.dir)
        self.assertEqual({s["session"]: s["name"] for s in out["sessions"]},
                         {"by-brief": "w1-real", "by-bracket": "w1", "after-prompt": "w1", "unnamed": None})

    def test_several_sessions_under_one_name(self):
        brief = brief_files.write_brief(self.data, "w1", self.dir, "w1")
        self.stores.claude_session(self.dir, "first", 1000, [user(self.task_line("w1", brief))])
        self.stores.claude_session(self.dir, "replaced", 2000, [user(self.task_line("w1", brief))])
        self.listing(row("claude", "first", breakdown("opus", (1, 0, 0, 1), 0.5)),
                     row("claude", "replaced", breakdown("opus", (1, 0, 0, 1), 0.25)))
        out = self.run_cost("--dir", self.dir)
        self.assertEqual([(s["name"], s["usd"]) for s in out["sessions"]], [("w1", 0.5), ("w1", 0.25)])

    def test_codex_token_mapping(self):
        task = {"type": "response_item", "payload": {"role": "user", "content": [
            {"type": "input_text", "text": "<environment_context>\n<cwd>x</cwd>"},
            {"type": "input_text", "text": self.task_line("w1", "/gone.md")}]}}
        self.stores.codex_rollout("u1", self.dir, 1000, [task])
        self.stores.codex_rollout("u2", self.dir + "-x", 2000)
        sol = breakdown("gpt-a", (10, 0, 90, 7), 1.25)   # input uncached; reasoning sits inside output
        astra = breakdown("gpt-b", (5, 0, 5, 5), 0.0, missingPricing=True)
        self.listing(row("codex", "2026/12/01/rollout-u1", sol, astra),
                     row("codex", "2026/12/01/rollout-u2", sol))
        out = self.run_cost("--dir", self.dir)
        [s] = out["sessions"]
        self.assertEqual((s["name"], s["agent"], s["session"], s["usd"]), ("w1", "codex", "u1", 1.25))
        self.assertEqual(s["models"], [
            {"model": "gpt-a", "input": 10, "cache_creation": 0, "cache_read": 90, "output": 7, "usd": 1.25},
            {"model": "gpt-b", "input": 5, "cache_creation": 0, "cache_read": 5, "output": 5, "usd": 0}])
        self.assertEqual(out["unpriced"], ["gpt-b"])

    def test_totals_across_sessions_and_agents(self):
        self.stores.claude_session(self.dir, "s1", 1000)
        self.stores.claude_session(self.dir, "s2", 2000)
        self.stores.claude_session(self.dir, "unlisted", 2500)
        self.stores.agy_conversation("c1", self.dir, 3000, inputs=[
            "Run the setup step.", self.task_line("w1-agy", "/gone.md"), "[other] Read the brief at /b.md"])
        self.listing(row("claude", "s1", breakdown("opus", (1, 10, 100, 1000), 1.25),
                         breakdown("fable", (2, 0, 0, 2), 2.0)),
                     row("claude", "s2", breakdown("opus", (3, 30, 300, 3000), 0.5)),
                     row("antigravity", "c1", breakdown("gemini", (5, 0, 50, 5), 0.25)),
                     row("claude", "elsewhere", breakdown("haiku", (1, 1, 1, 1), 0.0, missingPricing=True)))
        out = self.run_cost("--dir", self.dir)
        self.assertEqual([(s["agent"], s["session"], s["name"], s["usd"]) for s in out["sessions"]],
                         [("claude", "s1", None, 3.25), ("claude", "s2", None, 0.5),
                          ("claude", "unlisted", None, 0), ("agy", "c1", "w1-agy", 0.25)])
        self.assertEqual(out["models"], [
            {"model": "opus", "input": 4, "cache_creation": 40, "cache_read": 400, "output": 4000, "usd": 1.75},
            {"model": "fable", "input": 2, "cache_creation": 0, "cache_read": 0, "output": 2, "usd": 2.0},
            {"model": "gemini", "input": 5, "cache_creation": 0, "cache_read": 50, "output": 5, "usd": 0.25}])
        self.assertEqual((out["usd"], out["unpriced"]), (4.0, []))   # an unpriced model no session used

    def online_case(self):
        """Session s used opus (in the built-in table) and new-model (not in it)."""
        self.stores.claude_session(self.dir, "s", 1000)
        self.listing(row("claude", "s", breakdown("opus", (1, 0, 0, 1), 1.0),
                         breakdown("new-model", (2, 0, 0, 2), 0.0, missingPricing=True)))

    def test_a_model_the_built_in_table_lacks_is_priced_online(self):
        self.online_case()
        self.listing(row("claude", "s", breakdown("opus", (1, 0, 0, 1), 7.0),       # online opus is not taken
                         breakdown("new-model", (2, 0, 0, 2), 0.5)), online=True)
        out = self.run_cost("--dir", self.dir)
        self.assertEqual(self.calls(), [CALL, CALL[:-1]])
        self.assertEqual([(m["model"], m["usd"]) for m in out["sessions"][0]["models"]],
                         [("opus", 1.0), ("new-model", 0.5)])
        self.assertEqual((out["sessions"][0]["usd"], out["usd"], out["unpriced"]), (1.5, 1.5, []))
        self.assertEqual([(m["model"], m["usd"]) for m in out["models"]], [("opus", 1.0), ("new-model", 0.5)])
        self.assertEqual(out["pricing"]["online"], ["new-model"])
        self.assertRegex(out["pricing"]["online_at"], r"^\d{4}-\d\d-\d\dT")

    def test_a_failed_online_call_keeps_the_built_in_prices(self):
        self.online_case()
        self.env["FAKE_CCUSAGE_FAIL_ONLINE"] = "getaddrinfo ENOTFOUND"
        out = self.run_cost("--dir", self.dir, stderr="ENOTFOUND")
        self.assertEqual((out["usd"], out["unpriced"]), (1.0, ["new-model"]))
        self.assertEqual((out["pricing"]["online"], out["pricing"]["online_at"]), ([], None))

    def test_npx_missing(self):
        self.stores.claude_session(self.dir, "s", 1000)
        self.env["PATH"] = os.path.join(self.tmp, "empty")
        err = self.run_cost("--dir", self.dir, rc=1)
        self.assertIn("npx not found", err)
        self.assertIn("Node", err)

    def test_ccusage_fails(self):
        self.stores.claude_session(self.dir, "s", 1000)
        self.env["FAKE_CCUSAGE_FAIL"] = "boom: pricing table unreadable"
        err = self.run_cost("--dir", self.dir, rc=1)
        self.assertIn("exited 3", err)
        self.assertIn("boom: pricing table unreadable", err)

    def test_ccusage_prints_no_json(self):
        self.stores.claude_session(self.dir, "s", 1000)
        self.listing(text="Error: something went wrong")
        self.assertIn("printed no JSON", self.run_cost("--dir", self.dir, rc=1))
        self.listing(text='{"sessions": []}')   # another shape must not read as $0
        self.assertIn("no `session` list", self.run_cost("--dir", self.dir, rc=1))

    def test_no_sessions_is_an_empty_report(self):
        self.env["PATH"] = os.path.join(self.tmp, "empty")   # nothing to price: npx is not needed
        out = self.run_cost("--dir", self.dir)
        self.assertEqual((out["sessions"], out["models"], out["usd"]), ([], [], 0))

    def test_cleaned_worker_by_name(self):
        # no agents.json entry and no worktree left: the newest brief naming the worker gives the directory
        brief_files.write_brief(self.data, "w1", "/elsewhere", "w1", mtime=1, file="w1-old.md")
        brief_files.write_brief(self.data, "w1", self.dir, "w1", mtime=2)
        self.stores.claude_session(self.dir, "s", 1000)
        self.listing(row("claude", "s", breakdown("opus", (1, 0, 0, 1), 0.5)))
        out = self.run_cost("--name", "w1")
        self.assertEqual((out["dir"], [s["session"] for s in out["sessions"]], out["usd"]), (self.dir, ["s"], 0.5))

    def test_dir_worker_by_name(self):
        brief_files.write_brief(self.data, "w2", workdir=self.dir)
        self.stores.claude_session(self.dir, "s", 1000)
        self.listing()
        self.assertEqual(self.run_cost("--name", "w2")["dir"], self.dir)

    def test_nothing_names_the_worker(self):
        brief_files.write_brief(self.data, "w1", self.dir, "w1")
        self.assertIn("nothing names worker w9", self.run_cost("--name", "w9", rc=1))

    def test_help_names_the_pin_and_every_key(self):
        out = self.run_cost("--dir", self.dir)
        keys = set(out) | {"name", "agent", "session", "model", *cost.TOKENS, *cost.FIELDS.values()}
        for key in sorted(keys):
            with self.subTest(key=key):
                self.assertRegex(cost.__doc__, rf"\b{key}\b")
        self.assertIn(f"ccusage@{cost.CCUSAGE}", cost.__doc__)


if __name__ == "__main__":
    unittest.main()
