"""cli_rebuild_pane: rebuild named CLI panes the way the toolbar's rebuild does
(0.2.55). Registered on the core server from its own module, after the
settings tools, so the tools/list order before it stays unchanged."""

from __future__ import annotations

import time
from typing import Any, Literal

from mcp.server.fastmcp import Context
from pydantic import BaseModel

# Through the module, not imported names, so a test's monkeypatch of the
# core helpers reaches this tool too.
from . import server as core

RebuildStatus = Literal["error", "exited", "account_mismatch"]
REBUILD_STATUSES: tuple[str, ...] = ("error", "exited", "account_mismatch")


class RebuildFilter(BaseModel):
    """Which panes a filtered rebuild takes."""

    status: RebuildStatus | list[RebuildStatus]
    #: The workspace whose panes are filtered. Defaults to the caller's own;
    #: a caller with no pane must name one.
    workspace_path: str = ""


def _refusal(code: str, error: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "error": error, "error_code": code, **extra}


def _audit(pane_id: str, vendor: str, who: str, row: dict[str, Any], force: bool) -> None:
    """Record the rebuild in the pane's Navide Guard audit trail. A forced one
    says so: it may have cut off a turn or a prompt nobody answered."""
    from agent_team_backend.guard import runtime as guard_runtime

    what = "rebuilt" if row.get("rebuilt") else f"rebuild refused ({row.get('reason') or 'unknown'})"
    try:
        guard_runtime.store().audit_add({
            "ts": time.time(), "pane_id": pane_id, "vendor": vendor,
            "source": "agent", "tool": "rebuild_pane",
            "excerpt": f"pane {what} by agent {who} via MCP{' with force' if force else ''}"[:500],
            "level": "normal", "action": "allow", "rule_ids": [], "tainted": False,
        })
    except Exception:  # noqa: BLE001 — the rebuild itself already happened
        core._log.warning("cli_rebuild_pane: audit write failed", exc_info=True)


def _row(raw: dict[str, Any]) -> dict[str, Any]:
    """The window's camelCase row as the tool's snake_case answer."""
    row: dict[str, Any] = {
        "pane_id": str(raw.get("paneId") or ""),
        "ok": bool(raw.get("ok")),
        "rebuilt": bool(raw.get("rebuilt")),
        "new_pane_id": str(raw.get("newPaneId") or "") or None,
        "resumed_session_id": str(raw.get("resumedSessionId") or "") or None,
        "reason": str(raw.get("reason") or "") or None,
    }
    if raw.get("status"):
        row["status"] = str(raw["status"])
    if raw.get("mode"):
        # A pane on the wrong account: "copied" continued in place on a new
        # session, "original-account" reopened on the account it started on.
        row["mode"] = str(raw["mode"])
    return row


async def rebuild_in_window(
    workspace_path: str, *, caller: Any, route_pane_id: str, args: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Ask the window holding `workspace_path` to run ui.pane.rebuild. Returns
    (rows, failure): `failure` is the window's own error when it did not answer.
    Shared with the post-switch readiness check (pane_readiness.py)."""
    reply = await core._ui_request(
        workspace_path, "invoke", caller=caller, route_pane_id=route_pane_id,
        action="ui.pane.rebuild", args=args,
    )
    if not reply.get("ok"):
        return [], _refusal(
            str(reply.get("error_code") or "ui_action_failed"),
            str(reply.get("error") or "the window owning this pane did not answer"),
        )
    payload = reply.get("result") or {}
    return [_row(r) for r in payload.get("results") or [] if isinstance(r, dict)], None


@core.server.tool()
async def cli_rebuild_pane(
    ctx: Context,
    target: core.PaneAddress = "",
    pane_id: str = "",
    pane_ids: list[str] | None = None,
    filter: RebuildFilter | None = None,  # noqa: A002 — the tool's own word for it
    force: bool = False,
) -> dict[str, Any]:
    """Rebuild CLI panes: end each pane's CLI and resume its conversation in a
    new one — the pane toolbar's "Rebuild", aimed at the panes you name rather
    than the focused one. Nothing takes focus.

    Use it on a pane that is stuck: its CLI exited, crashed into an error, or
    runs on another account than the one it should. cli_open_agent answers
    "already-open" and cli_reclaim_agent "ended" for such a pane; this is
    the tool that brings it back.

    Name the panes one of three ways:
      - `target` (cli_send addressing) or `pane_id`: one pane.
      - `pane_ids`: several exact panes.
      - `filter` {status, workspace_path?}: every pane in a workspace (your own
        by default) whose status is "error", "exited" or "account_mismatch"
        (or a list of them). With `pane_ids` too, only those panes are judged.

    A pane that is mid-turn, starting, or awaiting an answer to a prompt is
    refused (reason "pane-busy" / "pane-awaiting"): its work would be cut off.
    `force: true` rebuilds it anyway — the turn or the prompt is lost — and the
    Guard audit trail records that you forced it. A pane still starting is
    never rebuilt over, forced or not. Your own pane, panes on another device
    and restore placeholders (use cli_open_agent) are refused.

    A pane on the wrong account is not rebuilt: it is settled on the CLI's own
    account prompt and answers `mode` — "copied" (continued in place on a new
    session, same pane id) or "original-account" (reopened on the account it
    started on, new pane id).

    A pane that shares its running CLI with another pane is not rebuilt (reason
    "shared-terminal"): that would end the other's CLI. Close one of the two first.

    A rebuild gives the pane a new id; `new_pane_id` is it. Its name and
    address stay. `resumed_session_id` is the conversation it resumed.

    Returns, for one pane, {ok, target, pane_id, rebuilt, new_pane_id,
    resumed_session_id, reason}; for `pane_ids` or `filter`, {ok, rebuilt
    (count), results: [{pane_id, ok, rebuilt, new_pane_id, resumed_session_id,
    reason}]} with each pane answered on its own — a batch can half succeed.
    """
    from agent_team_backend import agent_messaging, message_routing

    try:
        caller = core._resolve_caller(ctx)
    except core.CallerUnknown as err:
        return {"ok": False, "error": str(err)}
    me = caller.pane_id if caller.kind == "pane" else ""
    who = core._caller_label(caller)
    ids = [i.strip() for i in pane_ids or [] if i and i.strip()]

    if filter is None and not ids:
        result, failure = core._resolve_pane_target(caller, me, target, pane_id)
        if failure is not None:
            if not (pane_id or "").strip() and message_routing.route(me, target).remote is not None:
                return _refusal(
                    "rebuild-local-only",
                    f'cannot rebuild "{target}": it names a pane on another device, and '
                    f"only panes on this machine can be rebuilt from here.",
                )
            return failure
        pane = result.pane
        if pane.pane_id == me:
            return _refusal(
                "self-rebuild",
                "that is your own pane — rebuilding it would end the CLI making this call.",
                target=pane.qualified_name,
            )
        rows, failure = await rebuild_in_window(
            pane.workspace_path, caller=caller, route_pane_id=pane.pane_id,
            args={"paneIds": [pane.pane_id], "force": force},
        )
        if failure is not None:
            return {**failure, "target": pane.qualified_name}
        row = next((r for r in rows if r["pane_id"] == pane.pane_id), None) or _row(
            {"paneId": pane.pane_id, "reason": "no-answer"})
        await core.run_in_db_thread(_audit, pane.pane_id, pane.agent_key or "", who, row, force)
        return {"target": pane.qualified_name, **row}

    statuses: list[str] = []
    if filter is not None:
        statuses = [filter.status] if isinstance(filter.status, str) else list(filter.status)
    results: list[dict[str, Any]] = []
    # workspace -> pane ids asked there (empty list: the filter picks them).
    asks: dict[str, list[str]] = {}
    vendors: dict[str, str] = {}
    for ident in ids:
        found = agent_messaging.resolve_pane_id(me, ident)
        if found.pane is None:
            results.append(_row({"paneId": ident, "reason": found.code or "unknown-pane-id"}))
        elif found.pane.pane_id == me:
            results.append(_row({"paneId": ident, "reason": "self"}))
        else:
            asks.setdefault(found.pane.workspace_path, []).append(found.pane.pane_id)
            vendors[found.pane.pane_id] = found.pane.agent_key or ""
    if filter is not None and not ids:
        ws = (filter.workspace_path or "").strip() or core._caller_workspace(caller)
        if not ws:
            return _refusal(
                "workspace-required",
                "filter.workspace_path is required: a caller with no pane has no workspace of its own",
            )
        asks[ws] = []
    for ws, ws_ids in asks.items():
        args: dict[str, Any] = {"force": force, "excludePaneIds": [me] if me else []}
        if ws_ids:
            args["paneIds"] = ws_ids
        if statuses:
            args["filter"] = {"status": statuses, "workspacePath": ws}
        rows, failure = await rebuild_in_window(
            ws, caller=caller, route_pane_id=ws_ids[0] if ws_ids else "", args=args,
        )
        if failure is not None:
            results.extend(_row({"paneId": i, "reason": failure["error_code"]}) for i in ws_ids)
            if not ws_ids:
                return failure
            continue
        results.extend(rows)
    for row in results:
        if row["rebuilt"] or row["reason"] not in ("unknown-pane-id", "self", None):
            await core.run_in_db_thread(
                _audit, row["pane_id"], vendors.get(row["pane_id"], ""), who, row, force)
    rebuilt = sum(1 for r in results if r["rebuilt"])
    return {"ok": all(r["ok"] for r in results), "rebuilt": rebuilt, "results": results}
