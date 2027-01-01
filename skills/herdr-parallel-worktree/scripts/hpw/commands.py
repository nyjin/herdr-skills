"""Shell commands for registered hooks and worker declarations."""

HOOK_PREFIX = 'uv run --quiet --offline --script "'


def hook(path: str, agent: str, event: str) -> str:
    return f'{HOOK_PREFIX}{path}" --agent {agent} {event} || exit 1'


def declare(path: str, kind: str) -> str:
    return f'uv run --quiet --offline --no-cache --script "{path}" --kind {kind}'
