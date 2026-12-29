#!/usr/bin/env bash
# Backend release gate, run away from the release machine's real keychain.
#
# release.sh signs with the login keychain, so the gate cannot run inside a
# sandbox as a whole; this script isolates only the backend tests:
#   - env -i with a throwaway HOME and TMPDIR,
#   - a fake `security` first on PATH that only logs and fails,
#   - AGENT_TEAM_ISOLATED_HOME=1: parts of the backend ignore HOME without it.
#     tests/conftest.py checks the result and refuses to run otherwise,
#   - on macOS, sandbox-exec denying exec of /usr/bin/security and the system
#     services behind it, reading or writing the user's own CLI settings and
#     ~/Library, and signals to any process started outside it.
# Setuid `ps`, which cannot start inside a sandbox, is the one program the rules
# let run outside it: the process-tree tests need it, and it only lists. The
# files that spawn and reap processes run in a second, serial pass. The earlier
# release gates have already synced backend/.venv, so these runs use --no-sync
# and never resolve packages under the throwaway HOME.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
UV="$(command -v uv)"
SCRATCH="$(mktemp -d "${TMPDIR:-/tmp}/navide-release-pytest.XXXXXX")"
mkdir -p "$SCRATCH/home" "$SCRATCH/tmp" "$SCRATCH/bin"
trap 'rm -rf "$SCRATCH"' EXIT
FAKE_LOG="$SCRATCH/fake-security.log"
cat > "$SCRATCH/bin/security" <<'EOF'
#!/bin/sh
echo "fake-security $*" >> "${SAFE_PYTEST_LOG:-/dev/null}"
exit 44
EOF
chmod +x "$SCRATCH/bin/security"
echo "release-backend-tests: HOME=$SCRATCH/home" >&2

SERIAL_FILES=(
  backend/tests/cli_regression/test_isolation.py
  backend/tests/test_osplat_darwin_pane_helper.py
  backend/tests/test_proc_rusage.py
  backend/tests/test_host_shell_tree_kill.py
  backend/tests/test_pty_registry.py
  backend/tests/test_terminals_breakaway_kill.py
  backend/tests/test_terminals_exit_orphan_reap.py
)

# The main pass runs on four pytest-xdist workers, one file at a time each,
# as CI does, then the tests marked `serial` (wall-clock timed) run alone.
# The files above (PTYs, process reaping) stay serial.
XDIST=(-n 4 --dist loadfile -m "not serial")

# The home of the account itself: HOME can point elsewhere.
REAL_HOME="$(perl -MCwd=realpath -e 'print realpath((getpwuid($<))[7])')"

# The user's own CLI settings and Library, closed to the tests. Named one by
# one rather than the whole home: the checkout and uv's Python may be in it.
write_sandbox() {
  local home="$REAL_HOME" python escaped
  python="$("$ROOT/backend/.venv/bin/python" -c 'import os, sys; print(os.path.realpath(sys.base_prefix))')"
  escaped="$(printf '%s' "$home" | sed 's/[^A-Za-z0-9_/-]/\\&/g')"
  cat > "$1" <<EOF
(version 1)
(allow default)
(deny process-exec (literal "/usr/bin/security"))
(allow process-exec (literal "/bin/ps") (with no-sandbox))
(deny mach-lookup
  (global-name "com.apple.securityd.xpc") (global-name "com.apple.securityd") (global-name "com.apple.securityd.general")
  (global-name "com.apple.SecurityServer") (global-name "com.apple.secd") (global-name "com.apple.security.agent"))
(deny file-read-data file-write*
  (subpath "$home/Library")
  (regex #"^$escaped/\.(agents|aider|claude|codex|copilot|cursor|devin|factory|gemini|goose|grok|hermes|kilo|kimi|kiro|minimax|muse|navide|openclaw|opencode|pi(/|$)|qwen)")
  (regex #"^$escaped/\.(config|local/share)/(agents|copilot|devin|goose|kilo|mcode|muse|opencode)"))
(allow file-read-data (subpath "$python"))
(allow file-read-data file-write* (subpath "$ROOT") (subpath "$(cd "$SCRATCH" && pwd -P)"))
(deny signal)
(allow signal (target same-sandbox))
EOF
}

# Asks through the same rules the tests run under, so a rule that is missing,
# misspelled or not applied stops the run before pytest starts.
check_sandbox() {
  local path
  if ! boxed /bin/test -r "$ROOT/backend"; then
    echo "backend tests refused: the sandbox does not start here (already inside one?)" >&2
    exit 1
  fi
  for path in "$REAL_HOME/.claude" "$REAL_HOME/Library"; do
    if boxed /bin/test -r "$path" || boxed /bin/test -w "$path"; then
      echo "backend tests refused: the sandbox leaves $path open" >&2
      exit 1
    fi
  done
  if boxed /bin/kill -0 $$ 2>/dev/null; then
    echo "backend tests refused: the sandbox lets processes outside it be ended" >&2
    exit 1
  fi
  if boxed /usr/bin/security help >/dev/null 2>&1; then
    echo "backend tests refused: the sandbox lets /usr/bin/security start" >&2
    exit 1
  fi
}

# macOS only: isolated, and inside the sandbox.
boxed() {
  isolated /usr/bin/sandbox-exec -f "$SB" "$@"
}

isolated() {
  env -i HOME="$SCRATCH/home" USER="$USER" LANG=en_US.UTF-8 TMPDIR="$SCRATCH/tmp" \
    AGENT_TEAM_ISOLATED_HOME=1 \
    SAFE_PYTEST_LOG="$FAKE_LOG" \
    PATH="$SCRATCH/bin:$ROOT/backend/.venv/bin:$(dirname "$UV"):/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin" \
    "$@"
}

cd "$ROOT"
if [[ "$(uname)" == "Darwin" ]]; then
  SB="$SCRATCH/tests.sb"
  write_sandbox "$SB"
  check_sandbox
  deselects=()
  # --deselect, not --ignore: the CLI regression inventory checks a full
  # collection, so these files must still be collected in this pass. Node ids
  # are relative to backend/, pytest's rootdir.
  for f in "${SERIAL_FILES[@]}"; do deselects+=("--deselect=${f#backend/}"); done
  boxed "$UV" --project backend run --no-sync pytest backend/tests "${XDIST[@]}" "${deselects[@]}"
  boxed "$UV" --project backend run --no-sync pytest backend/tests -m serial "${deselects[@]}"
  boxed "$UV" --project backend run --no-sync pytest "${SERIAL_FILES[@]}"
else
  isolated "$UV" --project backend run --no-sync pytest backend/tests "${XDIST[@]}"
  isolated "$UV" --project backend run --no-sync pytest backend/tests -m serial
fi

if [[ -s "$FAKE_LOG" ]]; then
  echo "release-backend-tests: tests called \`security\` $(wc -l < "$FAKE_LOG") time(s); the fake answered:" >&2
  cat "$FAKE_LOG" >&2
fi
