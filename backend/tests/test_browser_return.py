"""A browser page going back by itself: only the Host may report it, only a
waiting agent is woken, and a message from the user reaches the Host."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app, browser_return, change_gate_ws, channels, user_commands
from agent_team_backend.mcp_server import server as mcp


class _Session:
    def __init__(self, host: bool) -> None:
        self.host_authenticated = host
        self.sent: list[dict] = []

    async def send_json(self, frame: dict) -> None:
        self.sent.append(frame)


@pytest.fixture
def sent(monkeypatch) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []

    async def cli_send(to: str, text: str, ctx: Any, pane_id: str = "") -> dict[str, Any]:
        out.append((pane_id, text))
        return {"ok": True}

    monkeypatch.setattr(mcp, "cli_send", cli_send)
    return out


def _pane(monkeypatch, **over: Any) -> None:
    pane = SimpleNamespace(**{"pane_id": "p1", "offline": False, "busy": False, **over})
    monkeypatch.setattr(agent_messaging, "current", lambda pane_id: pane if pane_id == "p1" else None)


async def _report(host: bool, pane_id: Any) -> dict:
    session = _Session(host)
    await change_gate_ws.HANDLERS[browser_return.RETURNED](session, "m1", browser_return.RETURNED, {"pane_id": pane_id})
    return session.sent[0]


async def test_a_waiting_agent_is_told_in_fixed_words(monkeypatch, sent) -> None:
    _pane(monkeypatch)
    assert (await _report(True, "p1"))["payload"] == {"ok": True, "told": True}
    assert sent == [("p1", browser_return.NOTICE)]


@pytest.mark.parametrize("over", [{"busy": True}, {"offline": True}])
async def test_a_working_or_unreachable_agent_is_not(monkeypatch, sent, over: dict) -> None:
    _pane(monkeypatch, **over)
    assert (await _report(True, "p1"))["payload"]["told"] is False
    assert sent == []


@pytest.mark.parametrize("pane_id", ["gone", "", None])
async def test_an_unknown_pane_is_nobody(monkeypatch, sent, pane_id: Any) -> None:
    _pane(monkeypatch)
    assert (await _report(True, pane_id))["payload"]["told"] is False
    assert sent == []


async def test_only_the_host_may_report(monkeypatch, sent) -> None:
    _pane(monkeypatch)
    assert (await _report(False, "p1"))["ok"] is False
    assert sent == []


async def test_a_message_from_the_user_reaches_the_host_and_never_fails(monkeypatch) -> None:
    events: list[dict] = []

    async def unicast(event: dict) -> bool:
        events.append(event)
        return True

    monkeypatch.setattr(app, "unicast_host", unicast)
    await browser_return.user_messaged("p1")
    assert [(e["type"], e["payload"]) for e in events] == [(browser_return.USER_MESSAGE_EVENT, {"pane_id": "p1"})]

    async def broken(event: dict) -> bool:
        raise RuntimeError("no socket")

    monkeypatch.setattr(app, "unicast_host", broken)
    await browser_return.user_messaged("p1")


async def test_the_users_own_chat_message_gives_the_page_back_and_no_other_does(monkeypatch) -> None:
    told: list[str] = []
    delivered: list[str] = []

    async def user_messaged(pane_id: str) -> None:
        told.append(pane_id)

    async def dispatch(entry: Any, text: str, **_: Any) -> str:
        delivered.append(text)
        return "k1"

    agent_messaging._reset_for_test()
    user_commands._reset_for_test()
    monkeypatch.setattr(browser_return, "user_messaged", user_messaged)
    monkeypatch.setattr(mcp, "_dispatch_delivery", dispatch)
    try:
        agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
        deliver = channels.default_seams().deliver
        await deliver("p1", "from someone in a group", "telegram:bob")
        assert told == []
        await deliver("p1", "go on", "telegram:alice", user_chat={"channel": "telegram", "chat_id": "7", "text": "go on"})
        assert told == ["p1"]
        assert delivered == ["from someone in a group", "go on"]
    finally:
        agent_messaging._reset_for_test()
        user_commands._reset_for_test()
