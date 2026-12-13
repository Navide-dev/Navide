"""Buttons on chat notices (channels/notice_buttons.py): the short-token registry, who may
press, and what an expired button answers. Fake adapters and seams; no real bot."""

from __future__ import annotations

from typing import Any

import pytest

import agent_team_backend.channels as channels_pkg
from agent_team_backend.channels import notice_buttons, notice_text
from agent_team_backend.channels.base import Location
from agent_team_backend.channels.manager import _bot_key

from .test_manager import Env, env, fast_timers  # noqa: F401 — pytest fixtures

ME = "7"


@pytest.fixture(autouse=True)
def fresh_registry(monkeypatch):
    monkeypatch.setattr(notice_buttons, "REGISTRY", notice_buttons.Registry())
    monkeypatch.setattr(notice_buttons, "ACTIONS", dict(notice_buttons.ACTIONS))
    monkeypatch.setattr(notice_buttons, "REFRESH", dict(notice_buttons.REFRESH))


@pytest.fixture
def dm(env: Env, monkeypatch) -> Env:
    """The owner's direct chat with the main bot, bound to a pane."""
    env.store.remember_chat("telegram", _bot_key(env.tg), ME, "me", "direct", False, 1)
    env.store.bind("pane-dm", Location("telegram", "default", ME, "", "me"), verbosity="full")
    env.fake.agents["pane-dm"] = "claude"
    monkeypatch.setattr(channels_pkg, "get_manager", lambda: env.m)
    return env


async def press(env: Env, data: str, *, sender: str = ME, direct: bool = True) -> None:
    await env.inbound("", chat=ME if direct else "-100", thread="" if direct else "50",
                      direct=direct, sender=sender, callback=data)


def last(env: Env) -> str:
    return env.tg.texts()[-1]


def card(env: Env, text: str) -> list[tuple[str, str]]:
    """The labels and callbacks a sent text carried."""
    return env.tg.buttons.get(text, [])


def labels(env: Env, text: str) -> list[str]:
    return [label for label, _data in card(env, text)]


# ── the registry ──────────────────────────────────────────────────────────


def test_a_token_fits_telegrams_callback_limit_and_stands_for_its_arguments() -> None:
    reg = notice_buttons.Registry()
    data = reg.issue("rc", pane_id="p" * 36, workspace_path="/a/very/long/workspace/path" * 4)
    assert data.startswith(notice_buttons.CALLBACK_PREFIX)
    assert len(data.encode("utf-8")) <= 64
    code, entry = reg.lookup(data)
    assert code == "rc" and entry is not None
    assert entry.args == {"pane_id": "p" * 36, "workspace_path": "/a/very/long/workspace/path" * 4}


def test_a_token_lives_at_least_a_day_then_expires() -> None:
    now = [1000.0]
    reg = notice_buttons.Registry(clock=lambda: now[0])
    data = reg.issue("rc", pane_id="x")
    assert notice_buttons.TTL_S >= 24 * 3600
    now[0] += 24 * 3600
    assert reg.lookup(data)[1] is not None
    now[0] += notice_buttons.TTL_S
    assert reg.lookup(data) == ("rc", None)


def test_a_token_names_one_action_only() -> None:
    reg = notice_buttons.Registry()
    data = reg.issue("rc", pane_id="x")
    forged = data.replace(":rc:", ":rk:")
    assert reg.lookup(forged) == ("rk", None)


# ── pressing ──────────────────────────────────────────────────────────────


async def test_the_user_in_a_direct_chat_runs_the_buttons_action(dm: Env) -> None:
    calls: list[dict[str, Any]] = []

    @notice_buttons.action("zz")
    async def _handler(manager, msg, args, lang) -> None:
        calls.append(args)
        await manager._reply(msg, "done")

    data = notice_buttons.REGISTRY.issue("zz", pane_id="p1")
    await press(dm, data)
    await press(dm, data)  # a notice button can be pressed again
    assert calls == [{"pane_id": "p1"}, {"pane_id": "p1"}]
    assert last(dm) == "done"
    assert dm.fake.delivered == []


async def test_a_press_from_someone_not_allowlisted_or_in_a_group_does_nothing(dm: Env) -> None:
    calls: list[dict[str, Any]] = []

    @notice_buttons.action("zz")
    async def _handler(manager, msg, args, lang) -> None:
        calls.append(args)

    data = notice_buttons.REGISTRY.issue("zz", pane_id="p1")
    sent = len(dm.tg.sent)
    await press(dm, data, direct=False)  # the fixture's group topic
    assert calls == []
    assert dm.fake.delivered == []
    assert len(dm.tg.sent) == sent


async def test_an_expired_button_says_so_and_sends_the_current_card_again(dm: Env) -> None:
    resent: list[str] = []

    async def refresh(manager, msg, lang) -> None:
        resent.append(lang)
        await manager._reply(msg, "current card", [notice_buttons.button(lang, "expired", "zz")])

    @notice_buttons.action("zz", refresh=refresh)
    async def _handler(manager, msg, args, lang) -> None:
        raise AssertionError("an expired token must not run")

    await press(dm, notice_buttons.CALLBACK_PREFIX + "zz:gone-token")
    assert notice_text.text("zh-TW", "expired") in dm.tg.texts()
    assert resent == ["zh-TW"]
    assert last(dm) == "current card" and len(card(dm, "current card")) == 1


async def test_an_expired_button_of_any_other_kind_still_answers(dm: Env) -> None:
    await press(dm, notice_buttons.CALLBACK_PREFIX + "qq:gone-token")
    assert last(dm) == notice_text.text("zh-TW", "expired")


async def test_a_failing_action_answers_instead_of_going_quiet(dm: Env) -> None:
    @notice_buttons.action("zz")
    async def _handler(manager, msg, args, lang) -> None:
        raise RuntimeError("boom")

    await press(dm, notice_buttons.REGISTRY.issue("zz"))
    assert last(dm) == notice_text.text("zh-TW", "failed")
