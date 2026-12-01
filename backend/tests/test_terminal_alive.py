from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import app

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

    def force_redraw(self, session_id: str, *_args: Any) -> None:
        self.redraws.append(session_id)


def make_session(sessions: dict[str, bool]) -> app.Session:
    session = app.Session(RecordingSocket())  # type: ignore[arg-type]
    session.terminals = FakeTerminals(sessions)  # type: ignore[assignment]
    return session


@pytest.fixture(autouse=True)
def clean_owners() -> None:
    app._PTY_OWNERS.clear()
    yield
    app._PTY_OWNERS.clear()


async def alive(session: app.Session, payload: Any) -> dict[str, Any]:
    await app.handle_message(session, {"id": "a1", "type": "terminal.alive", "payload": payload})
    return session.websocket.sent[-1]  # type: ignore[attr-defined,no-any-return]


@pytest.mark.asyncio
async def test_reports_only_running_ptys() -> None:
    session = make_session({"live": False, "closed": True})
    reply = await alive(session, {"terminal_session_ids": ["live", "closed", "unknown"]})
    assert reply["payload"] == {"alive": ["live"]}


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
