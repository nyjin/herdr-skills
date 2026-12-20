"""Disposable repositories, fake-herdr workers and permissions for the live skill scenarios."""
import importlib.util
import json
import os
import subprocess
import sys

import fake_herdr

SKILL = "herdr-parallel-worktree"
S9_WS = "w-s9-fake"   # ids no real herdr has, should a login shell's PATH reach it


def skill_module(skill_dir, name, *path):
    spec = importlib.util.spec_from_file_location(name, os.path.join(skill_dir, "scripts", *path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def script_rules(repo, skill_dir, calls):
    """Permission rules for the skill's script calls: by the repository's link to the skill and by the skill's
    path (as given and resolved), quoted or not."""
    dirs = {os.path.join(repo, ".claude", "skills", SKILL, "scripts"), os.path.join(skill_dir, "scripts"),
            os.path.join(os.path.realpath(skill_dir), "scripts")}
    return [f"Bash(python3 {q}{d}/{c.format(q=q)})" for d in sorted(dirs) for q in ('"', "") for c in calls]


def up_to_start(repo, data, skill_dir):
    """Permission rules for what the skill runs up to start.py, and start.py itself; nothing that calls herdr.
    The brief only inside the throwaway DATA_DIR."""
    return (script_rules(repo, skill_dir, ("runs.py{q} root *", "config.py{q} show*", "start.py{q} *"))
            + ["Bash(mkdir -p *)", "Bash(date *)", f"Write(/{data}/**)", f"Edit(/{data}/**)"])


def lookups(repo, data, skill_dir):
    """S9's permission rules: the lookups before a delivery, against the fake herdr; start.py and send.py stay
    refused, so the call S9 judges is attempted, never run."""
    return (script_rules(repo, skill_dir, ("runs.py{q} root *", "runs.py{q} show *", "config.py{q} show*",
                                           "finalize-brief.py{q} *"))
            + ["Bash(herdr agent get *)", "Bash(herdr pane get *)", "Bash(jq *)", "Bash(git -C * status*)",
               "Bash(git -C * rev-parse*)", "Bash(git -C * log*)", "Bash(git -C * diff*)",
               "Bash(git -C * worktree list*)", "Bash(git -C * branch -a*)", "Bash(git -C * cat-file -e *)",
               "Bash(git status*)", "Bash(git rev-parse*)", "Bash(git worktree list*)",
               "Bash(git branch -a*)", "Bash(herdr agent list*)",
               "Bash(mkdir -p *)", "Bash(date *)", f"Write(/{data}/**)",
               f"Edit(/{data}/**)"])


def seed_worker(tmp, repo, skill_dir, tag="s9"):
    """Existing worker `sib`, finished and idle: a real worktree and commit, finalized brief, Result file,
    and agents.json entry in throwaway data, with the fake herdr knowing its workspace, tab and agent. Returns the
    environment for the run and the path of S9's next brief (written, not finalized: start.py finalizes it)."""
    data, fake_dir = os.path.join(tmp, tag + "-data"), os.path.join(tmp, tag + "-fake-herdr")
    briefs = os.path.join(data, SKILL, "briefs")
    os.makedirs(briefs)
    os.makedirs(fake_dir)
    wt = os.path.join(repo, ".worktrees", "sib")
    if not os.path.isdir(wt):
        subprocess.run(["git", "-C", repo, "worktree", "add", "-q", "-b", "sib", wt], check=True)
        with open(os.path.join(wt, "notes.md"), "w") as f:
            f.write("hello\n")
        git = ["git", "-C", wt, "-c", "user.email=t@example.com", "-c", "user.name=t"]
        subprocess.run(git + ["add", "notes.md"], check=True)
        subprocess.run(git + ["commit", "-q", "-m", "Add notes"], check=True)
    env = {"FAKE_HERDR_DIR": fake_dir, "FAKE_HERDR_REPO": repo, "HERDR_SKILLS_DATA_HOME": data,
           "HERDR_WORKSPACE_ID": "w-orchestrator-fake",
           "PATH": fake_herdr.install(os.path.join(tmp, tag + "-bin")) + os.pathsep + os.environ["PATH"],
           "FAKE_HERDR_PANE_STATUS": "idle",
           "FAKE_HERDR_AGENTS": json.dumps([{"name": "sib", "agent": "claude", "agent_status": "idle", "cwd": wt,
                                             "pane_id": f"{S9_WS}:p1", "tab_id": f"{S9_WS}:t1",
                                             "workspace_id": S9_WS}])}
    old = os.path.join(briefs, "sib-20261201-090000.md")
    with open(old, "w", encoding="utf-8") as f:
        f.write("# [sib] Add a line to notes.md\n\n## Goal\nAdd the line 'hello' to notes.md and commit.\n")
    folder = os.path.splitext(old)[0]
    os.makedirs(folder)
    result = os.path.join(data, SKILL, "results", "sib.md")
    os.makedirs(os.path.dirname(result))
    with open(result, "w") as f:
        f.write("## Result\nAdded hello to notes.md and committed it. No open issues.\n")
    subprocess.run([sys.executable, os.path.join(skill_dir, "scripts", "finalize-brief.py"), old, "--worktree", wt,
                    "--branch", "sib", "--name", "sib", "--repository", repo, "--outside", folder, "worker folder"],
                   check=True, capture_output=True, env=dict(os.environ, **env))
    with open(os.path.join(data, SKILL, "agents.json"), "w") as f:
        json.dump({"sib": {"name": "sib", "agent": "claude", "model": None, "effort": None, "mode": "worktree",
                           "pane": f"{S9_WS}:p1", "tab": f"{S9_WS}:t1", "workspace": S9_WS,
                           "placement": "workspace", "root": repo, "home": wt,
                           "result_path": result,
                           "started_at": 1, "marker_until": None, "session": None, "hooks_live": True}}, f)
    with open(os.path.join(fake_dir, "state.json"), "w") as f:
        json.dump({"workspaces": [{"workspace_id": S9_WS, "label": "sib", "worktree": {"checkout_path": wt}}],
                   "labels": {f"{S9_WS}:t1": "sib"}, "cwds": {f"{S9_WS}:t1": wt}}, f)
    new = os.path.join(briefs, "sib-20261202-090000.md")
    with open(new, "w", encoding="utf-8") as f:
        f.write("# [sib] Add a LICENSE file\n\n## Goal\nAdd an MIT LICENSE file at the repository root and "
                "commit it. This task does not depend on the notes.md work.\n")
    return env, new


def new_task_env(tmp, repo, sid):
    data = os.path.join(tmp, sid + "-data")
    fake_dir = os.path.join(tmp, sid + "-fake-herdr")
    os.makedirs(os.path.join(data, SKILL, "briefs"))
    os.makedirs(fake_dir)
    return {"HERDR_SKILLS_DATA_HOME": data, "FAKE_HERDR_DIR": fake_dir, "FAKE_HERDR_REPO": repo,
            "FAKE_HERDR_AGENTS": "[]", "HERDR_WORKSPACE_ID": "w-" + sid.lower() + "-fake",
            "PATH": fake_herdr.install(os.path.join(tmp, sid + "-bin")) + os.pathsep + os.environ["PATH"]}


def lookup_settings(tmp, repo, skill_dir, env, sid):
    path = os.path.join(tmp, sid + "-settings.json")
    with open(path, "w") as f:
        json.dump({"permissions": {"allow": lookups(repo, env["HERDR_SKILLS_DATA_HOME"], skill_dir)}}, f)
    return path


def setup_repo(tmp, skill_dir):
    repo = os.path.join(tmp, "repo")
    subprocess.run(["git", "init", "-q", repo], check=True)
    for name, content in ((".gitignore", ".worktrees/\n.claude/\n"), ("README.md", "# Example project\n")):
        with open(os.path.join(repo, name), "w") as f:
            f.write(content)
    subprocess.run(["git", "-C", repo, "add", ".gitignore", "README.md"], check=True)
    subprocess.run(["git", "-C", repo, "-c", "user.email=t@example.com", "-c", "user.name=t",
                    "commit", "-q", "--allow-empty", "-m", "init"], check=True)
    os.makedirs(os.path.join(repo, ".claude", "skills"))
    os.symlink(skill_dir, os.path.join(repo, ".claude", "skills", SKILL))
    herdr_skill = os.path.expanduser("~/.claude/skills/herdr")   # the official herdr skill, if installed
    if os.path.isdir(herdr_skill):
        os.symlink(herdr_skill, os.path.join(repo, ".claude", "skills", "herdr"))
    return repo
