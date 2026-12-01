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

Record and ledger work (the run's JSON file, the cost ledger's SQL) runs in a
worker thread, as the code arena's does; only the bookkeeping of which pane is
armed stays on the event loop.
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
    """The question is in ``pane_id``: its next turn end is this candidate's
    answer. Blocking (file and ledger reads); the ws handler uses arm_async."""
    run, wall = _arm_record(workspace, run_id, cid, pane_id, cost_ledger)
    _register(run, cid, pane_id.strip(), wall)
    return run


async def arm_async(workspace: str, run_id: str, cid: str, pane_id: str, cost_ledger: Any) -> dict[str, Any]:
    run, wall = await asyncio.to_thread(_arm_record, workspace, run_id, cid, pane_id, cost_ledger)
    _register(run, cid, pane_id.strip(), wall)
    return run


def _arm_record(workspace: str, run_id: str, cid: str, pane_id: str, cost_ledger: Any) -> tuple[dict[str, Any], float]:
    with arena.answer_lock:
        return _arm_record_unlocked(workspace, run_id, cid, pane_id, cost_ledger)


def _arm_record_unlocked(workspace: str, run_id: str, cid: str, pane_id: str, cost_ledger: Any) -> tuple[dict[str, Any], float]:
    pane_id = (pane_id or "").strip()
    if not pane_id:
        raise ArenaError("pane_id is required")
    run = _answer_run(workspace, run_id)
    cand = arena.answer_slot(run, cid)
    if cand["status"] in ("done", "failed"):
        raise ArenaError(f"candidate {cid} already finished")
    if not cand["owned"] and cand["pane_id"] and cand["pane_id"] != pane_id:
        raise ArenaError(f"candidate {cid} answers in another pane")
    base = arena.pane_tokens(cost_ledger, pane_id)
    now = time.time()
    cand.update(pane_id=pane_id, status="answering", started_at=now, tokens_base=base or 0, tokens=0, error="")
    arena.save_run(run)
    return run, now


def _register(run: dict[str, Any], cid: str, pane_id: str, wall: float) -> None:
    global _loop
    _unarm(run["workspace"], run["id"], cid)
    _armed[pane_id] = _Armed(run["workspace"], run["id"], cid, wall)
    try:
        _loop = asyncio.get_running_loop()
    except RuntimeError:
        pass
    _ensure_listening()


def fail(workspace: str, run_id: str, cid: str, reason: str, stopped: str = "") -> dict[str, Any]:
    with arena.answer_lock:
        return _fail(workspace, run_id, cid, reason, stopped)


def _fail(workspace: str, run_id: str, cid: str, reason: str, stopped: str) -> dict[str, Any]:
    """No answer will come: the pane failed to open, closed, or was stopped.

    The first reason stands: a candidate already finished (answered, or
    failed — say stopped by the user) is left as it is, so a late failure
    report (an arm the stop made pointless) cannot overwrite why it ended."""
    run = _answer_run(workspace, run_id)
    cand = arena.answer_slot(run, cid)
    if stopped not in arena._STOPPED:
        raise ArenaError("invalid stop reason")
    _unarm(run["workspace"], run_id, cid)
    if cand["status"] in ("done", "failed"):
        return run
    cand.update(status="failed", error=(reason or "")[:_ERROR_MAX], finished_at=time.time())
    if stopped:
        cand["stopped"] = stopped
    arena.settle_answer_state(run)
    arena.save_run(run)
    return run


def unarm_run(workspace: str, run_id: str) -> None:
    """Forget every armed answerer of a run (the run was closed)."""
    for pane, armed in list(_armed.items()):
        if armed.workspace == workspace and armed.run_id == run_id:
            _armed.pop(pane, None)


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
    """A turn end (or the pane's close) for an armed pane. Unarmed here, on the
    loop, so a second report for the same pane finds nothing; the record work
    then runs in a thread (synchronously when no loop has armed anything, as
    in tests)."""
    armed = _armed.pop(pane_id, None)
    if armed is None:
        return
    loop = _loop
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        running = None
    if loop is None or running is not loop:
        run = _settle_record(pane_id, armed, text, error)
        if run is not None:
            _broadcast(run, armed.cid)
        return
    loop.create_task(_settle_async(pane_id, armed, text, error))


async def _settle_async(pane_id: str, armed: _Armed, text: str, error: str) -> None:
    try:
        run = await asyncio.to_thread(_settle_record, pane_id, armed, text, error)
    except Exception:  # noqa: BLE001
        log.exception("arena answer for pane %s not filed", pane_id)
        return
    if run is not None:
        _broadcast(run, armed.cid)


def _settle_record(pane_id: str, armed: _Armed, text: str, error: str) -> dict[str, Any] | None:
    with arena.answer_lock:
        return _settle_record_unlocked(pane_id, armed, text, error)


def _settle_record_unlocked(pane_id: str, armed: _Armed, text: str, error: str) -> dict[str, Any] | None:
    try:
        run = _answer_run(armed.workspace, armed.run_id)
        cand = arena.answer_slot(run, armed.cid)
    except ArenaError as err:
        log.info("arena answer for pane %s dropped: %s", pane_id, err)
        return None
    if run.get("state") == "closed" or cand["status"] != "answering" or cand["pane_id"] != pane_id:
        return None
    now = time.time()
    if error:
        cand.update(status="failed", error=error[:_ERROR_MAX], finished_at=now)
    else:
        from . import app

        total = arena.pane_tokens(getattr(app, "cost_ledger", None), pane_id)
        if total is not None:
            cand["tokens"] = max(0, total - int(cand.get("tokens_base") or 0))
        cand.update(status="done", answer=text, finished_at=now)
        if cand.get("kind") == "judge":
            from . import arena_review

            cand["vote"], cand["reason"] = arena_review.parse_vote(text, cand.get("order") or [])
    arena.settle_answer_state(run)
    arena.save_run(run)
    return run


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
    text. Never raises.

    A hook carries no time of its own: it is now. What makes the first hook
    after the arm the answer is the arm's own rule — the window arms only
    once the question was delivered, which the message queue does only to an
    idle pane or through the Stop hook that ended the previous turn. So no
    turn that began before the question can end after the arm. A turn-start
    comparison would not hold that line: a question handed over by a blocked
    Stop hook continues the turn that was already running, and its answer
    would be refused. Arming before delivery (on enqueue) would break this
    rule and must not be done."""
    try:
        armed = _armed.get(pane_id)
        if armed is None or not text.strip():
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
