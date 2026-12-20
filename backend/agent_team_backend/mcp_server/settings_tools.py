"""settings_* MCP tools: read Navide's settings and change them for the user.

Plan cli-settings-mcp_9b3777. Thin wrappers over settings_registry (what each
setting is, its tier) and settings_changes (applying, the audit, requests).
Reading is open to any caller. A change is made by a CLI pane, so the audit
and the main window's notice can say which pane made it.

Registered on the core server by the import at the end of server.py.
"""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import Context

from agent_team_backend import settings_changes as changes
from agent_team_backend import settings_registry as reg

from . import server as core

_PANE_CALLER_REQUIRED = {
    "ok": False,
    "error": "only a CLI pane can change settings, so the record can say which pane did it; "
             "ask the user to change it in Settings",
    "error_code": "pane-caller-required",
}
_REASON_REQUIRED = {
    "ok": False,
    "error": "reason is required: say why, in the user's words where you can (it is shown to them)",
    "error_code": "reason-required",
}


def _caller(ctx: Context) -> tuple[Any, dict[str, Any] | None]:
    try:
        return core._resolve_caller(ctx), None
    except core.CallerUnknown as err:
        return None, {"ok": False, "error": str(err), "error_code": "caller-unknown"}


def _pane_actor(ctx: Context, reason: str) -> tuple[dict[str, Any] | None, Any, dict[str, Any] | None]:
    caller, failure = _caller(ctx)
    if failure is not None:
        return None, None, failure
    if caller.kind != "pane":
        return None, caller, dict(_PANE_CALLER_REQUIRED)
    if not (reason or "").strip():
        return None, caller, dict(_REASON_REQUIRED)
    return core._caller_view(caller), caller, None


async def _view(spec: reg.Spec) -> dict[str, Any]:
    if spec.tier == "c":
        return reg.describe(spec)
    try:
        value = await reg.read(spec)
    except Exception:  # noqa: BLE001 - one unreadable store must not hide the rest
        return {**reg.describe(spec), "value_unavailable": True}
    return reg.describe(spec, value)


@core.server.tool()
async def settings_list(ctx: Context, category: str = "", tier: str = "", query: str = "") -> dict[str, Any]:
    """List the Navide settings an agent can see, with value, default and tier.

    Filters: `category` (appearance, resources, plugin-limits, scheduler,
    channels, pipelines, messages, security, permissions, trust, credentials), `tier`
    (a, b or c) and `query` (words in the key, title or description).

    Tier a settings only affect the user's own experience: settings_set
    changes them at once. Tier b ones (other panes, cost, security) need the
    user's confirmation on a confirmation card. Tier c ones (trust,
    pairing, keys, the permission bypass) are the user's alone: no value is
    shown and no tool changes them. A setting with `safer` is tiered by
    direction: a change toward the safer end (a lower cap) is
    applied at once. Returns {ok, settings: [{key, title, category, tier,
    scope, settings_path, description, type, range, unit, default, value,
    safer, agent_access}]}.
    """
    _, failure = _caller(ctx)
    if failure is not None:
        return failure
    words = (query or "").lower().split()
    found = []
    for spec in reg.specs():
        if category and spec.category != category:
            continue
        if tier and spec.tier != tier:
            continue
        text = f"{spec.key} {spec.title} {spec.description}".lower()
        if any(word not in text for word in words):
            continue
        found.append(await _view(spec))
    return {"ok": True, "settings": found}


@core.server.tool()
async def settings_get(key: str, ctx: Context) -> dict[str, Any]:
    """One setting as settings_list shows it, plus its 3 latest changes.

    Returns {ok, setting, recent_changes: [{id, ts, old, new, tier, actor,
    reason, status, reverts, reverted_by}]}; a tier c setting has no value
    and no changes. Unknown key: {ok: false, error_code: "unknown-setting"}.
    """
    from agent_team_backend.db_executor import run_in_db_thread

    _, failure = _caller(ctx)
    if failure is not None:
        return failure
    spec = reg.lookup(key)
    if spec is None:
        return {"ok": False, "error": f"no setting {key!r}; settings_list shows them", "error_code": "unknown-setting"}
    answer: dict[str, Any] = {"ok": True, "setting": await _view(spec)}
    if spec.tier != "c":
        answer["recent_changes"] = await run_in_db_thread(lambda: changes.audit().recent(spec.key, 3))
    return answer


@core.server.tool()
async def settings_set(key: str, value: int | bool | str | list[str] | None, reason: str, ctx: Context,
                       user_instruction: str = "") -> dict[str, Any]:
    """Change one setting for the user. Ask the user first, in your conversation.

    `reason` is required and is shown to the user. The value is checked
    against the setting's type and range (settings_list shows them).

    - Tier a (or a change toward the safer end): written at once; the main
      window shows the change with an undo button. Returns {ok, status:
      "applied", previous, value, change_id}; settings_reset with change_id
      undoes it.
    - Tier b: nothing changes yet. The user gets a confirmation card and
      confirms or turns it down. Returns {ok, status: "needs-user",
      approval_id, expires_at}; follow it with settings_request_status.
      Except agentTeam.loopFailoverResume and agentTeam.accounts.followSwitch:
      written at once like tier a, recorded, and the user is told.
    - Tier c: {ok: false, error_code: "settings_human_only", settings_path};
      open that page for the user with ui_invoke ui.settings.open.

    `user_instruction`: the receipt of the user's own instruction to make
    this change (see change_request_status). With a valid one a tier b
    change is written at once: {ok, status: "executed", results: [{id, ok,
    change_id}]}. Guard (guard.enabled), on or off, is switched only on this
    computer: an instruction from any chat is refused (error_code
    "not-from-a-chat"); the user's instruction typed into your pane here
    switches it at once; without one the user confirms it in Navide's window,
    never in a chat.

    Other answers: status "unchanged" (already that value), error_code
    "unknown-setting", "invalid-value" (with range), "no-main-window",
    "pane-caller-required", "reason-required".
    """
    actor, caller, failure = _pane_actor(ctx, reason)
    if failure is not None:
        return failure
    return await changes.propose(key, value, actor=actor, reason=reason.strip(),
                                 user_instruction=user_instruction, gate_actor=core._scheduler_actor(caller))


@core.server.tool()
async def settings_reset(reason: str, ctx: Context, key: str = "", change_id: str = "",
                         user_instruction: str = "") -> dict[str, Any]:
    """Put a setting back to its default (`key`), or undo one change (`change_id`).

    `reason` is required. The change back is tiered like settings_set: back
    toward a safer or tier a value it applies at once, otherwise the user
    confirms it. Answers as settings_set; undoing a change already undone
    is {ok: false, error_code: "already-reverted"}. `user_instruction` as
    in settings_set.
    """
    actor, caller, failure = _pane_actor(ctx, reason)
    if failure is not None:
        return failure
    if not key and not change_id:
        return {"ok": False, "error": "give key or change_id", "error_code": "bad-request"}
    return await changes.reset(key, change_id, actor=actor, reason=reason.strip(),
                               user_instruction=user_instruction, gate_actor=core._scheduler_actor(caller))


@core.server.tool()
async def settings_request_status(approval_id: str, ctx: Context, wait_s: float = 0) -> dict[str, Any]:
    """Where a settings change waiting for the user stands.

    `approval_id` is what settings_set or settings_reset answered with status
    "needs-user"; `wait_s` (at most 60) waits for it to settle. Returns {ok,
    approval_id, key, value, previous, reason, status, change_id, error,
    created_at, expires_at}: status is pending, completed (the user confirmed;
    change_id names the change), rejected, failed or expired. Only the pane
    that asked can read it; a backend restart forgets every request.
    """
    caller, failure = _caller(ctx)
    if failure is not None:
        return failure
    if caller.kind != "pane":
        return dict(_PANE_CALLER_REQUIRED)
    record = await changes.wait(approval_id, wait_s)
    if record is None or record["requester"].get("pane_id") != caller.pane_id:
        return {"ok": False, "error": "no request with that id is yours (a restart forgets them)",
                "error_code": "unknown-request"}
    return {"ok": True, **changes.public_request(record)}
