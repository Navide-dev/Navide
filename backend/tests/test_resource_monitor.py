"""Machine memory pressure levels and the interface R2/R3 build on (resource_monitor).

2026-11-29: memory and swap ran out, macOS suspended Navide's main process,
and nothing in Navide had seen it coming (plan mac-1129_572d9a, S1).
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from agent_team_backend import resource_monitor as rm


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    rm._reset_for_tests()
    sent: list[dict[str, Any]] = []

    async def fake_broadcast(event: dict[str, Any]) -> None:
        sent.append(event)

    monkeypatch.setattr(rm, "_broadcast", fake_broadcast)
    rm._sent = sent  # type: ignore[attr-defined]
    yield
    rm._reset_for_tests()


def test_level_is_normal_before_any_reading() -> None:
    assert rm.current_level() == rm.NORMAL
    assert rm.current()["sample"] is None


def test_a_level_change_tells_listeners_and_windows_once() -> None:
    seen: list[tuple[str, str]] = []

    async def on_change(level: str, previous: str, sample: dict | None) -> None:
        seen.append((level, previous))

    rm.add_listener(on_change)
    sample = rm.Sample(pressure="critical", available_bytes=71 << 20)
    asyncio.run(rm._set_level(rm.CRITICAL, sample, now=10.0))
    asyncio.run(rm._set_level(rm.CRITICAL, sample, now=25.0))  # unchanged: no second event
    assert seen == [(rm.CRITICAL, rm.NORMAL)]
    events = rm._sent  # type: ignore[attr-defined]
    assert [e["type"] for e in events] == ["resource.level_changed"]
    assert events[0]["payload"]["level"] == rm.CRITICAL
    assert events[0]["payload"]["sample"]["available_bytes"] == 71 << 20
    assert rm.current_level() == rm.CRITICAL
    assert rm.current()["since"] == 10.0


def test_a_failing_listener_does_not_silence_the_others() -> None:
    seen: list[str] = []

    def bad(*_a: Any) -> None:
        raise RuntimeError("boom")

    rm.add_listener(bad)
    rm.add_listener(lambda level, _p, _s: seen.append(level))
    asyncio.run(rm._set_level(rm.WARNING, None))
    assert seen == [rm.WARNING]


def test_unsubscribe_stops_the_listener() -> None:
    seen: list[str] = []
    remove = rm.add_listener(lambda level, _p, _s: seen.append(level))
    remove()
    asyncio.run(rm._set_level(rm.WARNING, None))
    assert seen == []


def test_reclaim_idle_without_r2_is_unavailable_and_then_delegates() -> None:
    assert asyncio.run(rm.reclaim_idle("chat")) == {"ok": False, "reclaimed": [], "error": "unavailable"}

    async def reclaim(source: str) -> dict[str, Any]:
        return {"ok": True, "reclaimed": [f"from-{source}"]}

    rm.set_reclaim_idle(reclaim)
    assert asyncio.run(rm.reclaim_idle("chat")) == {"ok": True, "reclaimed": ["from-chat"]}


def test_reclaimable_panes_are_heaviest_first_and_never_raise() -> None:
    assert rm.reclaimable_panes() == []
    rm.set_reclaimable(lambda: [{"pane_id": "a", "name": "a", "bytes": 1}, {"pane_id": "b", "name": "b", "bytes": 9}])
    assert [r["pane_id"] for r in rm.reclaimable_panes()] == ["b", "a"]

    def broken() -> list[dict[str, Any]]:
        raise RuntimeError("boom")

    rm.set_reclaimable(broken)
    assert rm.reclaimable_panes() == []
