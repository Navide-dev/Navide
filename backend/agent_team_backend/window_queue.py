"""One outgoing broadcast queue per window connection.

A window that is not reading holds up only its own queue: broadcast() waits
WAIT_S for it once, then stops waiting until it has caught up. Nothing queued is
dropped. When a main window's connection goes, its activity and message events
-- unsent, made meanwhile, or sent in the last RESEND_S and maybe lost in the
socket's buffer -- are parked under its window_id and go first when it is back.
The window ignores an event id it already had (wsClient.ts).
"""
from __future__ import annotations

import asyncio
import itertools
import json
import logging
import time
from collections import Counter, deque
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from . import lag_stats

if TYPE_CHECKING:
    from .app import Session

log = logging.getLogger("agent_team_backend.window_queue")

WAIT_S = 1.0
MAX_ITEMS = 5000
MAX_BYTES = 32 * 1024 * 1024
PARK_S = 300.0
PARK_MAX = 2000
#: Longest a sender waits for a window that is connected but not keeping up:
#: its half hour, less the moment between its send and the event made here.
HOLD_MAX_S = 29 * 60.0
RESEND_S = 120.0
RESEND_MAX = 500
#: Longest a new connection's REPLAYED events wait for it to say which window it is.
HOLD_S = 5.0
#: Kept across a reconnect; the same list as REPLAYED_EVENTS in wsClient.ts.
REPLAYED = frozenset({"agent.activity", "agent_msg.deliver", "agent_msg.delivery_result", "agent_msg.cancel"})


class Item:
    """One event, shared by every queue it is in. A copy: its owner may change
    the payload once broadcast() returned."""

    def __init__(self, event: dict[str, Any]) -> None:
        self.event, self.size, self.at = dict(event), 1, time.monotonic()
        self.made = time.time()  # this one runs on while the machine sleeps
        try:
            text = json.dumps(event.get("payload"))
            self.event["payload"], self.size = json.loads(text), len(text)
        except (TypeError, ValueError):
            pass  # sending it fails the same way
        # A pane message: its pane's window, and whether the sender took it back.
        self.owner, self.withdrawn = None, False
        if event.get("type") == "agent_msg.deliver":
            from . import agent_messaging

            self.owner = agent_messaging.owner_of(str(event["payload"].get("target_pane_id") or ""))

    def is_for(self, window: "Session | str") -> bool:
        """Whether this connection, or this window id, is its pane's window."""
        owner_id = getattr(self.owner, "window_id", "")
        return self.owner is not None and (
            window is self.owner or bool(owner_id) and owner_id in (window, getattr(window, "window_id", "")))


class _Line:
    def __init__(self) -> None:
        self.items: deque[tuple[Item, asyncio.Future[None]]] = deque()
        self.task: asyncio.Task[None] | None = None
        self.sending: Item | None = None
        self.behind = False
        # Until the window is named: when it connected, and the events held back.
        self.opened: float | None = None
        self.held: list[Item] | None = None

    def full(self) -> bool:
        return len(self.items) >= MAX_ITEMS or sum(i.size for i, _ in self.items) >= MAX_BYTES


class _Park:
    """What a main window that is away still has to get."""

    def __init__(self) -> None:
        self.until = time.monotonic() + PARK_S
        self.items: list[Item] = []
        self.dropped: Counter[str] = Counter()

    def add(self, item: Item) -> None:
        self.items.append(item)
        if len(self.items) > PARK_MAX:  # the oldest "still working" first
            oldest = next((i for i in self.items if i.event["payload"].get("event_type") == "agent_active"),
                          self.items[0])
            self.items.remove(oldest)
            self.dropped[oldest.event["type"]] += 1


_LINES: "dict[Session, _Line]" = {}
_PARKS: dict[str, _Park] = {}
#: What each connection was sent lately: (when, item).
_SENT: "dict[Session, deque[tuple[float, Item]]]" = {}
#: Which connection was sent which pane message, by routing key; it outlives both (withdraw).
_GIVEN: "deque[tuple[str, Session]]" = deque(maxlen=MAX_ITEMS)
TASKS: set["asyncio.Task[None]"] = set()
_ORDER = itertools.count(1)


def _start(session: "Session", line: _Line) -> None:
    if line.task is None or line.task.done():
        line.task = asyncio.create_task(_run(session, line))
        TASKS.add(line.task)
        line.task.add_done_callback(TASKS.discard)


def put(session: "Session", item: Item) -> tuple[_Line, "asyncio.Future[None]"]:
    line = _LINES.setdefault(session, _Line())
    sent = asyncio.get_running_loop().create_future()
    if line.held is not None and item.event.get("type") in REPLAYED:
        line.held.append(item)
        sent.set_result(None)
        return line, sent
    line.items.append((item, sent))
    _start(session, line)
    return line, sent


async def settle(session: "Session", item: Item, line: _Line, sent: "asyncio.Future[None]") -> None:
    """Wait for one queued event, unless its window is known to be behind."""
    if not line.behind:
        await asyncio.wait({sent}, timeout=WAIT_S)
        if not sent.done() and not line.behind:
            line.behind = True
            log.warning("broadcast %s to session %#x timed out after %.0fs; its events queue until it catches up",
                        item.event.get("type", "?"), id(session), WAIT_S)
    if sent.done():
        return
    if line.full():
        log.warning("queue of session %#x is full (%d events); broadcasts wait for it", id(session), len(line.items))
        while _LINES.get(session) is line and line.full():
            await asyncio.wait({line.items[0][1]}, timeout=WAIT_S)


def _unwanted(item: Item) -> bool:
    """A tool request whose caller gave up: it may have asked again since."""
    from .mcp_server import server

    waiting = {"ui.invoke.request": server._ui_invoke_pending.pending,
               "agent_spawn.request": server._pending_spawns}.get(item.event.get("type", ""))
    return (waiting is not None and time.monotonic() - item.at > WAIT_S
            and item.event["payload"].get("request_id") not in waiting)


async def _run(session: "Session", line: _Line) -> None:
    from . import app

    while line.items:
        item, sent = line.items.popleft()
        kind = item.event.get("type", "?")
        if item.withdrawn:
            log.info("%s to session %#x not sent: it was withdrawn", kind, id(session))
        elif _unwanted(item):
            log.warning("%s to session %#x not sent: its caller stopped waiting", kind, id(session))
        else:
            line.sending, event = item, item.event
            if kind == "agent_msg.deliver":
                _GIVEN.append((event["payload"].get("msg_key"), session))
            if kind == "agent_msg.deliver" and event["payload"].get("target_agent_key") == "terminal":
                # The window never runs a command late; it counts from the send.
                held = max(0, int((time.time() - item.made) * 1000))
                event = {**event, "payload": {**event["payload"], "held_ms": held}}
            try:
                await asyncio.wait_for(session.send_json(event), app.SEND_BYTES_TIMEOUT_S)
            except TimeoutError:
                session._give_up_stalled(app.SEND_BYTES_TIMEOUT_S)
            except Exception as err:  # noqa: BLE001
                # About this event, not the window: a live session stays reachable.
                log.warning("broadcast %s to session %#x failed: %s; that window misses it", kind, id(session), err)
            if getattr(session, "dead", False):
                app.drop_session(session)
            lag_stats.meter.note(f"window {id(session):#x} main={app.is_main_window(session):d}",
                                 time.monotonic() - item.at)
        sent.done() or sent.set_result(None)
        if _LINES.get(session) is not line:
            return
        line.sending = None
        if kind in REPLAYED:
            _SENT.setdefault(session, deque(maxlen=RESEND_MAX)).append((time.monotonic(), item))
    if line.opened is None and _LINES.get(session) is line:
        del _LINES[session]
    if line.behind:
        line.behind = False
        log.info("session %#x caught up", id(session))


def _take(session: "Session") -> list[Item]:
    """Empty a connection's queue: its events to replay, oldest first."""
    line = _LINES.pop(session, None) or _Line()
    for _, sent in line.items:
        sent.done() or sent.set_result(None)
    lately = [item for at, item in _SENT.pop(session, ()) if time.monotonic() - at < RESEND_S]
    items = [*lately, *([line.sending] if line.sending else []), *(item for item, _ in line.items)]
    return [item for item in items if item.event.get("type") in REPLAYED]


def gone(session: "Session") -> None:
    """A connection went away: nobody waits for its queue any more, and its
    window's events are parked unless that window is already back."""
    from . import app

    items = _take(session)
    window_id = getattr(session, "window_id", "")
    if window_id and app.is_main_window(session) and window_id not in app.live_main_window_ids():
        park = _PARKS.setdefault(window_id, _Park())
        for item in items:
            park.add(item)


def keep(event: dict[str, Any] | None = None) -> None:
    """Park a new broadcast for every window that is away; forget those away too long."""
    for window_id, park in list(_PARKS.items()):
        if time.monotonic() > park.until:
            _report("did not come back", window_id, _PARKS.pop(window_id), park.items)
        elif event and event.get("type") in REPLAYED:
            park.add(Item(event))


def withdraw(msg_key: str) -> str:
    """Send this pane message to no window any more, nor again after a
    reconnect. "cancelled" when its pane's window never got it,
    "delivery-unconfirmed" when a connection that may be that window's did,
    "" when that window has to say."""
    places = [(window_id, i) for window_id, park in _PARKS.items() for i in park.items]
    places += [(session, i) for session, sent in _SENT.items() for _, i in sent]
    for session, line in _LINES.items():
        places += [(session, i) for i in (*(line.held or ()), *(i for i, _ in line.items))]
        if line.sending:
            places.append((session, line.sending))
    found = [(window, i) for window, i in places
             if i.event.get("type") == "agent_msg.deliver" and i.event["payload"].get("msg_key") == msg_key]
    for _, item in found:
        item.withdrawn = True
    given = [session for key, session in _GIVEN if key == msg_key]
    own = [item for window, item in found if item.is_for(window)]
    if not own or any(item.is_for(session) for item in own for session in given):
        return ""
    # Unsure of one that has not said which window it is, nor that it is no main window.
    named = [any(getattr(s, a, "") for a in ("window_id", "host_authenticated", "not_main")) for s in given]
    return "cancelled" if all(named) else "delivery-unconfirmed"


def holds(msg_key: str) -> bool:
    """A pane message no window took yet, but one still will: queued, or
    parked, and for less than HOLD_MAX_S. It still goes in after that."""
    items = [i for park in _PARKS.values() if time.monotonic() <= park.until for i in park.items]
    for line in _LINES.values():
        items += [*(line.held or ()), *([line.sending] if line.sending else []), *(i for i, _ in line.items)]
    return any(i.event.get("type") == "agent_msg.deliver" and i.event["payload"].get("msg_key") == msg_key
               and time.time() - i.made < HOLD_MAX_S for i in items)


def expects(window_id: str) -> bool:
    """Whether this page load is connected, or gone so briefly it may be back.
    A window that reloaded has a new id, and its queues went with the old one."""
    from . import agent_messaging, app

    park = _PARKS.get(window_id)
    away_s = time.monotonic() - park.until + PARK_S if park else float("inf")
    return window_id in app.live_main_window_ids() or away_s < agent_messaging.OFFLINE_GRACE_S


def _report(what: str, window_id: str, park: _Park, items: Iterable[Item]) -> None:
    log.log(logging.WARNING if park.dropped else logging.INFO, "window %s %s: events=%s dropped=%s",
            window_id[:8], what, dict(Counter(i.event["type"] for i in items)), dict(park.dropped))


def opened(session: "Session") -> None:
    """While a window is away a new connection may be that one: its REPLAYED
    events wait until it says which window it is (claim), at most HOLD_S."""
    keep()
    session.connection_no = next(_ORDER)
    line = _LINES[session] = _Line()
    line.opened, line.held = time.monotonic(), [] if _PARKS else None

    def release() -> None:
        if line.held is not None and _LINES.get(session) is line:  # still unnamed
            log.info("session %#x named no window in %.0fs; sending its events", id(session), HOLD_S)
            held, line.held = line.held, None
            for item in held:
                put(session, item)

    asyncio.get_running_loop().call_later(HOLD_S, release)


def _late(items: list[Item], opened: float) -> list[Item]:
    """For a window that already has events newer than these: the older ones
    without "still working", then that once more for each pane it is true of."""
    older = [i for i in items if i.at <= opened and i.event["payload"].get("event_type") != "agent_active"]
    state = {i.event["payload"].get("pane_id"): i for i in items if i.event["type"] == "agent.activity"}
    log.info("late window: %d of %d older events sent", len(older), sum(i.at <= opened for i in items))
    for item in state.values():
        if item.event["payload"].get("event_type") == "agent_active":
            older.append(item if item.at <= opened else Item({
                **item.event, "id": str(uuid4()),  # seen already: the state only, under a new id
                "payload": {**item.event["payload"], "detail": "", "text": "", "entries": []}}))
    return older


def claim(session: "Session") -> None:
    """The connection proved to be a main window: what was parked for it goes first."""
    from . import app

    window_id = getattr(session, "window_id", "")
    others = [s for s in app.main_window_sessions() if s is not session and s.window_id == window_id]
    mine = getattr(session, "connection_no", 0)
    if getattr(session, "dead", False) or any(getattr(s, "connection_no", 0) > mine for s in others):
        app._SESSIONS.discard(session)
        return  # the window has left this connection; its new one keeps its queue
    park = _PARKS.pop(window_id, None)
    items = list(park.items) if park else []
    for other in others:  # the connection it left, not closed yet
        app._SESSIONS.discard(other)
        items += _take(other)
    if park:
        _report("is back", window_id, park, items)
    line = _LINES.setdefault(session, _Line())
    if items and line.opened is not None and line.held is None:
        items = _late(items, line.opened)
    known = {i.event.get("id") for i in items}
    items += [i for i in line.held or () if i.event.get("id") not in known]
    loop = asyncio.get_running_loop()
    line.items.extendleft((item, loop.create_future()) for item in reversed(items))
    line.opened = line.held = None
    _start(session, line)
