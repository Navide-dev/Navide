"""/account's scope toggle (plan tg_6e9f17, option C): the menu switches every pane by
default, and one press turns the same message into "switch only the chat's pane". The
menu, the in-place toggle, the pane-only switch, "follow again", and every refusal, on
the fake adapter and fake seams (no real bot, window or account)."""

from __future__ import annotations

from typing import Any

from agent_team_backend.channels import account_menu as am

from .test_manager import Env, _said, env, fast_timers  # noqa: F401 — fixtures


def _rows() -> list[dict[str, Any]]:
    return [
        {"id": "__default__", "label": "Default", "builtin": True, "remaining": 0, "stale": False,
         "signedOut": False, "active": True},
        {"id": "p-work", "label": "Work", "remaining": 62.4, "stale": False, "signedOut": False, "active": False},
        {"id": "p-five", "label": "Five", "remaining": 40, "stale": False, "signedOut": False, "active": False},
    ]


class Accounts:
    """The account_menu / switch_account seams, with the bound pane the window reports."""

    def __init__(self, *, fixed: bool = False, profile: str = "__default__") -> None:
        self.menu: dict[str, Any] = {
            "status": "ok", "agentKey": "claude", "activeId": "__default__", "fixedCount": 0, "rows": _rows(),
            "pane": {"name": "Navide指揮", "fixed": fixed, "profileId": profile},
        }
        self.calls: list[tuple[str, str, str, str, str]] = []
        self.results: list[dict[str, Any]] = []

    async def read(self, pane_id: str) -> dict[str, Any]:
        return dict(self.menu)

    async def switch(self, pane_id: str, profile_id: str, from_id: str, who: str,
                     on_settled: Any = None, *, scope: str = "all") -> dict[str, Any]:
        self.calls.append((pane_id, profile_id, from_id, who, scope))
        if self.results:
            return self.results.pop(0)
        if scope == "all":
            return {"status": "switched", "from": "Default", "to": "Work"}
        return {"status": "switched-pane", "from": "Default", "to": "Work", "paneName": "Navide指揮"}


def _setup(env: Env, **kw: Any) -> Accounts:
    acc = Accounts(**kw)
    env.m._seams.account_menu = acc.read
    env.m._seams.switch_account = acc.switch
    return acc


def _last(env: Env) -> tuple[str, list[tuple[str, str]]]:
    """The menu as the chat sees it now: the latest edit if there is one, else as sent."""
    if env.tg.menu_edits and env.tg.menu_edits[-1][2]:
        _, body, rows = env.tg.menu_edits[-1]
    else:
        _, body, rows = env.tg.menus[-1]
    return body, [b for row in rows for b in row]


def _data(buttons: list[tuple[str, str]], label_part: str) -> str:
    return next(data for label, data in buttons if label_part in label)


async def _press(env: Env, data: str, sender: str = "7") -> None:
    await env.inbound("", callback=data, sender=sender, direct=True)


async def test_the_menu_switches_every_pane_by_default_and_offers_the_pane_only_toggle(env: Env) -> None:
    acc = _setup(env)
    await env.inbound("/account", direct=True)
    body, buttons = _last(env)
    labels = [label for label, _ in buttons]
    assert "範圍：全部分格" in body and "閒置的分格會先換" in body
    assert labels[:2] == ["Work · 62%", "Five · 40%"]
    assert labels[2] == "📌 改成只換「Navide指揮」"
    # One press still switches every pane, exactly as before.
    await _press(env, _data(buttons, "Work"))
    assert acc.calls == [("pane-1", "p-work", "__default__", "telegram:alice", "all")]


async def test_the_toggle_edits_the_same_message_and_switches_only_the_pane(env: Env) -> None:
    acc = _setup(env)
    await env.inbound("/account", direct=True)
    sent = len(env.tg.menus)
    await _press(env, _data(_last(env)[1], "只換"))
    assert len(env.tg.menus) == sent  # no new message: the same one changed in place
    body, buttons = _last(env)
    labels = [label for label, _ in buttons]
    assert "範圍：只換「Navide指揮」，其他分格不變" in body
    # The title no longer says when each of the panes moves.
    assert "按一下，只有這一格會換過去" in body and "閒置的分格會先換" not in body
    # The pane already runs on Default (following): Default is no target, the others are.
    assert labels[:2] == ["Work · 62%", "Five · 40%"]
    assert "🔁 改成全部分格一起換" in labels
    assert all("Default" not in label for label in labels)
    await _press(env, _data(buttons, "Work"))
    assert acc.calls == [("pane-1", "p-work", "__default__", "telegram:alice", "pane")]
    final = env.tg.menu_edits[-1][1]
    assert "「Navide指揮」已改用 Work，其他分格不變。" in final and "稽核" in final


async def test_toggling_back_restores_the_every_pane_menu(env: Env) -> None:
    _setup(env)
    await env.inbound("/account", direct=True)
    await _press(env, _data(_last(env)[1], "只換"))
    await _press(env, _data(_last(env)[1], "全部分格一起換"))
    body, buttons = _last(env)
    assert "範圍：全部分格" in body
    assert [label for label, _ in buttons][:3] == ["Work · 62%", "Five · 40%", "📌 改成只換「Navide指揮」"]


async def test_a_fixed_pane_can_follow_every_pane_again_instead_of_pinning_default(env: Env) -> None:
    acc = _setup(env, fixed=True, profile="p-work")
    await env.inbound("/account", direct=True)
    await _press(env, _data(_last(env)[1], "只換"))
    _, buttons = _last(env)
    labels = [label for label, _ in buttons]
    # Its own account is no target; the built-in Default is offered as "follow again".
    assert labels[0] == "Five · 40%"
    assert "↩ 這一格恢復跟著全部切換" in labels
    assert all("Work" not in label and "Default" not in label for label in labels)
    await _press(env, _data(buttons, "恢復跟著"))
    assert acc.calls == [("pane-1", "__default__", "__default__", "telegram:alice", "follow")]
    assert "「Navide指揮」已恢復跟著全部分格切換。" in env.tg.menu_edits[-1][1]


async def test_a_following_pane_is_not_offered_follow_again(env: Env) -> None:
    _setup(env)
    await env.inbound("/account", direct=True)
    await _press(env, _data(_last(env)[1], "只換"))
    assert all("恢復跟著" not in label for label, _ in _last(env)[1])


async def test_a_busy_pane_waits_and_a_missing_sign_in_is_explained(env: Env) -> None:
    acc = _setup(env)
    acc.results = [{"status": "queued", "waiting": 1, "to": "Work"},
                   {"status": "needs-user", "code": "needs-user"}]
    await env.inbound("/account", direct=True)
    await _press(env, _data(_last(env)[1], "只換"))
    await _press(env, _data(_last(env)[1], "Work"))
    assert "「Navide指揮」正在工作，做完這一段就換成 Work；換好會再通知。" in env.tg.menu_edits[-1][1]
    await env.inbound("/account", direct=True)
    await _press(env, _data(_last(env)[1], "只換"))
    await _press(env, _data(_last(env)[1], "Five"))
    assert "「Five」還不能只給單一分格使用" in env.tg.menu_edits[-1][1]


async def test_only_the_opener_can_toggle(env: Env) -> None:
    acc = _setup(env)
    env.store.add_allow("telegram", "8", "bob", 1)
    await env.inbound("/account", direct=True)
    await _press(env, _data(_last(env)[1], "只換"), sender="8")
    assert _said(env, "只有開這份選單的人能按")
    assert "範圍：全部分格" in _last(env)[0]
    assert acc.calls == []


async def test_no_toggle_without_the_bound_pane(env: Env) -> None:
    acc = _setup(env)
    del acc.menu["pane"]
    await env.inbound("/account", direct=True)
    body, buttons = _last(env)
    assert "範圍" not in body
    assert all("只換" not in label for label, _ in buttons)


async def test_a_group_chat_gets_no_pane_only_switch(env: Env) -> None:
    _setup(env)
    await env.inbound("/account", direct=False)
    assert env.tg.menus == [] or all("只換" not in b[0] for row in env.tg.menus[-1][2] for b in row)
    assert not _said(env, "只換")


def test_the_scope_strings_read_as_the_mockup() -> None:
    assert am.text("zh-TW", "to_pane", pane="Navide指揮") == "📌 改成只換「Navide指揮」"
    assert am.text("zh-TW", "to_all") == "🔁 改成全部分格一起換"
    assert am.text("zh-TW", "follow") == "↩ 這一格恢復跟著全部切換"
