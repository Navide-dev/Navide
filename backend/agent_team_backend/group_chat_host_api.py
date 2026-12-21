"""Plugin Host API over Navide's group chats (`groupChat.*`, API 1.6.0).

Backs the public `groupChat.*` capabilities and the `group-chat` Bridge port.
The Electron Host has already checked the Manifest, the user Grant and the
agent Execution Policy; it supplies the plugin id and the workspace from the
plugin's runtime binding, never from the plugin's request. A plugin reaches
only the chats it created in that workspace: any other chat id answers
NOT_FOUND, so a plugin cannot tell whether it exists.

The plugin is its chats' commander ("plugin:<id>" in the engine). Answers are
fixed allowlist projections; a member's private brief is never returned.

Events: the engine's ``plugin_events`` hook sends each groupChat.* event as a
``plugins.host_event`` frame naming the owning plugin; the Host gives it to
that plugin's views only. ``plugin_online`` answers from the Host's
``plugins.group_chat.presence`` reports: the plugins with a live view that
would receive groupChat events, and the workspaces those views are bound to.
A plugin moderates a chat only from a view in that chat's workspace.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from .group_chat_engine import PLUGIN_PREFIX, GroupChatEngine
from .group_chat_store import USER_SENDER, GroupChatInvalid, GroupChatNotFound, _message, _row, one_line
from .ipc import make_error, make_event, make_response

log = logging.getLogger(__name__)

OPERATIONS = frozenset({
    "create", "get", "set_members", "delete", "set_private_brief", "read", "say",
    "moderate_start", "moderate_next", "moderate_converge", "moderate_end",
    "intervene", "summary", "open",
})

MAX_NAME = 64
MAX_MEMBERS = 32
MAX_ID = 256
MAX_TEXT = 20_000
MAX_TOPIC = 500
MAX_READ = 100
DEFAULT_READ = 50
MAX_ROUNDS = 100
MAX_WORD_LIMIT = 2000

#: The window event asking the main windows to show a chat (groupChat.open).
OPEN_EVENT = "group_chat.open_requested"

#: Plugin id -> the workspaces where the Host last reported a live view of it
#: taking groupChat events.
_online: dict[str, frozenset[str]] = {}


class GroupChatApiError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _bad(message: str) -> GroupChatApiError:
    return GroupChatApiError("INVALID_ARGUMENT", message)


_NOT_FOUND = "no such group chat"


# ── validation ──────────────────────────────────────────────────────────────


def _keys(args: dict[str, Any], required: tuple[str, ...], optional: tuple[str, ...] = ()) -> None:
    missing = [k for k in required if k not in args]
    extra = set(args) - set(required) - set(optional)
    if missing or extra:
        raise _bad(f"arguments must be {', '.join(required + optional)}")


def _text(value: Any, name: str, limit: int, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or len(value) > limit or (not allow_empty and not value.strip()):
        raise _bad(f"{name} must be a {'' if allow_empty else 'non-empty '}string of at most {limit} characters")
    return value


def _id(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value or len(value) > MAX_ID:
        raise _bad(f"{name} must be a non-empty string")
    return value


def _int(value: Any, name: str, low: int, high: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise _bad(f"{name} must be an integer {low}..{high}")
    return value


def _ids(value: Any, name: str, *, allow_user: bool = False) -> list[str]:
    limit = MAX_MEMBERS + (1 if allow_user else 0)
    if not isinstance(value, list) or not 1 <= len(value) <= limit:
        raise _bad(f"{name} must be a list of 1..{limit} pane ids")
    out = [item if allow_user and item == USER_SENDER else _id(item, name) for item in value]
    if not allow_user and len(set(out)) != len(out):
        raise _bad(f"{name} must not repeat a pane")
    return out


def _norm(path: str) -> str:
    return (path or "").rstrip("/") or (path or "")


# ── engine wiring ───────────────────────────────────────────────────────────


async def _send_event(plugin_id: str, event: str, payload: dict[str, Any]) -> None:
    """engine.plugin_events: to the owning plugin's views in the chat's workspace."""
    from . import plugin_host_events

    eng = _engine_unwired()
    try:
        chat = await asyncio.to_thread(eng.store.get, str(payload.get("chatId") or ""))
    except GroupChatNotFound:
        return
    if not chat.owner_plugin or chat.owner_plugin != plugin_id:
        return
    plugin_host_events.emit_group_chat(event, chat.workspace, plugin_id, payload)


def plugin_online(plugin_id: str, workspace: str) -> bool:
    """engine.plugin_online: the Host reported a live view of the plugin in ``workspace``."""
    return _norm(workspace) in _online.get(plugin_id, frozenset())


def _engine_unwired() -> GroupChatEngine:
    from . import group_chat_ws

    return group_chat_ws.engine()


def engine() -> GroupChatEngine:
    """The app's group chat engine with the plugin hooks installed."""
    eng = _engine_unwired()
    if eng.plugin_events is not _send_event:
        eng.plugin_events = _send_event
    if eng.plugin_online is not plugin_online:
        eng.plugin_online = plugin_online
    return eng


# ── projections ─────────────────────────────────────────────────────────────


def _sender_type(sender: str) -> str:
    if sender == USER_SENDER:
        return "user"
    if not sender:
        return "system"
    return "plugin" if sender.startswith(PLUGIN_PREFIX) else "pane"


def _bound_to_channel(chat_id: str) -> bool:
    from . import channels

    manager = channels.get_manager()
    if manager is None:
        return False
    try:
        return manager.group_chats.binding_of(chat_id) is not None
    except Exception:  # noqa: BLE001 — no channel store: not mirrored
        return False


async def _chat_info(eng: GroupChatEngine, chat_id: str) -> dict[str, Any]:
    view = await eng.view(chat_id)
    seg = view.get("segment")
    return {
        "chatId": view["id"],
        "name": view["name"],
        "members": [{
            "paneId": m["pane_id"],
            "name": str(m.get("name") or ""),
            "online": bool(m.get("online")),
            "hasBrief": bool(m.get("has_brief")),
        } for m in view["members"]],
        "segment": None if not seg else {
            "segmentId": seg["id"],
            "topic": seg["topic"],
            "order": list(seg["order"]),
            "turn": int(seg["turn"]),
            "round": int(seg["round"]),
            "state": seg["state"],
            "maxRounds": int(seg["max_rounds"]),
            "wordLimit": int(seg["word_limit"]),
        },
        "boundToChannel": await asyncio.to_thread(_bound_to_channel, chat_id),
        "maxRounds": int(view["max_rounds"]),
        "budgetPerHour": int(view["budget_per_hour"]),
        "createdAt": int(view["created_at"]),
    }


def _read_messages(eng: GroupChatEngine, chat_id: str, after_seq: int, limit: int) -> list[dict[str, Any]]:
    """The oldest ``limit`` messages after ``after_seq`` (store.messages keeps
    the newest, which would skip some for a caller catching up)."""
    with eng.store.db.transaction() as cur:
        rows = cur.execute(
            "SELECT * FROM group_chat_messages WHERE chat_id = ? AND seq > ? ORDER BY seq LIMIT ?",
            (chat_id, int(after_seq), int(limit)),
        ).fetchall()
        messages = [_message(_row(r, cur)) for r in rows]
    return [{
        "seq": m.seq,
        "kind": m.kind,
        "senderType": _sender_type(m.sender),
        "sender": m.sender,
        "senderName": m.sender_name,
        "text": m.text,
        "segmentId": m.segment_id,
        "createdAt": int(m.created_at),
    } for m in messages]


# ── operations ──────────────────────────────────────────────────────────────


def _reserved_names() -> frozenset[str]:
    from .channels.group_chat_bridge import STRINGS

    names = {"你（使用者）", "使用者", "系統", "user", "you", "system"}
    for strings in STRINGS.values():
        names.update((strings["you"], strings["system"]))
    return frozenset(n.casefold() for n in names)


def _speaker_name(plugin_name: str, plugin_id: str) -> str:
    """The name a plugin's line is stored under: one line, and the plugin's id
    when its name is empty or one of the user's or the system's labels."""
    name = one_line(plugin_name)
    return plugin_id if not name or name.casefold() in _reserved_names() else name



def _check_workspace_members(members: list[str], workspace: str) -> list[str]:
    """Panes of the bound workspace only, as the window's own checks see them."""
    from . import group_chat_ws

    checked = group_chat_ws._check_members(members)
    for pane_id in checked:
        info = group_chat_ws._pane_info(pane_id) or {}
        if _norm(str(info.get("workspace") or "")) != _norm(workspace):
            raise _bad(f"no such pane in this workspace: {pane_id}")
    return checked


async def _owned(eng: GroupChatEngine, plugin_id: str, workspace: str, chat_id: str) -> Any:
    """The chat, when this plugin created it in this workspace; else NOT_FOUND."""
    try:
        chat = await asyncio.to_thread(eng.store.get, chat_id)
    except GroupChatNotFound:
        raise GroupChatApiError("NOT_FOUND", _NOT_FOUND) from None
    if chat.owner_plugin != plugin_id or _norm(chat.workspace) != _norm(workspace):
        raise GroupChatApiError("NOT_FOUND", _NOT_FOUND)
    return chat


async def _member_ids(eng: GroupChatEngine, chat_id: str) -> list[str]:
    return [m.pane_id for m in await eng.members(chat_id)]


async def run(plugin_id: str, plugin_name: str, workspace: str, operation: str,
              args: dict[str, Any]) -> dict[str, Any]:
    """One operation for ``plugin_id`` (from the Host binding) at ``workspace``."""
    if operation not in OPERATIONS:
        raise GroupChatApiError("METHOD_NOT_FOUND", f"unknown groupChat operation {operation!r}")
    eng = engine()
    who = PLUGIN_PREFIX + plugin_id
    try:
        return await _run(eng, plugin_id, plugin_name, who, workspace, operation, args)
    except GroupChatNotFound:
        raise GroupChatApiError("NOT_FOUND", _NOT_FOUND) from None
    except (GroupChatInvalid, ValueError, TypeError) as err:
        raise _bad(str(err)) from None


async def _run(eng: GroupChatEngine, plugin_id: str, plugin_name: str, who: str, workspace: str,
               operation: str, args: dict[str, Any]) -> dict[str, Any]:
    if operation == "create":
        _keys(args, ("name", "members"), ("maxRounds", "budgetPerHour", "quiet"))
        name = _text(args["name"], "name", MAX_NAME)
        members = await asyncio.to_thread(_check_workspace_members, _ids(args["members"], "members"), workspace)
        settings: dict[str, Any] = {"workspace": workspace}
        if "maxRounds" in args:
            settings["max_rounds"] = _int(args["maxRounds"], "maxRounds", 0, MAX_ROUNDS)
        if "budgetPerHour" in args:
            settings["budget_per_hour"] = _int(args["budgetPerHour"], "budgetPerHour", -1, 10_000_000)
        quiet = args.get("quiet", False)
        if not isinstance(quiet, bool):
            raise _bad("quiet must be a boolean")
        chat = await eng.create_for_plugin(plugin_id, name=name, members=members, **settings)
        if quiet:
            for pane_id in members:
                await asyncio.to_thread(eng.store.set_member, chat.id, pane_id, mode="mention")
        await eng.emit_changed(chat.id)
        return {"chatId": chat.id}

    chat_id = _id(args.get("chatId"), "chatId")
    if operation == "get":
        _keys(args, ("chatId",))
        await _owned(eng, plugin_id, workspace, chat_id)
        return {"chat": await _chat_info(eng, chat_id)}
    if operation == "set_members":
        _keys(args, ("chatId", "members"))
        await _owned(eng, plugin_id, workspace, chat_id)
        wanted = await asyncio.to_thread(_check_workspace_members, _ids(args["members"], "members"), workspace)
        current = await _member_ids(eng, chat_id)
        for pane_id in wanted:
            if pane_id not in current:
                await asyncio.to_thread(eng.store.add_member, chat_id, pane_id)
        for pane_id in current:
            if pane_id not in wanted:
                await asyncio.to_thread(eng.store.remove_member, chat_id, pane_id)
        await eng.emit_changed(chat_id)
        return {"ok": True}
    if operation == "delete":
        from . import group_chat_ws

        _keys(args, ("chatId",))
        await _owned(eng, plugin_id, workspace, chat_id)
        await group_chat_ws.delete_chat(eng, chat_id)
        await eng.emit_changed(chat_id)
        return {"ok": True}
    if operation == "set_private_brief":
        _keys(args, ("chatId", "paneId", "text"))
        await _owned(eng, plugin_id, workspace, chat_id)
        pane_id = _id(args["paneId"], "paneId")
        text = _text(args["text"], "text", MAX_TEXT, allow_empty=True)
        if pane_id not in await _member_ids(eng, chat_id):
            raise _bad("paneId is not a member of this chat")
        await eng.set_brief(chat_id, who, pane_id, text)
        return {"ok": True}
    if operation == "read":
        _keys(args, ("chatId",), ("afterSeq", "limit"))
        await _owned(eng, plugin_id, workspace, chat_id)
        after = _int(args.get("afterSeq", 0), "afterSeq", 0, 2**53 - 1)
        limit = _int(args.get("limit", DEFAULT_READ), "limit", 1, MAX_READ)
        return {"messages": await asyncio.to_thread(_read_messages, eng, chat_id, after, limit)}
    if operation == "say":
        _keys(args, ("chatId", "text"))
        await _owned(eng, plugin_id, workspace, chat_id)
        msg = await eng.commander_say(chat_id, who, _text(args["text"], "text", MAX_TEXT),
                                   sender_name=_speaker_name(plugin_name, plugin_id))
        return {"seq": msg.seq}
    if operation == "moderate_start":
        _keys(args, ("chatId", "topic", "order"), ("wordLimit", "maxRounds"))
        await _owned(eng, plugin_id, workspace, chat_id)
        topic = _text(args["topic"], "topic", MAX_TOPIC)
        order = _ids(args["order"], "order", allow_user=True)
        members = await _member_ids(eng, chat_id)
        if any(p != USER_SENDER and p not in members for p in order):
            raise _bad("order names a pane that is not a member of this chat")
        seg = await eng.start_segment(
            chat_id, who, topic=topic, order=order, reason="",
            word_limit=_int(args["wordLimit"], "wordLimit", 1, MAX_WORD_LIMIT) if "wordLimit" in args else 0,
            max_rounds=_int(args["maxRounds"], "maxRounds", 0, MAX_ROUNDS) if "maxRounds" in args else 0,
        )
        return {"segmentId": seg.id}
    if operation in ("moderate_next", "moderate_converge"):
        _keys(args, ("chatId",), ("reason",))
        await _owned(eng, plugin_id, workspace, chat_id)
        reason = _text(args.get("reason", ""), "reason", MAX_TOPIC, allow_empty=True)
        if operation == "moderate_next":
            await eng.next_turn(chat_id, who, reason)
        else:
            await eng.converge(chat_id, who, reason)
        return {"ok": True}
    if operation == "moderate_end":
        _keys(args, ("chatId", "conclusion"))
        await _owned(eng, plugin_id, workspace, chat_id)
        await eng.end_segment(chat_id, who, _text(args["conclusion"], "conclusion", MAX_TEXT), "")
        return {"ok": True}
    if operation == "intervene":
        _keys(args, ("chatId", "text"), ("to",))
        await _owned(eng, plugin_id, workspace, chat_id)
        text = _text(args["text"], "text", MAX_TEXT)
        to = _id(args["to"], "to") if "to" in args else ""
        if to and to not in await _member_ids(eng, chat_id):
            raise _bad("to is not a member of this chat")
        _msg, delivered = await eng.intervene_detail(chat_id, who, text, "", to=to)
        return {"deliveredTo": list(delivered)}
    if operation == "summary":
        _keys(args, ("chatId", "text"))
        await _owned(eng, plugin_id, workspace, chat_id)
        await eng.commander_summary(chat_id, who, _text(args["text"], "text", MAX_TEXT),
                                     sender_name=_speaker_name(plugin_name, plugin_id))
        return {"ok": True}
    # open
    from . import app

    _keys(args, ("chatId",))
    await _owned(eng, plugin_id, workspace, chat_id)
    await app.broadcast_main_windows(make_event(OPEN_EVENT, {"chat_id": chat_id}))
    return {"ok": True}


# ── presence ────────────────────────────────────────────────────────────────


async def set_online(plugins: dict[str, set[str]]) -> None:
    """The Host's report: which plugins now have a live view for groupChat
    events, in which workspaces. The chats a plugin moderates are checked at
    once (not on the next tick), so a plugin back in time is asked for a
    pending conclusion."""
    global _online
    report = {pid: frozenset(_norm(w) for w in paths) for pid, paths in plugins.items() if paths}
    changed = {pid for pid in set(report) | set(_online) if report.get(pid) != _online.get(pid)}
    _online = report
    if not changed:
        return
    eng = engine()
    for chat in await asyncio.to_thread(eng.store.list):
        if chat.commander_kind == "plugin" and chat.commander_ref in changed:
            try:
                await eng.check_commander(chat.id)
            except Exception:  # noqa: BLE001 — one chat must not stop the others
                log.exception("group chat %s: commander check failed", chat.id)


# ── WS handlers (Host-authenticated only) ───────────────────────────────────


async def _refuse_unless_host(session: Any, msg_id: str, msg_type: str) -> bool:
    if getattr(session, "host_authenticated", False):
        return False
    await session.send_json(make_error(msg_id, msg_type, "UNAUTHORIZED", "Host session is not authenticated"))
    return True


def _str(value: Any, limit: int) -> bool:
    return isinstance(value, str) and bool(value.strip()) and len(value) <= limit


async def group_chat_public(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """One plugin `groupChat.*` call. The Host sends the plugin id, its name
    and the workspace from the plugin's binding."""
    if await _refuse_unless_host(session, msg_id, msg_type):
        return
    if (
        not isinstance(payload, dict)
        or set(payload) != {"plugin_id", "plugin_name", "workspace_path", "operation", "arguments"}
        or not _str(payload.get("plugin_id"), MAX_ID)
        or not isinstance(payload.get("plugin_name"), str) or len(payload["plugin_name"]) > MAX_ID
        or not _str(payload.get("workspace_path"), 4096)
        or payload.get("operation") not in OPERATIONS
        or not isinstance(payload.get("arguments"), dict)
    ):
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", f"{msg_type} is malformed"))
        return
    try:
        result = await run(payload["plugin_id"], payload["plugin_name"], payload["workspace_path"],
                           payload["operation"], payload["arguments"])
    except GroupChatApiError as err:
        await session.send_json(make_error(msg_id, msg_type, err.code, str(err)))
        return
    except Exception:  # noqa: BLE001 — never a traceback to a plugin
        log.exception("groupChat.%s failed", payload["operation"])
        await session.send_json(make_error(msg_id, msg_type, "INTERNAL_ERROR", "the group chat call failed"))
        return
    await session.send_json(make_response(msg_id, msg_type, result))


async def group_chat_presence(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """``{plugins: {<plugin id>: [<workspace path>, ...]}}``: every plugin with
    a live view that takes groupChat events and the workspaces those views are
    bound to, sent by the Host whenever that changes and on registration."""
    if await _refuse_unless_host(session, msg_id, msg_type):
        return
    plugins = payload.get("plugins") if isinstance(payload, dict) and set(payload) == {"plugins"} else None
    if (
        not isinstance(plugins, dict) or len(plugins) > 1000
        or not all(
            _str(pid, MAX_ID) and isinstance(paths, list) and len(paths) <= 1000
            and all(_str(p, 4096) for p in paths)
            for pid, paths in plugins.items()
        )
    ):
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", f"{msg_type} is malformed"))
        return
    await set_online({pid: set(paths) for pid, paths in plugins.items()})
    await session.send_json(make_response(msg_id, msg_type, {"ok": True}))


HANDLERS = {
    "groupChat.public": group_chat_public,
    "plugins.group_chat.presence": group_chat_presence,
}
