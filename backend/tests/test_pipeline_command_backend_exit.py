"""A real backend (uvicorn, its own process) and the pipeline commands it runs:
an ordinary stop ends them, and the next start ends what a killed one left."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import pytest

from tests.test_main_graceful_shutdown import _read_listen_port, _wait_healthy
from tests.test_main_parent_watch import _isolated_backend_env

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals and process groups")

_KEY = "ab" * 32


def _start(data_dir: Path) -> tuple[subprocess.Popen, int]:
    backend = subprocess.Popen(
        [sys.executable, "-m", "agent_team_backend", "--port", "0", "--log-level", "warning"],
        env=_isolated_backend_env(data_dir), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, text=True,
    )
    assert backend.stdin is not None
    backend.stdin.write(f"{_KEY} host-token\n")
    backend.stdin.flush()
    port = _read_listen_port(backend)
    _wait_healthy(port)
    return backend, port


def _connect(data_dir: Path, port: int) -> Any:
    from websockets.sync.client import connect

    token = (data_dir / "backend-ws-token").read_text(encoding="utf-8").strip()
    return connect(f"ws://127.0.0.1:{port}/ws?t={token}", max_size=None)


def _ask(ws: Any, msg_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    msg_id = uuid.uuid4().hex
    ws.send(json.dumps({"id": msg_id, "type": msg_type, "payload": payload}))
    while True:
        reply = json.loads(ws.recv(timeout=20))
        if reply.get("id") == msg_id:
            assert reply["ok"], reply
            return reply["payload"]


def _confirm(subject: str) -> dict[str, str]:
    nonce, expires = uuid.uuid4().hex, str(time.time() + 25)
    signed = "\x00".join(("navide/trust-confirm/v2", nonce, expires, "pipeline.command.approve", "", subject))
    return {"nonce": nonce, "expires": expires, "mac": hmac.new(_KEY.encode(), signed.encode(), hashlib.sha256).hexdigest()}


def _run_commands(ws: Any, folder: str, commands: list[str]) -> None:
    """Build, approve and start a run of ``commands``, all in one layer."""
    nodes: list[dict[str, Any]] = [{"id": "trigger", "kind": "trigger", "position": {"x": 0, "y": 0}}]
    edges = []
    for i, command in enumerate(commands):
        nodes.append({"id": f"c{i}", "kind": "command", "position": {"x": 280, "y": 140 * i}, "command": {"command": command}})
        edges.append({"id": f"e{i}", "from": "trigger", "to": f"c{i}", "kind": "main"})
    pipeline_id = _ask(ws, "pipelines.create", {"name": "QC"})["pipeline"]["id"]
    _ask(ws, "pipelines.graph.set", {"pipeline_id": pipeline_id, "graph": {"version": 1, "nodes": nodes, "edges": edges}})
    for command in commands:
        _ask(ws, "pipeline.command.approve", {
            "command": command, "cwd": "", "workspace_path": folder,
            "confirm": _confirm(json.dumps({"command": command, "cwd": folder, "files": {}}, sort_keys=True, separators=(",", ":"))),
        })
    _ask(ws, "pipeline.start", {"workspace_path": folder, "task_description": "qc", "pipeline_id": pipeline_id,
                               "total_stages": 0, "stage_blueprint": []})
    for i, command in enumerate(commands):
        ws.send(json.dumps({"id": f"run{i}", "type": "pipeline.command.run", "payload": {
            "command": command, "workspace_path": folder, "node_id": f"c{i}"}}))


def _pids(files: list[Path]) -> list[int]:
    deadline = time.monotonic() + 20
    while not all(f.exists() and f.read_text().strip() for f in files):
        assert time.monotonic() < deadline, "the commands never started"
        time.sleep(0.05)
    return [int(f.read_text()) for f in files]


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _still(pids: list[int], within: float = 3.0) -> list[int]:
    deadline = time.monotonic() + within
    while (left := [p for p in pids if _alive(p)]) and time.monotonic() < deadline:
        time.sleep(0.05)
    return left


def _stop(backend: subprocess.Popen, pids: list[int]) -> None:
    """Only the processes this test started, by the pid it recorded."""
    if backend.poll() is None:
        backend.kill()
        backend.wait(timeout=10)
    for pid in pids:
        try:
            os.killpg(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


@pytest.mark.parametrize("window", ["there", "gone"])
def test_a_backend_told_to_stop_ends_the_commands_it_runs(tmp_path, window) -> None:
    data_dir, folder = tmp_path / "data", tmp_path / "ws"
    data_dir.mkdir()
    folder.mkdir()
    started = [tmp_path / f"pid{i}" for i in range(3)]
    backend, port = _start(data_dir)
    pids: list[int] = []
    try:
        ws = _connect(data_dir, port)
        try:
            _run_commands(ws, os.path.realpath(folder), [f"sleep 60 & echo $$ > {f}; wait" for f in started])
            pids = _pids(started)
            if window == "gone":
                ws.close()
                time.sleep(0.5)
                assert all(_alive(p) for p in pids), "the commands ended with their window"
            backend.send_signal(signal.SIGTERM)
            assert backend.wait(timeout=10) is not None
        finally:
            ws.close()
        assert _still(pids) == [], "commands went on after the backend stopped"
        for pid in pids:  # what they started themselves, too
            with pytest.raises((ProcessLookupError, PermissionError)):  # EPERM: zombies only (macOS)
                os.killpg(pid, 0)
    finally:
        _stop(backend, pids)


def test_a_backend_that_starts_ends_what_a_killed_one_left_running(tmp_path) -> None:
    data_dir, folder = tmp_path / "data", tmp_path / "ws"
    data_dir.mkdir()
    folder.mkdir()
    started = [tmp_path / "pid0"]
    backend, port = _start(data_dir)
    pids: list[int] = []
    try:
        ws = _connect(data_dir, port)
        _run_commands(ws, os.path.realpath(folder), [f"sleep 60 & echo $$ > {started[0]}; wait"])
        pids = _pids(started)
        time.sleep(0.5)  # on record
        backend.kill()
        backend.wait(timeout=10)
        ws.close()
        assert _alive(pids[0])
        _stop(backend, [])
        backend, port = _start(data_dir)
        assert _still(pids, 10.0) == [], "the new backend left them running"
    finally:
        _stop(backend, pids)


def test_the_wait_for_commands_stands_before_the_databases_close_and_skips_nothing(monkeypatch) -> None:
    import asyncio

    from agent_team_backend import app, pipeline_command

    order = [handler.__name__ for handler in app.app.router.on_shutdown]
    assert order[0] == "_end_pipeline_commands"
    assert order.index("_wait_for_pipeline_commands") < order.index("_stop_log_watcher")

    def fails(*_a: Any) -> None:
        raise RuntimeError("boom")

    # The router stops at the first handler that raises: neither may.
    monkeypatch.setattr(pipeline_command, "begin_shutdown", fails)
    asyncio.run(app._end_pipeline_commands())
    asyncio.run(app._wait_for_pipeline_commands())


def test_the_wait_for_commands_fits_into_the_time_main_gives_the_backend() -> None:
    # It comes before the PTY sweep now, so its wait adds to the sweep's.
    from agent_team_backend import __main__ as backend_main, pipeline_command
    from agent_team_backend.cli_vendors.registry import VENDORS
    from tests.test_shutdown_budget import _SWEEP_HEADROOM_S, _main_sigkill_timer_s

    grace = max((s.shutdown.grace_s for s in VENDORS.values() if s.shutdown is not None and s.shutdown.graceful), default=0.0)
    needed = backend_main._GRACEFUL_SHUTDOWN_S + pipeline_command.SHUTDOWN_WAIT_S + grace + _SWEEP_HEADROOM_S
    assert needed <= _main_sigkill_timer_s()
