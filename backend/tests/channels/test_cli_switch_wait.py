"""A switch that still waits for its old CLI's handoff: one message in each chat bound to the
pane, with Cancel in a direct chat, which goes as soon as there is nothing left to cancel."""

from __future__ import annotations

import asyncio
import dataclasses
from typing import Any

import pytest

from agent_team_backend.channels import cli_menu, manager
from agent_team_backend.channels.base import Location

from .test_manager import Env, env, fast_timers  # noqa: F401 — fixtures

ZH = "zh-TW"


@pytest.fixture
async def direct(env: Env) -> Env:
    """pane-1 driven from a direct chat; ``env.stopped`` has the switches called off."""
    await env.inbound("/cli", direct=True)
    env.tg.menus.clear()
    env.tg.sent.clear()
    env.stopped = []
    env.too_late = False

    def cancel(pane_id: str, run: str) -> bool:
        env.stopped.append(run)
        return not env.too_late

    env.m._seams.cancel_switch = cancel
    return env


async def _writing(env: Env, pane_id: str = "pane-1", run: str = "s1") -> int:
    return await env.m.notify_switch_writing(run, pane_id, "worker", "Claude Code", "Codex")


def _button(env: Env) -> str:
    return env.tg.menus[-1][2][0][0][1]


async def _press(env: Env, data: str, **kw: Any) -> None:
    await env.inbound("", callback=data, direct=True, **kw)
    await asyncio.sleep(0.05)  # it goes past the chat's queue, which is all inbound() waits for


async def test_the_chat_hears_once_what_is_waited_for_with_cancel(direct: Env) -> None:
    assert await _writing(direct) == 1
    (_, body, rows), = direct.tg.menus
    assert body == "⏳ 分格「worker」還在等 Claude Code 寫交接，寫好才會切換到 Codex。要停止切換就按取消。"
    assert [[label for label, _ in row] for row in rows] == [[cli_menu.text(ZH, "cancel")]]
    assert len(_button(direct).encode()) <= 64 and direct.tg.sent == []


async def test_cancel_calls_the_switch_off_and_counts_once(direct: Env) -> None:
    await _writing(direct)
    data = _button(direct)
    await _press(direct, data)
    await _press(direct, data)
    await direct.m.switch_written("s1", cancelled=True)
    await direct.m.switch_over("s1", {"ok": False, "error_code": "switch-cancelled"})
    await _press(direct, data)
    assert direct.stopped == ["s1"] and direct.tg.sent == []
    assert [(text, rows) for _, text, rows in direct.tg.menu_edits] == [(cli_menu.text(ZH, "cancelled"), [])]


async def test_cancelled_at_the_computer_the_chat_hears_it(direct: Env) -> None:
    await _writing(direct)
    await direct.m.switch_written("s1", cancelled=True)
    assert [(text, rows) for _, text, rows in direct.tg.menu_edits] == [(cli_menu.text(ZH, "cancelled"), [])]


async def test_cancel_goes_once_the_switch_is_under_way(direct: Env) -> None:
    await _writing(direct)
    data = _button(direct)
    await direct.m.switch_written("s1")
    assert direct.tg.menu_edits[-1][1:] == (cli_menu.text(ZH, "working", label="Codex"), [])
    await _press(direct, data)
    assert direct.stopped == [] and direct.tg.texts() == [cli_menu.reason(ZH, "switch-in-progress")]
    await direct.m.switch_over("s1", {"ok": True})
    assert direct.tg.menu_edits[-1][1:] == (cli_menu.text(ZH, "done", label="Codex"), [])


async def test_a_press_that_came_too_late_never_says_cancelled(direct: Env) -> None:
    await _writing(direct)
    direct.too_late = True
    await _press(direct, _button(direct))
    assert direct.stopped == ["s1"] and direct.tg.menu_edits == []
    assert direct.tg.texts() == [cli_menu.reason(ZH, "switch-in-progress")]


async def test_one_not_finished_in_time_is_told_so(direct: Env) -> None:
    await _writing(direct)
    await direct.m.switch_written("s1")
    await direct.m.switch_over("s1", {"ok": False, "error_code": "pane-busy", "still_writing": True})
    assert direct.tg.menu_edits[-1][1:] == ("沒辦法切換：Claude Code 還沒寫完交接，稍後再試", [])


async def test_the_wait_ending_while_the_message_goes_out_leaves_no_button(direct: Env) -> None:
    inner = direct.tg.send_menu

    async def slow(*a: Any) -> str:
        sent = await inner(*a)
        await direct.m.switch_written("s1")
        await direct.m.switch_over("s1", {"ok": True})
        return sent

    direct.tg.send_menu = slow
    await _writing(direct)
    assert direct.tg.menu_edits[-1][1:] == (cli_menu.text(ZH, "done", label="Codex"), [])


async def test_cancel_gets_through_while_the_chat_waits_for_that_very_switch(direct: Env) -> None:
    called_off = asyncio.Event()

    async def switch(pane_id: str, agent_key: str, who: str) -> dict[str, Any]:
        await direct.m.notify_switch_writing("s1", pane_id, "worker", "Claude Code", "Codex")
        await called_off.wait()
        await direct.m.switch_written("s1", cancelled=True)
        out = {"ok": False, "error_code": "switch-cancelled"}
        await direct.m.switch_over("s1", out)
        return out

    direct.m._seams.cli_labels = lambda: {"claude": "Claude Code", "codex": "Codex"}
    direct.m._seams.switch_cli = switch
    direct.m._seams.cancel_switch = lambda pane_id, run: called_off.set() is None
    await direct.inbound("/cli codex", direct=True, wait=False)
    async with asyncio.timeout(5):
        while not direct.tg.menus:
            await asyncio.sleep(0)
        await _press(direct, _button(direct))
    said = [text for text in direct.tg.texts() if cli_menu.text(ZH, "working", label="Codex") != text]
    assert said == [] and [text for _, text, _ in direct.tg.menu_edits] == [cli_menu.text(ZH, "cancelled")]


async def test_only_chats_bound_to_the_pane_hear_it(direct: Env) -> None:
    direct.store.bind("pane-2", Location("telegram", "default", "-200", "", "other"))
    assert await _writing(direct, "pane-9") == 0 and direct.tg.menus == [] and direct.tg.sent == []
    assert await _writing(direct) == 1 and direct.tg.menus[-1][0].chat_id == "-100"


async def test_a_group_hears_it_without_a_button(env: Env) -> None:
    await env.inbound("/cli")
    env.tg.sent.clear()
    assert await _writing(env) == 1
    assert env.tg.menus == [] and env.tg.texts() == ["⏳ 分格「worker」還在等 Claude Code 寫交接，寫好才會切換到 Codex。"]


async def test_someone_not_allowed_cannot_press_it(direct: Env) -> None:
    await _writing(direct)
    await _press(direct, _button(direct), sender="8")
    assert direct.stopped == [] and direct.tg.menu_edits == []


async def test_another_switch_of_the_pane_leaves_the_waiting_one_alone(direct: Env) -> None:
    await _writing(direct)
    await direct.m.switch_over("s2", {"ok": False, "error_code": "same-cli"})
    assert direct.tg.menu_edits == []
    await _press(direct, _button(direct))
    assert direct.stopped == ["s1"]


async def test_a_new_switch_is_not_taken_for_the_cancelled_one_before_it(direct: Env) -> None:
    await _writing(direct)
    old = _button(direct)
    await _press(direct, old)
    await _writing(direct, run="s2")
    await _press(direct, old)
    assert direct.stopped == ["s1"] and len(direct.tg.menu_edits) == 1  # the new one still waits, with its button
    await _press(direct, _button(direct))
    assert direct.stopped == ["s1", "s2"]


@pytest.mark.parametrize("moved_to", ["", "pane-2"])
async def test_a_chat_no_longer_on_the_pane_cannot_cancel(direct: Env, moved_to: str) -> None:
    await _writing(direct)
    direct.store.unbind("pane-1")
    if moved_to:
        direct.store.bind(moved_to, Location("telegram", "default", "-100", "50", "api"))
    await _press(direct, _button(direct))
    assert direct.stopped == [] and direct.tg.texts() == [cli_menu.text(ZH, "expired")]


def _switches(env: Env, *steps: Any) -> None:
    """/cli runs ``steps``, then answers with the last one's result."""
    async def switch(pane_id: str, agent_key: str, who: str) -> dict[str, Any]:
        out: Any = None
        for step in steps:
            out = await step()
        return out

    env.m._seams.cli_labels = lambda: {"claude": "Claude Code", "codex": "Codex"}
    env.m._seams.switch_cli = switch


CANCELLED = {"ok": False, "error_code": "switch-cancelled"}


async def _called_off(env: Env) -> dict[str, Any]:
    await env.m.switch_written("s1", cancelled=True)
    await env.m.switch_over("s1", CANCELLED)
    return CANCELLED


async def test_a_chat_without_buttons_that_asked_hears_that_it_was_cancelled_elsewhere(
        direct: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(direct.tg, "capabilities", dataclasses.replace(direct.tg.capabilities, buttons=False))
    _switches(direct, lambda: _writing(direct), lambda: _called_off(direct))
    await direct.inbound("/cli codex", direct=True)
    assert any("還在等 Claude Code" in t for t in direct.tg.texts()) and direct.tg.menus == []
    assert direct.tg.texts().count(cli_menu.text(ZH, "cancelled")) == 1


async def test_the_chat_that_asked_hears_it_though_the_waiting_message_failed(direct: Env) -> None:
    direct.tg.fail_menus = True
    _switches(direct, lambda: _writing(direct), lambda: _called_off(direct))
    await direct.inbound("/cli codex", direct=True)
    assert direct.tg.texts().count(cli_menu.text(ZH, "cancelled")) == 1 and direct.tg.menu_edits == []


async def test_cancelled_before_the_chats_were_told_the_chat_that_asked_hears_it(direct: Env) -> None:
    _switches(direct, lambda: _called_off(direct))
    await direct.inbound("/cli codex", direct=True)
    assert direct.tg.texts().count(cli_menu.text(ZH, "cancelled")) == 1


async def test_the_chat_that_asked_hears_the_end_once_whoever_else_tries_meanwhile(direct: Env) -> None:
    # A pane has one chat; it is moved to a second one while the first one's switch runs.
    env = direct
    env.store.add_allow("telegram", "8", "bob", 1)
    first = True

    async def switch(pane_id: str, agent_key: str, who: str) -> dict[str, Any]:
        nonlocal first
        if not first:
            return {"ok": False, "error_code": "switch-in-progress"}
        first = False
        env.store.bind("pane-1", Location("telegram", "default", "-200", "", "other"))
        await env.inbound("/cli codex", sender="8", chat="-200", thread="", direct=True, wait=False)
        async with asyncio.timeout(5):
            while not any(cli_menu.reason(ZH, "switch-in-progress") in t for t in env.tg.texts()):
                await asyncio.sleep(0)
        await _writing(env)
        await env.m.switch_written("s1")
        await env.m.switch_over("s1", {"ok": True})
        return {"ok": True}

    env.m._seams.cli_labels = lambda: {"claude": "Claude Code", "codex": "Codex"}
    env.m._seams.switch_cli = switch
    await env.inbound("/cli codex", direct=True)
    done, chat_of = cli_menu.text(ZH, "done", label="Codex"), {f"menu{i}": m[0].chat_id for i, m in enumerate(env.tg.menus, 1)}
    told = [loc.chat_id for loc, text in env.tg.sent if text == done]
    told += [chat_of[mid] for mid, text, _ in env.tg.menu_edits if text == done]
    assert sorted(told) == ["-100", "-200"]


async def test_whether_any_chat_was_told_is_answered(direct: Env) -> None:
    inner, heard = direct.tg.send_menu, []

    async def send_menu(*a: Any) -> str:
        heard.append(direct.m.switch_heard("s1"))  # on its way counts too
        return await inner(*a)

    direct.tg.send_menu = send_menu
    await _writing(direct)
    assert heard == [True] and direct.m.switch_heard("s1") is True and direct.m.switch_heard("s2") is False
    await direct.m.switch_over("s1", {"ok": True})
    assert direct.m.switch_heard("s1") is False


async def test_none_told_or_a_cancelled_one_is_not_heard(direct: Env) -> None:
    direct.tg.fail_menus = True
    await _writing(direct)
    assert direct.m.switch_heard("s1") is False
    direct.tg.fail_menus = False
    await _writing(direct, run="s2")
    await direct.m.switch_written("s2", cancelled=True)
    assert direct.m.switch_heard("s2") is False


async def test_a_waiting_message_that_never_goes_out_does_not_hold_the_answer(
        direct: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(manager, "CANCEL_TOLD_S", 0.05)
    writing: list[asyncio.Task[Any]] = []
    going_out = asyncio.Event()

    async def stuck(*a: Any) -> str:
        going_out.set()
        await asyncio.Event().wait()
        return ""

    async def tell() -> None:
        writing.append(asyncio.create_task(_writing(direct)))
        await going_out.wait()

    direct.tg.send_menu = stuck
    _switches(direct, tell, lambda: _called_off(direct))
    try:
        async with asyncio.timeout(3):
            await direct.inbound("/cli codex", direct=True)
        assert direct.tg.texts().count(cli_menu.text(ZH, "cancelled")) == 1
    finally:
        writing[0].cancel()
