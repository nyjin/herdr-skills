"""Tests for scripts/cost.py with a temporary home holding the agents' session stores and fake_npx.py as npx, which
answers with a version and canned JSON in the shape `ccusage session --json` prints. The tests use only fake
stores and ccusage output.
Run from the repo root: python3 -m unittest discover -s tests/herdr-parallel-worktree -v
"""
import datetime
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

VERSION = fake_npx.VERSION
CALL = ["-y", f"ccusage@{VERSION}", "session", "--json", "--offline"]
S1, S2, S3, S4 = (f"12345678-1234-1234-1234-{i:012x}" for i in range(1, 5))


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

    def assert_calls(self, *pricing):
        version, *calls = self.calls()
        self.assertEqual(version[0], "-y")
        self.assertRegex(version[1], r"^--before=\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(version[2:], ["ccusage@latest", "--version"])
        self.assertEqual(calls, list(pricing))

    def run_cost(self, *args, rc=0, stderr=None):
        p = subprocess.run([sys.executable, COST_PY, *args], capture_output=True, text=True, env=self.env, check=False)
        self.assertEqual(p.returncode, rc, p.stderr)
        if stderr is not None:
            self.assertIn(stderr, p.stderr)
        if rc:
            return p.stderr
        return p.stdout if "--table" in args else json.loads(p.stdout)

    def test_table_groups_sessions_and_shows_price_sources(self):
        pricing = {"table": "ccusage 1 built-in", "online": ["fresh"], "online_at": "2026-12-28T12:00Z"}
        rows = [(("codex", {"id": S1}, "writer"), [breakdown("fresh", (1234, 2, 3, 4), 1.23456)]),
                (("claude", {"id": S2}, None), [breakdown("unknown", (0, 0, 0, 1), 0, missingPricing=True)]),
                (("codex", {"id": S3}, "writer"), [breakdown("fresh", (0, 0, 0, 0), 2)]),
                (("claude", {"id": S4}, None), [])]
        table = cost.table(cost.report(self.dir, "1", rows, pricing))
        for value in ("ccusage 1 built-in", "Online: fresh", pricing["online_at"], "Unpriced: unknown",
                      "Total USD: 3.2346", "input", "cache_creation", "cache_read", "output"):
            self.assertIn(value, table)
        lines = table.splitlines()
        sessions = [line for line in lines if any(s in line for s in (S1, S2, S3, S4))]
        self.assertCountEqual([line.split() for line in sessions],
                              [["writer", "codex", S1, "1.2346"], ["writer", "codex", S3, "2.0000"],
                               ["-", "claude", S2, "0.0000"], ["-", "claude", S4, "0.0000"]])
        self.assertEqual(len(set(map(len, sessions))), 1)
        self.assertEqual([line.split() for line in lines if "Subtotal" in line], [["writer", "Subtotal", "3.2346"]])
        self.assertIn(["fresh", "1,234", "2", "3", "4", "3.2346"], [line.split() for line in lines])

    def test_empty_table_from_cli(self):
        pricing = {"table": f"ccusage {VERSION} built-in", "online": [], "online_at": None}
        table = cost.table(cost.report(self.dir, VERSION, [], pricing))
        self.assertIn("Total USD: 0.0000", table)
        self.assertNotIn("Online:", table)
        self.assertNotIn("Unpriced:", table)
        self.assertNotIn("Subtotal", table)
        self.assertEqual(self.run_cost("--dir", self.dir, "--table"), table + "\n")

    def task_line(self, name, brief):
        return f"[{name}] Do the task. Read the brief at {brief} and follow it."

    def test_cutoff_is_seven_days_before_now_in_utc_to_the_second(self):
        utc = datetime.timezone.utc
        for now, expected in (
            (datetime.datetime(2026, 12, 20, 3, 4, 5, 999999, tzinfo=utc), "2026-12-13T03:04:05Z"),
            (datetime.datetime(2027, 1, 1, 8, 0, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=9))),
             "2026-12-24T23:00:00Z"),
        ):
            with self.subTest(now=now):
                self.assertEqual(cost.cutoff(now), expected)

    def test_version_call_fails(self):
        self.env["FAKE_CCUSAGE_FAIL_VERSION"] = "registry unavailable"
        err = self.run_cost("--dir", self.dir, rc=1)
        self.assertIn("exited 3", err)
        self.assertIn("registry unavailable", err)
        self.assert_calls()

    def test_version_call_prints_no_version(self):
        self.stores.claude_session(self.dir, S1, 1000)
        self.listing(row("claude", S1))
        self.env["FAKE_CCUSAGE_VERSION"] = "ccusage 20.1.3-."
        self.run_cost("--dir", self.dir, rc=1, stderr="printed no ccusage version")
        self.assert_calls()

    def test_valid_version_is_used_for_both_listing_calls(self):
        self.online_case()
        self.listing(row("claude", S1, breakdown("new-model", (2, 0, 0, 2), 0.5)), online=True)
        version = "20.1.3"
        self.env["FAKE_CCUSAGE_VERSION"] = f"ccusage {version}"
        out = self.run_cost("--dir", self.dir)
        call = ["-y", f"ccusage@{version}", *CALL[2:]]
        self.assert_calls(call, call[:-1])
        self.assertEqual(out["ccusage"], version)
        self.assertEqual(out["pricing"]["table"], f"ccusage {version} built-in")

    def test_every_session_of_the_directory_and_no_other(self):
        old, new, elsewhere, parent_id = S1, S2, S3, S4
        self.stores.claude_session(self.dir, old, 1000)
        self.stores.claude_session(self.dir, new, 2000)
        self.stores.claude_session(self.dir + "-other", elsewhere, 3000)
        parent = self.stores.claude_session(self.dir, parent_id, 500)
        self.stores.write_jsonl(os.path.join(parent[:-len(".jsonl")], "subagents", "agent-a.jsonl"),
                                   [{"type": "user"}], 4000)
        self.listing(*(row("claude", sid, breakdown("opus", (1, 2, 3, 4), 1.0)) for sid in (old, new, elsewhere)),
                     row("copilot", old, breakdown("x", (1, 1, 1, 1), 9.0)))
        out = self.run_cost("--dir", self.dir)
        # oldest first, every session rather than the newest; a subagent log is its parent's; copilot is not ours
        self.assertEqual([(s["session"], s["usd"]) for s in out["sessions"]],
                         [(parent_id, 0), (old, 1.0), (new, 1.0)])
        self.assertEqual((out["ccusage"], out["dir"], out["usd"]), (VERSION, self.dir, 2.0))
        self.assertEqual(out["pricing"], {"table": f"ccusage {VERSION} built-in", "online": [], "online_at": None})
        self.assert_calls(CALL)

    def test_a_shared_claude_project_folder_keeps_its_own_directory(self):
        mine, theirs = self.dir + "-x", self.dir + "_x"   # both map to the folder ...-w1-x
        self.stores.claude_session(mine, "mine", 1000, [{"type": "user", "cwd": mine}])
        self.stores.claude_session(theirs, "theirs", 2000, [{"type": "user", "cwd": theirs}])
        self.listing(row("claude", S1))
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
        self.listing(row("claude", S1))
        out = self.run_cost("--dir", self.dir)
        self.assertEqual({s["session"]: s["name"] for s in out["sessions"]},
                         {"by-brief": "w1-real", "by-bracket": "w1", "after-prompt": "w1", "unnamed": None})

    def test_several_sessions_under_one_name(self):
        brief = brief_files.write_brief(self.data, "w1", self.dir, "w1")
        self.stores.claude_session(self.dir, S1, 1000, [user(self.task_line("w1", brief))])
        self.stores.claude_session(self.dir, S2, 2000, [user(self.task_line("w1", brief))])
        self.listing(row("claude", S1, breakdown("opus", (1, 0, 0, 1), 0.5)),
                     row("claude", S2, breakdown("opus", (1, 0, 0, 1), 0.25)))
        out = self.run_cost("--dir", self.dir)
        self.assertEqual([(s["name"], s["usd"]) for s in out["sessions"]], [("w1", 0.5), ("w1", 0.25)])

    def test_codex_token_mapping(self):
        task = {"type": "response_item", "payload": {"role": "user", "content": [
            {"type": "input_text", "text": "<environment_context>\n<cwd>x</cwd>"},
            {"type": "input_text", "text": self.task_line("w1", "/gone.md")}]}}
        self.stores.codex_rollout(S1, self.dir, 1000, [task])
        self.stores.codex_rollout(S2, self.dir + "-x", 2000)
        sol = breakdown("gpt-a", (10, 0, 90, 7), 1.25)   # input uncached; reasoning sits inside output
        astra = breakdown("gpt-b", (5, 0, 5, 5), 0.0, missingPricing=True)
        listing = (row("codex", f"2026/12/01/rollout-2026-12-01T00-00-00-{S1}", sol, astra),
                   row("codex", f"2026/12/01/rollout-2026-12-01T00-00-00-{S2}", sol))
        self.listing(*listing)
        self.listing(*listing, online=True)
        out = self.run_cost("--dir", self.dir)
        [s] = out["sessions"]
        self.assertEqual((s["name"], s["agent"], s["session"], s["usd"]), ("w1", "codex", S1, 1.25))
        self.assertEqual(s["models"], [
            {"model": "gpt-a", "input": 10, "cache_creation": 0, "cache_read": 90, "output": 7, "usd": 1.25},
            {"model": "gpt-b", "input": 5, "cache_creation": 0, "cache_read": 5, "output": 5, "usd": 0}])
        self.assertEqual(out["unpriced"], ["gpt-b"])

    def test_totals_across_sessions_and_agents(self):
        self.stores.claude_session(self.dir, S1, 1000)
        self.stores.claude_session(self.dir, S2, 2000)
        self.stores.claude_session(self.dir, "unlisted", 2500)
        self.stores.agy_conversation(S3, self.dir, 3000, inputs=[
            "Run the setup step.", self.task_line("w1-agy", "/gone.md"), "[other] Read the brief at /b.md"])
        self.listing(row("claude", S1, breakdown("opus", (1, 10, 100, 1000), 1.25),
                         breakdown("fable", (2, 0, 0, 2), 2.0)),
                     row("claude", S2, breakdown("opus", (3, 30, 300, 3000), 0.5)),
                     row("antigravity", S3, breakdown("gemini", (5, 0, 50, 5), 0.25)),
                     row("claude", S4, breakdown("haiku", (1, 1, 1, 1), 0.0, missingPricing=True)))
        out = self.run_cost("--dir", self.dir)
        self.assertEqual([(s["agent"], s["session"], s["name"], s["usd"]) for s in out["sessions"]],
                         [("claude", S1, None, 3.25), ("claude", S2, None, 0.5),
                          ("claude", "unlisted", None, 0), ("agy", S3, "w1-agy", 0.25)])
        self.assertEqual(out["models"], [
            {"model": "opus", "input": 4, "cache_creation": 40, "cache_read": 400, "output": 4000, "usd": 1.75},
            {"model": "fable", "input": 2, "cache_creation": 0, "cache_read": 0, "output": 2, "usd": 2.0},
            {"model": "gemini", "input": 5, "cache_creation": 0, "cache_read": 50, "output": 5, "usd": 0.25}])
        self.assertEqual((out["usd"], out["unpriced"]), (4.0, []))   # an unpriced model no session used

    def online_case(self):
        """Session s used opus (in the built-in table) and new-model (not in it)."""
        self.stores.claude_session(self.dir, S1, 1000)
        self.listing(row("claude", S1, breakdown("opus", (1, 0, 0, 1), 1.0),
                         breakdown("new-model", (2, 0, 0, 2), 0.0, missingPricing=True)))

    def test_a_model_the_built_in_table_lacks_is_priced_online(self):
        self.online_case()
        self.listing(row("claude", S1, breakdown("opus", (1, 0, 0, 1), 7.0),       # online opus is not taken
                         breakdown("new-model", (2, 0, 0, 2), 0.5)), online=True)
        out = self.run_cost("--dir", self.dir)
        self.assert_calls(CALL, CALL[:-1])
        self.assertEqual([(m["model"], m["usd"]) for m in out["sessions"][0]["models"]],
                         [("opus", 1.0), ("new-model", 0.5)])
        self.assertEqual((out["sessions"][0]["usd"], out["usd"], out["unpriced"]), (1.5, 1.5, []))
        self.assertEqual([(m["model"], m["usd"]) for m in out["models"]], [("opus", 1.0), ("new-model", 0.5)])
        self.assertEqual(out["pricing"]["online"], ["new-model"])
        self.assertRegex(out["pricing"]["online_at"], r"^\d{4}-\d\d-\d\dT")

    def test_online_reprices_only_missing_breakdowns_of_the_same_model(self):
        self.stores.claude_session(self.dir, S1, 1000)
        self.stores.claude_session(self.dir, S2, 2000)
        self.listing(row("claude", S1, breakdown("opus", (1, 0, 0, 1), 1.0, missingPricing=False)),
                     row("claude", S2, breakdown("opus", (2, 0, 0, 2), 0, missingPricing=True)))
        self.listing(row("claude", S1, breakdown("opus", (7, 0, 0, 7), 7.0)),
                     row("claude", S2, breakdown("opus", (3, 0, 0, 3), 2.0)), online=True)
        out = self.run_cost("--dir", self.dir)
        self.assert_calls(CALL, CALL[:-1])
        self.assertEqual([(s["session"], s["models"][0]["input"], s["usd"]) for s in out["sessions"]],
                         [(S1, 1, 1.0), (S2, 3, 2.0)])
        self.assertEqual((out["usd"], out["pricing"]["online"], out["unpriced"]), (3.0, ["opus"], []))

    def test_online_lists_a_model_even_if_some_breakdowns_remain_unpriced(self):
        self.stores.claude_session(self.dir, S1, 1000)
        self.stores.claude_session(self.dir, S2, 2000)
        missing = breakdown("opus", (1, 0, 0, 1), 0.0, missingPricing=True)
        self.listing(row("claude", S1, missing), row("claude", S2, missing))
        self.listing(row("claude", S1, breakdown("opus", (1, 0, 0, 1), 2.0)),
                     row("claude", S2, missing), online=True)
        out = self.run_cost("--dir", self.dir)
        self.assertEqual([(s["session"], s["usd"]) for s in out["sessions"]], [(S1, 2.0), (S2, 0)])
        self.assertEqual((out["usd"], out["pricing"]["online"], out["unpriced"]), (2.0, ["opus"], ["opus"]))

    def test_a_failed_online_call_keeps_the_built_in_prices(self):
        self.online_case()
        self.listing(row("claude", S1, breakdown("opus", (1, 0, 0, 1), 1.0),
                         breakdown("new-model", (2, 0, 0, 2), 1.5, missingPricing=True)))
        self.env["FAKE_CCUSAGE_FAIL_ONLINE"] = "getaddrinfo ENOTFOUND"
        out = self.run_cost("--dir", self.dir, stderr="ENOTFOUND")
        self.assertEqual((out["usd"], out["unpriced"]), (2.5, ["new-model"]))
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

    def assert_bad_listing(self, rows, field, *, online=False):
        self.listing(*rows, online=online)
        err = self.run_cost("--dir", self.dir, rc=1, stderr=field)
        bad = rows[-1]
        self.assertIn(f"ccusage@{VERSION}", err)
        self.assertIn(bad["agent"], err)
        self.assertIn(f"period {bad.get('period')!r}", err)

    def test_required_row_fields_missing_or_wrong_type(self):
        self.stores.claude_session(self.dir, S1, 1000)
        for field, wrong in (("period", 1), ("modelBreakdowns", {})):
            for value in (None, wrong):
                with self.subTest(field=field, value=value):
                    bad = row("claude", S1)
                    if value is None:
                        del bad[field]
                    else:
                        bad[field] = value
                    self.assert_bad_listing([bad], field)

    def test_required_breakdown_fields_missing_or_wrong_type(self):
        self.stores.claude_session(self.dir, S1, 1000)
        wrong_values = {"modelName": (1,), **dict.fromkeys(cost.FIELDS.values(), ("1", True, 1.5)),
                        "cost": ("1", True)}
        for field, wrong in wrong_values.items():
            for value in (None, *wrong):
                with self.subTest(field=field, value=value):
                    bad = row("claude", S1, breakdown("opus", (1, 2, 3, 4), 1.0))
                    model = bad["modelBreakdowns"][0]
                    if value is None:
                        del model[field]
                    else:
                        model[field] = value
                    self.assert_bad_listing([bad], field)

    def test_breakdown_must_be_an_object(self):
        self.stores.claude_session(self.dir, S1, 1000)
        bad = row("claude", S1)
        bad["modelBreakdowns"] = ["opus"]
        self.assert_bad_listing([bad], "modelBreakdowns[0] must be an object")

    def test_missing_pricing_flag_must_be_bool(self):
        for online in (False, True):
            self.online_case()
            for flag in ("false", None, 1):
                with self.subTest(online=online, flag=flag):
                    bad = row("claude", S1, breakdown("new-model", (1, 2, 3, 4), 1, missingPricing=flag))
                    self.assert_bad_listing([bad], "missingPricing must be bool", online=online)

    def test_missing_pricing_true_counts_reported_cost(self):
        self.stores.claude_session(self.dir, S1, 1000)
        for usd in (0, 0.0, 1.5):
            with self.subTest(usd=usd):
                model = breakdown("new-model", (1, 2, 3, 4), usd, missingPricing=True)
                self.listing(row("claude", S1, model))
                self.listing(row("claude", S1, model), online=True)
                out = self.run_cost("--dir", self.dir)
                self.assertEqual((out["usd"], out["unpriced"], out["pricing"]["online"]), (usd, ["new-model"], []))

    def test_duplicate_store_keys_for_found_session_are_rejected(self):
        first = row("claude", f"project1/{S1}", breakdown("new-model", (1, 2, 3, 4), 1.0))
        second = row("claude", f"project2/{S1}", breakdown("new-model", (1, 2, 3, 4), 2.0))
        for online in (False, True):
            with self.subTest(online=online):
                self.online_case()
                self.assert_bad_listing([first, second], f"duplicate store key {S1!r}", online=online)

    def test_duplicate_store_keys_for_other_sessions_are_ignored(self):
        self.stores.claude_session(self.dir, S1, 1000)
        first = row("claude", f"project1/{S2}", breakdown("new-model", (1, 2, 3, 4), 1.0))
        second = row("claude", f"project2/{S2}", breakdown("new-model", (1, 2, 3, 4), 2.0))
        self.listing(row("claude", S1, breakdown("new-model", (1, 2, 3, 4), 0, missingPricing=True)), first, second)
        self.listing(row("claude", S1, breakdown("new-model", (1, 2, 3, 4), 0.5)), first, second, online=True)
        out = self.run_cost("--dir", self.dir)
        self.assert_calls(CALL, CALL[:-1])
        self.assertEqual((out["usd"], out["pricing"]["online"]), (0.5, ["new-model"]))

    def test_ambiguous_claude_filename_fails_only_when_looked_up(self):
        a, b, c = (os.path.join(self.tmp, f"proj{p}") for p in ("A", "B", "C"))
        model = breakdown("claude-fable-5-2", (10, 20, 30, 40), 0.001886)
        assistant = {"type": "assistant", "message": {"model": "claude-fable-5-2", "usage": {
            "input_tokens": 10, "cache_creation_input_tokens": 20, "cache_read_input_tokens": 30,
            "output_tokens": 40}}}
        key = "agent-abc123"
        self.stores.claude_session(a, S1, 1000, [dict(assistant, cwd=a)])
        b_path = self.stores.claude_session(b, key, 2000, [dict(user("Start"), cwd=b)])
        c_path = self.stores.claude_session(c, key, 3000, [dict(assistant, cwd=c)])
        self.listing(row("claude", S1, model), row("claude", key, model))
        err = self.run_cost("--dir", b, rc=1, stderr=f"ambiguous Claude session key {key!r}")
        self.assertIn(os.path.dirname(b_path), err)
        self.assertIn(os.path.dirname(c_path), err)
        self.assertEqual(self.run_cost("--dir", a)["usd"], 0.001886)
        renamed = os.path.join(os.path.dirname(b_path), "agent-other.jsonl")
        os.rename(b_path, renamed)
        out = self.run_cost("--dir", b)
        self.assertEqual((out["usd"], [(s["session"], s["usd"]) for s in out["sessions"]]), (0, [("agent-other", 0)]))
        os.rename(renamed, os.path.join(os.path.dirname(b_path), f"{key.upper()}.jsonl"))
        out = self.run_cost("--dir", b)
        self.assertEqual((out["usd"], [s["session"] for s in out["sessions"]]), (0, [key.upper()]))

    def test_extra_keys_and_unpriced_model_are_accepted(self):
        self.stores.claude_session(self.dir, S1, 1000)
        model = breakdown("new-model", (1, 2, 3, 4), 0.0, cacheCreation1hTokens=2, tierBreakdowns=[],
                          missingPricing=True, storedCost=0.5)
        listing = row("claude", S1, model)
        listing.update(metadata={}, modelsUsed=["new-model"], totalTokens=10)
        self.listing(listing)
        self.listing(listing, online=True)
        out = self.run_cost("--dir", self.dir)
        self.assertEqual((out["usd"], out["unpriced"]), (0, ["new-model"]))
        self.assertEqual(out["models"][0]["cache_creation"], 2)

    def test_malformed_unknown_agent_is_ignored(self):
        self.stores.claude_session(self.dir, S1, 1000)
        self.listing(row("claude", S1, breakdown("opus", (1, 2, 3, 4), 1)),
                     {"agent": "copilot", "period": 42, "modelBreakdowns": "unknown"}, {"agent": []}, None)
        self.assertEqual(self.run_cost("--dir", self.dir)["usd"], 1)

    def test_rows_with_unusual_period_forms_are_accepted_and_matched(self):
        self.stores.claude_session(self.dir, S1, 1000)
        unusual = ("agent-abc123", "AAAAAAAA-0000-4000-8000-000000000002")
        model = breakdown("opus", (1, 2, 3, 4), 1.0)
        self.listing(row("claude", S1, model), *(row("claude", sid, model) for sid in unusual))
        self.assertEqual(self.run_cost("--dir", self.dir)["usd"], 1.0)
        for sid in unusual:
            self.stores.claude_session(self.dir, sid, 2000)
        self.assertEqual(self.run_cost("--dir", self.dir)["usd"], 3.0)

    def test_found_agent_must_have_a_row_with_expected_period_form_but_session_can_be_missing(self):
        self.stores.claude_session(self.dir, S1, 1000)
        self.stores.codex_rollout(S2, self.dir, 2000)
        self.stores.agy_conversation(S3, self.dir, 3000)
        listings = {
            "claude": row("claude", S4),
            "codex": row("codex", f"2026/12/01/rollout-2026-12-01T00-00-00-{S4}"),
            "antigravity": row("antigravity", S4),
        }
        for agent, listing in listings.items():
            others = [r for label, r in listings.items() if label != agent]
            for changed in (dict(listing, agent="renamed"), dict(listing, period="changed")):
                with self.subTest(agent=agent, changed=changed):
                    rows = [*others, changed]
                    self.listing(*rows)
                    err = self.run_cost("--dir", self.dir, rc=1,
                                        stderr=f"no rows for {agent} with the expected period form")
                    self.assertIn(f"ccusage@{VERSION}", err)
                    self.assertIn(f"agent labels: {sorted(r['agent'] for r in rows)}", err)
        self.listing(*listings.values())
        out = self.run_cost("--dir", self.dir)
        self.assertEqual([(s["session"], s["usd"]) for s in out["sessions"]], [(S1, 0), (S2, 0), (S3, 0)])

    def test_online_listing_shape_errors_are_fatal(self):
        self.online_case()
        bad = row("claude", S1, breakdown("new-model", (1, 2, 3, 4), 0.5))
        del bad["modelBreakdowns"][0]["cacheReadTokens"]
        for listing, error in (([bad], "cacheReadTokens"), ([], "no rows for claude"),
                               ([row("claude", "changed")], "expected period form")):
            with self.subTest(error=error):
                self.listing(*listing, online=True)
                self.run_cost("--dir", self.dir, rc=1, stderr=error)
        for text, error in (("{}", "no `session` list"), ("[]", "not a JSON object")):
            with self.subTest(error=error):
                self.listing(text=text, online=True)
                self.run_cost("--dir", self.dir, rc=1, stderr=error)

    def test_no_sessions_is_an_empty_report(self):
        out = self.run_cost("--dir", self.dir)
        self.assertEqual((out["sessions"], out["models"], out["usd"]), ([], [], 0))
        self.assertEqual(out["ccusage"], VERSION)
        self.assert_calls()

    def test_cleaned_worker_by_name(self):
        # no agents.json entry and no worktree left: the newest brief naming the worker gives the directory
        brief_files.write_brief(self.data, "w1", "/elsewhere", "w1", mtime=1, file="w1-old.md")
        brief_files.write_brief(self.data, "w1", self.dir, "w1", mtime=2)
        self.stores.claude_session(self.dir, S1, 1000)
        self.listing(row("claude", S1, breakdown("opus", (1, 0, 0, 1), 0.5)))
        out = self.run_cost("--name", "w1")
        self.assertEqual((out["dir"], [s["session"] for s in out["sessions"]], out["usd"]), (self.dir, [S1], 0.5))

    def test_dir_worker_by_name(self):
        brief_files.write_brief(self.data, "w2", workdir=self.dir)
        self.stores.claude_session(self.dir, "s", 1000)
        self.listing(row("claude", S1))
        self.assertEqual(self.run_cost("--name", "w2")["dir"], self.dir)

    def test_nothing_names_the_worker(self):
        brief_files.write_brief(self.data, "w1", self.dir, "w1")
        self.assertIn("nothing names worker w9", self.run_cost("--name", "w9", rc=1))

    def test_help_names_the_version_rule_and_every_key(self):
        out = self.run_cost("--dir", self.dir)
        keys = set(out) | set(out["pricing"]) | {"name", "agent", "session", "model", *cost.TOKENS, *cost.FIELDS.values()}
        for key in sorted(keys):
            with self.subTest(key=key):
                self.assertRegex(cost.__doc__, rf"\b{key}\b")
        self.assertIn("npx --before", cost.__doc__)
        self.assertIn("published at least 7 days before the run", cost.__doc__)
        self.assertIn("changed listing shape", cost.__doc__)
        help_text = " ".join(cost.__doc__.split())
        self.assertIn("An unlisted session costs 0 only when its agent has a row of the expected period form", help_text)
        self.assertIn("a found agent with no row of the expected period form", help_text)
        self.assertIn("an ambiguous session key or Claude filename", help_text)


if __name__ == "__main__":
    unittest.main()
