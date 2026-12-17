"""Who may make or end a share link from an agent (0.2.58, fix/share-permissions-0258).

share_create goes through the change gate: with the user's instruction it
runs at once, without one the user is asked on a card first, and the agent
gets the link once they agree.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app, change_gate, change_gate_text, user_commands
from agent_team_backend.mcp_server import change_tools
from agent_team_backend.mcp_server import server as mcp

from .test_share_links import _plan
from .test_share_mcp_tools import connected, home, ring  # noqa: F401 - fixtures

PANE = "p-1"


@pytest.fixture
def gate(home: Path, monkeypatch: pytest.MonkeyPatch):
    change_gate._reset_for_test()
    user_commands._reset_for_test()
    agent_messaging._reset_for_test()
    agent_messaging.register(PANE, "release", str(home / "work"), agent_key="claude")
    seen: dict[str, list[Any]] = {"announced": [], "broadcast": []}

    async def announce(req: dict) -> None:
        seen["announced"].append(req)

    async def broadcast(event: dict) -> None:
        seen["broadcast"].append(event)

    monkeypatch.setattr(change_gate, "announce_request", announce)
    monkeypatch.setattr(app, "broadcast", broadcast)
    monkeypatch.setattr(mcp, "_resolve_caller", lambda ctx: mcp._Caller(kind="pane", pane_id=PANE))
    yield seen
    change_gate._reset_for_test()
    user_commands._reset_for_test()
    agent_messaging._reset_for_test()


def _receipt() -> str:
    return user_commands.issue(PANE, "local", "share the roadmap")


def _made(fake: Any) -> list[str]:
    return [verb for verb, _ in fake.calls if verb in ("create", "commit")]


# ── 1. share_create asks the user unless they asked for it ─────────────────


async def test_create_without_an_instruction_asks_and_makes_nothing(ring, home, connected, gate) -> None:
    path = _plan(home, "<p/>")
    out = await mcp.share_create(path=str(path), ctx=None)

    assert out["ok"] is True and out["status"] == "pending_confirmation" and out["request_id"]
    assert "url" not in out and _made(connected) == [] and gate["broadcast"] == []
    [card] = gate["announced"]
    assert card["kind"] == "share.create" and card["requester"]["pane_name"] == "release"
    [item] = card["items"]
    assert item["label"] == "Secret Roadmap"
    assert item["detail"]["location"] == str(path.resolve())
    assert item["detail"]["share_days"] == 7 and item["detail"]["share_no_login"] is True


async def test_the_card_names_the_pane_the_document_its_path_the_days_and_the_sign_in(
        ring, home, connected, gate) -> None:
    path = _plan(home, "<p/>")
    await mcp.share_create(path=str(path), ctx=None, ttl_days=3, require_login=True)
    [card] = gate["announced"]
    text = change_gate_text.card_text(card, "zh-TW").split("\n")
    assert text[0] == "release 想用分享連結公開文件，要執行嗎？"
    assert "• Secret Roadmap" in text
    assert f"  位置：{path.resolve()}" in text
    assert "  有效期限：3 天" in text and "  開啟的人要先登入" in text
    en = change_gate_text.card_text(card, "en")
    assert "Opens for: 3 days" in en and "Viewers must sign in to open it" in en
    # Every App language words it.
    for lang in change_gate_text.LOCALES:
        assert "release" in change_gate_text.card_text(card, lang)


async def test_once_the_user_agrees_the_agent_gets_the_whole_link(ring, home, connected, gate) -> None:
    out = await mcp.share_create(path=str(_plan(home, "<p/>")), ctx=None)
    decided = await change_gate.decide(out["request_id"], True)
    assert decided["status"] == "completed"
    status = await change_tools.change_request_status(out["request_id"], ctx=None)
    [result] = status["result"]
    assert status["status"] == "completed" and result["ok"] is True
    assert result["url"].startswith("https://share.navide.dev/s/") and "#k=" in result["url"]
    assert _made(connected) == ["create", "commit"]
    # The audit keeps the link id, never the link.
    [row] = change_gate.audit().recent()
    assert row["kind"] == "share.create" and "#k=" not in repr(row)


async def test_turned_down_nothing_is_made(ring, home, connected, gate) -> None:
    out = await mcp.share_create(path=str(_plan(home, "<p/>")), ctx=None)
    assert (await change_gate.decide(out["request_id"], False))["status"] == "rejected"
    assert _made(connected) == [] and gate["broadcast"] == []


async def test_with_the_users_instruction_it_runs_at_once(ring, home, connected, gate) -> None:
    out = await mcp.share_create(path=str(_plan(home, "<p/>")), ctx=None, user_instruction=_receipt())
    assert out["ok"] is True and out["status"] == "executed"
    assert out["url"].startswith("https://share.navide.dev/s/") and out["linkId"]
    assert gate["announced"] == []


async def test_a_file_changed_after_the_card_is_not_published(ring, home, connected, gate) -> None:
    path = _plan(home, "<p>what the user read</p>")
    out = await mcp.share_create(path=str(path), ctx=None)
    _plan(home, "<p>something else</p>")
    decided = await change_gate.decide(out["request_id"], True)
    [result] = decided["results"]
    assert result["ok"] is False and result["reason"] == "changed"
    assert [verb for verb, _ in connected.calls if verb == "commit"] == []


async def test_a_refused_file_is_refused_before_any_card(ring, home, connected, gate) -> None:
    key_file = home / ".ssh" / "id_ed25519"
    key_file.parent.mkdir()
    key_file.write_text("x")
    out = await mcp.share_create(path=str(key_file), ctx=None)
    assert out["ok"] is False and out["reason"] == "denied_name" and gate["announced"] == []

