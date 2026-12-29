"""The change gate's app side: where requests and summaries go, and the main
window's own messages for deciding requests and the scheduler trash.

Only a main window's own WS session can decide a request or restore a job;
an agent reaches Navide through MCP alone and has no such session.
"""

from __future__ import annotations

from typing import Any

from . import browser_return, change_gate, change_gate_text, host_consent, prompt_skills
from .ipc import make_error, make_event, make_response


def install() -> None:
    """Point the gate's hooks at the windows and the chat channels."""
    from . import app, channels

    async def announce(request: dict[str, Any]) -> None:
        await app.broadcast_main_windows(make_event(change_gate.REQUEST_EVENT, with_card(request)))

    async def to_chat(chat_ref: dict[str, Any], request: dict[str, Any]) -> bool:
        manager = channels.get_manager()
        return manager is not None and await manager.post_change_request(chat_ref, request)

    async def summary(chat_ref: dict[str, Any], text: str, items: list[dict[str, Any]]) -> None:
        manager = channels.get_manager()
        if manager is not None:
            await manager.post_change_summary(chat_ref, text, items)

    async def window(payload: dict[str, Any]) -> None:
        await app.broadcast_main_windows(make_event(change_gate.EXECUTED_EVENT, with_text(payload)))

    change_gate.announce_request = announce
    change_gate.post_request_to_chat = to_chat
    change_gate.post_summary_to_chat = summary
    async def user_chat(actor: dict[str, Any], prefer: dict[str, Any] | None) -> dict[str, Any] | None:
        manager = channels.get_manager()
        return await manager.find_change_chat(actor, prefer) if manager is not None else None

    def main_bot(chat_ref: dict[str, Any]) -> str:
        manager = channels.get_manager()
        return manager.main_bot_name(chat_ref) if manager is not None else ""

    async def requester(pane_id: str, text: str) -> None:
        from .mcp_server import server as core

        await core._send(core._Caller(kind="host"), "", text, pane_id=pane_id, open_target=True, notice=True)

    async def notice(chat_ref: dict[str, Any], request: dict[str, Any]) -> None:
        manager = channels.get_manager()
        if manager is not None:
            await manager.post_window_notice(chat_ref, request)

    change_gate.notify_window = window
    change_gate.find_user_chat = user_chat
    change_gate.main_bot_name = main_bot
    change_gate.post_notice_to_chat = notice
    change_gate.notify_requester = requester


def _every_language(word: Any) -> dict[str, Any]:
    """``word(lang)`` for every App language, keyed by the renderer's locale
    code, plus "en" (the English one) for a window from before there were more."""
    out = {lang: word(lang) for lang in prompt_skills.LANGUAGES}
    return {**out, "en": out["en-US"]}


def with_card(request: dict[str, Any]) -> dict[str, Any]:
    """A request as a window receives it: with the confirmation card in the
    chat card's own words, in every App language."""
    return {**request, "card": _every_language(lambda lang: change_gate_text.window_card(request, lang))}


def with_text(payload: dict[str, Any]) -> dict[str, Any]:
    """A summary as a window receives it: in the chat summary's own words, in
    every App language."""
    return {**payload, "text": _every_language(lambda lang: change_gate_text.summary_text(payload, lang))}


async def _main_only(session: Any, msg_id: str, msg_type: str) -> bool:
    from . import app

    if app.is_main_window(session):
        return True
    await session.send_json(make_error(msg_id, msg_type, "FORBIDDEN", "only a Navide main window can do this"))
    return False


async def ws_request_list(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    if not await _main_only(session, msg_id, msg_type):
        return
    items = [with_card(rec.public(window=True)) for rec in change_gate.requests.pending() if rec.window]
    await session.send_json(make_response(msg_id, msg_type, {"ok": True, "requests": items}))


async def ws_request_decide(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """{request_id, approve, selected?: [item id]} — selected limits an
    approval to the ticked items; left out, every item is approved."""
    if not await _main_only(session, msg_id, msg_type):
        return
    selected = payload.get("selected")
    result = await change_gate.decide(
        str(payload.get("request_id") or ""), payload.get("approve") is True,
        [str(i) for i in selected] if isinstance(selected, list) else None, decided_by="desktop",
    )
    await session.send_json(make_response(msg_id, msg_type, result))


async def ws_trash_list(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    from . import scheduler

    if not await _main_only(session, msg_id, msg_type):
        return
    jobs = await scheduler.get_service().trashed()
    await session.send_json(make_response(msg_id, msg_type, {"ok": True, "trash": jobs}))


async def ws_trash_restore(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    from . import scheduler

    if not await _main_only(session, msg_id, msg_type):
        return
    result = await scheduler.get_service().restore(str(payload.get("id") or ""))
    if result.get("ok"):
        await scheduler.broadcast_changed()
    await session.send_json(make_response(msg_id, msg_type, result))


async def ws_prompt_card(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """{pane_id, lang, subject?} -> {ok: true, card: <prompt_action.describe dict> | null}:
    the pane's awaiting permission prompt as its card words it (channels/prompt_action);
    with subject, only when the prompt summed up contains it."""
    from .channels import prompt_action

    if not await _main_only(session, msg_id, msg_type):
        return
    subject = payload.get("subject")
    card = await prompt_action.pane_card(str(payload.get("pane_id") or ""), str(payload.get("lang") or ""),
                                         subject if isinstance(subject, str) else None)
    await session.send_json(make_response(msg_id, msg_type, {"ok": True, "card": card}))


HANDLERS = {
    host_consent.ASK_EVENT: host_consent.ws_ask,
    host_consent.WITHDRAW: host_consent.ws_withdraw,
    browser_return.RETURNED: browser_return.ws_returned,
    "change_gate.request.list": ws_request_list,
    "change_gate.request.decide": ws_request_decide,
    "scheduler.trash.list": ws_trash_list,
    "scheduler.trash.restore": ws_trash_restore,
    # The Formatted view's permission card (RichPromptCard), from the window alone.
    "pane.prompt_card": ws_prompt_card,
}
