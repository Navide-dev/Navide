"""Answer-mode arena: take each answerer's reply off its pane's turn end.

The window types the question into every answerer's pane and, once it has
gone in, arms the candidate here (``arena.answer_arm``). From then on the
first turn end that carries text is the answer: a Claude Stop hook's own copy
of the turn's final message (``app.hook_reply_listeners``), or the
conversation-log reader's turn end (``app.pane_activity_listeners``), which is
what every CLI with a log reader reports. The listeners are the same two the
chat channels use; nothing in app.py changes for this.

A log turn end is taken only when the transcript stamped it after the arm: a
reader catching up may still be reporting an earlier turn of a pane the user
lent to the run. A pane that closes before answering fails its candidate; one
that never reports a turn end is failed by the window at the run's time limit.

Armed candidates live in this process only. After a backend restart an
answering candidate stays "answering" until the window fails it at the limit.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any

from . import arena
from .arena import ArenaError

log = logging.getLogger(__name__)

_ERROR_MAX = 300


@dataclass
class _Armed:
    workspace: str
    run_id: str
    cid: str
    armed_wall: float


#: pane id -> the candidate it is answering for. One run per pane at a time:
#: arming a pane again moves it to the newer candidate.
_armed: dict[str, _Armed] = {}
_loop: asyncio.AbstractEventLoop | None = None


def _ensure_listening() -> None:
    from . import app

    if on_pane_activity not in app.pane_activity_listeners:
        app.pane_activity_listeners.append(on_pane_activity)
    if on_hook_reply not in app.hook_reply_listeners:
        app.hook_reply_listeners.append(on_hook_reply)


def _answer_run(workspace: str, run_id: str) -> dict[str, Any]:
    run = arena.load_run(workspace, run_id)
    if not arena.is_answer_run(run):
        raise ArenaError("not an answer-mode run")
    return run


def arm(workspace: str, run_id: str, cid: str, pane_id: str, cost_ledger: Any) -> dict[str, Any]:
    """The question is in ``pane_id``: its next turn end is this candidate's answer."""
    global _loop
    pane_id = (pane_id or "").strip()
    if not pane_id:
        raise ArenaError("pane_id is required")
    run = _answer_run(workspace, run_id)
    cand = arena._candidate(run, cid)
    if cand["status"] in ("done", "failed"):
        raise ArenaError(f"candidate {cid} already finished")
    if not cand["owned"] and cand["pane_id"] and cand["pane_id"] != pane_id:
        raise ArenaError(f"candidate {cid} answers in another pane")
    base = arena.pane_tokens(cost_ledger, pane_id)
    now = time.time()
    cand.update(pane_id=pane_id, status="answering", started_at=now, tokens_base=base or 0, tokens=0, error="")
    arena.save_run(run)
    for other, armed in list(_armed.items()):
        if armed.workspace == run["workspace"] and armed.run_id == run_id and armed.cid == cid:
            _armed.pop(other, None)
    _armed[pane_id] = _Armed(run["workspace"], run_id, cid, now)
    try:
        _loop = asyncio.get_running_loop()
    except RuntimeError:
        pass
    _ensure_listening()
    return run


def fail(workspace: str, run_id: str, cid: str, reason: str, stopped: str = "") -> dict[str, Any]:
    """No answer will come: the pane failed to open, closed, or was stopped."""
    run = _answer_run(workspace, run_id)
    cand = arena._candidate(run, cid)
    if stopped not in arena._STOPPED:
        raise ArenaError("invalid stop reason")
    if cand["status"] != "done":
        cand.update(status="failed", error=(reason or "")[:_ERROR_MAX], finished_at=time.time())
        if stopped:
            cand["stopped"] = stopped
    _unarm(run["workspace"], run_id, cid)
    arena.settle_answer_state(run)
    arena.save_run(run)
    return run


def _unarm(workspace: str, run_id: str, cid: str) -> None:
    for pane, armed in list(_armed.items()):
        if armed.workspace == workspace and armed.run_id == run_id and armed.cid == cid:
            _armed.pop(pane, None)


def armed_panes() -> dict[str, tuple[str, str]]:
    """pane id -> (run id, candidate id); for tests and diagnostics."""
    return {pane: (a.run_id, a.cid) for pane, a in _armed.items()}


def _broadcast(run: dict[str, Any], cid: str) -> None:
    from . import app
    from .ipc import make_event

    event = make_event("arena.answer_update", {
        "workspace_path": run["workspace"], "run_id": run["id"], "candidate": cid, "run": run,
    })
    try:
        asyncio.get_running_loop().create_task(app.broadcast(event))
    except RuntimeError:
        pass


def _settle(pane_id: str, *, text: str = "", error: str = "") -> None:
    armed = _armed.pop(pane_id, None)
    if armed is None:
        return
    try:
        run = _answer_run(armed.workspace, armed.run_id)
        cand = arena._candidate(run, armed.cid)
    except ArenaError as err:
        log.info("arena answer for pane %s dropped: %s", pane_id, err)
        return
    if cand["status"] != "answering" or cand["pane_id"] != pane_id:
        return
    now = time.time()
    if error:
        cand.update(status="failed", error=error[:_ERROR_MAX], finished_at=now)
    else:
        from . import app

        total = arena.pane_tokens(getattr(app, "cost_ledger", None), pane_id)
        if total is not None:
            cand["tokens"] = max(0, total - int(cand.get("tokens_base") or 0))
        cand.update(status="done", answer=text, finished_at=now)
    arena.settle_answer_state(run)
    arena.save_run(run)
    _broadcast(run, armed.cid)


def _on_loop(fn: Any, *args: Any) -> None:
    """Listeners are called synchronously wherever the event was recorded;
    the record work runs on the loop the arm came from."""
    loop = _loop
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        running = None
    if loop is None or running is loop:
        fn(*args)
    elif not loop.is_closed():
        loop.call_soon_threadsafe(fn, *args)


def on_pane_activity(pane_id: str, entry: dict[str, Any] | None) -> None:
    """app.pane_activity_listeners: a log turn end with text after the arm is
    the answer; a forgotten (closed) pane fails its candidate. Never raises."""
    try:
        armed = _armed.get(pane_id)
        if armed is None:
            return
        if entry is None:
            _on_loop(_settle_safe, pane_id, "", "the pane closed before answering")
            return
        if entry.get("event_type") != "turn_complete" or entry.get("source") != "log":
            return
        wall = entry.get("event_wall")
        text = str(entry.get("text") or "")
        if wall is None or float(wall) < armed.armed_wall or not text.strip():
            return
        _on_loop(_settle_safe, pane_id, text, "")
    except Exception:  # noqa: BLE001
        log.exception("arena answer listener failed")


def on_hook_reply(pane_id: str, text: str, log_ended: bool) -> None:
    """app.hook_reply_listeners: a Claude Stop hook's copy of the turn's final
    text. The pane only had the question delivered while idle, so the first
    hook after the arm ends the turn that answered it. Never raises."""
    try:
        armed = _armed.get(pane_id)
        if armed is None or not text.strip() or time.time() < armed.armed_wall:
            return
        _on_loop(_settle_safe, pane_id, text, "")
    except Exception:  # noqa: BLE001
        log.exception("arena answer listener failed")


def _settle_safe(pane_id: str, text: str, error: str) -> None:
    try:
        _settle(pane_id, text=text, error=error)
    except Exception:  # noqa: BLE001
        log.exception("arena answer for pane %s not filed", pane_id)


def _reset_for_test() -> None:
    global _loop
    _armed.clear()
    _loop = None
