#!/bin/bash
# vm.sh <linux|windows|macos> start|stop|revert|pause|unpause|ip|state
#   start    boot the VM headless (run it in the background and leave it: stopping a backgrounded `vmrun start`
#            takes the VM down with it)
#   stop     shut the guest down from inside (Linux: sudo poweroff, Windows: shutdown /s), then wait until vmrun
#            no longer lists it; falls back to `vmrun stop soft`
#   revert   revert to the platform's snapshot (VM must be off)
#   pause / unpause   freeze or resume the whole VM (used by load-supervisor.sh)
#   ip       the guest address; state: running or off
#   tart guests (macOS always; Linux with LINUX_BACKEND=tart): start runs `tart run --no-graphics` detached on the VM
#            host (PID in ~/vm-retest-tart/<vm>.pid there); stop shuts the guest down from inside, falls back to
#            `tart stop`; revert deletes the round's clone and clones the base again (an APFS copy-on-write clone:
#            seconds, no extra disk); pause/unpause are not available (load-supervisor.sh only logs high load)
set -u
. "$(dirname "$0")/env.sh"
p="${1:-}"; cmd="${2:-}"; need_any_platform "$p"
if is_tart "$p"; then
  TVM="$(tart_vm_of "$p")"; TBASE="$(tart_base_of "$p")"
  onhost() { if [ -z "$VM_HOST" ]; then bash -c "$1"; else ssh "${HOST_SSH_OPTS[@]}" "$VM_HOST" "$1"; fi; }
  mstate() { tartr list --format json | python3 -c 'import json,sys; v=[x for x in json.load(sys.stdin) if x["Name"]==sys.argv[1]]; print(v[0]["State"] if v else "missing")' "$TVM"; }
  case "$cmd" in
    start)  [ "$(mstate)" = stopped ] || die "$TVM is $(mstate)"
            onhost "mkdir -p ~/vm-retest-tart; nohup $(printf '%q ' "$TART") run --no-graphics $(printf '%q' "$TVM") > ~/vm-retest-tart/$(printf '%q' "$TVM").log 2>&1 < /dev/null & echo \$! > ~/vm-retest-tart/$(printf '%q' "$TVM").pid; echo started \$(cat ~/vm-retest-tart/$(printf '%q' "$TVM").pid)" ;;
    stop)
      if [ "$(mstate)" = running ]; then
        if [ "$p" = macos ]; then "$HERE/gsh.sh" macos 'sudo -n shutdown -h now' >/dev/null 2>&1
        else "$HERE/gsh.sh" linux 'sudo -n poweroff' >/dev/null 2>&1; fi
        for _ in $(seq 1 36); do [ "$(mstate)" = running ] || break; sleep 5; done
        [ "$(mstate)" = running ] && tartr stop "$TVM"
      fi
      [ "$(mstate)" = running ] && die "$p VM is still running" || echo "$p VM is off" ;;
    revert) [ "$(mstate)" = running ] && die "stop the $p VM first"
            [ "$(mstate)" = missing ] || tartr delete "$TVM"
            tartr clone "$TBASE" "$TVM" && echo "$p reverted: $TVM cloned from $TBASE" ;;
    ip)     guest_of "$p" ;;
    state)  [ "$(mstate)" = running ] && echo running || echo off ;;
    pause|unpause) die "pause/unpause: not available for a tart VM" ;;
    *) die "usage: vm.sh $p start|stop|revert|ip|state" ;;
  esac
  exit 0
fi
need_platform "$p"; vmx="$(vmx_of "$p")"
running() { vmr list | grep -qF "$vmx"; }
case "$cmd" in
  start)   vmr start "$vmx" nogui ;;
  stop)
    if running; then
      if [ "$p" = linux ]; then "$HERE/gsh.sh" linux 'sudo -n poweroff' >/dev/null 2>&1
      else "$HERE/gsh.sh" windows 'shutdown /s /f /t 1' >/dev/null 2>&1; fi
      for _ in $(seq 1 36); do running || break; sleep 5; done
      running && vmr stop "$vmx" soft
      for _ in $(seq 1 24); do running || break; sleep 5; done
    fi
    running && die "$p VM is still running" || echo "$p VM is off" ;;
  revert)  running && die "stop the $p VM first"; vmr revertToSnapshot "$vmx" "$(snapshot_of "$p")" && echo "$p reverted to $(snapshot_of "$p")" ;;
  pause)   vmr pause "$vmx" ;;
  unpause) vmr unpause "$vmx" ;;
  ip)      guest_of "$p" ;;
  state)   running && echo running || echo off ;;
  *) die "usage: vm.sh <linux|windows> start|stop|revert|pause|unpause|ip|state" ;;
esac
