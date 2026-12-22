#!/bin/bash
# drillclaude.sh: the continuity drill's `claude`, installed by drill.py setup in place of ~/.local/bin/claude (the
# real one is kept beside it as claude-real). Only in a throwaway VM clone.
#   - `claude ... -p /usage`: prints the fake quota report of the account whose folder CLAUDE_CONFIG_DIR names
#     (Default when unset), from ~/wh/usage-<slot>.txt ("<session %> <week %>", default "8 8"). No real quota is read.
#   - anything else: appends {pid, at, config dir, args} to ~/wh/clipids.jsonl and execs the real Claude Code with
#     ANTHROPIC_BASE_URL forced to the local stub, so no request can reach a real API. The pid stays the same through
#     exec, which is what lets the crash scenario kill exactly the CLI it recorded.
W="$HOME/wh"; REAL="$(dirname "$0")/claude-real"
slot="__default__"
case "${CLAUDE_CONFIG_DIR:-}" in */cli-profiles/claude/*/config-dir) slot="$(basename "$(dirname "$CLAUDE_CONFIG_DIR")")" ;; esac
for a in "$@"; do
  if [ "$a" = "/usage" ]; then
    read -r s w < "$W/usage-$slot.txt" 2>/dev/null || { s=8; w=8; }
    echo "Current session: ${s:-8}% used · resets 4:30am (Asia/Taipei)"
    echo "Current week (all models): ${w:-8}% used · resets Dec 27 at 9pm (Asia/Taipei)"
    exit 0
  fi
done
# The app's light quota query (0.2.60) runs a real Claude Code on the account's own login. A fake login does not survive
# that: Claude Code checks it with the real login service and empties it, and the account then counts as signed out.
# Ending at once is the app's own "not supported" case: it reads /usage instead, answered above.
for a in "$@"; do [ "$a" = "--no-session-persistence" ] && exit 1; done
python3 - "$$" "${CLAUDE_CONFIG_DIR:-}" "$slot" "$@" >> "$W/clipids.jsonl" 2>/dev/null <<'PY'
import json, sys, time
print(json.dumps({"pid": int(sys.argv[1]), "at": time.time(), "config_dir": sys.argv[2], "slot": sys.argv[3], "args": sys.argv[4:]}))
PY
export ANTHROPIC_BASE_URL="http://127.0.0.1:8951"
# S9's panes only (drill.py keeps ~/wh/s9.on while they are open): the grey prompt suggestion on, and room for a shell
# command that runs longer than Claude Code's own 10-minute cap.
if [ -f "$W/s9.on" ]; then
  export CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION=true BASH_DEFAULT_TIMEOUT_MS=3600000 BASH_MAX_TIMEOUT_MS=3600000
fi
exec "$REAL" "$@"
