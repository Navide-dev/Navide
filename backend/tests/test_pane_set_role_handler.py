"""pane.set_role RPC handler — set or clear the role of an already-open pane.

The pane header's role picker persists the pick through this handler so a
restore re-injects the role the user chose after spawn. A miss must be told
apart from a write that landed.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import app
from agent_team_backend.projects import ProjectStore


class FakeWebSocket:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)


def _session() -> "app.Session":
    return app.Session(FakeWebSocket())  # type: ignore[arg-type]


def _reply(session: "app.Session") -> dict[str, Any]:
    return session.websocket.sent[0]  # type: ignore[attr-defined]


async def _spawn(ws: str, pane_id: str, role: str = "") -> None:
    await app.handle_message(_session(), {
        "id": "m0",
        "type": "manual_pane.spawn",
        "payload": {"workspace_path": ws, "pane_id": pane_id, "agent": "claude",
                    "command": "claude", "role": role},
    })


async def _set_role(session: "app.Session", ws: str, pane_id: str, role: str) -> None:
    await app.handle_message(session, {
        "id": "m1",
        "type": "pane.set_role",
        "payload": {"workspace_path": ws, "pane_id": pane_id, "role": role},
    })


@pytest.mark.asyncio
async def test_unknown_pane_is_answered_with_an_error(tmp_path: Path) -> None:
    session = _session()
    await _set_role(session, str(tmp_path), "nope", "reviewer")

    reply = _reply(session)
    assert reply["ok"] is False
    assert reply["error"]["code"] == "PANE_NOT_FOUND"


@pytest.mark.asyncio
async def test_known_pane_gets_the_role_written(tmp_path: Path) -> None:
    ws = str(tmp_path)
    await _spawn(ws, "P1")
    session = _session()
    await _set_role(session, ws, "P1", "reviewer")

    reply = _reply(session)
    assert reply["ok"] is True
    panes = reply["payload"]["project"]["panes"]
    assert [(p["pane_id"], p["role"]) for p in panes] == [("P1", "reviewer")]


@pytest.mark.asyncio
async def test_empty_role_clears_it(tmp_path: Path) -> None:
    ws = str(tmp_path)
    await _spawn(ws, "P1", role="reviewer")
    session = _session()
    await _set_role(session, ws, "P1", "")

    reply = _reply(session)
    assert reply["ok"] is True
    assert [p["role"] for p in reply["payload"]["project"]["panes"]] == [""]


def test_store_set_pane_role_hit_and_miss(tmp_path: Path) -> None:
    store = ProjectStore()
    ws = str(tmp_path / "ws")
    Path(ws).mkdir()
    store.record_manual_pane_spawn(ws, pane_id="mp-1", agent="claude", command="claude")

    assert store.set_pane_role(ws, pane_id="nope", role="reviewer") is None
    assert store.set_pane_role(ws, pane_id="mp-1", role="reviewer") is not None
    pane = next(p for p in store.peek(ws).panes if p.pane_id == "mp-1")
    assert pane.role == "reviewer"
