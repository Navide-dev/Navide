"""cli_set_cli: switch a running pane to another CLI in place (0.2.55).
Registered on the core server from its own module, after cli_rebuild_pane, so
the tools/list order before it stays unchanged."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from mcp.server.fastmcp import Context

# Through the module, not imported names, so a test's monkeypatch of the
# core helpers reaches this tool too.
from . import server as core
from .pane_rename_tool import _opened_by_chain_has

#: How long a pane that switches itself is waited for to finish the turn that
#: asked, and how often it is looked at meanwhile.
SELF_SWITCH_WAIT_S = 600.0
SELF_SWITCH_POLL_S = 2.0
#: Background self-switches, kept so they are not collected mid-way.
_PENDING: set[asyncio.Task[Any]] = set()


def _refusal(code: str, error: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "error": error, "error_code": code, **extra}


async def _idle(pane: Any) -> bool:
    reply = await core._ui_request(
        pane.workspace_path, "invoke", caller=core._Caller(kind="host"), route_pane_id=pane.pane_id,
        action="ui.pane.getStatus", args={"paneId": pane.pane_id},
    )
    status = (reply.get("result") or {}) if reply.get("ok") else {}
    # A turn that ended on a question in words is over too; a box it opened is not.
    return status.get("status") == "idle" or status.get("askedInWords") is True


async def _switch_after_turn(pane: Any, agent_key: str, account: str, handoff: str, caller: Any, who: str) -> None:
    """Wait for *pane* (the caller itself) to finish this turn, then switch it."""
    from agent_team_backend import pane_cli_switch

    deadline = time.monotonic() + SELF_SWITCH_WAIT_S
    # The turn that made the call is still running; give it a moment to end.
    await asyncio.sleep(SELF_SWITCH_POLL_S)
    while time.monotonic() < deadline:
        try:
            if await _idle(pane):
                break
        except Exception:  # noqa: BLE001 - a window between reloads; look again
            pass
        await asyncio.sleep(SELF_SWITCH_POLL_S)
    else:
        core._log.warning("cli_set_cli: %s never went idle; self-switch dropped", pane.pane_id)
        await _tell_self_switch_failed(pane, agent_key, _refusal(
            "pane-busy", f"the pane never went idle within {int(SELF_SWITCH_WAIT_S)} s; the switch was dropped"))
        return
    out = await pane_cli_switch.switch_pane_cli(
        pane, agent_key, account_id=account, caller=caller, who=who, source="agent", note=handoff,
        ask_old=False,
    )
    if not out.get("ok"):
        core._log.warning("cli_set_cli: self-switch of %s refused: %s", pane.pane_id, out.get("error_code"))
        await _tell_self_switch_failed(pane, agent_key, out)
    elif out.get("kickoff_status") == "failed":
        core._log.warning("cli_set_cli: the handoff did not go into %s after its self-switch", pane.pane_id)
        await _tell_kickoff_failed(pane, str(out.get("pane_id") or pane.pane_id), str(out.get("handoff_path") or ""))


async def _tell_kickoff_failed(pane: Any, new_pane_id: str, handoff_path: str) -> None:
    """The switch happened but the handoff never went into the new CLI: it
    is pointed at the handoff file, and the pane's chats are told."""
    from agent_team_backend import channels
    from agent_team_backend.commander_swap import _host_ctx

    text = ("You were switched to this CLI, but the handoff from the previous one did not reach you. "
            f"Read it now: {handoff_path}")
    try:
        await core.cli_send("", text, _host_ctx(), pane_id=new_pane_id)
    except Exception:  # noqa: BLE001 - the chats below are told either way
        core._log.warning("cli_set_cli: pointing %s at its handoff did not work", new_pane_id, exc_info=True)
    manager = channels.get_manager()
    if manager is not None:
        try:
            await manager.notify_cli_switch_failed(new_pane_id, "kickoff-failed", restored=False, current="",
                                                   workspace_path=pane.workspace_path, parent_pane_id=pane.spawned_by or "")
        except Exception:  # noqa: BLE001
            core._log.warning("cli_set_cli: the chat notice for %s failed", new_pane_id, exc_info=True)


async def _tell_self_switch_failed(pane: Any, agent_key: str, out: dict[str, Any]) -> None:
    """A queued self-switch that did not happen: the pane that asked is told
    (it got {queued: true} and is waiting for the switch), and so are the
    chats bound to it."""
    from agent_team_backend import channels
    from agent_team_backend.commander_swap import _host_ctx, _vendor_labels

    still = "the previous conversation was resumed" if out.get("restored") else "you are still on the same CLI"
    text = (f"Your queued switch to {agent_key} did not happen ({out.get('error_code') or 'failed'}: "
            f"{out.get('error') or 'no reason given'}); {still}.")
    if out.get("not_back"):
        old, now = (agent_key, pane.agent_key) if out["not_back"] == "asked" else (pane.agent_key, agent_key)
        text = f"{old} did not start again after a CLI switch, so this pane is on {now}. " + (
            "The handoff may be in your conversation already; it is not sent again." if out.get("handoff_unsure")
            else "The handoff follows by itself.")
    try:
        await core.cli_send("", text, _host_ctx(), pane_id=pane.pane_id)
    except Exception:  # noqa: BLE001 - the chats below are told either way
        core._log.warning("cli_set_cli: telling %s its self-switch failed did not work", pane.pane_id, exc_info=True)
    manager = channels.get_manager()
    if manager is not None and not out.get("not_back"):  # else its chats have it from the window
        try:
            current = (await asyncio.to_thread(_vendor_labels)).get(pane.agent_key, pane.agent_key)
            await manager.notify_cli_switch_failed(pane.pane_id, str(out.get("error_code") or ""),
                                                   restored=bool(out.get("restored")), current=current,
                                                   workspace_path=pane.workspace_path, parent_pane_id=pane.spawned_by or "")
        except Exception:  # noqa: BLE001
            core._log.warning("cli_set_cli: the chat notice for %s failed", pane.pane_id, exc_info=True)


@core.server.tool()
async def cli_set_cli(
    target: core.PaneAddress, agent_key: str, ctx: Context, account: str = "", pane_id: str = "",
    handoff: str = "", ask_old: bool = True,
) -> dict[str, Any]:
    """Switch a running CLI pane to another CLI in place — Claude Code to
    Codex, say — carrying its work over in a handoff.

    The pane keeps its place, name, role, chat bindings, schedules and queued
    messages; its old id keeps reaching it. The new CLI starts a NEW
    conversation on its own default model, so before the old CLI is stopped
    Navide writes a handoff from what it already keeps — the recent turns,
    the files they touched, messages not answered yet and, for a commander,
    its identity, duty, memory and open dispatches — and gives it to the new
    CLI as its first message. Credentials are masked out of it; the full
    version is in the file `handoff_path` names (0600, never in the
    workspace). If the new CLI does not start, the old one resumes its
    conversation in the same pane and the answer says `restored: true`.

    `target` uses cli_send's addressing and `pane_id` names one exact pane.
    `agent_key` is the CLI to switch to (the keys cli_open_agent takes);
    `account` optionally a CLI account id of that CLI (cli_accounts_list),
    else it runs on that CLI's default account.

    With `ask_old` (default) the old CLI is first asked to write its own
    handoff, given up to 90 s, and up to 90 s more while it is still
    answering (`pane-busy` if it has not finished then); it is not asked when its usage limit is hit,
    it is signed out or busy, and a late or empty answer leaves Navide's
    summary alone. `note` in the answer says which (written, quota, login,
    busy, timeout, no-text, unreachable, skipped). Pass `handoff` to supply
    that text yourself instead.

    You may switch yourself and panes you opened, directly or through panes
    you opened. Switching yourself cannot happen mid-call — you are mid-turn
    — so it is queued: the answer is {ok: true, queued: true} and the switch
    runs once this turn ends (up to 10 minutes). Write your handoff into
    `handoff` when you switch yourself; the summary is added to it. Other
    panes must be idle, or the answer is error_code "pane-busy" with `hold`.
    Terminal, ACP, remote and sign-in panes, restore placeholders and panes
    on another device are refused, and so is a CLI this machine does not
    have installed (error_code "cli-not-installed").

    `kickoff_status` says whether the handoff went into the new CLI: sent,
    unverified (typed, but its submit was not seen), waiting (typed once the
    CLI is ready, or once the user answers the prompt it opened on), failed
    (read it from `handoff_path`), or with-role (a pane with a role gets it
    after its role prompt). While it is waiting, switching the pane back to
    the CLI it came from resumes that conversation as it was: `resumed: true`,
    with no handoff.

    Returns {ok, target, pane_id, agent_key, handoff_path, note,
    kickoff_status?, resumed?, commander?} or {ok: false, error, error_code, restored?}.
    """
    from agent_team_backend import message_routing, pane_cli_switch

    try:
        caller = core._resolve_caller(ctx)
    except core.CallerUnknown as err:
        return {"ok": False, "error": str(err)}
    me = caller.pane_id if caller.kind == "pane" else ""
    result, failure = core._resolve_pane_target(caller, me, target, pane_id)
    if failure is not None:
        if not (pane_id or "").strip() and message_routing.route(me, target).remote is not None:
            return _refusal("set-cli-local-only",
                            f'cannot switch "{target}": only panes on this machine can be switched from here.')
        return failure
    pane = result.pane
    is_self = caller.kind == "pane" and pane.pane_id == caller.pane_id
    who = core._caller_label(caller)
    if caller.kind == "pane" and not is_self and not _opened_by_chain_has(pane.pane_id, caller.pane_id):
        await asyncio.to_thread(pane_cli_switch._audit, pane, who, agent_key, source="agent",
                                refused="set-cli-not-permitted")
        return _refusal("set-cli-not-permitted",
                        "you may switch yourself and panes you opened; ask the user or that pane's opener",
                        target=pane.qualified_name)
    refused = await pane_cli_switch.precheck(pane, agent_key, account)
    if refused is None:
        refused = await asyncio.to_thread(pane_cli_switch.closed_key, agent_key, account)
    if refused is not None:
        await asyncio.to_thread(pane_cli_switch._audit, pane, who, agent_key, source="agent",
                                refused=refused["error_code"])
        return refused
    if is_self:
        task = asyncio.create_task(_switch_after_turn(pane, agent_key, account, handoff, caller, who))
        _PENDING.add(task)
        task.add_done_callback(_PENDING.discard)
        return {"ok": True, "queued": True, "target": pane.qualified_name, "agent_key": agent_key}
    return await pane_cli_switch.switch_pane_cli(
        pane, agent_key, account_id=account, caller=caller, who=who, source="agent", note=handoff,
        ask_old=ask_old and not handoff.strip(),
    )
