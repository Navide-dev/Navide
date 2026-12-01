"""onboarding.run and the remote panes spawn through create_async.

On Windows the ConPTY spawn runs on a worker thread, so these callers now
await it. What can happen during that await is covered here: another gated
update asking to start, the window going away, a terminal.create.cancel.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import app as app_mod
from agent_team_backend import remote_devcontainer as rd
from agent_team_backend import remote_devcontainer_ws, remote_ssh, ws_handlers
from agent_team_backend.mcp_server import wiring


class _ParkedSpawnTerminals:
    """create_async parks until released; a synchronous create is a failure."""

    def __init__(self) -> None:
        self.created: list[dict[str, Any]] = []
        self.killed: list[tuple[str, bool]] = []
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    def get(self, _tid: str) -> None:
        return None

    def create(self, **_kwargs: Any) -> Any:
        raise AssertionError("spawned synchronously on the loop")

    async def create_async(self, **kwargs: Any) -> Any:
        self.created.append(kwargs)
        self.started.set()
        await self.release.wait()
        return SimpleNamespace(
            id=f"t-{len(self.created)}", pane_id=kwargs["pane_id"], proc=SimpleNamespace(pid=4242),
            metadata=kwargs.get("metadata") or {}, output_taps=[], closed=False,
        )

    async def kill(self, tid: str, force: bool = False) -> None:
        self.killed.append((tid, force))

    def write(self, _tid: str, _text: str) -> None:
        return None


class _FakeWebSocket:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send_json(self, payload: dict) -> None:
        self.sent.append(payload)


@pytest.fixture(autouse=True)
def _clean_state():
    yield
    ws_handlers._GATED_UPDATE_RUN.clear()
    ws_handlers._GATED_UPDATE_STARTING.clear()
    for tid in [t for t in app_mod._PTY_OWNERS if t.startswith("t-")]:
        app_mod._PTY_OWNERS.pop(tid, None)


# ── onboarding.run ────────────────────────────────────────────────────────────
@pytest.fixture
def gated_update(monkeypatch: pytest.MonkeyPatch) -> None:
    # Never resolve (or run) a real binary: the command is only recorded.
    monkeypatch.setattr(app_mod.onboarding_deps, "resolve_run", lambda request: {
        "ok": True, "needs_terminal": True, "command": f"{request.get('agent_key')} update",
    })
    monkeypatch.setattr(ws_handlers, "_gated_update_dep", lambda payload: SimpleNamespace(id="codex"))
    monkeypatch.setattr(ws_handlers.agent_messaging, "list_panes", lambda: [])


def _onboarding_session(terminals: Any) -> Any:
    session = app_mod.Session(_FakeWebSocket())  # type: ignore[arg-type]
    session.terminals = terminals
    return session


async def _run_update(session: Any, msg_id: str) -> None:
    await app_mod.handle_message(session, {
        "id": msg_id, "type": "onboarding.run",
        "payload": {"kind": "maintenance", "agent_key": "codex", "action": "update"},
    })


@pytest.mark.asyncio
async def test_a_second_gated_update_is_refused_while_the_first_one_spawns(gated_update: None) -> None:
    terminals = _ParkedSpawnTerminals()
    session = _onboarding_session(terminals)
    first = asyncio.create_task(_run_update(session, "u1"))
    await terminals.started.wait()

    assert ws_handlers._update_gate("codex")["reason"] == "update-running"
    await _run_update(session, "u2")
    refused = session.websocket.sent[-1]["payload"]
    assert refused["ok"] is False and refused["gate"]["reason"] == "update-running"
    assert len(terminals.created) == 1

    terminals.release.set()
    await first
    started = session.websocket.sent[-1]["payload"]
    assert started["run_id"] == "t-1"
    assert ws_handlers._GATED_UPDATE_STARTING == []
    assert ws_handlers._GATED_UPDATE_RUN == [(session, "t-1")]
    assert session._onboarding_runs == {"t-1"}


@pytest.mark.asyncio
async def test_a_failed_spawn_releases_the_reservation(gated_update: None) -> None:
    class _Failing(_ParkedSpawnTerminals):
        async def create_async(self, **kwargs: Any) -> Any:
            raise OSError("no pty")

    session = _onboarding_session(_Failing())
    await _run_update(session, "u1")
    assert session.websocket.sent[-1]["payload"]["spawn_failed"] is True
    assert ws_handlers._GATED_UPDATE_STARTING == []
    assert ws_handlers._update_gate("codex")["blocked"] is False


@pytest.mark.asyncio
async def test_a_run_whose_window_left_during_the_spawn_is_killed(gated_update: None) -> None:
    terminals = _ParkedSpawnTerminals()
    session = _onboarding_session(terminals)
    task = asyncio.create_task(_run_update(session, "u1"))
    await terminals.started.wait()
    session.dead = True  # the disconnect's run cleanup has already run
    terminals.release.set()
    await task

    assert terminals.killed == [("t-1", True)]
    assert "t-1" not in app_mod._PTY_OWNERS
    assert session._onboarding_runs == set()
    assert ws_handlers._GATED_UPDATE_RUN == [] and ws_handlers._GATED_UPDATE_STARTING == []


# ── remote panes (devcontainer and SSH) ───────────────────────────────────────
_SSH_SPEC = {"kind": "ssh", "host": "build-box", "user": "dev", "port": 2222, "keyPath": ""}
_REMOTE_CASES = {
    "devcontainer": (
        {rd.SETTING_KEY: True, rd.TRUSTED_KEY: [{"host": "mac-mini-ubuntu", "container": "devc-navide-app"}]},
        {"agent_key": "remote", "remote": {
            "host": "mac-mini-ubuntu", "container": "devc-navide-app", "network": {"mode": "host"}, "cli": "claude",
        }},
    ),
    "ssh": (
        {rd.SETTING_KEY: True, remote_ssh.TRUSTED_KEY: [{k: v for k, v in _SSH_SPEC.items() if k != "kind"}]},
        {"agent_key": "terminal", "remote": dict(_SSH_SPEC)},
    ),
}


async def _remote_create(
    monkeypatch: pytest.MonkeyPatch, case: str, cancel_during_spawn: bool,
) -> tuple[Any, _ParkedSpawnTerminals, dict[str, Any], BaseException | None]:
    settings, payload = _REMOTE_CASES[case]

    async def read() -> dict[str, Any]:
        return settings

    monkeypatch.setattr(remote_devcontainer_ws, "_settings", read)
    monkeypatch.setattr(wiring, "backend_port", lambda: 49161)
    terminals = _ParkedSpawnTerminals()
    sock = _FakeWebSocket()
    session = SimpleNamespace(terminals=terminals, send_json=sock.send_json, sent=sock.sent, dead=False)
    tx = {"cancelled": False, "committed": False, "term_id": ""}
    task = asyncio.create_task(remote_devcontainer_ws.create_remote_pane(
        session, "m1", "terminal.create", {"pane_id": "p1", "cols": 80, "rows": 24, **payload}, tx, "g1",
    ))
    await terminals.started.wait()
    if cancel_during_spawn:
        tx["cancelled"] = True  # a terminal.create.cancel, with no term_id to roll back yet
    terminals.release.set()
    try:
        await task
    except BaseException as err:  # noqa: BLE001 — the test inspects it
        return session, terminals, tx, err
    return session, terminals, tx, None


@pytest.mark.asyncio
@pytest.mark.parametrize("case", sorted(_REMOTE_CASES))
async def test_a_remote_pane_cancelled_during_its_spawn_is_killed(
    monkeypatch: pytest.MonkeyPatch, case: str,
) -> None:
    session, terminals, tx, err = await _remote_create(monkeypatch, case, cancel_during_spawn=True)
    assert isinstance(err, ws_handlers._TerminalCreateCancelled)
    assert terminals.killed == [("t-1", True)]
    assert tx["term_id"] == "" and tx["committed"] is False
    assert "t-1" not in app_mod._PTY_OWNERS
    assert session.sent == []


@pytest.mark.asyncio
@pytest.mark.parametrize("case", sorted(_REMOTE_CASES))
async def test_a_remote_pane_not_cancelled_is_claimed_after_its_spawn(
    monkeypatch: pytest.MonkeyPatch, case: str,
) -> None:
    session, terminals, tx, err = await _remote_create(monkeypatch, case, cancel_during_spawn=False)
    assert err is None
    assert terminals.killed == []
    assert tx["term_id"] == "t-1" and tx["committed"] is True
    assert app_mod._PTY_OWNERS["t-1"] is session
    assert session.sent[-1]["payload"]["terminal_session_id"] == "t-1"
