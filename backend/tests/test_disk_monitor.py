"""Low disk space alert (plan windows_79d712, feat-disk): disk_monitor and its chat notice."""

from __future__ import annotations

import asyncio
import json
import os
from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import disk_monitor as dm
from agent_team_backend import prompt_skills


async def _app_lang(ui_settings: Any) -> str:
    """The fake manager's chat language: none chosen, so the App's."""
    return prompt_skills.language(await ui_settings())

GB = 1 << 30
Usage = namedtuple("Usage", "total used free")


@pytest.fixture(autouse=True)
def _reset():
    dm._reset_for_tests()
    yield
    dm._reset_for_tests()


# ---- the setting ---------------------------------------------------------------


@pytest.mark.parametrize(("raw", "want"), [
    (None, 10 * GB), (25, 25 * GB), ("25", 25 * GB), ("unlimited", None), ('"unlimited"', None),
    (0, 10 * GB), (-3, 10 * GB), (2.5, 10 * GB), (True, 10 * GB), ("junk", 10 * GB),
])
def test_the_threshold_reads_like_the_settings_page_stores_it(raw: Any, want: int | None) -> None:
    settings = {} if raw is None else {dm.DISK_FREE_KEY: raw}
    assert dm.threshold_bytes(settings) == want


# ---- which temp folder ---------------------------------------------------------


def test_the_user_temp_folder_is_the_one_the_backend_was_moved_from(tmp_path: Path) -> None:
    from agent_team_backend.frozen_env import ORIGINAL_TEMP_ENV_VAR

    own, user = tmp_path / "backend-tmp", tmp_path / "user-tmp"
    own.mkdir()
    user.mkdir()
    env = {"TMPDIR": str(own), ORIGINAL_TEMP_ENV_VAR: json.dumps({"TMPDIR": str(user)})}
    assert dm.user_temp_dir(env, platform="darwin") == str(user)
    assert dm.user_temp_dir({"TMPDIR": str(user)}, platform="linux") == str(user)


def test_windows_reads_temp_then_tmp(tmp_path: Path) -> None:
    from agent_team_backend.frozen_env import ORIGINAL_TEMP_ENV_VAR

    own, temp, tmp = tmp_path / "own", tmp_path / "temp", tmp_path / "tmp"
    for d in (own, temp, tmp):
        d.mkdir()
    env = {"TEMP": str(own), "TMP": str(own), "TMPDIR": str(own),
           ORIGINAL_TEMP_ENV_VAR: json.dumps({"TEMP": str(temp), "TMP": str(tmp)})}
    assert dm.user_temp_dir(env, platform="win32") == str(temp)
    env = {"TMP": str(tmp)}
    assert dm.user_temp_dir(env, platform="win32") == str(tmp)


def test_a_missing_temp_folder_falls_back_to_the_platform_default(tmp_path: Path) -> None:
    import tempfile

    assert dm.user_temp_dir({"TMPDIR": str(tmp_path / "gone")}, platform="linux") == tempfile.gettempdir()


# ---- one row per disk ----------------------------------------------------------


def test_folders_on_one_disk_are_read_once(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    calls: list[str] = []

    def usage(path: str) -> Usage:
        calls.append(path)
        return Usage(100 * GB, 95 * GB, 5 * GB)

    disks = dm.read_disks([str(a), str(b), str(tmp_path / "missing")], str(tmp_path), usage=usage)
    (disk,) = disks
    assert calls == [str(tmp_path)]
    assert disk.temp and disk.workspaces == [str(a), str(b)] and disk.free == 5 * GB


def test_disks_without_a_device_number_are_told_apart_by_drive() -> None:
    import ntpath
    import posixpath

    no_dev = lambda p: SimpleNamespace(st_dev=0)  # noqa: E731 — a filesystem that reports none
    assert dm._disk_id("C:\\Users\\me\\AppData\\Local\\Temp", stat=no_dev, pathmod=ntpath) == "path:c:"
    assert dm._disk_id("D:\\work", stat=no_dev, pathmod=ntpath) == "path:d:"
    # Without a drive the key is the root; pinned to posixpath because on a
    # Windows host the native abspath of "/home/me" gains the cwd's drive.
    assert dm._disk_id("/home/me", stat=no_dev, pathmod=posixpath) == "path:/"


def test_an_unreadable_disk_is_skipped(tmp_path: Path) -> None:
    def usage(path: str) -> Usage:
        raise PermissionError(path)

    assert dm.read_disks([], str(tmp_path), usage=usage) == []


# ---- the temp scan -------------------------------------------------------------


def _write(path: Path, size: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)


def test_the_scan_sizes_each_top_folder_and_the_diff_finds_the_growth(tmp_path: Path) -> None:
    _write(tmp_path / "big" / "a.bin", 1000)
    _write(tmp_path / "quiet" / "q.bin", 5000)
    _write(tmp_path / "loose.bin", 99)  # a file at the top is no folder to name
    before = dm.scan_temp(str(tmp_path), now=1.0)
    assert before.finished and before.sizes == {"big": 1000, "quiet": 5000}

    _write(tmp_path / "big" / "deep" / "b.bin", 4000)
    _write(tmp_path / "new" / "n.bin", 300)
    after = dm.scan_temp(str(tmp_path), now=2.0)
    rows = dm.growth(before, after)
    assert [(r["name"], r["grew"]) for r in rows] == [("big", 4000), ("new", 300)]
    assert rows[0]["path"] == os.path.join(str(tmp_path), "big")


def test_the_scan_stays_inside_its_depth(tmp_path: Path) -> None:
    _write(tmp_path / "top" / "f.bin", 10)
    _write(tmp_path / "top" / "1" / "2" / "deep.bin", 1000)
    scan = dm.scan_temp(str(tmp_path), max_depth=2)
    assert scan.sizes["top"] == 10 and "top" in scan.complete


def test_the_scan_stops_at_its_entry_budget_and_leaves_the_rest_out(tmp_path: Path) -> None:
    for i in range(20):
        _write(tmp_path / "many" / f"{i}.bin", 1)
    scan = dm.scan_temp(str(tmp_path), max_entries=5)
    assert not scan.finished and "many" not in scan.complete


def test_the_scan_stops_at_its_time_budget(tmp_path: Path) -> None:
    for name in ("a", "b", "c"):
        _write(tmp_path / name / "f.bin", 1)
    ticks = iter(range(100))
    scan = dm.scan_temp(str(tmp_path), max_seconds=2, clock=lambda: next(ticks))
    assert not scan.finished and len(scan.complete) < 3


def test_the_scan_does_not_follow_links(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    _write(outside / "huge.bin", 10_000)
    root = tmp_path / "tmp"
    (root / "linked").mkdir(parents=True)
    try:
        os.symlink(outside, root / "linked" / "to-outside", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("no symlinks here")
    assert dm.scan_temp(str(root)).sizes["linked"] < 10_000


def test_a_folder_measured_partly_is_left_out_of_the_growth() -> None:
    before = dm.Scan(at=0, root="/t", sizes={"a": 10, "b": 10}, complete={"a"}, finished=False)
    after = dm.Scan(at=1, root="/t", sizes={"a": 50, "b": 900, "c": 70}, complete={"a", "b", "c"}, finished=True)
    # b was cut short before; c may simply not have been reached.
    assert [r["name"] for r in dm.growth(before, after)] == ["a"]
    assert dm.growth(None, after) == []


# ---- when to tell --------------------------------------------------------------


def _disk(free: int, key: str = "dev:1") -> dm.Disk:
    return dm.Disk(key=key, path="/w", total=500 * GB, free=free, workspaces=["/w"])


def test_a_low_disk_is_told_once_then_again_only_after_the_cool_down() -> None:
    t = 10 * GB
    assert dm.due_alerts([_disk(5 * GB)], t, 0) != []
    assert dm.due_alerts([_disk(4 * GB)], t, 60) == []
    assert dm.due_alerts([_disk(4 * GB)], t, dm.ALERT_EVERY_S - 1) == []
    assert dm.due_alerts([_disk(4 * GB)], t, dm.ALERT_EVERY_S) != []


def test_hovering_at_the_line_is_not_a_new_low() -> None:
    t = 10 * GB
    assert dm.due_alerts([_disk(9 * GB)], t, 0) != []
    assert dm.due_alerts([_disk(10 * GB + 1)], t, 10) == []  # above, but not by the margin
    assert dm.due_alerts([_disk(9 * GB)], t, 20) == []
    assert dm.due_alerts([_disk(12 * GB)], t, 30) == []  # recovered
    assert dm.due_alerts([_disk(9 * GB)], t, 40) != []  # a new low


def test_each_disk_has_its_own_state() -> None:
    t = 10 * GB
    assert len(dm.due_alerts([_disk(1 * GB, "dev:1"), _disk(2 * GB, "dev:2")], t, 0)) == 2
    assert dm.due_alerts([_disk(1 * GB, "dev:1"), _disk(2 * GB, "dev:2")], t, 5) == []


def test_a_told_disk_that_recovers_is_named_by_the_path_its_notice_used() -> None:
    t = 10 * GB
    assert dm.due_alerts([_disk(5 * GB)], t, 0) != []
    recovered: list = []
    other_path = dm.Disk(key="dev:1", path="/elsewhere", total=500 * GB, free=10 * GB + GB // 2)
    assert dm.due_alerts([other_path], t, 10, recovered) == []
    assert recovered == []  # above the line, not by the margin
    assert dm.due_alerts([dm.Disk(key="dev:1", path="/elsewhere", total=500 * GB, free=12 * GB)], t, 20, recovered) == []
    ((disk,),) = [recovered]
    assert disk.path == "/w" and disk.free == 12 * GB
    recovered.clear()
    assert dm.due_alerts([_disk(50 * GB)], t, 30, recovered) == [] and recovered == []  # told once


def test_a_disk_never_told_does_not_recover() -> None:
    recovered: list = []
    dm.due_alerts([_disk(50 * GB)], 10 * GB, 0, recovered)
    assert recovered == []


def test_a_told_disk_no_longer_watched_is_gone_not_recovered() -> None:
    t = 10 * GB
    dm.due_alerts([_disk(5 * GB, "dev:1"), _disk(5 * GB, "dev:2")], t, 0)
    recovered: list = []
    gone: list = []
    dm.due_alerts([_disk(5 * GB, "dev:2")], t, 10, recovered, gone)
    assert recovered == [] and gone == ["/w"]


def _events(monkeypatch) -> tuple[list, list]:
    from agent_team_backend import app
    from agent_team_backend import channels

    events: list = []
    chats: list = []

    async def broadcast(event: dict[str, Any]) -> None:
        events.append(event)

    class Manager:
        async def notify_disk_low(self, info: dict[str, Any], folders: list) -> None:
            chats.append(("low", info))

        async def notify_disk_recovered(self, info: dict[str, Any]) -> None:
            chats.append(("recovered", info))

    monkeypatch.setattr(app, "broadcast_main_windows", broadcast)
    monkeypatch.setattr(channels, "get_manager", lambda: Manager())
    return events, chats


def test_the_check_tells_the_windows_and_the_chats_when_a_told_disk_recovers(monkeypatch, tmp_path: Path) -> None:
    events, chats = _events(monkeypatch)
    free = [3 * GB]
    monkeypatch.setattr(dm, "read_disks", lambda ws, temp: [dm.Disk("dev:1", temp, 500 * GB, free[0], True)])
    monkeypatch.setattr(dm, "scan_temp", lambda root, now: dm.Scan(now, root, {}, set(), True))
    asyncio.run(dm.tick(settings={}, now=0, workspaces=[], temp_dir=str(tmp_path)))
    free[0] = 128 * GB
    asyncio.run(dm.tick(settings={}, now=1, workspaces=[], temp_dir=str(tmp_path)))
    assert [e["type"] for e in events] == [dm.DISK_LOW_EVENT, dm.DISK_RECOVERED_EVENT]
    assert events[1]["payload"] == {"path": str(tmp_path), "free_bytes": 128 * GB, "total_bytes": 500 * GB}
    assert chats == [("low", chats[0][1]), ("recovered", events[1]["payload"])]
    asyncio.run(dm.tick(settings={}, now=2, workspaces=[], temp_dir=str(tmp_path)))
    assert len(events) == 2  # told once


def test_turning_the_alert_off_takes_the_notices_back_without_a_recovery(monkeypatch, tmp_path: Path) -> None:
    events, chats = _events(monkeypatch)
    monkeypatch.setattr(dm, "read_disks", lambda ws, temp: [dm.Disk("dev:1", temp, 500 * GB, 3 * GB, True)])
    monkeypatch.setattr(dm, "scan_temp", lambda root, now: dm.Scan(now, root, {}, set(), True))
    asyncio.run(dm.tick(settings={}, now=0, workspaces=[], temp_dir=str(tmp_path)))
    asyncio.run(dm.tick(settings={dm.DISK_FREE_KEY: "unlimited"}, now=1, workspaces=[], temp_dir=str(tmp_path)))
    assert [e["type"] for e in events] == [dm.DISK_LOW_EVENT, dm.DISK_LOW_WITHDRAWN_EVENT]
    assert events[1]["payload"] == {"path": str(tmp_path)}
    assert [kind for kind, _ in chats] == ["low"]


def test_a_disk_no_longer_watched_has_its_notice_taken_back(monkeypatch, tmp_path: Path) -> None:
    events, chats = _events(monkeypatch)
    disks = [[dm.Disk("dev:1", "/w", 500 * GB, 3 * GB)]]
    monkeypatch.setattr(dm, "read_disks", lambda ws, temp: disks[0])
    monkeypatch.setattr(dm, "scan_temp", lambda root, now: dm.Scan(now, root, {}, set(), True))
    asyncio.run(dm.tick(settings={}, now=0, workspaces=[], temp_dir=str(tmp_path)))
    disks[0] = []
    asyncio.run(dm.tick(settings={}, now=1, workspaces=[], temp_dir=str(tmp_path)))
    assert [e["type"] for e in events] == [dm.DISK_LOW_EVENT, dm.DISK_LOW_WITHDRAWN_EVENT]
    assert events[1]["payload"] == {"path": "/w"}
    assert [kind for kind, _ in chats] == ["low"]


def _run_tick(monkeypatch, tmp_path: Path, free: int, settings: dict[str, Any], now: float) -> list:
    told: list = []

    async def notify(disk: dm.Disk, threshold: int, folders: list) -> None:
        told.append((disk, threshold, folders))

    monkeypatch.setattr(dm, "_notify", notify)
    monkeypatch.setattr(dm, "read_disks", lambda ws, temp: [dm.Disk("dev:1", temp, 500 * GB, free, True)])
    asyncio.run(dm.tick(settings=settings, now=now, workspaces=[], temp_dir=str(tmp_path)))
    return told


def test_the_check_tells_with_the_growth_between_the_last_two_scans(monkeypatch, tmp_path: Path) -> None:
    _write(tmp_path / "cache" / "a.bin", 100)
    assert _run_tick(monkeypatch, tmp_path, 50 * GB, {}, 0) == []
    _write(tmp_path / "cache" / "b.bin", 7000)
    told = _run_tick(monkeypatch, tmp_path, 3 * GB, {}, dm.SCAN_EVERY_S)
    ((disk, threshold, folders),) = told
    assert threshold == 10 * GB and disk.free == 3 * GB
    assert [(f["name"], f["grew"]) for f in folders] == [("cache", 7000)]


def test_the_scan_runs_at_most_once_per_interval(monkeypatch, tmp_path: Path) -> None:
    scans: list[float] = []
    real = dm.scan_temp

    def counting(root: str, **kw: Any) -> dm.Scan:
        scans.append(kw.get("now", 0))
        return real(root, **kw)

    monkeypatch.setattr(dm, "scan_temp", counting)
    for now in (0, 60, 120, dm.SCAN_EVERY_S):
        _run_tick(monkeypatch, tmp_path, 50 * GB, {}, now)
    assert scans == [0, dm.SCAN_EVERY_S]


def test_off_reads_nothing_and_tells_nothing(monkeypatch, tmp_path: Path) -> None:
    def boom(*a: Any, **kw: Any) -> None:
        raise AssertionError("read while off")

    monkeypatch.setattr(dm, "read_disks", boom)
    monkeypatch.setattr(dm, "scan_temp", boom)
    asyncio.run(dm.tick(settings={dm.DISK_FREE_KEY: "unlimited"}, now=0, workspaces=[], temp_dir=str(tmp_path)))


def test_this_machine_answers(tmp_path: Path) -> None:
    disks = dm.read_disks([str(tmp_path)], dm.user_temp_dir())
    assert disks and all(d.total > 0 and d.free >= 0 for d in disks)


# ---- the chat notice -----------------------------------------------------------


def test_the_notice_names_the_disk_and_the_growing_folders() -> None:
    from agent_team_backend import prompt_skills
    from agent_team_backend.channels import manager as manager_mod

    sent: list = []

    async def send(loc: Any, text: str, **kw: Any) -> list[str]:
        sent.append(text)
        return []

    async def ui_settings() -> dict[str, Any]:
        return {prompt_skills.LANGUAGE_KEY: "zh-TW"}

    owner = SimpleNamespace(location=lambda: "owner-chat", platform="telegram")
    fake = SimpleNamespace(mirror=SimpleNamespace(send=send), _main_bot_chats=lambda: [owner], _ui_settings=ui_settings, _lang=lambda: _app_lang(ui_settings))
    asyncio.run(manager_mod.ChannelManager.notify_disk_low(
        fake,
        {"path": "/Users/me/work", "free_bytes": 3 * GB, "total_bytes": 500 * GB, "threshold_bytes": 10 * GB},
        [{"name": "cache", "path": "/tmp/cache", "grew": 2 * GB}],
    ))
    (text,) = sent
    assert "/Users/me/work" in text and "3.0 GB" in text and "500.0 GB" in text and "10.0 GB" in text
    assert "/tmp/cache +2.0 GB" in text
    asyncio.run(manager_mod.ChannelManager.notify_disk_low(
        fake, {"path": "/w", "free_bytes": GB, "total_bytes": 2 * GB, "threshold_bytes": 10 * GB}, []))
    assert "\n•" not in sent[-1]


def test_the_recovered_notice_names_the_disk_and_its_free_space() -> None:
    from agent_team_backend.channels import manager as manager_mod

    sent: list = []

    async def send(loc: Any, text: str, **kw: Any) -> list[str]:
        sent.append(text)
        return []

    async def ui_settings() -> dict[str, Any]:
        return {prompt_skills.LANGUAGE_KEY: "zh-TW"}

    owner = SimpleNamespace(location=lambda: "owner-chat", platform="telegram")
    fake = SimpleNamespace(mirror=SimpleNamespace(send=send), _main_bot_chats=lambda: [owner], _ui_settings=ui_settings, _lang=lambda: _app_lang(ui_settings))
    asyncio.run(manager_mod.ChannelManager.notify_disk_recovered(
        fake, {"path": "/Users/me/work", "free_bytes": 128 * GB, "total_bytes": 500 * GB}))
    assert sent == ["✅ 磁碟空間已恢復：/Users/me/work 所在的磁碟現在有 128.0 GB 可用。"]


@pytest.mark.parametrize("lang", ["zh-TW", "en-US", "ja-JP", "zh-CN", "ko-KR", "es-ES",
                                  "fr-FR", "de-DE", "pt-BR", "ru-RU", "vi-VN"])
def test_the_disk_strings_exist_in_every_language(lang: str) -> None:
    from agent_team_backend.channels import quick_menu

    text = quick_menu.text(lang, "disk_low", path="P", free="F", total="T", threshold="H")
    assert all(x in text for x in "PFTH")
    assert "L" in quick_menu.text(lang, "disk_low_growth", folders="L")
    back = quick_menu.text(lang, "disk_recovered", path="P", free="F")
    assert "P" in back and "F" in back
    if lang == "fr-FR":
        assert " :" not in text and "\u00a0:" in text


# ---- both places are told, under one rule --------------------------------------


def test_the_windows_and_the_chats_are_both_told_and_one_failing_spares_the_other(monkeypatch) -> None:
    from agent_team_backend import app
    from agent_team_backend import channels

    events: list = []
    chats: list = []

    async def broadcast(event: dict[str, Any]) -> None:
        events.append(event)

    class Manager:
        async def notify_disk_low(self, info: dict[str, Any], folders: list) -> None:
            chats.append((info, folders))

    monkeypatch.setattr(app, "broadcast_main_windows", broadcast)
    monkeypatch.setattr(channels, "get_manager", lambda: Manager())
    disk = dm.Disk("dev:1", "/w", 500 * GB, 3 * GB, True, ["/w"])
    folders = [{"name": "cache", "path": "/t/cache", "grew": GB, "bytes": 2 * GB}]
    asyncio.run(dm._notify(disk, 10 * GB, folders))
    (event,) = events
    assert event["type"] == dm.DISK_LOW_EVENT
    assert event["payload"]["path"] == "/w" and event["payload"]["free_bytes"] == 3 * GB
    assert event["payload"]["folders"] == folders
    assert chats == [({"path": "/w", "free_bytes": 3 * GB, "total_bytes": 500 * GB, "temp": True,
                       "workspaces": ["/w"], "threshold_bytes": 10 * GB}, folders)]

    async def broken(event: dict[str, Any]) -> None:
        raise RuntimeError("no window")

    monkeypatch.setattr(app, "broadcast_main_windows", broken)
    asyncio.run(dm._notify(disk, 10 * GB, folders))
    assert len(chats) == 2


def test_without_a_chat_the_window_is_still_told(monkeypatch) -> None:
    from agent_team_backend import app
    from agent_team_backend import channels

    events: list = []

    async def broadcast(event: dict[str, Any]) -> None:
        events.append(event)

    monkeypatch.setattr(app, "broadcast_main_windows", broadcast)
    monkeypatch.setattr(channels, "get_manager", lambda: None)
    asyncio.run(dm._notify(dm.Disk("dev:1", "/w", 500 * GB, GB), 10 * GB, []))
    assert [e["type"] for e in events] == [dm.DISK_LOW_EVENT]
