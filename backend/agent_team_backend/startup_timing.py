"""Phase durations of a backend start, written to the backend log.

A Windows start right after an install or upgrade took about 56s, 42s of it
before the first log line, and nothing recorded where that time went. Each
`mark` closes a phase; marks taken before logging is configured are held and
written by `flush`, together with how long the process had already been alive
when the interpreter got going (the PyInstaller bootloader's share).

Only phase names and seconds are logged: no paths, no user data, no tokens.
"""

from __future__ import annotations

import logging
import time

log = logging.getLogger("agent_team_backend.startup_timing")

_started = time.perf_counter()
_started_wall = time.time()
_last = _started
_pending: list[tuple[str, float, float]] = []
_flushed = False


def _process_age_at_interpreter_start() -> float | None:
    try:
        import psutil

        return max(0.0, _started_wall - psutil.Process().create_time())
    except Exception:  # noqa: BLE001 — a missing number must not stop a start
        return None


def _write(phase: str, took: float, total: float) -> None:
    log.info("startup phase %s: %.2fs (%.2fs since interpreter start)", phase, took, total)


def mark(phase: str) -> None:
    """Close the phase that began at the previous mark (or interpreter start)."""
    global _last
    now = time.perf_counter()
    took, total = now - _last, now - _started
    _last = now
    if _flushed:
        _write(phase, took, total)
    else:
        _pending.append((phase, took, total))


def flush() -> None:
    """Write the marks held so far; later marks are written as they come."""
    global _flushed
    if _flushed:
        return
    _flushed = True
    age = _process_age_at_interpreter_start()
    if age is not None:
        log.info("startup phase bootloader: %.2fs (process start to interpreter start)", age)
    for phase, took, total in _pending:
        _write(phase, took, total)
    _pending.clear()
