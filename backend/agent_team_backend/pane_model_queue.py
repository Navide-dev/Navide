"""A model switch asked for while its pane is busy, made once the turn ends.

One per pane: a newer request replaces the older. Shared by the window's model
chip (pane.set_model with when_idle), cli_set_model(when_idle=True) and the
chat /model menu's "switch when idle". Each entry waits for its pane to be idle
and then switches it, or is cleared when the pane goes away (closed, reclaimed,
rebuilt under a new id), its CLI changes or its CLI stops. Whoever asked is told
how it ended through the entry's `notify`, and every window hears each change
as a "pane.model_queue" event: the model chip shows the pending switch, and the
pane's message queue holds until it is made, so the next turn runs on the new
model.

No time limit: a pending switch waits for the turn to end however long that
takes, and can be cancelled from the window (pane.cancel_model_switch) or the
chat (/model cancel)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

_log = logging.getLogger(__name__)

POLL_S = 1.0
# The renderer's DisplayStatus values for a CLI that is no longer running.
ENDED_STATUSES = frozenset({"exited", "error", "stopped"})
EVENT = "pane.model_queue"
# Refusals that mean "not yet", not "no": the messaging gate can read a pane
# idle a moment before its badge drops RUNNING, and the restart a switch needs
# refuses a pane still showing RUNNING (restart-busy).
RETRY_CODES = frozenset({"pane-busy", "restart-busy"})

Switch = Callable[[str], Awaitable[dict[str, Any]]]
Notify = Callable[[str, dict[str, Any]], Awaitable[None]]


@dataclass
class Pending:
    pane_id: str
    agent_key: str
    model: str
    effort: str
    #: "window" (the model chip), "agent" (cli_set_model) or "chat" (/model).
    origin: str
    #: Who asked, as the audit trail names them ("telegram:alice", a pane name).
    who: str
    #: Makes the switch on the pane id given; answers as switch_pane_model does.
    switch: Switch
    #: Told how it ended: outcome is "switched" | "failed" | "cancelled" |
    #: "replaced" | "cleared"; detail carries `result`, `by` or `reason`.
    notify: Notify
    #: {exists, busy, display_status, agent_key?} for a pane id.
    state: Callable[[str], dict[str, Any]] = field(default=lambda pane_id: pane_state(pane_id))
    #: Asked again right before switching (a chat sender may have lost access).
    allowed: Callable[[str], Awaitable[bool]] | None = None
    #: The model as menus name it ("Opus 5.5"); the id when empty.
    label: str = ""
    #: The pane's name, for what the user is told.
    pane_name: str = ""
    task: asyncio.Task[None] | None = None

    def public(self) -> dict[str, Any]:
        return {"pane_id": self.pane_id, "pane_name": self.pane_name, "model": self.model,
                "label": self.label or self.model, "effort": self.effort, "origin": self.origin,
                "who": self.who}


_pending: dict[str, Pending] = {}


def pane_state(pane_id: str) -> dict[str, Any]:
    from . import agent_messaging

    pane = agent_messaging.current(pane_id)
    if pane is None:
        return {"exists": False, "busy": False, "display_status": ""}
    return {"exists": True, "busy": bool(pane.busy),
            "display_status": getattr(pane, "display_status", "") or "",
            "agent_key": pane.agent_key or ""}


async def _app_broadcast(payload: dict[str, Any]) -> None:
    from . import app
    from .ipc import make_event

    await app.broadcast(make_event(EVENT, payload))


# Module-level so a test can swap it.
broadcast: Callable[[dict[str, Any]], Awaitable[None]] = _app_broadcast


async def _tell_windows(entry: Pending, state: str, **extra: Any) -> None:
    try:
        await broadcast({**entry.public(), "state": state, **extra})
    except Exception:  # noqa: BLE001 — the windows catch up on the next model_options read
        _log.warning("pane_model_queue: broadcast failed", exc_info=True)


async def _notify(entry: Pending, outcome: str, detail: dict[str, Any]) -> None:
    try:
        await entry.notify(outcome, detail)
    except Exception:  # noqa: BLE001 — one notifier failing must not break the queue
        _log.warning("pane_model_queue: notify failed", exc_info=True)


def get(pane_id: str) -> Pending | None:
    return _pending.get(pane_id)


def snapshot() -> list[dict[str, Any]]:
    return [p.public() for p in _pending.values()]


async def queue(entry: Pending) -> Pending:
    """Hold `entry` for its pane, replacing (and telling) an older one."""
    old = _pending.pop(entry.pane_id, None)
    if old is not None:
        if old.task is not None:
            old.task.cancel()
        await _notify(old, "replaced", {"by": entry.who})
    _pending[entry.pane_id] = entry
    entry.task = asyncio.create_task(_wait(entry))
    await _tell_windows(entry, "queued")
    return entry


async def cancel(pane_id: str, by: str) -> Pending | None:
    """Drop the pane's pending switch; `by` names who cancelled ("window", "chat",
    "agent"). None when nothing was pending."""
    entry = _pending.pop(pane_id, None)
    if entry is None:
        return None
    if entry.task is not None and entry.task is not asyncio.current_task():
        entry.task.cancel()
    await _tell_windows(entry, "cancelled", by=by)
    await _notify(entry, "cancelled", {"by": by})
    return entry


async def _end(entry: Pending, outcome: str, **detail: Any) -> None:
    if _pending.get(entry.pane_id) is not entry:
        return  # replaced or cancelled meanwhile: that path told everyone
    del _pending[entry.pane_id]
    extra: dict[str, Any] = {k: v for k, v in detail.items() if k != "result"}
    result = detail.get("result") or {}
    if outcome == "switched":
        extra["new_pane_id"] = str(result.get("pane_id") or entry.pane_id)
    elif outcome == "failed":
        extra["error"] = str(result.get("error") or result.get("error_code") or "")
    await _tell_windows(entry, outcome, **extra)
    await _notify(entry, outcome, detail)


def _cleared_reason(entry: Pending, st: dict[str, Any]) -> str:
    if not st.get("exists", True):
        return "gone"
    agent = st.get("agent_key")
    if agent and entry.agent_key and agent != entry.agent_key:
        return "cli-changed"
    if st.get("display_status") in ENDED_STATUSES:
        return "ended"
    return ""


async def _wait(entry: Pending) -> None:
    try:
        while _pending.get(entry.pane_id) is entry:
            await asyncio.sleep(POLL_S)
            st = entry.state(entry.pane_id)
            reason = _cleared_reason(entry, st)
            if reason:
                await _end(entry, "cleared", reason=reason)
                return
            if st.get("busy") or st.get("display_status") == "awaiting":
                continue
            if entry.allowed is not None and not await entry.allowed(entry.pane_id):
                await _end(entry, "cleared", reason="not-allowed")
                return
            result = await entry.switch(entry.pane_id)
            if not result.get("ok") and result.get("error_code") in RETRY_CODES:
                continue  # busy again the moment it was asked: keep waiting
            await _end(entry, "switched" if result.get("ok") else "failed", result=result)
            return
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 — a crash ends the wait, said like a failed switch
        _log.warning("pane_model_queue: wait failed", exc_info=True)
        await _end(entry, "failed", result={"ok": False, "error": str(exc)})
