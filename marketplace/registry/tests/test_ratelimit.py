"""The limiter's memory: no key is kept as given, entries expire, and memory is
bounded without ever dropping a count that is still running."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from registry.app import create_app
from registry.ratelimit import SlidingWindowLimiter
from tests.phase2_helpers import cloud_settings

IPV4 = "203.0.113.7"
IPV6 = "2001:db8::7"


def _memory(limiter: SlidingWindowLimiter) -> str:
    return repr(vars(limiter))


@pytest.mark.parametrize("address", [IPV4, IPV6])
def test_the_address_is_not_kept_in_memory(address: str) -> None:
    limiter = SlidingWindowLimiter(2, 600)
    assert limiter.allow(address, 0)
    assert len(limiter._own) == 1
    assert address not in _memory(limiter)
    assert address.encode().hex() not in _memory(limiter)


def test_two_limiters_keep_different_values_for_one_address() -> None:
    first, second = SlidingWindowLimiter(2, 600), SlidingWindowLimiter(2, 600)
    first.allow(IPV4, 0)
    second.allow(IPV4, 0)
    assert set(first._own).isdisjoint(second._own)


@pytest.mark.parametrize(("address", "other"), [(IPV4, "203.0.113.8"), (IPV6, "2001:db8::8")])
def test_a_source_is_held_alone_until_the_window_passes(address: str, other: str) -> None:
    limiter = SlidingWindowLimiter(3, 600)
    for second in range(3):
        assert not limiter.exceeded(address, second)
        assert limiter.allow(address, second)
    assert limiter.exceeded(address, 3)
    assert not limiter.allow(address, 3)

    assert not limiter.exceeded(other, 3)
    assert limiter.allow(other, 3)

    # The window slides hit by hit: one slot is back when the first hit ages out.
    assert limiter.exceeded(address, 599.9)
    assert not limiter.exceeded(address, 600)
    assert limiter.allow(address, 600)
    assert limiter.exceeded(address, 600.5)


@pytest.mark.parametrize("call", ["allow", "exceeded"])
def test_expired_entries_leave_memory_on_any_later_call(call: str) -> None:
    limiter = SlidingWindowLimiter(2, 600)
    limiter.allow(IPV4, 0)
    limiter.allow(IPV6, 1)
    limiter.allow(IPV4, 300)
    getattr(limiter, call)("198.51.100.1", 601)
    # IPV6's only hit is over; IPV4 has one from second 300.
    assert len(limiter._own) == (2 if call == "allow" else 1)
    getattr(limiter, call)("198.51.100.1", 5000)
    assert len(limiter._own) == (1 if call == "allow" else 0)


FULL = [f"early-{i}" for i in range(20)]


def _full_limiter(hits_each: int) -> SlidingWindowLimiter:
    """A small limiter (20 own entries, 512 shared cells) whose own entries are all taken."""
    limiter = SlidingWindowLimiter(30, 600, max_keys=len(FULL), shared_cells=512)
    for source in FULL:
        for _ in range(hits_each):
            assert limiter.allow(source, 0)
    return limiter


def test_a_held_source_stays_held_however_many_others_come() -> None:
    limiter = _full_limiter(30)
    for i in range(5000):
        limiter.allow(f"flood-{i}", 1 + i / 100)
    assert all(limiter.exceeded(source, 599) for source in FULL)
    assert not any(limiter.exceeded(source, 600) for source in FULL)


def test_a_count_that_has_started_is_not_lost_either() -> None:
    limiter = _full_limiter(29)
    for i in range(5000):
        limiter.allow(f"flood-{i}", 1 + i / 100)
    assert limiter.allow(FULL[0], 60)
    assert limiter.exceeded(FULL[0], 60)


def test_a_new_source_is_still_counted_when_all_entries_are_taken() -> None:
    limiter = _full_limiter(1)
    passed = 0
    while passed < 100 and limiter.allow("newcomer", 1):
        passed += 1
    assert passed == 30
    assert limiter.exceeded("newcomer", 600.9)
    assert not limiter.exceeded("newcomer", 601)


def test_a_shared_count_does_not_start_again_when_entries_come_free() -> None:
    limiter = _full_limiter(1)
    for _ in range(29):
        assert limiter.allow("late", 300)
    # Second 700: the early entries are gone, the 29 hits still count.
    assert limiter.allow("late", 700)
    assert limiter.exceeded("late", 700)


def test_memory_is_bounded_however_many_sources_come() -> None:
    limiter = SlidingWindowLimiter(30, 600, max_keys=20, shared_cells=64)
    for _ in range(40):
        for i in range(500):
            limiter.allow(f"source-{i}", 1)
    assert len(limiter._own) == 20
    assert max(len(hits) for hits in limiter._own.values()) == 30
    assert len(limiter._shared) == 64 * 30


def test_a_source_that_never_stops_keeps_only_its_latest_hits() -> None:
    limiter = SlidingWindowLimiter(3, 600)
    for i in range(100):
        assert limiter.allow("steady", i * 250)
    assert list(limiter._own.values())[0].tolist() == [24250, 24500, 24750]


def test_a_modest_overflow_holds_hardly_any_innocent_source() -> None:
    limiter = _full_limiter(1)
    for i in range(10):  # ten more held sources: at most 20 of 512 cells
        for _ in range(30):
            limiter.allow(f"guesser-{i}", 1)
    held = sum(limiter.exceeded(f"innocent-{i}", 2) for i in range(2000))
    assert held < 40  # 2%; about 0.15% expected


def test_a_source_with_an_entry_of_its_own_shares_nothing() -> None:
    limiter = SlidingWindowLimiter(2, 600, max_keys=100, shared_cells=1)
    for i in range(100):
        assert limiter.allow(f"source-{i}", 1)
    assert limiter._shared is None
    assert not any(limiter.exceeded(f"source-{i}", 2) for i in range(100))


def test_calls_whose_times_arrive_out_of_order_leave_no_empty_entry() -> None:
    # Callers read the clock before taking the lock, so an earlier time can be
    # recorded after a later one.
    limiter = SlidingWindowLimiter(2, 600)
    limiter.allow(IPV4, 10.2)
    limiter.allow(IPV6, 10.1)
    assert not limiter.exceeded(IPV6, 610.15)
    assert all(limiter._own.values())
    assert not limiter.exceeded("198.51.100.1", 2000)
    assert limiter.allow(IPV6, 2000)
    assert len(limiter._own) == 1


def test_expired_entries_leave_memory_without_another_call() -> None:
    limiter = _full_limiter(1)
    limiter.allow("newcomer", 100)
    limiter.allow("second newcomer", 200)
    limiter.forget_expired(650)
    assert not limiter._own
    assert {100, 200} <= set(limiter._shared)
    limiter.forget_expired(700)
    assert set(limiter._shared) == {200, float("-inf")}
    limiter.forget_expired(800)
    assert limiter._shared is None


def test_the_running_app_clears_expired_entries_by_itself(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("registry.app.LIMITER_SWEEP_SECONDS", 0.05)
    app = create_app(cloud_settings(tmp_path))
    state = app.state.registry
    limiters = (state.rating_limiter, state.report_limiter, state.cloud_exchange_limiter)
    for limiter in limiters:
        limiter.allow("old", time.time() - 2 * limiter.window_seconds)
    with TestClient(app):
        deadline = time.monotonic() + 10
        while any(limiter._own for limiter in limiters) and time.monotonic() < deadline:
            time.sleep(0.02)
    assert not any(limiter._own for limiter in limiters)
