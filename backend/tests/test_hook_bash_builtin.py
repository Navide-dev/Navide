"""Claude's hooks send their request with bash's own /dev/tcp under bash.

Every hook fires on every tool call of every pane, and curl was one more exec
each time on top of the shell the CLI starts (plan mac-1129_572d9a, S8). Under
bash the request now goes through builtins; every other shell runs the curl
line unchanged. Either way the hook must answer exactly as before: the same
request, the decision on stdout where one is read, exit 0 with nothing printed
when there is no backend, and a backend that accepts but never answers must
not hold the CLI past the hook's own deadline. Run for real under every shell
this machine has.
"""

from __future__ import annotations

import http.server
import json
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from agent_team_backend import claude_hooks, hook_auth, osplat

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX hook text")

SHELLS = [s for s in ("/bin/sh", "/bin/bash", "/bin/zsh", "/bin/dash", "/bin/ksh") if Path(s).exists()]
REAL_CURL = shutil.which("curl")


def _is_bash(shell: str) -> bool:
    out = subprocess.run([shell, "-c", 'printf %s "${BASH_VERSINFO-}"'], capture_output=True, text=True)
    return bool(out.stdout)


class _Handler(http.server.BaseHTTPRequestHandler):
    status = 200
    reply = b""
    seen: list[tuple[str, dict, bytes]] = []

    def do_POST(self) -> None:  # noqa: N802
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        type(self).seen.append((self.path, dict(self.headers), body))
        self.send_response(type(self).status)
        self.send_header("Content-Length", str(len(type(self).reply)))
        self.end_headers()
        self.wfile.write(type(self).reply)

    def log_message(self, *_args) -> None:
        pass


@pytest.fixture
def env(tmp_path: Path, monkeypatch):
    if REAL_CURL is None:
        pytest.skip("no curl to compare with")
    monkeypatch.setattr(osplat, "platform_id", sys.platform)
    header = tmp_path / "hook-auth"
    secret = "s" * 12 + "-fake"  # built at run time, never a real secret
    header.write_text(f"{hook_auth.HEADER}: {secret}\n")
    monkeypatch.setattr(hook_auth, "header_file", lambda: header)
    shims = tmp_path / "shims"
    shims.mkdir()
    calls = tmp_path / "calls"
    (shims / "curl").write_text(f'#!/bin/sh\necho curl >> {shlex.quote(str(calls))}\nexec {shlex.quote(REAL_CURL)} "$@"\n')
    (shims / "curl").chmod(0o755)

    class Handler(_Handler):
        seen: list = []

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port_file = tmp_path / "backend-port"
    port_file.write_text(str(server.server_address[1]))  # no newline, as the backend writes it
    yield {
        "tmp": tmp_path, "port_file": port_file, "handler": Handler, "calls": calls, "secret": secret,
        "env": {"PATH": f"{shims}:/usr/bin:/bin", "LANG": "en_US.UTF-8"},
    }
    server.shutdown()
    server.server_close()


PAYLOAD = json.dumps({"hook_event_name": "PreToolUse", "tool_input": {"command": "echo 中文 ñ"}}, ensure_ascii=False)


def _fire(e, shell: str, command: str, payload: str = PAYLOAD, extra_env: dict | None = None, timeout: float = 30):
    e["calls"].unlink(missing_ok=True)
    started = time.monotonic()
    proc = subprocess.run(
        [shell, "-c", command], input=payload.encode(), capture_output=True,
        env={**e["env"], **(extra_env or {})}, timeout=timeout,
    )
    curls = e["calls"].read_text().split() if e["calls"].exists() else []
    return proc, len(curls), time.monotonic() - started


@pytest.mark.parametrize("shell", SHELLS)
def test_signal_hook_delivers_the_same_request_with_no_extra_process_under_bash(env, shell: str) -> None:
    command = claude_hooks._build_curl_command(str(env["port_file"]), "pre_tool_use")
    proc, curls, _ = _fire(env, shell, command)
    assert (proc.returncode, proc.stdout, proc.stderr) == (0, b"", b"")
    assert curls == (0 if _is_bash(shell) else 1)
    [(path, headers, body)] = env["handler"].seen
    assert path == "/hooks/claude"
    assert body == PAYLOAD.encode()
    assert headers["X-Agent-Team-Event"] == "pre_tool_use"
    assert headers["Content-Type"] == "application/json"
    assert headers[hook_auth.HEADER] == env["secret"]


@pytest.mark.parametrize("shell", SHELLS)
def test_guard_and_stop_print_the_decision_and_forward_the_pane_token(env, shell: str) -> None:
    from agent_team_backend import guard_hooks

    env["handler"].reply = b'{"hookSpecificOutput": {"permissionDecision": "deny", "x": "\xe4\xb8\xad"}}\n'
    guard = claude_hooks._build_guard_command(str(env["port_file"]))
    proc, _, _ = _fire(env, shell, guard, extra_env={guard_hooks.PANE_TOKEN_ENV: "tok-1"})
    assert (proc.returncode, proc.stdout, proc.stderr) == (0, env["handler"].reply, b"")
    path, headers, _ = env["handler"].seen[-1]
    assert path == "/hooks/claude/pretooluse"
    assert headers[guard_hooks.PANE_TOKEN_HEADER] == "tok-1"

    proc, _, _ = _fire(env, shell, guard)
    assert proc.stdout == env["handler"].reply
    assert not env["handler"].seen[-1][1].get(guard_hooks.PANE_TOKEN_HEADER)

    stop = claude_hooks._build_curl_command(str(env["port_file"]), "stop")
    proc, _, _ = _fire(env, shell, stop)
    assert (proc.returncode, proc.stdout) == (0, env["handler"].reply)


@pytest.mark.parametrize("shell", SHELLS)
def test_a_refused_answer_prints_nothing(env, shell: str) -> None:
    env["handler"].status = 403
    env["handler"].reply = b'{"decision": "block"}'
    for command in (
        claude_hooks._build_guard_command(str(env["port_file"])),
        claude_hooks._build_curl_command(str(env["port_file"]), "stop"),
    ):
        proc, _, _ = _fire(env, shell, command)
        assert (proc.returncode, proc.stdout) == (0, b"")


@pytest.mark.parametrize("shell", SHELLS)
def test_no_backend_is_a_silent_zero_exit(env, shell: str) -> None:
    builders = [
        claude_hooks._build_curl_command(str(env["port_file"]), "post_tool_use"),
        claude_hooks._build_guard_command(str(env["port_file"])),
        claude_hooks._build_curl_command(str(env["port_file"]), "stop"),
        claude_hooks._build_rewake_command(str(env["port_file"])),
    ]
    env["port_file"].unlink()
    for command in builders:
        proc, curls, _ = _fire(env, shell, command)
        assert (proc.returncode, proc.stdout, proc.stderr, curls) == (0, b"", b"", 0)

    with socket.socket() as s:  # a port nobody listens on
        s.bind(("127.0.0.1", 0))
        env["port_file"].write_text(str(s.getsockname()[1]))
    for command in builders:
        proc, _, _ = _fire(env, shell, command)
        assert (proc.returncode, proc.stdout) == (0, b"")


@pytest.mark.parametrize("shell", SHELLS)
def test_a_backend_that_accepts_but_never_answers_does_not_hold_the_hook(env, shell: str) -> None:
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(16)
    env["port_file"].write_text(str(listener.getsockname()[1]))
    try:
        # post_tool_use and the guard give up after 2 s and 9 s, as curl -m did.
        for command, limit in (
            (claude_hooks._build_curl_command(str(env["port_file"]), "post_tool_use"), 2),
            (claude_hooks._build_guard_command(str(env["port_file"])), claude_hooks._GUARD_CURL_TIMEOUT_S),
        ):
            proc, _, elapsed = _fire(env, shell, command, timeout=limit + 20)
            assert (proc.returncode, proc.stdout) == (0, b"")
            assert elapsed < limit + 5
    finally:
        listener.close()


@pytest.mark.parametrize("shell", SHELLS)
def test_rewake_wakes_on_a_body_and_stays_quiet_without_one(env, shell: str) -> None:
    command = claude_hooks._build_rewake_command(str(env["port_file"]))
    env["handler"].reply = "訊息 from pane\nline two".encode()
    proc, curls, _ = _fire(env, shell, command)
    assert proc.returncode == 2
    assert proc.stderr == env["handler"].reply + b"\n"
    assert curls == (0 if _is_bash(shell) else 1)
    assert env["handler"].seen[-1][0] == "/hooks/claude/rewake"

    env["handler"].reply = b"done\n\n"  # trailing newlines dropped, as $( ) drops them
    proc, _, _ = _fire(env, shell, command)
    assert (proc.returncode, proc.stderr) == (2, b"done\n")

    for blank in (b"", b"\n\n"):
        env["handler"].reply = blank
        proc, _, _ = _fire(env, shell, command)
        assert (proc.returncode, proc.stderr) == (0, b"")


@pytest.mark.parametrize("shell", [s for s in SHELLS if _is_bash(s)])
def test_a_body_too_big_to_buffer_still_goes_through_curl(env, shell: str) -> None:
    big = json.dumps({"tool_input": {"content": "中" * 40000}}, ensure_ascii=False)
    command = claude_hooks._build_curl_command(str(env["port_file"]), "pre_tool_use")
    proc, curls, _ = _fire(env, shell, command, payload=big)
    assert (proc.returncode, curls) == (0, 1)
    assert env["handler"].seen[-1][2] == big.encode()


def test_only_claude_and_qwen_hooks_take_the_builtin_path(env) -> None:
    """Codex trusts a hook by its text; Kiro, Copilot and the fail-closed guard
    keep theirs too (test_hook_port_read pins them)."""
    from agent_team_backend import codex_session_hooks, copilot_hooks, guard_fail_closed, kiro_hooks

    pf = str(env["port_file"])
    for command in (
        claude_hooks._build_curl_command(pf, "stop"), claude_hooks._build_guard_command(pf),
        claude_hooks._build_rewake_command(pf), claude_hooks._build_curl_command(pf, "stop", endpoint="qwen"),
    ):
        assert "/dev/tcp/127.0.0.1/" in command
    for command in (
        kiro_hooks._build_guard_command(pf), copilot_hooks._build_guard_command(pf, "bash"),
        codex_session_hooks.hook_command(), codex_session_hooks.guard_hook_command(),
        guard_fail_closed.codex_hook_command(),
        guard_fail_closed.hook_command(vendor="claude", port_file=pf, url_path="/x", headers=()),
    ):
        assert "/dev/tcp" not in command
