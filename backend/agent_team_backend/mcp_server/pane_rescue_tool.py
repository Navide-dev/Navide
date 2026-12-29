"""cli_rescue_scan and cli_rescue_pane: the pane rescue health check and its
one-pane rescue (plan_c798c5, 0.2.55). Registered on the core server from
their own module, after cli_rebuild_pane, so the tools/list order before them
stays unchanged."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from mcp.server.fastmcp import Context

# Through the module, not imported names, so a test's monkeypatch of the
# core helpers reaches these tools too.
from . import server as core

#: How long one window gets to read its panes; the scan reads the process
#: tree of panes that have gone quiet.
SCAN_TIMEOUT_S = 20.0


def _refusal(code: str, error: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "error": error, "error_code": code, **extra}


def _commander_name(pane_id: str) -> str:
    from agent_team_backend import commander_service

    try:
        role = commander_service.current().role_of(pane_id)
    except Exception:  # noqa: BLE001 — no commander store is no commander
        return ""
    return str(role.get("name") or "") if role and role.get("role") == "commander" else ""


def _chat_bound(pane_id: str) -> bool:
    from agent_team_backend import channels

    manager = channels.get_manager()
    if manager is None:
        return False
    try:
        return any(b.pane_id == pane_id for b in manager.store.bindings())
    except Exception:  # noqa: BLE001
        return False


def _scan_row(raw: dict[str, Any]) -> dict[str, Any]:
    from agent_team_backend.pane_rescue import address_name

    pane_id = str(raw.get("paneId") or "")
    commander = _commander_name(pane_id)
    return {
        "pane_id": pane_id,
        "name": address_name(pane_id, str(raw.get("name") or "")),
        "workspace_path": str(raw.get("workspacePath") or ""),
        "agent_key": str(raw.get("agentKey") or ""),
        "problems": list(raw.get("problems") or []),
        "remedies": list(raw.get("remedies") or []),
        "needs_user": list(raw.get("needsUser") or []),
        "waiting": list(raw.get("waiting") or []),
        "suggest_close": bool(raw.get("suggestClose")),
        "missed_messages": int(raw.get("missed") or 0),
        "commander": commander or None,
        "chat_bound": _chat_bound(pane_id),
    }


def rescue_order(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Commanders first, then panes a chat is bound to, then the rest; stable.
    12-09: the commanders and the chat-bound panes were brought back first."""
    return sorted(rows, key=lambda r: 0 if r["commander"] else 1 if r["chat_bound"] else 2)


def _audit(pane_id: str, vendor: str, who: str, row: dict[str, Any]) -> None:
    """Record an agent's rescue in the pane's Navide Guard audit trail: it may
    have answered a prompt or restarted the CLI."""
    from agent_team_backend.guard import runtime as guard_runtime

    done = ", ".join(row.get("done") or []) or f"nothing done ({row.get('reason') or 'unknown'})"
    try:
        guard_runtime.store().audit_add({
            "ts": time.time(), "pane_id": pane_id, "vendor": vendor,
            "source": "agent", "tool": "rescue_pane",
            "excerpt": f"pane rescued by agent {who} via MCP: {done}"[:500],
            "level": "normal", "action": "allow", "rule_ids": [], "tainted": False,
        })
    except Exception:  # noqa: BLE001 — the rescue itself already happened
        core._log.warning("cli_rescue_pane: audit write failed", exc_info=True)


@core.server.tool()
async def cli_rescue_scan(ctx: Context, workspace_path: str = "") -> dict[str, Any]:
    """Health check: list every CLI pane that has stopped, in every workspace
    of every Navide window on this machine (one workspace with
    `workspace_path`), and why.

    `problems` per pane, from: "exited" (its CLI is gone, even when the pane
    still reads busy), "account-dialog", "login-expired", "update-prompt",
    "trust-folder", "limit-menu", "quota" (out of quota, waiting for the reset),
    "hung-busy" (mid-turn with no output for 20 minutes), "queue-stuck",
    "still-starting". `remedies` is what cli_rescue_pane would do on its own;
    `needs_user` is what only the user can settle; `waiting` clears by
    itself. `suggest_close` marks a pane whose CLI ended after it reported its
    work done: closing it is likely better than reviving it — ask whoever owns
    it, never close it on this alone. `missed_messages` counts the failed
    messages a rescue would hand the pane. Restore placeholders are not
    listed, with one exception: "reclaimed" is a pane Navide ended on its own
    to stay under the live-CLI limit or for memory pressure, and that has not
    been opened since. Its row adds `reclaimed` {reason: "limit"|"pressure",
    at (epoch seconds)}; it passed the "idle and done" checks, which cannot
    tell that a pane was waiting on another one. cli_rescue_pane does not open
    it: cli_send does (it opens a placeholder first by default), or
    cli_open_agent(pane_id=...). Ask whoever owns it whether it still has work.

    Rows come commanders first, then panes bound to a chat. `recent_rescues`
    is what was done lately, newest first. `windows_unanswered` counts windows
    that did not answer in time.

    Returns {ok, panes: [{pane_id, name, workspace_path, agent_key, problems,
    remedies, needs_user, waiting, suggest_close, missed_messages, commander,
    chat_bound}], recent_rescues, windows_unanswered}.
    """
    from agent_team_backend import app, pane_rescue

    try:
        caller = core._resolve_caller(ctx)
    except core.CallerUnknown as err:
        return {"ok": False, "error": str(err)}
    ws = (workspace_path or "").strip()
    args = {"workspacePath": ws} if ws else {}
    sessions = list(app.main_window_sessions())
    answers = await asyncio.gather(*(
        core._window_request(s, "ui.pane.rescueScan", args, caller, timeout=SCAN_TIMEOUT_S) for s in sessions
    ))
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    unanswered = 0
    for answer in answers:
        result = (answer or {}).get("result") if (answer or {}).get("ok") else None
        if not isinstance(result, dict):
            unanswered += 1
            continue
        for raw in result.get("rows") or []:
            if isinstance(raw, dict) and str(raw.get("paneId") or "") not in seen:
                seen.add(str(raw.get("paneId") or ""))
                rows.append(_scan_row(raw))
    from agent_team_backend import agent_messaging, auto_reclaim

    for gone in auto_reclaim.auto_reclaimed_placeholders():
        if gone["pane_id"] in seen or gone["reason"] == auto_reclaim.REASON_IDLE or (
            ws and agent_messaging._normalize_workspace(gone["workspace_path"]) != agent_messaging._normalize_workspace(ws)
        ):
            continue
        seen.add(gone["pane_id"])
        row = _scan_row({"paneId": gone["pane_id"], "name": gone["name"], "workspacePath": gone["workspace_path"],
                         "agentKey": gone["agent_key"], "problems": ["reclaimed"]})
        row["reclaimed"] = {"reason": gone["reason"], "at": gone["at"]}
        rows.append(row)
    recent = await core.run_in_db_thread(pane_rescue.recent, 20, ws)
    return {"ok": True, "panes": rescue_order(rows), "recent_rescues": recent, "windows_unanswered": unanswered}


@core.server.tool()
async def cli_rescue_pane(
    ctx: Context,
    target: core.PaneAddress = "",
    pane_id: str = "",
) -> dict[str, Any]:
    """Bring one stopped pane back (what cli_rescue_scan lists), the way a
    person would: each of its problems gets its own fix, once — an exited or
    hung CLI is resumed on its own conversation in the same pane (name,
    queue, bindings and schedules stay), Claude's account dialog is answered
    by meaning, never by its default row, the update menu and the pane's own
    folder-trust prompt get the CLI's own keys, a stale limit menu is left.
    Then the failed messages meant for it are handed to it as one list, each
    once, older ones marked as possibly out of date — the pane decides what
    still applies; nothing in the list is replayed blindly.

    Not done here, and answered instead: what only the user can settle
    (`needs_user`: an expired login, a trust prompt for another folder, an
    unrecognised update menu, a hung pane with commands still running in it),
    and a finished pane (`suggest_close`: closing it is likely better; ask its
    owner). Your own pane, panes on another device and restore placeholders
    are refused.

    Returns {ok, target, pane_id, rescued, new_pane_id, done, problems,
    needs_user, suggest_close, missed_sent, reason}. `ok` is true when every
    fix the pane needed went through (or nothing was wrong).
    """
    from agent_team_backend import message_routing, pane_rescue

    try:
        caller = core._resolve_caller(ctx)
    except core.CallerUnknown as err:
        return {"ok": False, "error": str(err)}
    me = caller.pane_id if caller.kind == "pane" else ""
    who = core._caller_label(caller)
    result, failure = core._resolve_pane_target(caller, me, target, pane_id)
    if failure is not None:
        if not (pane_id or "").strip() and message_routing.route(me, target).remote is not None:
            return _refusal(
                "rescue-local-only",
                f'cannot rescue "{target}": it names a pane on another device, and only panes '
                f"on this machine can be rescued from here.",
            )
        return failure
    pane = result.pane
    if pane.pane_id == me:
        return _refusal(
            "self-rescue", "that is your own pane — it is running, and this call is coming from it.",
            target=pane.qualified_name,
        )
    answer = await pane_rescue.request(pane.pane_id, pane.workspace_path, trigger="agent", by=who, caller=caller)
    if not answer["ok"]:
        return _refusal(answer["error_code"], answer["error"], target=pane.qualified_name)
    row = answer["row"]
    await core.run_in_db_thread(_audit, pane.pane_id, pane.agent_key or "", who, row)
    return {"target": pane.qualified_name, **row}
