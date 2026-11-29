#!/usr/bin/env bash
# PostToolUse: roda ruff só no .py editado; silencioso quando limpo.
# Exit 2 devolve os erros ao Claude para corrigir na hora.
f=$(python3 -c 'import json,sys; print(json.load(sys.stdin).get("tool_input",{}).get("file_path",""))' 2>/dev/null)
case "$f" in *.py) ;; *) exit 0 ;; esac
[ -f "$f" ] || exit 0
root="${CLAUDE_PROJECT_DIR:-$(pwd)}"
ruff="$root/.venv/bin/ruff"; [ -x "$ruff" ] || ruff=ruff
out=$(cd "$root" && "$ruff" check --quiet --output-format=concise "$f" 2>&1) && exit 0
printf 'ruff encontrou problemas em %s:\n%s\n' "$f" "$(printf '%s\n' "$out" | head -20)" >&2
exit 2
