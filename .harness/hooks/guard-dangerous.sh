#!/usr/bin/env bash
# .harness/hooks/guard-dangerous.sh
# Cursor beforeShellExecution hook — stdout MUST be JSON: {"permission":"allow"|"deny"}

INPUT=$(cat)
CMD=$(printf '%s' "$INPUT" | python3 -c "
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    print('')
    raise SystemExit(0)
ti = d.get('tool_input') or d.get('command') or {}
if isinstance(ti, str):
    print(ti)
elif isinstance(ti, dict):
    print(ti.get('command', '') or '')
else:
    print('')
" 2>/dev/null)

deny_json() {
  MSG="$1" python3 -c 'import json,os; print(json.dumps({"permission":"deny","agent_message":os.environ["MSG"]}))'
  exit 0
}

# 1. Block rm -rf /
if echo "$CMD" | grep -qE 'rm[[:space:]]+-rf[[:space:]]+/|rm[[:space:]]+--force.*/'; then
  deny_json "[harness] blocked: dangerous rm -rf / style command"
fi

# 2. Block rewriting features.json descriptions (passes false→true only)
if echo "$CMD" | grep -qE '(sed|awk|perl).*features\.json.*description'; then
  deny_json "[harness] blocked: do not rewrite features.json description; only passes false→true"
fi

printf '%s\n' '{"permission":"allow"}'
exit 0
