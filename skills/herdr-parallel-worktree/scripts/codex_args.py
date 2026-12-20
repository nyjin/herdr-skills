"""Let a sandboxed codex owner write the Git metadata of its linked worktree."""
import os
import subprocess


class GitDirectoryError(Exception):
    pass


def arg_values(args, option):
    """Values of a CLI option in either --option value or --option=value form."""
    return ([args[i + 1] for i, arg in enumerate(args[:-1]) if arg == option]
            + [arg.split("=", 1)[1] for arg in args if arg.startswith(option + "=")])


def sandbox_off(args):
    return (not {"--dangerously-bypass-approvals-and-sandbox", "--yolo", "-sdanger-full-access"}.isdisjoint(args)
            or "danger-full-access" in arg_values(args, "--sandbox") + arg_values(args, "-s"))


def git_write_args(home, args):
    """The shared Git metadata lives outside a linked worktree, including its index and objects."""
    result = subprocess.run(["git", "-C", home, "rev-parse", "--path-format=absolute", "--git-common-dir"],
                            capture_output=True, text=True, check=False)
    if result.returncode:
        raise GitDirectoryError(f"cannot find the Git common directory of {home}: {result.stderr.strip()}")
    common = result.stdout.strip()
    added = {os.path.realpath(os.path.join(home, path)) for path in arg_values(args, "--add-dir")}
    return args if os.path.realpath(common) in added else args + ["--add-dir", common]


def worker_args(agent, cfg, overrides, home):
    """Effective arguments, with Git write access when home is the codex worker's own worktree."""
    args = cfg["agents"][agent]["args"] if overrides is None else overrides
    if agent == "codex" and home:
        return args if sandbox_off(args) else git_write_args(home, args)
    return args
