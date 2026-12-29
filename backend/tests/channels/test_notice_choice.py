"""Picking a pane's conversation from the chat: the notice's two buttons, what a press
does through the window, and what it says. Fake adapters and window; no real bot."""

from __future__ import annotations

from typing import Any

import pytest

from agent_team_backend import pane_rescue
from agent_team_backend.channels import notice_actions, notice_buttons, notice_text
from agent_team_backend.channels.base import Location
from agent_team_backend.channels.manager import _bot_key, _local_reset

from .test_manager import Env, env, fast_timers  # noqa: F401 — pytest fixtures
from .test_notice_buttons import ME, _Held, card, dm, fresh_registry, held, labels, last, press, window  # noqa: F401

AT = "2026-03-04T10:00:00.000Z"
PLAIN = "⚠️ 分格「api」停住了（有較新的對話要選），需要你處理。"


@pytest.fixture(autouse=True)
def _fresh(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("AGENT_TEAM_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(pane_rescue, "_last_notice", {})
    monkeypatch.setattr(pane_rescue, "_last_told", {})
    monkeypatch.setattr(notice_actions, "_choice_waiting", {})
    monkeypatch.setattr(_Held, "name", "api", raising=False)
    monkeypatch.setattr(_Held, "spawned_by", "", raising=False)


def _chat_of(e: Env, chat: str, sender: str) -> None:
    e.store.remember_chat("telegram", _bot_key(e.tg), chat, "x", "direct", False, 1, sender_id=sender)


async def _told(e: Env, **over: Any) -> str:
    await pane_rescue.record({
        "trigger": "auto", "pane_id": "pane-dm", "name": "api", "workspace_path": "/ws", "ok": False,
        "problems": ["session-choice"], "needs_user": ["session-choice"],
        "newer_choice": {"current": "old", "newer": "new", "last_at": AT}, **over})
    return last(e)


async def _buttons(e: Env) -> tuple[str, str]:
    _chat_of(e, ME, ME)
    take, keep = (data for _label, data in card(e, await _told(e)))
    return take, keep


def _answers(window: dict[str, Any], **result: Any) -> None:
    window["answers"]["ui.pane.chooseConversation"] = {"ok": True, "result": result}


async def test_the_notice_says_when_the_newer_one_was_written_to_and_carries_both_answers(dm: Env, window, held) -> None:
    _chat_of(dm, ME, ME)
    text = await _told(dm)
    assert text == f"{PLAIN}\n較新那段最後更新：{_local_reset(AT)}"
    assert labels(dm, text) == ["接回這段", "維持現在"]


@pytest.mark.parametrize("over", [{"newer_choice": None}, {"newer_choice": {"current": "old", "newer": ""}}])
async def test_with_more_than_one_to_pick_from_only_the_notice_goes(dm: Env, window, held, over) -> None:
    _chat_of(dm, ME, ME)
    text = await _told(dm, **over)
    assert text == PLAIN and labels(dm, text) == []


@pytest.mark.parametrize("mine, other", [("", None), (ME, "8"), (ME, "")])
async def test_chats_of_more_than_one_person_or_nobody_known_get_no_buttons(dm: Env, window, held, mine, other) -> None:
    _chat_of(dm, ME, mine)
    if other is not None:
        _chat_of(dm, "8", other)
        dm.store.bind("pane-dm2", Location("telegram", "default", "8", "", "x"), verbosity="full")
        dm.fake.agents["pane-dm2"] = "claude"
        dm.m._seams.pane_workspace = lambda _pane: "/ws"
    text = await _told(dm)
    assert text == PLAIN and labels(dm, text) == []


@pytest.mark.parametrize("keep", [False, True])
async def test_a_press_asks_the_window_about_the_pane_as_it_is_called_now(dm: Env, window, held, keep) -> None:
    pressed = (await _buttons(dm))[keep]
    held["pane-dm"] = _Held("pane-now", True)
    _answers(window, result="kept" if keep else "moved", paneId="pane-now")
    await press(dm, pressed)
    assert window["asked"][-1] == {
        "workspace_path": "/ws", "action": "ui.pane.chooseConversation", "route_pane_id": "pane-now", "caller": "host",
        "args": {"paneId": "pane-now", "currentSessionId": "old", "newerSessionId": "new", "keep": keep}}
    assert last(dm) == ("分格「api」維持現在這段。" if keep else "✅ 分格「api」已接回。")
    assert notice_buttons.REGISTRY.lookup(pressed)[1] is None


@pytest.mark.parametrize("result, text", [
    ("chosen", "分格「api」已經選好了，不用再選。"), ("more", "分格「api」又有別的較新對話，請到電腦上選。")])
async def test_an_answer_that_no_longer_fits_changes_nothing_and_says_why(dm: Env, window, held, result, text) -> None:
    take, _keep = await _buttons(dm)
    _answers(window, result=result)
    await press(dm, take)
    assert last(dm) == text and notice_buttons.REGISTRY.lookup(take)[1] is None


@pytest.mark.parametrize("result, key", [("held", "open_failed_elsewhere"), ("failed", "failed"), (None, "no_window")])
async def test_one_that_did_not_work_leaves_both_buttons(dm: Env, window, held, result, key) -> None:
    take, keep = await _buttons(dm)
    if result:
        _answers(window, result=result)
    await press(dm, take)
    assert last(dm) == notice_text.text("zh-TW", key, pane="api")
    assert all(notice_buttons.REGISTRY.lookup(data)[1] is not None for data in (take, keep))


async def test_told_to_wait_it_hears_once_when_the_pane_has_changed_over(dm: Env, window, held) -> None:
    take, _keep = await _buttons(dm)
    _answers(window, result="waiting", paneId="pane-dm")
    await press(dm, take)
    waiting = "分格「api」忙完後會自動換過去。"
    assert last(dm) == waiting
    await notice_actions.choice_taken("other", "other-2", "new")
    assert last(dm) == waiting
    held["pane-dm"] = _Held("pane-3", True)  # restarted twice meanwhile
    await notice_actions.choice_taken("pane-2", "pane-3", "new")
    assert last(dm) == "✅ 分格「api」已接回。"
    sent = len(dm.tg.texts())
    await notice_actions.choice_taken("pane-2", "pane-3", "new")
    assert len(dm.tg.texts()) == sent


async def test_one_moved_at_once_is_not_told_twice(dm: Env, window, held) -> None:
    take, _keep = await _buttons(dm)
    _answers(window, result="moved", paneId="pane-dm")
    await press(dm, take)
    sent = len(dm.tg.texts())
    await notice_actions.choice_taken("pane-dm", "pane-2", "new")
    assert len(dm.tg.texts()) == sent


@pytest.mark.parametrize("main", [True, False])
async def test_only_a_main_window_may_say_a_pane_has_changed_over(monkeypatch, main) -> None:
    from agent_team_backend import app, ws_handlers

    told: list[tuple[str, ...]] = []
    sent: list[dict[str, Any]] = []

    async def taken(*ids: str) -> None:
        told.append(ids)

    class Window:
        async def send_json(self, message: dict[str, Any]) -> None:
            sent.append(message)

    monkeypatch.setattr(notice_actions, "choice_taken", taken)
    monkeypatch.setattr(app, "is_main_window", lambda _session: main)
    await ws_handlers.pane_choice_taken(Window(), "1", "pane.choice_taken", {
        "workspace_path": "/ws", "old_pane_id": "a", "pane_id": "b", "session_id": "new"})
    assert told == ([("a", "b", "new")] if main else [])
    assert sent[0]["ok"] is main


async def test_a_card_that_does_not_go_out_is_kept_as_words_only(dm: Env, window, held, monkeypatch) -> None:
    _chat_of(dm, ME, ME)
    kept: list[str] = []

    async def fails(*_a: Any, **_k: Any) -> None:
        raise OSError("made up")

    monkeypatch.setattr(dm.m.mirror, "send", fails)
    monkeypatch.setattr(dm.m.outbound, "keep", lambda _loc, text, **_k: kept.append(text))
    await pane_rescue.record({
        "trigger": "auto", "pane_id": "pane-dm", "name": "api", "workspace_path": "/ws", "ok": False,
        "problems": ["session-choice"], "needs_user": ["session-choice"],
        "newer_choice": {"current": "old", "newer": "new", "last_at": AT}})
    assert kept == [PLAIN]


async def test_a_text_missing_in_the_users_language_goes_out_in_english(dm: Env, window, held, monkeypatch) -> None:
    for key in ("choice_last_at", "choice_take_button"):
        monkeypatch.delitem(notice_text.STRINGS["zh-TW"], key)
    _chat_of(dm, ME, ME)
    text = await _told(dm)
    assert text == f"{PLAIN}\nThe newer one was last updated: {_local_reset(AT)}"
    assert labels(dm, text) == ["Continue this one", "維持現在"]


def test_the_buttons_outlive_a_restart_and_every_text_is_in_every_language() -> None:
    assert "cs" in notice_buttons.PERSISTED
    for lang, texts in notice_text.STRINGS.items():
        for key in ("take_button", "keep_button", "last_at", "waiting", "kept", "chosen", "more"):
            assert f"choice_{key}" in texts, (lang, key)


async def test_an_agent_may_not_pick_for_the_user() -> None:
    from agent_team_backend.mcp_server import server as mcp

    refused = mcp._human_only_refusal("ui.pane.chooseConversation", {"paneId": "p", "keep": True})
    assert refused is not None and refused["ok"] is False
    assert "ui.pane.chooseConversation" in mcp._UI_INVOKE_SLOW_ACTIONS
