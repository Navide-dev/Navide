"""cli_multi_ask: a pane asks one question of several panes and gets their answers
(Ask several, the arena's answer mode, plan c2c210 P5).

The run is the same one the window's Ask several dialog starts: arena.py
records it, the calling pane's own window types the question in
(ui.arena.dispatchAnswerRun, an action ui_invoke refuses — it is reached
through this tool only) and arena_answers.py files each answer off the pane's
turn end. The user sees the run on the window's answer board.

The caller asks as itself: the run's source is the calling pane, a borrowed
pane gets the question from the caller's own messaging name through the
ordinary queue — queued until it is idle, never interrupted, never closed —
and only the caller's own runs can be read back. The caller cannot answer
itself: it is mid-turn while it waits, so its own question would never go in.

Registered on the core server from its own module, after the group chat
tools, so the tools/list before it stays main's.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from mcp.server.fastmcp import Context

from agent_team_backend import agent_messaging, arena, arena_estimate
from agent_team_backend.arena import ArenaError

from . import server as core

WAIT_MAX_S = 1800.0
_POLL_S = 2.0
_DISPATCH_TIMEOUT_S = 120.0


def _refused(code: str, error: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "error_code": code, "error": error, **extra}


def _summary(run: dict[str, Any]) -> dict[str, Any]:
    return {
        "ok": True,
        "run_id": run["id"],
        "state": run["state"],
        "question": run["task"],
        "answers": [
            {
                "id": c["id"], "agent": c["agent"], "model": c["model"], "pane_id": c["pane_id"],
                "borrowed": not c["owned"], "status": c["status"], "answer": c["answer"],
                "error": c.get("error", ""), "tokens": int(c.get("tokens") or 0),
            }
            for c in run["candidates"]
        ],
    }


async def _wait(workspace: str, run_id: str, wait_s: float) -> dict[str, Any]:
    deadline = time.monotonic() + min(max(0.0, wait_s), WAIT_MAX_S)
    while True:
        run = await asyncio.to_thread(arena.load_run, workspace, run_id)
        if run["state"] != "running" or time.monotonic() >= deadline:
            return run
        await asyncio.sleep(_POLL_S)


def _answerers(caller_pane: str, workspace: str, raw: Any) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """The lineup as arena.start_answer_run takes it: a named pane of the
    caller's workspace (borrowed), or a CLI and model for a new pane."""
    if not isinstance(raw, list):
        return [], _refused("bad-answerers", "answerers must be a list")
    try:
        arena.check_lineup_size(len(raw), "answerers")
    except arena.ArenaError as err:
        return [], _refused("bad-answerers", str(err))
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            return [], _refused("bad-answerers", "each answerer is {pane} or {agent, model?, account?}")
        name = str(item.get("pane") or "").strip()
        if not name:
            out.append({k: str(item.get(k) or "") for k in ("agent", "model", "account")})
            continue
        found = agent_messaging.resolve(caller_pane, name)
        pane = found.pane
        if pane is None:
            return [], _refused(found.code or "unknown-target", found.error or f"no pane {name!r}")
        if found.cross_workspace or agent_messaging._normalize_workspace(pane.workspace_path) != workspace:
            return [], _refused("other-workspace", f"{name!r} is in another workspace; ask panes of your own")
        if pane.pane_id == caller_pane:
            return [], _refused("self-answer", "you cannot answer your own question: you are busy waiting for it")
        if pane.agent_key == "terminal":
            return [], _refused("terminal-pane", f"{name!r} is a terminal, not a CLI agent")
        out.append({"agent": pane.agent_key, "model": "", "pane_id": pane.pane_id})
    return out, None


@core.server.tool()
async def cli_multi_ask(
    ctx: Context,
    question: str = "",
    answerers: list[dict[str, str]] | None = None,
    run_id: str = "",
    wait_s: float = 0,
    budget_usd: float = 0,
) -> dict[str, Any]:
    """Ask one question of several CLI panes at once and get their answers side by side.

    Give at least 2 answerers and at most the user's setting (8 unless they
    changed it; it may have no limit). Each new answerer opens a pane.

    Each answerer is either `{"pane": "<name>"}`, a pane of your own workspace
    (it is borrowed: the question is queued until it is idle, it is never
    interrupted or closed), or `{"agent": "claude", "model": "...",
    "account": "..."}` for a new pane opened for this question. You cannot
    name yourself. The answers do not see each other.

    `wait_s` (up to 1800) waits for every answer before returning; 0 returns
    at once with `run_id`. Call again with only `run_id` (and `wait_s`) to read
    the answers later — your own runs only. `budget_usd` > 0 refuses to ask
    when the estimate (returned either way, as `estimate`) is above it.

    Returns {ok, run_id, state ("running" | "answered" | "closed"), question,
    answers: [{id, agent, model, pane_id, borrowed, status ("queued" |
    "answering" | "done" | "failed"), answer, error, tokens}], estimate?}. The
    user sees the same run on the window's answer board, where they can
    compare, vote, merge and pick one.
    """
    from agent_team_backend import app
    from agent_team_backend.mcp_server import open_agent_account
    from agent_team_backend.usage_service import service

    try:
        caller = core._resolve_caller(ctx)
    except core.CallerUnknown as err:
        return _refused("caller-unknown", str(err))
    if caller.kind != "pane":
        return _refused("not-a-pane", "only a CLI pane can ask several")
    entry = agent_messaging.get(caller.pane_id)
    if entry is None:
        return _refused("unknown-pane", "your pane is not registered with a window")
    workspace = agent_messaging._normalize_workspace(entry.workspace_path)

    if run_id:
        try:
            run = await asyncio.to_thread(arena.load_run, workspace, run_id)
        except ArenaError as err:
            return _refused("no-run", str(err))
        if not arena.is_answer_run(run) or run.get("source_pane_id") != caller.pane_id:
            return _refused("not-your-run", "only runs you started can be read here")
        return _summary(await _wait(workspace, run_id, wait_s))

    if not question.strip():
        return _refused("bad-question", "question is required")
    lineup, refusal = _answerers(caller.pane_id, workspace, answerers)
    if refusal is not None:
        return refusal
    for one in lineup:
        if one.get("pane_id"):
            continue
        # The default slot opens like any new pane (App.vue dispatchAnswerRun).
        account = one["account"] if one["account"] != open_agent_account.DEFAULT_ACCOUNT_ID else ""
        closed = await asyncio.to_thread(open_agent_account.key_refusal, one["agent"], account)
        if closed is not None:
            return closed
    doc = await asyncio.to_thread(app.cli_profiles_store.list)
    estimate = await arena_estimate.estimate(
        question, lineup, budget_usd=budget_usd, cost_ledger=getattr(app, "cost_ledger", None),
        profiles_doc=doc, account_snapshots=service.account_snapshots, live_snapshots=service.snapshots,
        failover=getattr(app, "quota_failover", None), now=time.time(),
    )
    if estimate["over_budget"]:
        return _refused("over-budget", f"the estimate is above budget_usd {budget_usd}", estimate=estimate)

    session = agent_messaging.owner(caller.pane_id)
    if session is None or getattr(session, "dead", False) or not app.is_main_window(session):
        return _refused("no-window", "your pane's window is not connected")
    try:
        run = await asyncio.to_thread(
            arena.start_answer_run, workspace, question, lineup, source_pane_id=caller.pane_id,
        )
    except ArenaError as err:
        return _refused("refused", str(err))
    reply = await core._window_request(
        session, "ui.arena.dispatchAnswerRun",
        {"workspace_path": workspace, "run_id": run["id"], "sender": entry.name},
        caller, timeout=_DISPATCH_TIMEOUT_S,
    )
    if not reply or not reply.get("ok"):
        error = (reply or {}).get("error") or "the window did not take the run"
        for cand in run["candidates"]:
            await asyncio.to_thread(_fail_quietly, workspace, run["id"], cand["id"], str(error))
        return _refused("dispatch-failed", str(error), run_id=run["id"])
    out = _summary(await _wait(workspace, run["id"], wait_s))
    out["estimate"] = estimate
    return out


def _fail_quietly(workspace: str, run_id: str, cid: str, reason: str) -> None:
    from agent_team_backend import arena_answers

    try:
        arena_answers.fail(workspace, run_id, cid, reason)
    except ArenaError:
        pass
