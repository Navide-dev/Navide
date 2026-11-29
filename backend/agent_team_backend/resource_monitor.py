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
- ``set_reclaim_idle(fn)``: R2 registers the action behind the chat's
  "reclaim idle panes" button, ``async fn(source: str) -> {ok, reclaimed:
  [names], error?}``. ``reclaim_idle(source)`` calls it; until R2 registers
  one it answers ``{ok: False, error: "unavailable"}``.
- ``set_reclaimable(fn)``: R2 registers which panes it would reclaim,
  ``fn() -> [{pane_id, name, bytes}]``; ``reclaimable_panes()`` lists them
  (heaviest first) for the chat notices.

Window messages:

- request ``resource.current`` -> ``current()``.
- event ``resource.level_changed`` ``{level, previous, since, sample}`` to
  every main window.
"""

from __future__ import annotations

import inspect
import logging
import time
from dataclasses import asdict, dataclass
from typing import Any, Awaitable, Callable

from .ipc import make_event, make_response

log = logging.getLogger(__name__)

NORMAL = "normal"
WARNING = "warning"
CRITICAL = "critical"
LEVELS = (NORMAL, WARNING, CRITICAL)

#: ui_settings key; default on (missing means on).
MONITOR_KEY = "agentTeam.resources.monitor"

#: How often the machine is read.
INTERVAL_S = 15.0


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


Listener = Callable[[str, str, "dict[str, Any] | None"], "Awaitable[None] | None"]

_listeners: list[Listener] = []
_level = NORMAL
_since = 0.0
_sample: Sample | None = None
_enabled = True
_reclaim_idle: Callable[[str], Awaitable[dict[str, Any]]] | None = None
_reclaimable: Callable[[], list[dict[str, Any]]] | None = None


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
        return {"ok": False, "reclaimed": [], "error": "unavailable"}
    try:
        return await _reclaim_idle(source)
    except Exception as err:  # noqa: BLE001 — a button press must get an answer
        log.warning("resource monitor: reclaim idle failed: %s", err)
        return {"ok": False, "reclaimed": [], "error": str(err)}


def set_reclaimable(fn: Callable[[], list[dict[str, Any]]] | None) -> None:
    global _reclaimable
    _reclaimable = fn


def reclaimable_panes() -> list[dict[str, Any]]:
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
            "level": level, "previous": previous, "since": _since, "sample": sample_dict,
        }))
    except Exception as err:  # noqa: BLE001
        log.warning("resource monitor: the level event failed: %s", err)


async def handle_current(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    await session.send_json(make_response(msg_id, msg_type, current()))


HANDLERS = {"resource.current": handle_current}


def _reset_for_tests() -> None:
    global _level, _since, _sample, _enabled, _reclaim_idle, _reclaimable
    _listeners.clear()
    _level, _since, _sample, _enabled = NORMAL, 0.0, None, True
    _reclaim_idle = _reclaimable = None


__all__ = [
    "CRITICAL", "LEVELS", "NORMAL", "WARNING", "Sample", "add_listener", "current", "current_level",
    "reclaim_idle", "reclaimable_panes", "set_reclaim_idle", "set_reclaimable",
]
