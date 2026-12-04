#!/bin/bash
# plugin-accept.sh <linux|windows|macos> <kit dir> <out dir> [phase ...]
#   The 0.2.53 third-party plugin acceptance round (docs/en-US/vm-plugin-acceptance.md) on a guest that already runs
#   the build under test (linux-up.sh / windows-up.sh / macos-up.sh first).
#   <kit dir>: tests/vm-plugins/dist/<target> from `node tests/vm-plugins/build.mjs` (staged probe folders,
#              build-report.json). The probes are packaged inside the guest: navide-plugin packages a native backend
#              only on its own platform.
#   Phases default to the whole list below; errpanel restarts the app (linux, windows) between break and check.
#   Every verdict lands in <guest root>/plugin-results.jsonl; the end of the round copies it (with the logs) to
#   <out dir>/<platform>/ and prints the capability x platform table (host/plugin-matrix.py).
# Does not start, revert or stop the VM, and runs no environment pre-check: the commander schedules the round
# (at most 2 VMs at once, stop at 30Gi free) after the eight-item VM host check.
set -u
. "$(dirname "$0")/env.sh"
p="${1:-}"; kit="${2:-}"; out="${3:-}"; need_any_platform "$p"
[ -f "$kit/build-report.json" ] && [ -n "$out" ] || die "usage: plugin-accept.sh <linux|windows|macos> <kit dir with build-report.json> <out dir> [phase ...]"
shift 3
phases=("$@")
[ ${#phases[@]} -gt 0 ] || phases=(setup install sandbox lifetime network crash regress p1 errpanel channel gitcreds share keys browserport aidispatch watchdog crashcpu stop)
mkdir -p "$out/$p"

g() {  # run one driver phase in the guest; the driver's own exit code is the phase's
  if [ "$p" = windows ]; then "$HERE/gsh.sh" windows "py:python plugin_accept.py %USERPROFILE%\\wh $*"
  else "$HERE/gsh.sh" "$p" "python3 plugin_accept.py \$HOME/wh $*"; fi
}

# 1. Driver scripts (guest/*.*) and the kit (as one archive: gcp.sh copies files, not folders).
"$HERE/gcp.sh" "$p" put "$GUEST_DIR"/*.* || die "copy of the guest scripts failed"
tgz="$(mktemp -d)/vmprobe-kit.tgz"
tar czf "$tgz" -C "$kit" build-report.json stage || die "kit archive failed"
"$HERE/gcp.sh" "$p" put "$tgz" || die "copy of the kit failed"
k="$(basename "$tgz")"
if [ "$p" = windows ]; then
  "$HERE/gsh.sh" windows "\$w=\"\$env:USERPROFILE\\wh\"; New-Item -ItemType Directory -Force \"\$w\\vm-plugins\" | Out-Null; tar -xzf \"\$w\\$k\" -C \"\$w\\vm-plugins\"; 'kit ok'"
else
  "$HERE/gsh.sh" "$p" "mkdir -p vm-plugins && tar xzf $k -C vm-plugins && chmod 0755 vm-plugins/stage/*/backend/probe && echo kit ok"
fi

# 2. Hosts entry for rebind.vmprobe.test (C2: a declared DNS name that resolves to loopback). Needs admin; without it
#    the driver records that item as SKIP.
if [ "$p" = windows ]; then
  "$HERE/gsh.sh" windows "\$h=\"\$env:SystemRoot\\System32\\drivers\\etc\\hosts\"; if (-not (Select-String -Quiet -Path \$h -Pattern 'rebind.vmprobe.test')) { try { Add-Content -Path \$h -Value '127.0.0.1 rebind.vmprobe.test api.vmprobe.test' -ErrorAction Stop; 'hosts entry added' } catch { 'hosts entry: not elevated' } } else { 'hosts entry present' }"
else
  "$HERE/gsh.sh" "$p" "grep -q rebind.vmprobe.test /etc/hosts && echo hosts entry present || { echo '127.0.0.1 rebind.vmprobe.test api.vmprobe.test' | sudo -n tee -a /etc/hosts >/dev/null && echo hosts entry added || echo 'hosts entry: no passwordless sudo'; }"
fi

# 3. The phases, one at a time. A phase that fails is recorded and the round goes on.
for ph in "${phases[@]}"; do
  echo "=== $ph"
  case "$ph" in
    errpanel)
      for plugin in navide.plans navide.mini-ide; do
        g errpanel-break "$plugin"
        if [ "$p" = macos ]; then echo "macOS: quit and reopen Navide by hand now, then press Enter"; read -r _
        else "$HERE/restart-app.sh" "$p"; sleep 20; fi
        g errpanel-check "$plugin"
        g errpanel-restore "$plugin"
        if [ "$p" = macos ]; then echo "macOS: quit and reopen Navide by hand now, then press Enter"; read -r _
        else "$HERE/restart-app.sh" "$p"; sleep 20; fi
      done ;;
    *) g "$ph" ;;
  esac
done

# 4. Evidence: results, driver state, fake service log, screenshots, the app's main.log and backend.log.
if [ "$p" = windows ]; then
  "$HERE/gsh.sh" windows "\$w=\"\$env:USERPROFILE\\wh\"; \$t=\"\$w\\pacopy\"; New-Item -ItemType Directory -Force \$t | Out-Null
foreach (\$n in 'main.log','backend.log') { \$s=\"\$env:APPDATA\\Agent-Team\\logs\\\$n\"; if (Test-Path \$s) { \$fs=[IO.File]::Open(\$s,'Open','Read','ReadWrite'); \$o=[IO.File]::Create(\"\$t\\\$n\"); \$fs.CopyTo(\$o); \$o.Close(); \$fs.Close() } }
\$items=@(\"\$w\\plugin-results.jsonl\",\"\$w\\plugin-accept.json\",\"\$w\\fakesvc.log\",\"\$w\\shots\",\"\$t\\main.log\",\"\$t\\backend.log\") | ? { Test-Path \$_ }
Compress-Archive -Force -Path \$items -DestinationPath \"\$w\\plugin-evidence.zip\"; 'evidence ok'"
  "$HERE/gcp.sh" windows get plugin-evidence.zip "$out/$p"
  (cd "$out/$p" && unzip -o -q plugin-evidence.zip plugin-results.jsonl)
else
  logs='~/.local/share/Agent-Team/logs'; [ "$p" = macos ] && logs='~/Library/"Application Support"/agent-team/logs'
  "$HERE/gsh.sh" "$p" "cp $logs/main.log $logs/backend.log . 2>/dev/null; tar czf plugin-evidence.tgz plugin-results.jsonl plugin-accept.json fakesvc.log shots main.log backend.log 2>/dev/null; echo evidence ok"
  "$HERE/gcp.sh" "$p" get plugin-evidence.tgz "$out/$p"
  tar xzf "$out/$p/plugin-evidence.tgz" -C "$out/$p" plugin-results.jsonl
fi
python3 "$HERE/plugin-matrix.py" "$out"/*/plugin-results.jsonl --out "$out/plugin-matrix"
