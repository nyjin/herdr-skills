"""Command options, config tables and the cleanup help contract match the skill's code."""
import json
import os
import re
import unittest

from doc_test_support import (
    OPTION,
    REFS,
    SKILL_MD,
    START_CALL,
    WORKERS_CALL,
    doc_paths,
    help_text,
    read,
    section,
)
from skill_paths import SKILL_DIR

SCHEMA = os.path.join(REFS, "config.schema.json")
WORKERS = os.path.join(SKILL_DIR, "scripts", "workers.py")
START_PY = os.path.join(SKILL_DIR, "scripts", "start.py")
SEND_PY = os.path.join(SKILL_DIR, "scripts", "send.py")
CONFIG_PY = os.path.join(SKILL_DIR, "scripts", "config.py")
WAIT_PY = os.path.join(SKILL_DIR, "scripts", "wait.py")
COST_PY = os.path.join(SKILL_DIR, "scripts", "cost.py")
HOOKS_PY = os.path.join(SKILL_DIR, "scripts", "hooks.py")
DISPATCH = os.path.join(REFS, "dispatch.md")
CLEANUP = os.path.join(REFS, "cleanup.md")
HOOKS_MD = os.path.join(REFS, "hooks.md")
CONFIG_MD = os.path.join(REFS, "configuration.md")
SEND_CALL = re.compile(r'send\.py"?([^\n`)|;&]*)')
WAIT_CALL = re.compile(r'wait\.py"?([^\n`)|;&]*)')
CONFIG_CALL = re.compile(r'config\.py"?\s+([a-z][a-z-]*)\b([^\n`)|;&]*)')
HOOKS_CALL = re.compile(r'hooks\.py"?\s+(on|off|remove|status|<on\|off\|remove\|status>)([^\n`)|;&]*)')
ARG_VALUE = re.compile(r"--arg=\S+")   # --arg=--yolo is an agent's option, not the script's


def schema_keys():
    return set(json.loads(read(SCHEMA))["properties"])


class DocContractsTest(unittest.TestCase):
    def test_documented_script_runtime(self):
        for path in doc_paths():
            for line in read(path).splitlines():
                if re.search(r'<skill directory>/scripts/[a-z]+\.py"', line):
                    self.assertIn('uv run --quiet --script "<skill directory>/scripts/', line)

    def test_launch_facts_and_settings(self):
        self.assertIn("`--settings` with inline JSON", read(os.path.join(REFS, "hooks.md")))
        for fact in ("hpw_name", "hpw_launch", "hpw_orchestrator", "HERDR_PW_DIR", "HERDR_PW_AGENT",
                     "HERDR_PW_HOME", "HERDR_PW_WORKER", "- Mode:", "- Agent:", "metadata_token_limit"):
            self.assertIn(fact, help_text(START_PY))

    def test_worker_records_and_recovery(self):
        skill = read(SKILL_MD)
        for key in ("herdr agent get", "hpw_launch", "hpw_cursor", "finalized brief"):
            self.assertIn(key, skill)
        for doc in (help_text(START_PY), skill):
            self.assertIn("failed after", doc)
            self.assertNotIn("agents.json", doc)
        for doc in (help_text(WAIT_PY), skill):
            self.assertIn("lock cannot be opened", doc)
        delivery = read(os.path.join(REFS, "deliver.md")).split("## 1. ")[1]
        self.assertLess(delivery.index("herdr agent get"), delivery.index("workers.py"))
        self.assertIn("hpw_launch", delivery)
        self.assertIn("HERDR_PW_DIR", read(os.path.join(REFS, "hooks.md")))

    def test_failed_start_recovery_choices(self):
        line = next(row for row in read(SKILL_MD).splitlines() if row.startswith("- 1: for a codex"))
        for text in (line, help_text(START_PY)):
            self.assertIn("follow the message", text)
            self.assertNotIn("--replace --name <name>", text)
            self.assertNotIn("remove the worktree and branch", text)

    def test_config_keys_match_the_schema(self):
        # config.py show is the configuration contract; its layers accept exactly the keys in the schema.
        from hpw.state import config
        self.assertIn('config.py" show', section(read(SKILL_MD), "0. Preconditions"))
        self.assertIn("`config.py show`", section(read(CONFIG_MD), "Configuration"))
        self.assertEqual({k for keys in config.LAYER_KEYS.values() for k in keys}, schema_keys())
        props = json.loads(read(SCHEMA))["properties"]
        self.assertEqual(set(config.AGENTS), set(props["agents"]["properties"]))
        self.assertEqual(set(config.EVENTS), set(props["events"]["properties"]))

    def test_config_tables_list_every_key_and_event(self):
        from hpw.state import config
        for heading, expected in (("Configuration", schema_keys()), ("Events", set(config.EVENTS))):
            with self.subTest(heading=heading):
                rows = re.findall(r"^\| `([\w-]+)` \|", section(read(CONFIG_MD), heading), re.MULTILINE)
                self.assertCountEqual(rows, expected)

    def test_workers_py_calls_in_docs_exist(self):
        subs = {"root", "scan", "show", "clean"}
        offered = {s: set(OPTION.findall(help_text(WORKERS, s))) for s in subs}
        used = set()
        for path in doc_paths():
            for sub, rest in WORKERS_CALL.findall(read(path)):
                used.add(sub)
                with self.subTest(doc=os.path.basename(path), call=f"workers.py {sub}{rest}"):
                    self.assertIn(sub, subs)
                    self.assertEqual(set(OPTION.findall(rest)) - offered[sub], set())
        self.assertEqual(used, subs)

    def test_start_send_calls_in_docs_exist(self):
        # Every documented command uses options its parser accepts.
        for script, pattern, path, expected in (
                ("start.py", START_CALL, START_PY, {"SKILL.md", "deliver.md", "reopen.md", "without-worktree.md"}),
                ("send.py", SEND_CALL, SEND_PY, {"SKILL.md", "deliver.md"})):
            offered = set(OPTION.findall(help_text(path)))
            used = set()
            for doc in doc_paths():
                for rest in pattern.findall(read(doc)):
                    opts = set(OPTION.findall(ARG_VALUE.sub("--arg", rest)))
                    if opts:
                        used.add(os.path.basename(doc))
                    with self.subTest(doc=os.path.basename(doc), call=f"{script}{rest}"):
                        self.assertEqual(opts - offered, set())
            self.assertLessEqual(expected, used)

    def test_config_show_calls_in_docs_exist(self):
        offered = set(OPTION.findall(help_text(CONFIG_PY, "show")))
        used = set()
        for path in doc_paths():
            for sub, rest in CONFIG_CALL.findall(read(path)):
                used.add(os.path.basename(path))
                with self.subTest(doc=os.path.basename(path), call=sub + rest):
                    self.assertEqual(sub, "show")
                    self.assertEqual(set(OPTION.findall(rest)) - offered, set())
        self.assertLessEqual({"SKILL.md", "configuration.md"}, used)

    def test_wait_calls_in_docs_exist(self):
        offered = set(OPTION.findall(help_text(WAIT_PY)))
        for path in doc_paths():
            for rest in WAIT_CALL.findall(read(path)):
                with self.subTest(doc=os.path.basename(path), call=f"wait.py{rest}"):
                    self.assertEqual(set(OPTION.findall(rest)) - offered, set())
        step = section(read(SKILL_MD), "4. Wait and watch")
        self.assertIn('wait.py" --plain --timeout-ms', step)
        self.assertIn("Run it without names", step)
        self.assertIn("`wait.py` without names", section(read(DISPATCH), "4. Waiting"))

    def test_cost_command_prints_the_table(self):
        self.assertIn('cost.py" --table --name', section(read(SKILL_MD), "7. Clean up and reopen"))
        self.assertIn("--table", OPTION.findall(help_text(COST_PY)))

    def test_hooks_calls_in_docs_exist(self):
        help_output = help_text(HOOKS_PY)
        offered = set(OPTION.findall(help_output))
        choices = set(re.search(r"\{([a-z,]+)\}", help_output)[1].split(","))
        used = set()
        for path in doc_paths():
            for action, rest in HOOKS_CALL.findall(read(path)):
                actions = set(action.strip("<>").split("|"))
                used.update(actions)
                with self.subTest(doc=os.path.basename(path), call=f"hooks.py {action}{rest}"):
                    self.assertLessEqual(actions, choices)
                    self.assertEqual(set(OPTION.findall(rest)) - offered, set())
        self.assertEqual(used, choices)
        self.assertIn('hooks.py" <on|off|remove|status> --skill-dir', section(read(HOOKS_MD), "Managing the hooks"))

    def test_cleanup_runs_pre_cleanup_before_removing(self):
        self.assertIn("runs its `pre-cleanup` steps, then removes its worktree", section(read(CLEANUP), "Commands"))
        self.assertRegex(help_text(WORKERS), r"run\s+pre-cleanup steps, recheck blockers and remove")
        self.assertIn("before the worktree is removed", section(read(CONFIG_MD), "Events"))

    def test_cleanup_documents_every_work_state(self):
        from hpw.workers import worktrees as runs
        text = help_text(WORKERS)
        work_state = text.split("Work state describes integration, never blocks cleanup:", 1)[1].split("work.into", 1)[0]
        documented = re.findall(r"^    ([a-z_]+):", work_state, re.MULTILINE)
        self.assertCountEqual(documented, runs.WORK_STATES)
        self.assertIn("its fields: `workers.py --help`", section(read(CLEANUP), "1. Scan"))

    def test_cleanup_names_every_cache_the_scan_leaves_uncounted(self):
        from hpw.workers import worktrees as runs
        text = help_text(WORKERS)
        caches = re.search(r"Cache names: (.*?);\s+suffixes (.*?)\. Build outputs are counted", text, re.DOTALL)
        self.assertIsNotNone(caches)
        self.assertEqual(set(re.split(r",\s+", caches[1])), runs.CACHES)
        self.assertCountEqual(re.split(r",\s+", caches[2]), runs.CACHE_SUFFIXES)
        self.assertIn("ignored.files and bytes exclude caches", text)


if __name__ == "__main__":
    unittest.main()
