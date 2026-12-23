"""Event-latency probe for tests that drive a real macOS FSEvents observer.

A stuck fseventsd (a core near 100% for days, until the Mac restarts) delays
events by seconds and drops most of a burst: 200 writes, 78 events, the first
2.7 s late. Watcher tests then fail as "the observer stopped delivering events"
or a watcher that never arms, which reads as a bug in the code under test. The
probe runs first and fails with the host's readings instead.
"""

from __future__ import annotations

import functools
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

PROBE_TIMEOUT_S = 5.0
# watchdog asks FSEvents for 0.01 s; a healthy host delivers well under this.
MAX_LATENCY_S = 2.0
_PROBE_PREFIX = "fsevents-probe-"


def fseventsd_cpu() -> str:
    """fseventsd's CPU as ps reports it, or why it could not be read."""
    try:
        pids = subprocess.run(
            ["pgrep", "-x", "fseventsd"], capture_output=True, text=True, timeout=5
        ).stdout.split()
        if not pids:
            return "unknown (no fseventsd process)"
        cpu = subprocess.run(
            ["ps", "-o", "%cpu=", "-p", pids[0]], capture_output=True, text=True, timeout=5
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return f"unknown ({exc})"
    return f"{cpu}%" if cpu else "unknown"


@functools.cache
def _probe_latency(timeout: float) -> float | None:
    """Seconds from a probe write to its event, or None when none arrived.

    A fresh probe file every half second: a write made before the stream is
    reading is never reported, so one write alone could time out on its own.
    """
    from watchdog.events import FileSystemEventHandler
    from watchdog.observers import Observer

    written: dict[str, float] = {}
    latency: list[float] = []
    arrived = threading.Event()

    class _Handler(FileSystemEventHandler):
        def on_any_event(self, event) -> None:  # noqa: ANN001
            name = os.path.basename(str(event.src_path))
            if name in written and not arrived.is_set():
                latency.append(time.monotonic() - written[name])
                arrived.set()

    with tempfile.TemporaryDirectory() as tmp:
        watched = Path(tmp).resolve()
        observer = Observer()
        observer.schedule(_Handler(), str(watched))
        observer.start()
        try:
            deadline = time.monotonic() + timeout
            n = 0
            while time.monotonic() < deadline and not arrived.is_set():
                name = f"{_PROBE_PREFIX}{n}.txt"
                written[name] = time.monotonic()
                (watched / name).write_text("x", encoding="utf-8")
                n += 1
                arrived.wait(min(0.5, max(0.0, deadline - time.monotonic())))
        finally:
            observer.stop()
            observer.join()
    return latency[0] if latency else None


def require_prompt_fsevents(
    timeout: float = PROBE_TIMEOUT_S, max_latency: float = MAX_LATENCY_S
) -> None:
    """Fail with fseventsd's latency and CPU when the host cannot deliver file
    events in time. Measured once per test process; a no-op off macOS."""
    if sys.platform != "darwin":
        return
    latency = _probe_latency(timeout)
    if latency is not None and latency <= max_latency:
        return
    seen = f"no event within {timeout:.1f}s" if latency is None else f"{latency:.1f}s"
    pytest.fail(
        f"fseventsd is not delivering file events in time: probe latency {seen} "
        f"(limit {max_latency:.1f}s), fseventsd CPU {fseventsd_cpu()}. The host is the "
        "cause, not the code under test: a stuck fseventsd recovers only on restart, "
        "so restart the Mac and run again.",
        pytrace=False,
    )
