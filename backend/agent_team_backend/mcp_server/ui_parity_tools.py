"""Tools for changes the user can already make in Navide's window and an agent
could not (0.2.58, plan mcp-agent_fb0090 P3): extending a share link,
revoking every share link, renaming and ranking CLI accounts, naming a
workspace, and one setting of an installed plugin.

Every one goes through the change gate (change_gate.run): with a
``user_instruction`` receipt for an instruction the user gave this pane it
runs at once; without one the user is asked first in Navide.

Registered on the core server by the import at the end of server.py, last,
so the tools/list order before them stays unchanged.
"""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import Context

from . import server as core

def _caller(ctx: Context) -> tuple[Any, dict[str, Any] | None]:
    try:
        return core._resolve_caller(ctx), None
    except core.CallerUnknown as err:
        return None, {"ok": False, "error": str(err), "error_code": "caller-unknown"}


def _actor(caller: Any) -> dict[str, Any]:
    """Who asks, as the confirmation card names them: {kind, pane_id,
    pane_name, workspace} for a pane, {kind: "external"} otherwise."""
    from .toolkit import caller_actor

    return caller_actor(caller)


async def _gated(caller: Any, kind: str, summary: str, target: dict[str, Any], workspace: str,
                 user_instruction: str, apply_one: Any) -> dict[str, Any]:
    """Run one change through the gate. ``apply_one()`` performs it and
    answers {ok, before?, after?, error?, **answer}; on execute the answer
    is its result with the gate's status."""
    from agent_team_backend import change_gate

    async def apply(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not items:
            return []
        try:
            out = await apply_one()
        except Exception as err:  # noqa: BLE001 - reported per item, like the gate expects
            out = {"ok": False, "error": str(err)}
        return [{"id": items[0]["id"], **out}]

    actor = _actor(caller)
    # An app-wide change (share links, accounts, plugin settings) reaches no
    # other workspace: it is checked as the caller's own. A caller with no
    # workspace (external) still counts as outside and is always asked.
    answer = await change_gate.run(actor, kind, summary, [target], workspace or actor.get("workspace", ""),
                                   user_instruction or "", apply)
    if answer.get("status") == "executed":
        result = dict((answer.get("results") or [{}])[0])
        result.pop("id", None)
        return {**result, "status": "executed"}
    return answer


# ── share links ─────────────────────────────────────────────────────────────


@core.server.tool()
async def share_extend(link_id: str, ctx: Context, ttl_days: int = 7, user_instruction: str = "") -> dict:
    """Extend one share link of this account, from now (requires Navide Cloud).

    ttl_days: how long the link keeps opening from now, 1 to 30 (7 is what
    Navide's own Extend button gives). Returns {ok, status: "executed",
    expiresAt?, ...} or {ok: false, error}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import share_links

    if not core._share_cloud_ready():
        return {"ok": False, "error": core._SHARE_NEEDS_CLOUD}
    caller, failure = _caller(ctx)
    if failure:
        return failure
    if isinstance(ttl_days, bool) or not isinstance(ttl_days, int) or not 1 <= ttl_days <= 30:
        return {"ok": False, "error": "ttl_days must be a whole number of days from 1 to 30", "error_code": "BAD_REQUEST"}

    async def apply_one() -> dict[str, Any]:
        async def call(client: Any) -> dict:
            return await share_links.extend(client, link_id, ttl_days * 86400)

        out = await core._share_run(call)
        return {**out, "after": {"ttl_days": ttl_days}} if out.get("ok") else out

    return await _gated(caller, "share.extend", f"Extend share link {link_id} by {ttl_days} days",
                        {"id": link_id, "label": f"share link {link_id}"}, "", user_instruction, apply_one)


@core.server.tool()
async def share_revoke_all(ctx: Context, user_instruction: str = "") -> dict:
    """Revoke every share link of this account at once (requires Navide Cloud).

    All of them stop opening and their stored copies are deleted.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import change_gate, share_links

    if not core._share_cloud_ready():
        return {"ok": False, "error": core._SHARE_NEEDS_CLOUD}
    caller, failure = _caller(ctx)
    if failure:
        return failure

    async def listing(client: Any) -> dict:
        return {"links": await share_links.list_links(client)}

    listed = await core._share_run(listing)
    if not listed.get("ok", True) or "links" not in listed:
        return listed
    # One item per link, so the gate counts each toward the instruction's
    # deletion allowance and the user can untick any of them.
    targets = [{"id": str(row.get("linkId") or row.get("link_id") or ""),
                "label": f"share link {row.get('title') or row.get('linkId') or row.get('link_id')}"}
               for row in listed["links"]]
    targets = [t for t in targets if t["id"]]
    if not targets:
        return {"ok": True, "status": "executed", "revoked": 0}

    async def apply(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        results = []
        for item in items:
            async def call(client: Any, link_id: str = item["id"]) -> dict:
                return await share_links.revoke(client, link_id)

            try:
                out = await core._share_run(call)
            except Exception as err:  # noqa: BLE001 - reported per item, like the gate expects
                out = {"ok": False, "error": str(err)}
            results.append({"id": item["id"], "ok": bool(out.get("ok", True)) and not out.get("error"),
                            **({"error": out["error"]} if out.get("error") else {})})
        return results

    actor = _actor(caller)
    answer = await change_gate.run(actor, "share.purge", f"Revoke {len(targets)} share links", targets,
                                   actor.get("workspace", ""), user_instruction or "", apply)
    if answer.get("status") == "executed":
        results = answer.get("results") or []
        return {"ok": all(r.get("ok") for r in results), "status": "executed",
                "revoked": sum(1 for r in results if r.get("ok")), "results": results}
    return answer


# ── CLI accounts ────────────────────────────────────────────────────────────


@core.server.tool()
async def cli_account_rename(agent: str, profile_id: str, name: str, ctx: Context,
                             user_instruction: str = "") -> dict:
    """Rename one CLI account (the name shown for it in Navide).

    agent: the CLI's agent key (cli_accounts_list); profile_id: the account
    id, "__default__" for the built-in Default account. An empty name clears
    the name. Returns {ok, status: "executed", name} or {ok: false, error}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import app
    from agent_team_backend.profiles_store import DEFAULT_SLOT_ID
    from agent_team_backend.ws_handlers import _broadcast_profiles_changed

    caller, failure = _caller(ctx)
    if failure:
        return failure
    if not isinstance(name, str):
        return {"ok": False, "error": "name must be a string", "error_code": "BAD_REQUEST"}
    store = app.cli_profiles_store

    def current() -> str | None:
        doc = store.list()
        if profile_id == DEFAULT_SLOT_ID:
            return str((doc.get("defaultNames") or {}).get(agent) or "")
        for p in doc.get("profiles") or []:
            if p.get("id") == profile_id and p.get("agentKey") == agent:
                return str(p.get("name") or "")
        return None

    before = current()
    if before is None:
        return {"ok": False, "error": f"{agent} has no account {profile_id}", "error_code": "NOT_FOUND"}

    async def apply_one() -> dict[str, Any]:
        try:
            if profile_id == DEFAULT_SLOT_ID:
                store.set_default_name(agent, name)
            else:
                store.rename(profile_id, name)
        except (KeyError, ValueError) as err:
            return {"ok": False, "error": str(err.args[0]) if err.args else str(err)}
        await _broadcast_profiles_changed("rename")
        return {"ok": True, "name": name, "before": {"name": before}, "after": {"name": name}}

    label = before or profile_id
    return await _gated(caller, "account.rename", f"Rename {agent} account {label} to {name!r}",
                        {"id": f"{agent}/{profile_id}", "label": f"{agent} account {label}",
                         "detail": {"new_name": name}}, "",
                        user_instruction, apply_one)


@core.server.tool()
async def cli_account_reorder(agent: str, slot_ids: list[str], ctx: Context, user_instruction: str = "") -> dict:
    """Set the order Navide tries one CLI's accounts in when it switches
    automatically (the drag order in Navide's account list).

    slot_ids: every account id to rank, first tried first, "__default__" for
    the built-in Default; [] goes back to ranking by remaining quota.
    Returns {ok, status: "executed", slotOrder} or {ok: false, error}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import app
    from agent_team_backend.ws_handlers import _broadcast_profiles_changed

    caller, failure = _caller(ctx)
    if failure:
        return failure
    if not isinstance(slot_ids, list) or not all(isinstance(i, str) for i in slot_ids):
        return {"ok": False, "error": "slot_ids must be a list of strings", "error_code": "BAD_REQUEST"}
    store = app.cli_profiles_store
    before = list((store.list().get("slotOrder") or {}).get(agent) or [])

    async def apply_one() -> dict[str, Any]:
        try:
            order = store.set_slot_order(agent, slot_ids)
        except ValueError as err:
            return {"ok": False, "error": str(err.args[0]) if err.args else str(err)}
        await _broadcast_profiles_changed("reorder")
        return {"ok": True, "slotOrder": order, "before": {"order": before}, "after": {"order": list(slot_ids)}}

    return await _gated(caller, "account.reorder", f"Reorder {agent} accounts: {', '.join(slot_ids) or 'by quota'}",
                        {"id": f"{agent}/order", "label": f"{agent} account order"}, "",
                        user_instruction, apply_one)


# ── workspace ───────────────────────────────────────────────────────────────


@core.server.tool()
async def workspace_set_display_name(display_name: str, ctx: Context, workspace_path: str = "",
                                     user_instruction: str = "") -> dict:
    """Set the name a workspace is shown under in Navide (sidebar, title bar,
    recent list). The folder is not renamed; an empty name goes back to the
    folder's name. workspace_path defaults to your pane's own workspace.
    Returns {ok, status: "executed", display_name} or {ok: false, error}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import app
    from agent_team_backend.ws_handlers import set_workspace_display_name

    caller, failure = _caller(ctx)
    if failure:
        return failure
    workspace = (workspace_path or "").strip() or core._caller_workspace(caller)
    if not workspace:
        return {"ok": False, "error": core._WORKSPACE_REQUIRED, "error_code": "BAD_REQUEST"}
    name = (display_name or "").strip()
    existing = app.project_store.peek(workspace)
    before = existing.display_name if existing is not None else ""

    async def apply_one() -> dict[str, Any]:
        if await set_workspace_display_name(workspace, name) is None:
            return {"ok": False, "error": "could not write the project document"}
        return {"ok": True, "display_name": name, "before": {"name": before}, "after": {"name": name}}

    return await _gated(caller, "workspace.rename", f"Show {workspace} as {name!r}",
                        {"id": workspace, "label": f"workspace {before or workspace}", "workspace": workspace,
                         "detail": {"new_name": name}},
                        workspace, user_instruction, apply_one)



# ── pane order ──────────────────────────────────────────────────────────────


@core.server.tool()
async def cli_reorder_pane(target: core.PaneAddress, before: str, ctx: Context, pane_id: str = "",
                           user_instruction: str = "") -> dict:
    """Move a pane to another pane's place in the pane order (the order of
    the grid and the agent list), as dragging it there in the sidebar does.

    `target` / `pane_id` name the pane to move, as in cli_place_pane;
    `before` is the pane_id of the pane whose place it takes. Both must be in
    the same workspace and tab. Only this pane moves. Local panes only.
    Returns {ok, status: "executed", pane_id, before} or {ok: false, error}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a
    valid one it runs at once; without one the user is asked to confirm in
    Navide and the answer is {ok: true, status: "pending_confirmation",
    request_id}: follow it with change_request_status.
    """
    caller, failure = _caller(ctx)
    if failure:
        return failure
    me = caller.pane_id if caller.kind == "pane" else ""
    result, refusal = core._resolve_pane_target(caller, me, target, pane_id)
    if refusal is not None:
        return refusal
    pane = result.pane
    before_id = (before or "").strip()
    current = core.agent_messaging_current(before_id) if before_id else None
    if current is None:
        return {"ok": False, "error": f"no pane {before_id!r} to move before", "error_code": "BAD_REQUEST"}
    before_id = current.pane_id

    async def apply_one() -> dict[str, Any]:
        reply = await core._ui_request(
            pane.workspace_path, "invoke", caller=core._pane_caller(pane.pane_id),
            action="ui.pane.place", args={"paneId": pane.pane_id, "before": before_id},
        )
        if not reply.get("ok"):
            return {"ok": False, "error": str(reply.get("error") or "the window owning this pane did not answer"),
                    "error_code": str(reply.get("error_code") or "ui_action_failed")}
        return {"ok": True, "pane_id": pane.pane_id, "before": before_id, "after": {"before": before_id}}

    return await _gated(caller, "pane.reorder", f"Move pane {pane.name} to the place of {current.name}",
                        {"id": pane.pane_id, "label": f"pane {pane.name}", "workspace": pane.workspace_path},
                        pane.workspace_path, user_instruction, apply_one)


# ── plugin settings ─────────────────────────────────────────────────────────


async def _host_setting(caller: Any, plugin_id: str, key: str, value: Any) -> dict[str, Any]:
    """Ask the Host to write one declared setting, as the settings form does."""
    import secrets

    from agent_team_backend import app
    from agent_team_backend.ipc import make_event
    from agent_team_backend.pending_registry import TIMEOUT
    from agent_team_backend.plugins import agent_tools_contract as contract

    request_id = f"pa:{secrets.token_hex(16)}"
    future = core._agent_action_pending.register(request_id)
    try:
        sent = await app.unicast_host(make_event(contract.PLUGIN_AGENT_ACTION_REQUEST_EVENT, {
            "request_id": request_id, "action": "setting", "plugin_id": plugin_id,
            "requester": core._approval_requester(caller), "key": key, "value": value,
        }))
        if not sent:
            return {"ok": False, "error": "Navide Host is not connected", "error_code": "HOST_UNAVAILABLE"}
        result = await core._agent_action_pending.wait(request_id, future, timeout=core._AGENT_ACTION_TIMEOUT_S)
    finally:
        core._agent_action_pending.discard(request_id)
    if result is TIMEOUT:
        return {"ok": False, "error": "Navide Host did not answer", "error_code": "HOST_UNAVAILABLE"}
    if result.get("ok") is True and result.get("setting") is True:
        return {"ok": True, "pluginId": plugin_id, "key": key, "value": value,
                "before": {"value": result.get("before")}, "after": {"value": value}}
    code = result.get("error_code")
    code = code if code in contract.PLUGIN_AGENT_ACTION_ERROR_CODES else "ACTION_FAILED"
    messages = {
        "NOT_INSTALLED": f"{plugin_id} is not installed or has no setting {key}",
        "BAD_REQUEST": f"{key} of {plugin_id} does not take that value",
    }
    return {"ok": False, "error": messages.get(code, f"Navide could not change {key} of {plugin_id}"), "error_code": code}


@core.server.tool()
async def plugins_settings_set(namespace: str, name: str, key: str, value: bool | str | int | float,
                               ctx: Context, user_instruction: str = "") -> dict:
    """Change one setting of an installed Navide plugin, as its settings form
    in Extensions does. `key` is a setting the plugin declares; the value must
    be one its declaration allows (type, options, range). A plugin's secrets
    (API keys, tokens) are not settings and cannot be read or changed here,
    and the setting's previous value is not returned.
    Returns {ok, status: "executed", pluginId, key, value} or {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    caller, failure = _caller(ctx)
    if failure:
        return failure
    plugin_id = core._package_id(namespace, name)
    if plugin_id is None:
        return {"ok": False, "error": "namespace and name must be a Navide plugin id <namespace>.<name>",
                "error_code": "BAD_REQUEST"}
    if not isinstance(key, str) or not key.strip():
        return {"ok": False, "error": "key is required", "error_code": "BAD_REQUEST"}

    async def apply_one() -> dict[str, Any]:
        return await _host_setting(caller, plugin_id, key, value)

    return await _gated(caller, "plugin.setting", f"Set {key} of {plugin_id} to {value!r}",
                        {"id": f"{plugin_id}/{key}", "label": f"{plugin_id} setting {key}",
                         "detail": {"new_value": value}}, "",
                        user_instruction, apply_one)


# ── plan pins ───────────────────────────────────────────────────────────────
# Pins live in the Plans plugin's storage on this machine, written by the
# Host; there is no plugin method behind them, so the tool is the core's. It
# is hidden with the plan tools while the Plans plugin is disabled.
from agent_team_backend.plugins.builtin.navide_plans.plan_tools import plan_set_pinned  # noqa: E402

core.server.tool()(plan_set_pinned)
core.hide_tools_while_plugin_disabled("navide.plans", ["plan_set_pinned"])
