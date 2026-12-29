"""The window's group_chat.* messages, and the engine's runtime wiring.

Creating, changing and deleting a group chat, and the user's own posts, are
the user's to do in a Navide main window: those messages are refused from any
other session (a plugin, editor or other WS client). An agent asks for the
same changes through the ``group_chat_*`` MCP tools (mcp_server.gated_admin_tools),
which the user confirms. Members speak through the ``group_*`` MCP tools
(mcp_server.server), which act as the calling pane only.

Events, sent to every main window:

- ``group_chat.message`` ``{chat_id, message}`` - a new message in a chat;
- ``group_chat.changed`` ``{chat_id, chat}`` - settings, members, summary,
  budget or segment changed; ``chat`` is None once deleted;
- ``group_chat.budget_spent`` ``{chat_id}`` - the hourly budget ran out;
- ``group_chat.commander_offline`` ``{chat_id}`` - the commander went offline
  in a chat set to ask the user for another one.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable

from .group_chat_engine import GroupChatEngine, Seams
from .group_chat_store import (
    DEFAULT_BUDGET_PER_HOUR, DEFAULT_MAX_ROUNDS, GroupChatInvalid, GroupChatNotFound, GroupChatStore,
)
from .ipc import make_error, make_event, make_response

log = logging.getLogger("agent_team_backend.group_chat_ws")

TICK_S = 30.0
_TERMINAL_AGENT = "terminal"

_ENGINE: GroupChatEngine | None = None
_TICKER: asyncio.Task[None] | None = None
#: Called with every event the engine emits, after the main windows have it (the
#: channels bridge mirrors a bound chat's messages). Sync; must never raise.
event_listeners: list[Callable[[dict[str, Any]], None]] = []


# ── runtime seams ──────────────────────────────────────────────────────────


def _pane_info(pane_id: str) -> dict[str, Any] | None:
    from . import agent_messaging

    pane = agent_messaging.current(pane_id) if pane_id else None
    if pane is None:
        return None
    return {
        "name": pane.name,
        # A restore placeholder has no CLI behind it: only an @-mention opens it (_open).
        "online": not pane.offline and pane.realized,
        "placeholder": not pane.offline and not pane.realized,
        "agent_key": pane.agent_key,
        "workspace": pane.workspace_path,
    }


def _alias(pane_id: str) -> str:
    from . import agent_messaging

    return agent_messaging.resolve_alias(pane_id)


def _commander_pane(commander_id: str) -> str:
    from . import commander_service

    try:
        body = commander_service.current().body(commander_id)
    except Exception:  # noqa: BLE001 — an archived or missing commander has no body
        return ""
    return body.pane_id if body is not None else ""


async def _deliver(pane_id: str, text: str, from_display: str, *, plugin: str = "") -> dict[str, Any]:
    """``plugin``: the chat is that plugin's, so the text marks the pane as
    holding plugin content, as aiCli.openAgents and aiCli.dispatch do."""
    from . import agent_messaging
    from .mcp_server import server as mcp
    from .mcp_server.plugin_agent_tools import TAINT_SOURCE as PLUGIN_TAINT_SOURCE

    res = agent_messaging.resolve_pane_id("", pane_id)
    if res.pane is None:
        return {"ok": False, "error": res.error or "pane is gone"}
    target = res.pane
    if target.agent_key == _TERMINAL_AGENT:
        return {"ok": False, "error": "a plain terminal is not a chat member"}
    refused = mcp._login_pane_input_refusal(target.pane_id, target.name)
    if refused is not None:
        return refused
    msg_key = await mcp._dispatch_delivery(
        target, text, caller=mcp._Caller(kind="host"), me="", cross_workspace=res.cross_workspace,
        from_display=from_display,
        taint_detail=(f"group chat message ({from_display}) from Navide plugin {plugin}" if plugin
                      else f"group chat message ({from_display})"),
        **({"taint_source": PLUGIN_TAINT_SOURCE} if plugin else {}),
    )
    return {"ok": True, "msg_key": msg_key, "pane_id": target.pane_id}


async def _open(pane_id: str, by_user: bool = False) -> bool:
    """Open an @-mentioned restore placeholder the way cli_send opens one: queued
    behind the window's starting limit with the other opens for messages. ``by_user``:
    the user named it, so it opens also while another pane runs its conversation."""
    from . import agent_messaging
    from .mcp_server import server as mcp

    pane = agent_messaging.current(pane_id)
    if pane is None:
        return False
    if pane.realized:
        return True
    opened = await mcp._open_placeholder(pane, throttle=True, **({"even_if_running": True} if by_user else {}))
    return bool(opened["ok"])


async def _delivered(msg_key: str, timeout: float) -> str:
    from .mcp_server import server as mcp

    await mcp._await_delivery(msg_key, timeout)
    entry = mcp._mcp_message_status.get(msg_key)
    return str(entry["status"]) if entry else "unknown"


async def _emit(event: dict[str, Any]) -> None:
    from . import app

    body = dict(event)
    kind = str(body.pop("type"))
    await app.broadcast_main_windows(make_event(kind, body))
    for listener in list(event_listeners):
        try:
            listener(event)
        except Exception:  # noqa: BLE001 — a listener never breaks the chat
            log.exception("group chat event listener failed")


def engine() -> GroupChatEngine:
    """The engine over the app's database, started (listeners, ticker) on first use."""
    global _ENGINE, _TICKER
    if _ENGINE is None:
        from . import app

        _ENGINE = GroupChatEngine(GroupChatStore(app.database), Seams(
            deliver=_deliver, delivered=_delivered, pane=_pane_info, alias=_alias,
            commander_pane=_commander_pane, emit=_emit, open=_open,
        ))
        app.pane_activity_listeners.append(_ENGINE.on_pane_activity)
        app.hook_reply_listeners.append(_ENGINE.on_hook_reply)
        try:
            _TICKER = asyncio.get_running_loop().create_task(_tick_loop(), name="group-chat-tick")
        except RuntimeError:
            _TICKER = None
    return _ENGINE


def configure(value: GroupChatEngine | None) -> None:
    """Tests: install an engine (or clear it) without the app's wiring."""
    global _ENGINE
    _ENGINE = value


async def _tick_loop() -> None:
    while True:
        await asyncio.sleep(TICK_S)
        eng = _ENGINE
        if eng is None:
            return
        try:
            await eng.tick()
        except Exception:  # noqa: BLE001 — the ticker must survive one bad chat
            log.exception("group chat tick failed")


# ── handlers ───────────────────────────────────────────────────────────────


def _main_window(session: Any) -> bool:
    from . import app

    return app.is_main_window(session)


async def _refuse_unless_main(session: Any, msg_id: str, msg_type: str) -> bool:
    if _main_window(session):
        return False
    await session.send_json(make_error(msg_id, msg_type, "FORBIDDEN", "only a Navide main window may do this"))
    return True


async def _guard(session: Any, msg_id: str, msg_type: str, coro: Any) -> Any:
    try:
        return await coro
    except GroupChatNotFound:
        await session.send_json(make_error(msg_id, msg_type, "NOT_FOUND", "no such group chat"))
    except (GroupChatInvalid, TypeError, ValueError) as err:
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", str(err)))
    return None


def _check_members(members: Any) -> list[str]:
    if not isinstance(members, list) or not members:
        raise GroupChatInvalid("a group chat needs at least one member")
    out = []
    for pane_id in members:
        info = _pane_info(str(pane_id or ""))
        if info is None:
            raise GroupChatInvalid(f"no such pane: {pane_id}")
        if info["agent_key"] == _TERMINAL_AGENT:
            raise GroupChatInvalid("a plain terminal cannot join a group chat")
        out.append(str(pane_id))
    return out


async def group_chat_list(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    if await _refuse_unless_main(session, msg_id, msg_type):
        return
    eng = engine()
    chats = await asyncio.to_thread(eng.store.list)
    views = [await eng.view(c.id) for c in chats]
    await session.send_json(make_response(msg_id, msg_type, {"chats": views}))


async def group_chat_get(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    if await _refuse_unless_main(session, msg_id, msg_type):
        return
    eng = engine()
    chat_id = str(payload.get("id") or "")

    async def run() -> dict[str, Any]:
        view = await eng.view(chat_id)
        messages = await asyncio.to_thread(eng.store.messages, chat_id, after_seq=int(payload.get("after_seq") or 0),
                                           limit=max(1, min(int(payload.get("limit") or 200), 1000)))
        segments = await asyncio.to_thread(eng.store.segments, chat_id)
        return {"chat": view, "messages": [m.to_dict() for m in messages],
                "segments": [eng.segment_view(s) for s in segments]}

    answer = await _guard(session, msg_id, msg_type, run())
    if answer is not None:
        await session.send_json(make_response(msg_id, msg_type, answer))


async def group_chat_create(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    if await _refuse_unless_main(session, msg_id, msg_type):
        return
    eng = engine()
    view = await _guard(session, msg_id, msg_type, create_chat(eng, payload))
    if view is not None:
        await session.send_json(make_response(msg_id, msg_type, {"chat": view}))
        await eng.emit_changed(view["id"])


async def create_chat(eng: GroupChatEngine, payload: dict) -> dict[str, Any]:
    """Create a chat from group_chat.create's payload; its view. The caller
    emits the change (group_chat.create, group_chat_create)."""
    members = _check_members(payload.get("members"))
    kind = str(payload.get("commander_kind") or "")
    ref = str(payload.get("commander_ref") or "")
    if "commander_kind" not in payload and members:
        # Default: the first member moderates; a commander's body is bound by its commander id.
        kind, ref = _default_commander(members[0])
    chat = await asyncio.to_thread(
        eng.store.create, name=str(payload.get("name") or ""), members=members,
        workspace=str(payload.get("workspace") or ""), commander_kind=kind, commander_ref=ref,
        budget_per_hour=payload.get("budget_per_hour", DEFAULT_BUDGET_PER_HOUR),
        max_rounds=payload.get("max_rounds", DEFAULT_MAX_ROUNDS),
        offline_policy=str(payload.get("offline_policy") or "free"),
        summary_writer=str(payload.get("summary_writer") or ""),
    )
    return await eng.view(chat.id)


def _default_commander(pane_id: str) -> tuple[str, str]:
    from . import commander_service

    try:
        commander_id = commander_service.current().commander_of(pane_id)
        role = commander_service.current().role_of(pane_id)
    except Exception:  # noqa: BLE001
        return "pane", pane_id
    if commander_id and role and role.get("role") == "commander":
        return "commander", commander_id
    return "pane", pane_id


async def group_chat_update(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    if await _refuse_unless_main(session, msg_id, msg_type):
        return
    eng = engine()
    chat_id = str(payload.get("id") or "")
    changes = payload.get("changes")
    if not isinstance(changes, dict):
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", "update needs a changes object"))
        return

    view = await _guard(session, msg_id, msg_type, update_chat(eng, chat_id, changes))
    if view is not None:
        await session.send_json(make_response(msg_id, msg_type, {"chat": view}))
        await eng.emit_changed(chat_id)


async def update_chat(eng: GroupChatEngine, chat_id: str, changes: dict) -> dict[str, Any]:
    """Apply group_chat.update's changes; the chat's view. The caller emits."""
    if changes.get("commander_kind") == "pane":
        ids = [m.pane_id for m in await asyncio.to_thread(eng.store.members, chat_id)]
        if str(changes.get("commander_ref") or "") not in ids:
            raise GroupChatInvalid("a chat-only commander must be a member")
    if "commander_kind" in changes or "commander_ref" in changes:
        chat = await asyncio.to_thread(eng.store.get, chat_id)
        kind = changes.get("commander_kind", chat.commander_kind)
        if kind == "plugin":
            # Only the plugin that created the chat, or the one moderating it
            # now (the same commander saved again), may moderate it.
            ref = str(changes.get("commander_ref", chat.commander_ref) or "")
            current = chat.commander_ref if chat.commander_kind == "plugin" else ""
            if not ref or ref not in (chat.owner_plugin, current):
                raise GroupChatInvalid("only the plugin that created this chat can moderate it")
    await asyncio.to_thread(eng.store.update, chat_id, changes)
    return await eng.view(chat_id)


async def group_chat_delete(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    if await _refuse_unless_main(session, msg_id, msg_type):
        return
    eng = engine()
    chat_id = str(payload.get("id") or "")
    if await _guard(session, msg_id, msg_type, delete_chat(eng, chat_id)) is None:
        return
    await session.send_json(make_response(msg_id, msg_type, {"id": chat_id}))
    await eng.emit_changed(chat_id)


async def delete_chat(eng: GroupChatEngine, chat_id: str) -> bool:
    """Delete a chat and forget its runtime state. The caller emits."""
    await asyncio.to_thread(eng.store.delete, chat_id)
    eng.forget(chat_id)
    return True


async def group_chat_members(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """Add or remove members, or set one member's mode ("all" / "mention")."""
    if await _refuse_unless_main(session, msg_id, msg_type):
        return
    eng = engine()
    chat_id = str(payload.get("id") or "")
    view = await _guard(session, msg_id, msg_type, change_members(eng, chat_id, payload))
    if view is not None:
        await session.send_json(make_response(msg_id, msg_type, {"chat": view}))
        await eng.emit_changed(chat_id)


async def change_members(eng: GroupChatEngine, chat_id: str, payload: dict) -> dict[str, Any]:
    """Apply group_chat.members' add / remove / modes; the chat's view. The caller emits."""
    for pane_id in _check_members(payload.get("add")) if payload.get("add") else []:
        await asyncio.to_thread(eng.store.add_member, chat_id, pane_id)
    for pane_id in payload.get("remove") or []:
        await asyncio.to_thread(eng.store.remove_member, chat_id, str(pane_id))
    modes = payload.get("modes") or {}
    if not isinstance(modes, dict):
        raise GroupChatInvalid("modes must be an object")
    for pane_id, mode in modes.items():
        await asyncio.to_thread(eng.store.set_member, chat_id, str(pane_id), mode=mode, pass_streak=0)
    return await eng.view(chat_id)


async def group_chat_post(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """The user's own message in a chat."""
    if await _refuse_unless_main(session, msg_id, msg_type):
        return
    eng = engine()
    msg = await _guard(session, msg_id, msg_type,
                       eng.post_user(str(payload.get("id") or ""), str(payload.get("text") or "")))
    if msg is not None:
        await session.send_json(make_response(msg_id, msg_type, {"message": msg.to_dict()}))
        await eng.emit_changed(msg.chat_id)


async def group_chat_converge(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """The user's "converge now": posted as the user's own words, which reach the commander."""
    if await _refuse_unless_main(session, msg_id, msg_type):
        return
    eng = engine()
    chat_id = str(payload.get("id") or "")

    async def run() -> bool:
        await eng.user_asks_converge(chat_id)
        return True

    if await _guard(session, msg_id, msg_type, run()) is not None:
        await session.send_json(make_response(msg_id, msg_type, {"id": chat_id}))
        await eng.emit_changed(chat_id)


async def group_chat_pass(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """The user passes their turn in a moderated segment."""
    if await _refuse_unless_main(session, msg_id, msg_type):
        return
    eng = engine()
    msg = await _guard(session, msg_id, msg_type, eng.user_pass(str(payload.get("id") or "")))
    if msg is not None:
        await session.send_json(make_response(msg_id, msg_type, {"message": msg.to_dict()}))


async def group_chat_end_segment(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """The user's "end this segment": closed without a conclusion."""
    if await _refuse_unless_main(session, msg_id, msg_type):
        return
    eng = engine()
    msg = await _guard(session, msg_id, msg_type, eng.end_segment_by_user(str(payload.get("id") or "")))
    if msg is not None:
        await session.send_json(make_response(msg_id, msg_type, {"message": msg.to_dict()}))


async def group_chat_get_brief(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """A member's private brief, for the user who owns the chat."""
    if await _refuse_unless_main(session, msg_id, msg_type):
        return
    eng = engine()

    async def run() -> dict[str, Any]:
        chat_id = str(payload.get("id") or "")
        await asyncio.to_thread(eng.store.get, chat_id)
        return {"text": await asyncio.to_thread(eng.store.brief, chat_id, str(payload.get("pane_id") or ""))}

    answer = await _guard(session, msg_id, msg_type, run())
    if answer is not None:
        await session.send_json(make_response(msg_id, msg_type, answer))


async def save_conclusion_plan(chat_id: str, segment_id: str) -> dict[str, Any]:
    """A segment's conclusion as a finished plan document in the chat's
    workspace, written the way plan_create writes one: through the Plans
    plugin, or the local writer when the Plans Host says it has no route."""
    from .plugins.builtin.navide_plans import plan_tools
    from .mcp_server import server as mcp

    eng = engine()
    chat = await asyncio.to_thread(eng.store.get, chat_id)
    seg = await asyncio.to_thread(eng.store.segment, segment_id)
    if seg.chat_id != chat_id:
        raise GroupChatNotFound(segment_id)
    if seg.state != "ended" or not seg.conclusion:
        raise GroupChatInvalid("only a concluded segment can be saved as a plan")
    if not chat.workspace:
        raise GroupChatInvalid("this chat has no workspace to save the plan in")
    names = " → ".join(eng._name(p) or p for p in seg.order)
    arguments: dict[str, Any] = {
        "name": f"{chat.name}：{seg.topic}"[:120],
        "overview": seg.conclusion,
        "todos": [f"主題：{seg.topic}", f"發言順序：{names}", f"結論：{seg.conclusion}"],
        "stage": "done",
    }
    routed = await plan_tools._host_agent_plan_call(mcp._Caller(kind="host"), chat.workspace, "plans.create",
                                                    arguments)
    if routed is plan_tools._NO_HOST_ROUTE:
        routed = await asyncio.to_thread(plan_tools._create_plan_sync, chat.workspace, arguments["name"],
                                         arguments["overview"], arguments["todos"], "done")
    return {"rel_path": str((routed or {}).get("rel_path") or "")}


async def group_chat_save_conclusion(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """The conclusion card's "save as plan"."""
    if await _refuse_unless_main(session, msg_id, msg_type):
        return
    from .fs_service import FsError

    try:
        answer = await _guard(session, msg_id, msg_type, save_conclusion_plan(
            str(payload.get("id") or ""), str(payload.get("segment_id") or "")))
    except FsError as err:
        # The reason is the Plans route's error code (host_unavailable, ...),
        # which the window turns into its own words.
        await session.send_json(make_error(msg_id, msg_type, "PLAN_FAILED", str(err), {"reason": err.code or ""}))
        return
    if answer is not None:
        await session.send_json(make_response(msg_id, msg_type, answer))


HANDLERS = {
    "group_chat.list": group_chat_list,
    "group_chat.get": group_chat_get,
    "group_chat.create": group_chat_create,
    "group_chat.update": group_chat_update,
    "group_chat.delete": group_chat_delete,
    "group_chat.members": group_chat_members,
    "group_chat.post": group_chat_post,
    "group_chat.converge": group_chat_converge,
    "group_chat.save_conclusion": group_chat_save_conclusion,
    "group_chat.pass": group_chat_pass,
    "group_chat.end_segment": group_chat_end_segment,
    "group_chat.get_brief": group_chat_get_brief,
}
