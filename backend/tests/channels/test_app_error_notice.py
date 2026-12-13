"""Errors the app shows reach the main bot's direct chats, the same one once per 10 minutes
(channels.manager.notify_app_error)."""

from __future__ import annotations

import pytest

from agent_team_backend.channels import manager as mgr_mod
from agent_team_backend.channels.base import Location

from .test_manager import Env, FakeClock, _make_env


@pytest.fixture
async def clocked(tmp_path):
    clock = FakeClock()
    e = await _make_env(tmp_path, clock)
    e.clock_ = clock
    e.store.remember_chat("telegram", mgr_mod._bot_key(e.tg), "7", "me", "direct", False, 1)  # noqa: SLF001
    e.store.bind("pane-dm", Location("telegram", "default", "7", "", "me"), verbosity="replies")
    yield e
    await e.m.stop()
    e.db.close()


async def test_an_error_is_told_once_per_ten_minutes(clocked: Env) -> None:
    env = clocked
    assert await env.m.notify_app_error("toast.error", "Could not save the plan")
    loc, text = env.tg.sent[-1]
    assert loc.chat_id == "7" and "Could not save the plan" in text and "錯誤" in text
    assert not await env.m.notify_app_error("toast.error", "Could not save the plan")
    assert await env.m.notify_app_error("toast.error", "Another one")
    env.clock_.t += mgr_mod.APP_ERROR_REPEAT_S + 1
    assert await env.m.notify_app_error("toast.error", "Could not save the plan")
    assert sum("Could not save the plan" in t for _, t in env.tg.sent) == 2


async def test_a_window_left_crashed_says_to_reopen(clocked: Env) -> None:
    env = clocked
    assert await env.m.notify_app_error("renderer.reload_limit", "[main] renderer gone kind=main")
    text = env.tg.sent[-1][1]
    assert "重新開啟" in text and "[main]" not in text
