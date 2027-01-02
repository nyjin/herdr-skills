#!/usr/bin/env bash
# Repository checks, run the same way locally and in CI (.github/workflows/skills-check.yaml).
#
# Usage: scripts/check.sh [check ...]     no argument runs every check, in order
#        scripts/check.sh --list          print the check names
#
# Checks: skill-spec names readme language lint finalize-brief hooks workers release unit
# Errors are printed as GitHub annotations (::error ...), which read fine in a terminal too.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
# The checks build their own hook callers. Run from a herdr worker tab (a reviewer running this script), the tab's
# HERDR_PW_WORKER would make every simulated caller a worker; drop it, its home and the tab's workspace with it.
unset HERDR_PW_WORKER HERDR_PW_HOME HERDR_WORKSPACE_ID

CHECKS=(skill-spec names readme language lint finalize-brief hooks workers release unit)
TMP="${RUNNER_TEMP:-$(mktemp -d)}"
SKILL=skills/herdr-parallel-worktree

# gh skill publish --dry-run validates every skill against the spec. Diagnostics come as
# 'level<TAB>skill<TAB>message'; only errors naming a skill fail. Without `gh skill` (older gh, local use)
# the check is skipped outside CI and fails in CI.
check_skill_spec() {
  if ! gh skill --help >/dev/null 2>&1; then
    if [ -n "${CI:-}" ]; then echo "::error::gh skill is not available (need gh 2.90.0+)"; return 1; fi
    echo "skip: gh skill is not available here (gh 2.90.0+)"; return 0
  fi
  local diag="$TMP/skill-diag.tsv" err="$TMP/skill-stderr.txt" rc=0 lines errors
  NO_COLOR=1 gh skill publish . --dry-run >"$diag" 2>"$err" || rc=$?
  cat "$diag"
  lines=$(grep -cE '^(error|warning)\b' "$diag" || true)
  if [ "$rc" -ne 0 ] && [ "$lines" -eq 0 ]; then
    echo "::error::gh skill publish --dry-run failed to run (rc=${rc})."; cat "$err"; return 1
  fi
  errors=$(grep -E "^error"$'\t'"[^"$'\t'"]+"$'\t' "$diag" || true)
  [ -z "$errors" ] && return 0
  while IFS=$'\t' read -r _ skill msg; do
    echo "::error file=skills/${skill}/SKILL.md::${skill}: ${msg}"
  done <<< "$errors"
  return 1
}

# gh skill silently skips skills whose name breaks the naming rule, so check it directly.
check_names() {
  local fail=0 f dir name
  while IFS= read -r f; do
    dir=$(basename "$(dirname "$f")")
    name=$(awk '/^---$/{n++; next} n==1 && /^name:/{sub(/^name:[[:space:]]*/,""); print; exit}' "$f")
    if [ "$name" != "$dir" ]; then echo "::error file=${f}::name '${name}' != directory '${dir}'"; fail=1; fi
    if ! printf '%s' "$name" | grep -qE '^[a-z0-9]([a-z0-9-]*[a-z0-9])?$'; then
      echo "::error file=${f}::name '${name}' breaks the agentskills naming rule"; fail=1
    fi
  done < <(find skills -mindepth 2 -maxdepth 2 -name SKILL.md | sort)
  return "$fail"
}

# Each README's tables list exactly what the repository holds: the rows between <!-- skills:start --> and
# <!-- skills:end --> are the skills/ directories, those between <!-- herdr-plugins:start --> and
# <!-- herdr-plugins:end --> the herdr-plugins/ directories (none when the folder does not exist).
check_readme() {
  local fail=0 readme kind dirs table
  for kind in skills herdr-plugins; do
    if [ "$kind" = skills ]; then
      dirs=$(find skills -mindepth 2 -maxdepth 2 -name SKILL.md | cut -d/ -f2 | sort)
    else
      dirs=""
      [ -d herdr-plugins ] && dirs=$(find herdr-plugins -mindepth 2 -maxdepth 2 -name herdr-plugin.toml | cut -d/ -f2 | sort)
    fi
    for readme in README.md README.ko.md; do
      table=$(awk -v s="<!-- ${kind}:start -->" -v e="<!-- ${kind}:end -->" '$0==s{f=1;next} $0==e{if(f)exit} f' "$readme" \
        | sed -nE 's/^\| *\[?`([a-z0-9][a-z0-9-]*)`\]?.*/\1/p' | sort)
      if [ "$table" != "$dirs" ]; then
        echo "::error file=${readme}::${readme} ${kind} table ($(echo $table)) != ${kind}/ ($(echo $dirs))"; fail=1
      fi
    done
  done
  return "$fail"
}

# All text in the repository is English. Korean may appear only in *.ko.md files (explanation for readers), in
# tests (patterns that match Korean model replies, sample content), and in a README's language switcher link.
# Characters are written as escapes so this check does not trip over itself.
check_language() {
  uv run --no-project --python 3.15 python - <<'PY'
import os, re, subprocess, sys
HANGUL = re.compile("[\u1100-\u11ff\u3130-\u318f\uac00-\ud7a3]")
SWITCHER = re.compile(r"\[\ud55c\uad6d\uc5b4\]\([^)]*README\.ko\.md\)")
files = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"],
                       capture_output=True, text=True, check=True).stdout.splitlines()
found = 0
for path in files:
    if path.endswith(".ko.md") or "tests" in path.split("/")[:-1] or not os.path.isfile(path):
        continue
    try:
        lines = open(path, encoding="utf-8").read().splitlines()
    except (UnicodeDecodeError, OSError):
        continue
    for n, line in enumerate(lines, 1):
        if HANGUL.search(SWITCHER.sub("", line)):
            print(f"::error file={path},line={n}::Korean text outside a .ko.md file or a test: {line.strip()[:80]}")
            found += 1
sys.exit(1 if found else 0)
PY
}

check_lint() {
  uvx ruff@0.17.8 check --no-cache .
}

# An unfilled template must be rejected; a filled brief gets the closing paragraph appended.
check_finalize_brief() {
  local t
  finalize() {
    PYTHONPATH="$SKILL/scripts" uv run --no-project --python 3.15 python - "$@" <<'PYTHON'
import sys
from hpw.state import finalize_brief

options = finalize_brief.Options(outside=[("/o/data", "shared output")] if len(sys.argv) > 2 else None)
finalize_brief.finalize_file(sys.argv[1], options)
PYTHON
  }
  t=$(mktemp); cp "$SKILL/assets/brief-template.md" "$t"
  if finalize "$t" >/dev/null 2>&1; then echo "::error::an unfilled template should fail"; return 1; fi
  printf '# [t] x\n\n## Goal\ndone\n' > "$t"
  finalize "$t" >/dev/null || { echo "::error::a filled brief should pass"; return 1; }
  tail -1 "$t" | grep -q 'Do not push or open a pull request.' || { echo "::error::closing paragraph missing"; return 1; }
  tail -1 "$t" | grep -q 'declare.py" --kind question' || { echo "::error::the closing paragraph should require a question declaration"; return 1; }
  printf '# [t] x\n\n## Goal\ndone\n' > "$t"
  finalize "$t" outside >/dev/null && grep -q '^## Environment$' "$t" \
    || { echo "::error::outside paths should create the Environment section"; return 1; }
}

# The hook.py hook as Claude Code calls it: silent outside herdr, denies a branch `git worktree add` inside it,
# lets a detached checkout and the main session's EnterWorktree through, leaves look-alikes alone, exits
# silently for the main session's Write and SessionStart.
check_hooks() {
  local r="$SKILL/scripts/hook.py" data ev
  data=$(mktemp -d)
  pre() { printf '{"hook_event_name":"PreToolUse","cwd":"%s","tool_name":"Bash","tool_input":{"command":%s}}' "$PWD" "$1"; }
  ev=$(pre '"git worktree add ../x -b x"')
  [ -z "$(echo "$ev" | env -u HERDR_ENV uv run --quiet --offline --script "$r" --agent claude pre-tool-use)" ] \
    || { echo "::error::hook.py printed output outside herdr"; return 1; }
  echo "$ev" | HERDR_ENV=1 HERDR_SKILLS_DATA_HOME="$data" uv run --quiet --offline --script "$r" --agent claude pre-tool-use \
    | jq -e '.hookSpecificOutput.permissionDecision == "deny"' >/dev/null \
    || { echo "::error::hook.py did not deny git worktree add inside herdr"; return 1; }
  [ -z "$(pre '"git status"' | HERDR_ENV=1 HERDR_SKILLS_DATA_HOME="$data" uv run --quiet --offline --script "$r" --agent claude pre-tool-use)" ] \
    || { echo "::error::hook.py reacted to git status"; return 1; }
  [ -z "$(pre '"git commit -m \"explain git worktree add\""' | HERDR_ENV=1 HERDR_SKILLS_DATA_HOME="$data" uv run --quiet --offline --script "$r" --agent claude pre-tool-use)" ] \
    || { echo "::error::hook.py read a quoted phrase as a command"; return 1; }
  [ -z "$(pre '"git worktree add --detach ../base"' | HERDR_ENV=1 HERDR_SKILLS_DATA_HOME="$data" uv run --quiet --offline --script "$r" --agent claude pre-tool-use)" ] \
    || { echo "::error::hook.py denied a detached checkout"; return 1; }
  ev='{"hook_event_name":"PreToolUse","cwd":"'"$PWD"'","tool_name":"EnterWorktree","tool_input":{"name":"beta"}}'
  [ -z "$(echo "$ev" | HERDR_ENV=1 HERDR_SKILLS_DATA_HOME="$data" uv run --quiet --offline --script "$r" --agent claude pre-tool-use)" ] \
    || { echo "::error::hook.py denied the main session's EnterWorktree"; return 1; }
  ev='{"hook_event_name":"PreToolUse","cwd":"'"$PWD"'","tool_name":"Write","tool_input":{"file_path":"/tmp/x","content":""}}'
  [ -z "$(echo "$ev" | HERDR_ENV=1 HERDR_SKILLS_DATA_HOME="$data" uv run --quiet --offline --script "$r" --agent claude pre-tool-use)" ] \
    || { echo "::error::hook.py did not exit early for the main session's Write"; return 1; }
  [ -z "$(echo '{}' | HERDR_ENV=1 HERDR_SKILLS_DATA_HOME="$data" uv run --quiet --offline --script "$r" --agent claude session-start)" ] \
    || { echo "::error::hook.py emitted session context"; return 1; }
}

check_workers() {
  local r="$SKILL/scripts/workers.py" data
  data=$(mktemp -d)
  uv run --quiet --script "$r" --help >/dev/null || { echo "::error::workers.py --help failed"; return 1; }
  HERDR_SKILLS_DATA_HOME="$data" uv run --quiet --script "$r" show --root . | jq -e 'length == 0' >/dev/null \
    || { echo "::error::workers.py show with no briefs should print []"; return 1; }
}

# scripts/release.sh's version decision, against throwaway git repositories with a fake gh that records its calls.
check_release() {
  uv run --no-project --python 3.15 python -m unittest discover -s scripts/tests || { echo "::error::scripts/release.sh tests failed"; return 1; }
}

# Unit tests (test_*.py) of every skill and herdr plugin. A skill's tests live in tests/<skill name>/ at the
# repository root, so an installed skill carries none; a herdr plugin's stay in herdr-plugins/<name>/tests/. Each
# folder runs from its unit's directory. The live_*.py and hook_cost.py scripts start claude and are run by hand;
# live_agents.py starts real claude, codex and agy workers in the real herdr.
# Python units run unittest on their test folder's *.py; Rust units (a Cargo.toml) run cargo test. A glob that
# matches nothing (no herdr-plugins/ folder) stays literal and fails both tests, so it is skipped. A tests/<name>/
# with no skills/<name>/ (a renamed skill) would never run, so it fails.
check_unit() {
  local unit tests fail=0
  for tests in tests/*/; do
    [ -d "$tests" ] && [ ! -d "skills/$(basename "$tests")" ] \
      && { echo "::error::${tests} names no skill in skills/"; fail=1; }
  done
  for unit in skills/*/ herdr-plugins/*/; do
    if [ -f "${unit}Cargo.toml" ]; then
      (cd "$unit" && cargo test --quiet) || { echo "::error::${unit} cargo tests failed"; fail=1; }
    fi
    case "$unit" in
      skills/*) tests="$PWD/tests/$(basename "$unit")" ;;
      *) tests="$PWD/${unit}tests" ;;
    esac
    compgen -G "${tests}/*.py" >/dev/null || continue
    (cd "$unit" && uv run --no-project --python 3.15 python -m unittest discover -s "$tests") || { echo "::error::${unit} unit tests failed"; fail=1; }
  done
  return "$fail"
}

run_check() {
  local fn="check_${1//-/_}"
  if ! declare -F "$fn" >/dev/null; then echo "unknown check: $1 (known: ${CHECKS[*]})" >&2; return 2; fi
  case "$1" in
    language|lint|finalize-brief|hooks|workers|release|unit)
      if ! command -v uv >/dev/null 2>&1; then
        echo "::error::uv is not installed: https://docs.astral.sh/uv/"
        return 1
      fi ;;
  esac
  echo "== $1"
  "$fn"
}

main() {
  if [ "${1:-}" = "--list" ]; then printf '%s\n' "${CHECKS[@]}"; return 0; fi
  local -a todo failed=()
  if [ "$#" -gt 0 ]; then todo=("$@"); else todo=("${CHECKS[@]}"); fi
  local c rc
  for c in "${todo[@]}"; do
    run_check "$c"; rc=$?
    [ "$rc" -eq 2 ] && return 2
    [ "$rc" -ne 0 ] && failed+=("$c")
  done
  if [ "${#failed[@]}" -gt 0 ]; then echo "failed: ${failed[*]}"; return 1; fi
  echo "all passed: ${todo[*]}"
}

main "$@"
