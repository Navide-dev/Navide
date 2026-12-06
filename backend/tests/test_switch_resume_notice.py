"""A pane the usage limit stopped came back on another account: its opener is told.

12-06: a commander waited two hours on a pane that a switch had already moved
onto a working account, because nothing told it the pane was back.
"""

from __future__ import annotations

from typing import Any

import pytest

from agent_team_backend import agent_messaging, switch_resume_notice
from agent_team_backend.mcp_server import server as mcp


@pytest.fixture()
def sent(monkeypatch) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []

    async def fake_send(caller: Any, to: str, text: str, *, pane_id: str = "", **_kw: Any) -> dict[str, Any]:
        assert caller.kind == "host"
        out.append((pane_id, text))
        return {"ok": True}

    monkeypatch.setattr(mcp, "_send", fake_send)
    agent_messaging._reset_for_test()
    yield out
    agent_messaging._reset_for_test()


@pytest.mark.asyncio
async def test_the_opener_of_a_resumed_pane_is_told(sent) -> None:
    agent_messaging.register("cmd", "commander", "/ws", agent_key="claude")
    agent_messaging.register("p-new", "release-prep", "/ws", agent_key="claude", opened_by="cmd")
    told = await switch_resume_notice.notify_opener(
        pane_id="p-new", previous_pane_id="p-old", pane_name="release-prep", account="Account 10",
    )
    assert told == "cmd"
    assert len(sent) == 1 and sent[0][0] == "cmd"
    assert "release-prep" in sent[0][1] and "Account 10" in sent[0][1]


@pytest.mark.asyncio
async def test_a_pane_nobody_opened_tells_nobody(sent) -> None:
    agent_messaging.register("p-new", "solo", "/ws", agent_key="claude")
    told = await switch_resume_notice.notify_opener(
        pane_id="p-new", previous_pane_id="", pane_name="solo", account="Account 10",
    )
    assert told == "" and sent == []


@pytest.mark.asyncio
async def test_an_opener_that_is_gone_is_not_told(sent) -> None:
    agent_messaging.register("p-new", "worker", "/ws", agent_key="claude", opened_by="closed-cmd")
    told = await switch_resume_notice.notify_opener(
        pane_id="p-new", previous_pane_id="", pane_name="worker", account="Account 10",
    )
    assert told == "" and sent == []


def test_an_email_never_reaches_the_conversation() -> None:
    assert switch_resume_notice.prompt_safe_account("a@b.example", "071de940abc") == "Account 071de940"
    assert switch_resume_notice.prompt_safe_account("", "__default__") == "Default"
    assert switch_resume_notice.prompt_safe_account("Account 10", "x") == "Account 10"
