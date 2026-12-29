"""Pane rescue records and notices (plan_c798c5 C3)."""

from __future__ import annotations

import asyncio
import json
import os
import stat

import pytest

from agent_team_backend import agent_messaging, pane_rescue

_REAL_LANGUAGE = pane_rescue._language  # the fixture below stubs it


@pytest.fixture(autouse=True)
def _data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_TEAM_DATA_DIR", str(tmp_path))
    sent: dict[str, list] = {"commander": [], "chats": [], "buttons": []}

    async def to_commander(pane_id: str, text: str) -> None:
        sent["commander"].append((pane_id, text))

    async def to_chats(text: str, pane_id: str, workspace_path: str, buttons=None) -> None:
        sent["chats"].append((pane_id, text))
        sent["buttons"].append([label for label, _data in buttons or []])

    monkeypatch.setattr(pane_rescue, "_send_to_commander", to_commander)
    monkeypatch.setattr(pane_rescue, "_send_to_chats", to_chats)
    monkeypatch.setattr(pane_rescue, "_language", lambda: _async("zh-TW"))
    monkeypatch.setattr(pane_rescue, "_last_notice", {})
    monkeypatch.setattr(pane_rescue, "_last_told", {})
    return sent


async def _async(value):
    return value


def _entry(**over):
    base = {
        "at": 1_000, "trigger": "auto", "pane_id": "p1", "new_pane_id": None, "name": "發版準備-0255-續",
        "workspace_path": "/w", "agent_key": "claude", "problems": ["exited"], "problems_text": "CLI 已退出",
        "done": ["reopen"], "needs_user": [], "suggest_close": False, "missed_sent": 2, "ok": True, "reason": None,
    }
    base.update(over)
    return base


def test_every_rescue_is_kept_and_read_back_newest_first(tmp_path):
    asyncio.run(pane_rescue.record(_entry(at=1)))
    asyncio.run(pane_rescue.record(_entry(at=2, pane_id="p2", trigger="manual")))
    rows = pane_rescue.recent()
    assert [r["pane_id"] for r in rows] == ["p2", "p1"]
    path = tmp_path / pane_rescue.LOG_NAME
    if os.name != "nt":  # NTFS has no mode bits
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert json.loads(path.read_text(encoding="utf-8").splitlines()[0])["name"] == "發版準備-0255-續"


def test_recent_filters_by_workspace():
    asyncio.run(pane_rescue.record(_entry(workspace_path="/a")))
    asyncio.run(pane_rescue.record(_entry(workspace_path="/b")))
    assert [r["workspace_path"] for r in pane_rescue.recent(workspace_path="/a")] == ["/a"]


def test_an_automatic_rescue_tells_the_commander_and_the_chats(_data_dir):
    asyncio.run(pane_rescue.record(_entry()))
    assert len(_data_dir["commander"]) == 1 and len(_data_dir["chats"]) == 1
    text = _data_dir["chats"][0][1]
    assert "發版準備-0255-續" in text and "CLI 已退出" in text and "2" in text


def test_one_pane_is_told_about_once_a_minute(_data_dir):
    asyncio.run(pane_rescue.record(_entry()))
    asyncio.run(pane_rescue.record(_entry()))
    assert len(_data_dir["commander"]) == 1 and len(_data_dir["chats"]) == 1
    assert len(pane_rescue.recent()) == 2


def test_a_click_is_only_kept(_data_dir):
    asyncio.run(pane_rescue.record(_entry(trigger="manual")))
    asyncio.run(pane_rescue.record(_entry(trigger="agent")))
    assert _data_dir["commander"] == [] and _data_dir["chats"] == []


@pytest.mark.parametrize("over,key_word", [
    ({"ok": False, "done": [], "reason": "spawn-failed"}, "沒有成功"),
    ({"ok": False, "done": [], "needs_user": ["login-expired"], "problems_text": "登入過期"}, "需要你處理"),
    ({"done": [], "suggest_close": True, "missed_sent": 0}, "已完成"),
])
def test_the_notice_says_what_happened(_data_dir, over, key_word):
    asyncio.run(pane_rescue.record(_entry(**over)))
    assert key_word in _data_dir["chats"][0][1]


def test_the_log_is_trimmed_when_it_grows(monkeypatch, tmp_path):
    monkeypatch.setattr(pane_rescue, "MAX_BYTES", 2_000)
    for i in range(40):
        asyncio.run(pane_rescue.record(_entry(at=i, trigger="manual")))
    assert (tmp_path / pane_rescue.LOG_NAME).stat().st_size <= 2_000
    assert pane_rescue.recent(limit=1)[0]["at"] == 39


def test_a_rebuilt_pane_cannot_dodge_the_gap_by_its_new_id(_data_dir):
    asyncio.run(pane_rescue.record(_entry(pane_id="p1", new_pane_id="p2")))
    asyncio.run(pane_rescue.record(_entry(pane_id="p2", new_pane_id="p3")))
    assert len(_data_dir["commander"]) == 1


def test_old_gaps_are_dropped(_data_dir, monkeypatch):
    asyncio.run(pane_rescue.record(_entry(name="a")))
    clock = pane_rescue.time.monotonic() + pane_rescue.NOTICE_GAP_S + 1
    monkeypatch.setattr(pane_rescue.time, "monotonic", lambda: clock)
    asyncio.run(pane_rescue.record(_entry(name="b")))
    assert list(pane_rescue._last_notice) == ["/w\u0000b"]


def test_who_asked_for_it_is_kept(_data_dir):
    asyncio.run(pane_rescue.record(_entry(trigger="agent", by="Navide指揮")))
    assert pane_rescue.recent()[0]["by"] == "Navide指揮"


async def test_only_a_main_window_may_record_a_rescue(_data_dir):
    from tests.test_settings_ws_integration import _request, _session

    refused = await _request(_session(), "pane_rescue.record", _entry())
    assert refused["error"]["code"] == "FORBIDDEN"
    assert pane_rescue.recent() == [] and _data_dir["commander"] == []

    window = _session()
    window.navide_window = True
    window.ui_bus_ready = True
    window.window_id = "win-a-00000001"
    kept = await _request(window, "pane_rescue.record", _entry())
    assert kept["payload"]["ok"] is True
    assert len(pane_rescue.recent()) == 1


def test_the_reasons_are_in_the_notices_language_not_the_windows(_data_dir, monkeypatch):
    # 12-10 16:52: the window's own UI language wrote the reason, so a notice
    # could carry one language around another's words.
    monkeypatch.setattr(pane_rescue, "_language", lambda: _async("zh-TW"))
    asyncio.run(pane_rescue.record(_entry(
        problems=["queue-stuck", "hung-busy"], problems_text="Messages not delivered, No output for a long time",
    )))
    text = _data_dir["chats"][0][1]
    assert "訊息送不進去、很久沒有輸出" in text
    assert "Messages not delivered" not in text


def test_every_language_names_every_rescue_problem():
    from agent_team_backend.channels import quick_menu

    names = set(quick_menu.RESCUE_PROBLEMS[quick_menu.DEFAULT_LANGUAGE])
    assert set(quick_menu.RESCUE_PROBLEMS) == set(quick_menu.STRINGS)
    assert set(quick_menu.RESCUE_PROBLEM_SEPARATOR) == set(quick_menu.STRINGS)
    for lang, labels in quick_menu.RESCUE_PROBLEMS.items():
        assert set(labels) == names, lang


def test_a_pane_left_alone_for_the_other_one_says_so(_data_dir):
    asyncio.run(pane_rescue.record(_entry(
        name="摘要分析", problems=["exited", "open-elsewhere"], needs_user=["open-elsewhere"], ok=False, done=[])))
    assert _data_dir["chats"][0][1] == "分格「摘要分析」沒辦法接回：這段對話已經在另一個分格開著，請到那個分格繼續。"


def test_a_pane_the_user_brings_back_beside_it_keeps_its_own_reason():
    from agent_team_backend.channels import quick_menu

    assert quick_menu.rescue_problems_text("zh-TW", ["exited", "open-elsewhere"]) == "CLI 已退出"


def test_an_unknown_problem_falls_back_to_the_windows_text(_data_dir):
    asyncio.run(pane_rescue.record(_entry(problems=["something-new"], problems_text="新的原因")))
    assert "新的原因" in _data_dir["chats"][0][1]


def test_a_rescue_keeps_whether_its_continue_went_in():
    asyncio.run(pane_rescue.record(_entry(pane_id="sent", done=["leave-menu"], continued=True)))
    asyncio.run(pane_rescue.record(_entry(pane_id="not-sent", done=["leave-menu"], continued=False)))
    asyncio.run(pane_rescue.record(_entry(pane_id="no-menu")))
    rows = {r["pane_id"]: r for r in pane_rescue.recent()}
    assert rows["sent"]["continued"] is True
    assert rows["not-sent"]["continued"] is False
    # No continue was tried: nothing is claimed either way.
    assert rows["no-menu"]["continued"] is None


def test_the_notice_is_in_the_chat_language(monkeypatch):
    # The notice goes to the chats, so it follows Settings → Channels → "Chat message language".
    from agent_team_backend import channels

    class Manager:
        async def _lang(self) -> str:
            return "en-US"

    monkeypatch.setattr(channels, "get_manager", lambda: Manager())
    assert asyncio.run(_REAL_LANGUAGE()) == "en-US"


def test_a_pane_not_brought_back_offers_to_try_again_or_reclaim_it(_data_dir):
    from agent_team_backend.channels import notice_text

    asyncio.run(pane_rescue.record(_entry(name="a", ok=False, done=[], reason="spawn-failed")))
    asyncio.run(pane_rescue.record(_entry(name="b", done=[], suggest_close=True, missed_sent=0)))
    asyncio.run(pane_rescue.record(_entry(name="c")))
    t = lambda key: notice_text.text("zh-TW", key)  # noqa: E731
    assert _data_dir["buttons"] == [
        [t("rescue_again_button"), t("reclaim_button")],
        [t("rescue_button"), t("reclaim_button")],
        [],
    ]


async def test_a_pane_waiting_for_the_user_to_pick_its_conversation_is_told_without_buttons(_data_dir, monkeypatch):
    clock = [pane_rescue.time.monotonic()]
    monkeypatch.setattr(pane_rescue.time, "monotonic", lambda: clock[0])
    choosing = ["session-choice"]
    await pane_rescue.record(_entry(name="摘要分析", problems=choosing, needs_user=choosing, ok=False, done=[], missed_sent=0))
    assert _data_dir["chats"][0][1] == "⚠️ 分格「摘要分析」停住了（有較新的對話要選），需要你處理。"
    assert _data_dir["buttons"] == [[]]
    clock[0] += pane_rescue.NOTICE_GAP_S + 1
    late = ["session-not-switched"]
    await pane_rescue.record(_entry(name="摘要分析", problems=late, needs_user=late, ok=False, done=[], missed_sent=0))
    assert _data_dir["chats"][1][1] == "⚠️ 分格「摘要分析」停住了（選好的對話還沒換過去，有訊息在排隊），需要你處理。"
    assert _data_dir["buttons"] == [[], []]


def test_a_pane_left_after_two_tries_says_why_it_is_left(_data_dir):
    asyncio.run(pane_rescue.record(_entry(name="a", ok=False, done=[], missed_sent=0, reason="backed-off")))
    text = _data_dir["chats"][0][1]
    assert text.startswith("⚠️ 分格「a」30 分鐘內已自動接回 2 次又停住（") and "先不再自動接回" in text


def test_a_cli_that_never_printed_offers_no_button(_data_dir):
    from agent_team_backend.channels import notice_text

    silent = {"problems": ["hung-busy"], "done": [], "missed_sent": 0, "ok": False}
    asyncio.run(pane_rescue.record(_entry(name="a", needs_user=["hung-busy"], reason="needs-user", **silent)))
    # Quiet in the middle of a turn: another try can still help there.
    asyncio.run(pane_rescue.record(_entry(name="b", reason="backed-off", **silent)))
    t = lambda key: notice_text.text("zh-TW", key)  # noqa: E731
    assert _data_dir["buttons"] == [[], [t("rescue_again_button"), t("reclaim_button")]]


async def test_the_same_user_only_finding_is_not_told_again_for_half_an_hour(_data_dir, monkeypatch):
    # 12-17: reclaimed, woken by a message, back on the resume menu under a new
    # pane id, told again every time: the user saw it as an endless loop.
    clock = [pane_rescue.time.monotonic()]
    monkeypatch.setattr(pane_rescue.time, "monotonic", lambda: clock[0])
    menu = {"problems": ["resume-menu"], "needs_user": ["resume-menu"], "ok": False, "done": []}
    await pane_rescue.record(_entry(pane_id="p1", **menu))
    clock[0] += pane_rescue.NOTICE_GAP_S + 1
    await pane_rescue.record(_entry(pane_id="p2", **menu))  # woken again under a new id
    assert len(_data_dir["chats"]) == 1 and len(_data_dir["commander"]) == 1
    clock[0] += pane_rescue.NOTICE_GAP_S + 1
    await pane_rescue.record(_entry(pane_id="p3", problems=["login-expired"], needs_user=["login-expired"],
                                    ok=False, done=[]))  # a different finding: told at once
    assert len(_data_dir["chats"]) == 2
    clock[0] += pane_rescue.RETELL_GAP_S + 1
    await pane_rescue.record(_entry(pane_id="p4", **menu))  # half an hour on: told again
    assert len(_data_dir["chats"]) == 3


async def test_the_notice_names_the_pane_by_the_name_it_is_messaged_by(_data_dir):
    """Two panes of one conversation share a title; only one can hold it as its address. The
    title in the notice sent the reader to the other pane."""
    agent_messaging._reset_for_test()
    try:
        agent_messaging.register("old-1", "執行-1225", "/ws", "claude", realized=False)
        agent_messaging.register("new-2", "執行-1226", "/ws", "claude")
        row = await pane_rescue.record(_entry(pane_id="gone-0", new_pane_id="new-2", name="執行-1225"))
    finally:
        agent_messaging._reset_for_test()
    assert row["name"] == "執行-1226"
    assert "執行-1226" in _data_dir["commander"][0][1] and "執行-1225" not in _data_dir["commander"][0][1]


async def test_a_pane_that_came_back_is_still_told_every_time(_data_dir, monkeypatch):
    clock = [pane_rescue.time.monotonic()]
    monkeypatch.setattr(pane_rescue.time, "monotonic", lambda: clock[0])
    await pane_rescue.record(_entry())
    clock[0] += pane_rescue.NOTICE_GAP_S + 1
    await pane_rescue.record(_entry())
    assert len(_data_dir["chats"]) == 2
