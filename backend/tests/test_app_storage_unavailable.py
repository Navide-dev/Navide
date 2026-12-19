"""A transient storage fault (disk full, sqlite I/O error) answers with a
retryable code instead of INTERNAL_ERROR, so a pane spawn that hit it can try
again once the disk recovers rather than staying in error for good."""

from __future__ import annotations

import sqlite3
from typing import Any

import pytest

from agent_team_backend import app, ws_handlers


class FakeWebSocket:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)


def _session() -> app.Session:
    return app.Session(FakeWebSocket())  # type: ignore[arg-type]


def _raising(err: BaseException):
    async def handler(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
        raise err
    return handler


async def _send(monkeypatch: pytest.MonkeyPatch, err: BaseException) -> dict[str, Any]:
    monkeypatch.setattr(ws_handlers, "lookup", lambda _t: _raising(err))
    session = _session()
    await app.handle_message(session, {"id": "m1", "type": "terminal.create", "payload": {}})
    return session.websocket.sent[0]  # type: ignore[attr-defined]


@pytest.mark.asyncio
@pytest.mark.parametrize("message", ["disk I/O error", "database or disk is full"])
async def test_sqlite_storage_fault_is_retryable(
    monkeypatch: pytest.MonkeyPatch, message: str
) -> None:
    frame = await _send(monkeypatch, sqlite3.OperationalError(message))
    assert frame["ok"] is False
    assert frame["error"]["code"] == "STORAGE_UNAVAILABLE"
    assert frame["error"]["details"] == {"retryable": True}


@pytest.mark.asyncio
async def test_other_sqlite_errors_stay_internal(monkeypatch: pytest.MonkeyPatch) -> None:
    frame = await _send(monkeypatch, sqlite3.OperationalError("no such table: kv"))
    assert frame["error"]["code"] == "INTERNAL_ERROR"
