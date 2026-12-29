"""The ``ship_log_*`` MCP tools of the core Shipped Log feature."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

from mcp.server.fastmcp import Context
from mcp.types import ToolAnnotations

from agent_team_backend.mcp_server.toolkit import caller_workspace, resolve_caller
from agent_team_backend.shipped_log import report as ship_report
from agent_team_backend.shipped_log.ledger import LedgerError, ledger

PLUGIN_ID = "navide.shipped-log"


def _pane_label(caller: Any) -> str:
    from agent_team_backend import agent_messaging

    pane_id = getattr(caller, "pane_id", "") or ""
    pane = agent_messaging.current(pane_id) if pane_id else None
    return str(getattr(pane, "name", "") or pane_id)


def _language() -> str:
    from agent_team_backend import app, prompt_skills

    try:
        return prompt_skills.language(app.ui_settings_store.get())
    except Exception:  # noqa: BLE001 - the default language still reads
        return prompt_skills.DEFAULT_LANGUAGE


async def ship_log_record(
    summary: str,
    source_kind: str,
    ctx: Context,
    ref: str = "",
    at: str = "",
    sensitive: bool | None = None,
    workspace_path: str = "",
) -> dict[str, Any]:
    """Record one change that just went live in production, for the Shipped Log.

    Call it after a deploy, a migration or a production setting change has
    actually taken effect — not when it was merged or started.

    summary: one plain-language line saying what changed for the user, e.g.
    "Sender address moved to the new domain". Never a value: no keys,
    passwords, tokens, connection strings or setting values. An entry that
    looks like it carries a secret is refused, not masked.
    source_kind: commit | config | migration | other. config is for a
    production setting outside git; it is sensitive unless you say otherwise.
    ref: optional pointer — the commit hash for a commit (one entry per hash),
    for config the setting's key from ship_log_config_register, a migration
    name, a ticket id. One token, never a value.
    at: optional ISO 8601 time it went live; default now.
    sensitive: pushed to a chat as its time and setting name only, never
    its summary or ref.

    The ledger lives in the workspace's local .agent-team/navide.db, which
    never leaves the machine. workspace_path defaults to your own pane's
    workspace. Returns {ok, recorded, duplicate, at, source_kind, sensitive}
    or {ok: false, error}.
    """
    caller = resolve_caller(ctx)
    workspace_path = await caller_workspace(caller, workspace_path)
    try:
        when = int(ship_report.parse_moment(at).timestamp()) if (at or "").strip() else None
    except ship_report.WindowError as err:
        return {"ok": False, "error": str(err)}
    try:
        result = await asyncio.to_thread(
            ledger.record, workspace_path, summary=summary, source_kind=source_kind, ref=ref,
            at=when, sensitive=sensitive, pane=_pane_label(caller),
        )
    except LedgerError as err:
        return {"ok": False, "error": str(err)}
    if result.get("disabled"):
        return {"ok": False, "error": f"the ship log ledger is disabled in this workspace: {result['disabled']}"}
    if source_kind == "config" and ref.strip():
        known = await asyncio.to_thread(ledger.configs, workspace_path)
        if ref.strip() not in {c["key"] for c in known["configs"]}:
            result["warning"] = (f"{ref.strip()!r} is not a registered production setting; "
                                 "ship_log_config_register adds it by name and location")
    return result


def _public(item: dict[str, Any]) -> dict[str, Any]:
    out = dict(item)
    if out.get("sensitive"):
        out.pop("ref", None)
    return out


async def ship_log_report(
    since: str,
    ctx: Context,
    until: str = "",
    format: str = "text",  # noqa: A002 - the tool's documented parameter name
    branch: str = "",
    workspace_path: str = "",
) -> dict[str, Any]:
    """What went live in this workspace in a time window, as one list.

    Merges the Shipped Log ledger (ship_log_record entries) with the deploy
    branch's first-parent commits and the tags created in the window. Each
    item names its basis: agent (recorded), branch (a commit on the deploy
    branch — merged there, which is not proof it was deployed), tag, or hook
    (a deploy command a CLI hook saw run, not yet confirmed — record it with
    ship_log_record once it is live); a commit from several sources is one
    item, deduplicated by hash.

    since: 今天/today, 昨天/yesterday, 7d, 12h, or an ISO 8601 date/time.
    until: optional ISO 8601 end; default now.
    format: text (one line per item) or json (the items).
    branch: the deploy branch; default main, else master.

    A sensitive item keeps its summary here but never its ref. Returns
    {ok, since, until, branch, count, pending_detections, text | items,
    warnings}.
    """
    if format not in ship_report.FORMATS:
        return {"ok": False, "error": f"format must be one of {', '.join(ship_report.FORMATS)}"}
    caller = resolve_caller(ctx)
    workspace_path = await caller_workspace(caller, workspace_path)
    try:
        start, end = ship_report.parse_window(since, until)
    except ship_report.WindowError as err:
        return {"ok": False, "error": str(err)}
    built = await ship_report.build_report(workspace_path, start, end, branch=branch)
    head = {k: built[k] for k in ("since", "until", "branch", "count", "omitted", "pending_detections", "warnings")}
    if format == "json":
        return {"ok": True, **head, "items": [_public(i) for i in built["items"]]}
    return {"ok": True, **head, "text": ship_report.render_text(built, _language(), for_chat=False)}


async def ship_log_config_register(
    key: str,
    ctx: Context,
    location: str = "",
    label: str = "",
    environment: str = "",
    note: str = "",
    remove: bool = False,
    workspace_path: str = "",
) -> dict[str, Any]:
    """Register one production setting by its name and where it lives — never its value.

    The register answers "which production settings does this project have,
    and where would I change them" without holding a single value. Register a
    setting when you create or first touch it, then record each change with
    ship_log_record(source_kind="config", ref=<key>).

    key: one token naming the setting, e.g. mail.sender or stripe.webhook.
    location: where it lives — a console page, a parameter-store path, an env
    file on a host ("SSM /app/prod/mail_from", "ECS task def api-prod, env").
    label: what it is in words; default the key. environment: default
    production. note: optional.
    remove: unregister the key (its history stays).

    A field that looks like a value — KEY=value, a URL with a login, a token,
    key or password — is refused, not masked. Kept in the workspace's local
    .agent-team/navide.db only. Returns {ok, key, created | updated | removed}
    or {ok: false, error}.
    """
    caller = resolve_caller(ctx)
    workspace_path = await caller_workspace(caller, workspace_path)
    try:
        return await asyncio.to_thread(
            ledger.register_config, workspace_path, key=key, label=label, location=location,
            environment=environment, note=note, remove=remove,
        )
    except LedgerError as err:
        return {"ok": False, "error": str(err)}


async def ship_log_config_list(ctx: Context, include_removed: bool = False, workspace_path: str = "") -> dict[str, Any]:
    """The production settings registered in this workspace: key, label, where it lives, environment.

    Names and places only — the register never holds a value. Returns
    {ok, configs: [{key, label, location, environment, note, updated_at,
    removed_at}]}.
    """
    caller = resolve_caller(ctx)
    workspace_path = await caller_workspace(caller, workspace_path)
    answer = await asyncio.to_thread(ledger.configs, workspace_path, include_removed=include_removed)
    if answer.get("disabled"):
        return {"ok": False, "error": f"the ship log ledger is disabled in this workspace: {answer['disabled']}"}
    return answer


async def ship_log_detection(
    detection_id: int,
    action: str,
    ctx: Context,
    summary: str = "",
    user_instruction: str = "",
    workspace_path: str = "",
) -> dict[str, Any]:
    """Confirm or ignore a deploy command a CLI hook detected, as the Shipped Log panel does.

    The chat list of the log numbers the detected commands awaiting
    confirmation, oldest first; the user replies e.g. 「記 1：修好登入」 or
    「忽略 2」. ship_log_report(format="json") lists the same commands in the
    same order as its kind "detected" items, each with its detection_id.

    action: confirm (records summary in the Shipped Log at the command's
    time, as the panel's Confirm does) or dismiss (as its Ignore does).
    summary: required for confirm — the user's one plain-language line
    saying what shipped, never a value.
    user_instruction: the user's own words asking for this (their reply);
    with them it is done at once, otherwise the user is asked to confirm.
    A command already confirmed or ignored is left as it is and says so.

    Returns the change gate's answer: {ok, status, ...} once done,
    {ok: true, status: "pending_confirmation", request_id} while the user
    is asked, or {ok: false, error, error_code}.
    """
    from agent_team_backend.mcp_server.gated_admin_tools import _bad, _caller, _gated
    from agent_team_backend.shipped_log import ui_api
    from agent_team_backend.shipped_log.ledger import secret_findings

    caller, refused = _caller(ctx)
    if refused:
        return refused
    if action not in ("confirm", "dismiss"):
        return _bad("action must be confirm or dismiss")
    summary = " ".join((summary or "").split())
    if action == "confirm" and not summary:
        return _bad("confirm needs summary: the user's one line saying what shipped")
    if action == "confirm" and secret_findings(summary):
        return _bad("refused: summary looks like it carries a secret; record what changed, never the value")
    workspace_path = await caller_workspace(caller, workspace_path)
    found = await asyncio.to_thread(ledger.detections, workspace_path, 0)
    detection = next((d for d in found["detections"] if d["id"] == detection_id), None)
    if detection is None:
        return _bad(f"no detected command {detection_id} in this workspace", "not_found")
    if detection["status"] != "pending":
        return _bad(f"detected command {detection_id} was already {detection['status']}; nothing was changed",
                    "already_handled")
    # The card shows in the window too: masked whatever Guard's switch says.
    detail = {"command": ship_report.chat_text(detection["excerpt"], always=True),
              "shipped_line": summary if action == "confirm" else "",
              "detected_at": ship_report._time(detection["at"])}

    async def apply_one() -> dict[str, Any]:
        # The panel's own requests, recorded by "Navide" as the panel does;
        # the gate's audit names the agent that asked.
        if action == "confirm":
            at = datetime.fromtimestamp(detection["at"]).astimezone().isoformat()
            out = await ui_api.handle("ship_log.record", {"workspace": workspace_path, "summary": summary,
                                                          "source_kind": "other", "at": at,
                                                          "detection_id": detection_id})
        else:
            out = await ui_api.handle("ship_log.detection", {"workspace": workspace_path, "id": detection_id,
                                                             "status": "dismissed"})
        return {"ok": bool(out.get("ok")), **({"error": out["error"]} if out.get("error") else {})}

    return await _gated(caller, f"ship_log.detection_{action}",
                        f"{'Confirm' if action == 'confirm' else 'Ignore'} detected deploy command {detection_id}",
                        {"id": str(detection_id), "label_key": "detected_deploy", "workspace": workspace_path,
                         "detail": detail},
                        workspace_path, user_instruction, apply_one)


SHIP_LOG_TOOLS = (ship_log_record, ship_log_report, ship_log_config_register, ship_log_config_list,
                  ship_log_detection)


def install(server: Any) -> None:
    """Add the ship log tools to the core MCP server (builtin_features.install_mcp_tools)."""
    from agent_team_backend.mcp_server.server import hide_tools_while_plugin_disabled

    for tool, read_only in ((ship_log_record, False), (ship_log_report, True),
                            (ship_log_config_register, False), (ship_log_config_list, True),
                            (ship_log_detection, False)):
        server.tool(annotations=ToolAnnotations(
            readOnlyHint=read_only, destructiveHint=False, idempotentHint=True, openWorldHint=False,
        ))(tool)
    hide_tools_while_plugin_disabled(PLUGIN_ID, [tool.__name__ for tool in SHIP_LOG_TOOLS])
