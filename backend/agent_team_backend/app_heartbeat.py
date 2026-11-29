"""Tell the user when the app's main process stops beating (plan mac-1129_572d9a, B2).

On 2026-11-29 00:36 macOS ran out of swap and suspended Navide's main process
(memorystatus "swap exhaustion"). The window froze until a reboot at 11:20,
while this backend, the panes and their CLIs kept running and noticed nothing.

The main process posts ``/app/heartbeat`` every 15 s with its host token. When
the beats stop for SILENT_AFTER_S while the backend itself is running on time,
backend.log gets a line and the main bot's direct chat gets one notice, with
what to try. One notice per silence: the next beat ends it, logs how long it
lasted, and re-arms the watch. Nothing is killed or restarted from here.

What it must not mistake for a silent app:

- A main process that never beat (dev web mode, an older app, tests): the
  watch arms on the first beat only.
- A stalled backend: beats queued behind a stuck loop or a suspended backend
  look like silence. A tick that wakes more than STALL_S late restarts the
  count, so the main process always gets a full SILENT_AFTER_S of a running
  backend before it is called silent. The same covers a machine that slept on
  a platform whose monotonic clock counts sleep.
- App Nap: macOS may coalesce a hidden app's timers. SILENT_AFTER_S is eight
  missed beats, well above that.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time

log = logging.getLogger(__name__)

#: How long the main process may be silent before it is reported.
SILENT_AFTER_S = 120.0
#: How often the watch looks.
TICK_S = 5.0
#: A tick this much later than due means the backend itself was not running.
STALL_S = 5.0

_lock = threading.Lock()
_last_beat: float | None = None
_backend_resumed_at = 0.0
_alerted_at: float | None = None
_task: asyncio.Task[None] | None = None


def beat(now: float | None = None) -> None:
    """A heartbeat from the main process arrived."""
    global _last_beat, _alerted_at
    now = time.monotonic() if now is None else now
    with _lock:
        if _alerted_at is not None and _last_beat is not None:
            log.warning("main heartbeat resumed: silent_s=%d", int(now - _last_beat))
        _last_beat = now
        _alerted_at = None


def backend_stalled(now: float | None = None) -> None:
    """The backend was not running for a while; restart the silence count."""
    global _backend_resumed_at
    with _lock:
        _backend_resumed_at = time.monotonic() if now is None else now


def due(now: float | None = None) -> float | None:
    """Seconds of silence when a notice is due now, else None. Marks it told."""
    global _alerted_at
    now = time.monotonic() if now is None else now
    with _lock:
        if _last_beat is None or _alerted_at is not None:
            return None
        if now - max(_last_beat, _backend_resumed_at) < SILENT_AFTER_S:
            return None
        _alerted_at = now
        return now - _last_beat


async def _notify(silent_s: float) -> None:
    log.warning(
        "main heartbeat missing: silent_s=%d parent_pid=%s; the Navide window is likely "
        "suspended by macOS (memory or swap exhausted) or frozen; panes and CLIs are still running",
        int(silent_s), os.environ.get("AGENT_TEAM_PARENT_PID", ""),
    )
    try:
        from .channels import get_manager

        manager = get_manager()
        if manager is not None:
            await manager.notify_app_unresponsive(max(1, int(silent_s // 60)))
    except Exception as err:  # noqa: BLE001 — a notice must never end the watch
        log.warning("main heartbeat: the chat notice failed: %s", err)


async def _loop() -> None:
    expected = time.monotonic() + TICK_S
    while True:
        await asyncio.sleep(max(0.0, expected - time.monotonic()))
        now = time.monotonic()
        if now - expected > STALL_S:
            backend_stalled(now)
        expected = now + TICK_S
        silent = due(now)
        if silent is not None:
            await _notify(silent)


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
    global _last_beat, _backend_resumed_at, _alerted_at
    with _lock:
        _last_beat = None
        _backend_resumed_at = 0.0
        _alerted_at = None
