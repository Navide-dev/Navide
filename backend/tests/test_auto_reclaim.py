"""Auto-reclaim of idle, finished panes under memory pressure (auto_reclaim, plan mac-1129_572d9a S2).

The guards a pane is judged by live in the window (lib/idleReclaim.ts, tested
there); these tests cover what the backend decides: when a round is due, how
many go, which go first, which are kept for a schedule, and the off switch.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from agent_team_backend import auto_reclaim as ar
from agent_team_backend import resource_monitor as rm


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    rm._reset_for_tests()

    async def quiet(event: dict[str, Any]) -> None:
        return None

    monkeypatch.setattr(rm, "_broadcast", quiet)
    yield
    rm._reset_for_tests()


class FakeWindows:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.asked: list[int] = []
        self.reclaims: list[tuple[Any, list[str], str]] = []

    async def candidates(self, idle_minutes: int) -> list[dict[str, Any]]:
        self.asked.append(idle_minutes)
        return [dict(r) for r in self.rows]

    async def reclaim(self, window: Any, pane_ids: list[str], idle_minutes: int, reason: str) -> list[str]:
        self.reclaims.append((window, list(pane_ids), reason))
        self.rows = [r for r in self.rows if r["paneId"] not in pane_ids]
        return [f"name-{p}" for p in pane_ids]

    async def any_window(self) -> Any:
        return self.window

    window: Any = "w-any"

    #: The "reclaim now" rule's panes (no idle minutes); None: the same rows.
    now_rows: list[dict[str, Any]] | None = None
    #: Panes a window turns down when asked to reclaim now (started working).
    refuse_now: frozenset[str] = frozenset()

    async def now_candidates(self) -> list[dict[str, Any]]:
        return [dict(r) for r in (self.rows if self.now_rows is None else self.now_rows)]

    async def reclaim_now(self, window: Any, pane_ids: list[str]) -> list[str]:
        self.reclaims.append((window, list(pane_ids), "now"))
        return [f"name-{p}" for p in pane_ids if p not in self.refuse_now]


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def row(pane_id: str, touched: float, window: str = "w1") -> dict[str, Any]:
    return {"paneId": pane_id, "name": f"name-{pane_id}", "lastTouchedAt": touched, "window": window}


def make(rows, *, settings=None, live=0, scheduled=frozenset(), busy=frozenset()):
    clock = Clock()

    async def sched() -> set[str]:
        return set(scheduled)

    async def live_work(pane_ids: list[str], windows: Any = None) -> set[str]:
        return {p for p in pane_ids if p in busy}

    windows = FakeWindows(rows)
    r = ar.AutoReclaimer(
        windows, settings=lambda: settings or {}, live_count=lambda: live, scheduled=sched, clock=clock,
        live_work=live_work,
    )
    return r, windows, clock


def reclaimed_ids(windows: FakeWindows) -> list[str]:
    return [p for _w, ids, _r in windows.reclaims for p in ids]


# ── settings ──────────────────────────────────────────────────────────────────

def test_defaults_are_on_ten_minutes_and_a_cli_limit_sized_from_memory() -> None:
    cfg = ar.config_of({})
    assert cfg == ar.Config(
        enabled=True, idle_minutes=10,
        max_live_clis=ar.auto_memory_cap(ar.total_memory_bytes(), ar.ESTIMATE_BYTES_PER_CLI),
    )


def test_auto_memory_cap_scales_with_memory_and_keeps_a_floor() -> None:
    gb = 1024 ** 3
    assert ar.auto_memory_cap(32 * gb, ar.ESTIMATE_BYTES_PER_CLI) == 39
    assert ar.auto_memory_cap(64 * gb, ar.ESTIMATE_BYTES_PER_CLI) == 78
    assert ar.auto_memory_cap(2 * gb, ar.ESTIMATE_BYTES_PER_CLI) == ar.AUTO_FLOOR
    assert ar.auto_memory_cap(0, ar.ESTIMATE_BYTES_PER_CLI) == ar.AUTO_FLOOR


def test_the_three_live_cli_modes() -> None:
    gb = 1024 ** 3
    auto = {ar.MAX_LIVE_CLIS_MODE_KEY: "auto", ar.MAX_LIVE_CLIS_KEY: 7}
    assert ar.max_live_clis_of(auto, 32 * gb) == 39
    assert ar.max_live_clis_of({ar.MAX_LIVE_CLIS_MODE_KEY: "manual", ar.MAX_LIVE_CLIS_KEY: 7}, 32 * gb) == 7
    assert ar.max_live_clis_of({ar.MAX_LIVE_CLIS_MODE_KEY: "unlimited", ar.MAX_LIVE_CLIS_KEY: 7}, 32 * gb) is None
    # A number stored before the modes existed stays the user's choice.
    assert ar.max_live_clis_of({ar.MAX_LIVE_CLIS_KEY: 7}, 32 * gb) == 7
    assert ar.max_live_clis_of({ar.MAX_LIVE_CLIS_MODE_KEY: "junk"}, 32 * gb) == 39


def test_unlimited_never_reclaims_for_the_count() -> None:
    r, windows, _clock = make([row("a", 1)], settings={ar.MAX_LIVE_CLIS_MODE_KEY: "unlimited"}, live=10_000)
    assert asyncio.run(r.tick()) is None
    assert windows.reclaims == []


def test_pressure_with_no_pane_due_still_asks_a_window_for_idle_web_views() -> None:
    r, windows, clock = make([])
    rm._level = rm.WARNING
    r.on_level(rm.WARNING, rm.NORMAL, None)
    clock.now += ar.PRESSURE_HOLD_S
    assert asyncio.run(r.tick()) == {"ok": True, "reclaimed": []}
    assert windows.reclaims == [("w-any", [], ar.REASON_PRESSURE)]


def test_the_count_limit_with_no_pane_due_asks_no_window() -> None:
    r, windows, _clock = make([], settings={ar.MAX_LIVE_CLIS_KEY: 1}, live=5)
    asyncio.run(r.tick())
    assert windows.reclaims == []


def test_settings_are_read_and_junk_falls_back() -> None:
    cfg = ar.config_of({ar.AUTO_RECLAIM_KEY: False, ar.IDLE_MINUTES_KEY: "25", ar.MAX_LIVE_CLIS_KEY: 12})
    assert cfg == ar.Config(enabled=False, idle_minutes=25, max_live_clis=12)
    junk = ar.config_of({ar.IDLE_MINUTES_KEY: 0, ar.MAX_LIVE_CLIS_KEY: "many"})
    assert (junk.idle_minutes, junk.max_live_clis) == (10, 40)


# ── when a round is due ──────────────────────────────────────────────────────

def test_a_warning_shorter_than_two_minutes_reclaims_nothing() -> None:
    r, windows, clock = make([row("a", 1), row("b", 2)])
    rm._level = rm.WARNING
    r.on_level(rm.WARNING, rm.NORMAL, None)
    clock.now += ar.PRESSURE_HOLD_S - 1
    assert asyncio.run(r.tick()) is None
    assert windows.asked == [] and windows.reclaims == []


def test_a_warning_lasting_two_minutes_reclaims_the_oldest_first() -> None:
    r, windows, clock = make([row("new", 300), row("old", 100), row("mid", 200)])
    rm._level = rm.WARNING
    r.on_level(rm.WARNING, rm.NORMAL, None)
    clock.now += ar.PRESSURE_HOLD_S
    out = asyncio.run(r.tick())
    assert out == {"ok": True, "reclaimed": ["name-old", "name-mid"]}
    assert reclaimed_ids(windows) == ["old", "mid"]
    assert windows.reclaims[0][2] == ar.REASON_PRESSURE
    assert windows.asked == [ar.IDLE_MINUTES_DEFAULT]


def test_the_rounds_go_on_until_the_level_is_back_to_normal() -> None:
    r, windows, clock = make([row(str(i), i) for i in range(6)])
    rm._level = rm.WARNING
    r.on_level(rm.WARNING, rm.NORMAL, None)
    clock.now += ar.PRESSURE_HOLD_S
    asyncio.run(r.tick())
    asyncio.run(r.tick())
    assert reclaimed_ids(windows) == ["0", "1", "2", "3"]
    rm._level = rm.NORMAL
    r.on_level(rm.NORMAL, rm.WARNING, None)
    assert asyncio.run(r.tick()) is None
    assert reclaimed_ids(windows) == ["0", "1", "2", "3"]


def test_critical_counts_as_pressure_too() -> None:
    r, windows, clock = make([row("a", 1)])
    rm._level = rm.CRITICAL
    r.on_level(rm.WARNING, rm.NORMAL, None)
    clock.now += 60
    r.on_level(rm.CRITICAL, rm.WARNING, None)  # escalating does not restart the clock
    clock.now += 60
    asyncio.run(r.tick())
    assert reclaimed_ids(windows) == ["a"]


def test_more_live_clis_than_the_limit_reclaims_the_excess_without_any_warning() -> None:
    rows = [row(str(i), i) for i in range(10)]
    r, windows, _clock = make(rows, settings={ar.MAX_LIVE_CLIS_KEY: 5}, live=8)
    out = asyncio.run(r.tick())
    assert reclaimed_ids(windows) == ["0", "1", "2"]
    assert windows.reclaims[0][2] == ar.REASON_LIMIT
    assert out is not None and len(out["reclaimed"]) == 3


def test_at_or_under_the_limit_with_no_warning_does_nothing() -> None:
    r, windows, _clock = make([row("a", 1)], settings={ar.MAX_LIVE_CLIS_KEY: 5}, live=5)
    assert asyncio.run(r.tick()) is None
    assert windows.asked == []


def test_switched_off_does_nothing_under_pressure_or_over_the_limit() -> None:
    r, windows, clock = make(
        [row("a", 1)], settings={ar.AUTO_RECLAIM_KEY: False, ar.MAX_LIVE_CLIS_KEY: 1}, live=50,
    )
    rm._level = rm.CRITICAL
    r.on_level(rm.CRITICAL, rm.NORMAL, None)
    clock.now += 3600
    assert asyncio.run(r.tick()) is None
    assert windows.asked == [] and windows.reclaims == []



@pytest.mark.parametrize("mode", [ar.MODE_AUTO, ar.MODE_MANUAL, ar.MODE_UNLIMITED])
def test_the_master_switch_off_stops_every_mode(mode: str) -> None:
    r, windows, clock = make(
        [row("a", 1)],
        settings={ar.AUTO_RECLAIM_ALL_KEY: False, ar.MAX_LIVE_CLIS_MODE_KEY: mode, ar.MAX_LIVE_CLIS_KEY: 1},
        live=50,
    )
    rm._level = rm.CRITICAL
    r.on_level(rm.CRITICAL, rm.NORMAL, None)
    clock.now += 3600
    assert asyncio.run(r.tick()) is None
    assert windows.asked == [] and windows.reclaims == []


def test_the_master_switch_on_changes_nothing() -> None:
    base = {ar.IDLE_MINUTES_KEY: 25, ar.MAX_LIVE_CLIS_KEY: 12}
    assert ar.config_of({**base, ar.AUTO_RECLAIM_ALL_KEY: True}) == ar.config_of(base)
    assert ar.config_of(base).enabled is True
    r, windows, _clock = make([row("a", 1)], settings={ar.AUTO_RECLAIM_ALL_KEY: True, ar.MAX_LIVE_CLIS_KEY: 1}, live=2)
    asyncio.run(r.tick())
    assert windows.reclaims == [("w1", ["a"], ar.REASON_LIMIT)]

# ── which panes ──────────────────────────────────────────────────────────────

def test_a_pane_a_schedule_sends_to_is_kept() -> None:
    r, windows, _clock = make(
        [row("sched", 1), row("free", 2)], settings={ar.MAX_LIVE_CLIS_KEY: 1}, live=3, scheduled={"sched"},
    )
    asyncio.run(r.tick())
    assert reclaimed_ids(windows) == ["free"]


def test_each_window_reclaims_its_own_panes() -> None:
    r, windows, _clock = make(
        [row("a", 1, "w1"), row("b", 2, "w2"), row("c", 3, "w1")], settings={ar.MAX_LIVE_CLIS_KEY: 1}, live=4,
    )
    asyncio.run(r.tick())
    assert sorted((w, ids) for w, ids, _ in windows.reclaims) == [("w1", ["a", "c"]), ("w2", ["b"])]


def test_the_custom_idle_minutes_go_to_the_windows() -> None:
    r, windows, _clock = make([row("a", 1)], settings={ar.IDLE_MINUTES_KEY: 45, ar.MAX_LIVE_CLIS_KEY: 1}, live=2)
    asyncio.run(r.tick())
    assert windows.asked == [45]


def test_no_candidate_means_nothing_reclaimed_and_no_error() -> None:
    r, windows, _clock = make([], settings={ar.MAX_LIVE_CLIS_KEY: 1}, live=5)
    assert asyncio.run(r.tick()) == {"ok": True, "reclaimed": []}
    assert windows.reclaims == []


# ── the resource monitor seams ───────────────────────────────────────────────

def test_the_reclaim_idle_button_takes_every_candidate_even_when_auto_is_off() -> None:
    r, windows, _clock = make([row("a", 2), row("b", 1)], settings={ar.AUTO_RECLAIM_KEY: False})
    rm.set_reclaim_idle(r.reclaim_now)
    out = asyncio.run(rm.reclaim_idle("telegram"))
    assert out == {"ok": True, "reclaimed": 2, "names": ["name-a", "name-b"], "skipped": []}
    assert windows.reclaims[0][2] == "now"


# ── reclaim now ──────────────────────────────────────────────────────────────

def test_reclaim_now_ignores_idle_minutes_and_skips_scheduled_and_busy_panes() -> None:
    r, windows, _clock = make([], scheduled={"s"}, busy={"b"},
                              settings={ar.IDLE_MINUTES_KEY: 120})
    # Touched a moment ago: the window's "now" rule lists them all the same.
    windows.now_rows = [row("a", 999), row("s", 999), row("b", 999), row("c", 999, window="w2")]
    count = asyncio.run(r.count_now())
    out = asyncio.run(r.reclaim_now("window"))
    assert windows.asked == []  # never the idle-minutes question
    assert count == {"ok": True, "count": 2, "skipped": [{"reason": "scheduled", "count": 1},
                                                         {"reason": "background", "count": 1}]}
    assert out["reclaimed"] == count["count"] == 2
    assert sorted(out["names"]) == ["name-a", "name-c"]
    assert sorted(reclaimed_ids(windows)) == ["a", "c"]
    assert out["skipped"] == count["skipped"]


def test_reclaim_now_says_which_panes_started_working_meanwhile() -> None:
    r, windows, _clock = make([row("a", 1), row("b", 2)])
    windows.refuse_now = frozenset({"b"})
    out = asyncio.run(r.reclaim_now("phone"))
    assert out == {"ok": True, "reclaimed": 1, "names": ["name-a"], "skipped": [{"reason": "changed", "count": 1}]}


def test_reclaim_now_count_goes_through_the_monitor() -> None:
    r, _windows, _clock = make([row("a", 1)], scheduled={"a"})
    assert asyncio.run(rm.reclaim_now_count())["error"] == "unavailable"
    rm.set_reclaim_now_count(r.count_now)
    assert asyncio.run(rm.reclaim_now_count()) == {"ok": True, "count": 0,
                                                    "skipped": [{"reason": "scheduled", "count": 1}]}


def test_automatic_reclaim_still_asks_for_idle_minutes() -> None:
    r, windows, clock = make([row("a", 1)], settings={ar.IDLE_MINUTES_KEY: 30}, live=99)
    asyncio.run(r.tick())
    assert windows.asked == [30] and windows.reclaims[0][2] != "now"


def test_reclaimable_lists_what_the_last_look_found_minus_what_went() -> None:
    r, _windows, clock = make([row("a", 1), row("b", 2), row("c", 3)])
    rm.set_reclaimable(r.reclaimable)
    rm._level = rm.WARNING
    r.on_level(rm.WARNING, rm.NORMAL, None)
    clock.now += ar.PRESSURE_HOLD_S
    asyncio.run(r.tick())
    assert [p["pane_id"] for p in rm.reclaimable_panes()] == ["c"]
    assert rm.reclaimable_panes()[0] == {"pane_id": "c", "name": "name-c", "bytes": ar.ESTIMATE_BYTES_PER_CLI}


def test_plan_round_prefers_the_limit_over_the_pressure_batch() -> None:
    assert ar.plan_round(rm.WARNING, 0.0, 500.0, live=45, max_live=40) == (5, ar.REASON_LIMIT)
    assert ar.plan_round(rm.WARNING, 0.0, 500.0, live=10, max_live=40) == (ar.PRESSURE_BATCH, ar.REASON_PRESSURE)
    assert ar.plan_round(rm.NORMAL, None, 500.0, live=10, max_live=40) == (0, None)


# ── what the backend reads itself ────────────────────────────────────────────

def test_live_cli_count_skips_placeholders_offline_windows_and_embedded_panels(tmp_path) -> None:
    from agent_team_backend import agent_messaging

    agent_messaging._reset_for_test()
    try:
        ws = str(tmp_path)
        agent_messaging.register("live1", "a", ws, agent_key="claude")
        agent_messaging.register("live2", "b", ws, agent_key="codex")
        agent_messaging.register("card", "c", ws, agent_key="claude", realized=False)
        agent_messaging.register("dock", "d", ws, agent_key="claude", surface="plans")
        agent_messaging.register("gone", "e", ws, agent_key="claude").offline_since = 1.0
        assert ar.live_cli_count() == 2
    finally:
        agent_messaging._reset_for_test()


def test_scheduled_panes_are_the_targets_of_enabled_jobs_only(tmp_path, monkeypatch) -> None:
    from agent_team_backend import agent_messaging, scheduler

    ws = str(tmp_path)
    jobs = [
        {"enabled": True, "action": {"kind": "message", "workspace": ws, "pane_name": "by-name", "text": "x"}},
        {"enabled": True, "action": {"kind": "message", "workspace": ws, "pane_id": "by-id", "text": "x"}},
        {"enabled": False, "action": {"kind": "message", "workspace": ws, "pane_name": "off", "text": "x"}},
    ]

    class Store:
        async def list_jobs(self):
            return jobs

    class Service:
        store = Store()

    monkeypatch.setattr(scheduler, "get_service", lambda: Service())
    agent_messaging._reset_for_test()
    try:
        agent_messaging.register("p-name", "by-name", ws)
        agent_messaging.register("by-id", "whatever", ws)
        agent_messaging.register("p-off", "off", ws)
        agent_messaging.register("p-free", "free", ws)
        assert asyncio.run(ar.scheduled_pane_ids()) == {"p-name", "by-id"}
    finally:
        agent_messaging._reset_for_test()


def test_the_reclaim_now_count_matches_what_the_button_would_take_and_reclaims_nothing() -> None:
    r, windows, _clock = make([row("a", 2), row("b", 1), row("c", 3)], scheduled={"c"})
    rm.set_reclaim_now_count(r.count_now)
    assert asyncio.run(rm.reclaim_now_count()) == {"ok": True, "count": 2, "skipped": [{"reason": "scheduled", "count": 1}]}
    assert windows.reclaims == []


def test_the_reclaim_now_count_is_unavailable_until_registered() -> None:
    assert asyncio.run(rm.reclaim_now_count())["error"] == "unavailable"


# ── a chat's "reclaim idle panes" keeps its 0.2.58 rule ─────────────────────

def test_a_chats_reclaim_keeps_the_idle_minutes_rule_and_its_round() -> None:
    r, windows, _clock = make([row("a", 2), row("b", 1), row("s", 3)], scheduled={"s"}, busy={"a"},
                              settings={ar.IDLE_MINUTES_KEY: 45, ar.AUTO_RECLAIM_KEY: False})
    # The "now" rule would list another pane; a chat must not take it.
    windows.now_rows = [row("fresh", 999)]
    rm.set_reclaim_idle(r.reclaim_now)
    rm.set_reclaim_now_count(r.count_now)
    count = asyncio.run(rm.reclaim_now_count("chat:telegram"))
    out = asyncio.run(rm.reclaim_idle("chat:telegram"))
    assert windows.asked == [45, 45]  # both asked by the configured idle minutes
    assert count == {"ok": True, "count": 1, "skipped": []}
    assert out == {"ok": True, "reclaimed": 1, "names": ["name-b"], "skipped": []}
    # Through the auto-reclaim round, with the chat as its reason, never "now".
    assert windows.reclaims == [("w1", ["b"], "chat:telegram")]


def test_a_chats_reclaim_is_refused_while_a_round_runs() -> None:
    r, _windows, _clock = make([row("a", 1)])

    async def go() -> dict[str, Any]:
        async with r._busy:
            return await r.reclaim_now("chat:telegram")

    assert asyncio.run(go()) == {"ok": False, "reclaimed": 0, "names": [], "skipped": [], "error": "busy"}


# ── what a round reclaimed on its own (cli_rescue_scan's "reclaimed") ──────────

def test_a_limit_round_remembers_the_panes_it_reclaimed_until_they_are_opened(tmp_path, monkeypatch) -> None:
    # 2026-12-20 17:57: two panes waiting for their commander were reclaimed by
    # the live-CLI limit and nothing listed them for 80 minutes.
    from agent_team_backend import agent_messaging

    monkeypatch.setattr(ar, "_AUTO_RECLAIMED", {})
    agent_messaging._reset_for_test()
    try:
        ws = str(tmp_path)
        r, _windows, _clock = make([row("a", 1), row("b", 2), row("c", 3)], settings={ar.MAX_LIVE_CLIS_KEY: 5}, live=7)
        asyncio.run(r.tick())
        # The window turns what it reclaimed into placeholders.
        agent_messaging.register("a", "name-a", ws, agent_key="claude", realized=False)
        agent_messaging.register("b", "name-b", ws, agent_key="claude", realized=False)
        agent_messaging.register("c", "name-c", ws, agent_key="claude")
        rows = ar.auto_reclaimed_placeholders()
        assert [(p["pane_id"], p["name"], p["reason"], p["workspace_path"]) for p in rows] == [
            ("a", "name-a", ar.REASON_LIMIT, ws), ("b", "name-b", ar.REASON_LIMIT, ws),
        ]
        # Opened again (realized) or gone from the registry: forgotten.
        agent_messaging.register("a", "name-a", ws, agent_key="claude")
        agent_messaging.unregister("b")
        assert ar.auto_reclaimed_placeholders() == []
        assert ar._AUTO_RECLAIMED == {}
    finally:
        agent_messaging._reset_for_test()


def test_a_pressure_round_is_remembered_and_a_reclaim_the_user_asked_for_is_not(tmp_path, monkeypatch) -> None:
    from agent_team_backend import agent_messaging

    monkeypatch.setattr(ar, "_AUTO_RECLAIMED", {})
    agent_messaging._reset_for_test()
    try:
        ws = str(tmp_path)
        r, _windows, clock = make([row("p", 1), row("q", 2), row("u", 3)])
        rm._level = rm.WARNING
        r.on_level(rm.WARNING, rm.NORMAL, None)
        clock.now += ar.PRESSURE_HOLD_S
        asyncio.run(r.tick())
        asyncio.run(r.reclaim_now("telegram"))
        for pane_id in ("p", "q", "u"):
            agent_messaging.register(pane_id, f"name-{pane_id}", ws, agent_key="claude", realized=False)
        assert [(p["pane_id"], p["reason"]) for p in ar.auto_reclaimed_placeholders()] == [
            ("p", ar.REASON_PRESSURE), ("q", ar.REASON_PRESSURE),
        ]
    finally:
        agent_messaging._reset_for_test()


def test_a_pane_the_window_refused_to_reclaim_is_not_remembered(monkeypatch) -> None:
    monkeypatch.setattr(ar, "_AUTO_RECLAIMED", {})
    r, windows, _clock = make([row("a", 1), row("b", 2)], settings={ar.MAX_LIVE_CLIS_KEY: 5}, live=7)

    async def only_b(window: Any, pane_ids: list[str], idle_minutes: int, reason: str) -> list[str]:
        return ["name-b"]

    monkeypatch.setattr(windows, "reclaim", only_b)
    asyncio.run(r.tick())
    assert set(ar._AUTO_RECLAIMED) == {"b"}
