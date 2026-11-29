"""The rest of Navide's POSIX hooks read the backend port without spawning `cat`.

Every hook fires on every tool call of every pane, and `$(cat ...)` cost a fork
plus an exec each time (plan mac-1129_572d9a, B4). The shell's own `read` gives
the same result: the port from the file, an inherited value never leaking in,
and a missing file still taking the hook's own "no backend" path in silence.
Run for real under every shell this machine has.

Codex's regular hooks keep `$(cat ...)` on purpose: Codex trusts a hook by
its text per position, so a new text would ask every user who approved the
old one again (test_guard_fail_closed pins it).
"""

from __future__ import annotations

import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from agent_team_backend import guard_fail_closed, kiro_hooks, osplat

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX hook text")

SHELLS = [s for s in ("/bin/sh", "/bin/bash", "/bin/zsh", "/bin/dash", "/bin/ksh") if Path(s).exists()]


def _builders(port_file: Path) -> dict[str, tuple[str, bool]]:
    """name -> (command, whether a missing port prints a denial)."""
    return {
        "kiro-guard": (kiro_hooks._build_guard_command(str(port_file)), False),
        "fail-closed-claude": (guard_fail_closed.hook_command(
            vendor="claude", port_file=shlex.quote(str(port_file)), url_path="/hooks/claude/pretooluse",
            headers=()), True),
        "fail-closed-codex": (guard_fail_closed.codex_hook_command(), True),
    }


@pytest.mark.parametrize("shell", SHELLS)
def test_the_port_is_read_without_cat(tmp_path: Path, monkeypatch, shell: str) -> None:
    monkeypatch.setattr(osplat, "platform_id", "darwin")
    shims = tmp_path / "shims"
    shims.mkdir()
    calls = tmp_path / "calls"
    for name in ("cat", "curl"):
        shim = shims / name
        shim.write_text(f'#!/bin/sh\necho "{name} $*" >> {shlex.quote(str(calls))}\n')
        shim.chmod(0o755)
    port_file = tmp_path / "port"
    env = {
        "PATH": f"{shims}:/usr/bin:/bin",
        "PORT": "9999", "navide_port": "9999",
        "NAVIDE_CODEX_PORT_FILE": str(port_file),
        "NAVIDE_CODEX_AUTH_FILE": str(tmp_path / "auth"), guard_fail_closed.ENV: "1",
    }

    def fire(command: str):
        calls.unlink(missing_ok=True)
        proc = subprocess.run([shell, "-c", command], input="{}", capture_output=True, text=True, env=env, timeout=10)
        return proc, calls.read_text() if calls.exists() else ""

    port_file.write_text("50831")  # the backend writes it without a newline
    for name, (command, _) in _builders(port_file).items():
        _, seen = fire(command)
        assert "cat" not in seen.split(), name
        assert "http://127.0.0.1:50831/" in seen, name

    port_file.unlink()
    for name, (command, denies) in _builders(port_file).items():
        proc, seen = fire(command)
        assert seen == "", name
        assert (proc.returncode, proc.stderr) == (0, ""), name
        assert bool(proc.stdout) is denies, name
