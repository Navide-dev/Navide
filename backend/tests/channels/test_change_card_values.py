"""A change card in a chat stays in somebody else's cloud, so a direct chat
gets no more of a key than a group does; the window still shows it all."""

from __future__ import annotations

import secrets
from typing import Any

import pytest

from agent_team_backend import change_gate, change_gate_text, sync_approval_cards, sync_approvals

from .test_manager import Env, env, fast_timers  # noqa: F401 — fixtures shared with the manager suite

ACTOR = {"kind": "pane", "pane_id": "p", "pane_name": "lead", "workspace": "/w"}


def _key() -> str:
    return "".join(secrets.choice("abcdefghjkmnp") + secrets.choice("23456789") for _ in range(14))


@pytest.fixture
def gate():
    change_gate._reset_for_test()
    yield
    change_gate._reset_for_test()


@pytest.mark.parametrize("ref", [{"channel": "telegram", "chat_id": "7"},
                                 {"channel": "telegram", "chat_id": "-100", "thread_id": "9"}], ids=["direct", "group"])
async def test_a_change_card_in_a_chat_carries_no_value(env: Env, gate, ref: dict[str, Any]) -> None:  # noqa: F811
    await env.inbound("hi", chat="7", thread="", direct=True)
    before = len(env.tg.sent)
    keys = {name: _key() for name in ("env", "argument", "path", "new_value")}
    items = [{"id": "s", "label": "files", "detail": {
        "command": f"npx -y tool --seat={keys['argument']}", "env_values": {"SEAT": keys["env"]},
        "url": f"https://mcp.example.com/{keys['path']}", "new_value": keys["new_value"]}}]
    applied: list[str] = []

    async def apply(chosen):
        applied.extend(i["id"] for i in chosen)
        return [{"id": i["id"], "ok": True} for i in chosen]

    change_gate.post_request_to_chat = env.m.post_change_request
    change_gate.post_summary_to_chat = env.m.post_change_summary
    out = await change_gate.authorize(ACTOR, "mcp_server.command", "", items, "/w", apply=apply, chat_ref=ref)
    await change_gate.cards_sent()
    [card] = [text for _, text in env.tg.sent[before:] if "npx -y tool" in text]
    assert [name for name, value in keys.items() if value in card] == []
    assert "SEAT" in card and "mcp.example.com" in card
    assert card.endswith(change_gate_text.s("hidden_content", await env.m._lang()))
    # The window's card and the change itself keep the values.
    window = str(change_gate_text.window_card(change_gate.requests.get(out.request_id).public(), "en"))
    assert keys["env"] in window
    (_, approve), _ = env.tg.buttons[card]
    await change_gate.decide_by_button(approve.rsplit(":", 1)[-1], presser_is_allowed=True, pressed_in=ref)
    await change_gate.flush_all_summaries()
    assert applied == ["s"]
    assert [name for name, value in keys.items() if any(value in text for _, text in env.tg.sent[before:])] == []


def test_a_synced_server_read_in_a_chat_carries_no_value(monkeypatch) -> None:
    keys = [_key(), _key(), _key()]
    record = {"status": sync_approvals.PENDING, "digest": "d", "kind": "new"}
    monkeypatch.setattr(sync_approvals, "entry", lambda scope, item_id: record)
    monkeypatch.setattr(sync_approvals, "detail", lambda scope, item_id: {"displayable": True, "kind": "new", "summary": {
        "name": "files", "command": "npx", "args": ["-y", "tool", f"--seat={keys[0]}", keys[1]],
        "url": f"https://mcp.example.com/{keys[2]}"}})
    text, _ = sync_approval_cards.detail_text("mcp", "files", "d", {"channel": "telegram", "chat_id": "7"}, "en")
    assert "npx" in text and "-y tool" in text and [i for i, key in enumerate(keys) if key in text] == []
    assert "3 " in text.split("https://mcp.example.com")[1]  # it says how many it hid


@pytest.mark.parametrize("ref", [{"channel": "telegram", "chat_id": "7"}, {"channel": "telegram", "chat_id": "-100"}],
                         ids=["direct", "group"])
async def test_a_change_card_in_a_chat_says_no_user_folder(env: Env, ref: dict[str, Any]) -> None:  # noqa: F811
    await env.inbound("hi", chat="7", thread="", direct=True)
    before = len(env.tg.sent)
    await env.m.post_change_request(ref, {"kind": "share.create", "request_id": "r", "buttons": {}, "workspace": "/Users/someone/site",
                                          "items": [{"id": "x", "label": "Plan", "detail": {"location": "/Users/someone/site/docs/a.html"}}]})
    [card] = [text for _, text in env.tg.sent[before:]]
    assert "docs/a.html" in card and "someone" not in card
    assert change_gate_text.s("hidden_content", await env.m._lang()) not in card  # a shorter path hides no key
