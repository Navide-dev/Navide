"""Machine memory pressure, read every 15 s and told as three levels (plan mac-1129_572d9a, S1).

On 2026-11-29 00:36 the machine ran out of memory and swap, macOS suspended
Navide's main process, and nothing in Navide had seen it coming. This module is
the instrument: it reads the kernel's memory pressure, available memory, swap,
load and the compressor, and turns them into one of three levels:

- ``normal``   - nothing to do.
- ``warning``  - memory is getting tight. R2 (auto-reclaim of idle panes that
  are done) acts on a warning that lasts.
- ``critical`` - the machine is close to where macOS starts suspending apps.
  A diagnostic snapshot is written (S7), the main bot is told (S5) and R3
  defers Navide-scheduled heavy jobs.

Read-only: nothing is killed, stopped or throttled from here. The user's work
keeps running; the levels only tell the parts that free memory when to act.

Interface for the other 0.2.51 branches (R2, R3):

- ``current_level()`` -> ``"normal" | "warning" | "critical"``; ``"normal"``
  while the monitor is off or has no reading yet.
- ``current()`` -> ``{enabled, level, since, sample}`` (``sample`` is the last
  reading, see ``Sample.as_dict``, or None).
- ``add_listener(fn)`` -> an unsubscribe callable. ``fn(level, previous,
  sample_dict)`` runs on the event loop each time the level changes; it may be
  a coroutine function. A listener that raises is logged and kept.
- ``set_reclaim_idle(fn)``: R2 registers "reclaim now", behind the window's
  button, the phone and the chat's "reclaim idle panes" button, ``async
  fn(source: str) -> {ok, reclaimed: n, names, skipped: [{reason, count}],
  error?}``. ``reclaim_idle(source)`` calls it; until R2 registers one it
  answers ``{ok: False, error: "unavailable"}``. ``set_reclaim_now_count`` /
  ``reclaim_now_count()`` give the count the buttons show, by the same rule.
- ``set_reclaimable(fn)``: R2 registers which panes it would reclaim,
  ``fn() -> [{pane_id, name, bytes}]``; ``reclaimable_panes()`` lists them
  (heaviest first) for the chat notices; [] until R2 registers one.
- ``pane_usage()`` -> every live pane with its memory, heaviest first.

Window messages:

- request ``resource.current`` -> ``current()``.
- event ``resource.level_changed`` ``{enabled, level, previous, since,
  sample}`` to every main window.

Settings (ui_settings, each on unless set to false): ``MONITOR_KEY``,
``SNAPSHOT_KEY`` (S7), ``ALERTS_KEY`` (S5).
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import time
from dataclasses import asdict, dataclass, fields
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable

from . import osplat
from .ipc import make_error, make_event, make_response

log = logging.getLogger(__name__)

NORMAL = "normal"
WARNING = "warning"
CRITICAL = "critical"
LEVELS = (NORMAL, WARNING, CRITICAL)

#: ui_settings keys; each defaults to on (missing means on).
MONITOR_KEY = "agentTeam.resources.monitor"
SNAPSHOT_KEY = "agentTeam.resources.snapshot"
ALERTS_KEY = "agentTeam.resources.alerts"

#: How often the machine is read.
INTERVAL_S = 15.0

#: Share of memory still available at or below which a level applies, for a
#: platform whose kernel gives no verdict of its own or when it says less.
#: 11-29 00:40: 71 MB of 32 GB was left (0.2%), 0.6 GB (2%) ten minutes earlier.
WARNING_AVAILABLE = 0.15
CRITICAL_AVAILABLE = 0.05

#: A lower level is taken only after this many readings in a row say so, so a
#: machine hovering at a threshold does not flap between levels.
RECOVER_READINGS = 2

#: However memory moves, the chat is told at most once per this many seconds (S5): a
#: machine hovering at the edge goes normal and critical again and again (12-17).
ALERT_EVERY_S = 30 * 60.0

#: A snapshot at most once per this many seconds, and the newest this many kept (S7).
SNAPSHOT_EVERY_S = 5 * 60.0
SNAPSHOT_KEEP = 10
SNAPSHOT_PROCESSES = 30
SNAPSHOT_DIR = "diagnostics"
SNAPSHOT_PREFIX = "resource-critical-"
#: Heaviest panes named in the chat notice.
ALERT_PANES = 5

_RANK = {NORMAL: 0, WARNING: 1, CRITICAL: 2}


@dataclass(frozen=True)
class Sample:
    """One reading of the machine. Any field the platform cannot answer is None."""

    #: The kernel's own verdict: "normal" | "warning" | "critical" (Darwin
    #: memorystatus pressure level, Linux PSI); None where there is none.
    pressure: str | None = None
    total_bytes: int | None = None
    available_bytes: int | None = None
    swap_total_bytes: int | None = None
    swap_used_bytes: int | None = None
    compressed_bytes: int | None = None
    load1: float | None = None
    cpu_count: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Sample":
        return cls(**{f.name: raw.get(f.name) for f in fields(cls)})

    def available_ratio(self) -> float | None:
        if not self.total_bytes or self.available_bytes is None:
            return None
        return self.available_bytes / self.total_bytes


def classify(sample: Sample) -> str:
    """The level one reading calls for: the worse of the kernel's verdict and the available share."""
    level = sample.pressure if sample.pressure in _RANK else NORMAL
    ratio = sample.available_ratio()
    if ratio is not None:
        if ratio <= CRITICAL_AVAILABLE:
            level = CRITICAL
        elif ratio <= WARNING_AVAILABLE and _RANK[level] < _RANK[WARNING]:
            level = WARNING
    return level


Listener = Callable[[str, str, "dict[str, Any] | None"], "Awaitable[None] | None"]

_listeners: list[Listener] = []
_level = NORMAL
_since = 0.0
_sample: Sample | None = None
_enabled = True
_reclaim_idle: Callable[[str], Awaitable[dict[str, Any]]] | None = None
_reclaimable: Callable[[], list[dict[str, Any]]] | None = None
_lower_streak = 0
#: The chat was told of this stretch of critical memory: not again until memory is
#: back to normal (12-17, the user's pick b: a warning in between is the same stretch).
_alert_spent = False
_alerted_at: float | None = None
_snapshot_at: float | None = None
_task: asyncio.Task[None] | None = None


def current_level() -> str:
    return _level if _enabled else NORMAL


def current() -> dict[str, Any]:
    return {
        "enabled": _enabled,
        "level": current_level(),
        "since": _since,
        "sample": _sample.as_dict() if _sample is not None else None,
    }


def add_listener(fn: Listener) -> Callable[[], None]:
    _listeners.append(fn)

    def remove() -> None:
        if fn in _listeners:
            _listeners.remove(fn)

    return remove


def set_reclaim_idle(fn: Callable[[str], Awaitable[dict[str, Any]]] | None) -> None:
    global _reclaim_idle
    _reclaim_idle = fn


async def reclaim_idle(source: str) -> dict[str, Any]:
    if _reclaim_idle is None:
        return {"ok": False, "reclaimed": 0, "names": [], "skipped": [], "error": "unavailable"}
    try:
        return await _reclaim_idle(source)
    except Exception as err:  # noqa: BLE001 — a button press must get an answer
        log.warning("resource monitor: reclaim idle failed: %s", err)
        return {"ok": False, "reclaimed": 0, "names": [], "skipped": [], "error": str(err)}


_reclaim_now_count: Callable[[str], Awaitable[dict[str, Any]]] | None = None


def set_reclaim_now_count(fn: Callable[[str], Awaitable[dict[str, Any]]] | None) -> None:
    global _reclaim_now_count
    _reclaim_now_count = fn


async def reclaim_now_count(source: str = "") -> dict[str, Any]:
    """How many panes "reclaim now" (reclaim_idle) would take right now for
    ``source``, by the same rule: {ok, count, skipped}."""
    if _reclaim_now_count is None:
        return {"ok": False, "count": 0, "skipped": [], "error": "unavailable"}
    try:
        return await _reclaim_now_count(source)
    except Exception as err:  # noqa: BLE001 — a count must get an answer
        log.warning("resource monitor: reclaim-now count failed: %s", err)
        return {"ok": False, "count": 0, "skipped": [], "error": str(err)}


def set_reclaimable(fn: Callable[[], list[dict[str, Any]]] | None) -> None:
    global _reclaimable
    _reclaimable = fn


def pane_usage() -> list[dict[str, Any]]:
    """Every live pane as {pane_id, name, bytes, busy, display_status}, heaviest first.

    The whole process tree of each pane (the CLI and what it started), measured
    the way the memory panel measures it. Blocking: run it off the loop.
    """
    from . import agent_messaging, app, process_memory

    groups = app.get_terminals().memory_pid_groups()
    measured = process_memory.footprints([pid for _, pids in groups.values() for pid in pids])
    totals: dict[str, int] = {}
    for pane_id, pids in groups.values():
        if pane_id:
            totals[pane_id] = totals.get(pane_id, 0) + sum(measured.get(pid, 0) for pid in pids)
    known = {p.pane_id: p for p in agent_messaging.list_panes()}
    rows = []
    for pane_id, used in totals.items():
        pane = known.get(pane_id)
        rows.append({
            "pane_id": pane_id,
            "name": (pane.qualified_name or pane.name) if pane else pane_id,
            "bytes": used,
            "busy": bool(pane.busy) if pane else False,
            "display_status": pane.display_status if pane else "",
        })
    return sorted(rows, key=lambda r: -r["bytes"])


def reclaimable_panes() -> list[dict[str, Any]]:
    """The panes the chat notices offer to reclaim (R2's rule), heaviest first; [] until
    R2 registers one. Blocking."""
    if _reclaimable is None:
        return []
    try:
        rows = list(_reclaimable())
    except Exception as err:  # noqa: BLE001 — a notice goes out without the list
        log.warning("resource monitor: listing reclaimable panes failed: %s", err)
        return []
    return sorted(rows, key=lambda r: -int(r.get("bytes") or 0))


async def _broadcast(event: dict[str, Any]) -> None:
    from . import app

    await app.broadcast_main_windows(event)


async def _set_level(level: str, sample: Sample | None, now: float | None = None) -> None:
    """Record a reading; tell listeners and windows when the level changed."""
    global _level, _since, _sample
    _sample = sample
    if level == _level:
        return
    previous, _level = _level, level
    _since = time.time() if now is None else now
    log.info("resource level %s -> %s: %s", previous, level, sample.as_dict() if sample else None)
    sample_dict = sample.as_dict() if sample is not None else None
    for fn in list(_listeners):
        try:
            result = fn(level, previous, sample_dict)
            if inspect.isawaitable(result):
                await result
        except Exception as err:  # noqa: BLE001 — one listener must not silence the rest
            log.warning("resource monitor: a level listener failed: %s", err)
    try:
        await _broadcast(make_event("resource.level_changed", {
            "enabled": _enabled, "level": level, "previous": previous, "since": _since, "sample": sample_dict,
        }))
    except Exception as err:  # noqa: BLE001
        log.warning("resource monitor: the level event failed: %s", err)


def _next_level(wanted: str) -> str:
    """Rise at once; fall only after RECOVER_READINGS readings in a row."""
    global _lower_streak
    if _RANK[wanted] >= _RANK[_level]:
        _lower_streak = 0
        return wanted
    _lower_streak += 1
    if _lower_streak < RECOVER_READINGS:
        return _level
    _lower_streak = 0
    return wanted


def _settings() -> dict[str, Any]:
    from . import app

    try:
        return app.ui_settings_store.get()
    except Exception as err:  # noqa: BLE001 — unreadable settings keep the defaults
        log.warning("resource monitor: reading ui settings failed: %s", err)
        return {}


def _on(settings: dict[str, Any], key: str) -> bool:
    return settings.get(key) is not False


async def tick(raw: dict[str, Any] | None = None, settings: dict[str, Any] | None = None,
               now: float | None = None) -> None:
    """One reading: classify it, move the level, act on a turn to critical."""
    global _enabled, _alert_spent
    settings = await asyncio.to_thread(_settings) if settings is None else settings
    enabled = _on(settings, MONITOR_KEY)
    if not enabled:
        if _enabled:
            _enabled = False
            await _set_level(NORMAL, None, now)
            _alert_spent = False
        return
    _enabled = True
    sample = Sample.from_dict(osplat.read_memory_pressure() if raw is None else raw)
    previous = _level
    await _set_level(_next_level(classify(sample)), sample, now)
    if _level == NORMAL:
        _alert_spent = False
    if _level == CRITICAL and previous != CRITICAL:
        await _on_critical(sample, settings, time.time() if now is None else now)


# ---- what a turn to critical does (S7 snapshot, S5 chat notice) --------------


def _snapshot_dir() -> Path:
    from .applog import app_data_dir

    return app_data_dir() / SNAPSHOT_DIR


def build_snapshot(sample: Sample, panes: list[dict[str, Any]], processes: list[dict[str, Any]],
                   jobs: list[dict[str, Any]], now: float) -> dict[str, Any]:
    """The snapshot document. Names, sizes and times only: no message text, no
    command-line arguments, no secrets."""
    pane_of: dict[int, str] = {}
    from . import app

    try:
        for pane_id, pids in app.get_terminals().memory_pid_groups().values():
            for pid in pids:
                pane_of[pid] = pane_id
    except Exception:  # noqa: BLE001 — the snapshot goes out without the mapping
        pass
    measured = osplat.resource_probe.sample([p["pid"] for p in processes]) if processes else {}
    rows = []
    for proc in processes:
        footprint = measured.get(proc["pid"], (None, 0.0))[0]
        rows.append({**proc, "bytes": footprint if footprint is not None else proc.get("rss_bytes"),
                     "pane_id": pane_of.get(proc["pid"], "")})
    rows.sort(key=lambda r: -(r["bytes"] or 0))
    return {
        "kind": "resource-critical",
        "version": 1,
        "at": datetime.fromtimestamp(now).astimezone().isoformat(timespec="seconds"),
        "level": CRITICAL,
        "sample": sample.as_dict(),
        "memory_kind": osplat.resource_probe.memory_kind(),
        "processes": rows[:SNAPSHOT_PROCESSES],
        "process_count": len(processes),
        "panes": panes,
        "scheduler": jobs,
    }


async def _scheduler_queue() -> list[dict[str, Any]]:
    from . import scheduler

    try:
        jobs = await scheduler.get_service().store.list_jobs()
    except Exception as err:  # noqa: BLE001
        log.warning("resource monitor: reading the scheduler failed: %s", err)
        return []
    out = []
    for job in jobs:
        state = job.get("state") or {}
        out.append({
            "id": job.get("id"), "name": str(job.get("name") or "")[:80], "enabled": bool(job.get("enabled")),
            "action": (job.get("action") or {}).get("kind"), "next_run_at": state.get("next_run_at"),
            "running_at": state.get("running_at"), "last_status": state.get("last_status"),
        })
    return out


def write_snapshot(doc: dict[str, Any], directory: Path | None = None) -> Path:
    """Write one snapshot and keep only the newest SNAPSHOT_KEEP. Blocking."""
    directory = directory or _snapshot_dir()
    directory.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(directory, 0o700)
    except OSError:
        pass
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = directory / f"{SNAPSHOT_PREFIX}{stamp}.json"
    n = 1
    while path.exists():
        n += 1
        path = directory / f"{SNAPSHOT_PREFIX}{stamp}-{n}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    old = sorted(directory.glob(f"{SNAPSHOT_PREFIX}*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for stale in old[SNAPSHOT_KEEP:]:
        try:
            stale.unlink()
        except OSError:
            pass
    return path


async def _snapshot(sample: Sample, panes: list[dict[str, Any]], now: float) -> None:
    processes, jobs = await asyncio.gather(asyncio.to_thread(osplat.list_processes), _scheduler_queue())
    doc = await asyncio.to_thread(build_snapshot, sample, panes, processes, jobs, now)
    path = await asyncio.to_thread(write_snapshot, doc)
    log.warning("resource critical: diagnostic snapshot written to %s", path)


async def _alert(sample: Sample, panes: list[dict[str, Any]]) -> None:
    from .channels import get_manager

    manager = get_manager()
    if manager is not None:
        await manager.notify_resource_critical(sample.as_dict(), panes[:ALERT_PANES])


async def _on_critical(sample: Sample, settings: dict[str, Any], now: float) -> None:
    global _alert_spent, _alerted_at, _snapshot_at
    want_snapshot = _on(settings, SNAPSHOT_KEY) and (_snapshot_at is None or now - _snapshot_at >= SNAPSHOT_EVERY_S)
    want_alert = _on(settings, ALERTS_KEY) and not _alert_spent \
        and (_alerted_at is None or now - _alerted_at >= ALERT_EVERY_S)
    if not (want_snapshot or want_alert):
        return
    try:
        panes = await asyncio.to_thread(pane_usage)
    except Exception as err:  # noqa: BLE001 — both still go out, without the pane list
        log.warning("resource monitor: measuring panes failed: %s", err)
        panes = []
    pane_rows = [{"pane_id": p["pane_id"], "name": p["name"], "bytes": p["bytes"],
                  "display_status": p.get("display_status", "")} for p in panes]
    if want_snapshot:
        _snapshot_at = now
        try:
            await _snapshot(sample, pane_rows, now)
        except Exception as err:  # noqa: BLE001 — a failed snapshot must not stop the alert
            log.warning("resource monitor: the diagnostic snapshot failed: %s", err)
    if want_alert:
        _alert_spent = True
        _alerted_at = now
        try:
            await _alert(sample, pane_rows)
        except Exception as err:  # noqa: BLE001
            log.warning("resource monitor: the chat alert failed: %s", err)


# ---- the loop -----------------------------------------------------------------


async def _loop() -> None:
    while True:
        try:
            await tick()
        except Exception as err:  # noqa: BLE001 — one bad reading must not end the watch
            log.warning("resource monitor: a reading failed: %s", err)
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


async def handle_current(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    await session.send_json(make_response(msg_id, msg_type, current()))


async def _main_window(session: Any, msg_id: str, msg_type: str) -> bool:
    from . import app

    if app.is_main_window(session):
        return True
    await session.send_json(make_error(msg_id, msg_type, "FORBIDDEN", "only a Navide main window can do this"))
    return False


async def handle_reclaim_now_count(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """The count on the window's "reclaim now" button: the same rule the
    button's press runs (reclaim_idle)."""
    if await _main_window(session, msg_id, msg_type):
        await session.send_json(make_response(msg_id, msg_type, await reclaim_now_count()))


async def handle_reclaim_now(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """The window's "reclaim now" button: {ok, reclaimed, names, skipped}."""
    if await _main_window(session, msg_id, msg_type):
        await session.send_json(make_response(msg_id, msg_type, await reclaim_idle("window")))


HANDLERS = {
    "resource.current": handle_current,
    "resource.reclaim_now_count": handle_reclaim_now_count,
    "resource.reclaim_now": handle_reclaim_now,
}


def _reset_for_tests() -> None:
    global _level, _since, _sample, _enabled, _reclaim_idle, _reclaimable, _reclaim_now_count
    global _lower_streak, _alert_spent, _alerted_at, _snapshot_at
    _listeners.clear()
    _level, _since, _sample, _enabled = NORMAL, 0.0, None, True
    _reclaim_idle = _reclaimable = _reclaim_now_count = None
    _lower_streak = 0
    _alert_spent = False
    _alerted_at = _snapshot_at = None


__all__ = [
    "CRITICAL", "LEVELS", "NORMAL", "WARNING", "Sample", "add_listener", "classify", "current", "current_level",
    "pane_usage", "reclaim_idle", "reclaim_now_count", "reclaimable_panes", "set_reclaim_idle", "set_reclaim_now_count",
    "set_reclaimable", "start", "stop",
]
