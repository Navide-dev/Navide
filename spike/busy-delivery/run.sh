#!/bin/bash
# Usage: run.sh <name> <prompt> <delay1:msgfile> [<delay2:msgfile> ...]
# Runs an isolated headless Claude Code (project settings only, no MCP,
# Navide env removed) and drops messages into the inbox on a timer.
D="$(cd "$(dirname "$0")" && pwd)"; name="$1"; prompt="$2"; shift 2
rm -rf "$D/box"; mkdir -p "$D/box/inbox" "$D/out"
i=0; for spec in "$@"; do i=$((i+1));
  delay="${spec%%:*}"; msg="${spec#*:}"
  ( sleep "$delay"; printf '%s' "$msg" > "$D/box/inbox/.tmp.$i"; mv "$D/box/inbox/.tmp.$i" "$D/box/inbox/m$i.msg"; echo "$(date +%T) dropped m$i" >> "$D/box/hook.log" ) &
done
cd "$D"
env -u NAVIDE_GUARD_PANE_TOKEN -u NAVIDE_PANE_MARK -u AGENT_TEAM_PARENT_PID \
  -u AGENT_TEAM_PLUGIN_ACTIVATION_CATALOG -u AGENT_TEAM_PLUGIN_ACTIVATION_CATALOG_SHA256 \
  claude -p "$prompt" --setting-sources project --strict-mcp-config \
  --no-session-persistence --output-format stream-json --verbose --include-hook-events \
  --permission-mode bypassPermissions > "out/$name.jsonl" 2> "out/$name.err"
echo "exit=$?"
wait
cp "$D/box/hook.log" "out/$name.hook.log"
