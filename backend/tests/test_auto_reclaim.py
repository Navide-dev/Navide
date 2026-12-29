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
    monkeypatch.setattr(ar.reply_wait, "_WAITING", {})
    monkeypatch.setattr(ar, "_PARKED", {})
    monkeypatch.setattr(ar, "_REOPEN_TRIED", {})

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

    async def candidates(self, idle_minutes: int, reason: str = "") -> list[dict[str, Any]]:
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


def test_the_limit_passes_over_a_pane_awaiting_a_reply_until_memory_is_short() -> None:
    limit = {ar.MAX_LIVE_CLIS_MODE_KEY: "manual", ar.MAX_LIVE_CLIS_KEY: 1}
    r, windows, _clock = make([row("waits", 1), row("done", 2)], settings=limit, live=3)
    r._awaiting = lambda: {"waits"}
    asyncio.run(r.tick())
    assert reclaimed_ids(windows) == ["done"]
    # Over the limit the reason stays "limit" however short memory is: the level decides.
    rm._level = rm.WARNING
    asyncio.run(r.tick())
    assert reclaimed_ids(windows) == ["done", "waits"]


def test_a_chats_reclaim_count_still_has_the_panes_awaiting_a_reply() -> None:
    r, _windows, _clock = make([row("waits", 1)])
    r._awaiting = lambda: {"waits"}
    assert asyncio.run(r.count_now("chat:1"))["count"] == 1


def test_unlimited_never_reclaims_for_the_count() -> None:
    r, windows, _clock = make([row("a", 1)], settings={ar.MAX_LIVE_CLIS_MODE_KEY: "unlimited"}, live=10_000)
    assert asyncio.run(r.tick()) is None
    assert windows.reclaims == []


def test_pressure_with_no_pane_due_still_asks_a_window_for_idle_web_views() -> None:
    r, windows, clock = make([])
    rm._level = rm.WARNING
    r.on_level(rm.WARNING, rm.NORMAL, None)
    clock.now += ar.PRESSURE_HOLD_S
    assert asyncio.run(r.tick()) == {"ok": True, "reclaimed": [], "skipped": []}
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
    assert out == {"ok": True, "reclaimed": ["name-old", "name-mid"], "skipped": []}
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


def _held_rows() -> list[dict[str, Any]]:
    return [{**row("bound", 1), "held": True}, row("old", 2), row("new", 3)]


def test_the_limit_leaves_held_panes_even_when_that_keeps_it_over() -> None:
    r, windows, _clock = make(_held_rows(), settings={ar.MAX_LIVE_CLIS_KEY: 5}, live=25)
    asyncio.run(r.tick())
    assert reclaimed_ids(windows) == ["old", "new"]


def test_a_pane_no_longer_held_goes_by_age_like_any_other() -> None:
    r, windows, _clock = make([{**row("bound", 1), "held": False}, row("old", 2)],
                              settings={ar.MAX_LIVE_CLIS_KEY: 5}, live=6)
    asyncio.run(r.tick())
    assert reclaimed_ids(windows) == ["bound"]


@pytest.mark.parametrize("live", [0, 25])
def test_memory_pressure_takes_held_panes_over_the_limit_or_not(live: int) -> None:
    r, windows, clock = make(_held_rows(), settings={ar.MAX_LIVE_CLIS_KEY: 5}, live=live)
    rm._level = rm.WARNING
    r.on_level(rm.WARNING, rm.NORMAL, None)
    clock.now += ar.PRESSURE_HOLD_S
    asyncio.run(r.tick())
    assert reclaimed_ids(windows)[0] == "bound"


def test_a_warning_too_short_to_act_on_does_not_lift_the_hold() -> None:
    r, windows, clock = make(_held_rows(), settings={ar.MAX_LIVE_CLIS_KEY: 5}, live=25)
    rm._level = rm.WARNING
    r.on_level(rm.WARNING, rm.NORMAL, None)
    clock.now += ar.PRESSURE_HOLD_S - 1
    asyncio.run(r.tick())
    assert "bound" not in reclaimed_ids(windows)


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
    assert asyncio.run(r.tick()) == {"ok": True, "reclaimed": [], "skipped": []}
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
    kept = [{"pane_id": "a", "name": "name-a", "reason": "live-children"},
            {"pane_id": "s", "name": "name-s", "reason": "scheduled"}]
    assert count == {"ok": True, "count": 1, "skipped": kept}
    assert out == {"ok": True, "reclaimed": 1, "names": ["name-b"], "skipped": kept}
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


# ── 0.2.59 Q37: a pane waiting on an answer is kept ─────────────────────────────

def test_a_pane_waiting_on_an_answer_is_kept_and_the_next_oldest_goes() -> None:
    ar.reply_wait.note_sent("a", "commander")
    r, windows, _clock = make([row("a", 1), row("b", 2), row("c", 3)], settings={ar.MAX_LIVE_CLIS_KEY: 5}, live=6)
    out = asyncio.run(r.tick())
    assert reclaimed_ids(windows) == ["b"]
    assert out["skipped"] == [{"pane_id": "a", "name": "name-a", "reason": "awaiting-reply"}]


def test_an_answer_frees_the_pane_for_the_next_round() -> None:
    ar.reply_wait.note_sent("a", "commander")
    ar.reply_wait.note_sent("commander", "a")
    r, windows, _clock = make([row("a", 1), row("b", 2)], settings={ar.MAX_LIVE_CLIS_KEY: 5}, live=6)
    asyncio.run(r.tick())
    assert reclaimed_ids(windows) == ["a"]


def test_a_wait_runs_out_after_wait_s() -> None:
    ar.reply_wait.note_sent("a", "commander", now=1000.0)
    assert ar.reply_wait.waiting_pane_ids(now=1000.0 + ar.reply_wait.WAIT_S - 1) == {"a"}
    assert ar.reply_wait.waiting_pane_ids(now=1000.0 + ar.reply_wait.WAIT_S) == set()
    assert ar.reply_wait._WAITING == {}


# ── 0.2.59 Q10: what a reclaim kept, and why ────────────────────────────────────

def test_the_reclaim_now_answer_lists_what_the_windows_and_the_backend_kept() -> None:
    r, windows, _clock = make([row("a", 1), row("s", 2)], scheduled={"s"})
    kept = [{"pane_id": "f", "name": "name-f", "reason": "focused"},
            {"pane_id": "s", "name": "name-s", "reason": "too-recent"}]
    windows.take_skipped = lambda: list(kept)
    out = asyncio.run(r.reclaim_now("chat:telegram"))
    assert out["reclaimed"] == 1 and out["names"] == ["name-a"]
    # One row a pane: the window's word first.
    assert out["skipped"] == kept


# ── 0.2.59 Q36: reopen a reclaimed pane a message waits on ─────────────────────

def _reopen_setup(tmp_path, monkeypatch, *, live=0, limit=5):
    from agent_team_backend import agent_messaging
    from agent_team_backend.mcp_server import server as mcp

    agent_messaging._reset_for_test()
    ws = str(tmp_path)
    opens: list[tuple[str, dict[str, Any]]] = []

    async def fake_open(entry, **kw):
        opens.append((entry.pane_id, kw))
        agent_messaging.register(entry.pane_id, entry.name, ws, agent_key="claude")
        return {"ok": True, "realized": True, "reason": "opened"}

    monkeypatch.setattr(mcp, "_open_placeholder", fake_open)
    monkeypatch.setattr(ar, "_AUTO_RECLAIMED", {})
    r, _windows, _clock = make([], settings={ar.MAX_LIVE_CLIS_KEY: limit}, live=live)
    return agent_messaging, ws, r, opens


def test_a_reclaimed_pane_a_message_waits_on_is_opened_onto_its_conversation(tmp_path, monkeypatch) -> None:
    am, ws, r, opens = _reopen_setup(tmp_path, monkeypatch)
    try:
        for p in ("a", "b"):
            am.register(p, f"name-{p}", ws, agent_key="claude", realized=False)
            ar._AUTO_RECLAIMED[p] = {"name": f"name-{p}", "reason": ar.REASON_LIMIT, "at": 1.0}
        ar.note_parked("b", now=5.0)
        assert asyncio.run(r.reopen_parked(now=10.0)) == ["name-b"]
        assert opens == [("b", {"require_resume": True, "throttle": True})]
        assert ar._PARKED == {} and set(ar._AUTO_RECLAIMED) == {"a"}
    finally:
        am._reset_for_test()


@pytest.mark.parametrize("why", ["restored", "user-reclaimed"])
def test_a_placeholder_no_round_reclaimed_is_never_opened(tmp_path, monkeypatch, why) -> None:
    # A restore placeholder and a pane the user reclaimed are not in _AUTO_RECLAIMED.
    am, ws, r, opens = _reopen_setup(tmp_path, monkeypatch)
    try:
        am.register("a", "name-a", ws, agent_key="claude", realized=False)
        if why == "user-reclaimed":
            asyncio.run(make([row("a", 1)])[0].reclaim_now("chat:telegram"))
        ar.note_parked("a")
        assert asyncio.run(r.reopen_parked()) == []
        assert opens == [] and ar._PARKED == {}
    finally:
        am._reset_for_test()


def test_nothing_opens_under_memory_pressure(tmp_path, monkeypatch) -> None:
    am, ws, r, opens = _reopen_setup(tmp_path, monkeypatch, live=4, limit=5)
    try:
        am.register("a", "name-a", ws, agent_key="claude", realized=False)
        ar._AUTO_RECLAIMED["a"] = {"name": "name-a", "reason": ar.REASON_LIMIT, "at": 1.0}
        ar.note_parked("a")
        rm._level = rm.WARNING
        assert asyncio.run(r.reopen_parked()) == []  # memory is short
        rm._level = rm.NORMAL
        assert asyncio.run(r.reopen_parked()) == ["name-a"]
        assert [p for p, _kw in opens] == ["a"]
    finally:
        am._reset_for_test()


def test_an_open_that_did_not_take_is_tried_again_only_after_the_retry_wait(tmp_path, monkeypatch) -> None:
    from agent_team_backend.mcp_server import server as mcp

    am, ws, r, _opens = _reopen_setup(tmp_path, monkeypatch)
    tries: list[float] = []

    async def no_resume(entry, **kw):
        tries.append(1)
        return {"ok": False, "realized": False, "reason": "resume-unavailable"}

    monkeypatch.setattr(mcp, "_open_placeholder", no_resume)
    try:
        am.register("a", "name-a", ws, agent_key="claude", realized=False)
        ar._AUTO_RECLAIMED["a"] = {"name": "name-a", "reason": ar.REASON_PRESSURE, "at": 1.0}
        ar.note_parked("a", now=0.0)
        asyncio.run(r.reopen_parked(now=100.0))
        asyncio.run(r.reopen_parked(now=100.0 + ar.REOPEN_RETRY_S - 1))
        assert len(tries) == 1 and "a" in ar._PARKED
        asyncio.run(r.reopen_parked(now=100.0 + ar.REOPEN_RETRY_S))
        assert len(tries) == 2
    finally:
        am._reset_for_test()


# ── 0.2.60: at the limit all night, with a message waiting on a reclaimed pane ──

HOUR = 3600.0


class Night(FakeWindows):
    """A machine at its live-CLI limit: panes in the registry, a window that
    lists the ones idle long enough, and a clock that ``rounds`` moves."""

    def __init__(self, tmp_path, monkeypatch, *, limit: int, open_panes, working=(), settings=None) -> None:
        from agent_team_backend import agent_messaging
        from agent_team_backend.mcp_server import server as mcp

        super().__init__([])
        self.am, self.ws = agent_messaging, str(tmp_path)
        self.clock = Clock()
        self.touched: dict[str, float] = {}
        self.working = set(working)
        self.opens: list[tuple[float, str]] = []
        self.closes: list[tuple[float, str]] = []
        self.refuse: dict[str, str] = {}
        #: Panes the window keeps when asked, and ones it never answers for.
        self.kept_by_window: set[str] = set()
        self.no_answer: set[str] = set()
        self.tries: list[str] = []
        self.peak = 0
        monkeypatch.setattr(ar, "_AUTO_RECLAIMED", {})
        monkeypatch.setattr(mcp, "_open_placeholder", self.open)
        for i, pane_id in enumerate(open_panes):
            self.put(pane_id, True)
            self.touched[pane_id] = self.clock.now - HOUR + i

        async def none(*_a: Any, **_k: Any) -> set[str]:
            return set()

        self.r = ar.AutoReclaimer(
            self, settings=lambda: {ar.MAX_LIVE_CLIS_KEY: limit, **(settings or {})},
            scheduled=none, live_work=none, clock=self.clock,
        )

    def put(self, pane_id: str, realized: bool) -> Any:
        return self.am.register(pane_id, f"name-{pane_id}", self.ws, agent_key="claude", realized=realized)

    def park(self, pane_id: str) -> None:
        """A pane a round reclaimed earlier, with a message left on it."""
        self.put(pane_id, False)
        ar._AUTO_RECLAIMED[pane_id] = {"name": f"name-{pane_id}", "reason": ar.REASON_LIMIT, "at": 1.0}
        self.message(pane_id)

    def message(self, pane_id: str) -> None:
        ar.note_parked(pane_id, now=self.clock.now)

    async def candidates(self, idle_minutes: int, reason: str = "") -> list[dict[str, Any]]:
        self.asked.append(idle_minutes)
        return [
            row(p, at) for p, at in self.touched.items()
            if self.am.get(p).realized and p not in self.working and self.clock.now - at >= idle_minutes * 60
        ]

    async def reclaim(self, window: Any, pane_ids: list[str], idle_minutes: int, reason: str) -> list[str]:
        self.reclaims.append((window, list(pane_ids), reason))
        if self.no_answer & set(pane_ids):
            raise RuntimeError("ui_action_timeout")
        going = [p for p in pane_ids if p not in self.kept_by_window]
        for p in going:
            self.put(p, False)
            self.closes.append((self.clock.now, p))
        return [f"name-{p}" for p in going]

    async def open(self, entry: Any, **_kw: Any) -> dict[str, Any]:
        self.tries.append(entry.pane_id)
        if entry.pane_id in self.refuse:
            return {"ok": False, "realized": False, "reason": self.refuse[entry.pane_id], "pane": entry}
        self.touched[entry.pane_id] = self.clock.now
        self.opens.append((self.clock.now, entry.pane_id))
        return {"ok": True, "realized": True, "reason": "opened", "pane": self.put(entry.pane_id, True)}

    def rounds(self, count: int, each=None) -> None:
        async def go() -> None:
            for i in range(count):
                self.clock.now += ar.TICK_S
                if each is not None:
                    each(i)
                await self.r.tick()
                await self.r.reopen_parked(now=self.clock.now)
                self.peak = max(self.peak, ar.live_cli_count())

        asyncio.run(go())

    def opened(self) -> list[str]:
        return [p for _at, p in self.opens]

    def closed(self) -> list[str]:
        return [p for _at, p in self.closes]


@pytest.fixture
def night(tmp_path, monkeypatch):
    from agent_team_backend import agent_messaging

    agent_messaging._reset_for_test()
    yield lambda **kw: Night(tmp_path, monkeypatch, **kw)
    agent_messaging._reset_for_test()


def test_a_message_is_not_left_waiting_all_night_at_the_limit(night) -> None:
    # 2026-12-25: at the limit from 02:00 on, a reclaimed pane with a message
    # was never opened, while panes nobody used stayed open.
    n = night(limit=3, open_panes=["p1", "p2", "p3"])
    n.park("a")
    n.rounds(int(8 * HOUR / ar.TICK_S))
    assert n.opened() == ["a"]
    assert n.closed() == ["p1"]  # the one longest idle made room
    assert n.peak == 3


def test_a_pane_a_round_must_keep_never_makes_room(night) -> None:
    n = night(limit=4, open_panes=["sched", "waiting", "building", "free"])
    ar.reply_wait.note_sent("waiting", "commander")

    async def scheduled() -> set[str]:
        return {"sched"}

    async def live_work(pane_ids: list[str], windows: Any = None) -> set[str]:
        return {"building"} & set(pane_ids)

    n.r._scheduled, n.r._live_work = scheduled, live_work
    n.working.add("free")  # not idle: the window does not list it
    n.park("a")
    n.rounds(1)
    assert (n.opened(), n.closed()) == (["a"], [])  # over the limit instead
    n.working.clear()
    n.rounds(1)
    assert n.closed() == ["free"]


def test_with_no_pane_to_take_two_more_open_and_the_third_waits(night) -> None:
    n = night(limit=3, open_panes=["p1", "p2", "p3"], working=["p1", "p2", "p3"])
    for p in ("a", "b", "c"):
        n.park(p)
        n.clock.now += 1
    n.rounds(1)
    assert n.opened() == ["a"]  # one a round
    n.rounds(int(HOUR / ar.TICK_S), each=lambda _i: n.working.update(("a", "b")))
    assert n.opened() == ["a", "b"] and n.closed() == []
    assert "c" in ar._PARKED and n.peak == 5
    # Panes that finish are reclaimed back down to the limit, then c has its turn.
    n.working.clear()
    n.rounds(20)
    assert n.opened() == ["a", "b", "c"]
    assert ar.live_cli_count() == 3


def _all_held(n: Night) -> None:
    """Every pane bound to a chat, or in touch with another one lately."""
    listed = n.candidates

    async def candidates(idle_minutes: int, reason: str = "") -> list[dict[str, Any]]:
        return [{**c, "held": True} for c in await listed(idle_minutes, reason)]

    n.candidates = candidates


def test_a_pane_the_limit_leaves_longer_makes_room_for_a_message(night) -> None:
    n = night(limit=3, open_panes=["p1", "p2", "p3"])
    _all_held(n)
    n.rounds(20)
    assert n.closed() == []  # nothing waits: they are left
    for p in ("a", "b", "c"):
        n.park(p)
        n.clock.now += 1
    n.rounds(int(10 * 60 / ar.TICK_S))
    assert n.opened() == ["a", "b", "c"] and not ar._PARKED
    assert n.closed() == ["p1", "p2", "p3"] and n.peak == 3


def test_a_held_pane_idle_for_less_than_the_set_time_makes_no_room(night) -> None:
    n = night(limit=1, open_panes=["p1"])
    _all_held(n)
    n.touched["p1"] = n.clock.now
    n.park("a")
    n.rounds(1)
    assert (n.opened(), n.closed()) == (["a"], [])  # over the limit instead


def test_a_pane_awaiting_a_reply_makes_no_room_even_when_held(night) -> None:
    n = night(limit=2, open_panes=["waiting", "p1"])
    _all_held(n)
    ar.reply_wait.note_sent("waiting", "commander")
    for p in ("a", "b"):
        n.park(p)
        n.clock.now += 1
    n.rounds(int(10 * 60 / ar.TICK_S))
    assert n.opened() == ["a", "b"] and n.closed() == ["p1"]


@pytest.mark.parametrize("switch", [ar.AUTO_RECLAIM_KEY, ar.AUTO_RECLAIM_ALL_KEY])
def test_with_automatic_reclaim_off_the_limit_holds(night, switch) -> None:
    n = night(limit=1, open_panes=["p1"], settings={switch: False})
    n.park("a")
    n.rounds(10)
    assert n.opened() == [] and n.closed() == [] and "a" in ar._PARKED


def test_two_panes_make_room_at_least_a_minute_apart(night) -> None:
    n = night(limit=4, open_panes=["p1", "p2", "p3", "p4"])
    for p in ("a", "b", "c"):
        n.park(p)
    n.rounds(20)
    assert sorted(n.opened()) == ["a", "b", "c"]
    times = [at for at, _p in n.closes]
    assert len(times) == 3 and all(b - a >= ar.SWAP_GAP_S for a, b in zip(times, times[1:]))
    assert n.peak == 4


def test_a_reopened_pane_keeps_its_place_for_fifteen_minutes(night) -> None:
    n = night(limit=1, open_panes=["p1"])
    n.park("a")
    n.rounds(1)
    assert n.opened() == ["a"]
    n.message("p1")  # the pane that made room now has a message too
    n.rounds(int(ar.REOPEN_KEEP_S / ar.TICK_S) + 40)
    # p1 opens over the limit; a stays until its fifteen minutes are over.
    assert n.opened() == ["a", "p1"]
    [closed_at] = [at for at, p in n.closes if p == "a"]
    assert closed_at - n.opens[0][0] >= ar.REOPEN_KEEP_S


def test_a_reopened_pane_is_kept_under_the_id_it_has_now(night) -> None:
    n = night(limit=1, open_panes=[])
    n.r._reopened = {"old": n.clock.now}
    n.am.register("new", "name-a", n.ws, agent_key="claude")
    n.am.add_aliases("new", ["old"], n.ws)
    assert n.r._just_reopened() == {"new"}


def test_short_memory_takes_a_reopened_pane_last(night) -> None:
    n = night(limit=10, open_panes=["p1"], settings={ar.IDLE_MINUTES_KEY: 1})
    n.park("a")
    n.rounds(1)
    n.put("p2", True)
    n.touched["p2"] = n.clock.now + 1  # used after a, still taken before it
    n.clock.now += 120
    rm._level = rm.WARNING
    n.r.on_level(rm.WARNING, rm.NORMAL, None)
    n.clock.now += ar.PRESSURE_HOLD_S
    asyncio.run(n.r.tick())
    assert n.closed() == ["p1", "p2"]
    asyncio.run(n.r.tick())
    assert n.closed() == ["p1", "p2", "a"]


@pytest.mark.parametrize("limit", [10, 1])  # 1: over the limit too, whose round comes first
def test_short_memory_takes_a_pane_awaiting_a_reply_and_the_reply_opens_it(night, limit) -> None:
    n = night(limit=limit, open_panes=["waiting", "other"], working=["other"])
    ar.reply_wait.note_sent("waiting", "commander")
    n.rounds(2)
    assert n.closed() == []  # memory is normal: it is kept
    rm._level = rm.WARNING
    n.r.on_level(rm.WARNING, rm.NORMAL, None)
    n.rounds(int(ar.PRESSURE_HOLD_S / ar.TICK_S) + 1)
    assert n.closed() == ["waiting"]
    ar.reply_wait.note_sent("commander", "waiting")
    n.message("waiting")
    n.rounds(2)
    assert n.opened() == []  # not while memory is short
    rm._level = rm.NORMAL
    n.r.on_level(rm.NORMAL, rm.WARNING, None)
    n.rounds(2)
    assert n.opened() == ["waiting"]


@pytest.mark.parametrize("level", [rm.NORMAL, rm.WARNING])
def test_a_chats_reclaim_takes_a_pane_awaiting_a_reply(night, level) -> None:
    # The user asked for it: as in 0.2.59, only the automatic rounds wait.
    n = night(limit=10, open_panes=["waiting", "p1"])
    ar.reply_wait.note_sent("waiting", "commander")
    rm._level = level
    assert asyncio.run(n.r.count_now("chat:telegram")) == {"ok": True, "count": 2, "skipped": []}
    out = asyncio.run(n.r.reclaim_now("chat:telegram"))
    assert (out["reclaimed"], out["skipped"]) == (2, [])
    assert n.closed() == ["waiting", "p1"]


def test_a_chats_reclaim_leaves_a_reopened_pane_and_says_it_is_new(night) -> None:
    from agent_team_backend.channels import quick_menu

    n = night(limit=10, open_panes=["p1"], settings={ar.IDLE_MINUTES_KEY: 1})
    n.park("a")
    n.rounds(1)
    n.clock.now += 120
    kept = [{"pane_id": "a", "name": "name-a", "reason": "just-reopened"}]
    assert asyncio.run(n.r.count_now("chat:telegram")) == {"ok": True, "count": 1, "skipped": kept}
    assert asyncio.run(n.r.reclaim_now("chat:telegram"))["skipped"] == kept
    assert n.closed() == ["p1"]
    assert quick_menu.RECLAIM_SKIP_CATEGORY["just-reopened"] == "new"


def test_memory_running_short_stops_an_open_at_the_limit(night) -> None:
    n = night(limit=1, open_panes=["p1"])
    n.park("a")
    rm._level = rm.WARNING
    asyncio.run(n.r.reopen_parked(now=n.clock.now))
    assert n.opened() == [] and n.closed() == []
    rm._level = rm.NORMAL
    reclaim = n.reclaim

    async def then_short(*args: Any) -> list[str]:
        names = await reclaim(*args)
        rm._level = rm.WARNING
        return names

    n.reclaim = then_short
    asyncio.run(n.r.reopen_parked(now=n.clock.now))
    assert n.closed() == ["p1"] and n.opened() == [] and "a" in ar._PARKED


@pytest.mark.parametrize("reason", ["fresh-refused", "resume-unavailable", "session-unavailable"])
def test_a_pane_without_its_conversation_makes_one_pane_go_at_most(night, reason) -> None:
    n = night(limit=2, open_panes=["p1", "p2"])
    n.refuse["a"] = reason
    n.park("a")
    n.rounds(4)
    assert n.closed() == ["p1"]
    n.put("p1", True)  # the user opens it again: the limit is reached
    n.touched["p1"] = n.clock.now - HOUR
    n.rounds(int(HOUR / ar.TICK_S))
    assert n.closed() == ["p1"]
    # It does not hold up the ones behind it, and still gets a free place.
    n.park("b")
    n.rounds(1)
    assert n.opened() == ["b"]
    del n.refuse["a"]
    n.put("p1", False)
    n.rounds(1)
    assert n.opened() == ["b", "a"]


def test_a_round_already_running_is_not_taken_for_no_pane_to_take(night) -> None:
    n = night(limit=1, open_panes=["p1"])
    n.park("a")

    async def go() -> None:
        async with n.r._busy:
            await n.r.reopen_parked(now=n.clock.now)

    asyncio.run(go())
    assert n.opened() == [] and n.closed() == []
    n.rounds(1)
    assert n.opened() == ["a"]


def test_a_whole_night_at_the_limit_with_messages_coming_in(night) -> None:
    n = night(limit=6, open_panes=[f"p{i}" for i in range(6)], working=["p0", "p1"])
    for i in range(6):
        n.put(f"q{i}", False)
        ar._AUTO_RECLAIMED[f"q{i}"] = {"name": f"name-q{i}", "reason": ar.REASON_LIMIT, "at": 1.0}
    panes = [f"p{i}" for i in range(2, 6)] + [f"q{i}" for i in range(6)]
    since: dict[str, float] = {}
    waits: list[float] = []

    def each(i: int) -> None:
        for p in [p for p in since if n.am.get(p).realized]:
            waits.append(n.clock.now - since.pop(p))
        if i % 20 == 0:  # every five minutes the next pane gets a message
            p = panes[(i // 20) % len(panes)]
            if n.am.get(p).realized:
                n.touched[p] = n.clock.now
            else:
                n.message(p)
                since.setdefault(p, n.clock.now)

    n.rounds(int(8 * HOUR / ar.TICK_S), each=each)
    assert len(waits) > 20 and max(waits) <= 5 * 60
    assert n.peak <= 6 + ar.OVER_LIMIT_MAX
    assert ar._PARKED.keys() <= since.keys()
    # No pane lost its place within fifteen minutes of getting it.
    for at, p in n.closes:
        assert all(not 0 <= at - opened < ar.REOPEN_KEEP_S for opened, q in n.opens if q == p)


def test_a_whole_night_with_every_pane_working_keeps_the_messages(night) -> None:
    n = night(limit=3, open_panes=["p1", "p2", "p3"], working=["p1", "p2", "p3", "a", "b", "c", "d"])
    for p in ("a", "b", "c", "d"):
        n.park(p)
        n.clock.now += 1
    n.rounds(int(8 * HOUR / ar.TICK_S))
    assert n.opened() == ["a", "b"] and n.closed() == []
    assert n.peak == 5 and set(ar._PARKED) == {"c", "d"}


# The window judges a pane again when asked, and may keep it.

def test_a_whole_night_with_the_oldest_pane_kept_by_its_window(night) -> None:
    n = night(limit=3, open_panes=["p1", "p2", "p3"])
    n.kept_by_window = {"p1"}
    for p in ("a", "b", "c"):
        n.park(p)
        n.clock.now += 1
    n.rounds(int(8 * HOUR / ar.TICK_S))
    assert n.opened() == ["a", "b", "c"] and ar._PARKED == {}
    assert n.closed()[:2] == ["p2", "p3"] and "p1" not in n.closed()
    assert n.peak <= 3 + ar.OVER_LIMIT_MAX


def test_the_next_oldest_goes_in_the_same_round(night) -> None:
    n = night(limit=3, open_panes=["p1", "p2", "p3"])
    n.kept_by_window = {"p1"}
    n.park("a")
    n.rounds(1)
    assert (n.opened(), n.closed(), n.peak) == (["a"], ["p2"], 3)


def test_more_panes_kept_than_a_round_asks_for_do_not_hide_the_one_behind(night) -> None:
    kept = [f"k{i}" for i in range(ar.REFUSED_MAX + 3)]
    n = night(limit=len(kept) + 1, open_panes=[*kept, "free"])
    n.kept_by_window = set(kept)
    n.park("a")
    n.rounds(1)
    # Not over the limit while there are panes it has not asked for.
    assert len(n.reclaims) == ar.REFUSED_MAX + 1
    assert n.opened() == [] and n.closed() == []
    n.rounds(1)
    assert n.opened() == ["a"] and n.closed() == ["free"]
    assert n.peak == len(kept) + 1


def test_with_every_pane_kept_by_its_window_it_goes_over_the_limit(night) -> None:
    kept = [f"k{i}" for i in range(ar.REFUSED_MAX + 3)]
    n = night(limit=len(kept), open_panes=kept)
    n.kept_by_window = set(kept)
    n.park("a")
    n.rounds(2)
    assert n.opened() == ["a"] and n.closed() == []


def test_a_window_that_does_not_answer_ends_the_round(night) -> None:
    # It may still be reclaiming: another pane now could be one too many.
    n = night(limit=2, open_panes=["p1", "p2"])
    n.no_answer = {"p1"}
    n.park("a")
    n.rounds(1)
    assert [ids for _w, ids, _r in n.reclaims] == [["p1"]]
    assert n.opened() == [] and n.closed() == []
    n.rounds(1)
    assert n.opened() == ["a"] and n.closed() == ["p2"]


def test_the_windows_are_told_what_the_round_is_for(night) -> None:
    n = night(limit=1, open_panes=["p1"])
    seen: list[str] = []
    candidates = n.candidates

    async def spy(idle_minutes: int, reason: str = "") -> list[dict[str, Any]]:
        seen.append(reason)
        return await candidates(idle_minutes, reason)

    n.candidates = spy
    n.park("a")
    n.rounds(1)
    assert seen == [ar.REASON_LIMIT]


# An open that outlasts its wait goes on in the window.

def _comes_up(n: Night, old: str, new: str) -> None:
    """The window finished opening ``old``: rebuilt under a new id, its last
    output an hour old."""
    n.am.unregister(old)
    n.touched.pop(old, None)
    n.put(new, True)
    n.am.add_aliases(new, [old], n.ws)
    n.touched[new] = n.clock.now - HOUR


def test_a_slow_open_holds_its_place_and_is_kept_once_it_is_up(night) -> None:
    n = night(limit=3, open_panes=["p1", "p2", "p3"], working=["p1", "p2", "p3"])
    for p in ("a", "b", "c"):
        n.park(p)
        n.clock.now += 1
    n.refuse = {"a": "ui_action_timeout", "b": "ui_action_timeout"}
    n.rounds(4)
    assert n.tries == ["a", "b"]  # c waits: two more are already on their way
    _comes_up(n, "a", "a2")
    up_at = n.clock.now
    n.rounds(int(ar.REOPEN_KEEP_S / ar.TICK_S) + 4)
    [closed_at] = [at for at, p in n.closes if p == "a2"]
    assert closed_at - up_at >= ar.REOPEN_KEEP_S


def test_a_slow_open_that_never_comes_up_gives_its_place_back(night) -> None:
    n = night(limit=2, open_panes=["p1"], working=["p1"])
    n.park("a")
    n.refuse = {"a": "ui_action_timeout"}
    n.rounds(1)
    assert n.r._places_taken("") == 2
    ar._PARKED.clear()
    n.clock.now += ar.REOPEN_RETRY_S
    n.rounds(1)
    assert n.r._places_taken("") == 1


@pytest.mark.parametrize("reason", ["ui_action_timeout", "cancelled", "already-open-elsewhere"])
def test_a_pane_that_does_not_open_makes_one_pane_go_at_most(night, reason) -> None:
    n = night(limit=2, open_panes=["p1", "p2"])
    n.refuse["a"] = reason
    n.park("a")
    n.rounds(1)
    assert n.closed() == ["p1"]
    n.put("p1", True)  # the free place is taken again
    n.touched["p1"] = n.clock.now
    n.rounds(int(HOUR / ar.TICK_S))
    assert n.closed() == ["p1"]
    # Once it can open it does, over the limit, and only then a pane goes.
    del n.refuse["a"]
    n.rounds(int(ar.REOPEN_RETRY_S / ar.TICK_S) + 1)
    assert n.opened() == ["a"] and n.peak == 3
    assert len(n.closed()) == 2


# ── who waits for whom, under the ids the panes have now ──────────────────────

def test_a_wait_follows_both_panes_to_their_new_ids(tmp_path) -> None:
    from agent_team_backend import agent_messaging as am

    am._reset_for_test()
    try:
        ws = str(tmp_path)
        ar.reply_wait.note_sent("a", "commander")
        am.register("a2", "a", ws, agent_key="claude")
        am.add_aliases("a2", ["a"], ws)
        assert ar.reply_wait.waiting_pane_ids() == {"a2"}
        am.register("commander2", "commander", ws, agent_key="claude")
        am.add_aliases("commander2", ["commander"], ws)
        ar.reply_wait.note_sent("commander2", "a2")
        assert ar.reply_wait.waiting_pane_ids() == {"commander2"}
    finally:
        am._reset_for_test()


def test_a_rebuilt_pane_waiting_on_an_answer_is_not_taken(night) -> None:
    n = night(limit=2, open_panes=["old", "p2"])
    ar.reply_wait.note_sent("old", "commander")
    _comes_up(n, "old", "new")
    n.park("a")
    n.rounds(1)
    assert n.closed() == ["p2"] and n.opened() == ["a"]


@pytest.mark.asyncio
async def test_a_window_reports_a_message_it_queued_itself() -> None:
    from agent_team_backend import ws_handlers

    class Session:
        async def send_json(self, _payload: dict[str, Any]) -> None:
            return None

    async def tell(sender: str, target: str) -> None:
        await ws_handlers.agent_msg_sent_locally(
            Session(), "m", "agent_msg.sent_locally",  # type: ignore[arg-type]
            {"from_pane_id": sender, "to_pane_id": target},
        )

    await tell("worker", "commander")
    assert ar.reply_wait.waiting_pane_ids() == {"worker"}
    await tell("commander", "worker")
    assert ar.reply_wait.waiting_pane_ids() == {"commander"}


# ── the window's timed idle sweep ─────────────────────────────────────────────

def test_a_pane_the_idle_sweep_took_opens_for_its_message(night, monkeypatch) -> None:
    from agent_team_backend import app, ws_handlers

    monkeypatch.setattr(app, "is_main_window", lambda _session: True)

    class Session:
        async def send_json(self, _payload: dict[str, Any]) -> None:
            return None

    n = night(limit=3, open_panes=["p1"])
    n.put("swept", False)
    n.put("by-user", False)  # reclaimed or closed by the user: nothing is told
    asyncio.run(ws_handlers.pane_idle_reclaimed(
        Session(), "m", "pane.idle_reclaimed",  # type: ignore[arg-type]
        {"pane_id": "swept", "name": "name-swept"},
    ))
    n.rounds(4)
    assert n.opened() == []  # no message, no open
    n.message("swept")
    n.message("by-user")
    n.rounds(4)
    assert n.opened() == ["swept"]
    # Opened and then reclaimed by the user: it stays closed.
    n.put("swept", False)
    n.message("swept")
    n.rounds(4)
    assert n.opened() == ["swept"]


def test_a_message_that_came_in_while_the_cli_was_ending_opens_the_pane(night, monkeypatch) -> None:
    from agent_team_backend import app, ws_handlers

    monkeypatch.setattr(app, "is_main_window", lambda _session: True)

    class Session:
        async def send_json(self, _payload: dict[str, Any]) -> None:
            return None

    n = night(limit=3, open_panes=["p1"])
    for pane_id, more in (("swept", {"waiting": True}), ("quiet", {})):
        n.put(pane_id, False)
        asyncio.run(ws_handlers.pane_idle_reclaimed(
            Session(), "m", "pane.idle_reclaimed",  # type: ignore[arg-type]
            {"pane_id": pane_id, "name": f"name-{pane_id}", **more},
        ))
    n.rounds(4)
    assert n.opened() == ["swept"]


@pytest.mark.parametrize("main_window", [True, False])
def test_a_pane_that_went_after_the_round_stopped_waiting_opens_for_its_message(night, monkeypatch, main_window) -> None:
    from agent_team_backend import app, ws_handlers

    answers: list[dict[str, Any]] = []

    class Session:
        async def send_json(self, payload: dict[str, Any]) -> None:
            answers.append(payload)

    monkeypatch.setattr(app, "is_main_window", lambda _session: main_window)
    n = night(limit=3, open_panes=["p1"])
    n.no_answer = {"p1"}
    asyncio.run(n.r._reclaim_rows([{"paneId": "p1", "name": "name-p1"}], 10, ar.REASON_LIMIT))
    assert ar._AUTO_RECLAIMED == {}
    n.put("p1", False)  # the window went on and says so
    asyncio.run(ws_handlers.pane_idle_reclaimed(
        Session(), "m", "pane.idle_reclaimed",  # type: ignore[arg-type]
        {"pane_id": "p1", "name": "name-p1", "reason": "limit"},
    ))
    assert len(answers) == 1
    n.message("p1")
    n.rounds(4)
    if main_window:
        assert n.opened() == ["p1"]
    else:
        assert "FORBIDDEN" in str(answers) and n.opened() == []


def test_a_swept_pane_makes_room_and_waits_for_memory_like_any_other(night) -> None:
    n = night(limit=1, open_panes=["p1"])
    n.put("swept", False)
    ar.note_reclaimed("swept", "name-swept", ar.REASON_IDLE)
    n.message("swept")
    rm._level = rm.WARNING
    asyncio.run(n.r.reopen_parked(now=n.clock.now))
    assert n.opened() == []
    rm._level = rm.NORMAL
    n.rounds(1)
    assert n.opened() == ["swept"] and n.closed() == ["p1"] and n.peak == 1
