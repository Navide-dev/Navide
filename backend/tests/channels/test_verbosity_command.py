"""/verbosity in a chat: show the pane's mirror level with a button per level, or set it
(the same setting as channels_set_verbosity)."""

from __future__ import annotations

from agent_team_backend.channels import manager as mgr_mod
from agent_team_backend.channels import notices
from agent_team_backend.channels.telegram import BOT_COMMANDS

from .test_manager import Env, env, fast_timers  # noqa: F401 — pytest fixtures


def _level(env: Env) -> str:
    return next(b.verbosity for b in env.store.bindings() if b.pane_id == "pane-1")


async def test_bare_verbosity_shows_the_level_with_a_button_for_each(env: Env) -> None:
    await env.inbound("/verbosity")
    assert env.fake.delivered == []
    loc, text = env.tg.sent[-1]
    assert text.endswith(notices.text("zh-TW", "verbosity_now", level="完整"))
    labels = [label for label, _ in env.tg.buttons[text]]
    assert labels == ["只回覆聊天室", "精簡", "標準", "✓ 完整"]


async def test_a_button_or_a_typed_level_sets_it(env: Env) -> None:
    await env.inbound("", callback=mgr_mod.VERBOSITY_CALLBACK_PREFIX + "minimal")
    assert _level(env) == "minimal" and "精簡" in env.tg.sent[-1][1]
    await env.inbound("/verbosity Standard")
    assert _level(env) == "standard"
    await env.inbound("/verbosity loud")
    assert _level(env) == "standard" and "full (完整)" in env.tg.sent[-1][1]
    assert env.fake.delivered == []


def test_the_command_is_in_the_bot_menu() -> None:
    assert any(c["command"] == "verbosity" for c in BOT_COMMANDS)
