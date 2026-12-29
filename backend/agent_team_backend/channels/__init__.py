"""Chat-channel gateway: bridge Navide panes to Telegram/Discord/Slack/...

``start()`` / ``stop()`` run from the app lifespan; ``get_manager()`` serves the
ws handlers. ``default_seams()`` is the only place that reaches into the rest of
the backend — the manager itself is pure pipeline and tested with fakes.
"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from ..db_executor import run_in_db_thread
from ..pane_account_history import parse_event_time
from . import relay, wake
from .manager import ChannelManager, Seams

log = logging.getLogger(__name__)

# How long a window the wake just opened gets to restore the pane (its placeholder registers
# then). A window that already held the workspace restored it long ago, so it gets only a
# moment. Past either, the pane is opened onto its conversation instead of waited for.
WAKE_PANE_WAIT_S = 30.0
WAKE_HELD_GRACE_S = 3.0
WAKE_PANE_POLL_S = 0.5
# How long the pane a wake opened gets for its window to write its record. The window answers
# the open before it persists the pane, and the replaced records' children can only be handed
# to a record that exists.
WAKE_SUCCESSOR_WAIT_S = 5.0
WAKE_SUCCESSOR_POLL_S = 0.1
# How long a pane is watched for after a window did not answer its open in time.
WAKE_LATE_OPEN_WAIT_S = 300.0
_late_opens: set[asyncio.Task[None]] = set()
# A wake from a chat with no Navide window open asks the app (main, on the Host socket) to
# open one onto the workspace, and waits this long for it to connect.
WINDOW_OPEN_REQUEST = "app.window_open.request"
WINDOW_OPEN_WAIT_S = 30.0
WINDOW_OPEN_POLL_S = 0.5
# With the resume setting "ask every time", the restore scope the chat picked goes to the
# windows (main renderer, App.vue) as the answer to the question opening the workspace asks.
RESTORE_ANSWER_EVENT = "channels.restore_scope.answer"
RESTORE_SCOPES = ("single", "page", "tab", "all", "fresh")

_manager: ChannelManager | None = None
_start_task: asyncio.Task[None] | None = None
# workspace path -> the window ask in flight for it: concurrent wakes share one ask.
_window_asks: dict[str, asyncio.Task[bool]] = {}


async def open_window(workspace_path: str) -> bool:
    """Ask the app to open a Navide window onto ``workspace_path`` and wait for a window to
    connect. False when no app is connected to ask, or no window came in time. One ask per
    workspace at a time: a second wake while one waits awaits that same answer."""
    from .. import app

    if app.live_main_window_ids():
        return True
    task = _window_asks.get(workspace_path)
    if task is None:
        task = asyncio.ensure_future(_ask_for_window(workspace_path))
        _window_asks[workspace_path] = task
        task.add_done_callback(lambda _: _window_asks.pop(workspace_path, None))
    return await asyncio.shield(task)


async def _ask_for_window(workspace_path: str) -> bool:
    from .. import app
    from ..ipc import make_event

    try:
        sent = await app.unicast_host(make_event(WINDOW_OPEN_REQUEST, {"workspace_path": workspace_path}))
    except Exception as exc:  # noqa: BLE001 — answered as no window
        log.warning("channels: asking the app for a window failed: %s", exc)
        return False
    if not sent:
        return False
    loop = asyncio.get_running_loop()
    deadline = loop.time() + WINDOW_OPEN_WAIT_S
    while loop.time() < deadline:
        await asyncio.sleep(WINDOW_OPEN_POLL_S)
        if app.live_main_window_ids():
            return True
    return False


def get_manager() -> ChannelManager | None:
    return _manager


def default_seams() -> Seams:
    from .. import agent_messaging, login_panes
    from ..ipc import make_event
    from ..mcp_server import server as mcp

    async def deliver(pane_id: str, text: str, from_display: str, msg_key: str = "",
                      user_chat: dict[str, Any] | None = None) -> dict[str, Any]:
        res = agent_messaging.resolve_pane_id("", pane_id)
        if res.pane is None:
            return {"ok": False, "error": res.error or "pane is gone"}
        target = res.pane
        refused = mcp._login_pane_input_refusal(target.pane_id, target.name)
        if refused is not None:
            return refused
        if not target.realized:
            # Same as the scheduler's open_target=True: a restore placeholder
            # would otherwise park the message until someone opens it.
            opened = await mcp._open_placeholder(target)
            if opened.get("ok"):
                target = opened["pane"]
        # The user's own words (manager.counts_as_user): a receipt for the pane
        # they land in, shown in the envelope for the agent to pass back.
        receipt = ""
        if user_chat:
            from .. import user_commands

            chat_ref = {k: v for k, v in user_chat.items() if k != "text"}
            receipt = user_commands.issue(target.pane_id, str(user_chat.get("channel") or "telegram"),
                                          str(user_chat.get("text") or text), chat_ref)
            from .. import browser_return

            await browser_return.user_messaged(target.pane_id)
        # _dispatch_delivery marks the pane for Guard, linked to the msg_key it mints.
        try:
            msg_key = await mcp._dispatch_delivery(
                target, text, caller=mcp._Caller(kind="host"), me="",
                cross_workspace=res.cross_workspace, from_display=from_display, origin="channel",
                taint_detail=f"chat message from {from_display}", taint_source="remote",
                msg_key=msg_key, receipt=receipt,
            )
        except mcp.TerminalExternalRefused as refused:
            return {"ok": False, "error": str(refused)}
        return {"ok": True, "msg_key": msg_key, "pane_id": target.pane_id}

    def handed_status(msg_key: str) -> str:
        from .. import app

        return str(app.agent_message_log.by_correlation([msg_key]).get(msg_key, {}).get("status") or "")

    async def await_verdict(msg_key: str, timeout: float) -> dict[str, Any]:
        await mcp._await_delivery(msg_key, timeout)
        entry = mcp._mcp_message_status.get(msg_key)
        if entry is None:
            return {"status": "queued", "unknown": True}
        return {"status": entry["status"], "reason": entry.get("reason"), "hold": entry.get("hold")}

    async def cancel(msg_key: str) -> str:
        # The same withdrawal cli_cancel_message asks of the window owning the queue.
        from .. import app

        entry = mcp._mcp_message_status.get(msg_key)
        if entry is None:
            return "unknown"
        if entry["status"] != "queued":
            return str(entry["status"])
        await app.withdraw_message(msg_key)
        await mcp._await_delivery(msg_key, mcp._CANCEL_VERDICT_TIMEOUT_S)
        settled = mcp._mcp_message_status.get(msg_key)
        return str(settled["status"]) if settled else "unknown"

    async def resume(pane_id: str) -> dict[str, Any]:
        # What project.set_pane_stopped does when the user types into a stopped pane.
        from .. import app

        pane = agent_messaging.current(pane_id)
        if pane is None:
            return {"ok": False, "error": "pane is gone"}
        await run_in_db_thread(app.project_store.set_pane_stopped, pane.workspace_path, pane_id=pane.pane_id, stopped=False)
        await app.broadcast(make_event("pane.stopped", {
            "workspace_path": pane.workspace_path, "pane_id": pane.pane_id, "stopped": False,
        }))
        return {"ok": True}

    async def interrupt(pane_id: str) -> dict[str, Any]:
        pane = agent_messaging.current(pane_id)
        if pane is None:
            return {"ok": False, "error": "pane is gone"}
        refused = mcp._login_pane_input_refusal(pane.pane_id, pane.name)
        if refused is not None:
            return refused
        reply = await mcp._ui_request(
            pane.workspace_path, "invoke", caller=mcp._pane_caller(pane.pane_id),
            action="ui.pane.interrupt", args={"paneId": pane.pane_id},
        )
        if not reply.get("ok"):
            return {"ok": False, "error": str(reply.get("error") or "the window did not answer")}
        result = reply.get("result") or {}
        return {"ok": True, "sent": bool(result.get("sent"))}

    def pane_state(pane_id: str) -> dict[str, Any]:
        pane = agent_messaging.current(pane_id)
        if pane is None:
            return {"exists": False, "busy": False, "display_status": ""}
        return {"exists": True, "busy": bool(pane.busy),
                "display_status": getattr(pane, "display_status", "") or "",
                "agent_key": pane.agent_key or ""}

    async def awaiting_info(pane_id: str) -> dict[str, Any]:
        pane = agent_messaging.current(pane_id)
        if pane is None:
            return {}
        reply = await mcp._ui_request(
            pane.workspace_path, "invoke", caller=mcp._pane_caller(pane.pane_id),
            action="ui.pane.getStatus", args={"paneId": pane.pane_id, "withCommand": True},
        )
        result = reply.get("result") or {}
        kind = str(result.get("awaitingKind") or "")
        # Claude Code's account dialog is a menu of rows (its copy row answers it).
        if kind == "account-mismatch":
            kind = "question"
        if kind not in ("permission", "question"):
            kind = "permission" if result.get("status") == "awaiting" else ""
        options = result.get("awaitingOptions")
        return {
            "kind": kind,
            "prompt": str(result.get("awaitingPrompt") or ""),
            # Which CLI process asked: an answer is good for that one only (relay.same_run).
            "run": str(result.get("awaitingRun") or ""),
            # The prompt from its box's start, for showing (the phone); answers check "prompt".
            "display": str(result.get("awaitingPromptDisplay") or result.get("awaitingPrompt") or ""),
            # The whole permission box from its start, and whether that start was off screen.
            "command": str(result.get("awaitingCommand") or ""),
            "command_cut": bool(result.get("awaitingCommandCut")),
            "options": [str(o) for o in options] if isinstance(options, list) else [],
            # How long each option lasts, where the CLI's spec says (relay.option_scopes).
            "option_scopes": result.get("awaitingOptionScopes"),
            # A window that does not report the vendor keeps the old behaviour.
            # A switched pane on a sign-in (signInOnScreen) is answered at the computer only.
            "answerable": not result.get("signInOnScreen")
            and (not pane.agent_key or pane.agent_key in relay.ANSWERABLE_AGENTS),
            "agent": pane.agent_key or "",
            # Nothing of a sign-in is told, so the phone's raw keys are not for it either.
            **({"at_computer": True} if result.get("signInOnScreen") else {}),
        }

    async def limit_info(pane_id: str) -> dict[str, Any]:
        # The renderer's own reading (usageLimitUntil), whether Claude's limit menu ends the
        # visible screen now and whether the pane is parked on it (its quota flag up), with
        # that screen; nothing here asks a vendor for quota.
        pane = agent_messaging.current(pane_id)
        if pane is None:
            return {}
        reply = await mcp._ui_request(
            pane.workspace_path, "invoke", caller=mcp._pane_caller(pane.pane_id),
            action="ui.pane.getStatus", args={"paneId": pane.pane_id},
        )
        result = reply.get("result") or {}
        return {"until": result.get("usageLimitUntil"), "menu": result.get("limitMenu") is True,
                "menu_on_screen": result.get("limitMenuOnScreen") is True,
                "screen": str(result.get("limitScreen") or "")}

    async def limit_hold(agent_key: str) -> bool:
        # Whether an automatic quota switch is under way or can still move the CLI's panes.
        from .. import app

        return await app.quota_failover.holds_limit_notice(agent_key)

    async def cli_health(pane_id: str) -> dict[str, Any]:
        # The renderer's loginExpired reading, as cli_get_status reports it; read-only.
        pane = agent_messaging.current(pane_id)
        if pane is None:
            return {}
        reply = await mcp._ui_request(
            pane.workspace_path, "invoke", caller=mcp._pane_caller(pane.pane_id),
            action="ui.pane.getStatus", args={"paneId": pane.pane_id},
        )
        result = reply.get("result") or {}
        return {"login_expired": result.get("loginExpired") is True,
                "login_step": result.get("loginStep") is True}

    async def answer(pane_id: str, answer_payload: dict[str, Any],
                     expected: dict[str, Any] | None = None) -> dict[str, Any]:
        pane = agent_messaging.current(pane_id)
        if pane is None:
            return {"ok": False, "error": "pane is gone"}
        refused = mcp._login_pane_input_refusal(pane.pane_id, pane.name)
        if refused is not None:
            return refused
        # "permanent": the user's own answer in a private chat or on the phone presses a
        # "don't ask again" row; the window refuses one otherwise. "byUser" says it is
        # theirs: with Guard off an agent's answer carries allowPermanent too, never this.
        answer = {k: v for k, v in answer_payload.items() if k != "permanent"}
        args: dict[str, Any] = {"paneId": pane.pane_id, "answer": answer}
        if answer_payload.get("permanent"):
            args.update(allowPermanent=True, byUser=True)
        if expected is not None:
            # The window presses only while this same prompt is on screen, as for cli_answer_prompt.
            args["expected"] = expected
        reply = await mcp._ui_request(
            pane.workspace_path, "invoke", caller=mcp._pane_caller(pane.pane_id),
            action="ui.pane.sendKeys", args=args,
        )
        if not reply.get("ok"):
            return {"ok": False, "error": str(reply.get("error") or "the window did not answer")}
        result = reply.get("result") or {}
        if not result.get("ok", True) or not result.get("sent"):
            # ui.pane.sendKeys answers error_code; errorCode is read as well.
            return {"ok": False, "error": str(result.get("error") or "not sent"),
                    "error_code": str(result.get("error_code") or result.get("errorCode") or "")}
        return {"ok": True}

    def resolve_pane(pane_id: str) -> str:
        pane = agent_messaging.current(pane_id)
        return pane.pane_id if pane is not None else ""

    def pane_live(pane_id: str) -> bool:
        pane = agent_messaging.current(pane_id)
        return pane is not None and pane.realized and not pane.offline

    def pane_placeholder(pane_id: str) -> bool:
        pane = agent_messaging.current(pane_id)
        return pane is not None and not pane.realized

    def pane_workspace(pane_id: str) -> str:
        pane = agent_messaging.current(pane_id)
        return pane.workspace_path if pane is not None else ""

    def pane_cwd(pane_id: str) -> str:
        from .. import app as app_module

        terminals = app_module._TERMINALS  # never started here: no terminals means no cwd
        if terminals is None:
            return ""
        for session_id in terminals.live_session_ids_for_pane(pane_id):
            session = terminals.get(session_id)
            if session is not None and session.cwd:
                return session.cwd
        return ""

    def pane_directory() -> list[dict[str, Any]]:
        return [
            {"pane_id": p.pane_id, "name": p.name, "qualified_name": p.qualified_name,
             "spawned_by": p.spawned_by, "display_status": p.display_status}
            for p in agent_messaging.list_panes()
        ]

    def inherit_taint(child_id: str, parent_id: str) -> None:
        from ..guard import taint

        if taint.is_tainted(parent_id) and not taint.is_tainted(child_id):
            taint.safe_mark_tainted(child_id, "agent", f"spawned by tainted pane {parent_id}")

    def ui_settings() -> dict[str, Any]:
        from .. import app

        return app.ui_settings_store.get()

    def pane_agent(pane_id: str) -> str:
        pane = agent_messaging.current(pane_id)
        return pane.agent_key if pane is not None else ""

    def agent_skills(agent_key: str) -> list[str]:
        from .. import app
        from .quick_menu import agent_skills as listed

        return listed(app.skills_store, agent_key)

    # /mcp: read-only and allowlisted (mcp_menu). A CLI's own servers come from its config
    # file and are never started; Navide's are the ones it already runs.
    def agent_mcp(agent_key: str) -> list[dict[str, Any]]:
        from .. import native_mcp
        from .mcp_menu import native_rows

        return native_rows(native_mcp.scan(), agent_key)

    async def navide_mcp() -> list[dict[str, Any]]:
        from .. import app
        from .mcp_menu import navide_rows

        servers = await asyncio.to_thread(app.mcp_settings_store.list_servers)
        return await navide_rows(servers, app.mcp_manager.get)

    async def navide_mcp_tools(name: str) -> list[str] | None:
        from .. import app
        from .mcp_menu import navide_tools

        return await navide_tools(app.mcp_manager.get, name)

    async def broadcast(event_type: str, payload: dict[str, Any]) -> None:
        from .. import app
        from . import agent_requests

        # An agent waiting on a Telegram creation or a link code hears the outcome here.
        agent_requests.on_event(event_type, payload)
        await app.broadcast(make_event(event_type, payload))

    # The vault shells out to the Keychain (blocking, up to 10s): keep it off the loop.
    async def read_secret(name: str) -> str | None:
        from .. import app

        return await asyncio.to_thread(app.credential_vault.read_app_secret, name)

    async def write_secret(name: str, secret: str | None) -> None:
        from .. import app

        await asyncio.to_thread(app.credential_vault.write_app_secret, name, secret)

    def wake_target(pane_id: str) -> dict[str, str]:
        from .. import app

        pane = agent_messaging.current(pane_id)
        if pane is None:
            return {}
        project = app.project_store.peek(pane.workspace_path)
        record = next((r for r in project.panes if r.pane_id == pane.pane_id), None) if project else None
        return {"workspace_path": pane.workspace_path,
                "session_id": (getattr(record, "session_id", "") or "").strip(),
                "agent": pane.agent_key or ""}

    def pane_model(pane_id: str) -> dict[str, Any]:
        from ..mcp_server import pane_model_tool

        return pane_model_tool.pane_model_info(pane_id)

    async def set_model(pane_id: str, model: str, effort: str, who: str, *, restart: bool = True) -> dict[str, Any]:
        from ..mcp_server import pane_model_tool

        pane = agent_messaging.current(pane_id)
        if pane is None:
            return {"ok": False, "error": "pane is gone", "error_code": "pane-gone"}
        if pane.agent_key == mcp._TERMINAL_AGENT:
            return {"ok": False, "error": "a terminal pane has no model", "error_code": "not-agent-pane"}
        # No caller: a chat sender is not a pane, so the window sees a host request.
        result = await pane_model_tool.switch_pane_model(
            pane, model, effort, caller=None, who=who, source="channel", restart=restart,
        )
        # needs-restart is a question for the chat, not a refusal: nothing was switched yet.
        if not result.get("ok") and result.get("error_code") != "needs-restart":
            # A chat's refused attempt is on the record too (a switch is audited on its own).
            await run_in_db_thread(
                pane_model_tool._audit, pane, who, model, effort, "",
                source="channel", refused=str(result.get("error_code") or "failed"),
            )
        return result

    async def list_models(pane_id: str) -> dict[str, Any]:
        pane = agent_messaging.current(pane_id)
        if pane is None:
            return {"ok": False, "error_code": "pane-gone"}
        reply = await mcp._ui_request(
            pane.workspace_path, "invoke", caller=None, route_pane_id=pane.pane_id,
            action="ui.pane.listModels", args={"paneId": pane.pane_id},
        )
        payload = reply.get("result") if reply.get("ok") else None
        return payload if isinstance(payload, dict) else {"ok": False, "error_code": "no-window"}

    async def account_menu(pane_id: str, *, workspace_path: str = "", agent_key: str = "") -> dict[str, Any]:
        # The rows the window's usage badge shows for the pane's CLI (ui.accounts.channelMenu);
        # read from the window's own state, nothing asks a vendor or reads a credential.
        # With the pane named, the window also says how that pane runs (its "only this
        # pane" toggle, plan tg_6e9f17). An offline pane ("", with its workspace and CLI):
        # that CLI's rows, asked as Navide itself.
        pane = agent_messaging.current(pane_id) if pane_id else None
        if pane is None and not (workspace_path and agent_key):
            return {"status": "pane-gone"}
        from .. import quota_failover

        agent = pane.agent_key or "" if pane is not None else agent_key
        if not quota_failover.capability(agent)["supported"]:
            # A CLI that declares no account switching says so, not "only one account".
            return {"status": "unsupported", "agentKey": agent}
        if pane is None:
            reply = await mcp._ui_request(workspace_path, "invoke", caller=mcp._Caller(kind="host"),
                                          action="ui.accounts.channelMenu", args={"agentKey": agent})
        else:
            reply = await mcp._ui_request(
                pane.workspace_path, "invoke", caller=mcp._pane_caller(pane.pane_id),
                action="ui.accounts.channelMenu", args={"agentKey": agent, "paneId": pane.pane_id},
            )
        if not reply.get("ok"):
            return {"status": "no-window"}
        result = reply.get("result")
        return result if isinstance(result, dict) else {"status": "no-window"}

    def cli_labels() -> dict[str, str]:
        from ..commander_swap import _vendor_labels

        return {k: v for k, v in _vendor_labels().items() if k != mcp._TERMINAL_AGENT}

    async def switch_cli(pane_id: str, agent_key: str, who: str) -> dict[str, Any]:
        from .. import pane_cli_switch

        pane = agent_messaging.current(pane_id)
        if pane is None:
            return {"ok": False, "error": "pane is gone", "error_code": "pane-gone"}
        # No caller: a chat sender is not a pane, so the window sees a host request.
        return await pane_cli_switch.switch_pane_cli(pane, agent_key, caller=None, who=who, source="channel")

    def cancel_switch(pane_id: str, run: str) -> bool:
        from .. import pane_cli_switch

        return pane_cli_switch.cancel(pane_id, run)

    async def failover_candidates(agent_key: str) -> list[dict[str, Any]]:
        # The ranking an automatic failover uses; reads cached snapshots and the vault only.
        from .. import app

        engine = getattr(app, "quota_failover", None)
        if engine is None or not agent_key:
            return []
        return await engine.candidates(agent_key)

    async def switch_account(pane_id: str, profile_id: str, from_id: str, who: str,
                             on_settled: Any = None, *, scope: str = "all",
                             live_is_current: str = "", agent_key: str = "",
                             workspace_path: str = "") -> dict[str, Any]:
        # The shared no-confirm switch (mcp_server request_account_switch): the same as a
        # click in the window with its restart confirmed, written to account_switch_log.
        # Also put on the pane's Guard audit trail, as a chat's model switch is.
        # `scope` "pane" moves only the chat's pane onto the account (the badge's "only this
        # pane"); "follow" puts that pane back on the live login. Both audited with the scope.
        # An offline pane ("", with its CLI and workspace): every pane's account of that CLI.
        pane = agent_messaging.current(pane_id) if pane_id else None
        if pane is None and scope == "all" and agent_key and workspace_path:
            pane = SimpleNamespace(pane_id="", agent_key=agent_key, workspace_path=workspace_path)
        if pane is None:
            return {"status": "pane-gone"}
        if scope in ("pane", "follow") and pane.agent_key != "claude":
            # Only claude panes can be moved one at a time, whatever the menu offered.
            return {"status": "unsupported"}
        request = getattr(mcp, "request_account_switch", None)
        if request is None:
            return {"status": "unavailable"}

        async def audit(status: str) -> None:
            if scope == "all":
                await run_in_db_thread(_audit_account_switch, pane, who, from_id, profile_id, status)
            else:
                await run_in_db_thread(_audit_account_switch, pane, who, from_id, profile_id, status, scope=scope)

        async def done(row: dict[str, Any]) -> None:
            answer = _switch_answer(row)
            await audit(answer["status"])
            if on_settled is not None:
                await on_settled(answer)

        # A claude API key runs per pane: the chat moves only the pane it drives onto it (a
        # codex key becomes the live login, as cli_account_switch takes it).
        from .. import api_key_accounts

        key_pane = pane.agent_key == "claude" and api_key_accounts.is_api_key(
            await asyncio.to_thread(mcp._app_store_get, profile_id))
        one_pane = key_pane or scope in ("pane", "follow")
        extra: dict[str, Any] = {"follow": True} if scope == "follow" else {}
        if live_is_current:
            extra["live_is_current"] = live_is_current
        answer = _switch_answer(await request(
            # The chat platform names the source ("telegram"); `who` is "<platform>:<sender>".
            agent_key=pane.agent_key or "", profile_id=profile_id, source=who.split(":", 1)[0] or "channel", who=who,
            reason="", expected_from=from_id, on_done=done, pane_id=pane.pane_id if one_pane else "", **extra,
        ))
        if answer["status"] != "queued":
            await audit(answer["status"])
        return answer

    def windows_open() -> bool:
        from .. import app

        return bool(app.live_main_window_ids())

    async def wake(pane_id: str, workspace_path: str, session_id: str, **kw: Any) -> dict[str, Any]:
        return await wake_pane(pane_id, workspace_path, session_id, **kw)

    async def wake_fresh(pane_id: str, workspace_path: str, agent: str, name: str, **kw: Any) -> dict[str, Any]:
        return await wake_fresh_pane(pane_id, workspace_path, agent, name, **kw)

    async def turn_text(pane_id: str, since_s: float) -> str:
        from .. import app

        target = wake_target(pane_id)
        agent = pane_agent(pane_id)
        # Line readers only: a shared-db reader scanned with an empty bag would walk
        # every session in its store.
        reader = next((r for r in app._readers if r.vendor == agent and r.activity_resumes_by_line), None)
        if reader is None or not target.get("session_id"):
            return ""

        def read() -> str:
            path = app._resolve_session_log(reader, target["workspace_path"], target["session_id"], "")
            return _last_turn_text(reader, path, since_s) if path is not None else ""

        return await asyncio.to_thread(read)

    def hook_turn_msgs(pane_id: str) -> str:
        from .. import app

        return app.take_hook_turn_msgs(pane_id)

    def asked_for_handoff(pane_id: str) -> bool:
        from .. import pane_cli_switch

        return pane_cli_switch.asked_for_handoff(pane_id)

    def hook_stopped_at(pane_id: str) -> float | None:
        from .. import hook_drain

        return hook_drain.stopped_at(pane_id)

    async def pane_card(pane_id: str) -> dict[str, Any]:
        pane = agent_messaging.current(pane_id)
        if pane is None:
            return {}
        reply = await mcp._ui_request(
            pane.workspace_path, "invoke", caller=mcp._pane_caller(pane.pane_id),
            action="ui.pane.getStatus", args={"paneId": pane.pane_id},
        )
        ui = reply.get("result") if reply.get("ok") and isinstance(reply.get("result"), dict) else {}
        recorded = await asyncio.to_thread(pane_model, pane.pane_id)
        login = login_panes.is_login_pane(pane.pane_id)
        card: dict[str, Any] = {
            "agent": pane.agent_key or "",
            "agent_label": str(ui.get("agentLabel") or ""),
            "model": str(ui.get("model") or recorded.get("model") or ""),
            "effort": str(ui.get("effort") or recorded.get("effort") or ""),
            "status": str(ui.get("status") or ""),
        }
        if not login and card["status"] == "awaiting":
            card["prompt"] = str(ui.get("awaitingPromptDisplay") or ui.get("awaitingPrompt") or "")
        last = mcp._activity_summary(pane.pane_id)  # leaves a sign-in pane's text out itself
        if last is not None:
            card["last"] = last
        card.update(await asyncio.to_thread(_card_account, pane.pane_id, pane.agent_key or ""))
        return card

    async def pairing_card(info: dict[str, Any]) -> None:
        from ..mcp_server import channel_tools

        await channel_tools.file_pairing_card(info)

    async def pairing_decided(platform: str, code: str, approved: bool) -> None:
        from ..mcp_server import channel_tools

        await channel_tools.pairing_decided(platform, code, approved)

    return Seams(
        deliver=deliver, await_verdict=await_verdict, interrupt=interrupt, pane_state=pane_state,
        handed_status=handed_status,
        awaiting_info=awaiting_info, answer=answer, limit_info=limit_info, limit_hold=limit_hold, cli_health=cli_health, resolve_pane=resolve_pane, broadcast=broadcast,
        read_secret=read_secret, write_secret=write_secret, pane_workspace=pane_workspace, pane_cwd=pane_cwd,
        pane_directory=pane_directory, inherit_taint=inherit_taint,
        ui_settings=ui_settings, pane_agent=pane_agent, agent_skills=agent_skills, cancel=cancel, resume=resume,
        agent_mcp=agent_mcp, navide_mcp=navide_mcp, navide_mcp_tools=navide_mcp_tools,
        wake_target=wake_target, windows_open=windows_open, open_window=open_window, wake_paid=wake_paid,
        pane_live=pane_live, pane_placeholder=pane_placeholder, wake=wake, wake_fresh=wake_fresh,
        turn_text=turn_text,
        hook_turn_msgs=hook_turn_msgs,
        hook_stopped_at=hook_stopped_at,
        asked_for_handoff=asked_for_handoff,
        is_login_pane=login_panes.is_login_pane, pane_model=pane_model, set_model=set_model, list_models=list_models,
        account_menu=account_menu, switch_account=switch_account, pane_card=pane_card,
        failover_candidates=failover_candidates, cli_labels=cli_labels, switch_cli=switch_cli,
        cancel_switch=cancel_switch,
        pairing_card=pairing_card, pairing_decided=pairing_decided,
    )


def _card_account(pane_id: str, agent_key: str) -> dict[str, Any]:
    """{account?: {name, email?}, quota?} for /status's pane card: the account the pane
    runs on now (cli_get_status's `account`), named as the store names it, and the
    cached quota of that same login. Blocking (the store, the vault, the usage cache)."""
    from .. import app
    from ..mcp_server import pane_accounts
    from ..usage_service import service
    from .status_card import headline_window

    out: dict[str, Any] = {}
    try:
        payload = service.payload()
    except Exception:  # noqa: BLE001 - the card still answers without quota
        payload = {}
    snapshot = (payload.get("providers") or {}).get(agent_key)
    account = pane_accounts.pane_status_account(pane_id, agent_key)
    if account is not None:
        doc = app.cli_profiles_store.list()
        profile_id = str(account["profile_id"])
        if profile_id == pane_accounts.DEFAULT_ACCOUNT_ID:
            name = str((doc.get("defaultNames") or {}).get(agent_key) or "")
        else:
            row = next((p for p in doc["profiles"] if p.get("id") == profile_id), None)
            name = str((row or {}).get("name") or "")
        live = account["runs_on"] == "live"
        try:
            email = app.credential_vault.identity(agent_key, None if live else profile_id).get("email")
        except Exception:  # noqa: BLE001 - display-only
            email = None
        out["account"] = {"name": name, "email": str(email or "")}
        if not live:
            snapshot = ((payload.get("accounts") or {}).get(agent_key) or {}).get(profile_id)
    quota = headline_window(snapshot)
    if quota is not None:
        out["quota"] = quota
    return out


def _switch_answer(answer: dict[str, Any]) -> dict[str, Any]:
    """request_account_switch's answer, or its queued request's on_done row, as the
    channels read it: {status, from, to, waiting?, code?}."""
    out: dict[str, Any] = {"status": str(answer.get("status") or "no-window"),
                           "from": str(answer.get("from") or ""), "to": str(answer.get("to") or "")}
    waiting = answer.get("waiting")
    if isinstance(waiting, int) and not isinstance(waiting, bool):
        out["waiting"] = waiting
    if answer.get("code"):
        out["code"] = str(answer["code"])
    return out


def _audit_account_switch(pane: Any, who: str, from_id: str, to_id: str, status: str,
                          scope: str = "all") -> None:
    """Record a chat's account switch in the pane's Navide Guard audit trail: who pressed,
    from which account to which, for every pane or only this one, and how it ended. Ids
    only, never an email."""
    from ..guard import runtime as guard_runtime

    done = status in ("switched", "switched-signed-out", "switched-pane")
    what = f"account {from_id} -> {to_id}, scope {scope}"
    try:
        guard_runtime.store().audit_add({
            "ts": time.time(), "pane_id": pane.pane_id, "vendor": pane.agent_key or "",
            "source": "channel", "tool": "account_switch",
            "excerpt": (f"account switched by {who} via chat ({status}): {what}" if done
                        else f"account switch by {who} via chat not made ({status or 'failed'}): {what}")[:500],
            "level": "normal", "action": "allow", "rule_ids": [], "tainted": False,
        })
    except Exception:  # noqa: BLE001 — the switch itself already happened (or not)
        log.warning("channels: account switch audit write failed", exc_info=True)


def _last_turn_text(reader: Any, path: Path, since_s: float) -> str:
    """Text of the last turn in ``path`` that ended at or after ``since_s`` ("" when none)."""
    text = ""
    for event in reader.parse_activity(path, set()):
        when = parse_event_time(event.timestamp)
        if event.event_type == "turn_complete" and event.text.strip() and when is not None and when >= since_s:
            text = event.text
    return text


def _host_ctx() -> Any:
    """The credential this backend's own calls into the MCP tools carry (as evolve_service)."""
    from ..mcp_server import auth

    params = {"client": "host", "t": auth.internal_token()}
    return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(query_params=params)))


# The renderer's resume preference (RESUME_BEHAVIOR_SETTING_KEY in lib/resumeBehavior.ts).
RESUME_BEHAVIOR_KEY = "agentTeam.resumeBehavior"


def _wake_record(workspace_path: str, session_id: str) -> Any | None:
    """The newest pane record of the workspace that held this conversation, or None. A live
    record comes first; a closed pane's record still counts: closing a pane parks its
    binding for a wake, and unlinking (not closing) is how the user lets a chat go."""
    from .. import app

    project = app.project_store.peek(workspace_path)
    if project is None:
        return None
    records = [r for r in reversed(project.panes)
               if (getattr(r, "session_id", "") or "").strip() == session_id and getattr(r, "agent", "")]
    return next((r for r in records if getattr(r, "spawn_status", "") != "removed"),
                records[0] if records else None)


def _workspace_missing(workspace_path: str) -> bool:
    """Whether the workspace folder is gone from the computer: nothing is opened anywhere else."""
    return not workspace_path or not Path(workspace_path).is_dir()


def _held_entry(pane_id: str) -> Any | None:
    """The registry entry a connected window holds for ``pane_id`` (or the pane it is now
    known by), else None. An entry waiting out its offline grace is not one: its window closed,
    so no window has that pane to open, and the window holding the workspace, asked to open
    it, answers "unknown pane" at once (0.2.38: a duplicate window holding only a pane's
    children, the pane's own entry left behind by the window that closed)."""
    from .. import agent_messaging

    entry = agent_messaging.current(pane_id)
    return None if entry is None or entry.offline else entry


def _session_open_elsewhere(pane_id: str, workspace_path: str, session_id: str) -> Any | None:
    """The realized pane other than ``pane_id`` (or the pane it is now known by) that already
    runs this conversation in the workspace, else None: opening ours too would put two CLIs
    on it."""
    from .. import agent_messaging, app

    ours = agent_messaging.current(pane_id)
    ours_id = ours.pane_id if ours is not None else pane_id
    project = app.project_store.peek(workspace_path)
    for record in project.panes if project else []:
        if (getattr(record, "session_id", "") or "").strip() != session_id \
                or getattr(record, "spawn_status", "") == "removed":
            continue
        entry = agent_messaging.current(record.pane_id)
        if entry is not None and entry.realized and entry.pane_id != ours_id:
            return entry
    return None


def _open_elsewhere(entry: Any, started: bool) -> dict[str, Any]:
    """A wake refused because the conversation runs in ``entry``: the chat may follow it there."""
    return {"ok": False, "code": "session-open-elsewhere", "started": started,
            "open_pane_id": entry.pane_id, "open_pane_name": getattr(entry, "name", "") or ""}


def _registered_pane(pane_id: str, workspace_path: str, session_id: str) -> Any | None:
    """The pane a connected window holds behind the binding: its id (or an alias), else the
    live record that holds the same conversation."""
    from .. import app

    entry = _held_entry(pane_id)
    if entry is not None:
        return entry
    project = app.project_store.peek(workspace_path)
    for record in reversed(project.panes if project else []):
        if (getattr(record, "session_id", "") or "").strip() == session_id \
                and getattr(record, "spawn_status", "") != "removed":
            entry = _held_entry(record.pane_id)
            if entry is not None:
                return entry
    return None


def _own_record(workspace_path: str, pane_id: str) -> Any | None:
    """The newest record filed under ``pane_id`` itself, else None."""
    from .. import app

    project = app.project_store.peek(workspace_path)
    return next((r for r in reversed(project.panes if project else []) if r.pane_id == pane_id), None)


def _successor_chain_end(workspace_path: str, pane_id: str) -> Any | None:
    """The record at the end of ``pane_id``'s succession chain (pane_succession), or None when
    no pane took it over. A loop or a successor with no record ends the walk where it is."""
    from .. import app

    project = app.project_store.peek(workspace_path)
    by_id = {r.pane_id: r for r in (project.panes if project else [])}
    record = by_id.get(pane_id)
    if record is None or not getattr(record, "succeeded_by", ""):
        return None
    seen = {pane_id}
    while getattr(record, "succeeded_by", "") and record.succeeded_by not in seen \
            and record.succeeded_by in by_id:
        seen.add(record.succeeded_by)
        record = by_id[record.succeeded_by]
    return record if record.pane_id != pane_id else None


async def _answer_restore(workspace_path: str, restore: str) -> None:
    """Give the windows the chat's restore scope for ``workspace_path``: a question already
    on screen takes it, else the next one the workspace asks."""
    from .. import app
    from ..ipc import make_event

    await app.broadcast_main_windows(make_event(RESTORE_ANSWER_EVENT, {
        "workspace_path": workspace_path, "selection": restore}))


def wake_paid(workspace_path: str, session_id: str) -> bool:
    """Whether waking this conversation runs it on an API key billed by use. Blocking."""
    from .. import api_key_accounts

    record = _wake_record(workspace_path, session_id)
    if record is None:
        return False
    return api_key_accounts.wake_verdict(str(record.agent), getattr(record, "profile_id", "") or "") == "key"


async def wake_pane(pane_id: str, workspace_path: str, session_id: str, *, restore: str = "",
                    elsewhere: bool = False, key_confirmed: bool = False,
                    automatic: bool = False) -> dict[str, Any]:
    """The chat's wake (see _wake_pane), with one log line per outcome. ``restore``: the
    restore scope the user picked in the chat, for the resume setting "ask every time".
    ``elsewhere``: the user confirmed waking it although it is open in another pane.
    ``key_confirmed``: the user confirmed waking it on an API key Navide could not tie to it.
    ``automatic``: a message opens it, nobody asked for a wake: never onto a paid key."""
    successor = await asyncio.to_thread(_successor_chain_end, workspace_path, pane_id)
    if successor is not None:
        # Taken over: the old conversation is never reopened. The successor is woken (or
        # just found online) on its own latest conversation instead.
        result = await _wake_successor(successor, workspace_path, automatic=automatic)
        log.info("channels: wake of %s in %s went to the pane that took it over, %s: %s",
                 pane_id, workspace_path, successor.pane_id,
                 "ok" if result.get("ok") else result.get("code") or "?")
        return result
    own = await asyncio.to_thread(_own_record, workspace_path, pane_id)
    latest = (getattr(own, "session_id", "") or "").strip() if own is not None else ""
    if latest and latest != session_id:
        # The pane moved on to another conversation (a /login, a rotation) after its chat
        # last learnt one: the wake resumes where the pane actually was.
        log.info("channels: wake of %s resumes its latest conversation %s, not %s",
                 pane_id, latest, session_id)
        session_id = latest
    result = await _wake_pane(pane_id, workspace_path, session_id, restore=restore, elsewhere=elsewhere,
                              key_confirmed=key_confirmed, automatic=automatic)
    log.info("channels: wake of %s in %s: %s", pane_id, workspace_path,
             "ok" if result.get("ok") else result.get("code") or "?")
    return result


async def _wake_successor(record: Any, workspace_path: str, *, automatic: bool = False) -> dict[str, Any]:
    """Bring the pane that took a closed one over to the chat: online already, or woken onto
    its own conversation. The answer says so (``succeeded``) and names it."""
    name = (getattr(record, "custom_name", "") or getattr(record, "auto_name", "") or "").strip()
    entry = _held_entry(record.pane_id)
    if entry is not None and getattr(entry, "realized", True):
        return {"ok": True, "pane_id": entry.pane_id, "succeeded": True,
                "pane_name": getattr(entry, "name", "") or name}
    session_id = (getattr(record, "session_id", "") or "").strip()
    if getattr(record, "spawn_status", "") == "removed" and not session_id:
        return {"ok": False, "code": "no-record", "started": False}
    result = await _wake_pane(record.pane_id, workspace_path, session_id, automatic=automatic)
    return {**result, "succeeded": True, "pane_name": name} if result.get("ok") else result


def _has_live_record(workspace_path: str, pane_id: str) -> bool:
    from .. import app

    project = app.project_store.peek(workspace_path)
    return any(p.pane_id == pane_id and getattr(p, "spawn_status", "") != "removed"
               for p in (project.panes if project else []))


async def _await_successor_record(workspace_path: str, pane_id: str) -> bool:
    """Wait, up to WAKE_SUCCESSOR_WAIT_S, for the window to write the woken pane's record."""
    deadline = asyncio.get_running_loop().time() + WAKE_SUCCESSOR_WAIT_S
    while not await asyncio.to_thread(_has_live_record, workspace_path, pane_id):
        if asyncio.get_running_loop().time() >= deadline:
            return False
        await asyncio.sleep(WAKE_SUCCESSOR_POLL_S)
    return True


def _retire_superseded(workspace_path: str, session_id: str, keep: str) -> tuple[list[str], list[str]]:
    """Retire the records the woken pane replaced: the ones of the same conversation that no
    window holds. Left in place, the next restore of the workspace would bring the
    conversation back a second time. Returns the retired pane ids, and those of them whose
    children the store actually handed to `keep` (it does only while `keep`'s record is live;
    otherwise they move up a level)."""
    from .. import app

    retired: list[str] = []
    inherited: list[str] = []
    project = app.project_store.peek(workspace_path)
    for record in list(project.panes if project else []):
        if record.pane_id == keep or getattr(record, "spawn_status", "") == "removed" \
                or (getattr(record, "session_id", "") or "").strip() != session_id \
                or _held_entry(record.pane_id) is not None:
            continue
        # Its children follow the conversation to `keep`; a plain retire would make them roots.
        after, _ = app.project_store.record_pane_unspawn_by_id(
            workspace_path, pane_id=record.pane_id, successor=keep)
        retired.append(record.pane_id)
        # The store chose the heir under its lock against this same state.
        if any(p.pane_id == keep and getattr(p, "spawn_status", "") != "removed" for p in after.panes):
            inherited.append(record.pane_id)
    return retired, inherited


async def _announce_lineage_handoff(retired: list[str], pane_id: str, workspace_path: str) -> None:
    """Tell the windows the records moved: _retire_superseded re-keyed the retired panes'
    children onto the woken pane, and a window still holding the old ids in their spawnedBy
    would render them as roots until its next reload. Only the hand-offs the store made:
    announcing one it did not would leave the window disagreeing with the records."""
    from .. import app
    from ..ipc import make_event

    for previous in retired:
        await app.broadcast_main_windows(make_event("pane.lineage_rekeyed", {
            "workspace_path": workspace_path, "old_pane_id": previous, "new_pane_id": pane_id,
        }))


async def _hand_over_jobs(retired: list[str], pane_id: str, session_id: str) -> None:
    """Move the scheduled jobs of the panes a wake replaced onto the woken pane.

    The spawn itself cannot: its records were still live when it was recorded, and it names
    no previous pane. The session check already passed, so this is the same hop a rebuild
    makes. The wake succeeded either way."""
    from .. import scheduler

    for previous in retired:
        try:
            await scheduler.get_service().rebind_after_rebuild(previous, pane_id, session_id, session_id)
        except Exception:  # noqa: BLE001
            log.exception("channels: scheduled jobs of %s did not follow the wake", previous)


async def _open_onto_session(record: Any, workspace_path: str, session_id: str) -> dict[str, Any]:
    """Have the window holding the workspace open a pane onto ``session_id`` (the same spawn as
    cli_open_agent(session_id)) for a pane it holds no placeholder of."""
    from ..mcp_server import server as mcp

    name = (getattr(record, "custom_name", "") or getattr(record, "auto_name", "") or str(record.agent)).strip()
    known = await asyncio.to_thread(_session_pane_ids, workspace_path, session_id)
    opened = await mcp.cli_open_agent(agent=str(record.agent), name=name.replace("/", "-"), task="",
                                      ctx=_host_ctx(), workspace_path=workspace_path, session_id=session_id)
    if not opened.get("ok"):
        code = str(opened.get("error_code") or "")
        if code in wake.UNRESUMABLE_REASONS:
            return {"ok": False, "code": code, "started": True}
        if code == "agents-not-allowed":  # nothing was opened: it may be tried again at once
            return {"ok": False, "code": code, "started": False}
        if code == "window_not_ready" or "no answer from the window" in str(opened.get("error") or ""):
            late = asyncio.create_task(_settle_late_open(workspace_path, session_id, known))
            _late_opens.add(late)
            late.add_done_callback(_late_opens.discard)
            return {"ok": False, "code": "window-timeout", "started": True}
        return {"ok": False, "code": "window-refused", "started": True}
    new_pane_id = str(opened.get("pane_id") or "")
    # The window launched it with the vendor's resume syntax on the id asked for, checked on
    # disk before the spawn; a window that answers otherwise is not taken on trust.
    if not new_pane_id or opened.get("resumed_session_id") != session_id:
        return {"ok": False, "code": "session-mismatch", "started": True}
    await _await_successor_record(workspace_path, new_pane_id)
    await _replace_with(workspace_path, session_id, new_pane_id)
    return {"ok": True, "pane_id": new_pane_id}


def _session_pane_ids(workspace_path: str, session_id: str) -> set[str]:
    """The pane ids the conversation's live records are filed under."""
    from .. import app

    project = app.project_store.peek(workspace_path)
    return {p.pane_id for p in (project.panes if project else [])
            if (getattr(p, "session_id", "") or "").strip() == session_id
            and getattr(p, "spawn_status", "") != "removed"}


async def _settle_late_open(workspace_path: str, session_id: str, known: set[str]) -> None:
    """A busy window may still make the pane after the wait: retire what it replaces then, as after
    an answered open. ``known``: the conversation's panes before the open."""
    deadline = asyncio.get_running_loop().time() + WAKE_LATE_OPEN_WAIT_S
    while asyncio.get_running_loop().time() < deadline:
        for pane_id in await asyncio.to_thread(_session_pane_ids, workspace_path, session_id) - known:
            if _held_entry(pane_id) is not None:
                return await _replace_with(workspace_path, session_id, pane_id)
        await asyncio.sleep(WAKE_PANE_POLL_S)


async def _replace_with(workspace_path: str, session_id: str, new_pane_id: str) -> None:
    """Retire the conversation's older records and move their jobs and children to the new pane."""
    retired, inherited = await asyncio.to_thread(_retire_superseded, workspace_path, session_id, new_pane_id)
    await _hand_over_jobs(retired, new_pane_id, session_id)
    for previous in retired:
        if previous not in inherited:
            log.warning("channels: children of %s moved up a level, not to %s: its record was not "
                        "written within %.1fs; no lineage hand-off announced",
                        previous, new_pane_id, WAKE_SUCCESSOR_WAIT_S)
    await _announce_lineage_handoff(inherited, new_pane_id, workspace_path)


async def _wake_pane(pane_id: str, workspace_path: str, session_id: str, *, restore: str = "",
                     elsewhere: bool = False, key_confirmed: bool = False,
                     automatic: bool = False) -> dict[str, Any]:
    """Bring a pane that is not online back onto its own conversation (the chat's wake).

    Refused before anything opens, with ``started`` False: no Navide window, no record of
    the conversation, a conversation the CLI cannot resume, an API key that might not be the
    pane's own, a CLI out of quota (the cached reading only; a pane on a key does not spend
    it), or Navide set never to resume (opening the window would start every pane of the
    workspace fresh). Then the workspace's window is opened if needed, and the pane is
    opened in place onto that same session: its placeholder when the window restored one,
    otherwise a pane the window opens onto the session. It succeeds only when the pane was
    launched on exactly ``session_id``; a conversation open in another pane is never opened
    a second time. ``key_confirmed``: the user confirmed an unclear key account on a card,
    so it wakes as a key pane."""
    from .. import api_key_accounts, app, quota_failover
    from ..mcp_server import server as mcp

    if not app.live_main_window_ids():
        return {"ok": False, "code": "no-window", "started": False}
    if await asyncio.to_thread(_workspace_missing, workspace_path):
        return {"ok": False, "code": "workspace-missing", "started": False}
    record = await asyncio.to_thread(_wake_record, workspace_path, session_id)
    if record is None:
        return {"ok": False, "code": "no-record", "started": False}
    agent_key = str(record.agent)
    refusal = await asyncio.to_thread(mcp._refuse_unresumable_session, agent_key, workspace_path, session_id)
    if refusal:
        return {"ok": False, "code": str(refusal.get("error_code") or "no-record"), "started": False}
    key = await asyncio.to_thread(api_key_accounts.wake_verdict, agent_key, getattr(record, "profile_id", "") or "")
    if key == "unclear" and key_confirmed:
        key = "key"
    if key == "unclear":
        return {"ok": False, "code": "key-account-unclear", "started": False}
    if key == "key" and automatic:
        return {"ok": False, "code": "paid-confirm", "started": False}
    if key != "key" and quota_failover.snapshot_exhausted(await mcp._cached_usage_snapshot(agent_key)):
        return {"ok": False, "code": "quota", "agent": agent_key, "started": False}
    billed = {"paid": True} if key == "key" else {}
    settings = await asyncio.to_thread(app.ui_settings_store.get)
    behavior = (settings or {}).get(RESUME_BEHAVIOR_KEY)
    if behavior == "never":
        return {"ok": False, "code": "fresh-refused", "started": False}
    ask = behavior == "ask"
    if ask and restore not in RESTORE_SCOPES:
        # Opening the window would put the restore question on the user's screen from a chat:
        # the chat asks it instead, and wakes again with the answer.
        return {"ok": False, "code": "ask-refused", "started": False}
    # The user may confirm waking it although another pane has it open (``elsewhere``).
    other = elsewhere or await asyncio.to_thread(_session_open_elsewhere, pane_id, workspace_path, session_id)
    if other is not None and other is not True:
        return _open_elsewhere(other, False)
    wait_s = WAKE_HELD_GRACE_S
    if not await mcp._probe_window(workspace_path, mcp._WINDOW_PROBE_TIMEOUT_S):
        opened = await mcp.workspace_open(workspace_path, _host_ctx())
        if not opened.get("ok") or not opened.get("ready"):
            return {"ok": False, "code": "window-not-ready", "started": True}
        wait_s = WAKE_PANE_WAIT_S
    if ask:
        await _answer_restore(workspace_path, restore)
    loop = asyncio.get_running_loop()
    # A closed pane's record has no placeholder to wait for: the window opens it afresh.
    deadline = loop.time() + (0.0 if getattr(record, "spawn_status", "") == "removed" else wait_s)
    entry = _registered_pane(pane_id, workspace_path, session_id)
    while entry is None and loop.time() < deadline:
        await asyncio.sleep(WAKE_PANE_POLL_S)
        entry = _registered_pane(pane_id, workspace_path, session_id)
    if entry is None:
        # No placeholder: the window's restore skipped the record (a detached group's, a
        # pipeline run holding the restore), the pane left its layout, or only the entry its
        # closed window left behind remains. Asked again first,
        # in case the conversation came back in a pane under another record meanwhile.
        other = elsewhere or await asyncio.to_thread(_session_open_elsewhere, pane_id, workspace_path, session_id)
        if other is not None and other is not True:
            return _open_elsewhere(other, True)
        result = await _open_onto_session(record, workspace_path, session_id)
        return {**result, **billed} if result["ok"] else result
    # The window's own restore may have brought the conversation back in another pane.
    other = elsewhere or await asyncio.to_thread(_session_open_elsewhere, entry.pane_id, workspace_path, session_id)
    if other is not None and other is not True:
        return _open_elsewhere(other, True)
    # Asked even when it is already open: the window's own restore may have opened it fresh,
    # and only the window knows which session it launched.
    opened = await mcp._open_placeholder(entry, require_resume=True)
    if not opened["ok"]:
        return {"ok": False, "code": str(opened.get("reason") or ""), "started": True}
    if opened.get("reason") == "fresh":
        return {"ok": False, "code": "fresh-refused", "started": True}
    if opened.get("launched_session_id") != session_id:
        return {"ok": False, "code": "session-mismatch", "started": True}
    return {"ok": True, "pane_id": opened["pane"].pane_id, **billed}


async def start() -> None:
    """Load channel config and start enabled adapters. Never raises into the lifespan."""
    global _manager, _start_task
    from .. import agent_messaging, app
    from .store import ChannelStore

    if _manager is not None:
        return
    try:
        manager = ChannelManager(ChannelStore(app.database), default_seams())
        _manager = manager
        app.pane_activity_listeners.append(manager.on_pane_activity)
        app.hook_reply_listeners.append(manager.on_hook_reply)
        app.pane_prompt_listeners.append(manager.mirror.on_local_prompt)
        agent_messaging.pane_listeners.append(manager.mirror.on_registry)
        agent_messaging.message_row_listeners.append(manager.mirror.on_message_rows)
        # Keychain reads can take seconds; adapters come up without holding the lifespan.
        _start_task = asyncio.create_task(_start(manager), name="channels-start")
        _start_task.add_done_callback(_log_start_failure)
    except Exception:  # noqa: BLE001 — chat channels must never block startup
        log.exception("channels: start failed")


async def _start(manager: ChannelManager) -> None:
    from ..db_executor import run_in_db_thread
    from ..guard import runtime as guard_runtime

    try:
        # Held in memory from here on: whether a chat's text is masked goes by it (secret_values.on).
        await run_in_db_thread(lambda: guard_runtime.store().master_enabled())
    except Exception:  # noqa: BLE001 — unread, it counts as on
        log.warning("channels: Guard's switch could not be read", exc_info=True)
    await manager.start()


def _log_start_failure(task: asyncio.Task[None]) -> None:
    if not task.cancelled() and task.exception() is not None:
        log.error("channels: start failed", exc_info=task.exception())


async def stop() -> None:
    global _manager
    from .. import app

    manager, _manager = _manager, None
    if manager is None:
        return
    from .. import agent_messaging

    for registry, hook in (
        (app.pane_activity_listeners, manager.on_pane_activity),
        (app.hook_reply_listeners, manager.on_hook_reply),
        (app.pane_prompt_listeners, manager.mirror.on_local_prompt),
        (agent_messaging.pane_listeners, manager.mirror.on_registry),
        (agent_messaging.message_row_listeners, manager.mirror.on_message_rows),
    ):
        try:
            registry.remove(hook)
        except ValueError:
            pass
    try:
        await manager.stop()
    except Exception:  # noqa: BLE001
        log.exception("channels: stop failed")


async def wake_fresh_pane(pane_id: str, workspace_path: str, agent: str, name: str, *,
                          restore: str = "", key_confirmed: bool = False) -> dict[str, Any]:
    """The chat's "new conversation" (see _wake_fresh_pane), with one log line per outcome."""
    result = await _wake_fresh_pane(pane_id, workspace_path, agent, name, restore=restore,
                                    key_confirmed=key_confirmed)
    log.info("channels: new conversation for %s in %s: %s", pane_id, workspace_path,
             "ok" if result.get("ok") else result.get("code") or "?")
    return result


def _fresh_agent(pane_id: str, workspace_path: str, agent: str) -> str:
    """The CLI a new conversation opens: the binding's, else its pane's record's."""
    from .. import app

    if agent:
        return agent
    project = app.project_store.peek(workspace_path)
    record = next((r for r in reversed(project.panes if project else []) if r.pane_id == pane_id), None)
    return str(getattr(record, "agent", "") or "") if record is not None else ""


async def _wake_fresh_pane(pane_id: str, workspace_path: str, agent: str, name: str, *,
                           restore: str = "", key_confirmed: bool = False) -> dict[str, Any]:
    """Open a new conversation for a binding whose own cannot be resumed: a pane of the same
    CLI, in the same workspace, under the binding's name (the same spawn as cli_open_agent).

    What the chat names is only "new conversation": the CLI and the folder come from Navide's
    own records of the binding, never from the chat. Refused before anything opens, with
    ``started`` False: no Navide window, the workspace folder gone, no CLI known, an API key
    that might not be the pane's own (unless ``key_confirmed`` on a card: it opens as a key
    pane), or a CLI out of quota."""
    from .. import api_key_accounts, app, quota_failover
    from ..mcp_server import server as mcp

    if not app.live_main_window_ids():
        return {"ok": False, "code": "no-window", "started": False}
    if await asyncio.to_thread(_workspace_missing, workspace_path):
        return {"ok": False, "code": "workspace-missing", "started": False}
    agent_key = await asyncio.to_thread(_fresh_agent, pane_id, workspace_path, agent)
    if not agent_key:
        return {"ok": False, "code": "no-agent", "started": False}
    key = await asyncio.to_thread(api_key_accounts.wake_verdict, agent_key, "")
    if key == "unclear" and key_confirmed:
        key = "key"
    if key == "unclear":
        return {"ok": False, "code": "key-account-unclear", "started": False}
    if key != "key" and quota_failover.snapshot_exhausted(await mcp._cached_usage_snapshot(agent_key)):
        return {"ok": False, "code": "quota", "agent": agent_key, "started": False}
    if not await mcp._probe_window(workspace_path, mcp._WINDOW_PROBE_TIMEOUT_S):
        opened = await mcp.workspace_open(workspace_path, _host_ctx())
        if not opened.get("ok") or not opened.get("ready"):
            return {"ok": False, "code": "window-not-ready", "started": True}
    if restore in RESTORE_SCOPES:
        settings = await asyncio.to_thread(app.ui_settings_store.get)
        if (settings or {}).get(RESUME_BEHAVIOR_KEY) == "ask":
            await _answer_restore(workspace_path, restore)
    opened = await mcp.cli_open_agent(agent=agent_key, name=(name or agent_key).replace("/", "-"), task="",
                                      ctx=_host_ctx(), workspace_path=workspace_path)
    if not opened.get("ok") or not opened.get("pane_id"):
        code = str(opened.get("error_code") or "")
        if code == "agents-not-allowed":
            return {"ok": False, "code": code, "fresh": True, "started": False}
        timed_out = code == "window_not_ready" or "no answer from the window" in str(opened.get("error") or "")
        return {"ok": False, "code": "window-timeout" if timed_out else "window-refused", "started": True}
    return {"ok": True, "pane_id": str(opened["pane_id"]), **({"paid": True} if key == "key" else {})}
