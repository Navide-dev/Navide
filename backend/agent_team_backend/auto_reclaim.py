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
- it is not waiting on an answer to a message it sent (reply_wait), unless
  memory is short: the answer then opens it again (``reopen_parked``). One the
  user asks for from a chat takes it too, and is not opened again on its own;
- nothing its CLI started is still running below it - a background shell and
  what runs in it (reclaim_guard). Such a pane is skipped this round, so the
  next oldest is taken instead, and asked about again next round.

A pane a round or the window's timed idle sweep reclaimed is opened again when
a message is waiting on it, also at the live-CLI limit: one idle pane makes room for it, or, with none to take,
it goes up to ``OVER_LIMIT_MAX`` over the limit (see ``reopen_parked``).

Oldest first; a pane its window turns down when asked gives way to the next one
(up to ``REFUSED_MAX`` more a round). The window that holds the pane does the reclaim and shows a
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
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from . import reply_wait, resource_limits, resource_monitor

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

#: At the limit with a message waiting and no pane to reclaim for it: this many
#: CLIs may run over the limit. Later rounds reclaim back down to it.
OVER_LIMIT_MAX = 2
#: A pane opened for its message is kept this long, so two panes with messages
#: do not take turns being reclaimed. Longer than the default idle minutes.
REOPEN_KEEP_S = 15 * 60.0
#: Between two panes reclaimed to make room for a message.
SWAP_GAP_S = 60.0
#: A window judges a pane again when asked to reclaim it, and may keep it. This
#: many more panes are tried in the same round; one kept goes after the others
#: for REFUSED_S, so the panes behind it have their turn.
REFUSED_MAX = 5
REFUSED_S = 300.0

#: What a reclaim is expected to free, for the chat notice's list. A round
#: figure, the same one the status bar's "reclaim now" estimate uses.
ESTIMATE_BYTES_PER_CLI = 250 * 1024 * 1024

REASON_PRESSURE = "pressure"
REASON_LIMIT = "limit"
#: The window's timed idle sweep (App.vue sweepIdlePanes), told by note_reclaimed.
REASON_IDLE = "idle"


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


def pick(
    candidates: list[dict[str, Any]], protected: set[str], need: int | None, last: Collection[str] = (),
    refused: Mapping[str, float] | None = None,
) -> list[dict[str, Any]]:
    """The candidates to reclaim: unprotected, oldest first with those in
    ``last`` after the others, at most ``need`` (None: all of them). Those in
    ``refused`` (pane id -> when) go after the rest, the longest ago first."""
    refused = refused or {}
    rows = [c for c in candidates if str(c.get("paneId") or "") not in protected]
    rows.sort(key=lambda c: (
        str(c.get("paneId") or "") in last, refused.get(str(c.get("paneId") or ""), float("-inf")),
        float(c.get("lastTouchedAt") or 0),
    ))
    return rows if need is None else rows[:max(0, need)]


class Windows(Protocol):
    async def candidates(self, idle_minutes: int, reason: str = "") -> list[dict[str, Any]]:
        """Every main window's reclaimable panes, each row with an opaque
        ``window`` naming the window that holds it. With ``reason`` the limit,
        a pane with unsent text is kept however old the text is."""
        ...

    async def reclaim(self, window: Any, pane_ids: list[str], idle_minutes: int, reason: str) -> list[str]:
        """Have one window reclaim these panes (it judges each again); the
        names of the ones it did. Raises when the window does not answer."""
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

    def __init__(self) -> None:
        # The panes the windows kept since the last take_skipped, with why
        # (the guard of lib/idleReclaim.ts, or the live-work hold).
        self._skipped: list[dict[str, Any]] = []

    def take_skipped(self) -> list[dict[str, Any]]:
        out, self._skipped = self._skipped, []
        return out

    def _note_skipped(self, result: Any) -> None:
        for row in (result or {}).get("skipped") or [] if isinstance(result, dict) else []:
            if isinstance(row, dict) and row.get("paneId"):
                self._skipped.append({
                    "pane_id": str(row["paneId"]), "name": str(row.get("name") or row["paneId"]),
                    "reason": str(row.get("reason") or ""),
                })

    async def any_window(self) -> Any:
        from . import app

        sessions = app.main_window_sessions()
        return sessions[0] if sessions else None

    async def candidates(self, idle_minutes: int, reason: str = "") -> list[dict[str, Any]]:
        from . import app
        from .mcp_server import server as mcp

        sessions = app.main_window_sessions()
        answers = await asyncio.gather(*(
            mcp._window_request(s, "ui.pane.autoReclaimCandidates", {"idleMinutes": idle_minutes, "reason": reason},
                                mcp._Caller(kind="host"))
            for s in sessions
        ))
        rows: list[dict[str, Any]] = []
        self._skipped = []
        for session, answer in zip(sessions, answers):
            result = (answer or {}).get("result") if (answer or {}).get("ok") else None
            self._note_skipped(result)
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
        if not (answer or {}).get("ok"):
            raise RuntimeError((answer or {}).get("error_code") or "the window did not answer")
        result = answer.get("result")
        self._note_skipped(result)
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


#: Pane id -> {name, reason, at} for each pane Navide reclaimed on its own (the
#: live-CLI limit, memory pressure or the timed idle sweep), not one the user
#: asked for. cli_rescue_scan lists the ones a round took that are still a
#: placeholder: such a pane passed the
#: window's "idle and done" guards, which cannot see a pane waiting on another
#: pane (2026-12-20: two panes waiting for their commander's go were reclaimed
#: by the limit and sat unopened for 80 minutes). Process memory: after a
#: backend restart every pane is a placeholder anyway.
_AUTO_RECLAIMED: dict[str, dict[str, Any]] = {}


def note_reclaimed(pane_id: str, name: str, reason: str) -> None:
    """Navide reclaimed ``pane_id`` on its own: a message left on it may open it."""
    if pane_id:
        _AUTO_RECLAIMED[pane_id] = {"name": name, "reason": reason, "at": time.time()}


def auto_reclaimed_placeholders() -> list[dict[str, Any]]:
    """The panes in _AUTO_RECLAIMED that are still a restore placeholder, oldest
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


#: Pane id -> when a message was first left on it while it was a placeholder
#: (a cli_send whose open did not happen, an MSG block without one). Not an
#: ack, and not a cli_send that said ``open_target: false``. Only the panes in _AUTO_RECLAIMED are opened for it.
_PARKED: dict[str, float] = {}

#: Pane id -> when its automatic open was last tried: one that did not open is
#: tried again after REOPEN_RETRY_S, not every round.
_REOPEN_TRIED: dict[str, float] = {}
REOPEN_RETRY_S = 300.0

#: Why an open did not take when the saved conversation is what is missing. No
#: pane is reclaimed for such a one again: it waits for a free place.
_NO_CONVERSATION = frozenset({"fresh-refused", "resume-unavailable", "session-unavailable"})


def note_parked(pane_id: str, now: float | None = None) -> None:
    """A message was left on ``pane_id``, a placeholder."""
    if pane_id:
        _PARKED.setdefault(pane_id, time.time() if now is None else now)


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
        awaiting: Callable[[], set[str]] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.windows: Windows = windows or LiveWindows()
        self._settings = settings
        self._live_count = live_count
        self._scheduled = scheduled
        self._live_work = live_work
        self._awaiting = awaiting or reply_wait.waiting_pane_ids
        self._clock = clock
        self.pressure_since: float | None = None
        self._held: dict[str, str] = {}
        self._last: list[dict[str, Any]] = []
        self._busy = asyncio.Lock()
        # Pane id -> when reopen_parked opened it; when a pane last made room.
        self._reopened: dict[str, float] = {}
        self._swapped_at: float | None = None
        self._unresumable: set[str] = set()
        # Panes that did not open after another made room for them: no pane is
        # reclaimed for them again.
        self._no_swap: set[str] = set()
        # Pane id -> when its open was started, until it is known how it ended:
        # one that outlasts the wait goes on in the window.
        self._opening: dict[str, float] = {}
        # Pane id -> when its window kept it though this asked for it; and
        # whether the last run left panes it may still ask for.
        self._refused: dict[str, float] = {}
        self._more_to_ask = False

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
            candidates, chosen = await self._choose(None, config_of(self._settings()).idle_minutes, source)
            return {"ok": True, "count": len(chosen), "skipped": self._skipped(candidates)}
        chosen, skipped = await self._now_plan()
        return {"ok": True, "count": len(chosen), "skipped": _skipped_rows(skipped)}

    def _just_reopened(self) -> set[str]:
        """The panes opened for their message less than REOPEN_KEEP_S ago, by
        the ids they have now."""
        from . import agent_messaging

        self._settle_opening()
        now = self._clock()
        self._reopened = {p: at for p, at in self._reopened.items() if now - at < REOPEN_KEEP_S}
        return {agent_messaging.resolve_alias(p) or p for p in self._reopened}

    def _settle_opening(self) -> None:
        """An open that outlasted its wait and has come up since counts as
        reopened from now; one that has not by REOPEN_RETRY_S is given up."""
        from . import agent_messaging

        now = self._clock()
        for pane_id, at in list(self._opening.items()):
            entry = agent_messaging.current(pane_id)
            if entry is not None and entry.realized:
                self._reopened[entry.pane_id] = now
            elif now - at < REOPEN_RETRY_S:
                continue
            self._opening.pop(pane_id, None)

    def _places_taken(self, pane_id: str) -> int:
        """The live CLIs and the ones still opening, ``pane_id`` left out."""
        return self._live_count() + sum(1 for p in self._opening if p != pane_id)

    async def _choose(
        self, need: int | None, idle_minutes: int, reason: str, for_message: bool = False,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """The candidates, and the ones a round for ``need`` would take. The
        ones kept here are in ``self._held``: pane id -> why. A pane just
        reopened is kept, but goes last when a round runs with memory short. The
        limit alone leaves the ``held`` ones (idleReclaim.ts heldIdleMs); memory
        pressure does not, nor making room ``for_message``."""
        candidates = await self.windows.candidates(idle_minutes, reason)
        now = self._clock()
        self._refused = {p: at for p, at in self._refused.items() if now - at < REFUSED_S}
        held: dict[str, str] = {}
        reopened = self._just_reopened()
        if _from_chat(reason) or resource_monitor.current_level() == resource_monitor.NORMAL:
            held.update(dict.fromkeys(reopened, "just-reopened"))
        for pane_id in await self._scheduled():
            held.setdefault(pane_id, "scheduled")
        if not _from_chat(reason) and resource_monitor.current_level() == resource_monitor.NORMAL:
            for pane_id in self._awaiting():
                held.setdefault(pane_id, "awaiting-reply")
        if reason == REASON_LIMIT and not for_message and plan_round(
            resource_monitor.current_level(), self.pressure_since, now, 0, None,
        )[1] != REASON_PRESSURE:
            for c in candidates:
                if c.get("held"):
                    held.setdefault(str(c["paneId"]), "too-recent")
        open_ids = [str(c["paneId"]) for c in candidates if str(c["paneId"]) not in held]
        window_ids = {
            str(c["paneId"]): getattr(c.get("window"), "window_id", "") or "" for c in candidates
        }
        for pane_id in await self._live_work(open_ids, windows=window_ids):
            held.setdefault(pane_id, "live-children")
        self._held = held
        return candidates, pick(candidates, set(held), need, last=reopened, refused=self._refused)

    def _skipped(self, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Every pane kept this round, with why: {pane_id, name, reason}, one row
        a pane. The windows say why for the panes they kept; ``_held`` for the
        candidates kept here."""
        take = getattr(self.windows, "take_skipped", None)
        rows = list(take()) if callable(take) else []
        for c in candidates:
            pane_id = str(c["paneId"])
            if pane_id in self._held:
                rows.append({"pane_id": pane_id, "name": str(c.get("name") or pane_id), "reason": self._held[pane_id]})
        seen: set[str] = set()
        out = []
        for row in rows:
            if row["pane_id"] not in seen:
                seen.add(row["pane_id"])
                out.append(row)
        return out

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
            return {**result, "reclaimed": len(names), "names": names, "skipped": result.get("skipped") or []}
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

    async def run(
        self, need: int | None, reason: str, idle_minutes: int, for_message: bool = False,
    ) -> dict[str, Any]:
        if self._busy.locked():
            return {"ok": False, "reclaimed": [], "error": "busy"}
        async with self._busy:
            candidates, rows = await self._choose(None, idle_minutes, reason, for_message)
            self._last = pick(candidates, set(), None)
            batch = rows if need is None else rows[:max(0, need)]
            if not batch and reason == REASON_PRESSURE:
                # No pane is due, but the window still closes idle plugin
                # web views for the pressure (any one window: they live in
                # the main process).
                window = next((c.get("window") for c in candidates), None)
                if window is None:
                    window = await self.windows.any_window()
                if window is not None:
                    try:
                        await self.windows.reclaim(window, [], idle_minutes, reason)
                    except Exception as err:  # noqa: BLE001
                        log.warning("auto reclaim: a window failed to close idle web views: %s", err)
            reclaimed: list[str] = []
            tried, answered = 0, True
            while batch:
                tried += len(batch)
                names, answered = await self._reclaim_rows(batch, idle_minutes, reason)
                reclaimed += names
                if need is None or not answered:
                    break  # a window that did not answer may still be reclaiming
                short = max(0, need - len(reclaimed))
                batch = rows[tried:min(tried + short, need + REFUSED_MAX)]
            self._more_to_ask = not answered or any(str(r["paneId"]) not in self._refused for r in rows[tried:])
            taken = {str(r["paneId"]) for r in rows[:tried]}
            self._last = [r for r in self._last if str(r["paneId"]) not in taken]
            if reclaimed:
                log.info("auto reclaim (%s): reclaimed %d idle pane(s): %s", reason, len(reclaimed), ", ".join(reclaimed))
            elif need:
                log.debug("auto reclaim (%s): %d wanted, none idle and done to take", reason, need)
            return {"ok": True, "reclaimed": reclaimed, "skipped": self._skipped(candidates)}

    async def _reclaim_rows(
        self, rows: list[dict[str, Any]], idle_minutes: int, reason: str,
    ) -> tuple[list[str], bool]:
        """Have each window reclaim its share of ``rows``: the names that went,
        and whether every window answered."""
        by_window: dict[int, tuple[Any, list[dict[str, Any]]]] = {}
        for row in rows:
            window = row.get("window")
            by_window.setdefault(id(window), (window, []))[1].append(row)
        reclaimed: list[str] = []
        answered = True
        for window, share in by_window.values():
            ids = [str(row["paneId"]) for row in share]
            names: list[str] = []
            try:
                names = await self.windows.reclaim(window, ids, idle_minutes, reason)
            except Exception as err:  # noqa: BLE001 — one window must not stop the rest
                answered = False
                log.warning("auto reclaim: a window failed to reclaim %s: %s", ids, err)
            reclaimed += names
            # The window answers with names; these are the rows it was handed.
            for pane_id, row in zip(ids, share):
                if row.get("name") not in names:
                    self._refused[pane_id] = self._clock()
                elif reason in (REASON_LIMIT, REASON_PRESSURE):
                    note_reclaimed(pane_id, str(row.get("name") or ""), reason)
        return reclaimed, answered

    async def _make_room(self, cfg: Config, limit: int, pane_id: str) -> bool:
        """Whether ``pane_id`` may start with the limit reached: a pane this
        reclaims, by the rules of any limit round but the longer time of the
        ``held`` ones (a message waits), gives its place; with none to take, up
        to OVER_LIMIT_MAX may run over the limit."""
        if not cfg.enabled:
            return False
        now = self._clock()
        if self._swapped_at is not None and now - self._swapped_at < SWAP_GAP_S:
            return False
        result = await self.run(1, REASON_LIMIT, cfg.idle_minutes, for_message=True)
        if not result["ok"]:
            return False  # another round is running: nothing is known about the panes
        if result["reclaimed"]:
            self._swapped_at = now
            return True
        if self._more_to_ask:
            return False  # there may be one to take yet: the next round asks
        return self._places_taken(pane_id) < limit + OVER_LIMIT_MAX

    async def reopen_parked(self, now: float | None = None) -> list[str]:
        """Open the panes Navide reclaimed on its own that a message is waiting on (0.2.59
        Q36), oldest message first, while memory is normal. With the live-CLI
        limit reached, one a round is opened, if there is room to make for it
        (_make_room). Only onto the saved conversation: one
        that cannot resume stays a placeholder with its message, as before. A
        pane the user reclaimed or closed, and one restored at startup, is not
        in _AUTO_RECLAIMED and is never opened here. Returns the names opened."""
        from . import agent_messaging
        from .mcp_server import server as mcp

        self._settle_opening()
        at = time.time() if now is None else now
        due = {r["pane_id"]: r for r in auto_reclaimed_placeholders()}
        for pane_id in [p for p in _PARKED if p not in due]:
            del _PARKED[pane_id]
            _REOPEN_TRIED.pop(pane_id, None)
        self._unresumable &= set(_PARKED)
        self._no_swap &= set(_PARKED)
        opened: list[str] = []
        cfg = config_of(self._settings())
        limit = cfg.max_live_clis
        made_room = False
        for pane_id in sorted(_PARKED, key=_PARKED.__getitem__):
            if resource_monitor.current_level() != resource_monitor.NORMAL:
                break
            if at - _REOPEN_TRIED.get(pane_id, float("-inf")) < REOPEN_RETRY_S:
                continue
            entry = agent_messaging.get(pane_id)
            if entry is None or entry.realized:
                continue
            at_limit = limit is not None and self._places_taken(pane_id) + 1 > limit
            if at_limit:
                if pane_id in self._unresumable or entry.offline:
                    continue
                if made_room:
                    break
                if pane_id in self._no_swap:
                    # A pane went for it before: only over the limit now, and
                    # the next round takes a pane once it is really open.
                    if not cfg.enabled or self._places_taken(pane_id) >= limit + OVER_LIMIT_MAX:
                        continue
                elif not await self._make_room(cfg, limit, pane_id):
                    break
                made_room = True
                # Reclaiming takes a while: look again before opening.
                if resource_monitor.current_level() != resource_monitor.NORMAL:
                    break
                entry = agent_messaging.get(pane_id)
                if entry is None or entry.realized:
                    continue
            _REOPEN_TRIED[pane_id] = at
            self._opening[pane_id] = self._clock()
            try:
                result = await mcp._open_placeholder(entry, require_resume=True, throttle=True)
            except Exception as err:  # noqa: BLE001 — one pane must not stop the rest
                log.warning("auto reclaim: reopening %s failed: %s", pane_id, err)
                if at_limit:
                    self._no_swap.add(pane_id)
                continue
            if result.get("reason") != "ui_action_timeout":
                self._opening.pop(pane_id, None)
            if result.get("realized"):
                name = due[pane_id]["name"]
                opened.append(name)
                self._reopened[(result.get("pane") or entry).pane_id] = self._clock()
                _PARKED.pop(pane_id, None)
                _REOPEN_TRIED.pop(pane_id, None)
                _AUTO_RECLAIMED.pop(pane_id, None)
            else:
                if result.get("reason") in _NO_CONVERSATION:
                    self._unresumable.add(pane_id)
                elif at_limit:
                    self._no_swap.add(pane_id)
                log.info("auto reclaim: %s stays closed with its message (%s)", pane_id, result.get("reason"))
        if opened:
            log.info("auto reclaim: reopened %d pane(s) a message waits on: %s", len(opened), ", ".join(opened))
        return opened

    async def loop(self) -> None:
        while True:
            await asyncio.sleep(TICK_S)
            try:
                await self.tick()
            except Exception as err:  # noqa: BLE001 — the loop outlives a bad round
                log.warning("auto reclaim: round failed: %s", err)
            try:
                await self.reopen_parked()
            except Exception as err:  # noqa: BLE001
                log.warning("auto reclaim: reopening parked panes failed: %s", err)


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
