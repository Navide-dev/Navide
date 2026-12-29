"""The card of a bind only the user may allow goes to the chat the user asked in, and
so does its outcome; the instruction still never stands in for the press. A bind
already in force is not asked about again."""

from __future__ import annotations

from typing import Any

import pytest

from agent_team_backend import change_gate, user_commands
from agent_team_backend.channels.base import Location
from agent_team_backend.db import Database
from agent_team_backend.guard import runtime
from agent_team_backend.guard.store import GuardStore
from agent_team_backend.mcp_server import channel_tools
from tests.gate_hooks_support import button, gate_hooks, where  # noqa: F401 — gate_hooks is a fixture

from .test_manager import Env, env, fast_timers  # noqa: F401 — fixtures shared with the manager suite
from .test_mcp_channel_tools import acting, live  # noqa: F401 — fixtures: "lead" (p-41) calls, "dev" is p-42

ALICE, GROUP = "7", "-100"


@pytest.fixture(params=[True, False], ids=["guard-on", "guard-off"])
async def asked(request, acting, gate_hooks, tmp_path):  # noqa: F811
    """(env, what the chats got), with Guard on and off: these binds are asked either way."""
    env = acting[0]  # noqa: F811
    guard = GuardStore(Database(tmp_path / "guard.db"))
    guard.set_enabled(request.param)
    assert guard.master_enabled() is request.param
    runtime.set_store_for_test(guard)
    await env.m.unbind("pane-1")
    change_gate.find_user_chat = env.m.find_change_chat
    yield env, gate_hooks
    runtime.set_store_for_test(None)


def _said(chat: str, *, by_way_of: str = "") -> str:
    """alice's instruction from ``chat``, held by "lead": given to it, or passed on by another pane."""
    rid = user_commands.issue(by_way_of or "p-41", "telegram", "connect dev to the group", {
        "channel": "telegram", "account": "default", "chat_id": chat, "thread_id": "50" if chat == GROUP else "",
        "sender_id": ALICE, "lang": "en-US"})
    if not by_way_of:
        return rid
    passed_on = user_commands.relay(rid, by_way_of, "p-41")
    assert isinstance(passed_on, user_commands.Receipt)
    return passed_on.receipt_id


@pytest.mark.parametrize("by_way_of", ["", "p-42"], ids=["told-itself", "passed-on"])
@pytest.mark.parametrize("chat", [ALICE, GROUP], ids=["direct", "group"])
async def test_the_card_and_its_outcome_go_to_the_users_direct_chat(asked, chat: str, by_way_of: str) -> None:
    """Asked for in a group, both go to that person's own chat: the group sees neither."""
    env, seen = asked  # noqa: F811
    out = await channel_tools.channels_bind("telegram", GROUP, None, pane="dev",
                                            user_instruction=_said(chat, by_way_of=by_way_of))
    assert out["status"] == "pending_confirmation", out
    assert out["reason"] == "only the user's press on the card confirms this"
    await change_gate.cards_sent()
    assert [ref["chat_id"] for ref, _ in seen["chat"]] == [ALICE]
    assert env.store.bindings() == []  # the instruction alone binds nothing
    pressed = await change_gate.decide_by_button(button(seen), presser_is_allowed=True, pressed_in=where(seen))
    assert pressed["ok"] is True and pressed["status"] == "completed", pressed
    assert [(b.pane_id, b.chat_id) for b in env.store.bindings()] == [("p-42", GROUP)]
    await change_gate.flush_all_summaries()
    assert [ref["chat_id"] for ref, _, _ in seen["summary"]] == [ALICE]


async def test_with_no_instruction_the_card_stays_in_the_window(asked) -> None:
    _, seen = asked
    out = await channel_tools.channels_bind("telegram", GROUP, None, pane="dev")
    assert out["status"] == "pending_confirmation"
    await change_gate.cards_sent()
    assert seen["chat"] == [] and len(change_gate.requests.pending()) == 1


async def test_another_panes_instruction_names_no_chat(asked) -> None:
    _, seen = asked
    rid = user_commands.issue("p-42", "telegram", "x", {"channel": "telegram", "chat_id": ALICE, "sender_id": ALICE})
    out = await channel_tools.channels_bind("telegram", GROUP, None, pane="dev", user_instruction=rid)
    assert out["status"] == "pending_confirmation"
    await change_gate.cards_sent()
    assert seen["chat"] == []


async def test_a_bind_already_in_force_is_not_asked_again(asked) -> None:
    env, seen = asked  # noqa: F811
    env.store.bind("p-42", Location("telegram", "default", GROUP, "50", "api"))
    before = env.store.bindings()
    out = await channel_tools.channels_bind("telegram", GROUP, None, pane="dev", thread_id="50",
                                            user_instruction=_said(ALICE))
    assert out["ok"] is True and out["already_bound"] is True and out["binding"]["pane_id"] == "p-42", out
    assert "needs_approval" not in out
    await change_gate.cards_sent()
    assert change_gate.requests.pending() == [] and seen["chat"] == []
    assert env.store.bindings() == before


async def test_a_bind_in_force_says_when_nobody_there_was_let_in(asked) -> None:
    env, _ = asked  # noqa: F811
    env.store.bind("p-42", Location("telegram", "default", ALICE, "", "alice"))
    env.store.remove_allow("telegram", ALICE, "default")
    out = await channel_tools.channels_bind("telegram", ALICE, None, pane="dev")
    assert out["already_bound"] is True and out["needs_approval"] is True, out
    assert "Nobody in this chat has been let in yet" in out["note"]
    assert change_gate.requests.pending() == []


@pytest.mark.parametrize("differs", [
    {"thread_id": "51"}, {"thread_id": ""}, {"pane": "lead"}, {"mode": "new"}, {"chat_id": "-999"},
], ids=["another-topic", "no-topic", "another-pane", "new-topic", "another-chat"])
async def test_any_other_bind_is_still_asked(asked, differs: dict[str, str]) -> None:
    env, _ = asked  # noqa: F811
    env.store.bind("p-42", Location("telegram", "default", GROUP, "50", "api"))
    wanted: dict[str, Any] = {"chat_id": GROUP, "pane": "dev", "thread_id": "50", **differs}
    out = await channel_tools.channels_bind("telegram", wanted.pop("chat_id"), None, **wanted)
    assert out["status"] == "pending_confirmation" and "already_bound" not in out, out


async def test_a_branchs_own_bind_is_still_asked(asked) -> None:
    """Allowed, it becomes the pane's own and is no longer taken away with the branch."""
    env, _ = asked  # noqa: F811
    env.store.bind("p-42", Location("telegram", "default", GROUP, "50", "api"), auto=True)
    out = await channel_tools.channels_bind("telegram", GROUP, None, pane="dev", thread_id="50")
    assert out["status"] == "pending_confirmation", out


async def test_a_group_chats_bind_goes_the_same_way(asked, monkeypatch) -> None:
    env, seen = asked  # noqa: F811

    async def name(_id: str) -> str:
        return "Team"

    async def elsewhere(_caller: Any, _id: str) -> bool:
        return False

    monkeypatch.setattr(env.m.group_chats, "chat_name", name)
    monkeypatch.setattr(channel_tools, "_group_chat_elsewhere", elsewhere)
    out = await channel_tools.channels_bind("telegram", GROUP, None, group_chat_id="g1", user_instruction=_said(ALICE))
    assert out["status"] == "pending_confirmation", out
    await change_gate.cards_sent()
    assert [ref["chat_id"] for ref, _ in seen["chat"]] == [ALICE]
    env.store.bind_group_chat("g1", Location("telegram", "default", GROUP, "", "ops"))
    out = await channel_tools.channels_bind("telegram", GROUP, None, group_chat_id="g1", user_instruction=_said(ALICE))
    assert out["already_bound"] is True and out["binding"]["group_chat_id"] == "g1", out
    assert len(change_gate.requests.pending()) == 1
