"""Reclaim idle panes that are done when memory runs short (plan mac-1129_572d9a, S2 / R2).

On 2026-11-29 the machine ran out of memory with dozens of finished CLIs still
alive, each holding a few hundred MB nobody was using. This module frees them
the way the status bar's "reclaim now" does: the CLI process ends and its pane
stays as the click-to-resume card a restart shows, so the conversation is one
click away. It never closes a pane and never kills anything itself.

When it acts, checked every ``TICK_S``:

- the resource monitor (R1) has reported ``warning`` or worse for
  ``PRESSURE_HOLD_S`` (2 minutes): ``PRESSURE_BATCH`` panes per round, every
  round, until the level is back to normal or nothing is left to take;
- more CLIs are alive than ``maxLiveClis``: as many as are over the limit.

What it takes - "idle and done":

- every guard of a reclaim the user asks for (lib/idleReclaim.ts
  ``reclaimBlockedBy``), judged by the window that holds the pane: not working,
  not waiting on an answer, not focused, no unsent input, no queued messages,
  no loop, no pipeline holding it, nothing still owed to its parent, resumable;
- nothing in it for ``idleMinutes`` (neither output nor a keystroke);
- no enabled Navide schedule aims at it (checked here, the scheduler is backend).

Oldest first. The window that holds the pane does the reclaim and shows a
notice that names the panes and goes away by itself; it is logged here too.
Nothing goes to Telegram from here - the chat notice's "reclaim idle panes"
button reaches ``reclaim_now`` through ``resource_monitor.set_reclaim_idle``.

Settings (ui_settings): ``agentTeam.resources.autoReclaim`` (default on),
``agentTeam.resources.idleMinutes``, ``agentTeam.resources.maxLiveClis``.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from . import resource_limits, resource_monitor

log = logging.getLogger(__name__)

AUTO_RECLAIM_KEY = "agentTeam.resources.autoReclaim"
IDLE_MINUTES_KEY = "agentTeam.resources.idleMinutes"
MAX_LIVE_CLIS_KEY = "agentTeam.resources.maxLiveClis"

IDLE_MINUTES_DEFAULT = 10
IDLE_MINUTES_MIN = 1
IDLE_MINUTES_MAX = 24 * 60
#: Suggested for a 32 GB machine at ~250 MB a CLI, with room for everything else.
MAX_LIVE_CLIS_DEFAULT = 40
MAX_LIVE_CLIS_MIN = 1
MAX_LIVE_CLIS_MAX = 500

#: A warning has to last this long before anything is reclaimed for it.
PRESSURE_HOLD_S = 120.0
#: Panes reclaimed per round while the pressure lasts. Small, so the next
#: reading (one round later) decides whether more need to go.
PRESSURE_BATCH = 2
TICK_S = resource_monitor.INTERVAL_S

#: What a reclaim is expected to free, for the chat notice's list. A round
#: figure, the same one the status bar's "reclaim now" estimate uses.
ESTIMATE_BYTES_PER_CLI = 250 * 1024 * 1024

REASON_PRESSURE = "pressure"
REASON_LIMIT = "limit"


@dataclass(frozen=True)
class Config:
    enabled: bool
    idle_minutes: int
    max_live_clis: int


def _int(settings: Mapping[str, Any], key: str, default: int, low: int, high: int) -> int:
    raw = settings.get(key)
    if isinstance(raw, bool):
        return default
    try:
        value = int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return value if low <= value <= high else default


def config_of(settings: Mapping[str, Any]) -> Config:
    """The settings, each falling back to its default when unset or unreadable."""
    return Config(
        enabled=settings.get(AUTO_RECLAIM_KEY) not in (False, 0, "0", "false"),
        idle_minutes=_int(settings, IDLE_MINUTES_KEY, IDLE_MINUTES_DEFAULT, IDLE_MINUTES_MIN, IDLE_MINUTES_MAX),
        max_live_clis=_int(settings, MAX_LIVE_CLIS_KEY, MAX_LIVE_CLIS_DEFAULT, MAX_LIVE_CLIS_MIN, MAX_LIVE_CLIS_MAX),
    )


def plan_round(
    level: str, pressure_since: float | None, now: float, live: int, max_live: int,
) -> tuple[int, str | None]:
    """How many panes this round should reclaim, and why; ``(0, None)`` for none."""
    if live > max_live:
        return live - max_live, REASON_LIMIT
    if level != resource_monitor.NORMAL and pressure_since is not None and now - pressure_since >= PRESSURE_HOLD_S:
        return PRESSURE_BATCH, REASON_PRESSURE
    return 0, None


def pick(candidates: list[dict[str, Any]], protected: set[str], need: int | None) -> list[dict[str, Any]]:
    """The candidates to reclaim: unprotected, oldest first, at most ``need``
    (None: all of them)."""
    rows = [c for c in candidates if str(c.get("paneId") or "") not in protected]
    rows.sort(key=lambda c: float(c.get("lastTouchedAt") or 0))
    return rows if need is None else rows[:max(0, need)]


class Windows(Protocol):
    async def candidates(self, idle_minutes: int) -> list[dict[str, Any]]:
        """Every main window's reclaimable panes, each row with an opaque
        ``window`` naming the window that holds it."""
        ...

    async def reclaim(self, window: Any, pane_ids: list[str], idle_minutes: int, reason: str) -> list[str]:
        """Have one window reclaim these panes (it judges each again); the
        names of the ones it did."""
        ...


class LiveWindows:
    """The real windows, asked one by one over the UI action bus."""

    async def candidates(self, idle_minutes: int) -> list[dict[str, Any]]:
        from . import app
        from .mcp_server import server as mcp

        sessions = app.main_window_sessions()
        answers = await asyncio.gather(*(
            mcp._window_request(s, "ui.pane.autoReclaimCandidates", {"idleMinutes": idle_minutes},
                                mcp._Caller(kind="host"))
            for s in sessions
        ))
        rows: list[dict[str, Any]] = []
        for session, answer in zip(sessions, answers):
            result = (answer or {}).get("result") if (answer or {}).get("ok") else None
            panes = result.get("panes") if isinstance(result, dict) else None
            for row in panes or []:
                if isinstance(row, dict) and row.get("paneId"):
                    rows.append({**row, "window": session})
        return rows

    async def reclaim(self, window: Any, pane_ids: list[str], idle_minutes: int, reason: str) -> list[str]:
        from .mcp_server import server as mcp

        answer = await mcp._window_request(
            window, "ui.pane.autoReclaim",
            {"paneId": pane_ids, "idleMinutes": idle_minutes, "reason": reason},
            mcp._Caller(kind="host"), timeout=60.0,
        )
        result = (answer or {}).get("result") if (answer or {}).get("ok") else None
        return [str(n) for n in (result or {}).get("reclaimed") or []] if isinstance(result, dict) else []


def live_cli_count() -> int:
    """CLI panes with a running process: registered, started, window online,
    and an ordinary window pane (not an embedded AI panel)."""
    from . import agent_messaging

    return sum(
        1 for p in agent_messaging.list_panes()
        if p.realized and p.offline_since is None and not p.surface
    )


async def scheduled_pane_ids() -> set[str]:
    """Panes an enabled Navide schedule sends to. Unreadable: none, and the
    window's own guards still apply."""
    from . import agent_messaging, scheduler

    try:
        jobs = await scheduler.get_service().store.list_jobs()
    except Exception as err:  # noqa: BLE001
        log.warning("auto reclaim: schedules unreadable: %s", err)
        return set()
    panes = agent_messaging.list_panes()
    out: set[str] = set()
    for job in jobs:
        if not job.get("enabled"):
            continue
        action = job.get("action") or {}
        if action.get("commander_id"):
            action = await asyncio.to_thread(scheduler.commander_target, action)
        for pane in panes:
            if scheduler._aims_at(action, pane):
                out.add(pane.pane_id)
    return out


class AutoReclaimer:
    def __init__(
        self,
        windows: Windows | None = None,
        *,
        settings: Callable[[], Mapping[str, Any]] = resource_limits.current,
        live_count: Callable[[], int] = live_cli_count,
        scheduled: Callable[[], Any] = scheduled_pane_ids,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.windows: Windows = windows or LiveWindows()
        self._settings = settings
        self._live_count = live_count
        self._scheduled = scheduled
        self._clock = clock
        self.pressure_since: float | None = None
        self._last: list[dict[str, Any]] = []
        self._busy = asyncio.Lock()

    def on_level(self, level: str, previous: str, sample: dict[str, Any] | None) -> None:
        if level == resource_monitor.NORMAL:
            self.pressure_since = None
        elif self.pressure_since is None:
            self.pressure_since = self._clock()

    def reclaimable(self) -> list[dict[str, Any]]:
        """The panes the last look found, for the chat notice."""
        return [
            {"pane_id": r["paneId"], "name": r.get("name") or r["paneId"], "bytes": ESTIMATE_BYTES_PER_CLI}
            for r in self._last
        ]

    async def tick(self) -> dict[str, Any] | None:
        """One round; what was reclaimed, or None when nothing was due."""
        cfg = config_of(self._settings())
        if not cfg.enabled:
            return None
        if self.pressure_since is None and resource_monitor.current_level() != resource_monitor.NORMAL:
            self.pressure_since = self._clock()
        need, reason = plan_round(
            resource_monitor.current_level(), self.pressure_since, self._clock(),
            self._live_count(), cfg.max_live_clis,
        )
        if not need or reason is None:
            return None
        return await self.run(need, reason, cfg.idle_minutes)

    async def reclaim_now(self, source: str) -> dict[str, Any]:
        """Every idle, done pane, now: the chat notice's button."""
        cfg = config_of(self._settings())
        return await self.run(None, source, cfg.idle_minutes)

    async def run(self, need: int | None, reason: str, idle_minutes: int) -> dict[str, Any]:
        if self._busy.locked():
            return {"ok": False, "reclaimed": [], "error": "busy"}
        async with self._busy:
            candidates = await self.windows.candidates(idle_minutes)
            chosen = pick(candidates, await self._scheduled(), need)
            self._last = pick(candidates, set(), None)
            by_window: dict[int, tuple[Any, list[str]]] = {}
            for row in chosen:
                window = row.get("window")
                by_window.setdefault(id(window), (window, []))[1].append(str(row["paneId"]))
            reclaimed: list[str] = []
            for window, ids in by_window.values():
                try:
                    reclaimed += await self.windows.reclaim(window, ids, idle_minutes, reason)
                except Exception as err:  # noqa: BLE001 — one window must not stop the rest
                    log.warning("auto reclaim: a window failed to reclaim %s: %s", ids, err)
            taken = {str(r["paneId"]) for r in chosen}
            self._last = [r for r in self._last if str(r["paneId"]) not in taken]
            if reclaimed:
                log.info("auto reclaim (%s): reclaimed %d idle pane(s): %s", reason, len(reclaimed), ", ".join(reclaimed))
            elif need:
                log.debug("auto reclaim (%s): %d wanted, none idle and done to take", reason, need)
            return {"ok": True, "reclaimed": reclaimed}

    async def loop(self) -> None:
        while True:
            await asyncio.sleep(TICK_S)
            try:
                await self.tick()
            except Exception as err:  # noqa: BLE001 — the loop outlives a bad round
                log.warning("auto reclaim: round failed: %s", err)


_reclaimer: AutoReclaimer | None = None


def start() -> "asyncio.Task[None]":
    """Wire into the resource monitor and start the rounds."""
    global _reclaimer
    _reclaimer = AutoReclaimer()
    resource_monitor.add_listener(_reclaimer.on_level)
    resource_monitor.set_reclaim_idle(_reclaimer.reclaim_now)
    resource_monitor.set_reclaimable(_reclaimer.reclaimable)
    return asyncio.create_task(_reclaimer.loop())
