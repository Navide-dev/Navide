"""The windows' agent_widgets.* messages."""

from __future__ import annotations

import pytest

from agent_team_backend import agent_widgets_ws, ws_handlers
from agent_team_backend.agent_widgets import service
from agent_team_backend.agent_widgets.relay import set_relay


class _Session:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send_json(self, frame: dict) -> None:
        self.sent.append(frame)


def _widget(widget_id: str) -> dict:
    return {"v": 1, "id": widget_id, "title": "Build",
            "layouts": {"small": {"type": "text", "bind": "$.name", "style": "headline"}},
            "data": {"name": "Navide"}}


@pytest.fixture(autouse=True)
def _clean():
    set_relay(None)
    service._reset_for_test()
    yield
    service._reset_for_test()
    set_relay(None)


async def _summary() -> dict:
    session = _Session()
    await ws_handlers.lookup("agent_widgets.summary")(session, "m1", "agent_widgets.summary", {})
    (frame,) = session.sent
    assert frame["id"] == "m1" and frame["type"] == "agent_widgets.summary.result"
    return frame["payload"]


def test_the_summary_is_registered() -> None:
    assert ws_handlers.lookup("agent_widgets.summary") is agent_widgets_ws.ws_summary


async def test_the_summary_counts_live_widgets_only() -> None:
    assert await _summary() == {"ok": True, "enabled": True, "count": 0, "recoveryPending": False}
    await service.publish(_widget("one"), "")
    await service.publish(_widget("two"), "")
    await service.remove("one", "")
    assert await _summary() == {"ok": True, "enabled": True, "count": 1, "recoveryPending": False}


async def test_the_summary_reports_the_switch_off(monkeypatch: pytest.MonkeyPatch) -> None:
    await service.publish(_widget("one"), "")

    async def off() -> bool:
        return False

    monkeypatch.setattr(service, "publishing_enabled", off)
    assert await _summary() == {"ok": True, "enabled": False, "count": 1, "recoveryPending": False}
