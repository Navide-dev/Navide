#!/bin/bash
# realcli.sh <linux|macos|windows> <step> [args]: the real-CLI round (guest/realcli.py) with the key kept off every disk.
# The key never appears in an argument, a variable written to disk, a log or a copied file: it goes from its source straight
# into ssh's standard input, and the guest script reads it from there.
#
# Key source, per round (choose one with KEYSRC):
#   KEYSRC=keychain  (default) the host's login keychain item: service "navide-vm-api-key", account <agent>.
#                    The user stores it once, typing it at the prompt (nothing on the command line):
#                      security add-generic-password -s navide-vm-api-key -a claude -w
#   KEYSRC=canary    a fake key made at run time (realcli_scan.make_canary) and kept in a 0600 file under $CANARY_DIR
#                    for the length of the round. Used to prove the delivery: the scan must find it nowhere but the secure store.
#
# Steps:
#   push                       copy realcli.py and realcli_scan.py into the guest root
#   canary-new <agent>         make the fake key (KEYSRC=canary rounds only)
#   unstub | restub            take the local fake model out of ~/.claude/settings.json, and put it back
#   add <agent> <name>         key -> new API-key account in the guest's Navide (allowAgents on); prints the account id
#   gate <id> <ws>             agent access off refuses cli_open_agent account=<id>; on opens it
#   open <id> <ws> <pane>      open a pane on that account
#   turn <ws> <pane>           one real turn (keychain rounds; a fake key gets an auth error by design)
#   close <ws> <pane>          close the pane; its per-pane key folder must be gone
#   scan <agent> [after]       key -> search the guest's disk, process command lines and environments for it
#   delete <id>                delete the account; profile, secret store item and helper must be gone
#   collect <out dir>          copy realcli.jsonl out, then search it on this machine (gitleaks + the key itself)
#   canary-drop                delete the fake key file
#   kiro-whoami | kiro-files   Kiro sign-in isolation (no key involved)
set -u
. "$(dirname "$0")/env.sh"
p="${1:-}"; need_any_platform "$p"; step="${2:-}"; shift 2 || true
CANARY_DIR="${CANARY_DIR:-$HOME/.navide-vm-canary}"
KEYSRC="${KEYSRC:-keychain}"

# The guest command line for one realcli.py step. On Windows the key arrives on PowerShell's stdin and is piped into Python.
guest_line() {  # guest_line <with-stdin: 0|1> <args...>
  local in="$1"; shift
  if [ "$p" = windows ]; then
    local a=""; for x in "$@"; do a="$a '$x'"; done
    if [ "$in" = 1 ]; then
      echo "\$env:PYTHONUTF8='1'; \$k=[Console]::In.ReadToEnd(); \$k | python \"\$env:USERPROFILE\\wh\\realcli.py\" \"\$env:USERPROFILE\\wh\"$a; Remove-Variable k"
    else
      echo "\$env:PYTHONUTF8='1'; python \"\$env:USERPROFILE\\wh\\realcli.py\" \"\$env:USERPROFILE\\wh\"$a"
    fi
  else
    local a=""; for x in "$@"; do a="$a $(printf '%q' "$x")"; done
    echo "python3 \"\$HOME/wh/realcli.py\" \"\$HOME/wh\"$a"
  fi
}

# Write the key to stdout for the pipe that follows. Never echo it anywhere else.
key_out() {  # key_out <agent>
  case "$KEYSRC" in
    keychain) security find-generic-password -s navide-vm-api-key -a "$1" -w 2>/dev/null || die "no keychain item navide-vm-api-key/$1 (see the header)" ;;
    canary) [ -f "$CANARY_DIR/$1" ] || die "no canary for $1: run canary-new first"; cat "$CANARY_DIR/$1" ;;
    *) die "KEYSRC is keychain or canary" ;;
  esac
}

agent_of_round() { ls "$CANARY_DIR" 2>/dev/null | head -1; }

case "$step" in
  push)
    "$HERE/gcp.sh" "$p" put "$GUEST_DIR/realcli.py" "$GUEST_DIR/realcli_scan.py" || die "copy failed" ;;
  canary-new)
    a="${1:?agent}"; [ "$KEYSRC" = canary ] || die "canary-new needs KEYSRC=canary"
    mkdir -p "$CANARY_DIR"; chmod 700 "$CANARY_DIR"; umask 077
    PYTHONPATH="$GUEST_DIR" python3 -c 'import realcli_scan as S, sys; sys.stdout.write(S.make_canary(sys.argv[1]))' "$a" > "$CANARY_DIR/$a"
    echo "canary for $a ready (file $CANARY_DIR/$a, 0600)" ;;
  canary-drop)
    rm -f "$CANARY_DIR"/*; rmdir "$CANARY_DIR" 2>/dev/null; echo "canary removed" ;;
  add)
    a="${1:?agent}"; n="${2:?name}"
    key_out "$a" | "$HERE/gsh.sh" "$p" "$(guest_line 1 add "$a" "$n")" ;;
  scan)
    a="${1:-$(agent_of_round)}"; [ -n "$a" ] || die "usage: scan <agent>"
    if [ "${2:-}" = after ]; then key_out "$a" | "$HERE/gsh.sh" "$p" "$(guest_line 1 scan after)"; else key_out "$a" | "$HERE/gsh.sh" "$p" "$(guest_line 1 scan)"; fi ;;
  unstub|restub|kiro-whoami|kiro-files)
    "$HERE/gsh.sh" "$p" "$(guest_line 0 "$step")" < /dev/null ;;
  gate|open|turn|close|delete)
    "$HERE/gsh.sh" "$p" "$(guest_line 0 "$step" "$@")" < /dev/null ;;
  collect)
    out="${1:?out dir}"; a="${2:-$(agent_of_round)}"; mkdir -p "$out"
    "$HERE/gcp.sh" "$p" get realcli.jsonl "$out" || die "copy realcli.jsonl failed"
    # 1) gitleaks over the collected files, without the repo's config (it allow-lists test paths).
    gl=0; gitleaks dir --no-banner --redact --report-path "$out/gitleaks.json" "$out" >/dev/null 2>&1 || gl=$?
    # 2) the key itself, read straight into grep's pattern file from the pipe: gitleaks has no rule for a made-up key.
    hit=0
    if [ -n "$a" ]; then key_out "$a" | grep -rlF -f /dev/stdin --exclude=gitleaks.json "$out" > "$out/key-hits.txt" && hit=1; fi
    echo "collect: gitleaks rc=$gl ($( [ "$gl" = 0 ] && echo 'no findings' || echo "see $out/gitleaks.json")); key found in $( [ "$hit" = 1 ] && echo "$(wc -l < "$out/key-hits.txt") file(s), see key-hits.txt" || echo '0 files')"
    [ "$gl" = 0 ] && [ "$hit" = 0 ] ;;
  *) die "unknown step: $step (see the header)" ;;
esac
