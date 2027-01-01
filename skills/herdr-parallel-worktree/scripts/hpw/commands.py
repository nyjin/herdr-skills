"""Shell commands for registered hooks and worker declarations."""

HOOK_PREFIX = 'python3 -S "'


def hook(path: str, agent: str, event: str) -> str:
    return f'{HOOK_PREFIX}{path}" --agent {agent} {event} || exit 1'


def declare(path: str, kind: str) -> str:
    return f'python3 "{path}" --kind {kind}'
