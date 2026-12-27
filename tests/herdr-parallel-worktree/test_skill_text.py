"""Pin the skill's workflow, ownership, cleanup and handoff rules.
Run from the repo root: python3 -m unittest discover -s tests/herdr-parallel-worktree -v
"""
import glob
import json
import os
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

from doc_test_support import (
    BRIEF_TEMPLATE,
    REFS,
    RUNS_CALL,
    SKILL_MD,
    START_CALL,
    doc_paths,
    markdown_parts,
    read,
    section,
)
from skill_paths import REPO, SKILL_DIR

REOPEN = os.path.join(REFS, "reopen.md")
DELIVER = os.path.join(REFS, "deliver.md")
DISPATCH = os.path.join(REFS, "dispatch.md")
CLEANUP = os.path.join(REFS, "cleanup.md")
HOOKS_MD = os.path.join(REFS, "hooks.md")
CONFIG_MD = os.path.join(REFS, "configuration.md")
PARALLEL = os.path.join(REFS, "parallel-branches.md")
WITHOUT_WT = os.path.join(REFS, "without-worktree.md")
sys.path.insert(0, os.path.join(SKILL_DIR, "scripts", "hooks"))
import manage  # noqa: E402

ASSIGNED = re.compile(r"^\s*([A-Za-z_]\w*)=")
READ = re.compile(r"\$\{?([A-Za-z_]\w*)")


def shell_blocks(text):
    """The text of each bash block of a Markdown text, in order."""
    return ["\n".join(lines) for language, lines in markdown_parts(text) if language == "bash"]


def carried_variables(blocks):
    """(variable, where) for each shell variable a block, given as (where, text), reads that another block assigns
    and it does not: a variable does not survive between Bash calls, and each block is a call of its own."""
    assigns = [{m.group(1) for m in map(ASSIGNED.match, text.splitlines()) if m} for _, text in blocks]
    elsewhere = set().union(*assigns) if assigns else set()
    return [(v, where) for (where, text), own in zip(blocks, assigns) for v in dict.fromkeys(READ.findall(text))
            if v in elsewhere and v not in own]


class SkillTextTest(unittest.TestCase):
    def test_no_skill_text_carries_test_status(self):
        for path in [SKILL_MD] + glob.glob(os.path.join(SKILL_DIR, "references", "*.md")):
            self.assertNotIn("Not verified", read(path), path)

    def test_never_allows_relaying_the_users_answer_only(self):
        never = section(read(SKILL_MD), "Never")
        self.assertIn("herdr pane send-keys", never)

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
                       "no brief's `- Worktree:` line names its path", "**Worker folder**", "`--replace`", "`--tab-of`",
                       "new work starts a fresh session in a new tab under the same name, which closes the old one"):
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
        # The next bullet describes per-worker settings, which have a separate SessionStart marker.
        settings = re.search(r"^- claude's user settings .*?: (.+)$", hooks_md, re.MULTILINE)
        self.assertIsNotNone(settings)
        self.assertEqual(set(re.findall(r"`([A-Z]\w+)`", settings.group(1))), events)
        self.assertIn("(`UserPromptSubmit` for claude).", hooks_md)
        for name in ("SessionStart", "PreToolUse", "PostToolUse", "PostToolUseFailure", "UserPromptSubmit"):
            with self.subTest(name=name):
                if name not in events:
                    for path, text in docs.items():
                        self.assertNotIn(name, text, path)

    def test_start_places_workers(self):
        step = section(read(SKILL_MD), "1. Decide each worker")
        self.assertIn("`placement: tab`", step)
        self.assertIn("do not open it from herdr's worktree view while the worker runs there", step)

    def test_no_doc_lets_herdr_make_a_space(self):
        # `--cwd` lets herdr make a new top-level space for the repository; place.py decides the space instead
        for path in doc_paths():
            text = read(path)
            for bad in ("worktree create --cwd", "worktree open --cwd", "LOC=("):
                with self.subTest(doc=os.path.basename(path), text=bad):
                    self.assertNotIn(bad, text)

    def test_no_doc_records_a_worker(self):
        # workers are derived from their briefs, git and herdr: no registry file, no marking step
        gone = re.compile(r"runs\.json|mark-cleaned|mark-open|relocate|runs\.py\"? add|--from-branch")
        for path in list(doc_paths()) + glob.glob(os.path.join(SKILL_DIR, "scripts", "**", "*.py"), recursive=True):
            with self.subTest(doc=os.path.relpath(path, SKILL_DIR)):
                self.assertEqual(gone.findall(read(path)), [])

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
        for agent in ("codex", "agy"):
            with self.subTest(agent=agent):
                registration = re.search(rf"^- {agent}: (.+)$", hooks_md, re.MULTILINE)
                self.assertIsNotNone(registration)
                events = set(re.findall(r"`([A-Z][A-Za-z]+)`", registration[1]))
                self.assertEqual(events, set(manage.agent_hook_entries(agent, SKILL_DIR)))
        with (tempfile.TemporaryDirectory() as d, patch.dict(os.environ, HERDR_SKILLS_DATA_HOME=d),
              open(agents.claude_settings("x")) as f):
            events = set(json.load(f)["hooks"])
        for event in sorted(events):
            with self.subTest(event=event):
                self.assertIn(f"`{event}`", hooks_md)
        for text in ("~/.codex/hooks.json", "~/.gemini/config/hooks.json", "/hooks", "trustedWorkspaces"):
            self.assertIn(text, hooks_md)

    def test_docs_leave_agent_start_to_start_py(self):
        for path in doc_paths():
            with self.subTest(doc=os.path.basename(path)):
                text = read(path)
                self.assertNotIn("ADD=(--add-dir", text)
                self.assertNotRegex(text, r"(?m)^\s*herdr agent start\b")

    def test_reopen_runs_start_steps_on_an_existing_branch(self):
        recreate = section(read(REOPEN), "3. Start it on its branch")
        self.assertIn("--existing", recreate)
        self.assertIn("Its `pre-start` and `post-start` steps run as for any new worker", recreate)
        self.assertIn("a cleaned worker reopened with `--existing` included", section(read(CONFIG_MD), "Events"))
        self.assertIn("base` in its output is the branch's tip at the start", recreate)
        self.assertIn("`start.py --replace` places it again", section(read(REOPEN), "1. Find the worker"))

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
        self.assertIn("the repository's main checkout, also when this session works in a linked worktree",
                      section(read(SKILL_MD), "0. Preconditions"))

    def test_list_after_start_leaves_out_this_runs_workers(self):
        # user decision: workers started a moment ago are not candidates for anything, so the list shown after
        # starting them neither lists nor names them; a cleanup the user asks for lists every worker
        self.assertIn("leave out the workers whose start this same report announces",
                      section(read(CLEANUP), "2. Show and ask"))
        self.assertIn("`references/cleanup.md` sections 1 and 2", section(read(SKILL_MD), "4. Wait and watch"))

    def test_list_shows_status_first_in_the_scans_order(self):
        # user decision: status is the leftmost column, then the number to pick by; rows keep the scan's order,
        # which runs.py sorts by status (done, working, idle, then any other)
        show = section(read(CLEANUP), "2. Show and ask")
        header = next((l for l in show.splitlines() if l.startswith("| ") and "Name" in l), "")
        self.assertTrue(header.startswith("| Status | # | Name |"), header)
        self.assertIn("entries of `workers`, then of `tab_workers`, each in the scan's order", show)
        self.assertIn("in the same order", show)

    def test_cleanup_comes_up_at_three_moments_and_says_whether_the_work_is_finished(self):
        # user decision: the end report of a task or plan lists the cleanable workers too, those without a worktree
        # included, each with whether its work is finished; the pick stays the user's
        text, cleanup = read(SKILL_MD), read(CLEANUP)
        self.assertEqual(len([l for l in section(cleanup, "When").splitlines() if l.startswith("- **")]), 3)
        self.assertIn("**Cleanable workers**", section(text, "5. Collect results"))
        never = next(l for l in section(text, "Never").splitlines() if "Clean up a worker the user did not pick" in l)
        self.assertIn("(step 4), the end report of a task or plan (step 5) and the user's own request", never)
        show = section(cleanup, "2. Show and ask")
        for value in ("`finished`", "`not finished: <what is left>`", "`unknown`"):
            self.assertIn(value, show)

    def test_open_questions_follow_the_report_in_full(self):
        # user decision: users kept asking what a question named by its number was about
        deciding = section(read(SKILL_MD), "Deciding and stopping")
        self.assertIn("the report, then the open questions, then the cleanable workers", deciding)
        self.assertIn("again in full, never by its number alone", deciding)
        self.assertIn("Only the cleanup pick carries no recommendation", deciding)

    def test_briefs_and_follow_ups_avoid_shell_expansion_and_finished_briefs(self):
        # user decision: only the two ways with a reason against them are out; a quoted heredoc is not one of them
        text = read(SKILL_MD)
        step = section(text, "2. Write the brief")
        self.assertIn("a quoted heredoc such as `<<'EOF'`", step)
        self.assertIn("text the shell expands (an unquoted heredoc, text inside double quotes)", step)
        self.assertIn("copying or editing a finished brief", step)
        self.assertIn("Write it like a brief (SKILL.md step 2)", section(read(DELIVER), "2. Write the follow-up"))
        self.assertIn("never in the worker's worktree or target folder", section(text, "4. Wait and watch"))

    def test_wait_is_the_only_way_to_wait_for_a_worker(self):
        step = section(read(SKILL_MD), "4. Wait and watch")
        self.assertIn("no `sleep` before reading its state or its screen, no loop or script over herdr", step)
        self.assertIn('runs.py" scan --all --name <name>', step)

    def test_merge_message_needs_no_file(self):
        # `git merge -F -` fails: git merge reads no message from standard input
        parallel = read(os.path.join(REFS, "parallel-branches.md"))
        self.assertIn("merge --no-ff <branch> -m '<subject>' -m '<body>' -m '<trailers>'", parallel)
        self.assertIn("Write no message file", parallel)
        self.assertIn("`references/parallel-branches.md`", section(read(SKILL_MD), "7. Clean up and reopen"))

    def test_replace_refusals_in_the_command_and_state_rows(self):
        text = read(SKILL_MD)
        commands = section(text, "Commands")
        replace = next(row for row in commands.splitlines() if row.startswith("| `start.py --replace` |"))
        self.assertIn('while worker state `working` or `blocked`, condition "being viewed" or "own background task": '
                      'it says why and leaves the old tab open', replace)
        states = section(text, "States").splitlines()
        background = 'condition "own background task": its turn-end hook reports its own background task still running'
        for label in ("`working`", "`blocked`", background):
            with self.subTest(state=label):
                row = next((line for line in states if line.startswith(f"| {label} |")), "")
                self.assertIn("`start.py --replace` refuses", row)

    def test_deliver_sends_a_separate_task_to_a_fresh_session(self):
        # user decision: more of a worker's task continues its session; a separate task starts a fresh one under the
        # same name with start.py --replace. Check for local changes before the new session starts.
        choice = section(read(DELIVER), "Same session or a fresh one")
        self.assertIn("**Continuation**", choice)
        self.assertIn("**Separate task**", choice)
        self.assertIn("When unsure, continue in the same session.", choice)
        self.assertRegex(choice, r'start\.py" --replace --name <name> ')
        self.assertIn("git -C <worktree> status --porcelain", choice)
        self.assertIn("Replace it only when the entry is `state: open` with `pane` set", choice)
        self.assertIn("otherwise go to step 3", choice)
        self.assertIn("Reopen the worker with `references/reopen.md`", section(read(DELIVER), "3. Make sure"))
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

    def test_start_finalizes_each_worker_mode(self):
        text = read(SKILL_MD)
        self.assertIn("--outside \"<worker folder>\" \"worker folder\"", section(text, "3. Start the worker"))
        self.assertIn("read-only closing paragraph (no commit, write only in the owner's worker folder)",
                      section(text, "6. Read-only workers"))
        self.assertIn("`start.py --dir`", read(WITHOUT_WT))
        without = read(WITHOUT_WT)
        for phrase in ("closing paragraph says not to commit", "outside git or ignored by it",
                       "changes no file git tracks and never commits", "HERDR_PW_WORKER=<name>",
                       "Never start such a session with a bare `herdr tab create`",
                       "Its name must differ from every running worker's",
                       "step 4's wait without names covers it",
                       "`start.py --replace` starts a fresh session", "The cleanable list shows it while its agent runs"):
            self.assertIn(phrase, without)
        template = read(BRIEF_TEMPLATE)
        self.assertIn("Environment and Worker role sections", template)
        self.assertIn("What the task does once its work is done is its last step.", template)

    def test_parallel_branch_check_uses_merge_tree_without_checkout(self):
        self.assertIn("`references/parallel-branches.md`", section(read(SKILL_MD), "5. Collect results"))
        text = read(PARALLEL)
        for phrase in ("git 2.38 or later", "use no other method", "merge-tree --write-tree",
                       "commit-tree", "Neither command moves a branch or touches a checkout.",
                       "the worker whose branch comes later in the merge order",
                       "only when the user asks", "run the repository's checks on the result",
                       "no worker is started to integrate them"):
            with self.subTest(rule=phrase):
                self.assertIn(phrase, text)


if __name__ == "__main__":
    unittest.main()
