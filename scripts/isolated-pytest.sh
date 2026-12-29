#!/usr/bin/env bash
# Runs backend pytest away from the real keychain and the real HOME, with the
# isolation the release gate uses (scripts/release-backend-tests.sh):
#   - env -i with a throwaway HOME and TMPDIR,
#   - a fake `security` first on PATH that only logs and fails,
#   - AGENT_TEAM_ISOLATED_HOME=1: parts of the backend ignore HOME without it.
#     tests/conftest.py checks the result and refuses to run otherwise,
#   - on macOS, sandbox-exec denying exec of /usr/bin/security and the system
#     services behind it, reading or writing the user's own CLI settings and
#     ~/Library, and signals to any process started outside it.
# Always `uv run --no-sync`: it never resolves packages or rewrites the venv
# (a sync from a worktree repoints the editable install's .pth).
#
#   scripts/isolated-pytest.sh <test paths...> [pytest args...]
#
# Paths are relative to the repository root (backend/tests, or files under
# it). Setuid `ps`, which cannot start inside a sandbox, is the one program the
# rules let run outside it: the process-tree tests need it, and it only lists.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
UV="$(command -v uv)"
SCRATCH="$(mktemp -d "${TMPDIR:-/tmp}/navide-isolated-pytest.XXXXXX")"
mkdir -p "$SCRATCH/home" "$SCRATCH/tmp" "$SCRATCH/bin"
trap 'rm -rf "$SCRATCH"' EXIT
FAKE_LOG="$SCRATCH/fake-security.log"
cat > "$SCRATCH/bin/security" <<'EOF'
#!/bin/sh
echo "fake-security $*" >> "${SAFE_PYTEST_LOG:-/dev/null}"
exit 44
EOF
chmod +x "$SCRATCH/bin/security"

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
paths=() options=()
for arg in "$@"; do
  if [[ "$arg" == backend/* && -e "${arg%%::*}" ]]; then paths+=("$arg"); else options+=("$arg"); fi
done
if [[ ${#paths[@]} -eq 0 ]]; then
  echo "usage: scripts/isolated-pytest.sh <backend test paths...> [pytest args...]" >&2
  exit 2
fi

status=0
if [[ "$(uname)" == "Darwin" ]]; then
  SB="$SCRATCH/tests.sb"
  write_sandbox "$SB"
  check_sandbox
  boxed "$UV" --project backend run --no-sync pytest "${paths[@]}" ${options[@]+"${options[@]}"} || status=$?
else
  isolated "$UV" --project backend run --no-sync pytest "${paths[@]}" ${options[@]+"${options[@]}"} || status=$?
fi

if [[ -s "$FAKE_LOG" ]]; then
  echo "isolated-pytest: tests called \`security\` $(wc -l < "$FAKE_LOG") time(s); the fake answered:" >&2
  cat "$FAKE_LOG" >&2
fi
exit "$status"
