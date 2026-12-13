"""/restart_tools: the tool service's restart from any chat, the same one the notice's
Restart tool service button does (notice_actions.restart_tool_service)."""
from __future__ import annotations

import asyncio
from typing import Any

import pytest

from agent_team_backend.channels import notice_text, notices, quick_menu
from agent_team_backend.channels.base import Location
from agent_team_backend.channels.manager import _bot_key
from agent_team_backend.channels.telegram import BOT_COMMAND_DESCRIPTIONS, bot_commands

from .test_manager import Env, _until, env, fast_timers  # noqa: F401 — pytest fixtures

ME = "7"


@pytest.fixture
def restarts(env: Env, monkeypatch) -> dict[str, Any]:
    from agent_team_backend.mcp_server import health

    fake: dict[str, Any] = {"calls": [], "answer": {"ok": True}, "hold": None}

    async def soft_restart(trigger: str) -> dict[str, Any]:
        fake["calls"].append(trigger)
        if fake["hold"] is not None:
            await fake["hold"].wait()
        return fake["answer"]

    monkeypatch.setattr(health, "soft_restart", soft_restart)
    env.store.remember_chat("telegram", _bot_key(env.tg), ME, "me", "direct", False, 1)
    env.store.bind("pane-dm", Location("telegram", "default", ME, "", "me"), verbosity="full")
    return fake


def _texts(env: Env) -> list[str]:
    return env.tg.texts()


async def test_restart_tools_restarts_the_tool_service_and_says_how_it_went(env: Env, restarts) -> None:
    await env.inbound("/restart_tools", chat=ME, thread="", direct=True, sender=ME)
    await _until(lambda: _texts(env)[-1] == notice_text.text("zh-TW", "restart_tools_ok"))
    assert restarts["calls"] == ["chat"]
    assert notice_text.text("zh-TW", "restart_tools_started") in _texts(env)


async def test_restart_tools_works_in_a_group_for_an_allowed_sender(env: Env, restarts) -> None:
    await env.inbound("/restart_tools", sender=ME)
    await _until(lambda: restarts["calls"] == ["chat"])


async def test_restart_tools_from_a_sender_not_allowed_restarts_nothing(env: Env, restarts) -> None:
    await env.inbound("/restart_tools", chat="999", thread="", direct=True, sender="999")
    await env.inbound("/restart_tools", sender="999")
    await asyncio.sleep(0.05)
    assert restarts["calls"] == []


async def test_restart_tools_while_restarting_only_says_it_is_restarting(env: Env, restarts) -> None:
    restarts["hold"] = asyncio.Event()
    await env.inbound("/restart_tools", chat=ME, thread="", direct=True, sender=ME)
    await _until(lambda: restarts["calls"] == ["chat"])
    await env.inbound("/restart_tools", chat=ME, thread="", direct=True, sender=ME)
    await _until(lambda: _texts(env)[-1] == notice_text.text("zh-TW", "restart_tools_running"))
    restarts["hold"].set()
    await _until(lambda: _texts(env)[-1] == notice_text.text("zh-TW", "restart_tools_ok"))
    assert restarts["calls"] == ["chat"]


@pytest.mark.parametrize("reason, why", [("not-running", "restart_tools_why_not_running"),
                                         ("unsupported-platform", "restart_tools_why_unsupported"),
                                         ("not-ready", "restart_tools_why_not_ready"),
                                         ("TimeoutError: x", "restart_tools_why_other")])
async def test_a_failed_restart_says_why_in_plain_words(env: Env, restarts, reason: str, why: str) -> None:
    restarts["answer"] = {"ok": False, "reason": reason}
    await env.inbound("/restart_tools", chat=ME, thread="", direct=True, sender=ME)
    await _until(lambda: notice_text.text("zh-TW", why) in _texts(env)[-1])
    assert reason not in _texts(env)[-1]


def test_restart_tools_is_in_the_telegram_menu_in_every_language() -> None:
    for lang in notices.STRINGS:
        desc = {c["command"]: c["description"] for c in bot_commands(lang)}.get("restart_tools")
        assert desc and "MCP" not in desc, lang
        assert lang in BOT_COMMAND_DESCRIPTIONS


def test_the_late_tool_service_notice_points_at_restart_tools() -> None:
    for lang, strings in quick_menu.STRINGS.items():
        assert "/restart_tools" in strings["mcp_endpoint_down_late"], lang
        for key in ("restart_tools_started", "restart_tools_running", "restart_tools_why_not_running",
                    "restart_tools_why_unsupported", "restart_tools_why_not_ready", "restart_tools_why_other"):
            assert notice_text.STRINGS[lang].get(key), (lang, key)
