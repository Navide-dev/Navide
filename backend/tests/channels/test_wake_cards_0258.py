"""Wake cards that looped, stayed silent or claimed a wake that failed (0.2.58 review):
out of quota, the restore-scope card and the confirmation cards in a Discord or Slack
group, and the confirmation card's outcome. Pressed through the real cards' callback
data. Fake adapters, seams and window; no real bot."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from agent_team_backend import change_gate, change_gate_text
from agent_team_backend.channels import account_menu, notice_text, wake
from agent_team_backend.channels import manager as mgr_mod
from agent_team_backend.channels.base import Location
from agent_team_backend.channels.manager import UNLINK_CALLBACK, WAKE_CALLBACK, _bot_key

from .test_manager import Env, env, fast_timers  # noqa: F401 — pytest fixtures
from .test_wake import _press_wake, _zh
from .test_wake_from_chat import Wakes, _install

ME = "7"
QUOTA = {"ok": False, "code": "quota", "agent": "claude", "started": False}


@pytest.fixture
def gate(env: Env):
    change_gate._reset_for_test()
    change_gate.post_request_to_chat = env.m.post_change_request
    yield
    change_gate._reset_for_test()


def _cg(text: str) -> str:
    return change_gate_text.s(text, "zh-TW")


# ── 6: out of quota ───────────────────────────────────────────────────────


class Accounts:
    """The account seams: the window's rows for the CLI, and each switch asked."""

    def __init__(self) -> None:
        self.reads: list[tuple[str, dict[str, Any]]] = []
        self.calls: list[tuple[str, str, str, dict[str, Any]]] = []

    async def read(self, pane_id: str, **kw: Any) -> dict[str, Any]:
        self.reads.append((pane_id, kw))
        return {"status": "ok", "agentKey": "claude", "activeId": "p-a", "fixedCount": 0, "rows": [
            {"id": "p-a", "label": "Work", "remaining": 0, "stale": False, "signedOut": False, "active": True},
            {"id": "p-b", "label": "Home", "remaining": 80, "stale": False, "signedOut": False, "active": False},
        ]}

    async def switch(self, pane_id: str, profile_id: str, from_id: str, who: str, on_settled: Any = None,
                     **kw: Any) -> dict[str, Any]:
        self.calls.append((pane_id, profile_id, from_id, kw))
        return {"status": "switched", "from": "Work", "to": "Home"}


def _offline_dm(env: Env) -> tuple[Wakes, Accounts]:
    """A direct chat bound to pane-dm, which ran claude on /ws and is now offline."""
    env.store.remember_chat("telegram", _bot_key(env.tg), ME, "me", "direct", False, 1)
    env.store.bind("pane-dm", Location("telegram", "default", ME, "", "me"), verbosity="full")
    env.store.set_wake_target("pane-dm", "/ws", "sess-1", "claude")
    env.fake.gone.add("pane-dm")
    w, acc = Wakes(env), Accounts()
    env.m._seams = dataclasses.replace(env.m._seams, wake=w.wake, wake_fresh=w.wake_fresh, windows_open=lambda: True,
                                       account_menu=acc.read, switch_account=acc.switch)
    return w, acc


async def _dm(env: Env, callback: str = "", text: str = "") -> None:
    await env.inbound(text, callback=callback, direct=True, chat=ME, thread="", sender=ME)


async def test_out_of_quota_offers_switching_account_not_the_same_wake(env: Env) -> None:
    w, _acc = _offline_dm(env)
    w.results = [dict(QUOTA)]
    await _dm(env, WAKE_CALLBACK)
    reply = env.tg.texts()[-1]
    assert reply == _zh("quota_switch", agent="claude")
    assert env.tg.buttons[reply] == [(account_menu.text("zh-TW", "open"), account_menu.OPEN_CALLBACK),
                                     (_zh("unlink_button"), UNLINK_CALLBACK)]


async def test_switching_account_from_the_quota_card_works_while_the_pane_is_offline(env: Env) -> None:
    w, acc = _offline_dm(env)
    w.results = [dict(QUOTA)]
    await _dm(env, WAKE_CALLBACK)
    await _dm(env, account_menu.OPEN_CALLBACK)
    assert acc.reads == [("", {"workspace_path": "/ws", "agent_key": "claude"})]
    assert env.m._wake_kept == {} and env.fake.delivered == []  # not kept as a message for the pane
    [home] = [data for row in env.tg.menus[-1][2] for label, data in row if "Home" in label]
    await _dm(env, home)
    assert acc.calls == [("", "p-b", "p-a", {"agent_key": "claude", "workspace_path": "/ws"})]
    assert env.tg.menu_edits[-1][1].startswith("✅")
    await _dm(env, WAKE_CALLBACK)  # the quota is no longer used up: the wake goes through
    assert len(w.calls) == 2 and _zh("woke") in env.tg.texts()


def test_the_quota_card_text_is_in_every_language() -> None:
    texts = {lang: wake.text(lang, "quota_switch", agent="Claude") for lang in wake.STRINGS}
    assert len(texts) == 11 and all("Claude" in t for t in texts.values())


# ── 7 / 8: the cards of a wake asked in a Discord or Slack group ──────────


async def _group(env: Env, platform: str, *, dm_known: bool = True) -> tuple[Any, Wakes]:
    """pane-g, offline, bound to a group on ``platform``; U61 is allowed and (``dm_known``)
    has written to the bot in private, as D61."""
    assert (await env.m.configure(platform, {}, {"token": "tok-" + "P"}))["ok"]
    ad = env.adapters[platform]
    env.store.remember_chat(platform, _bot_key(ad), "G1", "team", "group", False, 9)
    if dm_known:
        env.store.remember_chat(platform, _bot_key(ad), "D61", "alice", "direct", False, 9, "U61")
    env.store.add_allow(platform, "U61", "alice", 1)
    env.store.bind("pane-g", Location(platform, "default", "G1", "", "team"), verbosity="full")
    env.store.set_wake_target("pane-g", "/ws", "sess-1", "claude")
    env.fake.gone.add("pane-g")
    w = Wakes(env)
    env.m._seams = dataclasses.replace(env.m._seams, wake=w.wake, wake_fresh=w.wake_fresh, windows_open=lambda: True)
    return ad, w


async def _in(env: Env, platform: str, chat: str, callback: str) -> None:
    await env.inbound("", platform=platform, chat=chat, thread="", sender="U61", direct=chat == "D61",
                      callback=callback)


def _scope_card(ad: Any) -> tuple[Location, list[tuple[str, str]]]:
    text = wake.text("zh-TW", "ask_scope")
    loc = next(l for l, t in ad.sent if t == text)
    return loc, ad.buttons[text]


@pytest.mark.parametrize("platform", ["discord", "slack"])
async def test_the_restore_scope_card_goes_to_the_private_chat_and_a_press_there_wakes(env: Env, platform) -> None:
    ad, w = await _group(env, platform)
    w.results = [{"ok": False, "code": "ask-refused", "started": False}]
    await _in(env, platform, "G1", WAKE_CALLBACK)
    loc, buttons = _scope_card(ad)
    assert loc.chat_id == "D61"
    page = next(d for _, d in buttons if d.endswith(":page"))
    await _in(env, platform, "D61", page)
    assert w.calls[-1] == {"pane": "pane-g", "restore": "page"}
    assert _zh("woke") in [t for _, t in ad.sent]


@pytest.mark.parametrize("platform", ["discord", "slack"])
async def test_a_restore_scope_press_in_the_group_is_answered(env: Env, platform) -> None:
    ad, w = await _group(env, platform)
    w.results = [{"ok": False, "code": "ask-refused", "started": False}]
    await _in(env, platform, "G1", WAKE_CALLBACK)
    _loc, buttons = _scope_card(ad)
    page = next(d for _, d in buttons if d.endswith(":page"))
    before = len(ad.sent)
    await _in(env, platform, "G1", page)
    assert [t for _, t in ad.sent[before:]] == [notice_text.text("zh-TW", "press_in_private")]
    assert len(w.calls) == 1
    await _in(env, platform, "D61", page)  # still answerable where it was sent
    assert w.calls[-1] == {"pane": "pane-g", "restore": "page"}


@pytest.mark.parametrize("platform", ["discord", "slack"])
async def test_without_a_private_chat_the_group_is_told_to_write_one_first(env: Env, platform) -> None:
    ad, w = await _group(env, platform, dm_known=False)
    w.results = [{"ok": False, "code": "ask-refused", "started": False}]
    await _in(env, platform, "G1", WAKE_CALLBACK)
    assert [t for _, t in ad.sent][-1] == _zh("dm_first")
    assert wake.text("zh-TW", "ask_scope") not in [t for _, t in ad.sent]


@pytest.mark.parametrize("platform", ["discord", "slack"])
async def test_a_confirmation_card_from_a_group_is_answered_in_the_private_chat(env: Env, gate: None,
                                                                                 platform) -> None:
    ad, w = await _group(env, platform)
    env.store.bind("other-1", Location("telegram", "default", "-100", "60", "x"), verbosity="full")
    w.results = [{"ok": False, "code": "session-open-elsewhere", "started": False,
                  "open_pane_id": "other-1", "open_pane_name": "Other"}]
    await _in(env, platform, "G1", WAKE_CALLBACK)
    await change_gate.cards_sent()
    card = next(t for _, t in reversed(ad.sent) if t in ad.buttons and ad.buttons[t][0][1].startswith("nv4:cg:"))
    assert next(l for l, t in ad.sent if t == card).chat_id == "D61"
    await _in(env, platform, "D61", ad.buttons[card][0][1])
    assert w.calls[-1] == {"pane": "pane-g", "elsewhere": True}
    assert _cg("wrong_chat") not in [t for _, t in ad.sent]


# ── 9: the confirmation card reports what the wake did ────────────────────


async def test_an_approved_wake_that_failed_is_not_reported_as_done(env: Env, gate: None) -> None:
    w = _install(env, windows_open=lambda: True)
    env.store.bind("other-1", mgr_mod.Location("telegram", "default", "-100", "60", "x"), verbosity="full")
    w.results = [{"ok": False, "code": "session-open-elsewhere", "started": False,
                  "open_pane_id": "other-1", "open_pane_name": "Other"},
                 {"ok": False, "code": "window-refused", "started": True}]
    await _press_wake(env)
    await change_gate.cards_sent()
    card = next(t for _, t in reversed(env.tg.sent) if t in env.tg.buttons
                and env.tg.buttons[t][0][1].startswith("nv4:cg:"))
    await env.inbound("", callback=env.tg.buttons[card][0][1], direct=True, chat=ME, thread="")
    texts = env.tg.texts()
    assert _zh("failed", reason=_zh("reason_refused")) in texts
    assert _cg("decided_ok") not in texts and texts[-1] == _cg("not_applied")


async def test_an_approved_wake_that_worked_is_reported_as_done(env: Env, gate: None) -> None:
    w = _install(env, windows_open=lambda: True)
    env.store.bind("other-1", mgr_mod.Location("telegram", "default", "-100", "60", "x"), verbosity="full")
    w.results = [{"ok": False, "code": "session-open-elsewhere", "started": False,
                  "open_pane_id": "other-1", "open_pane_name": "Other"}]
    await _press_wake(env)
    await change_gate.cards_sent()
    card = next(t for _, t in reversed(env.tg.sent) if t in env.tg.buttons
                and env.tg.buttons[t][0][1].startswith("nv4:cg:"))
    await env.inbound("", callback=env.tg.buttons[card][0][1], direct=True, chat=ME, thread="")
    assert _zh("woke") in env.tg.texts() and env.tg.texts()[-1] == _cg("decided_ok")
