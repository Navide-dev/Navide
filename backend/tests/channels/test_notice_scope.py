"""System notices reach only the chats they are about (2026-11-25: a pane's MCP
disconnect notice reached every bot's direct chat, client bots included). One bot
per project, as people set them up: the main bot, a project's bot and a client's
bot, each with a direct chat. Fake adapters and seams, no real bot."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

from agent_team_backend.channels import account_menu as am
from agent_team_backend.channels import notice_text, notices, quick_menu
from agent_team_backend.channels.base import Location
from agent_team_backend.channels.manager import _bot_key

from .test_manager import Env, FakeAdapter, _second_bot, env, fast_timers  # noqa: F401 — fixtures

ME = "7"
WORKSPACES = {"nav-cmd": "/ws/agent-team", "token-cmd": "/ws/token", "fx": "/ws/token",
              "client-cmd": "/ws/client"}


def _direct(env: Env, adapter: FakeAdapter, pane_id: str, chat: str = ME) -> None:
    env.store.remember_chat("telegram", _bot_key(adapter), chat, "me", "direct", False, 1)
    env.store.bind(pane_id, Location("telegram", adapter.account, chat, "", "me"), verbosity="full")


async def _bots(env: Env) -> tuple[FakeAdapter, FakeAdapter]:
    token = await _second_bot(env, "bot-token", "tok-T")
    client = await _second_bot(env, "bot-client", "tok-C")
    env.store.unbind("pane-1")  # the fixture's group topic: not part of this picture
    _direct(env, env.tg, "nav-cmd")
    _direct(env, token, "token-cmd")
    _direct(env, client, "client-cmd")
    _direct(env, client, "client-cmd", chat="99")  # the client's own person, also direct
    env.m._seams.pane_workspace = lambda p: WORKSPACES.get(p, "")
    for pane in WORKSPACES:
        env.fake.agents[pane] = "claude"
    return token, client


def _told(*adapters: FakeAdapter, text: str) -> list[tuple[str, str]]:
    return [(a.account, loc.chat_id) for a in adapters for loc, t in a.sent if text in t]


async def test_a_panes_mcp_notice_reaches_only_its_workspaces_bot(env: Env) -> None:
    token, client = await _bots(env)
    await env.m.notify_mcp_disconnected("匯率設定規劃", "fx", "/ws/token")
    text = quick_menu.text("zh-TW", "mcp_disconnected", pane="匯率設定規劃")
    assert _told(env.tg, token, client, text=text) == [("bot-token", ME)]


async def test_an_account_sign_in_notice_reaches_only_the_main_bot(env: Env) -> None:
    token, client = await _bots(env)
    await env.m.notify_account_needs_login("Work")
    text = quick_menu.text("zh-TW", "account_needs_login", account="Work")
    assert _told(env.tg, token, client, text=text) == [("default", ME)]


async def test_an_mcp_endpoint_notice_reaches_only_the_main_bot(env: Env) -> None:
    token, client = await _bots(env)
    await env.m.notify_mcp_endpoint_down()
    text = quick_menu.text("zh-TW", "mcp_endpoint_down")
    assert _told(env.tg, token, client, text=text) == [("default", ME)]


async def test_a_plugin_pause_notice_reaches_only_the_main_bot(env: Env) -> None:
    token, client = await _bots(env)
    await env.m.notify_plugin_paused("acme.tool", "R3", 10, 10, "failures")
    text = quick_menu.text("zh-TW", "plugins_auto_paused", id="acme.tool",
                           reason=quick_menu.text("zh-TW", "plugins_rule_R3"))
    text += "\n" + notice_text.text("zh-TW", "plugin_measure_failures", value="10", threshold="10")
    assert _told(env.tg, token, client, text=text) == [("default", ME)]


async def test_a_shipped_digest_reaches_only_its_workspaces_bot(env: Env) -> None:
    token, client = await _bots(env)
    assert await env.m.notify_shipped_digest("digest of token", "/ws/token") == 1
    assert _told(env.tg, token, client, text="digest of token") == [("bot-token", ME)]
    assert await env.m.notify_shipped_digest("digest of nowhere", "/ws/unbound") == 0


async def test_a_quota_switch_reaches_only_the_moved_panes_chats(env: Env) -> None:
    # Every pane runs claude; only the token project's pane was moved.
    token, client = await _bots(env)
    assert await env.m.notify_failover_switch(agent_key="claude", pane_ids=["token-cmd"], from_id="p-a",
                                              from_label="Work", to_id="p-b", to_label="Home") == 1
    text = am.text("zh-TW", "failover_done", **{"from": "Work", "to": "Home"})
    assert _told(env.tg, token, client, text=text) == [("bot-token", ME)]


async def test_a_stopped_continuation_reaches_only_the_named_panes_chats(env: Env) -> None:
    token, client = await _bots(env)
    assert await env.m.notify_failover_stuck(agent_key="claude", pane_ids=[], reason="x", minutes=15,
                                             expires_in="1h", final=False) == 0
    assert client.sent == [] and token.sent == []


async def test_a_spent_account_reaches_only_its_own_panes_chats(env: Env) -> None:
    token, client = await _bots(env)
    at = "2026-01-02T03:04:00Z"
    local = datetime.fromisoformat("2026-01-02T03:04:00+00:00").astimezone()
    reset = f"{local.month}/{local.day} {local.hour:02d}:{local.minute:02d}"
    spent = {"agent_key": "claude", "told_pane_ids": []}
    assert await env.m.notify_quota_spent(pane_ids=["token-cmd"], resets_at=at, **spent, at=0.0) == 1
    text = notices.text("zh-TW", "usage_limit", agent="Claude", reset=reset)
    assert _told(env.tg, token, client, text=text) == [("bot-token", ME)]
    assert await env.m.notify_quota_spent(pane_ids=["nowhere"], resets_at=at, **spent, at=0.0) == 0
    assert await env.m.notify_quota_spent(pane_ids=["token-cmd"], resets_at="", **spent, at=600.0) == 1


async def test_many_panes_of_a_spent_account_in_one_chat_are_one_notice(env: Env) -> None:
    token, client = await _bots(env)
    more = [f"token-{n}" for n in range(12)]
    for n, pane in enumerate(more):  # each pane in a topic of its own
        env.store.bind(pane, Location("telegram", token.account, ME, str(n + 1), "me"), verbosity="full")
    panes = ["token-cmd", *more]
    assert sum(b.pane_id in panes for b in env.m.store.bindings()) == len(panes)
    assert await env.m.notify_quota_spent(agent_key="claude", pane_ids=panes, resets_at="", told_pane_ids=[],
                                          at=0.0) == 1
    text = notices.text("zh-TW", "usage_limit_no_reset", agent="Claude")
    assert _told(env.tg, token, client, text=text) == [("bot-token", ME)]


async def test_a_chat_waiting_on_the_spent_pane_is_told_by_its_run(env: Env) -> None:
    token, client = await _bots(env)
    [loc] = [b.location() for b in env.m.store.bindings() if b.pane_id == "token-cmd"]
    env.m._pending["token-cmd"] = SimpleNamespace(loc=loc)
    args = {"agent_key": "claude", "pane_ids": ["token-cmd"], "resets_at": ""}
    assert await env.m.notify_quota_spent(**args, told_pane_ids=["token-cmd"], at=0.0) == 0
    assert await env.m.notify_quota_spent(**args, told_pane_ids=[], at=60.0) == 0  # that was the first
    assert await env.m.notify_quota_spent(**args, told_pane_ids=[], at=900.0) == 1
    env.m._pending.clear()


async def test_an_unresponsive_app_notice_reaches_only_the_main_bot(env: Env) -> None:
    token, client = await _bots(env)
    await env.m.notify_app_unresponsive(3)
    text = quick_menu.text("zh-TW", "app_unresponsive", minutes=3)
    assert _told(env.tg, token, client, text=text) == [("default", ME)]


def _interrupted_text(pane: str, to: str) -> str:
    row = am.AccountRow(id="", label=am.mask_email(to), builtin=False)
    return am.text("zh-TW", "switch_interrupted", pane=pane, to=row.name("zh-TW"))


async def test_an_interrupted_switch_reaches_the_direct_chats_of_either_pane_id(env: Env) -> None:
    # Plan fb667e: the restarted pane's id before and after the restart; a
    # direct chat bound to either one hears it once, the other panes' do not.
    token, client = await _bots(env)
    told = await env.m.notify_switch_interrupted(pane_ids=["token-cmd", "client-cmd"], pane="Builder",
                                                 to_label="Home")
    text = _interrupted_text("Builder", "Home")
    assert told == 2
    assert sorted(_told(env.tg, token, client, text=text)) == [("bot-client", "99"), ("bot-token", ME)]


async def test_an_interrupted_switch_never_reaches_a_group_chat(env: Env) -> None:
    token, client = await _bots(env)
    env.store.bind("nav-cmd", Location("telegram", "default", "-100", "50", "api"), verbosity="full")
    assert await env.m.notify_switch_interrupted(pane_ids=["nav-cmd"], pane="Nav", to_label="Home") == 0
    assert _told(env.tg, token, client, text=_interrupted_text("Nav", "Home")) == []


async def test_an_interrupted_switch_follows_a_binding_not_yet_rekeyed(env: Env) -> None:
    token, client = await _bots(env)
    env.fake.aliases["token-cmd"] = "token-new"  # the binding still names the old id
    told = await env.m.notify_switch_interrupted(pane_ids=["token-new", ""], pane="FX", to_label="Home")
    assert told == 1
    assert _told(env.tg, token, client, text=_interrupted_text("FX", "Home")) == [("bot-token", ME)]
    assert await env.m.notify_switch_interrupted(pane_ids=["", "nobody"], pane="FX", to_label="Home") == 0


async def test_a_pane_recovery_notice_reaches_only_its_workspaces_bot(env: Env) -> None:
    # G4 (plan 0-2-55_72703f): panes a switch or restart left stuck.
    token, client = await _bots(env)
    assert await env.m.notify_panes_not_recovered("2 panes did not come back", "/ws/token") == 1
    assert _told(env.tg, token, client, text="2 panes did not come back") == [("bot-token", ME)]


async def test_a_pane_recovery_notice_without_a_workspace_reaches_the_main_bot(env: Env) -> None:
    token, client = await _bots(env)
    assert await env.m.notify_panes_not_recovered("1 pane did not come back", "") == 1
    assert _told(env.tg, token, client, text="1 pane did not come back") == [("default", ME)]


async def test_a_closed_panes_own_chat_hears_that_it_did_not_come_back_once(env: Env) -> None:
    """No workspace knows a closed pane any more, so its chat was left out."""
    token, client = await _bots(env)
    env.fake.gone.add("client-cmd")
    text = "worker: the CLI ended"
    assert await env.m.notify_panes_not_recovered(text, "/ws/token", closed_pane_id="client-cmd") == 2
    assert sorted(_told(env.tg, token, client, text=text)) == [
        ("bot-client", "99"), ("bot-token", ME)]
    # Still listed in its workspace: once, not twice.
    assert await env.m.notify_panes_not_recovered("again", "/ws/token", closed_pane_id="token-cmd") == 1


async def test_a_closed_pane_bound_to_a_group_is_not_told_there(env: Env) -> None:
    token, client = await _bots(env)
    env.store.bind("grouped", Location("telegram", "default", "-100", "50", "api"), verbosity="full")
    assert await env.m.notify_panes_not_recovered("gone", "/ws/none", closed_pane_id="grouped") == 0
