"""Free disk space on the disks Navide works on, told when it runs low (plan windows_79d712, feat-disk).

Two kinds of disk are watched: each disk holding a workspace a live pane uses,
and the disk holding the user's own temp folder (``TMPDIR``, or ``%TEMP%`` on
Windows; not the backend's private one, see frozen_env). When one has less
free space than the threshold (Settings → General → Resource limits, default
10 GB), every main window shows a notice (event ``resource.disk_low``) and
the main bot's direct chats are told, the same way a critical memory level is
(resource_monitor S5), both with the folders under the temp folder that grew
the most since the previous look. One repeat rule covers both.

Advisory only: nothing is deleted, no work is held and no pane is paused.

The temp scan is bounded three ways (depth, entries and wall time) and runs at
most once per ``SCAN_EVERY_S``, off the event loop: watching must not become
the load it warns about. A folder the scan did not finish is left out of the
growth list rather than shown with a partial size.

Repeats: a disk is told when it turns low, then at most once per
``ALERT_EVERY_S`` while it stays low. It counts as recovered only once it has
``RECOVER_MARGIN`` more than the threshold free, so a disk hovering at the line
is not told again and again. A told disk that recovers is told once more
(event ``resource.disk_recovered`` and the same chats), so the window notice
does not outlive the problem. One that stops being watched, or every disk when
the alert is turned off, only has its window notice taken back
(``resource.disk_low_withdrawn``): neither is a recovery.

Setting (ui_settings): ``DISK_FREE_KEY``, a whole number of GB or
``"unlimited"`` (no alert). Must match src/shared/limitSettings.ts DISK_FREE_LIMIT.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import tempfile
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable

from . import osplat

log = logging.getLogger(__name__)

DISK_FREE_KEY = "agentTeam.resources.diskFreeGb"
DISK_FREE_DEFAULT_GB = 10
DISK_FREE_MIN_GB = 1
DISK_FREE_MAX_GB = 1_000_000

GB = 1 << 30

#: How often free space is read (one statvfs per disk: cheap).
INTERVAL_S = 5 * 60.0
#: How often, at most, the temp folder is measured.
SCAN_EVERY_S = 10 * 60.0
#: The scan's bounds: folder depth below the temp folder, entries looked at, seconds.
SCAN_MAX_DEPTH = 6
SCAN_MAX_ENTRIES = 100_000
SCAN_MAX_SECONDS = 2.0
#: Folders named in a notice.
TOP_FOLDERS = 5
#: While a disk stays low, at most one notice per this many seconds.
ALERT_EVERY_S = 6 * 60 * 60.0
#: Free space above the threshold a low disk needs before it counts as recovered.
RECOVER_MARGIN = GB


# ---- settings ------------------------------------------------------------------


def threshold_bytes(settings: dict[str, Any]) -> int | None:
    """The threshold in bytes, or None when the alert is off. Unreadable means the default."""
    raw = settings.get(DISK_FREE_KEY)
    if isinstance(raw, str):
        text = raw.strip()
        if text == "unlimited":
            return None
        try:
            raw = json.loads(text) if text else None
        except ValueError:
            raw = None
    if raw == "unlimited":
        return None
    if isinstance(raw, int) and not isinstance(raw, bool) and DISK_FREE_MIN_GB <= raw <= DISK_FREE_MAX_GB:
        return raw * GB
    return DISK_FREE_DEFAULT_GB * GB


# ---- which disks ---------------------------------------------------------------


def user_temp_dir(environ: dict[str, str] | None = None, platform: str | None = None) -> str:
    """The temp folder the user's own programs use (TMPDIR, or TEMP/TMP on Windows).

    The packaged backend runs with its temp pointed into the data dir; the
    values the user had are restored from the marker frozen_env reads.
    """
    from .frozen_env import restore_user_temp_env

    env = restore_user_temp_env(dict(os.environ if environ is None else environ),
                                own=os.environ if environ is None else environ)
    keys = osplat.user_temp_env_keys[platform or osplat.platform_id]
    for key in keys:
        value = env.get(key)
        if value and os.path.isdir(value):
            return value
    return tempfile.gettempdir()


def workspace_paths() -> list[str]:
    """The workspaces live panes use."""
    from . import agent_messaging

    return sorted({p.workspace_path for p in agent_messaging.list_panes() if p.workspace_path})


def _disk_id(path: str, stat: Callable[[str], Any] = os.stat, pathmod: Any = os.path) -> str:
    """One key per disk: the device number, or the drive (Windows) / root when there is none."""
    try:
        dev = stat(path).st_dev
        if dev:
            return f"dev:{dev}"
    except OSError:
        pass
    full = pathmod.abspath(path)
    return "path:" + (pathmod.splitdrive(full)[0] or full[:1]).lower()


@dataclass
class Disk:
    key: str
    path: str
    total: int
    free: int
    temp: bool = False
    workspaces: list[str] = field(default_factory=list)


def read_disks(workspaces: list[str], temp_dir: str,
               usage: Callable[[str], Any] = shutil.disk_usage) -> list[Disk]:
    """Free space of each disk holding a workspace or the temp folder, one row per disk."""
    disks: dict[str, Disk] = {}
    for path, is_temp in [(temp_dir, True)] + [(w, False) for w in workspaces]:
        if not path or not os.path.isdir(path):
            continue
        key = _disk_id(path)
        disk = disks.get(key)
        if disk is None:
            try:
                u = usage(path)
            except OSError as err:
                log.debug("disk monitor: cannot read %s: %s", path, err)
                continue
            disk = disks[key] = Disk(key=key, path=path, total=int(u.total), free=int(u.free))
        if is_temp:
            disk.temp = True
        else:
            disk.workspaces.append(path)
    return list(disks.values())


# ---- the temp scan -------------------------------------------------------------


@dataclass
class Scan:
    """Sizes of the folders right under the temp folder; ``complete`` holds those fully measured."""

    at: float
    root: str
    sizes: dict[str, int]
    complete: set[str]
    finished: bool


def scan_temp(root: str, *, max_depth: int = SCAN_MAX_DEPTH, max_entries: int = SCAN_MAX_ENTRIES,
              max_seconds: float = SCAN_MAX_SECONDS, clock: Callable[[], float] = time.monotonic,
              now: float | None = None) -> Scan:
    """Measure each folder directly under ``root`` without following links.

    Stops at the first bound it reaches; the folder being measured then and
    every folder after it are not ``complete``. Below ``max_depth`` nothing is
    opened, the same way every time, so two scans still compare.
    """
    deadline = clock() + max_seconds
    budget = [max_entries]
    sizes: dict[str, int] = {}
    complete: set[str] = set()

    def walk(path: str, depth: int) -> tuple[int, bool]:
        total = 0
        try:
            with os.scandir(path) as it:
                for entry in it:
                    budget[0] -= 1
                    if budget[0] < 0 or clock() > deadline:
                        return total, False
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if depth < max_depth:
                                size, done = walk(entry.path, depth + 1)
                                total += size
                                if not done:
                                    return total, False
                        else:
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            pass
        return total, True

    finished = True
    try:
        with os.scandir(root) as it:
            children = [e for e in it if _is_dir(e)]
    except OSError:
        children = []
    for entry in children:
        if budget[0] <= 0 or clock() > deadline:
            finished = False
            break
        size, done = walk(entry.path, 1)
        sizes[entry.name] = size
        if done:
            complete.add(entry.name)
        else:
            finished = False
            break
    return Scan(at=time.time() if now is None else now, root=root, sizes=sizes, complete=complete,
                finished=finished)


def _is_dir(entry: os.DirEntry[str]) -> bool:
    try:
        return entry.is_dir(follow_symlinks=False)
    except OSError:
        return False


def growth(before: Scan | None, after: Scan, limit: int = TOP_FOLDERS) -> list[dict[str, Any]]:
    """The folders that grew most from ``before`` to ``after``, fully measured both times.

    A folder new since ``before`` counts whole, but only when ``before`` looked
    at everything (otherwise it may simply not have been reached).
    """
    if before is None or before.root != after.root:
        return []
    rows = []
    for name in after.complete:
        if name in before.complete:
            grew = after.sizes[name] - before.sizes[name]
        elif before.finished and name not in before.sizes:
            grew = after.sizes[name]
        else:
            continue
        if grew > 0:
            rows.append({"name": name, "path": os.path.join(after.root, name), "grew": grew,
                         "bytes": after.sizes[name]})
    rows.sort(key=lambda r: -r["grew"])
    return rows[:limit]


# ---- state and the check -------------------------------------------------------

_low: dict[str, float] = {}  # disk key -> when it was last told
_told_path: dict[str, str] = {}  # disk key -> the path its notice named (the window keys it by path)
_scans: list[Scan] = []  # the last two, oldest first
_task: asyncio.Task[None] | None = None


def _settings() -> dict[str, Any]:
    from . import app

    try:
        return app.ui_settings_store.get()
    except Exception as err:  # noqa: BLE001 — unreadable settings keep the default
        log.warning("disk monitor: reading ui settings failed: %s", err)
        return {}


def _keep_scan(scan: Scan) -> None:
    _scans.append(scan)
    del _scans[:-2]


def due_alerts(disks: list[Disk], threshold: int, now: float,
               recovered: list[Disk] | None = None, gone: list[str] | None = None) -> list[Disk]:
    """The low disks to tell now; records them as told and forgets recovered ones.

    A told disk that recovered goes into ``recovered`` (named by the path its
    notice used); the path of one no longer watched goes into ``gone``.
    """
    due = []
    seen = set()
    for disk in disks:
        seen.add(disk.key)
        told = _low.get(disk.key)
        if disk.free < threshold:
            if told is None or now - told >= ALERT_EVERY_S:
                _low[disk.key] = now
                _told_path.setdefault(disk.key, disk.path)
                due.append(replace(disk, path=_told_path[disk.key]))
        elif told is not None and disk.free >= threshold + RECOVER_MARGIN:
            del _low[disk.key]
            path = _told_path.pop(disk.key, disk.path)
            if recovered is not None:
                recovered.append(replace(disk, path=path))
    for key in [k for k in _low if k not in seen]:
        del _low[key]
        path = _told_path.pop(key, None)
        if path is not None and gone is not None:
            gone.append(path)
    return due


DISK_LOW_EVENT = "resource.disk_low"
DISK_RECOVERED_EVENT = "resource.disk_recovered"
DISK_LOW_WITHDRAWN_EVENT = "resource.disk_low_withdrawn"


async def _notify(disk: Disk, threshold: int, folders: list[dict[str, Any]]) -> None:
    """Tell the main windows and the main bot's direct chats; one failing does not stop the other."""
    from . import app
    from .channels import get_manager
    from .ipc import make_event

    info = {"path": disk.path, "free_bytes": disk.free, "total_bytes": disk.total, "temp": disk.temp,
            "workspaces": disk.workspaces, "threshold_bytes": threshold}
    try:
        await app.broadcast_main_windows(make_event(DISK_LOW_EVENT, {**info, "folders": folders}))
    except Exception as err:  # noqa: BLE001
        log.warning("disk monitor: the window notice failed: %s", err)
    manager = get_manager()
    if manager is not None:
        await manager.notify_disk_low(info, folders)


async def _notify_recovered(disk: Disk) -> None:
    """Tell the main windows and the chats that were told: a low disk has room again."""
    from . import app
    from .channels import get_manager
    from .ipc import make_event

    info = {"path": disk.path, "free_bytes": disk.free, "total_bytes": disk.total}
    try:
        await app.broadcast_main_windows(make_event(DISK_RECOVERED_EVENT, info))
    except Exception as err:  # noqa: BLE001
        log.warning("disk monitor: the window recovery notice failed: %s", err)
    manager = get_manager()
    if manager is not None:
        await manager.notify_disk_recovered(info)


async def _withdraw(paths: list[str]) -> None:
    """Take back the window notices for ``paths`` without calling it a recovery."""
    if not paths:
        return
    from . import app
    from .ipc import make_event

    for path in paths:
        try:
            await app.broadcast_main_windows(make_event(DISK_LOW_WITHDRAWN_EVENT, {"path": path}))
        except Exception as err:  # noqa: BLE001
            log.warning("disk monitor: taking back the window notice failed: %s", err)


async def tick(settings: dict[str, Any] | None = None, now: float | None = None,
               workspaces: list[str] | None = None, temp_dir: str | None = None) -> list[Disk]:
    """One check; returns the disks it told about."""
    settings = await asyncio.to_thread(_settings) if settings is None else settings
    threshold = threshold_bytes(settings)
    if threshold is None:
        paths = list(_told_path.values())
        _low.clear()
        _told_path.clear()
        await _withdraw(paths)
        return []
    now = time.time() if now is None else now
    temp_dir = user_temp_dir() if temp_dir is None else temp_dir
    workspaces = await asyncio.to_thread(workspace_paths) if workspaces is None else workspaces
    disks = await asyncio.to_thread(read_disks, workspaces, temp_dir)
    if not _scans or now - _scans[-1].at >= SCAN_EVERY_S:
        _keep_scan(await asyncio.to_thread(scan_temp, temp_dir, now=now))
    recovered: list[Disk] = []
    gone: list[str] = []
    due = due_alerts(disks, threshold, now, recovered, gone)
    for disk in due:
        folders = growth(_scans[0] if len(_scans) == 2 else None, _scans[-1])
        log.warning("disk monitor: %s has %d bytes free (threshold %d)", disk.path, disk.free, threshold)
        try:
            await _notify(disk, threshold, folders)
        except Exception as err:  # noqa: BLE001
            log.warning("disk monitor: the alert failed: %s", err)
    for disk in recovered:
        log.info("disk monitor: %s has %d bytes free again", disk.path, disk.free)
        try:
            await _notify_recovered(disk)
        except Exception as err:  # noqa: BLE001
            log.warning("disk monitor: the recovery notice failed: %s", err)
    await _withdraw(gone)
    return due


async def _loop() -> None:
    while True:
        try:
            await tick()
        except Exception as err:  # noqa: BLE001 — one bad check must not end the watch
            log.warning("disk monitor: a check failed: %s", err)
        await asyncio.sleep(INTERVAL_S)


def start() -> None:
    global _task
    if _task is None or _task.done():
        _task = asyncio.create_task(_loop())


async def stop() -> None:
    global _task
    task, _task = _task, None
    if task is not None:
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass


def _reset_for_tests() -> None:
    _low.clear()
    _told_path.clear()
    _scans.clear()


__all__ = ["DISK_FREE_KEY", "Disk", "Scan", "growth", "read_disks", "scan_temp", "start", "stop",
           "threshold_bytes", "tick", "user_temp_dir"]
