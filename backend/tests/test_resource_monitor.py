"""Machine memory pressure levels and the interface R2/R3 build on (resource_monitor).

2026-11-29: memory and swap ran out, macOS suspended Navide's main process,
and nothing in Navide had seen it coming (plan mac-1129_572d9a, S1).
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from agent_team_backend import resource_monitor as rm
from agent_team_backend import prompt_skills


async def _app_lang(ui_settings: Any) -> str:
    """The fake manager's chat language: none chosen, so the App's."""
    return prompt_skills.language(await ui_settings())


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    rm._reset_for_tests()
    sent: list[dict[str, Any]] = []

    async def fake_broadcast(event: dict[str, Any]) -> None:
        sent.append(event)

    monkeypatch.setattr(rm, "_broadcast", fake_broadcast)
    rm._sent = sent  # type: ignore[attr-defined]
    yield
    rm._reset_for_tests()


def test_level_is_normal_before_any_reading() -> None:
    assert rm.current_level() == rm.NORMAL
    assert rm.current()["sample"] is None


def test_a_level_change_tells_listeners_and_windows_once() -> None:
    seen: list[tuple[str, str]] = []

    async def on_change(level: str, previous: str, sample: dict | None) -> None:
        seen.append((level, previous))

    rm.add_listener(on_change)
    sample = rm.Sample(pressure="critical", available_bytes=71 << 20)
    asyncio.run(rm._set_level(rm.CRITICAL, sample, now=10.0))
    asyncio.run(rm._set_level(rm.CRITICAL, sample, now=25.0))  # unchanged: no second event
    assert seen == [(rm.CRITICAL, rm.NORMAL)]
    events = rm._sent  # type: ignore[attr-defined]
    assert [e["type"] for e in events] == ["resource.level_changed"]
    assert events[0]["payload"]["level"] == rm.CRITICAL
    assert events[0]["payload"]["sample"]["available_bytes"] == 71 << 20
    assert rm.current_level() == rm.CRITICAL
    assert rm.current()["since"] == 10.0


def test_a_failing_listener_does_not_silence_the_others() -> None:
    seen: list[str] = []

    def bad(*_a: Any) -> None:
        raise RuntimeError("boom")

    rm.add_listener(bad)
    rm.add_listener(lambda level, _p, _s: seen.append(level))
    asyncio.run(rm._set_level(rm.WARNING, None))
    assert seen == [rm.WARNING]


def test_unsubscribe_stops_the_listener() -> None:
    seen: list[str] = []
    remove = rm.add_listener(lambda level, _p, _s: seen.append(level))
    remove()
    asyncio.run(rm._set_level(rm.WARNING, None))
    assert seen == []


def test_reclaim_idle_without_r2_is_unavailable_and_then_delegates() -> None:
    assert asyncio.run(rm.reclaim_idle("chat")) == {"ok": False, "reclaimed": 0, "names": [], "skipped": [],
                                                     "error": "unavailable"}

    async def reclaim(source: str) -> dict[str, Any]:
        return {"ok": True, "reclaimed": [f"from-{source}"]}

    rm.set_reclaim_idle(reclaim)
    assert asyncio.run(rm.reclaim_idle("chat")) == {"ok": True, "reclaimed": ["from-chat"]}


def test_reclaimable_panes_are_heaviest_first_and_never_raise() -> None:
    rm.set_reclaimable(lambda: [{"pane_id": "a", "name": "a", "bytes": 1}, {"pane_id": "b", "name": "b", "bytes": 9}])
    assert [r["pane_id"] for r in rm.reclaimable_panes()] == ["b", "a"]

    def broken() -> list[dict[str, Any]]:
        raise RuntimeError("boom")

    rm.set_reclaimable(broken)
    assert rm.reclaimable_panes() == []


# ---- classification ----------------------------------------------------------

GB = 1 << 30


def _sample(**kw: Any) -> rm.Sample:
    return rm.Sample(**{"total_bytes": 32 * GB, **kw})


def test_classify_takes_the_worse_of_the_kernel_and_the_available_share() -> None:
    assert rm.classify(_sample(pressure="normal", available_bytes=16 * GB)) == rm.NORMAL
    assert rm.classify(_sample(pressure="warning", available_bytes=16 * GB)) == rm.WARNING
    assert rm.classify(_sample(pressure="critical", available_bytes=16 * GB)) == rm.CRITICAL
    # 11-29 00:30 and 00:40: 0.6 GB, then 71 MB of 32 GB left.
    assert rm.classify(_sample(pressure="normal", available_bytes=600 << 20)) == rm.CRITICAL
    assert rm.classify(_sample(pressure=None, available_bytes=71 << 20)) == rm.CRITICAL
    assert rm.classify(_sample(pressure=None, available_bytes=4 * GB)) == rm.WARNING
    assert rm.classify(rm.Sample()) == rm.NORMAL  # a platform that answers nothing


def _settings(**over: Any) -> dict[str, Any]:
    return {**over}


def test_a_rise_is_immediate_and_a_fall_needs_two_readings(monkeypatch) -> None:
    monkeypatch.setattr(rm, "_on_critical", _noop_critical)
    low = {"pressure": "normal", "total_bytes": 32 * GB, "available_bytes": 16 * GB}
    crit = {"pressure": "critical", "total_bytes": 32 * GB, "available_bytes": 16 * GB}
    asyncio.run(rm.tick(crit, _settings()))
    assert rm.current_level() == rm.CRITICAL
    asyncio.run(rm.tick(low, _settings()))
    assert rm.current_level() == rm.CRITICAL
    asyncio.run(rm.tick(low, _settings()))
    assert rm.current_level() == rm.NORMAL


async def _noop_critical(*_a: Any) -> None:
    return None


def test_turning_the_monitor_off_reads_nothing_and_reports_normal(monkeypatch) -> None:
    monkeypatch.setattr(rm, "_on_critical", _noop_critical)
    read: list[int] = []
    monkeypatch.setattr(rm.osplat, "read_memory_pressure", lambda: read.append(1) or {"pressure": "critical"})
    asyncio.run(rm.tick(None, _settings()))
    assert rm.current_level() == rm.CRITICAL
    asyncio.run(rm.tick(None, {rm.MONITOR_KEY: False}))
    assert rm.current_level() == rm.NORMAL and rm.current()["enabled"] is False
    assert read == [1]


# ---- a turn to critical: snapshot (S7) and chat (S5) ---------------------------


def _watch(monkeypatch) -> list[str]:
    calls: list[str] = []

    async def snap(sample: rm.Sample, panes: list, now: float) -> None:
        calls.append("snapshot")

    async def alert(sample: rm.Sample, panes: list) -> None:
        calls.append(f"alert:{[p['name'] for p in panes]}")

    monkeypatch.setattr(rm, "_snapshot", snap)
    monkeypatch.setattr(rm, "_alert", alert)
    monkeypatch.setattr(rm, "pane_usage", lambda: [{"pane_id": "p", "name": "big", "bytes": GB}])
    return calls


CRIT = {"pressure": "critical", "total_bytes": 32 * GB, "available_bytes": GB}
WARN = {"pressure": "warning", "total_bytes": 32 * GB, "available_bytes": 4 * GB}
LOW = {"pressure": "normal", "total_bytes": 32 * GB, "available_bytes": 16 * GB}


def test_a_turn_to_critical_snapshots_and_alerts(monkeypatch) -> None:
    calls = _watch(monkeypatch)
    asyncio.run(rm.tick(CRIT, {}, now=1_000.0))
    assert calls == ["snapshot", "alert:['big']"]


def test_critical_that_lasts_or_dips_to_warning_is_told_once_however_long(monkeypatch) -> None:
    # 12-17 (the user's pick b): the card was sent again every 30 minutes while memory
    # hovered around critical. Once, until memory is back to normal.
    calls = _watch(monkeypatch)
    asyncio.run(rm.tick(CRIT, {}, now=1_000.0))
    now = 1_000.0
    for _ in range(6):  # three hours of critical, dipping to warning and back
        now += 30 * 60.0
        asyncio.run(rm.tick(CRIT, {}, now=now))
        for _ in range(2):
            asyncio.run(rm.tick(WARN, {}, now=now))
        assert rm.current_level() == rm.WARNING
        asyncio.run(rm.tick(CRIT, {}, now=now + 1))
    assert calls.count("alert:['big']") == 1
    assert calls.count("snapshot") == 7  # the snapshot keeps its own five-minute window


def test_critical_again_after_memory_was_normal_is_told_again_once_half_an_hour_passed(monkeypatch) -> None:
    calls = _watch(monkeypatch)
    off = {rm.SNAPSHOT_KEY: False}
    asyncio.run(rm.tick(CRIT, off, now=1_000.0))
    asyncio.run(rm.tick(LOW, off, now=1_015.0))
    assert rm.current_level() == rm.CRITICAL  # one reading is not a recovery
    for _ in range(2):
        asyncio.run(rm.tick(LOW, off, now=1_030.0))
    assert rm.current_level() == rm.NORMAL
    asyncio.run(rm.tick(CRIT, off, now=1_060.0))  # a new stretch, but within the half hour
    assert calls == ["alert:['big']"]
    for _ in range(2):
        asyncio.run(rm.tick(LOW, off, now=1_100.0))
    asyncio.run(rm.tick(CRIT, off, now=1_000.0 + rm.ALERT_EVERY_S))
    assert calls == ["alert:['big']", "alert:['big']"]


def test_memory_flapping_between_normal_and_critical_for_an_hour_sends_at_most_two(monkeypatch) -> None:
    # 12-17: the machine sat at the edge. Every 30 s: critical, then two normal
    # readings (a recovery), for an hour. Never more than 0.2.57 sent.
    calls = _watch(monkeypatch)
    off = {rm.SNAPSHOT_KEY: False}
    for step in range(120):
        t = 1_000.0 + step * 30.0
        asyncio.run(rm.tick(CRIT, off, now=t))
        asyncio.run(rm.tick(LOW, off, now=t + 10))
        asyncio.run(rm.tick(LOW, off, now=t + 20))
    assert 1 <= calls.count("alert:['big']") <= 2


def test_turning_the_monitor_off_and_on_counts_as_back_to_normal(monkeypatch) -> None:
    calls = _watch(monkeypatch)
    off = {rm.SNAPSHOT_KEY: False}
    asyncio.run(rm.tick(CRIT, off, now=1_000.0))
    asyncio.run(rm.tick(None, {rm.MONITOR_KEY: False}, now=1_010.0))
    asyncio.run(rm.tick(CRIT, off, now=1_000.0 + rm.ALERT_EVERY_S))
    assert calls == ["alert:['big']", "alert:['big']"]


def test_alerts_off_sends_no_chat(monkeypatch) -> None:
    calls: list[str] = []

    async def alert(*_a: Any) -> None:
        calls.append("alert")

    monkeypatch.setattr(rm, "_snapshot", _noop_critical)
    monkeypatch.setattr(rm, "_alert", alert)
    monkeypatch.setattr(rm, "pane_usage", lambda: [])
    asyncio.run(rm.tick({"pressure": "critical"}, {rm.ALERTS_KEY: False}, now=1.0))
    assert calls == []


def test_the_snapshot_names_processes_without_arguments_and_keeps_ten(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(rm.osplat.resource_probe, "sample", lambda pids: {11: (900, 0.0)})
    processes = [{"pid": 11, "ppid": 1, "rss_bytes": 5, "name": "claude"},
                 {"pid": 12, "ppid": 1, "rss_bytes": 50, "name": "node"}]
    doc = rm.build_snapshot(_sample(pressure="critical", available_bytes=71 << 20),
                            [{"pane_id": "p", "name": "dev", "bytes": 900}], processes,
                            [{"id": "j", "name": "nightly", "enabled": True}], now=1_764_350_000.0)
    assert [p["pid"] for p in doc["processes"]] == [11, 12]  # footprint 900 beats rss 50
    assert doc["processes"][0]["bytes"] == 900 and doc["scheduler"][0]["id"] == "j"
    for i in range(12):
        path = rm.write_snapshot({**doc, "n": i}, tmp_path)
        os_time = 1_000_000 + i
        import os

        os.utime(path, (os_time, os_time))
    kept = sorted(tmp_path.glob(f"{rm.SNAPSHOT_PREFIX}*.json"))
    assert len(kept) == rm.SNAPSHOT_KEEP


def test_memory_pressure_parsers() -> None:
    from agent_team_backend.osplat import memory_pressure as mp

    info = mp.parse_meminfo("MemTotal:       32000000 kB\nMemAvailable:    1000 kB\nSwapTotal: 0 kB\nSwapFree: 0 kB\n")
    assert info["MemTotal"] == 32000000 * 1024 and info["MemAvailable"] == 1000 * 1024
    assert mp.parse_psi("some avg10=12.00 avg60=1 avg300=0 total=1\nfull avg10=0.50 avg60=0 avg300=0 total=1") == "warning"
    assert mp.parse_psi("some avg10=40.00 avg60=1 avg300=0 total=1\nfull avg10=15.0 avg60=0 avg300=0 total=1") == "critical"
    assert mp.parse_psi("") is None
    rows = mp.parse_ps("  11     1  2048 /Applications/Navide.app/Contents/MacOS/Navide Helper (Renderer)\n")
    assert rows == [{"pid": 11, "ppid": 1, "rss_bytes": 2048 * 1024, "name": "Navide Helper (Renderer)"}]
    win = mp.parse_tasklist('"claude.exe","4242","Console","1","312,448 K"\n')
    assert win == [{"pid": 4242, "ppid": None, "rss_bytes": 312448 * 1024, "name": "claude.exe"}]


def test_this_machine_answers_the_probe() -> None:
    raw = rm.osplat.read_memory_pressure()
    assert set(raw) >= {"pressure", "total_bytes", "available_bytes", "swap_used_bytes", "load1"}


# ---- the chat side (S5, S6) ------------------------------------------------------


def _fake_manager(sent: list, replies: list | None = None):
    from types import SimpleNamespace

    from agent_team_backend import prompt_skills

    async def send(loc: Any, text: str, **kw: Any) -> list[str]:
        sent.append((text, kw.get("buttons")))
        return []

    async def ui_settings() -> dict[str, Any]:
        return {prompt_skills.LANGUAGE_KEY: "zh-TW"}

    async def reply(_msg: Any, text: str, *a: Any, **kw: Any) -> str:
        (replies if replies is not None else []).append(text)
        return ""

    owner = SimpleNamespace(location=lambda: "owner-chat", platform="telegram")
    return SimpleNamespace(mirror=SimpleNamespace(send=send), _main_bot_chats=lambda: [owner],
                           _ui_settings=ui_settings, _lang=lambda: _app_lang(ui_settings), _reply=reply)


def test_the_critical_notice_names_the_heaviest_panes_and_offers_the_button() -> None:
    from agent_team_backend.channels import manager as manager_mod

    sent: list = []
    asyncio.run(manager_mod.ChannelManager.notify_resource_critical(
        _fake_manager(sent),
        {"available_bytes": 71 << 20, "total_bytes": 32 * GB, "swap_used_bytes": 25 * GB, "load1": 96.4},
        [{"pane_id": "p1", "name": "開發-甲", "bytes": 3 * GB}],
    ))
    (text, buttons), = sent
    assert "71 MB" in text and "32.0 GB" in text and "25.0 GB" in text and "96" in text
    assert "開發-甲 3.0 GB" in text
    assert buttons == [("回收閒置分格", manager_mod.RESOURCE_RECLAIM_CALLBACK)]


def test_the_button_reclaims_only_when_pressed_and_says_what_happened() -> None:
    from types import SimpleNamespace

    from agent_team_backend.channels import manager as manager_mod

    replies: list = []
    fake = _fake_manager([], replies)
    msg = SimpleNamespace(platform="telegram")
    text, done = asyncio.run(manager_mod.ChannelManager._resource_reclaim_press(fake, msg))
    assert "還不能" in text and not done  # before R2 registers the action

    pressed: list[str] = []

    async def reclaim(source: str) -> dict[str, Any]:
        pressed.append(source)
        return {"ok": True, "reclaimed": 2, "names": ["甲", "乙"],
                "skipped": [{"reason": "scheduled", "count": 1}, {"reason": "background", "count": 2}]}

    rm.set_reclaim_idle(reclaim)
    text, done = asyncio.run(manager_mod.ChannelManager._resource_reclaim_press(fake, msg))
    assert pressed == ["chat:telegram"] and done
    # The 0.2.58 reply, and below it what was left and why (0.2.59 Q10).
    from agent_team_backend.channels import quick_menu

    assert text == (quick_menu.text("zh-TW", "resource_reclaimed", count=2, names="甲, 乙")
                    + "\n已略過 3 個：還有背景工作 2、排程會用到 1")


def test_the_chat_button_says_nothing_was_reclaimed_as_in_0258() -> None:
    from types import SimpleNamespace

    from agent_team_backend.channels import manager as manager_mod

    replies: list[str] = []
    fake = _fake_manager([], replies)

    async def reclaim(source: str) -> dict[str, Any]:
        return {"ok": True, "reclaimed": 0, "names": [], "skipped": [{"reason": "changed", "count": 1}]}

    rm.set_reclaim_idle(reclaim)
    text, done = asyncio.run(manager_mod.ChannelManager._resource_reclaim_press(fake, SimpleNamespace(platform="telegram")))
    from agent_team_backend.channels import quick_menu

    assert text == quick_menu.text("zh-TW", "resource_reclaim_none") + "\n已略過 1 個：正在使用中 1" and not done


class _MenuAdapter:
    """A chat that can edit a message in place (Telegram's editMessageText)."""

    def __init__(self) -> None:
        from types import SimpleNamespace

        self.capabilities = SimpleNamespace(buttons=True)
        self.edits: list[tuple[str, str, list]] = []

    async def edit_menu(self, loc: Any, message_id: str, text: str, rows: list) -> None:
        self.edits.append((message_id, text, rows))


def _confirm_manager(replies: list, adapter: Any = None, notice: bool = True):
    """A manager whose critical notice went out as message 41 in the owner's chat."""
    from types import SimpleNamespace

    from agent_team_backend.channels import manager as manager_mod
    from agent_team_backend.channels.base import Location

    fake = _fake_manager([], replies)
    loc = Location("telegram", "default", "7", "")
    fake._reclaim_notices = {loc.key(): ("41", "記憶體快用完了")} if notice else {}
    fake._adapters = {("telegram", "default"): adapter} if adapter is not None else {}
    fake._for_chat = lambda _loc, text: text
    for name in ("_resource_reclaim_edit", "_resource_reclaim_press"):
        setattr(fake, name, getattr(manager_mod.ChannelManager, name).__get__(fake))
    msg = SimpleNamespace(platform="telegram", account="default", chat_id="7", thread_id="")
    return fake, msg


def _counting(count: int) -> list[str]:
    pressed: list[str] = []

    async def reclaim(source: str) -> dict[str, Any]:
        pressed.append(source)
        return {"ok": True, "reclaimed": count, "names": ["甲"] * count, "skipped": []}

    async def count_now(_source: str = "") -> dict[str, Any]:
        return {"ok": True, "count": count, "skipped": []}

    rm.set_reclaim_idle(reclaim)
    rm.set_reclaim_now_count(count_now)
    return pressed


def test_the_critical_notice_is_remembered_per_chat_so_the_question_can_replace_its_button() -> None:
    from types import SimpleNamespace

    from agent_team_backend.channels import manager as manager_mod
    from agent_team_backend.channels.base import Location

    fake = _fake_manager([])
    loc = Location("telegram", "default", "7", "")

    async def send(_loc: Any, text: str, **kw: Any) -> list[str]:
        return ["40", "41"]

    fake.mirror = SimpleNamespace(send=send)
    fake._main_bot_chats = lambda: [SimpleNamespace(location=lambda: loc, platform="telegram")]
    fake._reclaim_notices = {}
    fake._for_chat = lambda _loc, text: text
    asyncio.run(manager_mod.ChannelManager.notify_resource_critical(
        fake, {"available_bytes": 1, "total_bytes": 2, "swap_used_bytes": 3, "load1": 4.0}, []))
    message_id, text = fake._reclaim_notices[loc.key()]
    assert message_id == "41" and "🚨" in text


def test_pressing_the_reclaim_button_asks_in_place_first_and_reclaims_nothing() -> None:
    from agent_team_backend.channels import manager as manager_mod

    pressed = _counting(3)
    adapter = _MenuAdapter()
    replies: list = []
    fake, msg = _confirm_manager(replies, adapter)
    asyncio.run(manager_mod.ChannelManager._resource_reclaim_ask(fake, msg))
    assert pressed == [] and replies == []
    (message_id, text, rows), = adapter.edits
    assert message_id == "41"
    assert text.startswith("記憶體快用完了") and text.endswith("現在關閉 3 個閒置的分格？")
    assert rows == [[("確定", manager_mod.RESOURCE_RECLAIM_YES_CALLBACK),
                     ("取消", manager_mod.RESOURCE_RECLAIM_NO_CALLBACK)]]


def test_ok_reclaims_and_settles_the_notice_without_its_button() -> None:
    from agent_team_backend.channels import manager as manager_mod

    pressed = _counting(1)
    adapter = _MenuAdapter()
    replies: list = []
    fake, msg = _confirm_manager(replies, adapter)
    asyncio.run(manager_mod.ChannelManager._resource_reclaim_answer(fake, msg, True))
    assert pressed == ["chat:telegram"] and replies == []
    (message_id, text, rows), = adapter.edits
    assert message_id == "41" and text.startswith("記憶體快用完了") and "甲" in text and rows == []


def test_cancel_puts_the_notice_back_and_reclaims_nothing() -> None:
    from agent_team_backend.channels import manager as manager_mod

    pressed = _counting(2)
    adapter = _MenuAdapter()
    replies: list = []
    fake, msg = _confirm_manager(replies, adapter)
    asyncio.run(manager_mod.ChannelManager._resource_reclaim_answer(fake, msg, False))
    assert pressed == [] and replies == []
    assert adapter.edits == [("41", "記憶體快用完了", [[("回收閒置分格", manager_mod.RESOURCE_RECLAIM_CALLBACK)]])]


def test_without_the_notice_to_edit_the_question_is_a_new_message() -> None:
    from agent_team_backend.channels import manager as manager_mod

    pressed = _counting(2)
    buttons_seen: list = []
    replies: list = []
    fake, msg = _confirm_manager(replies, _MenuAdapter(), notice=False)

    async def reply(_msg: Any, text: str, buttons: Any = None, *a: Any, **kw: Any) -> str:
        replies.append(text)
        buttons_seen.append(buttons)
        return ""

    fake._reply = reply
    asyncio.run(manager_mod.ChannelManager._resource_reclaim_ask(fake, msg))
    assert pressed == [] and replies == ["現在關閉 2 個閒置的分格？"]
    assert buttons_seen == [[("確定", manager_mod.RESOURCE_RECLAIM_YES_CALLBACK),
                             ("取消", manager_mod.RESOURCE_RECLAIM_NO_CALLBACK)]]
    asyncio.run(manager_mod.ChannelManager._resource_reclaim_answer(fake, msg, False))
    assert pressed == [] and "沒有回收" in replies[-1]


def test_nothing_to_reclaim_says_so_without_asking() -> None:
    from agent_team_backend.channels import manager as manager_mod

    pressed = _counting(0)
    adapter = _MenuAdapter()
    replies: list = []
    fake, msg = _confirm_manager(replies, adapter)
    asyncio.run(manager_mod.ChannelManager._resource_reclaim_ask(fake, msg))
    assert pressed == [] and adapter.edits == [] and "沒有可以回收" in replies[-1]


def test_the_unresponsive_notice_lists_reclaimable_panes() -> None:
    from agent_team_backend.channels import manager as manager_mod

    sent: list = []
    fake = _fake_manager(sent)
    fake._reclaimable_lines = lambda: manager_mod.ChannelManager._reclaimable_lines(fake)
    rm.set_reclaimable(lambda: [{"pane_id": "p", "name": "閒置-乙", "bytes": 2 * GB}])
    asyncio.run(manager_mod.ChannelManager.notify_app_unresponsive(fake, 3))
    (text, _), = sent
    assert "可以回收的分格" in text and "閒置-乙 2.0 GB" in text


@pytest.mark.parametrize("lang", ["zh-TW", "en-US", "ja-JP", "zh-CN", "ko-KR", "es-ES",
                                  "fr-FR", "de-DE", "pt-BR", "ru-RU", "vi-VN"])
def test_the_resource_strings_exist_in_every_language(lang: str) -> None:
    from agent_team_backend.channels import quick_menu

    text = quick_menu.text(lang, "resource_critical", available="1", total="2", swap="3", load="4", panes="P")
    assert all(x in text for x in "1234P")
    for key in ("resource_reclaim_button", "resource_reclaim_none", "resource_reclaim_unavailable"):
        assert quick_menu.text(lang, key)
    assert "N" in quick_menu.text(lang, "resource_reclaimed", count=2, names="N")
    assert quick_menu.text(lang, "resource_reclaim_failed") and quick_menu.text(lang, "resource_reclaim_busy")
    assert "P" in quick_menu.text(lang, "app_unresponsive_reclaimable", panes="P")
    assert "7" in quick_menu.text(lang, "resource_reclaim_confirm", count=7)
    assert "1" in quick_menu.text(lang, "resource_reclaim_confirm_one", count=1)
    for key in ("resource_reclaim_yes", "resource_reclaim_no", "resource_reclaim_cancelled"):
        assert quick_menu.text(lang, key)


def test_the_reclaim_button_counts_from_any_allowed_senders_direct_message() -> None:
    from types import SimpleNamespace

    from agent_team_backend.channels import manager as manager_mod

    allowed = {("telegram", "7", manager_mod.DEFAULT_ACCOUNT), ("telegram", "7", "client-bot")}
    allowed.add(("imessage", "7", manager_mod.DEFAULT_ACCOUNT))
    fake = SimpleNamespace(gate=SimpleNamespace(is_allowed=lambda p, s, a: (p, s, a) in allowed))
    fake.counts_as_user = lambda m: manager_mod.ChannelManager.counts_as_user(fake, m)

    def msg(account: str, sender: str, direct: bool = True, platform: str = "telegram") -> Any:
        return SimpleNamespace(platform=platform, account=account, sender_id=sender, is_direct=direct)

    check = manager_mod.ChannelManager._from_allowed_dm
    assert check(fake, msg(manager_mod.DEFAULT_ACCOUNT, "7")) is True
    assert check(fake, msg("client-bot", "7")) is True  # another bot, still the user
    assert check(fake, msg(manager_mod.DEFAULT_ACCOUNT, "8")) is False  # not on the list
    assert check(fake, msg(manager_mod.DEFAULT_ACCOUNT, "7", direct=False)) is False  # a group
    # An iMessage number can be forged: never the user in person, even when allowed.
    assert check(fake, msg(manager_mod.DEFAULT_ACCOUNT, "7", platform="imessage")) is False


def test_without_r2_no_pane_is_offered_for_reclaim() -> None:
    assert rm.reclaimable_panes() == []


# ── 0.2.59 Q10: the reclaim answer says what it kept, and why ─────────────────

def _counting_with_skipped(count: int, skipped: list[dict[str, Any]]) -> list[str]:
    pressed: list[str] = []

    async def reclaim(source: str) -> dict[str, Any]:
        pressed.append(source)
        return {"ok": True, "reclaimed": count, "names": ["甲"] * count, "skipped": skipped}

    async def count_now(source: str = "") -> dict[str, Any]:
        return {"ok": True, "count": count, "skipped": skipped}

    rm.set_reclaim_idle(reclaim)
    rm.set_reclaim_now_count(count_now)
    return pressed


_KEPT = [
    {"pane_id": "a", "name": "A", "reason": "focused"},
    {"pane_id": "b", "name": "B", "reason": "not-idle"},
    {"pane_id": "c", "name": "C", "reason": "too-recent"},
    {"pane_id": "d", "name": "D", "reason": "live-children"},
    {"pane_id": "e", "name": "E", "reason": "scheduled"},
]


def test_ok_adds_a_line_for_the_panes_it_kept_and_why() -> None:
    from agent_team_backend.channels import manager as manager_mod

    _counting_with_skipped(1, _KEPT)
    adapter = _MenuAdapter()
    fake, msg = _confirm_manager([], adapter)
    asyncio.run(manager_mod.ChannelManager._resource_reclaim_answer(fake, msg, True))
    (_message_id, text, _rows), = adapter.edits
    assert text.endswith(
        "✅ 已回收 1 個閒置分格：甲\n已略過 5 個：正在使用中 2、剛才還有輸出 1、還有背景工作 1、排程會用到 1"
    )


def test_none_to_reclaim_still_says_what_was_kept() -> None:
    from agent_team_backend.channels import manager as manager_mod

    _counting_with_skipped(0, _KEPT[:1])
    replies: list = []
    fake, msg = _confirm_manager(replies, _MenuAdapter())
    asyncio.run(manager_mod.ChannelManager._resource_reclaim_ask(fake, msg))
    assert replies[-1] == "目前沒有可以回收的閒置分格。\n已略過 1 個：正在使用中 1"


def test_nothing_kept_adds_no_line() -> None:
    from agent_team_backend.channels import manager as manager_mod

    _counting(1)
    adapter = _MenuAdapter()
    fake, msg = _confirm_manager([], adapter)
    asyncio.run(manager_mod.ChannelManager._resource_reclaim_answer(fake, msg, True))
    (_message_id, text, _rows), = adapter.edits
    assert "已略過" not in text


def test_every_language_names_every_reason_and_unknown_guards_fall_back() -> None:
    from agent_team_backend import prompt_skills as ps
    from agent_team_backend.channels import quick_menu

    cats = set(quick_menu.RECLAIM_SKIP_REASONS["zh-TW"])
    assert set(quick_menu.RECLAIM_SKIP_CATEGORY.values()) <= cats
    for lang in ps.LANGUAGES:
        assert set(quick_menu.RECLAIM_SKIP_REASONS[lang]) == cats, lang
        line = quick_menu.reclaim_skipped_text(lang, [{"reason": "awaiting-reply"}, {"reason": "brand-new-guard"}])
        assert quick_menu.RECLAIM_SKIP_REASONS[lang]["awaiting"] in line, lang
        assert quick_menu.RECLAIM_SKIP_REASONS[lang]["other"] in line, lang
    assert quick_menu.reclaim_skipped_text("en-US", []) == ""
    assert quick_menu.reclaim_skipped_text("en-US", _KEPT) == (
        "Skipped 5: in use 2, had output just now 1, background work still running 1, a schedule uses it 1"
    )
