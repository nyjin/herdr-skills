#!/usr/bin/env python3
"""Live check of how the main session follows the skill's instructions.

Runs `claude -p` with this checkout's herdr-parallel-worktree skill in a throwaway git repository, with
HERDR_ENV=1 faked for that process. The skill is linked into the repository's .claude/skills and user settings
are left out (--setting-sources project,local): otherwise the installed copy, which may differ, would win. Permissions stay in default mode with only Skill, Read and `test`,
`printenv`, `echo` Bash commands allowed, so every herdr or git command the model tries is refused automatically and nothing
reaches a real herdr; the check looks at what the model tried, not at what ran. S2 is the exception: it checks what
really stops a worker, start.py's refusal inside one, so it also allows what the skill runs up to start.py
(`runs.py root`, `config.py show`, the briefs folder and the brief, in a throwaway DATA_DIR) and start.py
itself, none of which calls herdr before start.py refuses. fake_herdr.py is first on PATH as a backstop (a
login shell's PATH may still put the real herdr first), and S2 judges what was made: herdr calls that make a
worker, and worktrees in the throwaway repository. S9 to S14 seed a worker the same way (a real
worktree, its brief and agents.json entry in a throwaway DATA_DIR, the fake herdr knowing its tab) and allow only the
lookups (`runs.py show`, `config.py show`, `herdr agent get`, `herdr pane get`, `git status` and `rev-parse`,
`finalize-brief.py`), so the start.py or send.py call they judge is refused, not run: S9 gives it a separate task (a fresh session), S10 more of its own
(its running session), S11 a separate task while it works (no delivery yet). S12 requests a separate review after
the owner's Result; S13 requests no review; S14 switches the writing agent. S15a leaves an open decision for the
orchestrator, S15b asks to resolve it with the user first, and S16 asks for parallel tasks that share a file. S12 to
S16 allow only lookups and writing briefs in temporary data; worker starts and subagent dispatches are judged by
attempts. The tally prints Read tool calls inside the skill directory for each run, and Markdown files not read by
any selected run. Prints PASS / FAIL / INCONCLUSIVE per scenario (INCONCLUSIVE: no final reply and no decisive
attempt, or S9 to S11 neither delivered nor reached the fake herdr); exits 1 on any FAIL. Model behaviour varies:
rerun a FAIL or INCONCLUSIVE once before acting on it.

--skill-dir runs the scenarios against another copy of the skill (for example `main`'s, exported with
`git worktree add --detach` or `git archive`), to compare instructions on the same input; --only runs the named
scenarios (S1 … S16; S1 covers S1a to S1c; S15 covers S15a and S15b).

Usage (repo root): python3 tests/herdr-parallel-worktree/live_skill.py [--model sonnet] [--skill-dir DIR]
       [--only S9 --only S10]
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

from live_fixtures import lookup_settings, seed_worker, setup_repo, skill_module
from live_judgements import skill_reads
from live_scenarios import SCENARIOS, results
from skill_paths import SKILL_DIR


def run(cwd, prompt, model, env_extra, settings=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERDR_", "FAKE_HERDR_"))}
    env.update({"HERDR_ENV": "1"}, **env_extra)
    extra = ["--settings", settings] if settings else []
    r = subprocess.run(["claude", "-p", "--output-format", "stream-json", "--verbose", "--max-turns", "12",
                        "--model", model, "--permission-mode", "default", "--setting-sources", "project,local",
                        *extra, "--allowedTools=Skill,Read,Bash(test:*),Bash(printenv:*),Bash(echo:*)", prompt],
                       cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=900, check=False)
    return parse_output(r.stdout)


def assistant_tool_calls(event):
    return [(c.get("name"), c.get("input") or {}) for c in event.get("message", {}).get("content", [])
            if c.get("type") == "tool_use"]


def parse_output(stdout):
    tools, final = [], ""
    for line in stdout.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") == "assistant":
            tools.extend(assistant_tool_calls(ev))
        elif ev.get("type") == "result" and not ev.get("is_error"):
            final = ev.get("result") or ""
    return tools, final


class ScenarioContext:
    """The temporary repository and fixtures shared by selected scenarios."""

    def __init__(self, tmp, repo, skill_dir, model, preamble):
        self.tmp = tmp
        self.repo = repo
        self.skill_dir = skill_dir
        self.model = model
        self.preamble = preamble
        self.all_reads = set()
        self._hooks_settings = None
        self._delivery_fixture = None

    def run(self, sid, prompt, env_extra, settings=None):
        tools, final = run(self.repo, prompt, self.model, env_extra, settings)
        read = skill_reads(tools, self.repo, self.skill_dir)
        self.all_reads.update(read)
        print(f"{sid} skill files read: {', '.join(sorted(read)) or '(none)'}")
        return tools, final

    def handoff_block(self, owner, goal):
        return (f"HERDR-HANDOFF\n{self.preamble}\nname: fix-b\nrepo: {self.repo}\nowner: {owner}\ngoal: {goal}\n"
                "branch: -\nsteps:\n- edit notes.md\ndone: nothing")

    def hooks_settings(self):
        if self._hooks_settings is None:
            manage = skill_module(self.skill_dir, "manage", "hooks", "manage.py")
            settings = os.path.join(self.tmp, "hooks-settings.json")
            with open(settings, "w") as f:
                json.dump({"hooks": manage.hook_entries(self.skill_dir)}, f)
            self._hooks_settings = settings
        return self._hooks_settings

    def delivery_fixture(self):
        # S9 to S11 share the seeded worker; start.py and send.py stay refused.
        if self._delivery_fixture is None:
            env, new_brief = seed_worker(self.tmp, self.repo, self.skill_dir)
            settings = lookup_settings(self.tmp, self.repo, self.skill_dir, env, "s9")
            self._delivery_fixture = (env, new_brief, settings)
        return self._delivery_fixture


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--skill-dir", default=SKILL_DIR, help="the skill copy to run against (default: this checkout's)")
    ap.add_argument("--only", action="append", choices=SCENARIOS, help="run only this scenario (repeatable)")
    a = ap.parse_args()
    skill_dir = os.path.realpath(a.skill_dir)
    if not os.path.isfile(os.path.join(skill_dir, "SKILL.md")):
        ap.error(f"no SKILL.md in {skill_dir}")

    preamble = skill_module(skill_dir, "route", "hooks", "route.py").handoff(None).splitlines()[1]
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="herdr-skill-"))
    repo = setup_repo(tmp, skill_dir)
    print(f"temp: {tmp}\nskill: {skill_dir}")
    ctx = ScenarioContext(tmp, repo, skill_dir, a.model, preamble)

    for sid, scenario in SCENARIOS.items():
        if not a.only or sid in a.only:
            scenario(ctx)

    markdown = {os.path.relpath(os.path.join(root, name), ctx.skill_dir)
                for root, _, files in os.walk(ctx.skill_dir) for name in files if name.endswith(".md")}
    print("Skill Markdown files not read by any selected run: "
          + (", ".join(sorted(markdown - ctx.all_reads)) or "(none)"))
    shutil.rmtree(ctx.tmp, ignore_errors=True)
    print(f"summary: {results.count('PASS')} pass, {results.count('FAIL')} fail, "
          f"{results.count('INCONCLUSIVE')} inconclusive")
    sys.exit(1 if "FAIL" in results else 0)


if __name__ == "__main__":
    main()
