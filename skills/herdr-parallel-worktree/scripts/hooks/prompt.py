"""Prompt reminder for Claude orchestrators. Reads unread reports without claiming them."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import metadata
import tabs
from route import enabled


def note(pane):
    """Read pending declarations and hook stops without claiming them."""
    lines = []
    for name in sorted(tabs.workers_of(pane)):
        tab = tabs.get(name) or {}
        if not tab.get("pane") or tab.get("orchestrator_pane") != pane:
            continue
        try:
            tokens = metadata.tokens(tab["pane"], timeout=2)
        except RuntimeError:
            continue
        report = metadata.pending(tab, tokens)
        if report:
            kind = report.get("kind") or "stopped"
            lines.append(f"- {name}: {kind} ({report.get('replaces', 0)} replaced)")
    if not lines:
        return ""
    return "\n".join(["Unread worker reports. Take them with wait.py without --name.", *lines])


def output(event, pane):
    if not pane or not enabled():
        return None
    text = note(pane)
    if not text:
        return None
    return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": text}}


# Existing tabs retain commands registered before entry.py was installed.
if __name__ == "__main__":
    from entry import main
    if sys.argv[1:] == ["--help"]:
        print("prompt.py claude: forward to entry.py. Emit additionalContext with names, kinds and replacement "
              "counts for owned declarations and hook stops newer than the wait cursor, or nothing when none. Exit 0.")
    elif sys.argv[1:] == ["claude"]:
        main(["--agent", "claude", "user-prompt-submit"])
