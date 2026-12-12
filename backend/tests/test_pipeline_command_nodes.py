"""Pipeline command nodes: a work node that runs one command line on the
backend with no pane. The graph accepts them; a run needs the user's
approval of the exact command and cwd, passes terminal command protection,
and the exit code decides the node."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import sys
import time
import uuid
from typing import Any

import pytest

from agent_team_backend import app, confirm_token
from agent_team_backend import pipeline_command as pc
from agent_team_backend import pipeline_graph as pg
from agent_team_backend.db import Database
from agent_team_backend.guard import runtime as guard_runtime
from agent_team_backend.guard.store import GuardStore

_KEY = "test-confirmation-key"
PY = sys.executable


def _graph(command: Any, **extra: Any) -> dict[str, Any]:
    return {
        "version": pg.GRAPH_VERSION,
        "nodes": [
            {"id": "trigger", "kind": "trigger", "position": {"x": 0, "y": 0}},
            {"id": "c", "kind": "command", "label": "QC", "position": {"x": 280, "y": 0}, "command": command, **extra},
        ],
        "edges": [{"id": "e-trigger-c", "from": "trigger", "to": "c", "kind": "main"}],
    }


# ── The graph ────────────────────────────────────────────────────────────────

def test_a_command_node_is_a_valid_work_node() -> None:
    g = _graph({"command": "python3 qc.py", "cwd": "/tmp", "timeoutMs": 60_000}, retry={"maxTries": 2})
    assert pg.validate_graph(g) == []


@pytest.mark.parametrize("command", [
    None,
    {},
    {"command": ""},
    {"command": "   "},
    {"command": 3},
    {"command": "ls", "cwd": 3},
    {"command": "ls", "timeoutMs": 999},
    {"command": "ls", "timeoutMs": pc.MAX_TIMEOUT_MS + 1},
    {"command": "ls", "timeoutMs": True},
    {"command": "ls", "extra": 1},
])
def test_a_command_node_needs_a_well_formed_config(command: Any) -> None:
    assert pg.validate_graph(_graph(command)) != []


def test_only_command_nodes_carry_command_config() -> None:
    g = _graph({"command": "ls"})
    g["nodes"][1]["kind"] = "gate"
    assert any("only command nodes" in e for e in pg.validate_graph(g))


def test_update_node_merges_command_config() -> None:
    g = pg.apply_graph_ops(_graph({"command": "ls"}), [{"op": "update_node", "id": "c", "command": {"cwd": "/tmp"}}])
    assert g["nodes"][1]["command"] == {"command": "ls", "cwd": "/tmp"}


def test_a_command_node_starts_error_edges() -> None:
    g = _graph({"command": "ls"})
    g["nodes"].append({"id": "fix", "kind": "gate", "position": {"x": 560, "y": 0}})
    g["edges"].append({"id": "x-c-fix", "from": "c", "to": "fix", "kind": "error"})
    assert pg.validate_graph(g) == []


# ── Running one ─────────────────────────────────────────────────────────────

@pytest.fixture
def db(tmp_path, monkeypatch):
    database = Database(tmp_path / "navide.db")
    monkeypatch.setattr(app, "database", database)
    guard_runtime.set_store_for_test(GuardStore(database))
    confirm_token._reset_for_test(_KEY)
    yield database
    guard_runtime.set_store_for_test(None)
    confirm_token._reset_for_test()


def _confirmation(subject: str, action: str = pc.APPROVE_ACTION) -> dict[str, str]:
    nonce = uuid.uuid4().hex
    expires = str(time.time() + 30)
    payload = "\x00".join(("navide/trust-confirm/v2", nonce, expires, action, "", subject))
    return {"nonce": nonce, "expires": expires,
            "mac": hmac.new(_KEY.encode(), payload.encode(), hashlib.sha256).hexdigest()}


class FakeWebSocket:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)


async def raw(msg_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    session = app.Session(FakeWebSocket())  # type: ignore[arg-type]
    await app.handle_message(session, {"id": "r1", "type": msg_type, "payload": payload})
    return session.websocket.sent[-1]  # type: ignore[attr-defined]


def _py(code: str) -> str:
    return f"{json.dumps(PY)} -c {json.dumps(code)}"


async def _approve(command: str, cwd: str = "") -> dict[str, Any]:
    return await raw("pipeline.command.approve", {
        "command": command, "cwd": cwd, "confirm": _confirmation(pc.approval_subject(command, cwd)),
    })


async def _run(command: str, workspace: str, **extra: Any) -> dict[str, Any]:
    return await raw("pipeline.command.run", {"command": command, "workspace_path": workspace, **extra})


@pytest.mark.asyncio
async def test_an_unapproved_command_does_not_run(db, tmp_path) -> None:
    marker = tmp_path / "ran"
    frame = await _run(_py(f"open({str(marker)!r}, 'w').close()"), str(tmp_path))
    assert frame["ok"] is False and frame["error"]["code"] == "NOT_APPROVED"
    assert not marker.exists()


@pytest.mark.asyncio
async def test_approving_needs_a_confirmation_from_a_window(db, tmp_path) -> None:
    command = _py("print(1)")
    refused = await raw("pipeline.command.approve", {"command": command, "cwd": ""})
    assert refused["ok"] is False and refused["error"]["code"] == "CONFIRMATION_REQUIRED"
    other = await raw("pipeline.command.approve", {
        "command": command, "cwd": "", "confirm": _confirmation(pc.approval_subject("echo other", "")),
    })
    assert other["ok"] is False and other["error"]["code"] == "CONFIRMATION_REQUIRED"
    assert (await _run(command, str(tmp_path)))["error"]["code"] == "NOT_APPROVED"


@pytest.mark.asyncio
async def test_approval_covers_that_command_and_cwd_only(db, tmp_path) -> None:
    command = _py("print(1)")
    assert (await _approve(command))["ok"] is True
    status = await raw("pipeline.command.approvals", {"commands": [
        {"command": command, "cwd": ""},
        {"command": command, "cwd": str(tmp_path)},
        {"command": command + " ", "cwd": ""},
    ]})
    assert status["payload"]["approved"] == [True, False, False]
    assert (await _run(command, str(tmp_path), cwd=str(tmp_path)))["error"]["code"] == "NOT_APPROVED"


@pytest.mark.asyncio
async def test_exit_zero_is_done_with_its_output(db, tmp_path) -> None:
    command = _py("print('hello'); print('---OUTPUT-START---'); print('{\"pass\": 38}'); print('---OUTPUT-END---')")
    await _approve(command)
    frame = await _run(command, str(tmp_path))
    assert frame["ok"] is True, frame
    result = frame["payload"]
    assert result["exit_code"] == 0 and result["timed_out"] is False
    assert result["output"] == {"pass": 38}
    assert "hello" in result["stdout"]


@pytest.mark.asyncio
async def test_a_non_zero_exit_is_reported_with_stderr(db, tmp_path) -> None:
    command = _py("import sys; sys.stderr.write('bad frame'); sys.exit(3)")
    await _approve(command)
    result = (await _run(command, str(tmp_path)))["payload"]
    assert result["exit_code"] == 3 and "bad frame" in result["stderr"]


@pytest.mark.asyncio
async def test_it_runs_in_a_cwd_outside_the_workspace(db, tmp_path) -> None:
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    workspace = tmp_path / "ws"
    workspace.mkdir()
    command = _py("import os; print(os.getcwd())")
    await _approve(command, str(outside))
    result = (await _run(command, str(workspace), cwd=str(outside)))["payload"]
    assert result["exit_code"] == 0
    assert result["stdout"].strip().endswith("elsewhere")


@pytest.mark.asyncio
async def test_a_command_past_its_timeout_is_killed(db, tmp_path) -> None:
    command = _py("import time; time.sleep(30)")
    await _approve(command)
    started = time.monotonic()
    result = (await _run(command, str(tmp_path), timeout_ms=1_000))["payload"]
    assert result["timed_out"] is True and result["exit_code"] is None
    assert time.monotonic() - started < 15


@pytest.mark.asyncio
async def test_guard_refuses_what_it_refuses_in_a_terminal(db, tmp_path) -> None:
    # Approved, and still refused: approval is not a way around Guard.
    command = "rm -rf ~"
    await _approve(command)
    frame = await _run(command, str(tmp_path))
    assert frame["ok"] is False and frame["error"]["code"] == "GUARD_REFUSED"


@pytest.mark.asyncio
async def test_runs_beyond_the_parallel_cap_wait(db, tmp_path, monkeypatch) -> None:
    monkeypatch.setitem(pg.LIMITS, "max_parallel_commands", 2)
    log = tmp_path / "log"
    command = _py(f"import time; p = {str(log)!r}; open(p, 'a').write('+ '); time.sleep(0.6); open(p, 'a').write('- ')")
    await _approve(command)
    frames = await asyncio.gather(*(_run(command, str(tmp_path)) for _ in range(4)))
    assert all(f["ok"] and f["payload"]["exit_code"] == 0 for f in frames)
    depth = peak = 0
    for line in log.read_text().split():
        depth += 1 if line == "+" else -1
        peak = max(peak, depth)
    assert peak == 2


def test_the_output_block_is_parsed_from_the_last_one() -> None:
    text = "---OUTPUT-START---\n{\"a\": 1}\n---OUTPUT-END---\nmore\n---OUTPUT-START---\n{\"a\": 2}\n---OUTPUT-END---\n"
    assert pc.output_block(text) == ({"a": 2}, "")
    assert pc.output_block("no block") == (None, "")
    value, error = pc.output_block("---OUTPUT-START---\nnot json\n---OUTPUT-END---")
    assert value is None and error
