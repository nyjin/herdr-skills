"""The skill's own text stays in step with its code: the config layers (config.py) and SKILL.md's tables name
exactly the keys and events of references/config.schema.json, SKILL.md points to the dispatch guide and defines owners and read-only workers, brief-filling.md documents the finalize-brief.py options that
write a brief's Environment and On completion sections, every `runs.py`, `start.py`, `send.py`, `agents.py` and
`config.py` call in the docs uses real subcommands and options, no doc records workers anywhere, cleanup.md explains
every `work.state` that `runs.py scan` can report and runs pre-cleanup before removing, an agent started by hand
takes its arguments from `agents.py argv`, and SKILL.md and cleanup.md name the repository by its main checkout while
a new worker starts from the checkout the session works in.
Run from the repo root: python3 -m unittest discover -s tests/herdr-parallel-worktree -v
"""
import glob
import json
import os
import re
import sys
import unittest
from skill_paths import REPO, SKILL_DIR

SKILL_MD = os.path.join(SKILL_DIR, "SKILL.md")
SCHEMA = os.path.join(SKILL_DIR, "references", "config.schema.json")
BRIEF_FILLING = os.path.join(SKILL_DIR, "references", "brief-filling.md")
REFS = os.path.join(SKILL_DIR, "references")
REOPEN = os.path.join(REFS, "reopen.md")
DELIVER = os.path.join(REFS, "deliver.md")
PLACE = os.path.join(SKILL_DIR, "scripts", "place.py")
RUNS = os.path.join(SKILL_DIR, "scripts", "runs.py")
START_PY = os.path.join(SKILL_DIR, "scripts", "start.py")
SEND_PY = os.path.join(SKILL_DIR, "scripts", "send.py")
AGENTS_PY = os.path.join(SKILL_DIR, "scripts", "agents.py")
CONFIG_PY = os.path.join(SKILL_DIR, "scripts", "config.py")
WAIT_PY = os.path.join(SKILL_DIR, "scripts", "wait.py")
MANAGE_PY = os.path.join(SKILL_DIR, "scripts", "hooks", "manage.py")
DISPATCH = os.path.join(REFS, "dispatch.md")
CLEANUP = os.path.join(REFS, "cleanup.md")
HOOKS_MD = os.path.join(REFS, "hooks.md")
sys.path.insert(0, os.path.join(SKILL_DIR, "scripts", "hooks"))
import manage  # noqa: E402
OPTION = re.compile(r"(?<![\w-])--[a-z][a-z-]*")
# `place.py <sub> <args>` up to the end of that command: a closing `)`, a pipe, `;`, `&&` or the end of the line
PLACE_CALL = re.compile(r'place\.py"?\s+([a-z]+)\b([^\n`)|;&]*)')
RUNS_CALL = re.compile(r'runs\.py"?\s+([a-z][a-z-]*)\b([^\n`)|;&]*)')
START_CALL = re.compile(r'start\.py"?([^\n`)|;&]*)')
SEND_CALL = re.compile(r'send\.py"?([^\n`)|;&]*)')
WAIT_CALL = re.compile(r'wait\.py"?([^\n`)|;&]*)')
AGENT_HOOKS_CALL = re.compile(r'manage\.py"? agent-hooks\b([^\n`)|;&]*)')
AGENTS_CALL = re.compile(r'(agents\.py|config\.py)"?\s+([a-z][a-z-]*)\b([^\n`)|;&]*)')
ARG_VALUE = re.compile(r"--arg=\S+")   # --arg=--yolo: the value is the agent's option, not the script's


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def doc_paths():
    yield SKILL_MD
    for f in sorted(os.listdir(REFS)):
        if f.endswith(".md"):
            yield os.path.join(REFS, f)


def help_text(script, sub=None):
    import subprocess
    import sys
    env = {k: v for k, v in os.environ.items() if k != "HERDR_PW_WORKER"}   # start.py refuses inside a worker
    r = subprocess.run([sys.executable, script, *([sub] if sub else []), "--help"], capture_output=True, text=True,
                       env=env)
    assert r.returncode == 0, r.stderr
    return r.stdout


def section(text, heading):
    """The body of the level-2 section whose heading starts with `heading`, up to the next level-2 heading."""
    m = re.search(r"^## " + re.escape(heading) + r".*?$(.*?)(?=^## |\Z)", text, re.M | re.S)
    return m.group(1) if m else ""


FENCE = re.compile(r"^\s*(`{3,}|~{3,})(\S*)")   # indented too: a block inside a list item
ASSIGNED = re.compile(r"^\s*([A-Za-z_]\w*)=")
READ = re.compile(r"\$\{?([A-Za-z_]\w*)")


def shell_blocks(text):
    """The text of each bash block of a Markdown text, in order."""
    blocks, lines, mark = [], None, None
    for line in text.splitlines():
        m = FENCE.match(line)
        if lines is None:
            if m:
                lines, mark = ([] if m.group(2) == "bash" else False), m.group(1)
        elif m and m.group(1)[0] == mark[0] and len(m.group(1)) >= len(mark) and not m.group(2):
            if lines is not False:
                blocks.append("\n".join(lines))
            lines = None
        elif lines is not False:
            lines.append(line)
    return blocks


def carried_variables(blocks):
    """(variable, where) for each shell variable a block, given as (where, text), reads that another block assigns
    and it does not: a variable does not survive between Bash calls, and each block is a call of its own."""
    assigns = [{m.group(1) for m in map(ASSIGNED.match, text.splitlines()) if m} for _, text in blocks]
    elsewhere = set().union(*assigns) if assigns else set()
    return [(v, where) for (where, text), own in zip(blocks, assigns) for v in dict.fromkeys(READ.findall(text))
            if v in elsewhere and v not in own]


def schema_keys():
    return set(json.loads(read(SCHEMA))["properties"])


class SkillTextTest(unittest.TestCase):
    def test_no_skill_text_carries_test_status(self):
        for path in [SKILL_MD] + glob.glob(os.path.join(SKILL_DIR, "references", "*.md")):
            self.assertNotIn("Not verified", read(path), path)

    def test_never_allows_relaying_the_users_answer_only(self):
        never = section(read(SKILL_MD), "Never")
        self.assertIn("herdr pane send-keys", never)

    def test_config_keys_match_the_schema(self):
        # SKILL.md's config check is config.py show: the keys its layers accept are the schema's
        sys.path.insert(0, os.path.join(SKILL_DIR, "scripts"))
        import config
        self.assertIn('config.py" show', section(read(SKILL_MD), "Configuration"))
        self.assertEqual({k for keys in config.LAYER_KEYS.values() for k in keys}, schema_keys())
        props = json.loads(read(SCHEMA))["properties"]
        self.assertEqual(set(config.AGENTS), set(props["agents"]["properties"]))
        self.assertEqual(set(config.EVENTS), set(props["events"]["properties"]))

    def test_config_tables_list_every_key_and_event(self):
        sys.path.insert(0, os.path.join(SKILL_DIR, "scripts"))
        import config
        rows = set(re.findall(r"^\| `([\w-]+)` \|", section(read(SKILL_MD), "Configuration"), re.M))
        self.assertEqual(rows, schema_keys() | set(config.EVENTS))

    def test_skill_points_to_the_guide(self):
        self.assertTrue("references/dispatch.md" in read(SKILL_MD), "SKILL.md does not point to references/dispatch.md")

    def test_hooks_section_names_the_generic_dispatch_path(self):
        self.assertTrue(section(read(SKILL_MD), "Hooks"), "SKILL.md has no Hooks section")
        self.assertIn("first", read(HOOKS_MD))
        self.assertIn("`Agent`", read(HOOKS_MD))
        self.assertIn("dispatch", read(HOOKS_MD))
        self.assertNotIn("`Skill`", read(HOOKS_MD))

    def test_template_uses_owner_and_read_only_worker_terms(self):
        workers = section(read(SKILL_MD), "Workers")
        for phrase in ("**Owner**", "**Read-only worker**", "**Only the owner writes in its worktree.**",
                       "no brief's `- Worktree:` line names its path", "**Worker folder**", "`--replace`", "`--tab-of`"):
            self.assertIn(phrase, workers)
        self.assertIn("Start a read-only worker only when", section(read(SKILL_MD), "6. Read-only workers"))
        for path in doc_paths():
            with self.subTest(path=path):
                text = read(path).lower()
                for old in ("superpowers", "<plan>-impl", "review tab"):
                    self.assertNotIn(old, text)

    def test_documented_hook_events_match_the_registration(self):
        events = set(manage.hook_entries(SKILL_DIR))
        hooks_md = read(HOOKS_MD)
        docs = {p: read(p) for p in (SKILL_MD, os.path.join(REPO, "README.md"), os.path.join(REPO, "README.ko.md"))}
        declared = re.search(r"registered by .*? for these events: ([^.]+)\.", hooks_md)
        self.assertIsNotNone(declared)
        self.assertEqual(set(re.split(r", | and ", declared.group(1))), events)
        for name in ("SessionStart", "PreToolUse", "PostToolUse", "PostToolUseFailure", "UserPromptSubmit"):
            with self.subTest(name=name):
                if name not in events:
                    for path, text in docs.items():
                        self.assertNotIn(name, text, path)

    def test_docs_place_workers_with_place_py(self):
        for path in (SKILL_MD, *(os.path.join(REFS, f) for f in ("reopen.md", "deliver.md"))):
            with self.subTest(doc=os.path.basename(path)):
                self.assertIn("scripts/place.py", read(path))
        self.assertIn("start.py", read(DISPATCH))

    def test_no_doc_lets_herdr_make_a_space(self):
        # `--cwd` lets herdr make a new top-level space for the repository; place.py decides the space instead
        for path in doc_paths():
            text = read(path)
            for bad in ("worktree create --cwd", "worktree open --cwd", "LOC=("):
                with self.subTest(doc=os.path.basename(path), text=bad):
                    self.assertNotIn(bad, text)

    def test_place_py_calls_in_docs_exist(self):
        subs = {"where", "worktree", "reopen"}
        offered = {s: set(OPTION.findall(help_text(PLACE, s))) for s in subs}
        used = 0
        for path in doc_paths():
            for sub, rest in PLACE_CALL.findall(read(path)):
                used += 1
                with self.subTest(doc=os.path.basename(path), call=f"place.py {sub}{rest}"):
                    self.assertIn(sub, subs)
                    self.assertEqual(set(OPTION.findall(rest)) - offered[sub], set())
        self.assertTrue(used, "no place.py call in the docs")

    def test_no_doc_records_a_worker(self):
        # workers are derived from their briefs, git and herdr: no registry file, no marking step
        gone = re.compile(r"runs\.json|mark-cleaned|mark-open|relocate|runs\.py\"? add|--from-branch")
        for path in list(doc_paths()) + glob.glob(os.path.join(SKILL_DIR, "scripts", "**", "*.py"), recursive=True):
            with self.subTest(doc=os.path.relpath(path, SKILL_DIR)):
                self.assertEqual(gone.findall(read(path)), [])

    def test_runs_py_calls_in_docs_exist(self):
        subs = {"root", "scan", "show"}
        offered = {s: set(OPTION.findall(help_text(RUNS, s))) for s in subs}
        used = set()
        for path in doc_paths():
            for sub, rest in RUNS_CALL.findall(read(path)):
                used.add(sub)
                with self.subTest(doc=os.path.basename(path), call=f"runs.py {sub}{rest}"):
                    self.assertIn(sub, subs)
                    self.assertEqual(set(OPTION.findall(rest)) - offered[sub], set())
        self.assertTrue({"scan", "show", "root"} <= used, used)

    def test_start_send_and_agents_calls_in_docs_exist(self):
        # every call of the scripts in SKILL.md and references/ uses options the script's parser accepts
        offered = {"start.py": set(OPTION.findall(help_text(START_PY))) | {"--arg"},
                   "send.py": set(OPTION.findall(help_text(SEND_PY)))}
        agent_subs = {"agents.py argv": set(OPTION.findall(help_text(AGENTS_PY, "argv"))),
                      "config.py show": set(OPTION.findall(help_text(CONFIG_PY, "show")))}
        used = {}
        for path in doc_paths():
            doc, text = os.path.basename(path), read(path)
            for script, pattern in (("start.py", START_CALL), ("send.py", SEND_CALL)):
                for rest in pattern.findall(text):
                    opts = set(OPTION.findall(ARG_VALUE.sub("--arg", rest)))
                    if opts:
                        used.setdefault(script, set()).add(doc)
                    with self.subTest(doc=doc, call=f"{script}{rest}"):
                        self.assertEqual(opts - offered[script], set())
            for script, sub, rest in AGENTS_CALL.findall(text):
                call = f"{script} {sub}"
                used.setdefault(call, set()).add(doc)
                with self.subTest(doc=doc, call=f"{call}{rest}"):
                    self.assertIn(call, agent_subs)
                    self.assertEqual(set(OPTION.findall(rest)) - agent_subs[call], set())
        self.assertIn("SKILL.md", used.get("start.py", ()))
        self.assertIn("SKILL.md", used.get("send.py", ()))
        self.assertIn("deliver.md", used.get("send.py", ()))
        self.assertIn("SKILL.md", used.get("config.py show", ()))
        self.assertIn("reopen.md", used.get("agents.py argv", ()))

    def test_wait_and_agent_hooks_calls_in_docs_exist(self):
        offered = {"wait.py": set(OPTION.findall(help_text(WAIT_PY))),
                   "agent-hooks": set(OPTION.findall(help_text(MANAGE_PY)))}
        used = {}
        for path in doc_paths():
            doc, text = os.path.basename(path), read(path)
            for script, pattern in (("wait.py", WAIT_CALL), ("agent-hooks", AGENT_HOOKS_CALL)):
                for rest in pattern.findall(text):
                    opts = set(OPTION.findall(rest))
                    if opts:
                        used.setdefault(script, set()).add(doc)
                    with self.subTest(doc=doc, call=f"{script}{rest}"):
                        self.assertEqual(opts - offered[script], set())
        self.assertLessEqual({"SKILL.md", "dispatch.md"}, used.get("wait.py", set()))
        self.assertIn("hooks.md", used.get("agent-hooks", ()))

    def test_results_come_from_reports_not_screens(self):
        # wait.py, not `herdr agent wait` or reading the screen, brings the results
        for path in (SKILL_MD, DISPATCH, DELIVER):
            with self.subTest(doc=os.path.basename(path)):
                self.assertNotIn("herdr agent wait", read(path))
        self.assertNotIn("--lines 200", read(SKILL_MD))
        self.assertIn("screen", section(read(SKILL_MD), "Never"))

    def test_no_text_from_before_reports_and_agent_guards(self):
        # codex and agy workers are guarded (hooks.md); a worker asks under `## Question`, never in its pane
        text = read(SKILL_MD)
        for old in ("claude sessions only", "in its own pane", "edits `~/.claude/settings.json` (a backup"):
            with self.subTest(text=old):
                self.assertNotIn(old, text)

    def test_agent_hook_events_are_documented(self):
        sys.path.insert(0, os.path.join(SKILL_DIR, "scripts"))
        import agents
        hooks_md = read(HOOKS_MD)
        events = {e for agent in ("codex", "agy") for e in manage.agent_hook_entries(agent, SKILL_DIR)}
        import tempfile
        old = os.environ.get("HERDR_SKILLS_DATA_HOME")
        with tempfile.TemporaryDirectory() as d:
            os.environ["HERDR_SKILLS_DATA_HOME"] = d
            try:
                with open(agents.claude_settings("x")) as f:
                    events |= set(json.load(f)["hooks"])
            finally:
                os.environ.pop("HERDR_SKILLS_DATA_HOME") if old is None else os.environ.__setitem__(
                    "HERDR_SKILLS_DATA_HOME", old)
        for event in sorted(events):
            with self.subTest(event=event):
                self.assertIn(f"`{event}`", hooks_md)
        for text in ("~/.codex/hooks.json", "~/.gemini/config/hooks.json", "/hooks", "trustedWorkspaces"):
            self.assertIn(text, hooks_md)

    def test_agent_commands_come_from_agents_py(self):
        # an agent's arguments are decided in agents.py alone (AgentsTest; no --add-dir for any agent); a doc that
        # starts an agent by hand takes its arguments from `agents.py argv`
        for path in doc_paths():
            text = read(path)
            with self.subTest(doc=os.path.basename(path)):
                self.assertNotIn("ADD=(--add-dir", text)
                for line in (l for l in text.splitlines() if l.lstrip().startswith("herdr agent start ")):
                    self.assertIn('"${ARGV[@]}"', line)
                    self.assertIn('agents.py" argv', text)

    def test_cleanup_runs_pre_cleanup_before_removing(self):
        # a failing pre-cleanup step keeps the worktree: the event comes before remove_command
        text = read(CLEANUP)
        self.assertLess(text.index("--event pre-cleanup"), text.index("<remove_command from scan>"))

    def test_reopen_runs_pre_start_in_a_recreated_worktree_only(self):
        # pre-start runs once the worktree is back and before the agent starts; never post-start
        text = read(REOPEN)
        recreate = section(text, "2. Recreate")
        self.assertIn("--event pre-start", recreate)
        self.assertEqual(text.count("--event pre-start"), recreate.count("--event pre-start"))
        self.assertLess(text.index("--event pre-start"), text.index('agents.py" argv'))
        self.assertNotIn("post-start", text.replace("never fires `post-start`", ""))

    def test_cleanup_scans_the_current_repository_or_all(self):
        scans = [rest for sub, rest in RUNS_CALL.findall(read(CLEANUP)) if sub == "scan"]
        self.assertTrue(any("--root" in r for r in scans), scans)
        self.assertTrue(any("--all" in r for r in scans), scans)

    def test_root_is_the_main_checkout_and_workers_start_from_the_checkout(self):
        # ROOT names the repository by its main checkout, also from a linked worktree (records, the cleanup list,
        # relative conventions); BASE, FROM_BRANCH and the uncommitted-changes check come from CHECKOUT
        text = read(SKILL_MD)
        pre = section(text, "0. Preconditions")
        self.assertIn('runs.py" root --path "<target path>"', pre)
        self.assertIn("the repository's main checkout, also when this session works in a linked worktree", pre)
        self.assertIn("remember `ROOT`, `CHECKOUT` and", pre)
        self.assertNotIn("--show-toplevel)", text)
        from_checkout = [l for l in text.splitlines() if re.match(r"git -C \S+ (status|cat-file)", l)]
        self.assertEqual(len(from_checkout), 2, from_checkout)
        for line in from_checkout:
            with self.subTest(line=line):
                self.assertIn('git -C "$CHECKOUT"', line)
        # start.py takes BASE and the branch to merge back to from the checkout it is given (StartTest)
        starts = [rest for rest in START_CALL.findall(text) if "--branch" in rest]
        self.assertTrue(starts)
        for rest in starts:
            self.assertIn('--root "$CHECKOUT"', rest)
        self.assertIn("- **Base**: defaults to `CHECKOUT`'s current `HEAD`", text)
        self.assertIn("relative conventions resolve against ROOT", section(text, "1. Decide each worker"))

    def test_cleanup_scans_the_repository_by_its_main_checkout(self):
        scan = section(read(CLEANUP), "1. Scan")
        self.assertIn("the repository this session works in, named by its main checkout, also when the session "
                      "works in a linked worktree of it", scan)
        self.assertNotIn("--show-toplevel", scan)
        self.assertIn("by its main checkout, also from a linked worktree of it", section(read(SKILL_MD),
                                                                                      "4. Wait and watch"))

    def test_list_after_start_leaves_out_this_runs_workers(self):
        # user decision: workers started a moment ago are not candidates for anything, so the list shown after
        # starting them neither lists nor names them; a cleanup the user asks for lists every worker
        self.assertIn("leave out every worker this run started", section(read(CLEANUP), "2. Show and ask"))
        self.assertIn("leaving out every worker this run started", section(read(SKILL_MD), "4. Wait and watch"))

    def test_list_shows_status_first_in_the_scans_order(self):
        # user decision: status is the leftmost column, then the number to pick by; rows keep the scan's order,
        # which runs.py sorts by status (done, working, idle, then any other)
        show = section(read(CLEANUP), "2. Show and ask")
        header = next((l for l in show.splitlines() if l.startswith("| ") and "Name" in l), "")
        self.assertTrue(header.startswith("| Status | # | Name |"), header)
        self.assertIn("in the scan's order (by status)", show)
        self.assertIn("in the same order", show)

    def test_cleanup_documents_every_work_state(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("runs", RUNS)
        runs = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runs)
        text = read(CLEANUP)
        for state in runs.WORK_STATES:
            with self.subTest(state=state):
                self.assertIn(f"| `{state}` |", text)

    def test_cleanup_names_every_cache_the_scan_leaves_uncounted(self):
        # the user reads in cleanup.md which ignored files the list does not count; it must match runs.CACHES
        import importlib.util
        spec = importlib.util.spec_from_file_location("runs", RUNS)
        runs = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runs)
        text = read(CLEANUP)
        for name in sorted(runs.CACHES) + [f"*{s}" for s in runs.CACHE_SUFFIXES]:
            with self.subTest(cache=name):
                self.assertIn(f"`{name}`", text)

    def test_deliver_sends_a_separate_task_to_a_fresh_session(self):
        # user decision: more of a worker's task continues its session; a separate task starts a fresh one under the
        # same name with start.py --replace, only while its tab is there and never while the worker is working,
        # blocked or running its own background task; unsure means continue
        choice = section(read(DELIVER), "Same session or a fresh one")
        self.assertIn("**Continuation**", choice)
        self.assertIn("**Separate task**", choice)
        self.assertIn("When unsure, continue in the same session.", choice)
        self.assertRegex(choice, r'start\.py" --replace --name <name> ')
        self.assertIn("never while it is `working` or `blocked`, nor while its `agents.json` entry has "
                      "`background: true`", choice)
        self.assertIn("Replace it only when the entry is `state: open` with `pane` set", choice)
        self.assertLess(read(DELIVER).index("## Same session or a fresh one"), read(DELIVER).index("## 1. "))
        self.assertIn("a separate task into a fresh one (`start.py --replace`)", read(SKILL_MD))

    def test_carried_variables_boundaries(self):
        def blocks(*bodies, fence="```bash", indent=""):
            text = "".join(f"{indent}{fence}\n{indent}{b}\n{indent}```\n\ntext\n\n" for b in bodies)
            return list(enumerate(shell_blocks(text)))
        self.assertEqual(carried_variables(blocks('X="$(a)"\necho "$X"')), [])               # one block: allowed
        self.assertEqual(carried_variables(blocks('X="$(a)"', 'b --x "$X"')), [("X", 1)])
        self.assertEqual(carried_variables(blocks('X="$(a)"', 'b --x "${X}"')), [("X", 1)])
        self.assertEqual(carried_variables(blocks('X=1', 'X=2\nb "$X"')), [])                  # set again: allowed
        self.assertEqual(carried_variables(blocks('X=1', 'b "$X"', indent="  ")), [("X", 1)])  # in a list item
        self.assertEqual(carried_variables(blocks('X=1', 'b "$X"', fence="```text")), [])     # not shell
        self.assertEqual(carried_variables(blocks('b "$ROOT"')), [])                           # set by no block

    def test_no_doc_block_reads_a_variable_another_block_set(self):
        # SKILL.md: shell variables do not survive between Bash calls; a block prints what a later one needs
        blocks = [(f"{os.path.basename(path)} block {i + 1}", text) for path in doc_paths()
                  for i, text in enumerate(shell_blocks(read(path)))]
        self.assertGreater(len(blocks), 20)
        self.assertEqual(carried_variables(blocks), [])

    def test_finalize_options_documented(self):
        text = read(BRIEF_FILLING)
        for opt in ("--outside", "--then", "--workdir", "--read-only"):
            with self.subTest(option=opt):
                self.assertTrue(opt in text, f"brief-filling.md does not document {opt}")


if __name__ == "__main__":
    unittest.main()
