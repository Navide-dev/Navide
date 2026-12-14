"""/cli as a button menu (12-14): one button per CLI the pane can move to and Cancel, in a
direct chat on an adapter with buttons; a press switches exactly as the typed command
does, once. A group chat keeps the plain list. /account links to it with a "Switch CLI"
button beside "Switch model"."""

from __future__ import annotations

from typing import Any

from agent_team_backend.channels import account_menu as am
from agent_team_backend.channels import cli_menu
from agent_team_backend.channels import model_menu as mm

from .test_manager import Env, _said, env, fast_timers  # noqa: F401 — fixtures

LABELS = {"claude": "Claude Code", "codex": "Codex", "gemini": "Gemini CLI"}


def _setup(env: Env, result: dict[str, Any] | None = None) -> list[tuple[str, str, str]]:
    calls: list[tuple[str, str, str]] = []

    async def switch(pane_id: str, agent_key: str, who: str) -> dict[str, Any]:
        calls.append((pane_id, agent_key, who))
        return result if result is not None else {"ok": True, "pane_id": "pane-2", "agent_key": agent_key}

    env.m._seams.cli_labels = lambda: dict(LABELS)
    env.m._seams.switch_cli = switch
    return calls


def _buttons(env: Env, menu: int = -1) -> list[tuple[str, str]]:
    return [b for row in env.tg.menus[menu][2] for b in row]


def _data(env: Env, label: str) -> str:
    return next(data for text, data in _buttons(env) if label in text)


async def _press(env: Env, data: str, sender: str = "7", direct: bool = True) -> None:
    await env.inbound("", callback=data, sender=sender, direct=direct)


async def test_cli_in_a_direct_chat_is_a_button_menu(env: Env) -> None:
    calls = _setup(env)
    await env.inbound("/cli", direct=True)
    assert env.tg.menus, "a direct chat gets buttons"
    _, body, rows = env.tg.menus[-1]
    assert "目前：Claude Code" in body
    assert [[label for label, _ in row] for row in rows] == [["Codex"], ["Gemini CLI"], [cli_menu.text("zh-TW", "cancel")]]
    assert all(len(data.encode()) <= 64 for row in rows for _, data in row)
    assert calls == []


async def test_a_press_switches_like_the_typed_command_once(env: Env) -> None:
    calls = _setup(env)
    await env.inbound("/cli", direct=True)
    data = _data(env, "Gemini")
    await _press(env, data)
    assert calls == [("pane-1", "gemini", "telegram:alice")]
    assert env.tg.menu_edits[-1][2] == [] and "正在切換到 Gemini CLI" in env.tg.menu_edits[-1][1]
    assert _said(env, "已切換到 Gemini CLI")
    await _press(env, data)  # the same button again is dead
    assert len(calls) == 1 and _said(env, "過期")


async def test_a_failed_press_says_the_old_cli_is_back(env: Env) -> None:
    _setup(env, {"ok": False, "error_code": "switch-spawn-failed", "restored": True})
    await env.inbound("/cli", direct=True)
    await _press(env, _data(env, "Codex"))
    assert _said(env, "已接回原本的 Claude Code")


async def test_only_the_opener_can_press_and_cancel_closes(env: Env) -> None:
    calls = _setup(env)
    env.store.add_allow("telegram", "8", "bob", 1)
    await env.inbound("/cli", direct=True)
    await _press(env, _data(env, "Codex"), sender="8")
    assert calls == [] and _said(env, "只有開這份選單的人能按")
    await _press(env, _data(env, cli_menu.text("zh-TW", "cancel")))
    assert env.tg.menu_edits[-1][1] == cli_menu.text("zh-TW", "cancelled") and calls == []


async def test_a_group_chat_keeps_the_plain_list(env: Env) -> None:
    calls = _setup(env)
    await env.inbound("/cli")
    assert env.tg.menus == [] and _said(env, "1. Codex") and calls == []


async def test_typed_choices_still_switch(env: Env) -> None:
    calls = _setup(env)
    await env.inbound("/cli 2", direct=True)
    await env.inbound("/cli codex", direct=True)
    assert calls == [("pane-1", "gemini", "telegram:alice"), ("pane-1", "codex", "telegram:alice")]


async def test_account_has_a_switch_cli_button_beside_switch_model(env: Env) -> None:
    _setup(env)

    async def read(pane_id: str) -> dict[str, Any]:
        return {"status": "ok", "agentKey": "claude", "activeId": "__default__", "rows": [
            {"id": "__default__", "label": "Default", "remaining": 10, "active": True},
            {"id": "p-work", "label": "Work", "remaining": 62}]}

    env.m._seams.account_menu = read
    await env.inbound("/account", direct=True)
    rows = env.tg.menus[-1][2]
    row = next(r for r in rows if (am.text("zh-TW", "model_link"), mm.OPEN_CALLBACK) in r)
    assert (cli_menu.text("zh-TW", "open"), cli_menu.OPEN_CALLBACK) in row
    await _press(env, cli_menu.OPEN_CALLBACK)
    assert [label for label, _ in _buttons(env)][:2] == ["Codex", "Gemini CLI"]



async def test_mattermost_account_has_no_switch_cli_link_to_name(env: Env) -> None:
    # Mattermost has no buttons: /account there is the typed list, so the "Switch CLI" link
    # (and a typed hint naming it) never reaches it; cli_menu.OPEN_CALLBACK needs no bare form
    # in manager._MATTERMOST_BARE.
    from agent_team_backend.channels.base import Location

    from .test_wake import _real_capabilities

    _setup(env)
    assert (await env.m.configure("mattermost", {}, {"token": "tok-mm"}))["ok"]
    env.store.add_allow("mattermost", "7", "alice", 1)
    env.store.bind("pane-2", Location("mattermost", "default", "c1", "", "ops"), verbosity="full")
    env.adapters["mattermost"].capabilities = _real_capabilities("mattermost")

    async def read(pane_id: str) -> dict[str, Any]:
        return {"status": "ok", "agentKey": "claude", "activeId": "__default__", "rows": [
            {"id": "__default__", "label": "Default", "remaining": 10, "active": True},
            {"id": "p-work", "label": "Work", "remaining": 62}]}

    env.m._seams.account_menu = read
    await env.inbound("/account", platform="mattermost", chat="c1", thread="", direct=True)
    reply = env.adapters["mattermost"].texts()[-1]
    assert "/account 2" in reply
    assert "/cli" not in reply and cli_menu.text("zh-TW", "open").split(" ", 1)[-1] not in reply
