#!/bin/bash
# Spike: hand queued messages to a busy Claude Code turn at PostToolUse / Stop.
# Each message is claimed with an atomic rename, so concurrent hooks never
# deliver the same message twice.
BOX="$(cd "$(dirname "$0")" && pwd)/box"
EVENT="$1"
payload=$(cat)
mkdir -p "$BOX/inbox" "$BOX/claimed"
body=""
for f in "$BOX"/inbox/*.msg; do
  [ -e "$f" ] || continue
  dest="$BOX/claimed/$(basename "$f").$$"
  if mv "$f" "$dest" 2>/dev/null; then
    body+="$(cat "$dest")"$'\n'
    echo "$(date +%T.%N) $EVENT claimed $(basename "$f") pid=$$" >> "$BOX/hook.log"
  fi
done
echo "$(date +%T) $EVENT fired tool=$(echo "$payload" | /usr/bin/python3 -c 'import json,sys;print(json.load(sys.stdin).get("tool_name",""))') delivered=$([ -n "$body" ] && echo yes || echo no)" >> "$BOX/hook.log"
[ -z "$body" ] && exit 0
if [ "$EVENT" = "PostToolUse" ]; then
  /usr/bin/python3 -c 'import json,sys;print(json.dumps({"hookSpecificOutput":{"hookEventName":"PostToolUse","additionalContext":sys.argv[1]}}))' "$body"
else
  /usr/bin/python3 -c 'import json,sys;print(json.dumps({"decision":"block","reason":sys.argv[1]}))' "$body"
fi
