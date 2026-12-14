"""/reconnect <pane>: a pane's in-place reconnect to Navide's tools from any chat, the same
one the disconnected notice's Reconnect button does (notice_actions.reconnect_pane)."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, mcp_connect_watch
from agent_team_backend.channels import notice_actions, notice_text, notices, quick_menu
from agent_team_backend.channels.base import Location
from agent_team_backend.channels.manager import _bot_key
from agent_team_backend.channels.telegram import bot_commands

from .test_manager import Env, _until, env, fast_timers  # noqa: F401 — pytest fixtures

ME = "7"
PANES = [SimpleNamespace(pane_id="p-api", name="api", workspace_path="/ws/a"),
         SimpleNamespace(pane_id="p-ok", name="docs", workspace_path="/ws/a"),
         SimpleNamespace(pane_id="p-build", name="Build", workspace_path="/ws/b")]


@pytest.fixture
def ui(env: Env, monkeypatch) -> dict[str, Any]:
    fake: dict[str, Any] = {"calls": [], "reply": {"ok": True, "result": {"sent": True}}, "hold": None}

    async def _ui(ws: str, action: str, args: dict[str, Any], route_pane_id: str = "") -> dict[str, Any]:
        fake["calls"].append((ws, action, args["paneId"]))
        if fake["hold"] is not None:
            await fake["hold"].wait()
        return fake["reply"]

    monkeypatch.setattr(notice_actions, "_ui", _ui)
    monkeypatch.setattr(agent_messaging, "list_panes", lambda workspace_path=None: list(PANES))
    monkeypatch.setattr(mcp_connect_watch, "state",
                        lambda pane_id, now=None: "" if pane_id == "p-ok" else mcp_connect_watch.STATE_DISCONNECTED)
    env.store.remember_chat("telegram", _bot_key(env.tg), ME, "me", "direct", False, 1)
    env.store.bind("pane-dm", Location("telegram", "default", ME, "", "me"), verbosity="full")
    return fake


def _texts(env: Env) -> list[str]:
    # The command runs as its own task: until its first reply there is no text at all.
    return env.tg.texts() or [""]


async def _say(env: Env, text: str, **kw: Any) -> None:
    await env.inbound(text, **({"chat": ME, "thread": "", "direct": True, "sender": ME} | kw))


async def test_reconnect_by_name_reconnects_that_pane_and_says_how_it_went(env: Env, ui) -> None:
    await _say(env, "/reconnect Build")
    await _until(lambda: _texts(env)[-1] == notice_text.text("zh-TW", "reconnect_sent", pane="Build"))
    assert ui["calls"] == [("/ws/b", "ui.pane.reconnectMcp", "p-build")]
    assert notice_text.text("zh-TW", "reconnect_started", pane="Build") in _texts(env)


async def test_reconnect_by_number_and_in_a_group(env: Env, ui) -> None:
    await _say(env, "/reconnect 1", chat="-100", thread="50", direct=False)
    await _until(lambda: ui["calls"] == [("/ws/a", "ui.pane.reconnectMcp", "p-api")])


async def test_reconnect_alone_lists_the_panes_to_reconnect_with_a_button_each(env: Env, ui) -> None:
    await _say(env, "/reconnect")
    await _until(lambda: any("Build" in t and "api" in t for t in _texts(env)))
    text = _texts(env)[-1]
    assert "docs" not in text  # connected: nothing to reconnect
    labels = [label for label, _ in env.tg.buttons.get(text, [])]
    assert len(labels) == 2 and any("api" in label for label in labels) and any("Build" in label for label in labels)
    assert ui["calls"] == []


async def test_reconnect_from_a_sender_not_allowed_reconnects_nothing(env: Env, ui) -> None:
    await _say(env, "/reconnect Build", chat="999", sender="999")
    await env.inbound("/reconnect Build", sender="999")
    await asyncio.sleep(0.05)
    assert ui["calls"] == []


async def test_reconnect_while_that_pane_reconnects_only_says_so(env: Env, ui) -> None:
    ui["hold"] = asyncio.Event()
    await _say(env, "/reconnect Build")
    await _until(lambda: len(ui["calls"]) == 1)
    await _say(env, "/reconnect Build")
    await _until(lambda: _texts(env)[-1] == notice_text.text("zh-TW", "reconnect_running", pane="Build"))
    ui["hold"].set()
    await _until(lambda: _texts(env)[-1] == notice_text.text("zh-TW", "reconnect_sent", pane="Build"))
    assert len(ui["calls"]) == 1


async def test_reconnect_with_no_window_open_says_so_without_sending_anyone_to_the_computer(env: Env, ui) -> None:
    ui["reply"] = {"ok": False, "error_code": "ui_no_window"}
    await _say(env, "/reconnect Build")
    await _until(lambda: _texts(env)[-1] == notice_text.text("zh-TW", "reconnect_no_window"))


def test_reconnect_is_in_the_telegram_menu_in_every_language() -> None:
    for lang in notices.STRINGS:
        desc = {c["command"]: c["description"] for c in bot_commands(lang)}.get("reconnect")
        assert desc and "MCP" not in desc, lang


def test_every_language_has_the_reconnect_words() -> None:
    for lang in quick_menu.STRINGS:
        for key in ("reconnect_started", "reconnect_running", "reconnect_no_window", "reconnect_none",
                    "reconnect_list", "reconnect_unknown"):
            assert notice_text.STRINGS[lang].get(key), (lang, key)


# Mattermost's client keeps a leading "/" for its own slash commands: there both commands
# are read bare too, the way /wake is (manager._words).
async def _mattermost(env: Env) -> dict[str, Any]:
    assert (await env.m.configure("mattermost", {}, {"token": "tok-" + "mm"}))["ok"]
    env.store.add_allow("mattermost", "7", "alice", 1)
    return {"platform": "mattermost", "chat": "c1", "thread": "", "direct": True, "sender": "7"}


async def test_reconnect_is_read_bare_on_mattermost(env: Env, ui) -> None:
    at = await _mattermost(env)
    await env.inbound("reconnect Build", **at)
    await _until(lambda: ui["calls"] == [("/ws/b", "ui.pane.reconnectMcp", "p-build")])


async def test_restart_tools_is_read_bare_on_mattermost(env: Env, ui, monkeypatch) -> None:
    from agent_team_backend.mcp_server import health

    calls: list[str] = []

    async def soft_restart(trigger: str) -> dict[str, Any]:
        calls.append(trigger)
        return {"ok": True}

    monkeypatch.setattr(health, "soft_restart", soft_restart)
    at = await _mattermost(env)
    await env.inbound("restart_tools", **at)
    await _until(lambda: calls == ["chat"])


async def test_a_bare_word_elsewhere_is_still_just_a_message(env: Env, ui) -> None:
    await _say(env, "reconnect Build")
    await asyncio.sleep(0.05)
    assert ui["calls"] == []


def test_the_late_disconnected_notice_points_at_reconnect() -> None:
    # Read away from the computer: it names the chat's own command for that pane.
    for lang, strings in quick_menu.STRINGS.items():
        late = strings["mcp_disconnected_late"]
        assert "/reconnect {pane}" in late and "/mcp" not in late, lang
