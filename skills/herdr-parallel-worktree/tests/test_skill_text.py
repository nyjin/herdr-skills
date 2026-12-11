"""The skill's own text stays in step with its code: the config check (agents.py) and SKILL.md's table name exactly
the keys of references/config.schema.json, SKILL.md points to the dispatch guide and names both ways a dispatching skill is
loaded (the `Skill` tool and a `/name` prompt), brief-filling.md documents the finalize-brief.py options that
write a brief's Environment and On completion sections, every `runs.py` call in the docs uses a real subcommand and
real options, cleanup.md explains every `work.state` that `runs.py scan` can report, every worker start line
passes `--add-dir "$BRIEFS"` only when the worker's arguments do not bypass permissions, and SKILL.md and cleanup.md
name the repository by its main checkout while a new worker starts from the checkout the session works in.
Run from the repo root: python3 -m unittest discover -s skills/herdr-parallel-worktree/tests -v
"""
import glob
import json
import os
import re
import sys
import unittest

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL_MD = os.path.join(SKILL_DIR, "SKILL.md")
SCHEMA = os.path.join(SKILL_DIR, "references", "config.schema.json")
BRIEF_FILLING = os.path.join(SKILL_DIR, "references", "brief-filling.md")
REFS = os.path.join(SKILL_DIR, "references")
RESUME = os.path.join(REFS, "resume.md")
DELIVER = os.path.join(REFS, "deliver.md")
PLACE = os.path.join(SKILL_DIR, "scripts", "place.py")
RUNS = os.path.join(SKILL_DIR, "scripts", "runs.py")
CLEANUP = os.path.join(REFS, "cleanup.md")
HOOKS_MD = os.path.join(REFS, "hooks.md")
REPO = os.path.dirname(os.path.dirname(SKILL_DIR))
sys.path.insert(0, os.path.join(SKILL_DIR, "scripts", "hooks"))
import manage  # noqa: E402
OPTION = re.compile(r"(?<![\w-])--[a-z][a-z-]*")
# `place.py <sub> <args>` up to the end of that command: a closing `)`, a pipe, `;`, `&&` or the end of the line
PLACE_CALL = re.compile(r'place\.py"?\s+([a-z]+)\b([^\n`)|;&]*)')
RUNS_CALL = re.compile(r'runs\.py"?\s+([a-z][a-z-]*)\b([^\n`)|;&]*)')
# a worker start: a `herdr agent start … --kind` command, or step 3's argument list quoted on its own
START = re.compile(r'herdr agent start .*--kind|-- "\$\{ARGS\[@\]\}"')
# the one condition every start uses: `--add-dir "$BRIEFS"` unless ARGS bypass permissions
ADD_BLOCK = """ADD=()
case " ${ARGS[*]} " in
  *" --dangerously-skip-permissions "*|*" --permission-mode bypassPermissions "*|*" --permission-mode=bypassPermissions "*) ;;
  *) ADD=(--add-dir "$BRIEFS") ;;
esac"""


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def doc_paths():
    yield SKILL_MD
    for f in sorted(os.listdir(REFS)):
        if f.endswith(".md"):
            yield os.path.join(REFS, f)


def help_text(script, sub):
    import subprocess
    import sys
    r = subprocess.run([sys.executable, script, sub, "--help"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout


def section(text, heading):
    """The body of the level-2 section whose heading starts with `heading`, up to the next level-2 heading."""
    m = re.search(r"^## " + re.escape(heading) + r".*?$(.*?)(?=^## |\Z)", text, re.M | re.S)
    return m.group(1) if m else ""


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
        # SKILL.md's config check is agents.py check-config: the keys it accepts are the schema's
        sys.path.insert(0, os.path.join(SKILL_DIR, "scripts"))
        import agents
        self.assertIn('agents.py" check-config', section(read(SKILL_MD), "Configuration"))
        self.assertEqual(set(agents.TOP_KEYS), schema_keys())
        self.assertEqual(set(agents.AGENTS), set(json.loads(read(SCHEMA))["properties"]["agents"]["properties"]))

    def test_config_table_lists_every_key(self):
        rows = set(re.findall(r"^\| `(\w+)` \|", section(read(SKILL_MD), "Configuration"), re.M))
        hooks_md = read(HOOKS_MD)
        self.assertEqual(rows | {k for k in schema_keys() if f"`{k}`" in hooks_md}, schema_keys())

    def test_skill_points_to_the_guide(self):
        self.assertTrue("references/dispatch.md" in read(SKILL_MD), "SKILL.md does not point to references/dispatch.md")

    def test_hooks_section_names_the_skill_load_path(self):
        self.assertTrue(section(read(SKILL_MD), "Hooks"), "SKILL.md has no Hooks section")
        self.assertIn("`Skill`", read(HOOKS_MD))

    def test_documented_hook_events_match_the_registration(self):
        events = set(manage.hook_entries(SKILL_DIR))
        hooks_md = read(HOOKS_MD)
        docs = {p: read(p) for p in (SKILL_MD, os.path.join(REPO, "README.md"), os.path.join(REPO, "README.ko.md"))}
        for name in ("SessionStart", "PreToolUse", "PostToolUse", "PostToolUseFailure", "UserPromptSubmit"):
            with self.subTest(name=name):
                self.assertEqual(name in hooks_md, name in events)
                if name not in events:
                    for path, text in docs.items():
                        self.assertNotIn(name, text, path)

    def test_docs_place_workers_with_place_py(self):
        for path in (SKILL_MD, *(os.path.join(REFS, f) for f in ("resume.md", "deliver.md", "dispatch.md"))):
            with self.subTest(doc=os.path.basename(path)):
                self.assertIn("scripts/place.py", read(path))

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

    def test_runs_py_records_placement(self):
        for path, cmd in ((SKILL_MD, "add"), (RESUME, "mark-open"), (RESUME, "relocate"), (DELIVER, "relocate")):
            # lines that run the command (they pass --name), not prose that mentions it
            lines = [l for l in read(path).splitlines() if re.search(r'runs\.py"? ' + cmd + r"\b.*--name", l)]
            with self.subTest(doc=os.path.basename(path), cmd=cmd):
                self.assertTrue(lines, f"no runs.py {cmd} line")
                for line in lines:
                    self.assertIn("--placement", line)

    def test_runs_py_calls_in_docs_exist(self):
        subs = {"root", "add", "scan", "mark-cleaned", "mark-open", "relocate", "show", "copy-ignored"}
        offered = {s: set(OPTION.findall(help_text(RUNS, s))) for s in subs}
        used = set()
        for path in doc_paths():
            for sub, rest in RUNS_CALL.findall(read(path)):
                used.add(sub)
                with self.subTest(doc=os.path.basename(path), call=f"runs.py {sub}{rest}"):
                    self.assertIn(sub, subs)
                    self.assertEqual(set(OPTION.findall(rest)) - offered[sub], set())
        self.assertTrue({"add", "scan", "mark-cleaned"} <= used, used)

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
        from_checkout = [l for l in text.splitlines()
                         if re.match(r"(BASE|FROM_BRANCH)=", l) or re.match(r"git -C \S+ (status|cat-file)", l)]
        self.assertEqual(len(from_checkout), 4, from_checkout)
        for line in from_checkout:
            with self.subTest(line=line):
                self.assertIn('git -C "$CHECKOUT"', line)
        self.assertIn("- Base: defaults to `CHECKOUT`'s current `HEAD`", text)
        self.assertIn("relative conventions resolve against ROOT", section(text, "1. Create the worktree"))
        # the repository template is read from the checkout the worker is based on, as before
        filling = read(BRIEF_FILLING)
        self.assertIn('"$CHECKOUT/.claude/herdr-brief-template.md"', filling)
        self.assertNotIn("$ROOT/.claude/", filling)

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

    def test_add_records_the_summary(self):
        # the cleanup list shows what each worker is for from this summary
        lines = [l for l in read(SKILL_MD).splitlines() if re.search(r'runs\.py"? add\b.*--name', l)]
        self.assertTrue(lines, "no runs.py add line in SKILL.md")
        for line in lines:
            self.assertIn("--summary", line)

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

    def test_start_lines_pass_add_dir_only_without_bypass(self):
        # user decision (2026-11-21): under bypass, `--add-dir` adds no access and brings Claude Code's directory
        # trust question, whose default "No, exit" closes the worker, so every start passes `"${ADD[@]}"` from the
        # same condition: written out where the start's block reads its arguments, or taken from step 3
        starts = []
        for path in doc_paths():
            text = read(path)
            lines = [l for l in text.splitlines() if START.search(l)]
            starts += lines
            for line in lines:
                with self.subTest(doc=os.path.basename(path), line=line):
                    self.assertIn('"${ADD[@]}"', line)
                    self.assertNotIn("--add-dir", line)
                    self.assertTrue(ADD_BLOCK in text or "with `ADD` set as step 3 sets it" in line, line)
            self.assertEqual(text.count("ADD=(--add-dir"), text.count(ADD_BLOCK), os.path.basename(path))
        self.assertGreaterEqual(len(starts), 2, starts)
        for path in (SKILL_MD, RESUME):
            self.assertIn(ADD_BLOCK, read(path), os.path.basename(path))

    def test_add_block_leaves_out_add_dir_only_under_bypass(self):
        import subprocess
        cases = {
            (): True,
            ("--enable-auto-mode",): True,
            ("--permission-mode", "acceptEdits"): True,
            ("--allow-dangerously-skip-permissions",): True,
            ("--dangerously-skip-permissions",): False,
            ("--model", "opus", "--dangerously-skip-permissions"): False,
            ("--permission-mode", "bypassPermissions"): False,
            ("--permission-mode=bypassPermissions",): False,
        }
        script = 'BRIEFS=/briefs; ARGS=("$@")\n' + ADD_BLOCK + '\nprintf "%s\\n" "${ADD[@]}"'
        for args, passed in cases.items():
            with self.subTest(args=args):
                r = subprocess.run(["bash", "-c", script, "_", *args], capture_output=True, text=True, check=True)
                self.assertEqual(r.stdout.split(), ["--add-dir", "/briefs"] if passed else [])

    def test_finalize_options_documented(self):
        text = read(BRIEF_FILLING)
        for opt in ("--outside", "--then", "--workdir"):
            with self.subTest(option=opt):
                self.assertTrue(opt in text, f"brief-filling.md does not document {opt}")


if __name__ == "__main__":
    unittest.main()
