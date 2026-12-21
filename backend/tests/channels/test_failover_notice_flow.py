"""An automatic quota switch told to the chats (plan agent-0-2-42_3f728e P3), on the fake
adapter and fake seams (no real bot, no real account switch): who is told, the masked
names, and the "switch back" button going the /account way."""

from __future__ import annotations

from typing import Any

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


async def test_a_stopped_continuation_reminder_reaches_the_direct_chat(env: Env) -> None:
    _direct(env)
    env.fake.agents["pane-2"] = "claude"
    assert await env.m.notify_failover_stuck(agent_key="claude", pane_ids=["pane-2"],
                                             reason="credential-override", minutes=15,
                                             expires_in="5h45m", final=False) == 1
    body = am.text("zh-TW", "failover_stuck", agent="Claude", reason="credential-override",
                   minutes=15, expires="5h45m")
    assert _said(env, body)
    assert await env.m.notify_failover_stuck(agent_key="claude", pane_ids=["pane-2"],
                                             reason="credential-override", minutes=360,
                                             expires_in="", final=True) == 1
    assert _said(env, am.text("zh-TW", "failover_stuck_expired", agent="Claude",
                              reason="credential-override"))


async def test_a_stopped_continuation_carries_a_switch_account_button(env: Env) -> None:
    _direct(env)
    env.fake.agents["pane-2"] = "claude"
    await env.m.notify_failover_stuck(agent_key="claude", pane_ids=["pane-2"], reason="credential-override",
                                      minutes=15, expires_in="5h45m", final=False)
    body = am.text("zh-TW", "failover_stuck", agent="Claude", reason="credential-override",
                   minutes=15, expires="5h45m")
    assert env.tg.buttons[body] == [(am.text("zh-TW", "open"), am.OPEN_CALLBACK)]
    await env.m.notify_failover_stuck(agent_key="claude", pane_ids=["pane-2"], reason="credential-override",
                                      minutes=360, expires_in="", final=True)
    expired = am.text("zh-TW", "failover_stuck_expired", agent="Claude", reason="credential-override")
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
    body = am.text("zh-TW", "failover_stuck", agent="Claude", reason="x", minutes=15, expires="1h")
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
    """Design B: a pane left on its account that did not follow gets one of
    three sentences, never a reason code."""
    _direct(env)
    env.fake.agents["pane-2"] = "claude"
    env.m._seams.pane_directory = lambda: [{"pane_id": "pane-9", "name": "mobile-ios"}]  # noqa: SLF001
    for end, key in (("unanswered", "failover_held_unanswered"), ("no-account", "failover_held_no_account"),
                     ("failed", "failover_held_failed")):
        held = {"paneId": "pane-9", "workspacePath": "/w/Agent-Team-wt-mobile", "end": end}
        assert await env.m.notify_failover_stuck(agent_key="claude", pane_ids=["pane-2"], reason="no-candidate",
                                                 minutes=20, expires_in="", final=True, held_pane=held) == 1
        body = am.text("zh-TW", key, agent="Claude", pane="mobile-ios")
        assert _said(env, body) and "no-candidate" not in body
