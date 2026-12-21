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
- more CLIs are alive than the live-CLI limit: as many as are over it. The
  limit has three modes (``maxLiveClisMode``): ``auto`` (the default) sizes it
  from physical memory, ``manual`` takes ``maxLiveClis``, ``unlimited`` has
  none. A stored ``maxLiveClis`` without a mode (set before the modes
  existed) is ``manual``.

What it takes - "idle and done":

- every guard of a reclaim the user asks for (lib/idleReclaim.ts
  ``reclaimBlockedBy``), judged by the window that holds the pane: not working,
  not waiting on an answer, not focused, no unsent input, no queued messages,
  no loop, no pipeline holding it, nothing still owed to its parent, resumable;
- nothing in it for ``idleMinutes`` (neither output nor a keystroke);
- no enabled Navide schedule aims at it (checked here, the scheduler is backend);
- nothing its CLI started is still running below it - a background shell and
  what runs in it (reclaim_guard). Such a pane is skipped this round, so the
  next oldest is taken instead, and asked about again next round.

Oldest first. The window that holds the pane does the reclaim and shows a
notice that names the panes and goes away by itself; it is logged here too.
Nothing goes to Telegram from here - the chat notice's "reclaim idle panes"
button reaches ``reclaim_now`` through ``resource_monitor.set_reclaim_idle``.

Under pressure the window is also asked to close idle plugin web views,
even when no pane is due (plan_054cc6 B12).

Settings (ui_settings): ``agentTeam.resources.autoReclaimIdlePanes`` (the
master switch over this and the window's timed idle sweep, default on),
``agentTeam.resources.autoReclaim`` (default on),
``agentTeam.resources.idleMinutes``, ``agentTeam.resources.maxLiveClisMode``,
``agentTeam.resources.maxLiveClis``.
"""

from __future__ import annotations

import asyncio
import logging
import time
from functools import lru_cache
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from . import resource_limits, resource_monitor

log = logging.getLogger(__name__)

#: The master switch: off stops this and the timed idle sweep in App.vue.
AUTO_RECLAIM_ALL_KEY = "agentTeam.resources.autoReclaimIdlePanes"
AUTO_RECLAIM_KEY = "agentTeam.resources.autoReclaim"
IDLE_MINUTES_KEY = "agentTeam.resources.idleMinutes"
MAX_LIVE_CLIS_KEY = "agentTeam.resources.maxLiveClis"
MAX_LIVE_CLIS_MODE_KEY = "agentTeam.resources.maxLiveClisMode"
MODE_AUTO = "auto"
MODE_MANUAL = "manual"
MODE_UNLIMITED = "unlimited"

IDLE_MINUTES_DEFAULT = 10
IDLE_MINUTES_MIN = 1
IDLE_MINUTES_MAX = 24 * 60
#: What ``manual`` starts from in the settings page.
MAX_LIVE_CLIS_DEFAULT = 40
MAX_LIVE_CLIS_MIN = 1
MAX_LIVE_CLIS_MAX = 500

#: ``auto``: the share of physical memory CLIs may plan to use, at
#: ``ESTIMATE_BYTES_PER_CLI`` each, never fewer than ``AUTO_FLOOR``. The same
#: rule as autoMemoryCap in src/shared/limitSettings.ts - keep them in step.
AUTO_MEMORY_SHARE = 0.3
AUTO_FLOOR = 4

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
    #: None: no limit.
    max_live_clis: int | None


def auto_memory_cap(total_bytes: int, per_item_bytes: int) -> int:
    """How many items of ``per_item_bytes`` fit in ``AUTO_MEMORY_SHARE`` of
    ``total_bytes``, never fewer than ``AUTO_FLOOR`` (32 GB of CLIs: 39)."""
    if total_bytes <= 0 or per_item_bytes <= 0:
        return AUTO_FLOOR
    return max(AUTO_FLOOR, int(total_bytes * AUTO_MEMORY_SHARE // per_item_bytes))


@lru_cache(maxsize=1)
def total_memory_bytes() -> int:
    """Physical memory; 0 when it cannot be read (``auto`` then uses the floor)."""
    try:
        import psutil

        return int(psutil.virtual_memory().total)
    except Exception:  # noqa: BLE001
        return 0


def max_live_clis_of(settings: Mapping[str, Any], total_bytes: int | None = None) -> int | None:
    """The live-CLI limit the settings ask for; None for no limit."""
    mode = settings.get(MAX_LIVE_CLIS_MODE_KEY)
    if mode not in (MODE_AUTO, MODE_MANUAL, MODE_UNLIMITED):
        mode = MODE_MANUAL if settings.get(MAX_LIVE_CLIS_KEY) is not None else MODE_AUTO
    if mode == MODE_UNLIMITED:
        return None
    if mode == MODE_MANUAL:
        return _int(settings, MAX_LIVE_CLIS_KEY, MAX_LIVE_CLIS_DEFAULT, MAX_LIVE_CLIS_MIN, MAX_LIVE_CLIS_MAX)
    total = total_memory_bytes() if total_bytes is None else total_bytes
    return auto_memory_cap(total, ESTIMATE_BYTES_PER_CLI)


def _int(settings: Mapping[str, Any], key: str, default: int, low: int, high: int) -> int:
    raw = settings.get(key)
    if isinstance(raw, bool):
        return default
    try:
        value = int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return value if low <= value <= high else default


def _on(settings: Mapping[str, Any], key: str) -> bool:
    """A switch that is on unless explicitly off."""
    return settings.get(key) not in (False, 0, "0", "false")


def config_of(settings: Mapping[str, Any]) -> Config:
    """The settings, each falling back to its default when unset or unreadable."""
    return Config(
        enabled=_on(settings, AUTO_RECLAIM_ALL_KEY) and _on(settings, AUTO_RECLAIM_KEY),
        idle_minutes=_int(settings, IDLE_MINUTES_KEY, IDLE_MINUTES_DEFAULT, IDLE_MINUTES_MIN, IDLE_MINUTES_MAX),
        max_live_clis=max_live_clis_of(settings),
    )


def plan_round(
    level: str, pressure_since: float | None, now: float, live: int, max_live: int | None,
) -> tuple[int, str | None]:
    """How many panes this round should reclaim, and why; ``(0, None)`` for none."""
    if max_live is not None and live > max_live:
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

    async def any_window(self) -> Any:
        """One main window, or None when none is open."""
        ...

    async def now_candidates(self) -> list[dict[str, Any]]:
        """Every main window's panes that are not working right now, however
        long they have been idle (the "reclaim now" rule)."""
        ...

    async def reclaim_now(self, window: Any, pane_ids: list[str]) -> list[str]:
        """Have one window reclaim these panes now (judged again, no notice);
        the names of the ones it did."""
        ...


class LiveWindows:
    """The real windows, asked one by one over the UI action bus."""

    async def any_window(self) -> Any:
        from . import app

        sessions = app.main_window_sessions()
        return sessions[0] if sessions else None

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

    async def now_candidates(self) -> list[dict[str, Any]]:
        from . import app
        from .mcp_server import server as mcp

        sessions = app.main_window_sessions()
        answers = await asyncio.gather(*(
            mcp._window_request(s, "ui.pane.reclaimNowCandidates", {}, mcp._Caller(kind="host"))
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

    async def reclaim_now(self, window: Any, pane_ids: list[str]) -> list[str]:
        from .mcp_server import server as mcp

        answer = await mcp._window_request(
            window, "ui.pane.reclaimNow", {"paneId": pane_ids}, mcp._Caller(kind="host"), timeout=60.0,
        )
        result = (answer or {}).get("result") if (answer or {}).get("ok") else None
        return [str(n) for n in (result or {}).get("reclaimed") or []] if isinstance(result, dict) else []

    async def reclaim(self, window: Any, pane_ids: list[str], idle_minutes: int, reason: str) -> list[str]:
        from .mcp_server import server as mcp

        answer = await mcp._window_request(
            window, "ui.pane.autoReclaim",
            {"paneId": pane_ids, "idleMinutes": idle_minutes, "reason": reason},
            mcp._Caller(kind="host"), timeout=60.0,
        )
        result = (answer or {}).get("result") if (answer or {}).get("ok") else None
        return [str(n) for n in (result or {}).get("reclaimed") or []] if isinstance(result, dict) else []


#: Why "reclaim now" left a pane: a schedule sends to it, its CLI still runs
#: work it started, or it started working before its window got to it.
SKIP_SCHEDULED = "scheduled"
SKIP_BACKGROUND = "background"
SKIP_CHANGED = "changed"


def _from_chat(source: str) -> bool:
    return source.startswith("chat:")


def _skipped_rows(skipped: dict[str, int]) -> list[dict[str, Any]]:
    return [{"reason": reason, "count": count} for reason, count in skipped.items() if count > 0]


def live_cli_count() -> int:
    """CLI panes with a running process: registered, started, window online,
    and an ordinary window pane (not an embedded AI panel)."""
    from . import agent_messaging

    return sum(
        1 for p in agent_messaging.list_panes()
        if p.realized and p.offline_since is None and not p.surface
    )


#: Pane id -> {name, reason, at} for each pane a round reclaimed on its own
#: (the live-CLI limit or memory pressure), not one the user asked for.
#: cli_rescue_scan lists the ones still a placeholder: such a pane passed the
#: window's "idle and done" guards, which cannot see a pane waiting on another
#: pane (2026-12-20: two panes waiting for their commander's go were reclaimed
#: by the limit and sat unopened for 80 minutes). Process memory: after a
#: backend restart every pane is a placeholder anyway.
_AUTO_RECLAIMED: dict[str, dict[str, Any]] = {}


def auto_reclaimed_placeholders() -> list[dict[str, Any]]:
    """The panes a round reclaimed that are still a restore placeholder, oldest
    first: {pane_id, name, workspace_path, agent_key, reason, at}. A pane opened
    again or gone from the registry is forgotten here."""
    from . import agent_messaging

    out: list[dict[str, Any]] = []
    for pane_id, rec in list(_AUTO_RECLAIMED.items()):
        entry = agent_messaging.get(pane_id)
        if entry is None or entry.realized:
            del _AUTO_RECLAIMED[pane_id]
            continue
        out.append({
            "pane_id": pane_id, "name": entry.name or rec["name"], "workspace_path": entry.workspace_path,
            "agent_key": entry.agent_key, "reason": rec["reason"], "at": rec["at"],
        })
    out.sort(key=lambda r: r["at"])
    return out


#: Pane id -> the work last written to the ledger as deferred for it, as its
#: sorted program names. A round runs every few seconds under pressure; the
#: same pane kept for the same work is written once, not every round (it
#: filled the ledger in hours). Programs, not pids: ``make -j8`` or test
#: workers start new pids every round and are still the same work.
_DEFERRED_LOGGED: dict[str, str] = {}


async def panes_with_live_work(pane_ids: list[str], windows: Mapping[str, str] | None = None) -> set[str]:
    """The panes whose CLI still runs work it started (reclaim_guard), each
    written to the error ledger (ui_diagnostics) as deferred, with the window
    that holds it (``windows``: pane id -> window id), once per change of work."""
    from . import agent_messaging, app, error_ledger, osplat, reclaim_guard

    terminals = app._TERMINALS  # noqa: SLF001 — None before any pane started: nothing to probe
    if terminals is None or not pane_ids:
        return set()
    live = {s.pane_id for s in terminals.live_sessions()}
    # A PTY reattached after a window reload keeps the pane's old id; what is
    # known about it is kept under the id the pane has now.
    live |= {agent_messaging.resolve_alias(p) for p in live} - {""}
    reclaim_guard.WORK.prune(live)
    for gone in [p for p in _DEFERRED_LOGGED if p not in live]:
        del _DEFERRED_LOGGED[gone]

    def probe_all() -> list[tuple[str, dict[str, Any]]]:
        snap = osplat.process_tree.snapshot()
        return [(p, reclaim_guard.probe_pane(p, terminals, snap=snap)) for p in pane_ids]

    held: set[str] = set()
    for pane_id, found in await asyncio.to_thread(probe_all):
        if not found["work_count"]:
            _DEFERRED_LOGGED.pop(pane_id, None)
            continue
        held.add(pane_id)
        programs = " ".join(sorted({reclaim_guard.program_of(p["command"]) for p in found["work"]}))
        if _DEFERRED_LOGGED.get(pane_id) != programs:
            _DEFERRED_LOGGED[pane_id] = programs
            error_ledger.record(
                "backend", "warn", "reclaim.deferred",
                "memory-auto-reclaim: kept for the next round — still running: "
                + reclaim_guard.describe(found["work"], found["work_count"]),
                pane_id=pane_id,
                **({"window": windows[pane_id]} if windows and windows.get(pane_id) else {}),
            )
    return held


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
        live_work: Callable[..., Any] = panes_with_live_work,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.windows: Windows = windows or LiveWindows()
        self._settings = settings
        self._live_count = live_count
        self._scheduled = scheduled
        self._live_work = live_work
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

    async def _now_plan(self) -> tuple[list[dict[str, Any]], dict[str, int]]:
        """The panes "reclaim now" takes, and how many it leaves and why:
        every pane not working right now, however long idle, except one a
        schedule sends to or one still running work it started."""
        candidates = await self.windows.now_candidates()
        scheduled = await self._scheduled()
        rest = [c for c in candidates if str(c["paneId"]) not in scheduled]
        window_ids = {str(c["paneId"]): getattr(c.get("window"), "window_id", "") or "" for c in rest}
        busy = await self._live_work([str(c["paneId"]) for c in rest], windows=window_ids)
        chosen = [c for c in rest if str(c["paneId"]) not in busy]
        skipped = {SKIP_SCHEDULED: len(candidates) - len(rest), SKIP_BACKGROUND: len(rest) - len(chosen)}
        return chosen, skipped

    async def count_now(self, source: str = "") -> dict[str, Any]:
        """What "reclaim now" would take: the count every button shows. A
        chat's button keeps its own rule (see reclaim_now)."""
        if _from_chat(source):
            _candidates, chosen = await self._choose(None, config_of(self._settings()).idle_minutes)
            return {"ok": True, "count": len(chosen), "skipped": []}
        chosen, skipped = await self._now_plan()
        return {"ok": True, "count": len(chosen), "skipped": _skipped_rows(skipped)}

    async def _choose(self, need: int | None, idle_minutes: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """The candidates, and the ones a round for ``need`` would take."""
        candidates = await self.windows.candidates(idle_minutes)
        protected = await self._scheduled()
        open_ids = [str(c["paneId"]) for c in candidates if str(c["paneId"]) not in protected]
        window_ids = {
            str(c["paneId"]): getattr(c.get("window"), "window_id", "") or "" for c in candidates
        }
        protected |= await self._live_work(open_ids, windows=window_ids)
        return candidates, pick(candidates, protected, need)

    async def reclaim_now(self, source: str) -> dict[str, Any]:
        """Reclaim now: the window's button, the phone and the chat notice's
        button. No idle minutes and no notice; the window judges each pane
        again, and one that started working meanwhile is left (``changed``).
        Returns {ok, reclaimed: n, names, skipped: [{reason, count}]}.

        A chat's button (source ``chat:<platform>``) keeps the rule it had
        before: every pane idle the configured minutes and done, through the
        auto-reclaim round (run)."""
        if _from_chat(source):
            result = await self.run(None, source, config_of(self._settings()).idle_minutes)
            names = [str(n) for n in result.get("reclaimed") or []]
            return {**result, "reclaimed": len(names), "names": names, "skipped": []}
        if self._busy.locked():
            return {"ok": False, "reclaimed": 0, "names": [], "skipped": [], "error": "busy"}
        async with self._busy:
            chosen, skipped = await self._now_plan()
            by_window: dict[int, tuple[Any, list[str]]] = {}
            for row in chosen:
                window = row.get("window")
                by_window.setdefault(id(window), (window, []))[1].append(str(row["paneId"]))
            names: list[str] = []
            for window, ids in by_window.values():
                try:
                    names += await self.windows.reclaim_now(window, ids)
                except Exception as err:  # noqa: BLE001 — one window must not stop the rest
                    log.warning("reclaim now: a window failed to reclaim %s: %s", ids, err)
            skipped[SKIP_CHANGED] = len(chosen) - len(names)
            log.info("reclaim now (%s): reclaimed %d pane(s)", source, len(names))
            return {"ok": True, "reclaimed": len(names), "names": names, "skipped": _skipped_rows(skipped)}

    async def run(self, need: int | None, reason: str, idle_minutes: int) -> dict[str, Any]:
        if self._busy.locked():
            return {"ok": False, "reclaimed": [], "error": "busy"}
        async with self._busy:
            candidates, chosen = await self._choose(need, idle_minutes)
            self._last = pick(candidates, set(), None)
            by_window: dict[int, tuple[Any, list[str]]] = {}
            for row in chosen:
                window = row.get("window")
                by_window.setdefault(id(window), (window, []))[1].append(str(row["paneId"]))
            if not by_window and reason == REASON_PRESSURE:
                # No pane is due, but the window still closes idle plugin
                # web views for the pressure (any one window: they live in
                # the main process).
                window = next((c.get("window") for c in candidates), None)
                if window is None:
                    window = await self.windows.any_window()
                if window is not None:
                    by_window[id(window)] = (window, [])
            reclaimed: list[str] = []
            for window, ids in by_window.values():
                try:
                    names = await self.windows.reclaim(window, ids, idle_minutes, reason)
                    reclaimed += names
                    if reason in (REASON_LIMIT, REASON_PRESSURE):
                        # The window answers with names; these are the rows it was handed.
                        for row in chosen:
                            if row.get("window") is window and str(row["paneId"]) in ids and row.get("name") in names:
                                _AUTO_RECLAIMED[str(row["paneId"])] = {
                                    "name": str(row.get("name") or ""), "reason": reason, "at": time.time(),
                                }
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
    resource_monitor.set_reclaim_now_count(_reclaimer.count_now)
    return asyncio.create_task(_reclaimer.loop())
