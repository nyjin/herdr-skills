"""Tests for scripts/cost.py with a temporary home holding the agents' session stores and fake_npx.py as npx, which
answers with canned ccusage JSON in the shapes ccusage 20.1.3 prints. Nothing here reads the real stores or runs
ccusage.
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


def breakdown(model, inp, creation, read, out, usd):
    """One entry of ccusage's claude / antigravity modelBreakdowns."""
    return {"modelName": model, "inputTokens": inp, "cacheCreationTokens": creation, "cacheCreation1hTokens": 0,
            "cacheReadTokens": read, "outputTokens": out, "cost": usd}


def user(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


class CostTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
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

    def listing(self, agent, data):
        with open(os.path.join(self.ccusage, f"{agent}.json"), "w") as f:
            json.dump(data, f)

    def claude_listing(self, rows, unpriced=()):
        """ccusage session --json: {session: [{period: <session id>, totalCost, modelBreakdowns}], totals}."""
        self.listing("claude", {"session": [{"period": sid, "totalCost": sum(m["cost"] for m in models),
                                             "modelBreakdowns": models} for sid, models in rows],
                                "totals": {"unpricedModels": list(unpriced)}})

    def calls(self):
        try:
            with open(os.path.join(self.ccusage, "calls.jsonl")) as f:
                return [json.loads(line) for line in f]
        except OSError:
            return []

    def run_cost(self, *args, rc=0):
        p = subprocess.run([sys.executable, COST_PY, *args], capture_output=True, text=True, env=self.env)
        self.assertEqual(p.returncode, rc, p.stderr)
        return json.loads(p.stdout) if rc == 0 else p.stderr

    def task_line(self, name, brief):
        return user(f"[{name}] Do the task. Read the brief at {brief} and follow it.")

    def test_every_session_of_the_directory_and_no_other(self):
        session_stores.claude_session(self.home, self.dir, "old", 1000)
        session_stores.claude_session(self.home, self.dir, "new", 2000)
        session_stores.claude_session(self.home, self.dir + "-other", "elsewhere", 3000)
        self.claude_listing([(sid, [breakdown("opus", 1, 2, 3, 4, 1.0)]) for sid in ("old", "new", "elsewhere")])
        out = self.run_cost("--dir", self.dir)
        self.assertEqual([s["session"] for s in out["sessions"]], ["old", "new"])   # oldest first, not only newest
        self.assertEqual((out["ccusage"], out["offline"], out["dir"], out["usd"]), (cost.CCUSAGE, True, self.dir, 2.0))
        self.assertEqual(self.calls(), [["-y", f"ccusage@{cost.CCUSAGE}", "session", "--json", "--offline"]])

    def test_name_from_the_first_user_line(self):
        brief = brief_files.write_brief(self.data, "w1-real", self.dir, "w1")
        gone = os.path.join(self.data, "no-such-brief.md")
        lines = {
            "by-brief": [self.task_line("w1", brief)],                         # the brief's Worker line wins
            "by-bracket": [self.task_line("w1", gone)],                        # no brief to read: the bracket
            "after-meta": [{"type": "user", "isMeta": True, "message": {"content": "[x] Read the brief at /a.md"}},
                           user([{"type": "text", "text": "<command-name>/clear</command-name>"}]),
                           self.task_line("w1", gone)],
            "unnamed": [user("Fix the tests please."), self.task_line("w1", brief)],   # only the first line counts
        }
        for i, (sid, recs) in enumerate(lines.items()):
            session_stores.claude_session(self.home, self.dir, sid, 1000 + i, recs)
        self.claude_listing([])
        out = self.run_cost("--dir", self.dir)
        self.assertEqual({s["session"]: s["name"] for s in out["sessions"]},
                         {"by-brief": "w1-real", "by-bracket": "w1", "after-meta": "w1", "unnamed": None})

    def test_several_sessions_under_one_name(self):
        brief = brief_files.write_brief(self.data, "w1", self.dir, "w1")
        session_stores.claude_session(self.home, self.dir, "first", 1000, [self.task_line("w1", brief)])
        session_stores.claude_session(self.home, self.dir, "replaced", 2000, [self.task_line("w1", brief)])
        self.claude_listing([("first", [breakdown("opus", 1, 0, 0, 1, 0.5)]),
                             ("replaced", [breakdown("opus", 1, 0, 0, 1, 0.25)])])
        out = self.run_cost("--dir", self.dir)
        self.assertEqual([(s["name"], s["usd"]) for s in out["sessions"]], [("w1", 0.5), ("w1", 0.25)])

    def test_codex_token_mapping(self):
        task = {"type": "response_item", "payload": {"role": "user", "content": [
            {"type": "input_text", "text": "<environment_context>\n<cwd>x</cwd>"},
            {"type": "input_text", "text": "[w1] Do it."}]}}
        session_stores.codex_rollout(self.home, "2026/12/11/rollout-one.jsonl", "u1", self.dir, 1000, [task])
        session_stores.codex_rollout(self.home, "2026/12/12/rollout-two.jsonl", "u2", self.dir, 2000)
        session_stores.codex_rollout(self.home, "2026/12/12/rollout-else.jsonl", "u3", self.dir + "-x", 3000)
        model = {"inputTokens": 10, "cacheCreationTokens": 0, "cacheReadTokens": 90, "outputTokens": 7,
                 "reasoningOutputTokens": 3, "totalTokens": 107}
        self.listing("codex", {"sessions": [
            {"sessionId": "2026/12/11/rollout-one", "sessionFile": "rollout-one", "costUSD": 1.5,
             "models": {"gpt-a": model}},
            {"sessionId": "2026/12/12/rollout-two", "sessionFile": "rollout-two", "costUSD": 2.0,
             "models": {"gpt-a": model, "gpt-b": model}}],
            "totals": {"unpricedModels": ["gpt-b"]}})
        out = self.run_cost("--dir", self.dir)
        one, two = out["sessions"]
        self.assertEqual((one["name"], one["agent"], one["session"], one["usd"]), ("w1", "codex", "u1", 1.5))
        self.assertEqual(one["models"], [{"model": "gpt-a", "input": 10, "cache_creation": 0, "cache_read": 90,
                                          "output": 7, "usd": 1.5}])          # reasoning stays inside output
        self.assertEqual(([m["usd"] for m in two["models"]], two["usd"]), ([None, None], 2.0))   # no split by model
        self.assertEqual({m["model"]: m["usd"] for m in out["models"]}, {"gpt-a": None, "gpt-b": None})
        self.assertEqual((out["usd"], out["unpriced"]), (3.5, ["gpt-b"]))
        self.assertEqual(self.calls(), [["-y", f"ccusage@{cost.CCUSAGE}", "codex", "session", "--json", "--offline"]])

    def test_totals_across_sessions_and_agents(self):
        session_stores.claude_session(self.home, self.dir, "s1", 1000)
        session_stores.claude_session(self.home, self.dir, "s2", 2000)
        session_stores.claude_session(self.home, self.dir, "unlisted", 2500)
        session_stores.agy_conversation(self.home, "c1", self.dir, 3000)
        session_stores.write_jsonl(self.home, ".gemini/antigravity-cli/history.jsonl", [
            {"display": "/model", "type": "slash_command", "conversationId": "c1"},
            {"display": "[w1-agy] Do it.", "conversationId": "c1"},
            {"display": "Carry on.", "conversationId": "c1"}])   # the first typed line names it
        self.claude_listing([("s1", [breakdown("opus", 1, 10, 100, 1000, 1.25), breakdown("fable", 2, 0, 0, 2, 2.0)]),
                             ("s2", [breakdown("opus", 3, 30, 300, 3000, 0.5)])], unpriced=["haiku"])
        self.listing("agy", {"sessions": [{"sessionId": "c1", "projectPath": "Antigravity", "totalCost": 0.25,
                                           "modelBreakdowns": [breakdown("gemini", 5, 0, 50, 5, 0.25)]}],
                             "totals": {}})
        out = self.run_cost("--dir", self.dir)
        self.assertEqual([(s["agent"], s["session"], s["name"], s["usd"]) for s in out["sessions"]],
                         [("claude", "s1", None, 3.25), ("claude", "s2", None, 0.5),
                          ("claude", "unlisted", None, 0), ("agy", "c1", "w1-agy", 0.25)])
        self.assertEqual(out["models"], [
            {"model": "opus", "input": 4, "cache_creation": 40, "cache_read": 400, "output": 4000, "usd": 1.75},
            {"model": "fable", "input": 2, "cache_creation": 0, "cache_read": 0, "output": 2, "usd": 2.0},
            {"model": "gemini", "input": 5, "cache_creation": 0, "cache_read": 50, "output": 5, "usd": 0.25}])
        self.assertEqual((out["usd"], out["unpriced"]), (4.0, []))   # an unpriced model no session used
        self.assertEqual(sorted(c[2] for c in self.calls()), ["antigravity", "session"])

    def test_npx_missing(self):
        session_stores.claude_session(self.home, self.dir, "s", 1000)
        self.env["PATH"] = os.path.join(self.tmp, "empty")
        err = self.run_cost("--dir", self.dir, rc=1)
        self.assertIn("npx not found", err)
        self.assertIn("Node", err)

    def test_ccusage_fails(self):
        session_stores.claude_session(self.home, self.dir, "s", 1000)
        self.env["FAKE_CCUSAGE_FAIL"] = "boom: pricing table unreadable"
        err = self.run_cost("--dir", self.dir, rc=1)
        self.assertIn("exited 3", err)
        self.assertIn("boom: pricing table unreadable", err)

    def test_no_sessions_is_an_empty_report(self):
        self.env["PATH"] = os.path.join(self.tmp, "empty")   # nothing to price: npx is not needed
        out = self.run_cost("--dir", self.dir)
        self.assertEqual((out["sessions"], out["models"], out["usd"]), ([], [], 0))

    def test_cleaned_worker_by_name(self):
        # no agents.json entry and no worktree left: the newest brief naming the worker gives the directory
        brief_files.write_brief(self.data, "w1", "/elsewhere", "w1", mtime=1, file="w1-old.md")
        brief_files.write_brief(self.data, "w1", self.dir, "w1", mtime=2)
        session_stores.claude_session(self.home, self.dir, "s", 1000)
        self.claude_listing([("s", [breakdown("opus", 1, 0, 0, 1, 0.5)])])
        out = self.run_cost("--name", "w1")
        self.assertEqual((out["dir"], [s["session"] for s in out["sessions"]], out["usd"]), (self.dir, ["s"], 0.5))

    def test_dir_worker_by_name(self):
        brief_files.write_brief(self.data, "w2", workdir=self.dir)
        session_stores.claude_session(self.home, self.dir, "s", 1000)
        self.claude_listing([])
        self.assertEqual(self.run_cost("--name", "w2")["dir"], self.dir)

    def test_help_names_the_pin_and_every_key(self):
        out = self.run_cost("--dir", self.dir)
        keys = set(out) | {"name", "agent", "session", "model", *cost.TOKENS}   # a session's and a model's keys
        for key in sorted(keys):
            with self.subTest(key=key):
                self.assertRegex(cost.__doc__, rf"\b{key}\b")
        self.assertIn(f"ccusage@{cost.CCUSAGE}", cost.__doc__)

    def test_nothing_names_the_worker(self):
        brief_files.write_brief(self.data, "w1", self.dir, "w1")
        self.assertIn("nothing names worker w9", self.run_cost("--name", "w9", rc=1))


if __name__ == "__main__":
    unittest.main()
