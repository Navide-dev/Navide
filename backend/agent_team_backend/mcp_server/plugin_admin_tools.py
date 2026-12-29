"""Tools for what the user manages about Navide plugins in the window
(0.2.57): resume all, a plugin's switches, restart, plugin packs, developer
folders and Testplace.

Every change goes through the change gate (change_gate.run), as in
gated_admin_tools: with a ``user_instruction`` receipt for an instruction the
user gave this pane it runs at once; without one the user is asked first in
Navide. Once the gate has decided, the Host is asked to do it
(plugins.agent_action.request, pluginAgentAdminAction.ts) and calls the same
function the window's own button does. A Testplace code the agent passes is
never echoed, stored on a card or written to the audit, and no test code is
ever returned.

Registered on the core server by the import at the end of server.py, after
gated_system_tools, so the tools/list order before them stays unchanged.
"""

from __future__ import annotations

import re
import secrets
from typing import Any

from mcp.server.fastmcp import Context

from . import server as core


# gated_admin_tools imports server, which imports this module: its helpers
# are looked up when called, so either module may be imported first.


def _bad(*args: Any, **kwargs: Any) -> Any:
    from .gated_admin_tools import _bad as bad
    return bad(*args, **kwargs)


def _caller(*args: Any, **kwargs: Any) -> Any:
    from .gated_admin_tools import _caller as caller
    return caller(*args, **kwargs)


def _gated(*args: Any, **kwargs: Any) -> Any:
    from .gated_admin_tools import _gated as gated
    return gated(*args, **kwargs)


_TESTPLACE_CODE = re.compile(r"\btp[ic]_[A-Za-z0-9_-]+")
#: A test build's version, as the Registry lists it (a path segment in its promote URL).
_VERSION = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+-]{0,127}")
_TESTPLACE_ERROR = re.compile(r"TESTPLACE_ERROR \[([A-Z0-9_]+)\]")


async def _host(caller: Any, action: str, plugin_id: str, args: dict[str, Any], what: str) -> dict[str, Any]:
    """Ask the Host to do one admin action; its result, or an error in
    Navide's own words (a Host error may quote the Registry or a package)."""
    from agent_team_backend import app
    from agent_team_backend.ipc import make_event
    from agent_team_backend.pending_registry import TIMEOUT
    from agent_team_backend.plugins import agent_tools_contract as contract

    request_id = f"pa:{secrets.token_hex(16)}"
    future = core._agent_action_pending.register(request_id)
    try:
        sent = await app.unicast_host(make_event(contract.PLUGIN_AGENT_ACTION_REQUEST_EVENT, {
            "request_id": request_id, "action": action, "plugin_id": plugin_id,
            "requester": core._approval_requester(caller), "args": args,
        }))
        if not sent:
            return _bad("Navide Host is not connected", "HOST_UNAVAILABLE")
        result = await core._agent_action_pending.wait(request_id, future, timeout=core._AGENT_ACTION_TIMEOUT_S)
    finally:
        core._agent_action_pending.discard(request_id)
    if result is TIMEOUT:
        return _bad("Navide Host did not answer", "HOST_UNAVAILABLE")
    if result.get("ok") is True and result.get("admin") is True and isinstance(result.get("result"), dict):
        # `id` names the gate's item in an apply answer: the Host's goes by `resultId`.
        answer = dict(result["result"])
        if "id" in answer:
            answer["resultId"] = answer.pop("id")
        return {"ok": True, **answer}
    code = result.get("error_code")
    code = code if code in contract.PLUGIN_AGENT_ACTION_ERROR_CODES else "ACTION_FAILED"
    found = _TESTPLACE_ERROR.search(str(result.get("error") or ""))
    return _bad(f"Navide could not {what}" + (f" ({found.group(1)})" if found else ""), code)


def _plugin_id(value: Any) -> str | None:
    if not isinstance(value, str) or "." not in value:
        return None
    return core._package_id(*value.split(".", 1))


async def _installed(ctx: Context, plugin_id: Any) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """(the installed item, None) as plugins_list_installed lists it, or (None, error)."""
    checked = _plugin_id(plugin_id)
    if checked is None:
        return None, _bad("plugin_id must be a Navide plugin id <namespace>.<name>")
    _who, out = await core._marketplace_query(ctx, {"kind": "installed"})
    if out.get("ok") is not True:
        return None, out
    items = out.get("items") if isinstance(out.get("items"), list) else []
    item = next((i for i in items if isinstance(i, dict) and i.get("id") == checked), None)
    if item is None:
        return None, _bad(f"{checked} is not an installed Navide plugin", "NOT_INSTALLED")
    label, qualifier = await _shown(_who, item, items)
    return {**item, "card_label": label, "card_qualifier": qualifier}, None


async def _shown(caller: Any, item: dict[str, Any], items: list[Any]) -> tuple[str, str]:
    """(label, qualifier) for an installed plugin on a card, as
    core._plugin_shown words it: its manifest name and version, and
    "publisher · namespace" when another installed plugin goes by the same
    name (the same short id, or the same name once folded)."""
    from agent_team_backend.change_gate_text import clean

    plugin_id = str(item["id"])
    namespace, _, short = plugin_id.partition(".")
    name = (clean(item["name"]) if isinstance(item.get("name"), str) else "") or short
    folded = core._fold_name(name)
    qualifier = ""
    if any(isinstance(i, dict) and i.get("id") != plugin_id
           and (str(i.get("id") or "").partition(".")[2] == short or core._fold_name(i.get("name")) == folded)
           for i in items):
        publisher = ""
        try:  # the publisher's name is the Registry's; without it the namespace alone
            answer = await core.request_host_marketplace_query({"kind": "detail", "id": plugin_id}, caller=caller)
            result = answer.get("result") if isinstance(answer, dict) else None
            listing = result.get("item") if isinstance(result, dict) else None
            raw = listing.get("publisher") if isinstance(listing, dict) else None
            publisher = clean(raw.get("name")) if isinstance(raw, dict) and isinstance(raw.get("name"), str) else ""
        except Exception:  # noqa: BLE001 — a card without the publisher still tells them apart
            pass
        qualifier = f"{publisher} · {namespace}" if publisher else namespace
    version = clean(item.get("version") or "") if isinstance(item.get("version"), str) else ""
    return (f"{name} {version}" if version else name), qualifier


async def _shown_id(ctx: Context, plugin_id: str) -> tuple[str, str]:
    """(label, qualifier) for a plugin that may not be installed: as
    _shown words it when it is, else its id."""
    item, failure = await _installed(ctx, plugin_id)
    return (plugin_id, "") if failure else (item["card_label"], item["card_qualifier"])


def _card(item: dict[str, Any], **detail: Any) -> dict[str, Any]:
    """A plugin as a card names it: its name and version, what tells it
    apart from a same-named one, and its source."""
    told = {"qualifier": item["card_qualifier"]} if item.get("card_qualifier") else {}
    return {"id": str(item["id"]), "label": item["card_label"],
            "detail": {**told, "plugin_source": item.get("source") or "", **detail}}


def _switch(item: dict[str, Any], kind: str, summary: str, action: str, args: dict[str, Any], what: str,
            caller: Any, user_instruction: str, ask_why: str = "", **detail: Any) -> Any:
    async def apply_one() -> dict[str, Any]:
        out = await _host(caller, action, str(item["id"]), args, what)
        if out.get("ok"):
            out = {**out, "pluginId": item["id"], "after": args}
        return out

    return _gated(caller, kind, summary, _card(item, **detail), "", user_instruction, apply_one, ask_why)


# ── all third-party plugins ─────────────────────────────────────────────────


@core.server.tool()
async def plugins_enable_all(ctx: Context, include_user_stopped: bool = False, user_instruction: str = "") -> dict:
    """Resume the third-party Navide plugins after plugins_disable_all or
    a Stop all, as Settings' "Resume all" does: the switches go back to how
    they were before the stop, and the plugins that stop disabled are
    enabled again. By default only the ones the user did not stop
    themselves come back; include_user_stopped=true resumes those too. Nothing happens when nothing is stopped.
    Returns {ok, status: "executed", resumed: [plugin ids], failed: [plugin
    ids]} or {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    caller, failure = _caller(ctx)
    if failure:
        return failure
    if not isinstance(include_user_stopped, bool):
        return _bad("include_user_stopped must be true or false")
    stop = await _host(caller, "globalStopState", "", {}, "read which Navide plugins are stopped")
    if not stop.get("ok"):
        return stop
    rows = [r for r in stop.get("stopped") or [] if isinstance(r, dict) and isinstance(r.get("id"), str)]
    detail: dict[str, Any] = {"resume": [r["id"] for r in rows if r.get("byUser") is not True], "resume_note": True}
    if include_user_stopped:
        detail["also_resume"] = [r["id"] for r in rows if r.get("byUser") is True]

    async def apply_one() -> dict[str, Any]:
        return await _host(caller, "resumeAll", "", {"includeUserStopped": include_user_stopped},
                           "resume the third-party Navide plugins")

    return await _gated(caller, "plugin.resume_all",
                        "Resume all third-party Navide plugins" + (", the user's stops too" if include_user_stopped
                                                                   else ""),
                        {"id": "resume_all", "label": "resume_all", "detail": detail}, "",
                        user_instruction, apply_one)


# ── one plugin's switches ───────────────────────────────────────────────────


@core.server.tool()
async def plugins_set_network_strict(plugin_id: str, strict: bool, ctx: Context,
                                     user_instruction: str = "") -> dict:
    """Turn a Navide plugin's "Only allow declared network hosts" on or
    off, as its row on the Guard page (Settings → Security) does.
    plugin_id: <namespace>.<name> (plugins_list_installed). Turning it off
    lets the plugin connect to any website; the card says so. The switch is
    kept either way, but it limits the plugin only while Guard's master
    switch is on: with Guard off the answer says so (guard_master: false).
    Returns {ok, status: "executed", pluginId, before, networkStrict,
    guard_master} or {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a
    valid one it runs at once; without one the user is asked to confirm in
    Navide and the answer is {ok: true, status: "pending_confirmation",
    request_id}: follow it with change_request_status. Turning it off is
    refused for an instruction from a chat (Telegram, Discord, Slack), as
    switching Guard off is; its card is shown in Navide's window only.
    """
    caller, failure = _caller(ctx)
    if failure:
        return failure
    if not isinstance(strict, bool):
        return _bad("strict must be true or false")
    item, failure = await _installed(ctx, plugin_id)
    if failure:
        return failure
    # Turning it off: the card says what follows.
    kind, extra = ("plugin.network_on", {}) if strict else ("plugin.network_off", {"network_warning": True})
    answer = await _switch(item, kind, f"Turn {'on' if strict else 'off'} declared network hosts only for {item['id']}",
                           "networkStrict", {"strict": strict}, "change the network rule", caller, user_instruction,
                           **extra)
    if answer.get("status") == "executed":
        from ..db_executor import run_in_db_thread
        from ..guard import runtime

        answer["guard_master"] = await run_in_db_thread(lambda: runtime.store().master_enabled())
        if not answer["guard_master"]:
            answer["note"] = ("Guard's master switch is off, so no plugin's network limit applies until the user "
                              "turns it on again on the Guard page.")
    return answer


@core.server.tool()
async def plugins_set_prerelease(plugin_id: str, enabled: bool, ctx: Context, user_instruction: str = "") -> dict:
    """Turn a Navide plugin's "Get pre-releases" on or off, as its row in
    Settings does. It only changes which versions are offered; nothing is
    installed. plugin_id: <namespace>.<name> (plugins_list_installed).
    Returns {ok, status: "executed", pluginId, before, enabled} or {ok:
    false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    caller, failure = _caller(ctx)
    if failure:
        return failure
    if not isinstance(enabled, bool):
        return _bad("enabled must be true or false")
    item, failure = await _installed(ctx, plugin_id)
    if failure:
        return failure
    return await _switch(item, "plugin.prerelease", f"Turn {'on' if enabled else 'off'} pre-releases for {item['id']}",
                         "prerelease", {"enabled": enabled}, "change Get pre-releases", caller, user_instruction,
                         turn=enabled)


@core.server.tool()
async def plugins_set_notify_agents(plugin_id: str, allowed: bool, ctx: Context, user_instruction: str = "") -> dict:
    """Turn a Navide plugin's "Notify agent panes" on or off, as its row
    in Settings does; only for a plugin that declares agentNotify. On, it may
    notify the agent panes of its project; the card says so. Both directions
    follow user_instruction as below. plugin_id: <namespace>.<name>
    (plugins_list_installed). Returns {ok, status: "executed", pluginId,
    before, notifyAgents} or {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    caller, failure = _caller(ctx)
    if failure:
        return failure
    if not isinstance(allowed, bool):
        return _bad("allowed must be true or false")
    item, failure = await _installed(ctx, plugin_id)
    if failure:
        return failure
    # Turning it on: the card says what follows.
    kind, extra = ("plugin.notify_agents_on", {"notify_warning": True}) if allowed else ("plugin.notify_agents_off", {})
    return await _switch(item, kind, f"Turn {'on' if allowed else 'off'} agent notifications for {item['id']}",
                         "notifyAgents", {"allowed": allowed}, "change Notify agent panes", caller,
                         user_instruction, **extra)


@core.server.tool()
async def plugins_restart(plugin_id: str, ctx: Context, user_instruction: str = "") -> dict:
    """Restart a Navide plugin, as Settings' "Restart Navide Plugin"
    does: an update waiting for a restart switches in. plugin_id:
    <namespace>.<name> (plugins_list_installed). Returns {ok, status:
    "executed", pluginId, packageVersion} or {ok: false, error,
    error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    caller, failure = _caller(ctx)
    if failure:
        return failure
    item, failure = await _installed(ctx, plugin_id)
    if failure:
        return failure
    return await _switch(item, "plugin.restart", f"Restart {item['id']}", "restart", {},
                         "restart the Navide plugin", caller, user_instruction)


# ── plugin packs ────────────────────────────────────────────────────────────


async def _packs(caller: Any) -> dict[str, Any]:
    out = await _host(caller, "packList", "", {}, "list the Navide plugin packs")
    if not out.get("ok"):
        return out
    # A pack's display name is the publisher's text: not passed on.
    packs = [{"id": p.get("id"), "version": p.get("version"), "members": p.get("members") or [],
              "installedByPack": p.get("installedByPack") or []}
             for p in out.get("packs") or [] if isinstance(p, dict)]
    return {"ok": True, "packs": packs}


@core.server.tool()
async def plugins_pack_list(ctx: Context) -> dict:
    """List the installed Navide plugin packs, as Settings shows them.
    Read-only. `installedByPack` names the members only this pack installed:
    the ones plugins_pack_remove may uninstall with it.

    Returns {ok, packs: [{id, version, members, installedByPack}]} or {ok:
    false, error, error_code}.
    """
    caller, failure = _caller(ctx)
    if failure:
        return failure
    return await _packs(caller)


@core.server.tool()
async def plugins_pack_remove(pack_id: str, ctx: Context, members: list[str] | None = None,
                              user_instruction: str = "") -> dict:
    """Uninstall a Navide plugin pack, as Settings does. pack_id:
    <namespace>.<name> (plugins_pack_list). The pack's plugins stay installed
    unless named in `members`, which may only name its installedByPack.
    Returns {ok, status: "executed", removed} or {ok: false, error,
    error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    caller, failure = _caller(ctx)
    if failure:
        return failure
    listed = await _packs(caller)
    if not listed.get("ok"):
        return listed
    pack = next((p for p in listed["packs"] if p["id"] == pack_id), None)
    if pack is None:
        return _bad(f"{pack_id} is not an installed Navide plugin pack", "NOT_INSTALLED")
    chosen = list(dict.fromkeys(members or []))
    if any(member not in pack["installedByPack"] for member in chosen):
        return _bad("members may only name the pack's installedByPack")
    detail = {"publisher": str(pack_id).split(".", 1)[0], "version": pack["version"] or "",
              "uninstall_members": chosen, "keep_members": [m for m in pack["members"] if m not in chosen]}

    async def apply_one() -> dict[str, Any]:
        return await _host(caller, "packRemove", pack["id"], {"members": chosen}, "uninstall the Navide plugin pack")

    return await _gated(caller, "plugin_pack.remove", f"Uninstall the pack {pack['id']}",
                        {"id": pack["id"], "label": pack["id"], "detail": detail,
                         # Members go for good, as with plugins_request_remove.
                         "kept": not chosen}, "", user_instruction, apply_one)


# ── developer folders ───────────────────────────────────────────────────────


async def _developer(ctx: Context, plugin_id: Any) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    item, failure = await _installed(ctx, plugin_id)
    if failure:
        return None, failure
    if item.get("source") != "developer-unpacked":
        return None, _bad(f"{item['id']} is not loaded from a developer folder", "NOT_DEVELOPER_PLUGIN")
    return item, None


@core.server.tool()
async def plugins_dev_reload(plugin_id: str, ctx: Context, user_instruction: str = "") -> dict:
    """Reload a Navide plugin loaded from a developer folder, as
    Developer Mode's Reload does. When its permissions or backend changed,
    the card lists what the reload gives it, and approving it is the user's
    consent, as the window's consent dialog is. Nothing is unloaded before
    that; a folder that changes again before the approval is not reloaded
    (ACTION_FAILED). plugin_id: <namespace>.<name>. Returns {ok, status:
    "executed", reloaded: true} or {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    A folder another program added, which Navide has not trusted yet, is
    asked on the card even with one.
    """
    from agent_team_backend import guard_off

    caller, failure = _caller(ctx)
    if failure:
        return failure
    item, failure = await _developer(ctx, plugin_id)
    if failure:
        return failure
    preview = await _host(caller, "devReloadPreview", str(item["id"]), {}, "read the developer folder")
    if not preview.get("ok"):
        return preview
    folder = str(preview.get("folder") or "")
    shown: dict[str, Any] = {"folder": folder, "reload_note": True}
    untrusted = preview.get("trusted") is False
    if preview.get("changed") is True:
        shown = {"capabilities": preview.get("capabilities") or [], "risk": preview.get("risk"),
                 "new_permissions": True, "folder": folder,
                 **({"untrusted": True} if untrusted else {})}
    elif untrusted and await guard_off.is_off():
        shown["untrusted"] = True  # no card says it, so the notice does
    return await _switch(item, "plugin_dev.reload", f"Reload the developer folder of {item['id']}", "devReload",
                         {"expectedDigest": preview.get("permissionsDigest"), "expectedFolder": folder},
                         "reload the developer Navide plugin", caller, user_instruction,
                         "Navide has not trusted this folder yet, so it is asked on the card even with an instruction"
                         if untrusted else "", **shown)


@core.server.tool()
async def plugins_dev_remove(plugin_id: str, ctx: Context, user_instruction: str = "") -> dict:
    """Remove a developer folder from Navide, as Developer Mode's Remove
    does: the plugin is unloaded and forgotten; the folder and its files stay
    on disk. plugin_id: <namespace>.<name>. Returns {ok, status: "executed"}
    or {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    caller, failure = _caller(ctx)
    if failure:
        return failure
    item, failure = await _developer(ctx, plugin_id)
    if failure:
        return failure
    return await _switch(item, "plugin_dev.remove", f"Remove the developer folder of {item['id']}", "devRemove", {},
                         "remove the developer folder", caller, user_instruction, folder_note=True)


# ── Testplace ───────────────────────────────────────────────────────────────


@core.server.tool()
async def marketplace_testplace_join(code: str, ctx: Context, user_instruction: str = "") -> dict:
    """Join a Navide plugin's test with an invite (tpi_…) or a public
    test code (tpc_…) the user gave you, as the Testplace page's Join does.
    The code is never shown on the confirmation card, echoed back or
    recorded. Returns {ok, status: "executed", resultId} (the plugin whose
    test was joined) or {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    caller, failure = _caller(ctx)
    if failure:
        return failure
    token = _TESTPLACE_CODE.search(code).group(0) if isinstance(code, str) and _TESTPLACE_CODE.search(code) else None
    if token is None:
        return _bad("not a Testplace invite or test code", "BAD_CODE")

    async def apply_one() -> dict[str, Any]:
        return await _host(caller, "testplaceJoin", "", {"code": token}, "join the test")

    return await _gated(caller, "testplace.join", "Join a test with a code the user gave",
                        {"id": "testplace-join", "label": "code"}, "", user_instruction, apply_one)


@core.server.tool()
async def marketplace_testplace_leave(plugin_id: str, ctx: Context, user_instruction: str = "") -> dict:
    """Leave a Navide plugin's test, as the Testplace page's Leave Test
    does: the installed build stays, but no new test builds arrive.
    plugin_id: <namespace>.<name>. Returns {ok, status: "executed"} or {ok:
    false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    caller, failure = _caller(ctx)
    if failure:
        return failure
    checked = _plugin_id(plugin_id)
    if checked is None:
        return _bad("plugin_id must be a Navide plugin id <namespace>.<name>")

    async def apply_one() -> dict[str, Any]:
        return await _host(caller, "testplaceLeave", checked, {}, "leave the test")

    label, qualifier = await _shown_id(ctx, checked)
    told = {"qualifier": qualifier} if qualifier else {}
    return await _gated(caller, "testplace.leave", f"Leave the test of {checked}",
                        {"id": checked, "label": label, "detail": {**told, "leave_note": True}},
                        "", user_instruction, apply_one)


@core.server.tool()
async def marketplace_testplace_manage(plugin_id: str, action: str, ctx: Context, code_id: str = "",
                                       version: str = "", user_instruction: str = "") -> dict:
    """Manage the tests of one of the user's own Navide plugins, as the
    developer page's Testplace manager does. plugin_id: <namespace>.<name>.
    action: "versions" (its test builds) and "codes" (its public test codes:
    id, state, max_testers, testers, created_at; never a code itself) are
    read-only; "code-revoke" (code_id) revokes a code: no one new can join
    with it; "promote" (version, from "versions") sends that test build to
    Navide Marketplace review: once approved, anyone can install it from the
    Marketplace. Creating a code is the user's own press in Navide and is
    refused here.
    Returns {ok, ...} for a read, {ok, status: "executed", resultId, state} for a
    revoke (`resultId`: the code's id), {ok, status: "executed", version,
    promotion_status} for a promote, or {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    caller, failure = _caller(ctx)
    if failure:
        return failure
    checked = _plugin_id(plugin_id)
    if checked is None:
        return _bad("plugin_id must be a Navide plugin id <namespace>.<name>")
    if action in ("versions", "codes"):
        return await _host(caller, "testplaceManage", checked, {"op": action}, f"read the {action}")
    if action == "promote":
        return await _promote(caller, ctx, checked, version, user_instruction)
    if action == "code-create":
        return _bad("a test code is created on the Testplace manager in Navide, where it is shown to the user once",
                    "USER_ONLY")
    if action != "code-revoke":
        return _bad('action must be "versions", "codes", "code-revoke" or "promote"')
    if not isinstance(code_id, str) or not code_id.strip().isdigit():
        return _bad("code_id is the id of a code (action: codes)")

    async def apply_one() -> dict[str, Any]:
        return await _host(caller, "testplaceManage", checked, {"op": "code-revoke", "codeId": code_id.strip()},
                           "revoke the test code")

    label, qualifier = await _shown_id(ctx, checked)
    told = {"qualifier": qualifier} if qualifier else {}
    return await _gated(caller, "testplace.code_revoke", f"Revoke test code #{code_id.strip()} of {checked}",
                        {"id": f"{checked}#{code_id.strip()}", "label": label,
                         "detail": {**told, "code_id": code_id.strip(), "revoke_note": True}},
                        "", user_instruction, apply_one)


async def _promote(caller: Any, ctx: Context, plugin_id: str, version: Any, user_instruction: str) -> dict:
    checked = version.strip() if isinstance(version, str) else ""
    if not _VERSION.fullmatch(checked):
        return _bad("version is one of the plugin's test builds (action: versions)")

    async def apply_one() -> dict[str, Any]:
        return await _host(caller, "testplaceManage", plugin_id, {"op": "promote", "version": checked},
                           "send the test build to review")

    label, qualifier = await _shown_id(ctx, plugin_id)
    told = {"qualifier": qualifier} if qualifier else {}
    return await _gated(caller, "testplace.promote", f"Send {plugin_id} {checked} to Marketplace review",
                        {"id": f"{plugin_id}@{checked}", "label": label,
                         "detail": {**told, "version": checked, "promote_note": True}},
                        "", user_instruction, apply_one)
