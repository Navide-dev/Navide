"""Tools for what the user manages in Navide's window and app (0.2.57):
Navide app updates, the order of a workspace's tabs, a pane's minimize,
collapse and mute, the recent workspaces list, and moving a tab group into
its own window.

Every change goes through the change gate (change_gate.run), as in
gated_admin_tools. Once the gate has decided, the window does it through a
ui action that calls the same function its own button or menu calls
(``_ui_request(ws, "invoke", action="ui.…")``; those actions are refused on
ui_invoke, see _DEDICATED_CLOSE_ACTIONS); the updater is asked through main
(channels/app_update.py) and the recent list through the ws handlers' own
function.

Registered on the core server by the import at the end of server.py, after
plugin_admin_tools, so the tools/list order before them stays unchanged.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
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


log = logging.getLogger(__name__)

#: How long after an approved install the restart starts: the agent's answer
#: and the chat's summary (change_gate.SUMMARY_SETTLE_S) go out first.
INSTALL_DELAY_S = 5.0
_install_task: asyncio.Task[None] | None = None


# ── Navide app updates ──────────────────────────────────────────────────────


async def _updater(action: str, patch: dict[str, Any] | None = None) -> dict[str, Any]:
    """Main's answer to an updater request, or an error in Navide's words."""
    from agent_team_backend.channels import app_update

    out = await app_update.request_updater(action, patch)
    if out.get("error") == "no-host":
        return _bad("Navide Host is not connected", "HOST_UNAVAILABLE")
    if out.get("ok") is not True:
        code = str(out.get("error_code") or "ACTION_FAILED")
        return _bad(f"Navide could not {'change the update settings' if patch else action + ' the update'}", code)
    return out


def _version(state: dict[str, Any]) -> str:
    return str(state.get("availableVersion") or "")


@core.server.tool()
async def settings_app_update_status(ctx: Context) -> dict:
    """Read how Navide app updates stand, as Settings → Updates shows them:
    the state (status, currentVersion, availableVersion, percent while
    downloading) and the update settings. Changes nothing.
    Returns {ok, state, settings} or {ok: false, error, error_code}.
    """
    _who, failure = _caller(ctx)
    if failure:
        return failure
    state = await _updater("state")
    if not state.get("ok"):
        return state
    settings = await _updater("settings")
    if not settings.get("ok"):
        return settings
    return {"ok": True, "state": state["state"], "settings": settings["settings"]}


@core.server.tool()
async def settings_app_update_check(ctx: Context) -> dict:
    """Manage Navide app updates: check for a new Navide version now, as
    Settings → Updates' "Check for Updates" does. Downloads and installs
    nothing. Returns {ok, state} or {ok: false, error, error_code}.
    """
    _who, failure = _caller(ctx)
    if failure:
        return failure
    out = await _updater("check")
    return {"ok": True, "state": out["state"]} if out.get("ok") else out


@core.server.tool()
async def settings_app_update_download(ctx: Context, user_instruction: str = "") -> dict:
    """Manage Navide app updates: download the new Navide version that a
    check found, as Settings → Updates' "Download" does. Installing it is
    settings_app_update_install. The download goes on after the answer;
    follow it with settings_app_update_status.
    Returns {ok, status: "executed", started, state} or {ok: false, error,
    error_code} (NOT_AVAILABLE when no new version is waiting).

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    caller, failure = _caller(ctx)
    if failure:
        return failure
    state = await _updater("state")
    if not state.get("ok"):
        return state
    if state["state"].get("status") not in ("available", "error") or not _version(state["state"]):
        return _bad("no new Navide version is waiting to download; check first", "NOT_AVAILABLE")
    version = _version(state["state"])

    async def apply_one() -> dict[str, Any]:
        return await _updater("download")

    return await _gated(caller, "app_update.download", f"Download Navide v{version}",
                        {"id": "app_update", "label": f"Navide v{version}",
                         "detail": {"current_version": state["state"].get("currentVersion") or ""}},
                        "", user_instruction, apply_one)


async def _install_later() -> None:
    """Restart to install once the answer and the summary are out."""
    from agent_team_backend import change_gate
    from agent_team_backend.channels import app_update

    await asyncio.sleep(INSTALL_DELAY_S)
    await change_gate.flush_all_summaries()
    out = await app_update.request_install()
    if not out.get("ok"):
        log.warning("app update: the approved install did not start: %s", out.get("error") or out.get("state"))


@core.server.tool()
async def settings_app_update_install(ctx: Context, user_instruction: str = "") -> dict:
    """Manage Navide app updates: install the downloaded Navide version, as
    Settings → Updates' "Restart to Install" does. Navide restarts to install
    it, so every pane is interrupted, yours too: this answer and the user's
    summary are sent first, and the restart starts a few seconds later.
    Refused with NOT_READY when nothing is downloaded.
    Returns {ok, status: "executed", version, restart_in_s} or {ok: false,
    error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    caller, failure = _caller(ctx)
    if failure:
        return failure
    state = await _updater("state")
    if not state.get("ok"):
        return state
    if state["state"].get("status") != "downloaded":
        return _bad("no Navide update is downloaded; download it first", "NOT_READY")
    version = _version(state["state"])

    async def apply_one() -> dict[str, Any]:
        global _install_task
        now = await _updater("state")
        if not now.get("ok"):
            return now
        if now["state"].get("status") != "downloaded":
            return _bad("the downloaded Navide update is no longer ready to install", "NOT_READY")
        if _install_task is None or _install_task.done():
            _install_task = asyncio.get_running_loop().create_task(_install_later())
        return {"ok": True, "version": version, "restart_in_s": INSTALL_DELAY_S}

    return await _gated(caller, "app_update.install", f"Restart Navide to install v{version}",
                        {"id": "app_update", "label": f"Navide v{version}",
                         "detail": {"current_version": state["state"].get("currentVersion") or ""}},
                        "", user_instruction, apply_one)


#: The update settings an agent may change, and the type each takes.
_UPDATE_SETTINGS = {
    "autoCheck": bool, "autoDownload": bool, "autoInstallOnQuit": bool, "notifyOnCheckFailure": bool,
    "retryDownload": bool, "channel": str, "checkFailureThreshold": int, "downloadRetryCount": int,
    "installTimeoutSeconds": int,
}


@core.server.tool()
async def settings_app_update_set(settings: dict[str, Any], ctx: Context, user_instruction: str = "") -> dict:
    """Manage Navide app updates: change the update settings, as Settings →
    Updates does. settings: the keys to change, any of autoCheck,
    autoDownload, autoInstallOnQuit, notifyOnCheckFailure, retryDownload
    (true/false), channel ("stable" or "beta"), checkFailureThreshold
    (1-10), downloadRetryCount (0-5), installTimeoutSeconds (5-120).
    Returns {ok, status: "executed", before, settings} or {ok: false, error,
    error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    caller, failure = _caller(ctx)
    if failure:
        return failure
    if not isinstance(settings, dict) or not settings:
        return _bad("settings must name at least one update setting")
    for key, value in settings.items():
        kind = _UPDATE_SETTINGS.get(key)
        if kind is None:
            return _bad(f"{key} is not a Navide update setting")
        if type(value) is not kind or (key == "channel" and value not in ("stable", "beta")):
            return _bad(f"{key} has the wrong value")
    current = await _updater("settings")
    if not current.get("ok"):
        return current
    before = current["settings"]
    changed = {k: v for k, v in settings.items() if before.get(k) != v}
    to_beta = changed.get("channel") == "beta"

    async def apply_one() -> dict[str, Any]:
        return await _updater("setSettings", dict(settings))

    return await _gated(caller, "app_update.channel_beta" if to_beta else "app_update.settings",
                        "Change the Navide update settings",
                        {"id": "app_update", "label": "app_update_settings",
                         "detail": {"update_settings": changed or dict(settings),
                                    **({"beta_warning": True} if to_beta else {})}},
                        "", user_instruction, apply_one)


# ── the window: tabs, panes, recent workspaces ──────────────────────────────


async def _window(workspace: str, action: str, args: dict[str, Any], caller: Any = None,
                  what: str = "") -> dict[str, Any]:
    """Run one ui action in the window that has ``workspace`` open."""
    reply = await core._ui_request(workspace, "invoke", caller=caller, action=action, args=args)
    if not reply.get("ok"):
        return _bad(f"Navide's window could not {what}: "
                    + str(reply.get("error") or "the window did not answer"),
                    str(reply.get("error_code") or "ui_action_failed"))
    result = reply.get("result")
    return {"ok": True, **(result if isinstance(result, dict) else {})}


def _workspace(caller: Any, workspace: str) -> str:
    return (workspace or "").strip() or core._caller_workspace(caller)


async def _tabs(workspace: str) -> tuple[list[dict[str, str]], dict[str, Any] | None]:
    out = await _window(workspace, "ui.tab.list", {}, what="list its tabs")
    if not out.get("ok"):
        return [], out
    tabs = [{"id": str(t["id"]), "name": str(t.get("name") or t["id"]),
             "reorderable": t.get("reorderable") is not False, "detachable": t.get("detachable") is not False}
            for t in out.get("tabs") or [] if isinstance(t, dict) and t.get("id")]
    return tabs, None


@core.server.tool()
async def workspace_reorder_tabs(order: list[str], ctx: Context, workspace: str = "",
                                 user_instruction: str = "") -> dict:
    """Put a workspace's tabs (tab groups) in a new order, as dragging them
    in the tab bar does. order: the id of every tab that can be moved, in
    the new order; workspace: the workspace's absolute path,
    default your own. Returns {ok, status: "executed", before, after} (tab
    ids) or {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    caller, failure = _caller(ctx)
    if failure:
        return failure
    ws = _workspace(caller, workspace)
    if not ws:
        return _bad("name the workspace: an external caller has none of its own")
    if not isinstance(order, list) or not all(isinstance(t, str) for t in order):
        return _bad("order must be a list of tab ids")
    tabs, failure = await _tabs(ws)
    if failure:
        return failure
    tabs = [t for t in tabs if t["reorderable"]]
    names = {t["id"]: t["name"] for t in tabs}
    if sorted(order) != sorted(names):
        return _bad("order must name every tab of the workspace that can be moved exactly once: "
                    + ", ".join(names))

    async def apply_one() -> dict[str, Any]:
        return await _window(ws, "ui.tab.reorder", {"order": list(order)}, what="reorder its tabs")

    return await _gated(caller, "tab.reorder", f"Reorder the tabs of {ws}",
                        {"id": ws, "label": Path(ws).name or ws,
                         "detail": {"workspace": ws, "old_order": [t["name"] for t in tabs],
                                    "new_order": [names[t] for t in order]}},
                        ws, user_instruction, apply_one)


@core.server.tool()
async def window_detach_group(group: str, ctx: Context, workspace: str = "", user_instruction: str = "") -> dict:
    """Move a tab group of a workspace into its own Navide window, as its
    "Open in Its Own Window" does. group: the tab's id or its name; workspace: the workspace's absolute path,
    default your own. Returns {ok, status: "executed", groupId} or {ok:
    false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    caller, failure = _caller(ctx)
    if failure:
        return failure
    ws = _workspace(caller, workspace)
    if not ws:
        return _bad("name the workspace: an external caller has none of its own")
    tabs, failure = await _tabs(ws)
    if failure:
        return failure
    wanted = (group or "").strip()
    found = [t for t in tabs if t["id"] == wanted] or [t for t in tabs if t["name"] == wanted]
    if len(found) != 1:
        return _bad(f'no single tab "{wanted}" in {ws}', "NOT_FOUND")
    tab = found[0]
    if not tab["detachable"]:
        return _bad(f'the tab "{tab["name"]}" cannot be opened in its own window')

    async def apply_one() -> dict[str, Any]:
        return await _window(ws, "ui.tab.detach", {"groupId": tab["id"]}, what="move the tab to its own window")

    return await _gated(caller, "window.detach_group", f"Move the tab {tab['name']} of {ws} into its own window",
                        {"id": tab["id"], "label": tab["name"], "detail": {"workspace": ws}},
                        ws, user_instruction, apply_one)


async def _pane_switch(ctx: Context, target: str, pane_id: str, on: Any, field: str, action: str,
                       kinds: tuple[str, str], what: str, user_instruction: str) -> dict[str, Any]:
    caller, failure = _caller(ctx)
    if failure:
        return failure
    if not isinstance(on, bool):
        return _bad(f"{field} must be true or false")
    me = caller.pane_id if caller.kind == "pane" else ""
    result, failure = core._resolve_pane_target(caller, me, target, pane_id)
    if failure is not None:
        return failure
    pane = result.pane

    async def apply_one() -> dict[str, Any]:
        out = await _window(pane.workspace_path, action, {"paneId": pane.pane_id, field: on},
                            core._pane_caller(pane.pane_id), what)
        return {**out, "pane_id": pane.pane_id, "target": pane.qualified_name} if out.get("ok") else out

    kind = kinds[0] if on else kinds[1]
    return await _gated(caller, kind, f"{what.capitalize()}: {pane.qualified_name}",
                        {"id": pane.pane_id, "label": pane.name, "detail": {"workspace": pane.workspace_path}},
                        pane.workspace_path, user_instruction, apply_one)


_PANE_ADDRESS = """`target` uses the same addressing as cli_send (a bare name in your
    workspace, `<folder>/<pane>`), and `pane_id` names one exact pane instead."""


@core.server.tool()
async def cli_minimize_pane(target: core.PaneAddress, minimized: bool, ctx: Context, pane_id: str = "",
                            user_instruction: str = "") -> dict:
    """Minimize a CLI pane to the sidebar (minimized=true) or bring it back
    (false), as its "Minimize to Sidebar" and the sidebar's restore do. The
    pane keeps running. `target` uses the same addressing as cli_send (a
    bare name in your workspace, `<folder>/<pane>`), and `pane_id` names one
    exact pane instead. Returns {ok, status: "executed", pane_id, target,
    before, after} or {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    return await _pane_switch(ctx, target, pane_id, minimized, "minimized", "ui.pane.minimize",
                              ("pane.minimize", "pane.restore"), "minimize or restore the pane", user_instruction)


@core.server.tool()
async def cli_collapse_pane(target: core.PaneAddress, collapsed: bool, ctx: Context, pane_id: str = "",
                            user_instruction: str = "") -> dict:
    """Collapse a CLI pane (collapsed=true) or expand it (false), as its
    collapse toggle does. The pane keeps running. `target` uses the same
    addressing as cli_send (a bare name in your workspace,
    `<folder>/<pane>`), and `pane_id` names one exact pane instead. Returns
    {ok, status: "executed", pane_id, target, before, after} or {ok: false,
    error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    return await _pane_switch(ctx, target, pane_id, collapsed, "collapsed", "ui.pane.collapse",
                              ("pane.collapse", "pane.expand"), "collapse or expand the pane", user_instruction)


@core.server.tool()
async def cli_mute_pane(target: core.PaneAddress, muted: bool, ctx: Context, pane_id: str = "",
                        user_instruction: str = "") -> dict:
    """Mute a CLI pane's notifications (muted=true) or unmute them (false),
    as its "Mute Notifications" does. `target` uses the same addressing as
    cli_send (a bare name in your workspace, `<folder>/<pane>`), and
    `pane_id` names one exact pane instead. Returns {ok, status: "executed",
    pane_id, target, before, after} or {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    return await _pane_switch(ctx, target, pane_id, muted, "muted", "ui.pane.mute",
                              ("pane.mute", "pane.unmute"), "mute or unmute the pane", user_instruction)


async def _recent(path: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """(the recent workspace entry for ``path``, None) or (None, error)."""
    import os

    from agent_team_backend import app

    if not isinstance(path, str) or not path.strip():
        return None, _bad("path must be a workspace's absolute path")
    norm = os.path.abspath(os.path.expanduser(path.strip()))
    entry = next((e for e in app.recent_workspaces_store.list() if e.get("path") == norm), None)
    if entry is None:
        return None, _bad(f"{norm} is not in the recent workspaces list", "NOT_FOUND")
    return entry, None


def _recent_card(entry: dict[str, Any], **detail: Any) -> dict[str, Any]:
    path = str(entry["path"])
    return {"id": path, "label": str(entry.get("name") or path), "detail": {"location": path, **detail}}


async def _recent_change(op: str, path: str) -> dict[str, Any]:
    from agent_team_backend import ws_handlers

    recent = await ws_handlers.change_recent_workspace(op, path)
    return {"ok": True, "path": path, "recent": [e.get("path") for e in recent]}


@core.server.tool()
async def workspace_recent_pin(path: str, pinned: bool, ctx: Context, user_instruction: str = "") -> dict:
    """Pin a workspace in Navide's recent workspaces list (pinned=true) or
    unpin it (false), as the list's Pin and Unpin do. path: the workspace's
    absolute path, as it is in the list. Returns {ok, status: "executed",
    path, recent} or {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    caller, failure = _caller(ctx)
    if failure:
        return failure
    if not isinstance(pinned, bool):
        return _bad("pinned must be true or false")
    entry, failure = await _recent(path)
    if failure:
        return failure
    op = "pin" if pinned else "unpin"

    async def apply_one() -> dict[str, Any]:
        return await _recent_change(op, str(entry["path"]))

    return await _gated(caller, f"workspace.{op}", f"{op.capitalize()} {entry['path']} in the recent workspaces",
                        _recent_card(entry), "", user_instruction, apply_one)


@core.server.tool()
async def workspace_recent_remove(path: str, ctx: Context, user_instruction: str = "") -> dict:
    """Remove a workspace from Navide's recent workspaces list, as the
    list's remove does. It only drops the entry: the folder and its files
    are not touched. path: the workspace's absolute path, as it is in the
    list. Counts toward the gate's limit on deletions.
    Returns {ok, status: "executed", path, recent} or {ok: false, error,
    error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    caller, failure = _caller(ctx)
    if failure:
        return failure
    entry, failure = await _recent(path)
    if failure:
        return failure

    async def apply_one() -> dict[str, Any]:
        return await _recent_change("remove", str(entry["path"]))

    return await _gated(caller, "workspace.remove", f"Remove {entry['path']} from the recent workspaces",
                        _recent_card(entry, recent_note=True), "", user_instruction, apply_one)
