"""What the notice buttons do (notice_buttons): each handler is the same path the Navide
window, or the matching MCP tool, takes for that action, answered in the chat."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from ..change_gate_text import clean
from . import notice_text, quick_menu
from .notice_buttons import REFUSED, action, button

if TYPE_CHECKING:
    from .base import InboundMessage, Location
    from .manager import ChannelManager

log = logging.getLogger(__name__)

#: The window's "no window holds this" / "nobody answered" codes (mcp_server._ui_request).
_NO_WINDOW = {"ui_no_window", "ui_no_window_known", "ui_action_timeout"}


async def _ui(workspace_path: str, ui_action: str, args: dict[str, Any], route_pane_id: str = "") -> dict[str, Any]:
    """Ask the window holding ``workspace_path`` (or ``route_pane_id``) to run ``ui_action``,
    as Navide itself: the window's own reply."""
    from ..mcp_server import server as mcp

    return await mcp._ui_request(workspace_path, "invoke", caller=mcp._Caller(kind="host"),
                                 action=ui_action, args=args, route_pane_id=route_pane_id)


def _unanswered(reply: dict[str, Any]) -> bool:
    return str(reply.get("error_code") or "") in _NO_WINDOW


# ── 27: a pane's health ───────────────────────────────────────────────────


def reconnect_button(lang: str, pane_id: str, workspace_path: str, pane: str) -> tuple[str, str]:
    return button(lang, "reconnect_button", "rc", pane_id=pane_id, workspace_path=workspace_path, pane=pane)


def reconnect_pane_button(pane_id: str, workspace_path: str, pane: str) -> tuple[str, str]:
    """Reconnect, labelled with the pane it is for: one of /reconnect's list."""
    from . import notice_buttons

    return f"🔌 {pane}", notice_buttons.REGISTRY.issue("rc", pane_id=pane_id, workspace_path=workspace_path, pane=pane)


def rescue_buttons(lang: str, pane_id: str, workspace_path: str, pane: str, *,
                   first: bool = False) -> list[tuple[str, str]]:
    """Bring the pane back, or reclaim it (its card and conversation stay)."""
    return [
        button(lang, "rescue_button" if first else "rescue_again_button", "rs",
               pane_id=pane_id, workspace_path=workspace_path, pane=pane),
        reclaim_button(lang, pane_id, workspace_path, pane),
    ]


def open_now_button(lang: str, pane_id: str, workspace_path: str, pane: str) -> tuple[str, str]:
    return button(lang, "rescue_open_button", "ro", pane_id=pane_id, workspace_path=workspace_path, pane=pane)


def rebuild_button(lang: str, pane_id: str, workspace_path: str, pane: str) -> tuple[str, str]:
    return button(lang, "rebuild_button", "rb", pane_id=pane_id, workspace_path=workspace_path, pane=pane)


def reclaim_button(lang: str, pane_id: str, workspace_path: str, pane: str) -> tuple[str, str]:
    return button(lang, "reclaim_button", "rk", pane_id=pane_id, workspace_path=workspace_path, pane=pane)


def reclaim_force_button(lang: str, pane_id: str, workspace_path: str, pane: str) -> tuple[str, str]:
    return button(lang, "reclaim_force_button", "rf", pane_id=pane_id, workspace_path=workspace_path, pane=pane)


_reconnecting: set[str] = set()


@action("rc")
async def _reconnect(manager: "ChannelManager", msg: "InboundMessage", args: dict[str, Any], lang: str) -> bool | str | None:
    return await reconnect_pane(manager, msg, lang, args["pane_id"], args["workspace_path"], args["pane"])


async def reconnect_pane(manager: "ChannelManager", msg: "InboundMessage", lang: str, pane_id: str, ws: str,
                         pane: str) -> bool | str | None:
    """The same in-place reconnect Navide retries on its own (app._auto_reconnect_mcp), for
    the notice's Reconnect button and /reconnect alike: one at a time per pane (a second ask
    while it runs is told so), then how it went."""
    if pane_id in _reconnecting:
        await manager._reply(msg, notice_text.text(lang, "reconnect_running", pane=pane))
        return None
    _reconnecting.add(pane_id)
    try:
        await manager._reply(msg, notice_text.text(lang, "reconnect_started", pane=pane))
        reply = await _ui(ws, "ui.pane.reconnectMcp", {"paneId": pane_id}, route_pane_id=pane_id)
    finally:
        _reconnecting.discard(pane_id)
    result = reply.get("result") if reply.get("ok") else None
    if not isinstance(result, dict):
        await manager._reply(msg, notice_text.text(lang, "reconnect_no_window" if _unanswered(reply) else "failed"))
        return
    if result.get("sent") is True:
        await manager._reply(msg, notice_text.text(lang, "reconnect_sent", pane=pane))
        return True
    reason = str(result.get("reason") or "")
    outcome: str | None = REFUSED  # pressing Reconnect again cannot change these
    if reason in ("not-running", "not-open"):
        key, offer = "reconnect_not_running", reclaim_button
    elif reason == "unsupported-cli":
        # Only Claude Code takes `/mcp reconnect navide`; any other CLI dials Navide's tools
        # anew when it restarts on its own conversation (the window's Reconnect does the same).
        key, offer = "reconnect_unsupported", rebuild_button
    elif manager._seams.pane_state(pane_id).get("display_status") == "awaiting":
        # On a menu, not busy: the menu to answer, after which the card's own button works.
        key, offer, outcome = "reconnect_on_menu", reclaim_force_button, None
    else:  # busy, held, or the type-in failed: worth another press
        key, offer, outcome = "reconnect_busy", reconnect_button, None
    text = notice_text.text(lang, key, pane=pane)
    if msg.is_direct:
        await manager._reply(msg, text, [offer(lang, pane_id, ws, pane)])
        if key == "reconnect_on_menu":
            await manager.relay_pane_menu(pane_id, _location(msg))
        return outcome
    # Typed in a group, where a press is refused: no button, the command for a direct chat.
    from .manager import RECONNECT_WORDS, _words

    cmd = next(iter(_words(msg.platform, RECONNECT_WORDS) - RECONNECT_WORDS), "/reconnect")
    await manager._reply(msg, text + "\n" + notice_text.text(lang, "reconnect_in_private", cmd=cmd, pane=pane))


async def _refresh_endpoint(manager: "ChannelManager", msg: "InboundMessage", lang: str) -> None:
    from ..mcp_server import health

    if health.snapshot().get("probe_state") == "down":
        await manager._reply(msg, quick_menu.text(lang, "mcp_endpoint_down"), [restart_tools_button(lang)])


def restart_tools_button(lang: str) -> tuple[str, str]:
    return button(lang, "restart_tools_button", "mt")


_RESTART_WHY = {"not-running": "restart_tools_why_not_running", "unsupported-platform": "restart_tools_why_unsupported",
                "not-ready": "restart_tools_why_not_ready"}
_restarting = False


async def restart_tool_service(manager: "ChannelManager", msg: "InboundMessage", lang: str) -> bool | None:
    """The status bar's "Restart" of Navide's tool service (mcp_server.health.soft_restart), for
    the notice's button and /restart_tools alike: one at a time (a second ask while it runs is
    told so), then how it went, a failure in plain words."""
    global _restarting
    from ..mcp_server import health

    if _restarting:
        await manager._reply(msg, notice_text.text(lang, "restart_tools_running"))
        return None
    _restarting = True
    try:
        await manager._reply(msg, notice_text.text(lang, "restart_tools_started"))
        result = await health.soft_restart("chat")
    finally:
        _restarting = False
    if result.get("ok"):
        await manager._reply(msg, notice_text.text(lang, "restart_tools_ok"))
        return True
    why = _RESTART_WHY.get(str(result.get("reason") or ""), "restart_tools_why_other")
    await manager._reply(msg, notice_text.text(lang, "restart_tools_failed") + "\n" + notice_text.text(lang, why))
    return False


@action("mt", refresh=_refresh_endpoint)
async def _restart_tools(manager: "ChannelManager", msg: "InboundMessage", args: dict[str, Any], lang: str) -> bool | None:
    return await restart_tool_service(manager, msg, lang)


@action("rs")
async def _rescue(manager: "ChannelManager", msg: "InboundMessage", args: dict[str, Any], lang: str) -> bool | str | None:
    """Bring the pane back the way Bring back in the window does (pane_rescue.request)."""
    from .. import pane_rescue

    pane_id, ws, pane = args["pane_id"], args["workspace_path"], args["pane"]
    answer = await pane_rescue.request(pane_id, ws, trigger="manual", by=f"chat:{msg.platform}")
    if not answer["ok"]:
        await manager._reply(msg, notice_text.text(lang, "no_window" if _unanswered(answer) else "failed"))
        return
    row = answer["row"]
    if row["reason"] == "pane-not-open":
        # Reclaimed already: nothing to bring back in place, it opens on its conversation.
        await manager._reply(msg, notice_text.text(lang, "rescue_reclaimed", pane=pane),
                             [open_now_button(lang, pane_id, ws, pane)])
        return REFUSED
    now = row["new_pane_id"] or pane_id
    if row["ok"] and not row["needs_user"] and not row["suggest_close"]:
        await manager._reply(msg, notice_text.text(lang, "rescue_ok", pane=pane))
        return True
    why = quick_menu.rescue_problems_text(lang, row["needs_user"] or row["problems"]) or "-"
    if not row["needs_user"]:
        await manager._reply(msg, notice_text.text(lang, "rescue_not_yet", pane=pane, why=why),
                             rescue_buttons(lang, now, ws, pane))
        return
    # Only the user can settle it: bringing it back again cannot, so no button for that.
    await manager._reply(msg, notice_text.text(lang, "rescue_not_yet", pane=pane, why=why),
                         [reclaim_button(lang, now, ws, pane)])
    if "resume-menu" in row["needs_user"]:
        # Only the user picks a menu option: the menu itself, to answer here.
        await manager.relay_pane_menu(now, _location(msg))
    return REFUSED


#: Why "Bring back now" did not open the pane (the window's RealizeOutcome, or the open's
#: own refusal), in the user's words; any other reason may pass on another press.
_OPEN_FAILED = {"unknown-pane-id": "open_failed_gone", "no-deferred": "open_failed_gone",
                "session-unavailable": "open_failed_unresumable", "resume-unavailable": "open_failed_unresumable",
                "session-open-elsewhere": "open_failed_elsewhere", "fresh-refused": "open_failed_fresh",
                "foreign-workspace": "open_failed_workspace"}
#: How long after "Bring back now" a resume menu on the pane is sent to the chat.
OPEN_MENU_WATCH_S = 30.0
OPEN_MENU_POLL_S = 1.0


@action("ro")
async def _open_now(manager: "ChannelManager", msg: "InboundMessage", args: dict[str, Any],
                    lang: str) -> bool | str | None:
    """Open a reclaimed pane on its conversation, the way a message's open_target does
    (_open_placeholder), as the user's own open: a resume menu is theirs to answer, so it
    is sent here."""
    from .. import agent_messaging
    from ..mcp_server import server as mcp

    pane_id, ws, pane = args["pane_id"], args["workspace_path"], args["pane"]
    entry = agent_messaging.current(pane_id)
    if entry is None:
        await manager._reply(msg, notice_text.text(lang, "open_failed_gone", pane=pane))
        return REFUSED
    if getattr(entry, "realized", True):
        await manager._reply(msg, notice_text.text(lang, "rescue_ok", pane=pane))
        return True
    opened = await mcp._open_placeholder(entry, require_resume=True, throttle=True, by_user=True)
    if opened["ok"]:
        await manager._reply(msg, notice_text.text(lang, "rescue_ok", pane=pane))
        manager._spawn(_send_menu_when_up(manager, opened["pane"].pane_id, _location(msg)))
        return True
    reason = str(opened.get("reason") or "")
    if reason in _NO_WINDOW:
        await manager._reply(msg, notice_text.text(lang, "no_window"))
        return None
    key = _OPEN_FAILED.get(reason)
    if key is None:
        await manager._reply(msg, notice_text.text(lang, "open_failed_error", pane=pane))
        return None  # may work on another press of this same button
    await manager._reply(msg, notice_text.text(lang, key, pane=pane))
    return REFUSED


async def _send_menu_when_up(manager: "ChannelManager", pane_id: str, loc: "Location") -> None:
    """A resume menu the just-opened pane stops on, sent to the chat that opened it."""
    import asyncio

    loop = asyncio.get_running_loop()
    deadline = loop.time() + OPEN_MENU_WATCH_S
    while loop.time() < deadline:
        if manager._seams.pane_state(pane_id).get("display_status") == "awaiting":
            await manager.relay_pane_menu(pane_id, loc)
            return
        await asyncio.sleep(OPEN_MENU_POLL_S)


def choice_card(lang: str, pane_id: str, workspace_path: str, pane: str,
                choice: dict[str, str]) -> tuple[str, list[tuple[str, str]]]:
    """When the newer conversation was last written to ("" when not known), and the two answers."""
    from .manager import _local_reset

    at = _local_reset(choice["last_at"])
    args = {"pane_id": pane_id, "workspace_path": workspace_path, "pane": pane,
            "current": choice["current"], "newer": choice["newer"]}
    return notice_text.text(lang, "choice_last_at", at=at) if at else "", [
        button(lang, "choice_take_button", "cs", keep=False, **args),
        button(lang, "choice_keep_button", "cs", keep=True, **args)]


#: What the window made of the answer -> what is said, and what becomes of the button: it can
#: be pressed again where the user may still answer.
_CHOICE_SAID: dict[str, tuple[str, bool | str | None]] = {
    "moved": ("rescue_ok", True), "waiting": ("choice_waiting", True), "kept": ("choice_kept", True),
    "chosen": ("choice_chosen", REFUSED), "more": ("choice_more", REFUSED), "held": ("open_failed_elsewhere", None)}
#: Told "when it is free": pane id -> (the press, the conversation, the pane's name).
_choice_waiting: dict[str, tuple["InboundMessage", str, str]] = {}


@action("cs")
async def _choose_conversation(manager: "ChannelManager", msg: "InboundMessage", args: dict[str, Any],
                               lang: str) -> bool | str | None:
    """Answer which conversation the pane goes on with, the way its card in the window does
    (ui.pane.chooseConversation); the window checks that the question still stands."""
    from .. import agent_messaging

    entry = agent_messaging.current(args["pane_id"])  # it may have been opened or restarted since
    if entry is None:
        await manager._reply(msg, notice_text.text(lang, "open_failed_gone", pane=args["pane"]))
        return None
    reply = await _ui(args["workspace_path"], "ui.pane.chooseConversation", {
        "paneId": entry.pane_id, "currentSessionId": args["current"], "newerSessionId": args["newer"],
        "keep": args["keep"]}, route_pane_id=entry.pane_id)
    result = reply.get("result") if reply.get("ok") else None
    said = _CHOICE_SAID.get(str(result.get("result") or "")) if isinstance(result, dict) else None
    if said is None:
        await manager._reply(msg, notice_text.text(lang, "no_window" if _unanswered(reply) else "failed"))
        return None
    if said[0] == "choice_waiting":
        _choice_waiting[str(result.get("paneId") or entry.pane_id)] = (msg, args["newer"], args["pane"])
    await manager._reply(msg, notice_text.text(lang, said[0], pane=args["pane"]))
    return said[1]


async def choice_taken(old_pane_id: str, pane_id: str, session_id: str) -> None:
    """A pane changed over to the conversation picked for it: tell the chat that was told to wait."""
    from .. import agent_messaging, channels

    manager = channels.get_manager()
    for waiting, (msg, session, pane) in list(_choice_waiting.items()):
        now = agent_messaging.current(waiting)
        if waiting not in (old_pane_id, pane_id) and (now is None or now.pane_id != pane_id):
            continue
        del _choice_waiting[waiting]
        if manager is not None and session == session_id:
            await manager._reply(msg, notice_text.text(await manager._lang(), "rescue_ok", pane=pane))


@action("rb")
async def _rebuild(manager: "ChannelManager", msg: "InboundMessage", args: dict[str, Any], lang: str) -> bool | None:
    """Restart the pane's CLI on its own conversation, as cli_rebuild_pane does (ui.pane.rebuild,
    its guards unchanged: a busy or asking pane is not restarted)."""
    pane_id, ws, pane = args["pane_id"], args["workspace_path"], args["pane"]
    reply = await _ui(ws, "ui.pane.rebuild", {"paneId": pane_id, "byUser": True}, route_pane_id=pane_id)
    payload = reply.get("result") if reply.get("ok") else None
    if not isinstance(payload, dict):
        await manager._reply(msg, notice_text.text(lang, "no_window" if _unanswered(reply) else "failed"))
        return
    row = next((r for r in payload.get("results") or [] if isinstance(r, dict) and r.get("paneId") == pane_id), {})
    if row.get("ok"):
        await manager._reply(msg, notice_text.text(lang, "rebuild_ok", pane=pane))
        return True
    if row.get("reason") == "pane-awaiting":
        # On a menu, not busy: the menu to answer, after which the card's own button works.
        await manager._reply(msg, notice_text.text(lang, "rebuild_on_menu", pane=pane),
                             [reclaim_force_button(lang, pane_id, ws, pane)])
        await manager.relay_pane_menu(pane_id, _location(msg))
        return
    if row.get("reason") == "pane-busy":
        await manager._reply(msg, notice_text.text(lang, "rebuild_busy", pane=pane),
                             [rebuild_button(lang, pane_id, ws, pane)])
        return
    await manager._reply(msg, notice_text.text(lang, "failed"))


#: What a refused reclaim says, by the window's reason (lib/idleReclaim ReclaimBlock); any
#: other reason keeps the general sentence. "not-idle" is told apart by the pane's badge.
_RECLAIM_REFUSED = {"focused": "reclaim_refused_focused", "mid-turn": "reclaim_refused_running",
                    "has-draft": "reclaim_refused_draft", "has-queued-messages": "reclaim_refused_queued",
                    "no-resume-id": "reclaim_refused_unresumable"}
#: The refusals "Reclaim anyway" may pass: a pane on a menu or on screen only.
_FORCEABLE = {"reclaim_refused_menu", "reclaim_refused_focused"}


@action("rk")
async def _reclaim(manager: "ChannelManager", msg: "InboundMessage", args: dict[str, Any], lang: str) -> bool | str | None:
    """End the pane's CLI and keep it as a card to resume, as cli_reclaim_agent does
    (ui.pane.reclaim, the status bar's guards unchanged)."""
    return await _reclaim_pane(manager, msg, args, lang, {})


@action("rf")
async def _reclaim_anyway(manager: "ChannelManager", msg: "InboundMessage", args: dict[str, Any],
                          lang: str) -> bool | str | None:
    """Reclaim a pane refused for being on a menu or on screen (ui.pane.reclaim with force
    "chat"): those two guards give way, every other one still holds."""
    return await _reclaim_pane(manager, msg, args, lang, {"force": "chat"})


async def _reclaim_pane(manager: "ChannelManager", msg: "InboundMessage", args: dict[str, Any], lang: str,
                        extra: dict[str, Any]) -> bool | str | None:
    pane_id, ws, pane = args["pane_id"], args["workspace_path"], args["pane"]
    reply = await _ui(ws, "ui.pane.reclaim", {"paneId": pane_id, **extra}, route_pane_id=pane_id)
    payload = reply.get("result") if reply.get("ok") else None
    if not isinstance(payload, dict):
        await manager._reply(msg, notice_text.text(lang, "no_window" if _unanswered(reply) else "failed"))
        return
    if pane_id in (payload.get("reclaimed") or []):
        await manager._reply(msg, notice_text.text(lang, "reclaim_ok", pane=pane))
        return True
    refused = next((r for r in payload.get("refused") or [] if isinstance(r, dict) and r.get("paneId") == pane_id), {})
    reason = str(refused.get("reason") or "")
    if reason == "not-realized":
        await manager._reply(msg, notice_text.text(lang, "reclaim_already", pane=pane))
        return True
    if reason == "not-idle":
        on_menu = manager._seams.pane_state(pane_id).get("display_status") == "awaiting"
        key = "reclaim_refused_menu" if on_menu else "reclaim_refused_running"
    else:
        key = _RECLAIM_REFUSED.get(reason, "reclaim_refused")
    if key == "reclaim_refused_unresumable":
        # Never reclaimable: no button to press again.
        await manager._reply(msg, notice_text.text(lang, key, pane=pane))
        return REFUSED
    if key in _FORCEABLE:
        # Pressing Reclaim again cannot pass these: Reclaim anyway in its place.
        await manager._reply(msg, notice_text.text(lang, key, pane=pane),
                             [reclaim_force_button(lang, pane_id, ws, pane)])
        if key == "reclaim_refused_menu":
            await manager.relay_pane_menu(pane_id, _location(msg))
        return REFUSED
    await manager._reply(msg, notice_text.text(lang, key, pane=pane), [reclaim_button(lang, pane_id, ws, pane)])
    return REFUSED  # the reply carries a fresh button: one live Reclaim, not two


def _location(msg: "InboundMessage") -> "Location":
    from .base import Location

    return Location(msg.platform, msg.account, msg.chat_id, msg.thread_id)


# ── 28/29: an app update ──────────────────────────────────────────────────

#: Where an update stands, as /update answers it (ChannelManager._update_install).
_UPDATE_STATUS_KEYS = {"checking": "update_checking", "available": "update_available",
                       "downloading": "update_downloading", "downloaded": "update_ready",
                       "installing": "update_installing", "error": "update_error",
                       "unsupported": "update_unsupported"}


def download_button(lang: str, version: str) -> tuple[str, str]:
    return button(lang, "download_button", "ud", version=version)


async def _ask_update(manager: "ChannelManager", msg: "InboundMessage", lang: str, what: str) -> bool | str | None:
    """Ask the Host for ``what``; True when it started. Otherwise says where the update
    stands, with the button that state offers: None when Navide is not open (worth
    another press), else REFUSED (any button worth pressing is on the answer)."""
    from . import app_update, notices

    result = await app_update.request_action(what)
    if result.get("ok"):
        return True
    if result.get("error") == "no-host":
        await manager._reply(msg, notices.text(lang, "update_no_app"))
        return None
    state = result.get("state") if isinstance(result.get("state"), dict) else {}
    status = str(state.get("status") or "")
    version = str(state.get("availableVersion") or state.get("currentVersion") or "")
    buttons = ([download_button(lang, version)] if status == "available"
               else [retry_button(lang)] if status == "error" else None)
    # With the Download button here, the text points at it rather than at Settings.
    key = "update_available_button" if status == "available" else _UPDATE_STATUS_KEYS.get(status, "update_none")
    await manager._reply(msg, notices.text(lang, key, version=version), buttons)
    return REFUSED


async def _refresh_offer(manager: "ChannelManager", msg: "InboundMessage", lang: str) -> None:
    from . import app_update

    state = app_update.current_state() or {}
    if state.get("status") == "available" and state.get("availableVersion"):
        version = str(state["availableVersion"])
        await manager._reply(msg, notice_text.text(lang, "update_offer", version=version),
                             [download_button(lang, version)])


@action("ud", refresh=_refresh_offer)
async def _update_download(manager: "ChannelManager", msg: "InboundMessage", args: dict[str, Any], lang: str) -> bool | None:
    """Download the offered update, as Settings → Updates' Download does."""
    asked = await _ask_update(manager, msg, lang, "download")
    if asked is True:
        await manager._reply(msg, notice_text.text(lang, "download_started", version=args["version"]))
    return asked


def retry_button(lang: str) -> tuple[str, str]:
    return button(lang, "retry_button", "ur")


def force_install_button(lang: str) -> tuple[str, str]:
    return button(lang, "force_button", "uf")


@action("ur")
async def _update_retry(manager: "ChannelManager", msg: "InboundMessage", args: dict[str, Any], lang: str) -> bool | None:
    """After an update error: download what was offered, or check again first."""
    asked = await _ask_update(manager, msg, lang, "retry")
    if asked is True:
        await manager._reply(msg, notice_text.text(lang, "retry_started"))
    return asked


@action("uf")
async def _update_force(manager: "ChannelManager", msg: "InboundMessage", args: dict[str, Any], lang: str) -> bool | None:
    """Restart to update even though a plugin kept a window open last time; the card said
    what that costs. Reported after the restart like /update's install."""
    from .. import agent_messaging
    from . import app_update, notices

    state = app_update.current_state() or {}
    registered = agent_messaging.list_panes()
    app_update.remember_request(str(state.get("currentVersion") or ""),
                                [{"name": p.name, "workspace": p.workspace_path} for p in registered if p.realized])
    if await _ask_update(manager, msg, lang, "force-install") is True:
        await manager._reply(msg, notices.text(lang, "update_restarting", version=str(state.get("availableVersion") or "")))
        return True
    app_update.forget_request()
    return False


# ── 30: a pipeline run ────────────────────────────────────────────────────


def _current_run(workspace_path: str) -> str:
    """Which run the workspace is on: each start writes a new log, so its name tells
    one run from the next ("" when the workspace has none)."""
    from .. import app

    try:
        project = app.project_store.peek(workspace_path)
    except Exception:  # noqa: BLE001 — no project to read: no run to tell apart
        log.debug("notice buttons: reading %s's run failed", workspace_path, exc_info=True)
        return ""
    return str(getattr(project, "log_file_name", "") or "")


async def _run_ended(manager: "ChannelManager", msg: "InboundMessage", args: dict[str, Any], lang: str) -> bool:
    """True, said, when the run the card was about is no longer the workspace's run."""
    if _current_run(args["workspace_path"]) == args["run"]:
        return False
    await manager._reply(msg, notice_text.text(lang, "card_run_ended"))
    return True


def resume_button(lang: str, workspace_path: str, name: str) -> tuple[str, str]:
    return button(lang, "continue_button", "pr", workspace_path=workspace_path, name=name,
                  run=_current_run(workspace_path))


def gate_buttons(lang: str, workspace_path: str, name: str, gate: str, node_id: str) -> list[tuple[str, str]]:
    args = {"workspace_path": workspace_path, "name": name, "gate": gate, "node_id": node_id,
            "run": _current_run(workspace_path)}
    return [button(lang, "gate_pass_button", "gp", **args), button(lang, "gate_reject_button", "gj", **args)]


@action("pr")
async def _pipeline_resume(manager: "ChannelManager", msg: "InboundMessage", args: dict[str, Any], lang: str) -> bool | None:
    """Carry on from where the run stopped, as pipeline_resume does (ui.pipeline.resume);
    only the run the card was about."""
    if await _run_ended(manager, msg, args, lang):
        return True
    reply = await _ui(args["workspace_path"], "ui.pipeline.resume", {"byUser": True})
    if reply.get("ok"):
        await manager._reply(msg, notice_text.text(lang, "pipeline_resumed", name=args["name"]))
        return True
    if _unanswered(reply):
        await manager._reply(msg, notice_text.text(lang, "no_window"))
    else:
        await manager._reply(msg, notice_text.text(lang, "pipeline_not_resumed", name=args["name"]))
    return False


async def _gate(manager: "ChannelManager", msg: "InboundMessage", args: dict[str, Any], lang: str, op: str) -> bool:
    """Pass or send back the gate, as pipeline_gate does; only the gate the card named,
    in the run the card was about."""
    if await _run_ended(manager, msg, args, lang):
        return True
    ui_action = "ui.pipeline.gate_pass" if op == "pass" else "ui.pipeline.gate_reject"
    reply = await _ui(args["workspace_path"], ui_action, {"nodeId": args["node_id"], "byUser": True})
    if reply.get("ok"):
        key = "gate_passed" if op == "pass" else "gate_rejected"
        await manager._reply(msg, notice_text.text(lang, key, gate=args["gate"], name=args["name"]))
        return True
    if _unanswered(reply):
        await manager._reply(msg, notice_text.text(lang, "no_window"))
        return False
    await manager._reply(msg, notice_text.text(lang, "gate_gone", gate=args["gate"]))
    return True


@action("gp")
async def _gate_pass(manager: "ChannelManager", msg: "InboundMessage", args: dict[str, Any], lang: str) -> bool | None:
    return await _gate(manager, msg, args, lang, "pass")


@action("gj")
async def _gate_reject(manager: "ChannelManager", msg: "InboundMessage", args: dict[str, Any], lang: str) -> bool | None:
    return await _gate(manager, msg, args, lang, "reject")


# ── 31: a scheduled job ───────────────────────────────────────────────────

#: The most panes one picker lists.
MAX_PICK = 8


def pick_pane_button(lang: str, job_id: str, name: str, *, enable: bool) -> tuple[str, str]:
    return button(lang, "pick_enable_button" if enable else "pick_pane_button", "sp",
                  job_id=job_id, name=name, enable=enable)


def release_hold_button(lang: str, job_id: str, name: str) -> tuple[str, str]:
    return button(lang, "reenable_button", "se", job_id=job_id, name=name)


async def _job(job_id: str) -> dict[str, Any] | None:
    from .. import scheduler

    return await scheduler.get_service().store.get_job(job_id)


@action("sp")
async def _schedule_pick(manager: "ChannelManager", msg: "InboundMessage", args: dict[str, Any], lang: str) -> bool | None:
    """The panes the job could go to now, its own workspace's first: one button each."""
    from .. import agent_messaging
    from .notice_buttons import REGISTRY

    job = await _job(args["job_id"])
    action_ = (job or {}).get("action") or {}
    if job is None or action_.get("kind") != "message":
        await manager._reply(msg, notice_text.text(lang, "schedule_gone", name=args["name"]))
        return
    target, workspace = str(action_.get("pane_id") or ""), str(action_.get("workspace") or "")
    panes = [p for p in agent_messaging.list_panes() if p.pane_id != target]
    panes.sort(key=lambda p: (p.workspace_path != workspace, p.name))
    if not panes:
        await manager._reply(msg, notice_text.text(lang, "pick_none"))
        return
    buttons = [(clean(p.name), REGISTRY.issue("sx", job_id=args["job_id"], name=args["name"], pane_id=p.pane_id,
                                               pane=clean(p.name), enable=args["enable"])) for p in panes[:MAX_PICK]]
    await manager._reply(msg, notice_text.text(lang, "pick_title", name=args["name"]), buttons)


@action("sx")
async def _schedule_set_pane(manager: "ChannelManager", msg: "InboundMessage", args: dict[str, Any], lang: str) -> bool | None:
    """Point the job at the pane picked (SchedulerService.upsert, as the Schedule panel's
    Rebind does), and enable it again when the card was about a disabled job."""
    from .. import agent_messaging, scheduler

    job = await _job(args["job_id"])
    action_ = (job or {}).get("action") or {}
    pane = agent_messaging.current(args["pane_id"])
    if job is None or action_.get("kind") != "message":
        await manager._reply(msg, notice_text.text(lang, "schedule_gone", name=args["name"]))
        return REFUSED
    if pane is None:
        await manager._reply(msg, notice_text.text(lang, "pick_pane_gone", pane=args["pane"]),
                             [pick_pane_button(lang, args["job_id"], args["name"], enable=args["enable"])])
        return REFUSED
    service = scheduler.get_service()
    answer = await service.upsert({"id": args["job_id"], "action": {
        "kind": "message", "workspace": pane.workspace_path, "pane_id": pane.pane_id, "pane_name": pane.name,
        "text": action_.get("text") or "",
    }}, scheduler.USER)
    if answer.get("ok") and args["enable"]:
        answer = await service.set_enabled(args["job_id"], True, scheduler.USER)
    if not answer.get("ok"):
        await manager._reply(msg, notice_text.text(lang, "schedule_not_changed", name=args["name"]))
        return
    key = "picked_enabled" if args["enable"] else "picked"
    await manager._reply(msg, notice_text.text(lang, key, name=args["name"], pane=pane.name))
    return True


@action("se")
async def _schedule_release(manager: "ChannelManager", msg: "InboundMessage", args: dict[str, Any], lang: str) -> bool | None:
    """Lift a runaway hold now (SchedulerService.release_hold)."""
    from .. import scheduler

    answer = await scheduler.get_service().release_hold(args["job_id"], scheduler.USER)
    if not answer.get("ok"):
        await manager._reply(msg, notice_text.text(lang, "schedule_gone", name=args["name"]))
        return
    await manager._reply(msg, notice_text.text(lang, "reenabled", name=args["name"]))
    return True


# ── 32: a webhook paused for a flood ──────────────────────────────────────


def reopen_button(lang: str, trigger_id: str, name: str) -> tuple[str, str]:
    return button(lang, "reopen_button", "wr", trigger_id=trigger_id, name=name)


@action("wr")
async def _webhook_reopen(manager: "ChannelManager", msg: "InboundMessage", args: dict[str, Any], lang: str) -> bool | None:
    """Turn the trigger back on through the window switch's own checks (webhook_ws.set_trigger_enabled):
    a pipeline it may start. The press is the weak-key acknowledgement the
    card asked for. A check that fails says what is missing, with the button again."""
    from .. import webhook_ws

    refused = await webhook_ws.set_trigger_enabled(args["trigger_id"], True, weak_key_acknowledged=True)
    if refused is None:
        await manager._reply(msg, notice_text.text(lang, "webhook_reopened", name=args["name"]))
        return True
    code, _message, details = refused
    if code == "NOT_FOUND":
        await manager._reply(msg, notice_text.text(lang, "webhook_gone", name=args["name"]))
        return REFUSED
    reason = str(details.get("reason") or "")
    key = (f"webhook_{reason.replace('-', '_')}" if reason in ("pipeline-missing", "vendor-refused", "no-gate")
           else "failed")
    # The answer carries a new Reopen: the pressed one is spent, so one card has one live button.
    await manager._reply(msg, notice_text.text(lang, key), [reopen_button(lang, args["trigger_id"], args["name"])])
    return REFUSED


# ── 33: a plugin acting unusually ─────────────────────────────────────────

#: R4's byte-sized items; cpu is in cores, processes a count.
_BYTES = {"memory", "disk", "stdoutPending"}


def _size(n: float) -> str:
    for unit, scale in (("GB", 1 << 30), ("MB", 1 << 20), ("KB", 1 << 10)):
        if n >= scale:
            return f"{n / scale:.1f} {unit}"
    return f"{int(n)} B"


def _number(n: float) -> str:
    return str(int(n)) if float(n).is_integer() else f"{n:.1f}"


def pause_measure(lang: str, rule: str, value: float, threshold: float, detail: str) -> str:
    """What tripped the rule, as a number against its threshold (or the host it reached)."""
    if rule == "R2":
        return notice_text.text(lang, "plugin_measure_host", host=detail)
    known = {"toolCalls", "capabilityCalls", "failures", "restarts", "notifications",
             "memory", "disk", "stdoutPending", "cpu", "processes"}
    fmt = _size if detail in _BYTES else _number
    key = f"plugin_measure_{detail}" if detail in known else "plugin_measure_other"
    return notice_text.text(lang, key, value=fmt(value), threshold=fmt(threshold))


def disable_plugin_button(lang: str, plugin_id: str) -> tuple[str, str]:
    return button(lang, "disable_plugin_button", "pd", plugin_id=plugin_id)


def resume_plugin_button(lang: str, plugin_id: str) -> tuple[str, str]:
    return button(lang, "resume_button", "pu", plugin_id=plugin_id)


@action("pu")
async def _plugin_resume(manager: "ChannelManager", msg: "InboundMessage", args: dict[str, Any], lang: str) -> bool | None:
    """Enable a plugin the user stopped: the Host's Extensions switch, the user's own."""
    from ..plugins import plugin_stop

    plugin_id = args["plugin_id"]
    answer = await plugin_stop.ask_host("resume", plugin_id)
    if answer is None:
        await manager._reply(msg, notice_text.text(lang, "no_window"))
    elif answer.get("ok"):
        await manager._reply(msg, notice_text.text(lang, "plugin_resumed", id=plugin_id))
        return True
    elif answer.get("error_code") == "NOT_INSTALLED":
        await manager._reply(msg, notice_text.text(lang, "plugin_not_installed", id=plugin_id))
        return REFUSED
    else:
        # A new Enable comes with the answer: the pressed one is spent.
        await manager._reply(msg, notice_text.text(lang, "plugin_resume_failed", id=plugin_id),
                             [resume_plugin_button(lang, plugin_id)])
        return REFUSED
    return None


@action("pd")
async def _plugin_disable(manager: "ChannelManager", msg: "InboundMessage", args: dict[str, Any], lang: str) -> bool | None:
    """Stop the plugin, as ``/plugins stop <id>`` does (the user's own, from the chat)."""
    from ..plugins import plugin_stop

    plugin_id = args["plugin_id"]
    answer = await plugin_stop.ask_host("stop", plugin_id)
    if answer is None:
        await manager._reply(msg, notice_text.text(lang, "no_window"))
        return None
    if answer.get("ok"):
        key = "plugins_stopped" if answer.get("changed") is True else "plugins_already_stopped"
        await manager._reply(msg, quick_menu.text(lang, key, id=clean(plugin_id)), [resume_plugin_button(lang, plugin_id)])
        return True
    if answer.get("error_code") == "NOT_INSTALLED":
        await manager._reply(msg, notice_text.text(lang, "plugin_not_installed", id=plugin_id))
    else:
        # A new Disable comes with the answer: the pressed one is spent.
        await manager._reply(msg, notice_text.text(lang, "plugin_disable_failed", id=plugin_id),
                             [disable_plugin_button(lang, plugin_id)])
    return REFUSED
