"""The listening socket's capped send buffer (0.2.55).

Autotuned, a window's socket buffered most of a second of a slow renderer's
terminal output in the kernel, and every JSON reply written after it waited
that long. The backend now binds its listening socket itself and fixes its
send buffer, which accepted connections inherit; a platform that refuses the
option keeps its default and the backend starts anyway.
"""

from __future__ import annotations

import logging
import os
import socket
import subprocess
import sys
import time

from agent_team_backend import __main__ as entry


def test_the_cap_is_set_and_accepted_connections_inherit_it() -> None:
    listener = entry._bind_port("127.0.0.1", 0)
    try:
        entry._cap_send_buffer(listener)
        listener.listen()
        with socket.create_connection(listener.getsockname()):
            accepted, _ = listener.accept()
            with accepted:
                got = accepted.getsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF)
                # macOS rounds up a little, Linux doubles; autotuned it is
                # megabytes, and an unset Windows socket reports 64 KB too.
                assert entry._LISTEN_SNDBUF_BYTES <= got <= entry._LISTEN_SNDBUF_BYTES * 2 + 32 * 1024
    finally:
        listener.close()


def test_a_refused_cap_is_logged_and_startup_goes_on(caplog) -> None:
    class Refusing:
        def setsockopt(self, *_args) -> None:
            raise OSError("not supported here")

    with caplog.at_level(logging.WARNING, logger="agent_team_backend.main"):
        entry._cap_send_buffer(Refusing())  # type: ignore[arg-type]
    assert "could not set the listening socket's send buffer" in caplog.text


def test_bind_port_binds_the_given_port_like_uvicorn_would() -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    sock = entry._bind_port("127.0.0.1", port)
    try:
        assert sock.getsockname() == ("127.0.0.1", port)
        reuse = sock.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR)
        assert bool(reuse) is (os.name != "nt")
    finally:
        sock.close()


def test_a_backend_given_a_port_serves_on_it(tmp_path) -> None:
    """The app starts the backend with a port it chose (src/main/backend.ts):
    that path now binds here, so it must still come up and stop cleanly."""
    from tests.test_main_graceful_shutdown import _read_listen_port
    from tests.test_main_parent_watch import _isolated_backend_env

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    backend = subprocess.Popen(
        [sys.executable, "-m", "agent_team_backend", "--port", str(port), "--log-level", "info"],
        env=_isolated_backend_env(tmp_path),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
    )
    try:
        assert backend.stdin is not None
        backend.stdin.write("\n")
        backend.stdin.flush()
        assert _read_listen_port(backend) == port
        accepted = False
        for _ in range(300):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1):
                    accepted = True
                    break
            except OSError:
                time.sleep(0.1)
        assert accepted, "backend never accepted on its port"
        backend.stdin.write(f"{entry.SHUTDOWN_LINE}\n")
        backend.stdin.flush()
        assert backend.wait(timeout=60) == 0
    finally:
        if backend.poll() is None:
            backend.kill()
            backend.wait(timeout=10)


def test_a_port_already_in_use_exits_with_startup_failure(tmp_path) -> None:
    """Binding here instead of in uvicorn keeps its failure: a port someone
    else listens on ends the backend with uvicorn's STARTUP_FAILURE (3),
    saying why, rather than a traceback."""
    from tests.test_main_parent_watch import _isolated_backend_env

    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        result = subprocess.run(
            [sys.executable, "-m", "agent_team_backend", "--port", str(port), "--log-level", "info"],
            env=_isolated_backend_env(tmp_path),
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120,
        )
    assert result.returncode == 3
    log_text = result.stdout + result.stderr + "".join(
        path.read_text(encoding="utf-8", errors="replace") for path in tmp_path.rglob("*.log")
    )
    assert f"could not bind 127.0.0.1:{port}" in log_text
    assert "Traceback" not in log_text
