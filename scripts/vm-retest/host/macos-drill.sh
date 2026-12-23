#!/bin/bash
# macos-drill.sh <artifact dir with one .dmg> <local out dir>: one continuity-drill round in a throwaway macOS clone.
#   DRILL_PHASES=setup,s1,s3a,s3b runs only those scenarios (default: all).
#   DRILL_NAMES_ONLY=1 only lists the VMs on the host and names the one it would delete, then stops.
#   DRILL_DEADLINE=09:45 (today, local time) stops waiting for the drill then and goes on to the clean-up.
#   revert (fresh clone of MACOS_BASE) -> start -> install the dmg step by step, timed (S7's install half) -> start the
#   stub and the app -> guest/drill.py firstrun (S7's wizard + first pane) -> guest/drill.py all, detached in the guest
#   (s4 takes the guest's network down, so the host only polls for drill-all.done) -> collect -> report card
#   (drill-scorecard.py) -> shut the guest down from inside -> delete the clone.
# The last four steps run however the round ends (an error, ctrl-c, kill <pid>), once the clone exists. The result of
# every scenario is printed at the very end. Exit 0 only when all of them passed (skipped or missing = 1), the
# evidence is here and the clone is gone.
# Run the pre-VM environment check first (release spec s03b) and keep at most two clones on the VM host.
# The clone is always named navide-drill-*, and nothing else is ever deleted. Fake logins and the stub only.
set -u
# Everything is inside main, so bash has read the whole file before the round starts.
main() {
MACOS_VM="${MACOS_VM:-navide-drill-macos}"; export MACOS_VM
. "$(dirname "$0")/env.sh"
case "$MACOS_VM" in navide-drill-*) ;; *) die "MACOS_VM must be a navide-drill-* clone, got $MACOS_VM" ;; esac
A="${1:-}"; out="${2:-}"; [ -d "$A" ] && [ -n "$out" ] || die "usage: macos-drill.sh <artifact dir> <local out dir>"
dmg=("$A"/*.dmg); [ -f "${dmg[0]}" ] || die "need one .dmg in $A"; b="$(basename "${dmg[0]}")"
OFFLINE_HOSTS="api.anthropic.com platform.claude.com console.anthropic.com claude.ai claude.com downloads.claude.ai statsig.anthropic.com mcp-proxy.anthropic.com http-intake.logs.us5.datadoghq.com browser-intake-us5-datadoghq.com bridge.claudeusercontent.com code.claude.com server.navide.dev"
deadline=0
if [ -n "${DRILL_DEADLINE:-}" ]; then
  deadline="$(date -j -f '%Y-%m-%d %H:%M' "$(date +%Y-%m-%d) $DRILL_DEADLINE" +%s)" || die "DRILL_DEADLINE must be HH:MM"
  [ "$deadline" -gt "$(date +%s)" ] || die "DRILL_DEADLINE $DRILL_DEADLINE has passed"
fi
expect=""; [ -n "${DRILL_PHASES:-}" ] && [ "$DRILL_PHASES" != all ] && expect="S7,$(echo "$DRILL_PHASES" | sed 's/setup,*//' | tr a-z A-Z)"
[ -f "$out/drill.jsonl" ] && die "$out already holds a round"
mkdir -p "$out"; t0=$(date +%s); step() { echo "== $(date +%H:%M:%S) +$(( $(date +%s) - t0 ))s $*"; }
now() { python3 -c 'import time; print(f"{time.time():.1f}")'; }
clone_state() {  # running, stopped, missing, or unknown when the VM host does not answer
  tartr list --format json 2>/dev/null | python3 -c 'import json,sys
v=[x for x in json.load(sys.stdin) if x["Name"]==sys.argv[1]]; print(v[0]["State"] if v else "missing")' "$MACOS_VM" 2>/dev/null || echo unknown
}
vm_names() { tartr list --format json 2>/dev/null | python3 -c 'import json,sys; print("\n".join(sorted(x["Name"] for x in json.load(sys.stdin))))' 2>/dev/null; }
gone() { comm -23 <(printf '%s\n' "$before") <(vm_names | LC_ALL=C sort); }  # VMs of the first list that are no longer there
others() { vm_names | LC_ALL=C sort | grep -vFx -- "$MACOS_VM"; }  # every VM on the host this script must never touch
echo "macos-drill pid $$"; created=0; before=""
trap finish_round EXIT; trap 'echo "stopped by a signal"; exit 130' INT TERM HUP

# Which VM would be deleted: exactly one name, compared whole. Shown before anything is created.
step "names"; before="$(others)"; [ -n "$before" ] || die "could not list the VMs on the host"
printf '%s\n' "$before" | sed 's/^/  left alone: /'; echo "  to be deleted at the end: $MACOS_VM"
printf '%s\n' "$before" | grep -qFx -- "$MACOS_BASE" || die "$MACOS_BASE is not on the host"
if [ "${DRILL_NAMES_ONLY:-}" = 1 ]; then trap - EXIT; exit 0; fi

step revert; st="$("$HERE/vm.sh" macos state)"; [ "$st" = off ] || [ "$st" = missing ] || [ "$st" = stopped ] || die "$MACOS_VM is $st"
created=1
"$HERE/vm.sh" macos revert || die "revert failed"
step start; "$HERE/vm.sh" macos start || die "start failed"
[ "$(vm_names | grep -cFx -- "$MACOS_VM")" = 1 ] && [ -z "$(gone)" ] || die "the VM list is not the one before plus $MACOS_VM"
echo "names checked: $MACOS_VM is there once, every other VM too"
for _ in $(seq 1 60); do "$HERE/gsh.sh" macos true 2>/dev/null && break; sleep 5; done
"$HERE/gsh.sh" macos 'mkdir -p ~/wh' || die "guest ssh not up"
# The base image is shared: it must still be a machine Navide never ran on. Names and counts only, never contents.
"$HERE/gsh.sh" macos 'sw_vers -productVersion; bad=0
  for f in /Applications/Navide.app /Applications/Agent-Team.app ~/.navide ~/.agent-team ~/Library/"Application Support"/{navide,agent-team}; do
    if [ -e "$f" ]; then echo "left over: $f"; bad=1; fi; done
  n=$(security dump-keychain 2>/dev/null | grep -icE "navide|agent-team"); echo "keychain entries: $n"
  if [ "$bad" = 0 ] && [ "$n" = 0 ]; then echo "base: clean"; fi' | tee "$out/base-check.txt"
grep -qx "base: clean" "$out/base-check.txt" || die "the base image has Navide data left over: see base-check.txt"
[ -z "${DRILL_FIRST_USAGE:-}" ] || "$HERE/gsh.sh" macos "echo '$DRILL_FIRST_USAGE 0' > ~/wh/first-usage.txt"
"$HERE/gcp.sh" macos put "$GUEST_DIR"/*.* || die "copying the scripts failed"

# The guest must not reach the real login and quota services, nor Navide's own server: since 0.2.60 the app asks for quota through a real Claude
# Code on the account's own login, and a fake login that the real service refuses is emptied by the CLI. Blocked by name
# in the guest's /etc/hosts, then checked from inside; nothing is installed until every name fails.
step offline
"$HERE/gsh.sh" macos "names='$OFFLINE_HOSTS'
  for n in \$names; do printf '0.0.0.0 %s\n::1 %s\n' \$n \$n; done | sudo -n tee -a /etc/hosts > /dev/null || exit 1
  sudo -n dscacheutil -flushcache; sleep 3; bad=0
  for n in \$names; do c=\$(curl -s -o /dev/null -m 8 -w '%{http_code}' https://\$n/); rc=\$?
    echo \"  \$n curl rc=\$rc http=\$c\"; [ \$rc != 0 ] && [ \"\$c\" = 000 ] || bad=1; done
  [ \$bad = 0 ] && echo 'offline: every name above is out of reach' || exit 1
  (nohup sudo -n tcpdump -i en0 -n -l port 53 > dns.txt 2> dns.err < /dev/null &)" || die "the guest can still reach a real login or quota service"

# S7, install half: each step as a person would do it (download = the copy into the guest), timed in seconds.
step install
c0=$(now); "$HERE/gcp.sh" macos put "${dmg[0]}" || die "copying the dmg failed"; c1=$(now)
"$HERE/gsh.sh" macos 'sudo -n spctl --global-enable && spctl --status | grep -qx "assessments enabled"' \
  || die "could not enable Gatekeeper in the guest"
"$HERE/gsh.sh" macos "export PATH=\$HOME/.local/bin:/usr/local/bin:\$PATH; {
  n() { python3 -c 'import time; print(f\"{time.time():.1f}\")'; }
  a=\$(n); m=\$(hdiutil attach -nobrowse -noautoopen '$b' | awk -F'\t' '/\\/Volumes\\//{print \$NF}' | tail -1); b1=\$(n); echo \"mounted \$m\"
  ditto \"\$m/Navide.app\" /Applications/Navide.app && hdiutil detach -quiet \"\$m\" && echo 'installed /Applications/Navide.app'; b2=\$(n)
  spctl -a -vv -t exec /Applications/Navide.app 2>&1; b3=\$(n)
  codesign --verify --deep --strict /Applications/Navide.app 2>&1; echo \"codesign rc=\$?\"; xattr -l /Applications/Navide.app
  claude --version; python3 guest-setup.py ~/wh
  d=~/Library/'Application Support'/agent-team; mkdir -p \"\$d\"; echo '{\"enabled\":true,\"port\":9223}' > \"\$d/cdp-debug.json\"
  (nohup python3 stub.py 8951 'touch RAN.txt' \$HOME/wh/stub.log > stub.out 2>&1 < /dev/null & echo \$! > stub.pid)
  sudo -n launchctl asuser \$(id -u) sudo -n -u \$(id -un) env PATH=\"\$PATH\" HOME=\"\$HOME\" USER=\$(id -un) python3 \$HOME/wh/drill.py \$HOME/wh loginfirst > login-first.out 2>&1; [ -f login-first.ok ] && echo 'login first: ok' || echo 'login first: FAILED'
  b4=\$(n); open -a /Applications/Navide.app
  for i in \$(seq 1 90); do curl -s -m2 http://127.0.0.1:9223/json | grep -q webSocketDebuggerUrl && break; sleep 1; done; b5=\$(n)
  python3 - \"$c0\" \"$c1\" \"\$a\" \"\$b1\" \"\$b2\" \"\$b3\" \"\$b4\" \"\$b5\" <<'PY'
import json, sys
c0, c1, a, b1, b2, b3, b4, b5 = map(float, sys.argv[1:])
r = lambda x: round(x, 1)
steps = [{\"name\": \"下載安裝檔（複製 dmg 進 VM）\", \"s\": r(c1 - c0)}, {\"name\": \"掛載 dmg\", \"s\": r(b1 - a)},
         {\"name\": \"拖進「應用程式」\", \"s\": r(b2 - b1)}, {\"name\": \"Gatekeeper 檢查（spctl）\", \"s\": r(b3 - b2)},
         {\"name\": \"第一次開啟到視窗可操作\", \"s\": r(b5 - b4)}]
json.dump({\"steps\": steps, \"note\": \"build under test: $b\"}, open(\"firstrun-host.json\", \"w\"), ensure_ascii=False)
print(\"firstrun-host\", steps)
PY
} 2>&1 | tee macup.out" || die "install failed"

# The app has to open before anything else is worth running.
"$HERE/gsh.sh" macos 'curl -s -m5 http://127.0.0.1:9223/json | grep -q webSocketDebuggerUrl' || die "the app did not open: see macup.out"
grep -q "login first: ok" <("$HERE/gsh.sh" macos 'cat macup.out') || die "the fake login was not in place before the app: see login-first.out"
echo "the app opened"

step firstrun; "$HERE/gsh.sh" macos 'export PATH=$HOME/.local/bin:/usr/local/bin:$PATH; python3 drill.py ~/wh firstrun > drill-firstrun.out 2>&1; tail -20 drill-firstrun.out'

step drill; "$HERE/gsh.sh" macos 'export PATH=$HOME/.local/bin:/usr/local/bin:$PATH; (nohup python3 drill.py ~/wh '"${DRILL_PHASES:-all}"' > drill-all.out 2>&1 < /dev/null & echo $! > drill.pid); cat drill.pid'
# s4 drops the guest's network for ~90 s: ssh failures while polling are expected. Upper bound 2.5 h.
ended=0
for _ in $(seq 1 300); do
  if [ "$deadline" -gt 0 ] && [ "$(date +%s)" -ge "$deadline" ]; then echo "deadline $DRILL_DEADLINE reached: stopping here"; break; fi
  sleep 30
  r="$("$HERE/gsh.sh" macos 'test -f drill-all.done && echo done; tail -1 drill-all.out' 2>/dev/null)" || { echo "(guest unreachable)"; continue; }
  echo "$r" | tail -1
  case "$r" in done*) ended=1; break ;; esac
done
[ "$ended" = 1 ] || die "the drill did not finish"
}

finish_round() {  # EXIT trap: evidence, report card, shut down, delete the clone; then every result once more
  local rc=$? i st
  trap - EXIT; trap '' INT TERM HUP
  if [ "$created" = 1 ]; then
    step collect
    for i in 1 2 3; do  # s4 may have the guest's network down for a while
      [ "$(clone_state)" = running ] || break
      "$HERE/gsh.sh" macos 'd=~/Library/"Application Support"/agent-team
        cp "$d/logs/backend.log" backend.log 2>/dev/null; cp "$d/pane-rescue.jsonl" pane-rescue.jsonl 2>/dev/null
        tar czf evidence.tgz macup.out drill-*.out drill.jsonl drill.json drill-logs firstrun-host.json results.jsonl stub.log clipids.jsonl manual-switch.jsonl limitrows.jsonl backend.log pane-rescue.jsonl dns.txt shots 2>/dev/null; ls -la evidence.tgz' \
        && "$HERE/gcp.sh" macos get evidence.tgz "$out" && break
      [ "$i" = 3 ] || sleep 40
    done
    if [ -s "$out/evidence.tgz" ] && (cd "$out" && tar xzf evidence.tgz); then :; else echo "NO EVIDENCE collected"; [ "$rc" != 0 ] || rc=1; fi
    python3 "$HERE/drill-scorecard.py" "$out" "${DRILL_VERSION:-}" "" "$expect" > "$out/scorecard.out" 2>&1 || { [ "$rc" != 0 ] || rc=1; }

    step stop; "$HERE/vm.sh" macos stop
    step delete; st="$(clone_state)"
    if [ "$st" = stopped ]; then tartr delete "$MACOS_VM"; st="$(clone_state)"; fi
    if [ "$st" = missing ]; then echo "deleted $MACOS_VM"
    else echo "CLONE LEFT BEHIND: $MACOS_VM is $st, remove it by hand"; [ "$rc" != 0 ] || rc=1; fi
    if [ -z "$(gone)" ]; then echo "every other VM is still there"
    else echo "GONE FROM THE HOST: $(gone | tr '\n' ' ')"; [ "$rc" != 0 ] || rc=1; fi
    cat "$out/scorecard.out"
  fi
  step "done: exit $rc, round $(( $(date +%s) - t0 )) s"
  exit "$rc"
}

main "$@"
