"""An automatic quota switch told to the chats (plan agent-0-2-42_3f728e P3), on the fake
adapter and fake seams (no real bot, no real account switch): who is told, the masked
names, and the "switch back" button going the /account way."""

from __future__ import annotations

from typing import Any

import pytest

from agent_team_backend.channels import account_menu as am
from agent_team_backend.channels.base import Location
from agent_team_backend.channels.manager import _bot_key

from .test_manager import Env, _said, env, fast_timers  # noqa: F401 — fixtures

# A Telegram direct chat: its id is its person's id.
ME = "7"


def _direct(env: Env, pane_id: str = "pane-2", chat: str = ME) -> Location:
    loc = Location("telegram", "default", chat, "", "me")
    env.store.remember_chat("telegram", _bot_key(env.tg), chat, "me", "direct", False, 1)
    env.store.bind(pane_id, loc, verbosity="full")
    return loc


async def _notify(env: Env, **kw: Any) -> int:
    args: dict[str, Any] = {"agent_key": "claude", "pane_ids": ["pane-2"], "from_id": "p-a",
                            "from_label": "Work", "to_id": "p-b", "to_label": "someone" + "@example.test"}
    args.update(kw)
    return await env.m.notify_failover_switch(**args)


class Switches:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str, str]] = []

    async def switch(self, pane_id: str, profile_id: str, from_id: str, who: str,
                     on_settled: Any = None) -> dict[str, Any]:
        self.calls.append((pane_id, profile_id, from_id, who))
        return {"status": "switched", "from": "som…@example.test", "to": "Work"}


async def test_a_direct_chat_is_told_once_with_a_switch_back_button(env: Env) -> None:
    loc = _direct(env)
    env.fake.agents["pane-2"] = "claude"
    assert await _notify(env) == 1
    body = am.text("zh-TW", "failover_done", **{"from": "Work", "to": "som…@example.test"})
    assert _said(env, body)
    assert "someone@" not in "".join(env.tg.texts())
    sent_to = [l for l, t in env.tg.sent if t == body]
    assert [l.chat_id for l in sent_to] == [loc.chat_id]
    labels = [label for label, _ in env.tg.buttons[body]]
    assert labels == [am.text("zh-TW", "switch_back", to="Work"), am.text("zh-TW", "cancel")]


async def test_the_built_in_default_is_worded_as_the_desktop_switcher_words_it(env: Env) -> None:
    _direct(env)
    env.fake.agents["pane-2"] = "claude"
    assert await _notify(env, from_id="__default__", from_label="Default", from_builtin=True,
                         to_label="second.user") == 1
    body = am.text("zh-TW", "failover_done", **{"from": "Default（內建）", "to": "second.user"})
    assert _said(env, body)
    labels = [label for label, _ in env.tg.buttons[body]]
    assert labels[0] == am.text("zh-TW", "switch_back", to="Default（內建）")


async def test_switch_back_goes_through_the_account_switch(env: Env) -> None:
    _direct(env)
    env.fake.agents["pane-2"] = "claude"
    sw = Switches()
    env.m._seams.switch_account = sw.switch
    await _notify(env)
    body = am.text("zh-TW", "failover_done", **{"from": "Work", "to": "som…@example.test"})
    data = env.tg.buttons[body][0][1]
    await env.inbound("", callback=data, sender=ME, chat=ME, thread="", direct=True)
    # Back to the account it came from, re-checked against the one it moved to.
    assert sw.calls == [("pane-2", "p-a", "p-b", "telegram:alice")]
    assert _said(env, "✅")
    await env.inbound("", callback=data, sender=ME, chat=ME, thread="", direct=True)
    assert len(sw.calls) == 1  # one press only


async def test_only_that_chat_s_person_can_press(env: Env) -> None:
    _direct(env)
    env.fake.agents["pane-2"] = "claude"
    env.store.add_allow("telegram", "8", "bob", 1)
    sw = Switches()
    env.m._seams.switch_account = sw.switch
    await _notify(env)
    body = am.text("zh-TW", "failover_done", **{"from": "Work", "to": "som…@example.test"})
    await env.inbound("", callback=env.tg.buttons[body][0][1], sender="8", chat=ME, thread="", direct=True)
    assert sw.calls == []


async def test_group_chats_and_panes_of_another_cli_are_not_told(env: Env) -> None:
    # pane-1 sits in the fixture's group topic; pane-3 is a codex pane in a direct chat.
    env.fake.agents["pane-1"] = "claude"
    _direct(env, "pane-3", chat="9")
    env.fake.agents["pane-3"] = "codex"
    assert await _notify(env) == 0
    assert env.tg.sent == []


async def test_a_moved_pane_is_told_whatever_its_agent_reads(env: Env) -> None:
    _direct(env)
    assert await _notify(env, pane_ids=["pane-2"]) == 1


async def test_no_button_when_the_new_account_cannot_sign_in(env: Env) -> None:
    _direct(env)
    env.fake.agents["pane-2"] = "claude"
    await _notify(env, needs_login=True)
    body = am.text("zh-TW", "failover_needs_login", **{"from": "Work", "to": "som…@example.test"})
    assert _said(env, body) and body not in env.tg.buttons


async def test_another_cli_gets_the_notice_without_a_button(env: Env) -> None:
    _direct(env)
    env.fake.agents["pane-2"] = "codex"
    await _notify(env, agent_key="codex")
    body = am.text("zh-TW", "failover_done", **{"from": "Work", "to": "som…@example.test"})
    assert _said(env, body) and body not in env.tg.buttons


async def test_a_switch_to_an_api_key_says_that_it_charges_and_names_neither(env: Env) -> None:
    _direct(env)
    env.fake.agents["pane-2"] = "codex"
    assert await _notify(env, agent_key="codex", from_label="Work", to_label="My key", on_key=True) == 1
    [said] = env.tg.texts()
    assert said == am.text("zh-TW", "failover_on_key", agent="Codex")
    assert "Work" not in said and "My key" not in said


async def test_panes_that_go_on_by_an_api_key_are_told_once_in_their_direct_chat(env: Env) -> None:
    _direct(env)
    told: set[str] = set()
    # pane-1 sits in the fixture's group topic, pane-3 in no chat.
    moved = {"agent_key": "claude", "pane_ids": ["pane-1", "pane-2", "pane-3"], "told": told}
    assert await env.m.notify_on_key(**moved) == 1
    assert await env.m.notify_on_key(**moved) == 0
    body = am.text("zh-TW", "failover_on_key", agent="Claude")
    assert [(loc.chat_id, text) for loc, text in env.tg.sent] == [(ME, body)]
    assert "failover_on_key" not in body and body not in env.tg.buttons


async def test_a_chat_whose_pane_did_not_move_is_not_told_of_the_api_key(env: Env) -> None:
    _direct(env)
    assert await env.m.notify_on_key(agent_key="claude", pane_ids=["pane-3"], told=set()) == 0
    assert env.tg.sent == []


async def test_a_chat_the_key_notice_did_not_reach_is_told_the_next_time(env: Env, monkeypatch: Any) -> None:
    _direct(env)
    told: set[str] = set()
    moved = {"agent_key": "claude", "pane_ids": ["pane-2"], "told": told}

    async def down(*_a: Any, **_kw: Any) -> bool:
        return False

    with monkeypatch.context() as m:
        m.setattr(env.m, "_notice", down)
        assert await env.m.notify_on_key(**moved) == 0
    assert await env.m.notify_on_key(**moved) == 1


async def test_a_stopped_continuation_reminder_reaches_the_direct_chat(env: Env) -> None:
    _direct(env)
    env.fake.agents["pane-2"] = "claude"
    assert await env.m.notify_failover_stuck(agent_key="claude", pane_ids=["pane-2"],
                                             reason="credential-override", minutes=15,
                                             expires_in="5h45m", final=False) == 1
    # A reason with no sentence of its own is never shown as its code.
    body = am.text("zh-TW", "failover_stuck_plain", agent="Claude")
    assert _said(env, body) and "credential-override" not in body
    assert await env.m.notify_failover_stuck(agent_key="claude", pane_ids=["pane-2"],
                                             reason="credential-override", minutes=360,
                                             expires_in="", final=True) == 1
    assert _said(env, am.text("zh-TW", "failover_stuck_expired", agent="Claude"))


async def test_a_stop_says_why_and_whether_every_account_ran_out(env: Env, monkeypatch: Any) -> None:
    from datetime import datetime, timedelta, timezone

    now = datetime(2026, 12, 25, 14, 0, tzinfo=timezone(timedelta(hours=8)))
    monkeypatch.setattr(am, "_now", lambda: now)
    _direct(env)
    env.fake.agents["pane-2"] = "claude"

    async def told(**kw: Any) -> None:
        assert await env.m.notify_failover_stuck(agent_key="claude", pane_ids=["pane-2"], minutes=0, expires_in="",
                                                 final=False, target=("B", False), current=("C", False), **kw) == 1

    await told(reason="swap-failed")
    assert _said(env, "⏸ Claude 額度用完，沒有自動換帳號：切換到 B 失敗，仍在使用 C。")
    await told(reason="no-candidate")
    assert _said(env, "⏸ Claude 額度用完，沒有自動換帳號：沒有可切換的帳號。可登入其他帳號，或等待重置。")
    await told(reason="no-candidate", key_held=("工作帳號", False))
    assert _said(env, "⏸ Claude 額度用完，沒有自動換帳號：讀不到 工作帳號 的額度，所以不會自動用 API 金鑰。"
                      "請到「設定 → 帳號」重新登入或移除這個帳號，或在額度徽章的帳號清單自己改用 API 金鑰。")
    await told(reason="no-candidate", key_held=("Default", True), key_held_builtin=True)
    assert _said(env, "的額度，所以不會自動用 API 金鑰。請到「設定 → 帳號」重新登入這個帳號，或在額度徽章的帳號清單自己改用 API 金鑰。")
    signing_in = "正在登入，先不自動使用 API 金鑰。登入完成後請關掉登入分格，會再檢查一次。"
    await told(reason="no-candidate", key_held=("工作帳號", False), key_held_why="signing-in")
    assert _said(env, f"⏸ Claude 額度用完，沒有自動換帳號：工作帳號 {signing_in}")
    await told(reason="no-candidate", key_held=("Default", True), key_held_builtin=True, key_held_why="signing-in")
    assert _said(env, signing_in)
    await told(reason="no-candidate", key_held=("工作帳號", False), key_held_why="signed-out")
    assert _said(env, "沒有自動換帳號：工作帳號 已登出，所以不會自動使用 API 金鑰。請到「設定 → 帳號」重新登入，"
                      "或移除這個帳號。也可以在額度徽章的帳號清單改用 API 金鑰。")
    await told(reason="no-candidate", key_held=("Default", True), key_held_builtin=True, key_held_why="signed-out")
    assert _said(env, "已登出，所以不會自動使用 API 金鑰。請到「設定 → 帳號」重新登入。也可以在額度徽章的帳號清單改用 API 金鑰。")
    for named, builtin in ((("工作帳號", False), False), (("Default", True), True)):
        await told(reason="no-candidate", key_held=named, key_held_builtin=builtin, key_held_why="reads-off")
        assert _said(env, "沒有自動換帳號：額度查詢已關閉，無法確認訂閱帳號是否用完，所以先不使用 API 金鑰。"
                          "請到「設定 → 一般」開啟「CLI 額度徽章」。")
    await told(reason="no-candidate", all_spent=True)
    assert _said(env, "⏸ Claude 的全部帳號都用完了。")
    await told(reason="no-candidate", all_spent=True, back_at="2026-12-25T07:30:00Z")
    assert _said(env, "⏸ Claude 的全部帳號都用完了，最早 15:30 恢復。")
    await told(reason="no-candidate", all_spent=True, back_at="2026-12-28T07:30:00Z")
    assert _said(env, "⏸ Claude 的全部帳號都用完了，最早 12/28 15:30 恢復。")


async def test_a_stopped_continuation_carries_a_switch_account_button(env: Env) -> None:
    _direct(env)
    env.fake.agents["pane-2"] = "claude"
    await env.m.notify_failover_stuck(agent_key="claude", pane_ids=["pane-2"], reason="credential-override",
                                      minutes=15, expires_in="5h45m", final=False)
    body = am.text("zh-TW", "failover_stuck_plain", agent="Claude")
    assert env.tg.buttons[body] == [(am.text("zh-TW", "open"), am.OPEN_CALLBACK)]
    await env.m.notify_failover_stuck(agent_key="claude", pane_ids=["pane-2"], reason="credential-override",
                                      minutes=360, expires_in="", final=True)
    expired = am.text("zh-TW", "failover_stuck_expired", agent="Claude")
    assert env.tg.buttons[expired] == [(am.text("zh-TW", "open"), am.OPEN_CALLBACK)]


async def test_the_switch_account_button_opens_the_account_menu(env: Env) -> None:
    _direct(env)
    env.fake.agents["pane-2"] = "claude"
    asked: list[str] = []

    async def menu(pane_id: str) -> dict[str, Any]:
        asked.append(pane_id)
        return {"status": "unsupported", "agentKey": "claude"}

    env.m._seams.account_menu = menu
    await env.m.notify_failover_stuck(agent_key="claude", pane_ids=["pane-2"], reason="x",
                                      minutes=15, expires_in="1h", final=False)
    body = am.text("zh-TW", "failover_stuck_plain", agent="Claude")
    await env.inbound("", callback=env.tg.buttons[body][0][1], sender=ME, chat=ME, thread="", direct=True)
    assert asked == ["pane-2"]


async def test_an_interrupted_switch_carries_a_continue_button_that_types_continue(env: Env) -> None:
    _direct(env)
    env.fake.agents["pane-2"] = "claude"
    assert await env.m.notify_switch_interrupted(pane_ids=["pane-2"], pane="Builder", to_label="Home") == 1
    row = am.AccountRow(id="", label="Home", builtin=False)
    body = am.text("zh-TW", "switch_interrupted", pane="Builder", to=row.name("zh-TW"))
    [(label, data)] = env.tg.buttons[body]
    assert label == am.text("zh-TW", "continue_button") and data.startswith("nv7:")
    # The text points at the button, not at the window.
    assert "繼續" in body and "Navide 視窗" not in body
    await env.inbound("", callback=data, sender=ME, chat=ME, thread="", direct=True)
    assert [(p, t) for p, t, _ in env.fake.delivered] == [("pane-2", am.text("zh-TW", "continue_text"))]
    # Once only.
    await env.inbound("", callback=data, sender=ME, chat=ME, thread="", direct=True)
    assert len(env.fake.delivered) == 1


def test_the_interrupted_notice_points_at_the_button_in_every_language() -> None:
    for lang in am.STRINGS:
        body = am.text(lang, "switch_interrupted", pane="P", to="T")
        button = am.text(lang, "continue_button").replace("▶️", "").strip()
        assert button in body, lang
        assert "Navide" not in body, lang


async def test_a_reminder_names_the_pane_waiting_on_a_prompt(env: Env) -> None:
    """12-20 (fix/failover-stall-0259): the run stood still for 5 hours on one
    pane waiting for an answer, and the reminder only said "pane-permission-pending"."""
    _direct(env)
    env.fake.agents["pane-2"] = "claude"
    env.m._seams.pane_directory = lambda: [{"pane_id": "pane-9", "name": "mobile-ios"}]  # noqa: SLF001
    blocked = {"paneId": "pane-9", "workspacePath": "/w/Agent-Team-wt-mobile", "reason": "permission-pending"}
    assert await env.m.notify_failover_stuck(agent_key="claude", pane_ids=["pane-2"],
                                             reason="pane-permission-pending", minutes=15,
                                             expires_in="5h45m", final=False, blocked_pane=blocked) == 1
    body = am.text("zh-TW", "failover_stuck_awaiting", agent="Claude", pane="mobile-ios",
                   minutes=15, expires="5h45m")
    assert _said(env, body) and "permission-pending" not in body
    # A pane the directory no longer lists is named by its folder.
    env.m._seams.pane_directory = lambda: []  # noqa: SLF001
    await env.m.notify_failover_stuck(agent_key="claude", pane_ids=["pane-2"],
                                      reason="pane-permission-pending", minutes=135,
                                      expires_in="3h45m", final=False, blocked_pane=blocked)
    assert _said(env, am.text("zh-TW", "failover_stuck_awaiting", agent="Claude",
                              pane="Agent-Team-wt-mobile", minutes=135, expires="3h45m"))


async def test_a_held_pane_that_did_not_follow_is_told_in_plain_words(env: Env) -> None:
    """Design B: a pane left on its account that did not follow is told in a
    sentence, never a reason code. One still followed is not called failed
    while it only waits; only of that one is it said that it will move."""
    _direct(env)
    env.fake.agents["pane-2"] = "claude"
    env.m._seams.pane_directory = lambda: [{"pane_id": "pane-9", "name": "mobile-ios"}]  # noqa: SLF001
    for follows, end, key in (
        (True, "unanswered", "failover_held_needs_user"), (True, "background", "failover_held_background"),
        (True, "no-account", "failover_held_no_account"), (True, "failed", "failover_held_failed"),
        (False, "unanswered", "failover_held_unanswered"), (False, "busy", "failover_held_failed"),
    ):
        held = {"paneId": "pane-9", "workspacePath": "/w/Agent-Team-wt-mobile", "end": end}
        assert await env.m.notify_failover_stuck(agent_key="claude", pane_ids=["pane-2"], reason="no-candidate",
                                                 minutes=20, expires_in="", final=True, held_pane=held,
                                                 held_follows=follows, current=("C", False)) == 1
        body = am.text("zh-TW", key, agent="Claude", pane="mobile-ios", account="C")
        assert _said(env, body) and "no-candidate" not in body


async def test_a_held_pane_that_is_still_busy_or_has_no_name_is_not_told_the_run_ended(env: Env) -> None:
    _direct(env)
    env.fake.agents["pane-2"] = "claude"
    env.m._seams.pane_directory = lambda: []  # noqa: SLF001
    for held in ({"paneId": "pane-9", "workspacePath": "/w/app", "end": "busy"},
                 {"paneId": "pane-9", "workspacePath": "", "end": "failed"}):
        assert await env.m.notify_failover_stuck(agent_key="claude", pane_ids=["pane-2"], reason="pane-busy",
                                                 minutes=20, expires_in="", final=True, held_pane=held,
                                                 held_follows=True) == 0


@pytest.mark.parametrize("on_key_notice", [True, False])
async def test_a_chat_whose_pane_is_reopened_while_another_is_told_still_hears_it(
    env: Env, monkeypatch: Any, on_key_notice: bool,
) -> None:
    """Every pane that moved is reopened with a new id, and that may happen
    between two sends: the second chat must hear that it charges as well."""
    _direct(env, "pane-2", ME)
    _direct(env, "pane-3", "8")
    send = env.m._notice

    async def reopened_meanwhile(*args: Any, **kw: Any) -> bool:
        reached = await send(*args, **kw)
        env.fake.aliases.update({"pane-2": "pane-2-new", "pane-3": "pane-3-new"})
        return reached

    monkeypatch.setattr(env.m, "_notice", reopened_meanwhile)
    if on_key_notice:
        assert await env.m.notify_on_key(agent_key="claude", pane_ids=["pane-2", "pane-3"], told=set()) == 2
    else:
        assert await _notify(env, agent_key="codex", pane_ids=["pane-2", "pane-3"], on_key=True) == 2
    assert sorted(loc.chat_id for loc, _ in env.tg.sent) == [ME, "8"]
