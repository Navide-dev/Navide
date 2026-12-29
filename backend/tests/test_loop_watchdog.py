"""Loop-stall watchdog: does it name a stall the loop itself cannot report.

The point of the split design (issue #24) is that the reporter must not live on
the loop it watches, so every test here blocks the loop for real with
``time.sleep`` inside a coroutine and asserts the daemon thread still spoke.
"""

from __future__ import annotations

import asyncio
import gc
import logging
import re
import threading
import time

import pytest

from agent_team_backend import loop_watchdog


@pytest.fixture()
def fast_watchdog(monkeypatch: pytest.MonkeyPatch):
    """Same behaviour, test-scale timings."""
    monkeypatch.setattr(loop_watchdog, "TICK_INTERVAL_S", 0.02)
    monkeypatch.setattr(loop_watchdog, "STALL_THRESHOLD_S", 0.1)
    return loop_watchdog


class _Reports(logging.Handler):
    """Signals the watcher's reports about stalls inside _stall_loop, and
    whether any stall it reported is still waiting for its recovery."""

    def __init__(self) -> None:
        super().__init__()
        self.stalled = threading.Event()
        self.stalled_elsewhere = threading.Event()
        self.recovered = threading.Event()
        self.open = False

    def emit(self, record: logging.LogRecord) -> None:
        message = record.getMessage()
        if "stalled for" in message:
            self.open = True
            if "_stall_loop" in message:
                self.stalled.set()
            else:
                self.stalled_elsewhere.set()
        elif "recovered" in message:
            self.open = False
            if self.stalled.is_set():
                # Only the recovery from this stall: an earlier stall's can be
                # reported after _stall_loop has begun blocking the loop.
                self.recovered.set()


@pytest.fixture()
def reports():
    handler = _Reports()
    logger = logging.getLogger("agent_team_backend.loop_watchdog")
    logger.addHandler(handler)
    yield handler
    logger.removeHandler(handler)


def _messages(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]


def _episodes(caplog: pytest.LogCaptureFixture) -> list[bool]:
    """One entry per stall reported inside _stall_loop: whether the watcher's
    next report was its recovery. Stalls reported anywhere else are left out:
    on a loaded machine the loop can really go 0.1 s without turning outside
    any test stall (one CI-like run did, before the tick task first ran), and
    such a stall comes with its own recovery. A stall reported twice in one
    episode still shows: its first report is not followed by a recovery."""
    messages = _messages(caplog)
    return [
        i + 1 < len(messages) and "recovered" in messages[i + 1]
        for i, message in enumerate(messages)
        if "stalled for" in message and "_stall_loop" in message
    ]


async def _stall_loop(
    reports: _Reports, seconds: float = 0.0, await_recovery: bool = True
) -> None:
    """Block the event-loop thread until the watcher has reported the stall,
    then ``seconds`` more, then let the loop turn again until the recovery is
    reported. A stall of fixed length could pass unseen by a watcher thread
    the machine schedules late.

    The watcher reports one stall per episode, and a busy machine can start
    one just before this (the loop held in _tick_loop, say). Blocking the loop
    while that episode is open would merge this stall into it and never get
    its own report, so first let the loop turn until its recovery is reported;
    and if the watcher still reports a stall from elsewhere (its stack taken
    just before the block), let that one recover too and block again."""
    deadline = time.monotonic() + 30
    while True:
        while reports.open:
            assert time.monotonic() < deadline, "an earlier stall never recovered"
            await asyncio.sleep(0.01)
        reports.stalled.clear()
        reports.stalled_elsewhere.clear()
        reports.recovered.clear()
        while not (reports.stalled.is_set() or reports.stalled_elsewhere.is_set()):
            assert time.monotonic() < deadline, "the watcher never reported the stall"
            time.sleep(0.005)
        if reports.stalled.is_set():
            break
    time.sleep(seconds)
    deadline = time.monotonic() + 30
    while await_recovery and not reports.recovered.is_set():
        assert time.monotonic() < deadline, "the watcher never reported the recovery"
        await asyncio.sleep(0.01)


@pytest.mark.asyncio
async def test_stall_is_reported_with_the_loop_thread_stack(
    fast_watchdog, reports: _Reports, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING, logger="agent_team_backend.loop_watchdog")
    fast_watchdog.start(asyncio.get_running_loop())
    try:
        await asyncio.sleep(0.05)  # let the ticker stamp at least once
        await _stall_loop(reports)
    finally:
        await fast_watchdog.stop()

    # Only a stack of the *loop* thread, blocked in _stall_loop, counts: one
    # of any other thread would leave no stall here.
    stalls = [m for m in _messages(caplog) if "stalled for" in m and "_stall_loop" in m]
    assert len(stalls) == 1
    assert "test_loop_watchdog.py" in stalls[0]


@pytest.mark.asyncio
async def test_a_stall_just_before_the_measured_one_does_not_hide_it(
    fast_watchdog, reports: _Reports, caplog: pytest.LogCaptureFixture
) -> None:
    # A busy runner can hold the loop past the threshold right before
    # _stall_loop starts blocking it. The watcher reports one stall per
    # episode, so unless the loop turns long enough for it to see the
    # recovery, the stall the test measures is never reported on its own.
    caplog.set_level(logging.WARNING, logger="agent_team_backend.loop_watchdog")
    fast_watchdog.start(asyncio.get_running_loop())
    try:
        await asyncio.sleep(0.05)
        time.sleep(fast_watchdog.STALL_THRESHOLD_S * 3)
        await _stall_loop(reports)
    finally:
        await fast_watchdog.stop()

    stalls = [m for m in _messages(caplog) if "stalled for" in m and "_stall_loop" in m]
    assert len(stalls) == 1


@pytest.mark.asyncio
async def test_one_stall_logs_once_and_reports_recovery(
    fast_watchdog, reports: _Reports, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING, logger="agent_team_backend.loop_watchdog")
    fast_watchdog.start(asyncio.get_running_loop())
    try:
        await asyncio.sleep(0.05)
        # Long enough after the report for the watcher to poll many times.
        await _stall_loop(reports, 0.4)
    finally:
        await fast_watchdog.stop()

    assert _episodes(caplog) == [True]


class _LateEvent(threading.Event):
    """A stop event whose waits return late, as a watcher thread on a loaded
    machine does: every poll lands ``LATE_S`` after it should."""

    LATE_S = 0.6

    def wait(self, timeout: float | None = None) -> bool:
        result = super().wait(timeout)
        time.sleep(self.LATE_S)
        return result


@pytest.mark.asyncio
async def test_recovery_is_reported_when_the_watcher_wakes_late(
    fast_watchdog, reports: _Reports, caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The loop turned again (it ran stop()), so the stall is over whenever the
    # watcher gets to look. Judging that by the stamp's age when the thread
    # wakes dropped the report on CI's loaded Windows runner.
    caplog.set_level(logging.WARNING, logger="agent_team_backend.loop_watchdog")
    monkeypatch.setattr(fast_watchdog._watchdog, "_stop_requested", _LateEvent())
    fast_watchdog.start(asyncio.get_running_loop())
    try:
        await asyncio.sleep(0.05)
        await _stall_loop(reports, await_recovery=False)  # stop() follows at once
    finally:
        await fast_watchdog.stop()

    assert _episodes(caplog) == [True]


class _StopRaceEvent(threading.Event):
    """A watcher poll that times out just before stop() and runs again only
    well after it, as a thread descheduled at that moment does."""

    def wait(self, timeout: float | None = None) -> bool:
        result = super().wait(timeout)
        if not result:
            super().wait()  # until stop() has been requested
            time.sleep(loop_watchdog.STALL_THRESHOLD_S * 2)
        return result


@pytest.mark.asyncio
async def test_a_poll_that_lands_after_stop_reports_no_stall(
    fast_watchdog, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    # stop() cancels the tick task, so from then on the stamp ages without the
    # loop stalling; a poll that looks after that must not call it a stall.
    caplog.set_level(logging.WARNING, logger="agent_team_backend.loop_watchdog")
    monkeypatch.setattr(fast_watchdog._watchdog, "_stop_requested", _StopRaceEvent())
    fast_watchdog.start(asyncio.get_running_loop())
    await asyncio.sleep(0.1)
    await fast_watchdog.stop()

    assert _messages(caplog) == []


@pytest.mark.asyncio
async def test_rearms_after_recovery(
    fast_watchdog, reports: _Reports, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING, logger="agent_team_backend.loop_watchdog")
    fast_watchdog.start(asyncio.get_running_loop())
    try:
        await asyncio.sleep(0.05)
        await _stall_loop(reports, 0.2)
        await _stall_loop(reports, 0.2)  # reported only if the watcher re-armed
    finally:
        await fast_watchdog.stop()

    assert _episodes(caplog) == [True, True]


class _StallTimes(logging.Handler):
    """When each stall was reported, on the monotonic clock the probe uses."""

    def __init__(self) -> None:
        super().__init__()
        self.reports: list[tuple[float, float]] = []  # (reported at, stalled for)

    def emit(self, record: logging.LogRecord) -> None:
        found = re.search(r"stalled for ([\d.]+)s", record.getMessage())
        if found:
            self.reports.append((time.monotonic(), float(found.group(1))))


async def _probe_turns(turns: list[float]) -> None:
    """Record when the loop runs, every few ms, independently of the
    watchdog's own stamp: a gap between two turns is how long the loop
    really did not turn."""
    while True:
        turns.append(time.monotonic())
        await asyncio.sleep(0.005)


@pytest.mark.asyncio
async def test_healthy_loop_stays_silent(fast_watchdog) -> None:
    # A loaded machine can really keep the loop from turning for 0.1 s, and
    # the watchdog is right to say so. What must never happen is a stall
    # reported while the loop was turning: every report must fall on a gap
    # the probe measured of at least the threshold, less the watchdog's tick
    # interval (the stamp is up to one tick old when the loop stops).
    stall_times = _StallTimes()
    logger = logging.getLogger("agent_team_backend.loop_watchdog")
    logger.addHandler(stall_times)
    turns: list[float] = []
    probe = asyncio.create_task(_probe_turns(turns))
    await asyncio.sleep(0)
    fast_watchdog.start(asyncio.get_running_loop())
    try:
        await asyncio.sleep(0.3)
    finally:
        await fast_watchdog.stop()
        turns.append(time.monotonic())
        probe.cancel()
        logger.removeHandler(stall_times)

    least = fast_watchdog.STALL_THRESHOLD_S - fast_watchdog.TICK_INTERVAL_S
    gaps = [(a, b) for a, b in zip(turns, turns[1:]) if b - a >= least]
    for reported_at, stalled_for in stall_times.reports:
        # One decimal in the message: widen the window by its rounding.
        since = reported_at - stalled_for - 0.05
        assert any(a < reported_at and b > since for a, b in gaps), (
            f"stall reported at {reported_at:.3f} (for {stalled_for}s) while the "
            f"loop was turning; gaps >= {least:.2f}s: {gaps}"
        )


@pytest.mark.asyncio
async def test_stop_joins_the_watcher_thread(fast_watchdog) -> None:
    fast_watchdog.start(asyncio.get_running_loop())
    thread = fast_watchdog._watchdog._thread
    assert thread is not None and thread.daemon
    await fast_watchdog.stop()
    assert not thread.is_alive()
    assert fast_watchdog._watchdog._thread is None


# ── telling a wedged loop from a starved process (0.2.37 Windows VM) ────────
# A 30.9 s "stall" there had the loop thread in a non-blocking IOCP recv and
# the watcher's first report 16.8 s in, though it polls every 0.5 s: the whole
# process had stopped running. The reports now carry what tells the two apart.


@pytest.mark.asyncio
async def test_stall_report_says_how_long_since_the_watchers_previous_check(
    fast_watchdog, reports: _Reports, caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    caplog.set_level(logging.WARNING, logger="agent_team_backend.loop_watchdog")
    monkeypatch.setattr(fast_watchdog._watchdog, "_stop_requested", _LateEvent())
    fast_watchdog.start(asyncio.get_running_loop())
    try:
        await asyncio.sleep(0.05)
        await _stall_loop(reports, await_recovery=False)
    finally:
        await fast_watchdog.stop()

    stall = next(m for m in _messages(caplog) if "stalled for" in m and "_stall_loop" in m)
    found = re.search(r"watchdog's previous check ([\d.]+)s earlier", stall)
    assert found, stall
    assert float(found.group(1)) >= _LateEvent.LATE_S - 0.05


@pytest.mark.asyncio
async def test_recovery_report_names_the_process_cpu_spent_while_stalled(
    fast_watchdog, reports: _Reports, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING, logger="agent_team_backend.loop_watchdog")
    fast_watchdog.start(asyncio.get_running_loop())
    try:
        await asyncio.sleep(0.05)
        await _stall_loop(reports, 0.4)  # asleep, not computing: little CPU
    finally:
        await fast_watchdog.stop()

    messages = _messages(caplog)
    index = max(i for i, m in enumerate(messages) if "stalled for" in m and "_stall_loop" in m)
    recovery = messages[index + 1]
    found = re.search(r"recovered after ([\d.]+)s stalled \(process CPU ([\d.]+)s\)", recovery)
    assert found, recovery
    assert float(found.group(2)) < float(found.group(1))


@pytest.mark.asyncio
async def test_recovery_listeners_hear_how_long_the_loop_stalled(
    fast_watchdog, reports: _Reports, monkeypatch: pytest.MonkeyPatch
) -> None:
    # mcp_connect_watch re-checks the panes' MCP streams after a stall longer
    # than the CLIs' reconnect budget (2026-11-15).
    heard: list[float] = []
    monkeypatch.setattr(fast_watchdog, "_recovery_listeners", [])
    fast_watchdog.on_recovery(heard.append)
    fast_watchdog.on_recovery(heard.append)  # registered once
    fast_watchdog.start(asyncio.get_running_loop())
    try:
        await asyncio.sleep(0.05)
        await _stall_loop(reports, 0.4)
        for _ in range(100):
            if heard:
                break
            await asyncio.sleep(0.02)
    finally:
        await fast_watchdog.stop()

    assert len(heard) == 1 and heard[0] >= 0.3


# ── what else was going on: garbage collection and the other threads ────────


@pytest.mark.asyncio
async def test_a_slow_collection_is_logged_by_the_watcher_not_by_the_callback(
    fast_watchdog, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    caplog.set_level(logging.INFO, logger="agent_team_backend.loop_watchdog")
    monkeypatch.setattr(fast_watchdog, "GC_SLOW_S", 0.0)
    fast_watchdog.start(asyncio.get_running_loop())
    try:
        gc.collect()
        for _ in range(500):
            if "slow garbage collection" in caplog.text:
                break
            await asyncio.sleep(0.01)
    finally:
        await fast_watchdog.stop()

    slow = [r for r in caplog.records if "slow garbage collection" in r.getMessage()]
    assert slow and {r.threadName for r in slow} == {"loop-watchdog"}
    for record in slow:
        assert re.fullmatch(r"slow garbage collection: times=\d+ total=[\d.]+s longest=[\d.]+s \(generation \d\)",
                            record.getMessage())
    assert fast_watchdog._watchdog._on_gc not in gc.callbacks


@pytest.mark.asyncio
async def test_a_stall_says_what_was_collected_meanwhile(
    fast_watchdog, reports: _Reports, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING, logger="agent_team_backend.loop_watchdog")
    fast_watchdog.start(asyncio.get_running_loop())
    try:
        await asyncio.sleep(0.05)
        await _stall_loop(reports, await_recovery=False)
        fast_watchdog._watchdog._on_gc("start", {"generation": 2})
        time.sleep(0.05)
        fast_watchdog._watchdog._on_gc("stop", {"generation": 2})
    finally:
        await fast_watchdog.stop()

    recovery = _messages(caplog)[-1]
    found = re.search(r"garbage collection: times=(\d+) total=[\d.]+s longest=([\d.]+)s \(generation 2\)$", recovery)
    assert found, recovery
    assert int(found.group(1)) >= 1 and float(found.group(2)) >= 0.04


@pytest.mark.asyncio
async def test_what_was_collected_before_the_stall_counted_as_one_is_told_too(
    fast_watchdog, reports: _Reports, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The loop stops in a collection; the watcher looks (more than once) while
    # the stamp is still younger than the threshold.
    monkeypatch.setattr(fast_watchdog, "STALL_THRESHOLD_S", 1.0)
    caplog.set_level(logging.WARNING, logger="agent_team_backend.loop_watchdog")
    watchdog = fast_watchdog._watchdog
    fast_watchdog.start(asyncio.get_running_loop())
    try:
        await asyncio.sleep(0.05)
        watchdog._on_gc("start", {"generation": 2})
        time.sleep(0.05)
        watchdog._on_gc("stop", {"generation": 2})
        time.sleep(0.3)
        assert not watchdog._gc_runs  # read already
        await _stall_loop(reports)
    finally:
        await fast_watchdog.stop()

    messages = _messages(caplog)
    index = max(i for i, m in enumerate(messages) if "stalled for" in m and "_stall_loop" in m)
    found = re.search(r"garbage collection: times=\d+ total=[\d.]+s longest=([\d.]+)s", messages[index + 1])
    assert found and float(found.group(1)) >= 0.04, messages[index + 1]


def _parked(words: str, release: threading.Event) -> None:
    release.wait(30)
    del words


@pytest.mark.asyncio
async def test_a_stall_places_the_other_threads_without_a_value_or_a_name(
    fast_watchdog, reports: _Reports, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="agent_team_backend.loop_watchdog")
    words = "-".join(["what", "somebody", "typed"])
    release = threading.Event()
    parked = [threading.Thread(target=_parked, args=(words, release), name=words, daemon=True) for _ in range(2)]
    for thread in parked:
        thread.start()
    fast_watchdog.start(asyncio.get_running_loop())
    try:
        await asyncio.sleep(0.05)
        await _stall_loop(reports)
    finally:
        await fast_watchdog.stop()
        release.set()
        for thread in parked:
            thread.join()

    others = [r.getMessage() for r in caplog.records if "other threads during" in r.getMessage()]
    assert others and "_stall_loop" not in others[-1]
    lines = others[-1].splitlines()[1:]
    assert any(line.startswith("  2x ") and "test_loop_watchdog.py:" in line and " _parked" in line for line in lines)
    for line in lines:  # nothing but counts, file names, line numbers and functions
        assert re.fullmatch(r"  \d+x [^\s/\\]+:\S+ \S+( < [^\s/\\]+:\S+ \S+)*", line), line
    assert words not in caplog.text
