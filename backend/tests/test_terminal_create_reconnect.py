"""A terminal.create asked for again on a new connection.

The window re-sends a create under the same generation when its connection drops
while the answer is out. The backend may have started the CLI by then, so the
second request must end with one CLI, never two.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

# Real POSIX PTY behaviour: the module is skipped where these do not exist.
pytest.importorskip("fcntl")

from agent_team_backend import app, ws_handlers

from tests.test_terminal_create_cancellation import (  # noqa: F401 - the fixture is autouse
    AckGatedSocket,
    FakeTerminals,
    RecordingSocket,
    cancel_message,
    create_message,
    terminal_create_stubs,
)


class SharedTerminals(FakeTerminals):
    """The one terminal service every connection uses."""

    def __init__(self) -> None:
        super().__init__()
        self.redrawn: list[str] = []
        self.reaped = True
        self.most_alive = 0
        self.kill_gate: asyncio.Event | None = None  # a CLI that takes a while to go

    async def kill(self, session_id: str, force: bool = False) -> None:
        if self.kill_gate is not None:
            await self.kill_gate.wait()
        await super().kill(session_id, force)

    def create(self, **kwargs: Any) -> SimpleNamespace:
        term = super().create(**kwargs)
        self.most_alive = max(self.most_alive, len(self._sessions))
        return term

    def get(self, session_id: str) -> SimpleNamespace | None:
        return self._sessions.get(session_id)

    async def wait_until_reaped(self, session_id: str, timeout: float | None = None) -> bool:
        return self.reaped

    def force_redraw(self, session_id: str, cols: int, rows: int) -> None:
        self.redrawn.append(session_id)


@pytest.fixture(autouse=True)
def _no_creates_on_record() -> Any:
    ws_handlers._CREATES.clear()
    yield
    ws_handlers._CREATES.clear()


def _connection(terminals: SharedTerminals, socket: RecordingSocket | None = None) -> app.Session:
    session = app.Session(socket or RecordingSocket())  # type: ignore[arg-type]
    session.terminals = terminals  # type: ignore[assignment]
    return session


def _answer(session: app.Session) -> dict[str, Any]:
    return [m for m in session.websocket.sent if m.get("id") == "create-request"][-1]  # type: ignore[attr-defined]


async def _started_unseen(terminals: SharedTerminals, **message: Any) -> app.Session:
    """The backend started the CLI and sent the answer; the window never got it."""
    session = _connection(terminals)
    await app.handle_message(session, create_message(**message))
    assert len(terminals.created) == 1
    app._PTY_OWNERS.clear()  # its connection went away
    return session


async def _in_flight(terminals: SharedTerminals) -> tuple[app.Session, AckGatedSocket, asyncio.Task[None]]:
    """A create whose CLI is up and whose answer is still on its way out."""
    socket = AckGatedSocket()
    session = _connection(terminals, socket)
    task = asyncio.create_task(app.handle_message(session, create_message()))
    await asyncio.wait_for(socket.parked.wait(), timeout=2)
    return session, socket, task


@pytest.mark.asyncio
async def test_a_cli_already_started_is_handed_over_not_started_again() -> None:
    terminals = SharedTerminals()
    await _started_unseen(terminals)

    back = _connection(terminals)
    await app.handle_message(back, create_message())

    assert len(terminals.created) == 1
    assert terminals.killed == []
    assert _answer(back)["payload"]["terminal_session_id"] == "term-1"
    assert app._PTY_OWNERS["term-1"] is back
    assert terminals.redrawn == ["term-1"]


@pytest.mark.asyncio
async def test_a_create_still_running_is_put_down_before_the_next_starts() -> None:
    terminals = SharedTerminals()
    _old, socket, old_create = await _in_flight(terminals)

    back = _connection(terminals)
    again = asyncio.create_task(app.handle_message(back, create_message()))
    await asyncio.sleep(0.05)
    assert len(terminals.created) == 1  # it waits for the first to end

    socket.gate.set()
    await asyncio.wait_for(asyncio.gather(old_create, again), timeout=2)

    assert terminals.killed == [("term-1", True)]
    assert terminals.most_alive == 1
    assert _answer(back)["payload"]["terminal_session_id"] == "term-2"
    assert app._PTY_OWNERS == {"term-2": back}


def _hold_db_step(monkeypatch: pytest.MonkeyPatch, name: str) -> asyncio.Event:
    """The first time the create gets to this database step, it stays there."""
    real, reached = ws_handlers.run_in_db_thread, asyncio.Event()

    async def held(fn: Any, *args: Any, **kwargs: Any) -> Any:
        if getattr(fn, "__name__", "") == name and not reached.is_set():
            reached.set()
            await asyncio.Event().wait()
        return await real(fn, *args, **kwargs)

    monkeypatch.setattr(ws_handlers, "run_in_db_thread", held)
    return reached


@pytest.mark.asyncio
async def test_a_connection_dropped_right_after_the_spawn_leaves_no_second_cli(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reached = _hold_db_step(monkeypatch, "started")
    terminals = SharedTerminals()
    old_create = asyncio.create_task(app.handle_message(_connection(terminals), create_message()))
    await asyncio.wait_for(reached.wait(), timeout=2)
    assert len(terminals.created) == 1
    old_create.cancel()  # what the end of its connection does

    back = _connection(terminals)
    await asyncio.wait_for(app.handle_message(back, create_message()), timeout=2)
    await asyncio.gather(old_create, return_exceptions=True)

    assert terminals.killed == [("term-1", True)]
    assert terminals.most_alive == 1
    assert app._PTY_OWNERS == {"term-2": back}


@pytest.mark.asyncio
@pytest.mark.parametrize("back_first", [True, False])
async def test_a_connection_dropped_after_the_answer_leaves_the_cli_running(
    monkeypatch: pytest.MonkeyPatch, back_first: bool
) -> None:
    """Only the bookkeeping after the answer was still under way."""
    reached = _hold_db_step(monkeypatch, "_record_dock_spawn")
    terminals = SharedTerminals()
    old = _connection(terminals)
    old_create = asyncio.create_task(app.handle_message(old, create_message()))
    await asyncio.wait_for(reached.wait(), timeout=2)
    assert _answer(old)["payload"]["terminal_session_id"] == "term-1"

    back = _connection(terminals)
    if back_first:
        await app.handle_message(back, create_message())
    for tid in [t for t, owner in app._PTY_OWNERS.items() if owner is old]:
        del app._PTY_OWNERS[tid]  # what the end of its connection does, then:
    old_create.cancel()
    await asyncio.gather(old_create, return_exceptions=True)
    if not back_first:
        await app.handle_message(back, create_message())

    assert terminals.killed == []
    assert len(terminals.created) == 1
    assert _answer(back)["payload"]["terminal_session_id"] == "term-1"
    assert app._PTY_OWNERS == {"term-1": back}


@pytest.mark.asyncio
async def test_a_failed_bookkeeping_write_leaves_the_cli_running(monkeypatch: pytest.MonkeyPatch) -> None:
    def refused(*_args: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(ws_handlers, "_record_dock_spawn", refused)
    terminals = SharedTerminals()
    session = _connection(terminals)
    await asyncio.gather(app.handle_message(session, create_message()), return_exceptions=True)

    assert terminals.killed == []
    assert app._PTY_OWNERS == {"term-1": session}
    answers = [m for m in session.websocket.sent if m.get("id") == "create-request"]  # type: ignore[attr-defined]
    assert answers[0]["payload"]["terminal_session_id"] == "term-1"

    await app.handle_message(session, create_message())  # asked again: the same CLI
    assert len(terminals.created) == 1


@pytest.mark.asyncio
async def test_a_cli_no_window_comes_back_for_ends_with_the_hourly_sweep(monkeypatch: pytest.MonkeyPatch) -> None:
    reached = _hold_db_step(monkeypatch, "_record_dock_spawn")
    terminals = SharedTerminals()
    terminals.list_session_ids = lambda: list(terminals._sessions)  # type: ignore[attr-defined]
    monkeypatch.setattr(app, "_TERMINALS", terminals)
    monkeypatch.setattr(app, "_OWNERLESS_SINCE", {})
    old_create = asyncio.create_task(app.handle_message(_connection(terminals), create_message()))
    await asyncio.wait_for(reached.wait(), timeout=2)
    app._PTY_OWNERS.clear()  # what the end of its connection does, then:
    old_create.cancel()
    await asyncio.gather(old_create, return_exceptions=True)

    assert await app._sweep_ownerless_ptys_once(now=1000.0) == []
    assert await app._sweep_ownerless_ptys_once(now=1000.0 + app._OWNERLESS_GRACE_SEC - 1) == []
    assert await app._sweep_ownerless_ptys_once(now=1000.0 + app._OWNERLESS_GRACE_SEC) == ["term-1"]


@pytest.mark.asyncio
async def test_a_cli_being_put_down_is_not_handed_over() -> None:
    terminals = SharedTerminals()
    terminals.kill_gate = asyncio.Event()
    old = await _started_unseen(terminals)
    transaction = ws_handlers._CREATES[("pane-1", "gen-1")][1]
    putting_down = asyncio.create_task(ws_handlers._rollback_terminal_create(old, transaction))
    await asyncio.sleep(0.02)  # it is waiting for the CLI to go

    back = _connection(terminals)
    again = asyncio.create_task(app.handle_message(back, create_message()))
    await asyncio.sleep(0.02)
    assert len(terminals.created) == 1
    terminals.kill_gate.set()
    await asyncio.wait_for(asyncio.gather(putting_down, again), timeout=2)

    assert _answer(back)["payload"]["terminal_session_id"] == "term-2"
    assert terminals.most_alive == 1
    assert app._PTY_OWNERS == {"term-2": back}


@pytest.mark.asyncio
async def test_a_create_that_cannot_be_put_down_is_not_started_over(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ws_handlers, "_CREATE_TAKEOVER_S", 0.05)
    terminals = SharedTerminals()
    _old, socket, old_create = await _in_flight(terminals)

    back = _connection(terminals)
    for _ in range(2):  # the window tries again on the same connection
        await app.handle_message(back, create_message())
        assert _answer(back)["error"]["code"] == "CREATE_REAP_TIMEOUT"
        assert len(terminals.created) == 1

    socket.gate.set()
    await asyncio.wait_for(old_create, timeout=2)
    await app.handle_message(back, create_message())
    assert _answer(back)["payload"]["terminal_session_id"] == "term-2"
    assert terminals.most_alive == 1


@pytest.mark.asyncio
async def test_a_third_connection_does_not_start_beside_the_second() -> None:
    terminals = SharedTerminals()
    _old, socket, old_create = await _in_flight(terminals)
    second, third = _connection(terminals), _connection(terminals)

    creates = [asyncio.create_task(app.handle_message(second, create_message()))]
    await asyncio.sleep(0.02)
    creates.append(asyncio.create_task(app.handle_message(third, create_message())))
    await asyncio.sleep(0.02)
    socket.gate.set()
    await asyncio.wait_for(asyncio.gather(old_create, *creates), timeout=2)

    assert terminals.most_alive == 1
    assert _answer(second)["error"]["code"] == "CREATE_CANCELLED"
    assert app._PTY_OWNERS == {_answer(third)["payload"]["terminal_session_id"]: third}


@pytest.mark.asyncio
async def test_the_old_connection_ending_late_leaves_the_new_owner_alone() -> None:
    terminals = SharedTerminals()
    old = await _started_unseen(terminals)
    app._PTY_OWNERS["term-1"] = old  # not noticed as gone yet

    back = _connection(terminals)
    await app.handle_message(back, create_message())
    await app.handle_message(old, cancel_message())

    assert app._PTY_OWNERS["term-1"] is back
    assert terminals.killed == []


@pytest.mark.asyncio
async def test_a_started_cli_that_has_exited_is_started_again() -> None:
    terminals = SharedTerminals()
    await _started_unseen(terminals)
    terminals._sessions.pop("term-1")

    back = _connection(terminals)
    await app.handle_message(back, create_message())

    assert _answer(back)["payload"]["terminal_session_id"] == "term-2"


@pytest.mark.asyncio
async def test_giving_up_after_a_reconnect_names_the_cli_to_put_down() -> None:
    terminals = SharedTerminals()
    await _started_unseen(terminals)

    back = _connection(terminals)
    await app.handle_message(back, cancel_message())

    assert back.websocket.sent[-1]["payload"]["terminal_session_id"] == "term-1"  # type: ignore[attr-defined]
    assert app._PTY_OWNERS["term-1"] is back  # the window's kill is accepted


@pytest.mark.asyncio
async def test_giving_up_after_a_reconnect_puts_down_a_create_still_running() -> None:
    terminals = SharedTerminals()
    _old, socket, old_create = await _in_flight(terminals)

    back = _connection(terminals)
    await app.handle_message(back, cancel_message())
    socket.gate.set()
    await asyncio.wait_for(old_create, timeout=2)

    assert back.websocket.sent[-1]["payload"]["cancelled"] is True  # type: ignore[attr-defined]
    assert terminals.killed == [("term-1", True)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("pane_id", "generation"),
    [
        pytest.param("pane-1", "gen-2", id="account switch restarting the pane in place"),
        pytest.param("pane-2", "gen-2", id="rebuild under a new pane id"),
        pytest.param("pane-2", "gen-1", id="another pane"),
    ],
)
async def test_another_start_never_gets_the_earlier_cli(pane_id: str, generation: str) -> None:
    terminals = SharedTerminals()
    await _started_unseen(terminals)

    back = _connection(terminals)
    await app.handle_message(back, create_message(pane_id=pane_id, generation=generation))

    assert _answer(back)["payload"]["terminal_session_id"] == "term-2"
    assert terminals.redrawn == []


@pytest.mark.asyncio
async def test_reopening_a_conversation_starts_its_own_cli() -> None:
    terminals = SharedTerminals()
    await _started_unseen(terminals)

    message = create_message(pane_id="pane-2", generation="gen-2")
    message["payload"]["command"] = "claude --resume 11111111-2222-3333-4444-555555555555"
    back = _connection(terminals)
    await app.handle_message(back, message)

    assert _answer(back)["payload"]["terminal_session_id"] == "term-2"
    assert "--resume" in str(terminals.created[1].command)
