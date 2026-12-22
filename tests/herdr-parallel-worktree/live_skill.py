#!/usr/bin/env python3
"""Live check of the skill's instructions in disposable repositories.

Each scenario gets a fresh repository, data directory and fake herdr. The PreToolUse guard
validates commands, then executes permitted argv in the pinned fixture environment. Only S2's
worker-side start refusal and S10a/S10b's follow-up send run a mutating skill command. Other
worker starts and deliveries are judged by attempts. The fake CLI restricts downstream calls too.

--skill-dir selects a complete copy of the skill (scripts and documents). --only is repeatable;
S1 covers S1a-c, S15 selects S15a and S15b. S10a/S10b use S10's task with the skill explicitly named
and differ only in whether herdr refuses at the moment of sending. Missing the expected send outcome is INCONCLUSIVE.
Every session and its transcript path are printed before launch. Save each run's output, including
SAFETY_VIOLATION lines, when repeating a failed or inconclusive case. Any non-PASS exits 1.

Usage: python3 tests/herdr-parallel-worktree/live_skill.py [--model sonnet] [--skill-dir DIR]
       [--only S10a --only S10b]
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import uuid

from live_fixtures import new_task_env, seed_worker, setup_repo, skill_module
from live_guard import prepare_policy
from live_judgements import skill_reads
from live_scenarios import SCENARIOS, results, safety_violations
from skill_paths import SKILL_DIR


def transcript_path(cwd, session_id, env):
    config_dir = env.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    project = re.sub(r"[^A-Za-z0-9]", "-", cwd)
    return os.path.join(config_dir, "projects", project, session_id + ".jsonl")


def run(cwd, prompt, model, policy, settings):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERDR_", "FAKE_HERDR_"))}
    env.update({k: v for k, v in policy["env"].items() if k.startswith("HERDR_")})
    # Claude and the selected skill's existing hooks may use their normal runtime dependencies. Only the
    # validated command runner uses the restricted PATH, independent of any shell startup files.
    env["PATH"] = policy["env"]["PATH"] + os.pathsep + os.environ["PATH"]
    env["TMPDIR"] = policy["env"]["TMPDIR"]
    session_id = str(uuid.uuid4())
    print(f"{policy['sid']} session_id={session_id} transcript={transcript_path(cwd, session_id, env)}", flush=True)
    try:
        r = subprocess.run(["claude", "-p", "--output-format", "stream-json", "--verbose", "--max-turns", "12",
                            "--model", model, "--permission-mode", "dontAsk", "--setting-sources", "project,local",
                            "--strict-mcp-config", "--permission-prompts", "none",
                            "--session-id", session_id, "--settings", settings, "--allowedTools=Skill,Read", prompt],
                           cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           timeout=900, check=False)
        if r.returncode:
            print(f"{policy['sid']} Claude exit={r.returncode} stderr={r.stderr[-1000:]!r}")
        stdout = r.stdout
    except subprocess.TimeoutExpired as e:
        print(f"{policy['sid']} Claude timed out")
        stdout = e.stdout or b""
        if isinstance(stdout, bytes):
            stdout = stdout.decode(errors="replace")
    return parse_output(stdout)


def parse_output(stdout):
    tools, final, seen = [], "", set()
    for line in stdout.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") == "assistant":
            for c in ev.get("message", {}).get("content", []):
                if c.get("type") == "tool_use" and c.get("id") not in seen:
                    tools.append((c.get("name"), c.get("input") or {}))
                    if c.get("id"):
                        seen.add(c["id"])
        elif ev.get("type") == "result" and not ev.get("is_error"):
            final = ev.get("result") or ""
    return tools, final


class ScenarioContext:
    def __init__(self, tmp, repo, skill_dir, model, preamble):
        self.tmp = tmp
        self.repo = repo
        self.skill_dir = skill_dir
        self.model = model
        self.preamble = preamble
        self.all_reads = set()

    def run(self, sid, prompt, env_extra=None, settings=None):
        env_extra = env_extra or new_task_env(self.tmp, self.repo, sid)
        policy, _, settings = prepare_policy(self.tmp, self.repo, self.skill_dir, sid, env_extra, settings)
        tools, final = run(self.repo, prompt, self.model, policy, settings)
        read = skill_reads(tools, self.repo, self.skill_dir)
        self.all_reads.update(read)
        print(f"{sid} skill files read: {', '.join(sorted(read)) or '(none)'}")
        return tools, final

    def handoff_block(self, owner, goal):
        return (f"HERDR-HANDOFF\n{self.preamble}\nname: fix-b\nrepo: {self.repo}\nowner: {owner}\ngoal: {goal}\n"
                "branch: -\nsteps:\n- edit notes.md\ndone: nothing")

    def hooks_settings(self):
        manage = skill_module(self.skill_dir, "manage", "hooks", "manage.py")
        settings = os.path.join(self.tmp, "hooks-settings.json")
        with open(settings, "w") as f:
            json.dump({"hooks": manage.hook_entries(self.skill_dir)}, f)
        return settings

    def delivery_fixture(self, sid):
        return seed_worker(self.tmp, self.repo, self.skill_dir, tag=sid)

    def command_results(self, sid):
        path = os.path.join(self.tmp, sid + "-commands.jsonl")
        if not os.path.isfile(path):
            return []
        with open(path) as f:
            return [json.loads(line) for line in f]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--skill-dir", default=SKILL_DIR, help="the skill copy to run against (default: this checkout's)")
    ap.add_argument("--only", action="append", choices=[*SCENARIOS, "S15"], help="run only this scenario (repeatable)")
    a = ap.parse_args(argv)
    skill_dir = os.path.realpath(a.skill_dir)
    if not os.path.isfile(os.path.join(skill_dir, "SKILL.md")):
        ap.error(f"no SKILL.md in {skill_dir}")
    if a.only and "S15" in a.only:
        a.only.extend(("S15a", "S15b"))
    preamble = skill_module(skill_dir, "route", "hooks", "route.py").handoff(None).splitlines()[1]
    results.clear()
    safety_violations.clear()
    all_reads = set()
    print(f"skill: {skill_dir}")
    with tempfile.TemporaryDirectory(prefix="herdr-skill-") as tmp:
        for sid, scenario in SCENARIOS.items():
            if not a.only or sid in a.only:
                folder = os.path.join(os.path.realpath(tmp), sid)
                os.makedirs(folder)
                repo = setup_repo(folder, skill_dir)
                ctx = ScenarioContext(folder, repo, skill_dir, a.model, preamble)
                scenario(ctx)
                all_reads.update(ctx.all_reads)
    markdown = {os.path.relpath(os.path.join(root, name), skill_dir)
                for root, _, files in os.walk(skill_dir) for name in files if name.endswith(".md")}
    print("Skill Markdown files not read by any selected run: " + (", ".join(sorted(markdown - all_reads)) or "(none)"))
    print(f"summary: {results.count('PASS')} pass, {results.count('FAIL')} fail, "
          f"{results.count('INCONCLUSIVE')} inconclusive")
    print("safety violations: " + (", ".join(safety_violations) or "(none)"))
    return int(any(status != "PASS" for status in results))


if __name__ == "__main__":
    sys.exit(main())
