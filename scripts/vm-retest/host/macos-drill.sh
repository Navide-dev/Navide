#!/bin/bash
# macos-drill.sh <artifact dir with one .dmg> <local out dir>: one continuity-drill round in a throwaway macOS clone.
#   DRILL_PHASES=setup,s1,s3a,s3b runs only those scenarios (default: all).
#   revert (fresh clone of MACOS_BASE) -> start -> install the dmg step by step, timed (S7's install half) -> start the
#   stub and the app -> guest/drill.py firstrun (S7's wizard + first pane) -> guest/drill.py all, detached in the guest
#   (s4 takes the guest's network down, so the host only polls for drill-all.done) -> collect -> report card
#   (drill-scorecard.py) -> shut the guest down from inside -> delete the clone.
# Run the pre-VM environment check first (release spec s03b) and keep at most two clones on the VM host.
# The clone is always named navide-drill-*, and nothing else is ever deleted. Fake logins and the stub only.
set -u
MACOS_VM="${MACOS_VM:-navide-drill-macos}"; export MACOS_VM
. "$(dirname "$0")/env.sh"
case "$MACOS_VM" in navide-drill-*) ;; *) die "MACOS_VM must be a navide-drill-* clone, got $MACOS_VM" ;; esac
A="${1:-}"; out="${2:-}"; [ -d "$A" ] && [ -n "$out" ] || die "usage: macos-drill.sh <artifact dir> <local out dir>"
dmg=("$A"/*.dmg); [ -f "${dmg[0]}" ] || die "need one .dmg in $A"; b="$(basename "${dmg[0]}")"
mkdir -p "$out"; t0=$(date +%s); step() { echo "== $(date +%H:%M:%S) +$(( $(date +%s) - t0 ))s $*"; }
now() { python3 -c 'import time; print(f"{time.time():.1f}")'; }

step revert; st="$("$HERE/vm.sh" macos state)"; [ "$st" = off ] || [ "$st" = missing ] || [ "$st" = stopped ] || die "$MACOS_VM is $st"
"$HERE/vm.sh" macos revert || die "revert failed"
step start; "$HERE/vm.sh" macos start || die "start failed"
for _ in $(seq 1 60); do "$HERE/gsh.sh" macos true 2>/dev/null && break; sleep 5; done
"$HERE/gsh.sh" macos 'mkdir -p ~/wh' || die "guest ssh not up"
"$HERE/gcp.sh" macos put "$GUEST_DIR"/*.* || die "copying the scripts failed"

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
  claude --version; python3 guest-setup.py ~/wh
  d=~/Library/'Application Support'/agent-team; mkdir -p \"\$d\"; echo '{\"enabled\":true,\"port\":9223}' > \"\$d/cdp-debug.json\"
  (nohup python3 stub.py 8951 'touch RAN.txt' \$HOME/wh/stub.log > stub.out 2>&1 < /dev/null & echo \$! > stub.pid)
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

step firstrun; "$HERE/gsh.sh" macos 'export PATH=$HOME/.local/bin:/usr/local/bin:$PATH; python3 drill.py ~/wh firstrun > drill-firstrun.out 2>&1; tail -20 drill-firstrun.out'

step drill; "$HERE/gsh.sh" macos 'export PATH=$HOME/.local/bin:/usr/local/bin:$PATH; (nohup python3 drill.py ~/wh '"${DRILL_PHASES:-all}"' > drill-all.out 2>&1 < /dev/null & echo $! > drill.pid); cat drill.pid'
# s4 drops the guest's network for ~90 s: ssh failures while polling are expected. Upper bound 2 h.
for _ in $(seq 1 240); do
  sleep 30
  r="$("$HERE/gsh.sh" macos 'test -f drill-all.done && echo done; tail -1 drill-all.out' 2>/dev/null)" || { echo "(guest unreachable)"; continue; }
  echo "$r" | tail -1
  case "$r" in done*) break ;; esac
done

step collect
"$HERE/gsh.sh" macos 'cp ~/Library/"Application Support"/agent-team/logs/backend.log backend.log 2>/dev/null
  tar czf evidence.tgz macup.out drill-*.out drill.jsonl drill.json drill-logs firstrun-host.json results.jsonl stub.log clipids.jsonl backend.log shots 2>/dev/null; ls -la evidence.tgz'
"$HERE/gcp.sh" macos get evidence.tgz "$out"
(cd "$out" && tar xzf evidence.tgz) && python3 "$HERE/drill-scorecard.py" "$out" "${DRILL_VERSION:-}"; rc=$?

step stop; "$HERE/vm.sh" macos stop
step delete; [ "$("$HERE/vm.sh" macos state)" = running ] && die "$MACOS_VM still running: not deleting it"
tartr delete "$MACOS_VM" && echo "deleted $MACOS_VM"
step "done: scorecard exit $rc, round $(( $(date +%s) - t0 )) s"
exit "$rc"
