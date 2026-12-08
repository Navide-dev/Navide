"""task_routing.resolve: a main window asks which pick a step's pane opens on."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from agent_team_backend import app, cli_routing, task_routing_ws, ws_handlers


class _Session:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, msg: dict[str, Any]) -> None:
        self.sent.append(msg)


def _call(payload: dict[str, Any]) -> dict[str, Any]:
    session = _Session()
    asyncio.run(task_routing_ws.task_routing_resolve(session, "m1", "task_routing.resolve", payload))
    return session.sent[0]


def test_registered() -> None:
    assert ws_handlers._REGISTRY["task_routing.resolve"] is task_routing_ws.task_routing_resolve


def test_answers_the_resolution_for_the_workspace(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []

    async def fake(category: str, workspace: str, command: Any) -> dict[str, Any]:
        seen.append((category, workspace, command))
        return {"ok": False, "error_code": "no-usable-pick", "skipped": []}

    monkeypatch.setattr(app, "is_main_window", lambda _s: True)
    monkeypatch.setattr(cli_routing, "resolve_for_workspace", fake)
    msg = _call({"workspace_path": "/ws", "category": "Images", "model": "m"})
    assert msg["ok"] is True
    assert msg["payload"]["error_code"] == "no-usable-pick"
    assert seen == [("Images", "/ws", {"agent": None, "model": "m", "effort": None, "account": None})]


def test_refused_outside_a_main_window(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app, "is_main_window", lambda _s: False)
    assert _call({"workspace_path": "/ws", "category": "Images"})["ok"] is False


def test_bad_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app, "is_main_window", lambda _s: True)
    assert _call({"workspace_path": "/ws", "category": 3})["error"]["code"] == "BAD_REQUEST"
