from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app

# A reloaded window decides which placeholders still have a CLI behind them by
# asking here first. Unlike terminal.reattach it is a read: nothing is claimed,
# nothing is redrawn, so a PTY the window then leaves alone keeps its owner.


class RecordingSocket:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)


class FakeTerminals:
    def __init__(self, sessions: dict[str, bool]) -> None:
        self._sessions = {i: SimpleNamespace(id=i, closed=closed) for i, closed in sessions.items()}
        self.redraws: list[str] = []

    def add(self, tid: str, **fields: Any) -> None:
        base = {
            "id": tid, "closed": False, "pane_id": "", "agent_key": "claude",
            "command": ["claude"], "cwd": "/ws", "metadata": {"workspace_path": "/ws"},
        }
        base.update(fields)
        self._sessions[tid] = SimpleNamespace(**base)

    def force_redraw(self, session_id: str, *_args: Any) -> None:
        self.redraws.append(session_id)


def make_session(sessions: dict[str, bool]) -> app.Session:
    session = app.Session(RecordingSocket())  # type: ignore[arg-type]
    session.terminals = FakeTerminals(sessions)  # type: ignore[assignment]
    return session


@pytest.fixture(autouse=True)
def clean_owners() -> None:
    app._PTY_OWNERS.clear()
    agent_messaging._reset_for_test()
    yield
    app._PTY_OWNERS.clear()
    agent_messaging._reset_for_test()


async def alive(session: app.Session, payload: Any) -> dict[str, Any]:
    await app.handle_message(session, {"id": "a1", "type": "terminal.alive", "payload": payload})
    return session.websocket.sent[-1]  # type: ignore[attr-defined,no-any-return]


@pytest.mark.asyncio
async def test_reports_only_running_ptys() -> None:
    session = make_session({"live": False, "closed": True})
    reply = await alive(session, {"terminal_session_ids": ["live", "closed", "unknown"]})
    assert reply["payload"] == {"alive": ["live"], "panes": {}}


@pytest.mark.asyncio
async def test_claims_and_redraws_nothing() -> None:
    session = make_session({"live": False})
    await alive(session, {"terminal_session_ids": ["live"]})
    assert app._PTY_OWNERS == {}
    assert session.terminals.redraws == []  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_refuses_a_malformed_request() -> None:
    session = make_session({})
    reply = await alive(session, {"terminal_session_ids": "live"})
    assert reply.get("error", {}).get("code") == "BAD_REQUEST"


# A reload's placeholders name the pane and conversation, not always the PTY:
# the window may hold no `terminal-pty:` key for it (the PTY outlived the key
# it was stored under, or a pane host owns the process). The backend knows
# which of its live terminals is that pane's, so it answers per pane.

async def find(session: app.Session, panes: list[dict[str, str]]) -> dict[str, str]:
    reply = await alive(session, {"workspace_path": "/ws", "panes": panes})
    return reply["payload"]["panes"]  # type: ignore[no-any-return]


@pytest.mark.asyncio
async def test_finds_a_pane_by_its_launch_session_id_without_a_hint() -> None:
    session = make_session({})
    session.terminals.add("t2", pane_id="p2-orig", metadata={"workspace_path": "/ws", "explicit_session_id": "S2"})  # type: ignore[attr-defined]
    assert await find(session, [{"pane_id": "p2", "session_id": "S2", "agent_key": "claude"}]) == {"p2": "t2"}


@pytest.mark.asyncio
async def test_finds_a_pane_whose_id_the_alias_table_carries_forward() -> None:
    # The PTY was created under the first id; a reload rebuilt the pane as p3.
    agent_messaging.register("p3", "m3", "/ws")
    agent_messaging.add_aliases("p3", ["p3-orig"], "/ws")
    session = make_session({})
    session.terminals.add("t3", pane_id="p3-orig")  # type: ignore[attr-defined]
    assert await find(session, [{"pane_id": "p3", "session_id": "S3", "agent_key": "claude"}]) == {"p3": "t3"}


@pytest.mark.asyncio
async def test_a_live_hint_wins_and_a_dead_one_is_ignored() -> None:
    session = make_session({"dead": True})
    session.terminals.add("t1", pane_id="p1", metadata={"workspace_path": "/ws", "explicit_session_id": "S1"})  # type: ignore[attr-defined]
    found = await find(session, [
        {"pane_id": "p1", "session_id": "S1", "agent_key": "claude", "pty_id": "dead"},
    ])
    assert found == {"p1": "t1"}


@pytest.mark.asyncio
async def test_never_names_a_pty_for_a_true_placeholder() -> None:
    session = make_session({})
    session.terminals.add("other", pane_id="px", metadata={"workspace_path": "/ws", "explicit_session_id": "SX"})  # type: ignore[attr-defined]
    assert await find(session, [{"pane_id": "p2", "session_id": "S2", "agent_key": "claude"}]) == {}


@pytest.mark.asyncio
async def test_skips_another_workspace_another_agent_and_another_window() -> None:
    session = make_session({})
    other_window = make_session({})
    session.terminals.add("ws2", pane_id="p1", metadata={"workspace_path": "/elsewhere", "explicit_session_id": "S1"})  # type: ignore[attr-defined]
    session.terminals.add("codex", pane_id="p1", agent_key="codex", metadata={"workspace_path": "/ws", "explicit_session_id": "S1"})  # type: ignore[attr-defined]
    session.terminals.add("held", pane_id="p1", metadata={"workspace_path": "/ws", "explicit_session_id": "S1"})  # type: ignore[attr-defined]
    app._PTY_OWNERS["held"] = other_window
    assert await find(session, [{"pane_id": "p1", "session_id": "S1", "agent_key": "claude"}]) == {}


@pytest.mark.asyncio
async def test_two_candidate_ptys_for_one_pane_name_neither() -> None:
    session = make_session({})
    for tid in ("a", "b"):
        session.terminals.add(tid, pane_id="p1", metadata={"workspace_path": "/ws", "explicit_session_id": "S1"})  # type: ignore[attr-defined]
    assert await find(session, [{"pane_id": "p1", "session_id": "S1", "agent_key": "claude"}]) == {}
