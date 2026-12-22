"""The limiter's memory: no key is kept as given, entries expire, and their
number is bounded, while the limit itself counts exactly as before."""

from __future__ import annotations

import pytest

from registry.ratelimit import SlidingWindowLimiter

IPV4 = "203.0.113.7"
IPV6 = "2001:db8::7"


def _memory(limiter: SlidingWindowLimiter) -> str:
    return repr(vars(limiter))


@pytest.mark.parametrize("address", [IPV4, IPV6])
def test_the_address_is_not_kept_in_memory(address: str) -> None:
    limiter = SlidingWindowLimiter(2, 600)
    assert limiter.allow(address, 0)
    assert len(limiter._hits) == 1
    assert address not in _memory(limiter)
    assert address.encode().hex() not in _memory(limiter)


def test_two_limiters_keep_different_values_for_one_address() -> None:
    first, second = SlidingWindowLimiter(2, 600), SlidingWindowLimiter(2, 600)
    first.allow(IPV4, 0)
    second.allow(IPV4, 0)
    assert set(first._hits).isdisjoint(second._hits)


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
    assert len(limiter._hits) == (2 if call == "allow" else 1)
    getattr(limiter, call)("198.51.100.1", 5000)
    assert len(limiter._hits) == (1 if call == "allow" else 0)


def test_the_number_of_entries_is_bounded_and_the_oldest_goes_first() -> None:
    limiter = SlidingWindowLimiter(1, 600, max_keys=3)
    for second, address in enumerate(["a", "b", "c", "d"]):
        assert limiter.allow(address, second)
    assert len(limiter._hits) == 3
    assert not limiter.exceeded("a", 4)
    assert all(limiter.exceeded(address, 4) for address in ("b", "c", "d"))


def test_calls_whose_times_arrive_out_of_order_leave_no_empty_entry() -> None:
    # Callers read the clock before taking the lock, so an earlier time can be
    # recorded after a later one.
    limiter = SlidingWindowLimiter(2, 600)
    limiter.allow(IPV4, 10.2)
    limiter.allow(IPV6, 10.1)
    assert not limiter.exceeded(IPV6, 610.15)
    assert all(limiter._hits.values())
    assert not limiter.exceeded("198.51.100.1", 2000)
    assert limiter.allow(IPV6, 2000)
    assert len(limiter._hits) == 1
