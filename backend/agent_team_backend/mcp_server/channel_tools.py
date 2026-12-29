"""MCP tools for Navide's chat channels (plan mcp-bot_507912).

Thin wrappers over the channel manager, the same calls the Settings →
Channels page makes over channels.*. Read-only: channels_status (bots and how
each is connected), channels_bindings, channels_chats,
channels_pairing_requests. Direct changes (P1): a link code, binding,
unbinding and verbosity for a pane in the caller's own workspace, renaming and
connecting a bot, turning down a pairing request. Every change is recorded in
agent_window_actions with the caller and announced to the main windows
(channels.agent_action). Approving a person, adding or removing a bot and
binding another workspace's pane stay the user's, in the main window.

A bot credential never leaves the Host: each bot's ``config`` (where its
secret hint lives) is left out, any key named like a credential is dropped,
and text is redacted before it is returned: every secret a running bot has
registered with channels.redact (whatever its platform or shape), a bot-token
URL segment, and anything shaped like a Telegram, Slack or Discord token.

Registered on the core server by the import at the end of server.py.
"""

from __future__ import annotations

import hashlib
import re
import time
from typing import Any

from mcp.server.fastmcp import Context

from ..channels import agent_requests, redact
from ..channels.base import Location
from ..channels.manager import TELEGRAM_DIRECT_KINDS
from ..channels.pairing import normalize_code
from ..channels.registry import PLATFORMS, is_platform
from ..channels.store import DEFAULT_ACCOUNT
from . import server as core
# A module reference, not a name: marketplace_forms imports server, whose tail
# imports this module, so it can still be half-loaded here.
from . import marketplace_forms as _forms

#: Platform credentials as they look in text: a Telegram bot token, Slack
#: bot/app tokens, a Discord bot token.
_CHANNEL_SECRET_TEXT = re.compile(
    r"\d{5,}:[A-Za-z0-9_-]{30,}"
    r"|\bxox[a-z]-[A-Za-z0-9-]{10,}|\bxapp-[A-Za-z0-9-]{10,}"
    r"|\b[MNO][A-Za-z0-9_-]{23,}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27,}"
)
_READ_ONLY_NOTE = (
    "Read-only. channels_link_code, channels_bind and channels_unbind link chats and bind panes in "
    "your own workspace; for the rest open the Channels settings page with ui_invoke "
    'ui.settings.open {tab: "channels", platform, account} (it opens with that bot selected).'
)


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(v) for v in value]
    if isinstance(value, str):
        return _CHANNEL_SECRET_TEXT.sub("[redacted]", redact.redact_text(value))
    return value


def _scrub(value: Any) -> Any:
    """``value`` with credential-named keys dropped and credential-shaped text redacted."""
    return _redact(_forms._without_secrets(value))


def _manager() -> Any:
    from agent_team_backend import channels

    return channels.get_manager()


_NOT_RUNNING = {"ok": False, "error": "chat channels are not running", "error_code": "channels-not-running"}


def _bot_view(platform: str, bot: dict[str, Any]) -> dict[str, Any]:
    return {
        "platform": platform,
        "account": bot.get("account"),
        "name": bot.get("name"),
        "configured": bot.get("configured"),
        "enabled": bot.get("enabled"),
        "status": bot.get("status"),
        "bot_id": bot.get("bot_id"),
        "bindings": bot.get("bindings"),
        "last_activity_at": bot.get("last_activity_at"),
    }


@core.server.tool()
async def channels_status() -> dict[str, Any]:
    """List Navide's chat-channel bots (Telegram, Discord, Slack, ...) and how each is doing.

    Read-only; any caller may use it. channels_link_code, channels_bind and
    channels_unbind link chats and bind panes in your own workspace; for the
    rest open the Channels settings page with ui_invoke ui.settings.open
    {tab: "channels", platform, account} — it opens with that bot selected.

    Returns {ok, enabled, platforms: [{platform, configured, enabled, bots}],
    note}. `enabled` is the global channels switch. Each bot: {platform,
    account, name, configured, enabled, status: {lifecycle, connected,
    reconnect_attempts, last_error, last_connected_at, last_inbound_at,
    identity, ...}, bot_id (Telegram only), bindings: [{pane_id, pane_name,
    pane_exists, workspace_path, workspace_name, chat_title, created_at}],
    last_activity_at}. A platform with no bot set up lists none. No bot token
    or other credential is ever part of the answer; a secret quoted in an
    error is shown as <redacted> or [redacted]. {ok: false, error_code:
    "channels-not-running"} when the channel gateway is not running.
    """
    manager = _manager()
    if manager is None:
        return dict(_NOT_RUNNING)
    listed = manager.list()
    platforms = [
        {
            "platform": p["platform"],
            "configured": p.get("configured"),
            "enabled": p.get("enabled"),
            "bots": [_bot_view(p["platform"], bot) for bot in p.get("accounts") or []],
        }
        for p in listed.get("platforms") or []
    ]
    return _scrub({"ok": True, "enabled": listed.get("enabled"), "platforms": platforms, "note": _READ_ONLY_NOTE})


@core.server.tool()
async def channels_bindings() -> dict[str, Any]:
    """List which Navide pane each chat-channel chat is bound to.

    Read-only; any caller may use it. channels_bind and channels_unbind
    change a pane in your own workspace; another workspace's pane is the
    user's, in the Channels settings page (ui_invoke ui.settings.open
    {tab: "channels", platform, account}).

    Returns {ok, bindings: [{pane_id, platform, account, chat_id, thread_id,
    title, verbosity, parent_pane_id, auto}], group_chat_bindings: [{...,
    group_chat_id}], note}. A chat drives one pane at
    a time; `auto` marks a child pane's topic created for it; `verbosity` is
    how much of the pane's activity the chat receives. No credential is part
    of the answer. {ok: false, error_code: "channels-not-running"} when the
    channel gateway is not running.
    """
    manager = _manager()
    if manager is None:
        return dict(_NOT_RUNNING)
    listed = manager.bindings()
    return _scrub({"ok": True, "bindings": listed.get("bindings") or [],
                   "group_chat_bindings": listed.get("group_chat_bindings") or [], "note": _READ_ONLY_NOTE})


@core.server.tool()
async def channels_chats(platform: str = "", account: str = "") -> dict[str, Any]:
    """List the chats a running bot knows, to pick one for channels_bind.

    Read-only; any caller may use it. With `platform` (and `account`, the bot's
    id from channels_status, "default" when omitted) it lists that bot's chats;
    with no platform, every running bot's. A bot that is not running knows no
    chats. Returns {ok, bots: [{platform, account, chats: [{chat_id, title,
    kind, supports_topics, ...}]}]}. A bot learns a chat when someone writes to
    it there or redeems a link code (channels_link_code).
    """
    manager = _manager()
    if manager is None:
        return dict(_NOT_RUNNING)
    try:
        if not platform:
            listed = manager.all_locations()
            bots = [{"platform": b["platform"], "account": b["account"], "chats": b["locations"]}
                    for b in listed.get("bots") or []]
        else:
            account = account or DEFAULT_ACCOUNT
            bots = [{"platform": platform, "account": account,
                     "chats": manager.locations(platform, account).get("locations") or []}]
    except ValueError as err:
        return _bad_request(err)
    return _scrub({"ok": True, "bots": bots})


@core.server.tool()
async def channels_pairing_requests(platform: str = "") -> dict[str, Any]:
    """List the people waiting for the user to let them talk to a bot.

    Read-only; any caller may use it. Someone who writes to a bot, or redeems
    a link code, while not yet allowed leaves a request with an 8-character
    code. Approving one is the user's alone, in the Channels settings page;
    channels_pairing_reject turns one down. Returns {ok, requests: [{platform,
    account, code, sender_id, sender_name, created_at, source}]}, `source`
    being "invite" for a redeemed link code and "pairing" otherwise.
    """
    manager = _manager()
    if manager is None:
        return dict(_NOT_RUNNING)
    return _scrub(manager.pairing_list(platform or None))


@core.server.tool()
async def channels_link_code(platform: str, ctx: Context, account: str = "", target: str = "direct") -> dict[str, Any]:
    """Make a one-time code that links a chat to a bot.

    `account` is the bot's id from channels_status ("default" when omitted);
    `target` is "direct" (a private chat) or "group". Hand the code or `url`
    to the person who should link: when they send it to the bot their chat
    becomes known, and their request waits in channels_pairing_requests for
    the user to approve in the Channels settings page — the code alone lets
    nobody in. A code lasts 10 minutes; a bot keeps at most 5. Recorded with
    the caller and shown in Navide. Returns {ok, platform, code, target,
    expires_at, url, id} or {ok: false, error, error_code}; pass `id` to
    channels_request_status to learn when the chat is linked (`result`
    {chat_id, title, kind}) or waits for the user (`pairing_code`).
    """
    answer = await _act(ctx, "channels_link_code", {"platform": platform, "account": account or DEFAULT_ACCOUNT},
                        lambda m: _sync(m.link_create(platform, target, account or DEFAULT_ACCOUNT)))
    if answer.get("ok"):
        caller = core._resolve_caller(ctx)
        record = agent_requests.registry.file(
            "link", core._caller_view(caller), "", {"platform": platform, "code": answer["code"]},
            ttl_s=max(0.0, float(answer.get("expires_at") or 0) - time.time()),
        )
        answer["id"] = record["id"]
    return answer


@core.server.tool()
async def channels_bind(
    platform: str,
    chat_id: str,
    ctx: Context,
    pane: str = "",
    pane_id: str = "",
    account: str = "",
    mode: str = "existing",
    thread_id: str = "",
    title: str = "",
    verbosity: str = "",
    reason: str = "",
    user_instruction: str = "",
    group_chat_id: str = "",
) -> dict[str, Any]:
    """Bind a chat to a pane, so its messages reach that pane and it hears the pane.

    Only a CLI pane may call this. `pane` (a name, addressed as in cli_send)
    or `pane_id` picks the pane; with neither it is you. A pane in your own
    workspace, on the Telegram DM of someone already let in, is bound at
    once. Otherwise — another workspace's pane, a group chat or another
    platform's chat (anyone there would read the pane), a chat the bot has
    not seen, or one whose sender was not let in yet — the bind goes to the
    user on a card, at the default verbosity whatever you asked (raise it
    afterwards with channels_set_verbosity), and the answer is {ok, status:
    "pending_confirmation", request_id}; follow it with
    change_request_status. `chat_id` comes from
    channels_chats; `account` is the bot ("default" when omitted). `mode`
    "existing" uses the chat (and `thread_id`'s topic) as it is; "new" makes a
    new topic titled `title` where the platform can. `verbosity` is how much
    of the pane's activity the chat gets: replies, minimal, standard or full
    (a new binding defaults to replies, a re-bind keeps the pane's level).

    Another workspace's pane on a chat someone was already let in from may
    pass `user_instruction` (the receipt of the user's own instruction, see
    change_request_status) to have it done at once. A group, or a chat
    nobody was let in from, is a card only the user presses, in their
    direct messages, whatever you pass; pass it anyway, so the card and its
    outcome reach the user where they asked.

    A chat drives one pane at a time: one bound elsewhere is refused. A pane
    holds one chat: binding it to another moves it. The chat is told which
    pane it now drives. Recorded with the caller and shown in Navide.
    Returns {ok, binding} when bound, with `already_bound` when it was so
    before and the user need not be asked, or {ok: false, error, error_code}.

    `group_chat_id` (from group_list) binds the chat to that group chat
    instead of a pane: the chat sees the group chat's messages at
    `verbosity` (standard when omitted for a new binding), and what an
    allowed sender writes there is the user speaking in the group chat.
    `pane` and `pane_id` are then ignored; the same confirmation rules apply,
    and a group chat you are not in, with members in another workspace, is
    the user's to bind on a card.
    """
    if group_chat_id:
        return await _bind_group_chat(ctx, group_chat_id, platform, account or DEFAULT_ACCOUNT, chat_id, mode,
                                      thread_id, title, verbosity, reason, user_instruction)
    caller, target, failure = _own_pane(ctx, pane, pane_id, allow_other_workspace=True)
    if failure is not None:
        return failure
    account = account or DEFAULT_ACCOUNT
    manager = _manager()
    if manager is None:
        return dict(_NOT_RUNNING)
    why = _bind_needs_user(manager, platform, account, chat_id, target.cross_workspace)
    if why:
        # A bind a conversation's branch or a commander holds is another thing: asked as before.
        held = next((b for b in manager.store.bindings() if b.pane_id == target.pane.pane_id
                     and not (b.dormant or b.auto or b.commander_id)), None)
        if _same_bind(held, platform, account, chat_id, thread_id, mode):
            return _already_bound(manager, held)
        request_target = {
            "platform": platform, "account": account, "chat_id": chat_id, "thread_id": thread_id,
            "mode": mode, "title": title, "verbosity": verbosity, "pane_id": target.pane.pane_id,
            "pane": target.pane.name, "workspace_path": target.pane.workspace_path, "why": why,
        }
        # A group, or a chat nobody was let in from, lets people in: a card only the
        # user presses, in their direct messages (change_gate.BUTTON_ONLY_KINDS and
        # DM_ONLY_KINDS). A let-in chat, only the pane in another
        # workspace: the gate's, which the user's instruction may carry out.
        local = _bind_needs_user(manager, platform, account, chat_id, False)
        label = f"{_pane_label(target.pane)} → {_chat_item(manager, platform, account, chat_id)['chat']}"
        detail = {"pane": _pane_label(target.pane), **_chat_item(manager, platform, account, chat_id)}
        if local:
            return await _bind_card(caller, "channel.bind_group" if local == _GROUP_WHY else "channel.bind_new_chat",
                                    request_target, label, detail, target.pane.workspace_path, why, reason,
                                    user_instruction)
        return await _gated_request(
            caller, "channel.bind", "bind", reason=f"{why} {reason}".strip(), target=request_target,
            label=label, detail=detail, workspace=target.pane.workspace_path, user_instruction=user_instruction,
        )
    pane_entry = target.pane
    return await _act(ctx, "channels_bind",
                      {"platform": platform, "account": account, "chat_id": chat_id,
                       "pane_id": pane_entry.pane_id, "pane": pane_entry.name},
                      lambda m: m.bind(pane_entry.pane_id, pane_entry.name, platform, mode, chat_id, thread_id, title,
                                       verbosity=verbosity, account=account),
                      caller=caller)


_GROUP_CHAT_ELSEWHERE = {
    "ok": False,
    "error": "that group chat is not yours: you are not a member and its members are in another workspace; "
             'changing its chat is the user\'s call — open the group chat\'s settings and ask them',
    "error_code": "cross-workspace",
}


async def _group_chat_elsewhere(caller: Any, group_chat_id: str) -> bool:
    """Whether ``group_chat_id`` is outside the calling pane's reach, as another workspace's
    pane is: the caller is not a member and not every member is in its workspace."""
    import asyncio

    from agent_team_backend import agent_messaging, group_chat_ws

    try:
        members = [m.pane_id for m in await asyncio.to_thread(group_chat_ws.engine().store.members, group_chat_id)]
    except LookupError:
        return False  # the manager answers "no such group chat"
    if caller.pane_id in members:
        return False
    me = agent_messaging.current(caller.pane_id)
    mine = me.workspace_path if me is not None else ""
    if not mine or not members:
        return True
    for pane_id in members:
        pane = agent_messaging.current(pane_id)
        if pane is None or pane.workspace_path != mine:
            return True
    return False


async def _group_chat_caller(ctx: Context, group_chat_id: str) -> tuple[Any, dict[str, Any] | None]:
    """(caller, failure) for channels_unbind / channels_set_verbosity on a group chat."""
    try:
        caller = core._resolve_caller(ctx)
    except core.CallerUnknown as err:
        return None, {"ok": False, "error": str(err), "error_code": "caller-unknown"}
    if caller.kind != "pane":
        return caller, dict(_PANE_CALLER_REQUIRED)
    if await _group_chat_elsewhere(caller, group_chat_id):
        return caller, dict(_GROUP_CHAT_ELSEWHERE)
    return caller, None


async def _bind_group_chat(ctx: Context, group_chat_id: str, platform: str, account: str, chat_id: str,
                           mode: str, thread_id: str, title: str, verbosity: str, reason: str,
                           user_instruction: str) -> dict[str, Any]:
    """channels_bind with a group chat as the target: at once on a let-in DM, otherwise
    on the same card only the user presses."""
    try:
        caller = core._resolve_caller(ctx)
    except core.CallerUnknown as err:
        return {"ok": False, "error": str(err), "error_code": "caller-unknown"}
    if caller.kind != "pane":
        return dict(_PANE_CALLER_REQUIRED)
    manager = _manager()
    if manager is None:
        return dict(_NOT_RUNNING)
    name = await manager.group_chats.chat_name(group_chat_id)
    if not name:
        return {"ok": False, "error": "no such group chat", "error_code": "channels-refused"}
    elsewhere = await _group_chat_elsewhere(caller, group_chat_id)
    why = _bind_needs_user(manager, platform, account, chat_id, False) or (
        "The group chat is in another workspace." if elsewhere else "")
    if why:
        held = manager.group_chats.binding_of(group_chat_id)
        if _same_bind(held, platform, account, chat_id, thread_id, mode):
            return _already_bound(manager, held)
        request_target = {
            "platform": platform, "account": account, "chat_id": chat_id, "thread_id": thread_id,
            "mode": mode, "title": title, "verbosity": verbosity, "group_chat_id": group_chat_id,
            "group_chat": name, "why": why,
        }
        chat = _chat_item(manager, platform, account, chat_id)
        # Whatever made it the user's (a group, nobody let in yet, another workspace), the card
        # says what binding a group chat lets people see and do.
        return await _bind_card(caller, "channel.bind_group", request_target, f"{name} → {chat['chat']}",
                                {"group_chat": name, **chat}, "", why, reason, user_instruction)
    return await _act(ctx, "channels_bind",
                      {"platform": platform, "account": account, "chat_id": chat_id, "group_chat_id": group_chat_id,
                       "group_chat": name},
                      lambda m: m.group_chats.bind(group_chat_id, platform, mode, chat_id, thread_id, title,
                                                   verbosity=verbosity, account=account),
                      caller=caller)


@core.server.tool()
async def channels_unbind(ctx: Context, pane: str = "", pane_id: str = "", group_chat_id: str = "") -> dict[str, Any]:
    """Unbind a pane in your own workspace from its chat.

    Only a CLI pane may call this. `pane` or `pane_id` picks the pane as in
    channels_bind; with neither it is you. Another workspace's pane is the
    user's to unbind ("cross-workspace"). The chat is told it is no longer
    connected. Recorded with the caller and shown in Navide. Returns {ok,
    removed} — `removed` false when the pane had no chat. With
    `group_chat_id` it unbinds that group chat's chat instead: one you are
    a member of, or whose members are all in your workspace.
    """
    if group_chat_id:
        caller, failure = await _group_chat_caller(ctx, group_chat_id)
        if failure is not None:
            return failure
        return await _act(ctx, "channels_unbind", {"group_chat_id": group_chat_id},
                          lambda m: m.group_chats.unbind(group_chat_id), caller=caller)
    caller, target, failure = _own_pane(ctx, pane, pane_id)
    if failure is not None:
        return failure
    return await _act(ctx, "channels_unbind", {"pane_id": target.pane_id, "pane": target.name},
                      lambda m: m.unbind(target.pane_id, pane_name=target.name), caller=caller)


@core.server.tool()
async def channels_set_verbosity(verbosity: str, ctx: Context, pane: str = "", pane_id: str = "",
                                 group_chat_id: str = "") -> dict[str, Any]:
    """Set how much of a pane's activity its chat receives.

    Only a CLI pane may call this, for a pane in its own workspace (`pane` or
    `pane_id` as in channels_bind; with neither it is you). `verbosity` is
    replies, minimal, standard or full; child panes' automatic topics follow.
    A higher level lets the chat's members read more of the pane, so every
    change is recorded with the caller and shown in Navide. Returns {ok,
    binding} or {ok: false, error, error_code}. With `group_chat_id` it sets
    how much of that group chat its chat receives (a group chat you are a
    member of, or whose members are all in your workspace).
    """
    if group_chat_id:
        caller, failure = await _group_chat_caller(ctx, group_chat_id)
        if failure is not None:
            return failure
        return await _act(ctx, "channels_set_verbosity", {"group_chat_id": group_chat_id, "verbosity": verbosity},
                          lambda m: m.group_chats.set_verbosity(group_chat_id, verbosity), caller=caller)
    caller, target, failure = _own_pane(ctx, pane, pane_id)
    if failure is not None:
        return failure
    return await _act(ctx, "channels_set_verbosity",
                      {"pane_id": target.pane_id, "pane": target.name, "verbosity": verbosity},
                      lambda m: m.set_binding_options(target.pane_id, verbosity), caller=caller)


@core.server.tool()
async def channels_bot_rename(platform: str, account: str, name: str, ctx: Context) -> dict[str, Any]:
    """Change a bot's display name in Navide (an empty name clears it).

    Only the label the Channels page shows: the bot's id, credential and
    connection stay as they are, and the platform's own bot name is not
    touched. Recorded with the caller and shown in Navide. Returns {ok} or
    {ok: false, error, error_code}.
    """
    return await _act(ctx, "channels_bot_rename", {"platform": platform, "account": account, "name": name},
                      lambda m: m.rename_account(platform, account, name))


@core.server.tool()
async def channels_bot_set_enabled(platform: str, account: str, enabled: bool, ctx: Context) -> dict[str, Any]:
    """Connect or disconnect one bot.

    Disconnecting stops that bot only: its chats stop reaching their panes
    until it is connected again, and nothing is deleted. The switch for every
    bot at once stays with the user. Recorded with the caller and shown in
    Navide. Returns {ok} or {ok: false, error, error_code} — connecting can
    fail when the platform refuses the bot.
    """
    return await _act(ctx, "channels_bot_set_enabled", {"platform": platform, "account": account, "enabled": enabled},
                      lambda m: m.set_enabled(platform, bool(enabled), account))


@core.server.tool()
async def channels_pairing_reject(platform: str, code: str, ctx: Context) -> dict[str, Any]:
    """Turn down a pairing request (a code from channels_pairing_requests).

    The sender stays unable to talk to the bot; a link code they redeemed
    fails. Approving is the user's alone, in the Channels settings page.
    Recorded with the caller and shown in Navide. Returns {ok} or {ok: false,
    error, error_code}.
    """
    return await _act(ctx, "channels_pairing_reject", {"platform": platform, "code": code},
                      lambda m: m.pairing_reject(platform, code))


# ── P2: what the user decides ───────────────────────────────────────────────

#: Where the request's confirmation card went: a chat (gate_bridge) or Navide.
_REQUEST_NOTE_CHAT = (
    "A confirmation card was sent in {where}; waiting for the user to press it. Nothing happens "
    "until they do. Follow it with channels_request_status(id, wait_s)."
)
_REQUEST_NOTE = (
    "A confirmation card was sent in Navide; waiting for the user to press it. Nothing happens "
    "until they do. Follow it with channels_request_status(id, wait_s)."
)


@core.server.tool()
async def channels_bot_add_open(platform: str, ctx: Context) -> dict[str, Any]:
    """Open the add-a-bot form for `platform` in Navide, empty, for the user.

    Use it when the user wants to add the bot themselves: call it, then stop
    and wait. The bot's credential (a token from BotFather, say) is typed
    only into that form — never pass it to any tool, and if the user pastes
    one into this conversation, tell them to paste it into the form instead.
    Returns {ok, opened: true, platform, note} or {ok: false, error,
    error_code} ("no-main-window", "bad-request").
    """
    from agent_team_backend import app
    from agent_team_backend.ipc import make_event

    caller, failure = _pane_caller(ctx)
    if failure is not None:
        return failure
    if not is_platform(platform):
        return _bad_request(ValueError(f"unknown platform {platform!r}"))
    if not app.has_main_window():
        return {"ok": False, "error": "no Navide main window is open", "error_code": "no-main-window"}
    await app.broadcast_main_windows(make_event("channels.agent_form.open", {
        "platform": platform, "requester": core._caller_view(caller)}))
    return {"ok": True, "opened": True, "platform": platform,
            "note": "The form is open in Navide; nothing is added until the user presses Add there."}


@core.server.tool()
async def channels_bot_add_fill(platform: str, ctx: Context, name: str = "", reason: str = "") -> dict[str, Any]:
    """Ask the user to add a bot, with its form filled in as far as you can.

    Navide opens the add-a-bot form for `platform` with `name` written in
    and marked as yours, and shows `reason`. The bot's credential is the one
    field you cannot fill: the user types it there and presses Add, and it
    never reaches you. (A Telegram bot can also be made with no credential
    handled by anyone: channels_managed_bot_create.) Returns {ok, id, status:
    "pending", expires_at, note}; channels_request_status(id) reports
    `result` {platform, account} once the bot is added.
    """
    caller, failure = _pane_caller(ctx)
    if failure is not None:
        return failure
    if not is_platform(platform):
        return _bad_request(ValueError(f"unknown platform {platform!r}"))
    return await _file_request(caller, "bot-add", reason=reason, target={"platform": platform},
                               draft={"name": name.strip()[:80]})


@core.server.tool()
async def channels_managed_bot_create(
    ctx: Context, manager_account: str = "", username: str = "", name: str = "",
) -> dict[str, Any]:
    """Make a new Telegram bot through a bot in Telegram's Bot Management Mode.

    `manager_account` is the managing bot's id from channels_status
    ("default" when omitted); it must be connected, in Bot Management Mode
    (BotFather) and have someone linked to it. Returns {ok, id, url,
    expires_at, note}: give `url` (t.me/newbot/…) to that linked person; when
    they press Create in Telegram, Navide fetches the new bot's credential
    from Telegram itself and adds the bot — no one, you included, handles
    the credential. channels_request_status(id) reports `result` {account,
    name, link} once added (10 minutes at most). Navide cannot delete a bot
    from Telegram afterwards. Recorded with the caller and shown in Navide.
    """
    caller, failure = _pane_caller(ctx)
    if failure is not None:
        return failure
    manager_account = manager_account or DEFAULT_ACCOUNT
    answer = await _act(ctx, "channels_managed_bot_create", {"platform": "telegram", "account": manager_account},
                        lambda m: _sync(m.managed_create(manager_account, username, name)), caller=caller)
    if not answer.get("ok"):
        return answer
    from agent_team_backend.channels.manager import MANAGED_REQUEST_TTL_S

    record = agent_requests.registry.file(
        "managed-create", core._caller_view(caller), "",
        {"request_id": answer["request_id"], "manager_account": manager_account}, ttl_s=MANAGED_REQUEST_TTL_S,
    )
    return {"ok": True, "id": record["id"], "url": answer["url"], "expires_at": record["expires_at"],
            "note": "Give the url to the person linked to the managing bot; they press Create in Telegram."}


def _same_bind(held: Any, platform: str, account: str, chat_id: str, thread_id: str, mode: str) -> bool:
    """Whether ``held`` is the very bind asked for: the same bot, chat and topic."""
    wanted = Location(platform, account, str(chat_id), str(thread_id or ""))
    return mode == "existing" and held is not None and held.location().key() == wanted.key()


def _already_bound(manager: Any, held: Any) -> dict[str, Any]:
    """``needs_approval`` as the manager's bind answers it: nobody the chat's messages could come from is let in."""
    kind = next((str(c.get("kind") or "") for c in manager.locations(held.platform, held.account)["locations"]
                 if str(c.get("chat_id")) == held.chat_id), "")
    note = "This chat was already bound there: nothing changed and the user was not asked."
    if manager._chat_usable(held.platform, held.account, held.chat_id, kind):  # noqa: SLF001
        return _scrub({"ok": True, "already_bound": True, "binding": held.public(), "note": note})
    return _scrub({"ok": True, "already_bound": True, "needs_approval": True, "binding": held.public(),
                   "note": f"{note} Nobody in this chat has been let in yet, so what is written there does not "
                           "reach the pane until the user lets them in."})


async def _bind_card(caller: Any, kind: str, target: dict[str, Any], label: str, detail: dict[str, Any],
                     workspace: str, why: str, reason: str, user_instruction: str) -> dict[str, Any]:
    """A bind that lets people in (a group, or a chat nobody was let in from): a card
    only the user presses. ``user_instruction`` never carries it out (BUTTON_ONLY_KINDS):
    it says which chat the card and its outcome go to."""
    from agent_team_backend import change_gate

    from .toolkit import caller_actor

    manager = _manager()
    item_id = f"{target['platform']}/{target['account']}/{target['chat_id']}"

    async def apply(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = await agent_requests.carry_out(manager, "bind", target)
        return [_item_result(item_id, bool(out.get("ok")), out.get("error"), {"target": _scrub(target)})]

    # kind is in change_gate.DM_ONLY_KINDS and BUTTON_ONLY_KINDS.
    decision = await change_gate.authorize(caller_actor(caller), kind, f"{why} {reason}".strip(), [
        {"id": item_id, "label": label, "workspace": workspace, "detail": detail}], workspace, user_instruction,
        apply=apply)
    return {**decision.answer(), "why": why}


async def pairing_decided(platform: str, code: str, approved: bool) -> None:
    """A pairing request decided in Settings, not on its card: the card stops
    answering, and a later ask files a new one. The card's own press reaches here
    too, when the card is no longer pending, so settling it does nothing."""
    from agent_team_backend import change_gate

    asked = _PAIRING_CARDS.pop((platform, code), None)
    if asked:
        await change_gate.settle(asked, "completed" if approved else "rejected")


#: (platform, code) -> the change gate request asking the user about that pairing request.
_PAIRING_CARDS: dict[tuple[str, str], str] = {}


async def file_pairing_card(info: dict[str, Any], bind: dict[str, str] | None = None,
                            asker: str = "") -> dict[str, Any]:
    """Ask the user, on a card only they can press, to let a person in.

    Filed by the manager when someone writes to a bot (or redeems a link code),
    and by channels_pairing_approve_request. The person who wrote is the
    card's requester; ``bind`` ({bind_pane_id, bind_pane, workspace_path})
    also binds their chat to that pane once approved, which the card names
    with the pane ``asker`` that asked; it takes the place of a card still
    waiting for the same request. Answers the gate's decision.
    """
    from agent_team_backend import change_gate
    from agent_team_backend.change_gate_text import clean

    manager = _manager()
    if manager is None:
        return dict(_NOT_RUNNING)
    platform, account, code = str(info["platform"]), str(info.get("account") or DEFAULT_ACCOUNT), str(info["code"])
    label = clean(info.get("label") or "")
    bot_name, _ = _bot_item(manager, platform, account)
    detail: dict[str, Any] = {"qualifier": clean(bot_name) or _PLATFORM_NAMES.get(platform, platform)}
    if bind:
        detail = {"bind_pane": bind["bind_pane"], "asker": asker}
        waiting = _PAIRING_CARDS.get((platform, code))
        if waiting:
            # One question per person: the older card stops working (and lets nobody in).
            await change_gate.settle(waiting, "superseded", "replaced by a card that also binds the chat")
    target = {"id": f"{platform}/{account}/{code}", "label": label, "detail": detail}
    request = {"platform": platform, "account": account, "code": code, "chat_id": str(info.get("chat_id") or ""),
               "sender_name": label, "bind_pane_id": "", "bind_pane": "", **(bind or {})}

    async def apply(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{"id": item["id"], **await agent_requests.carry_out(manager, "pairing-approve", request)}
                for item in items]

    async def on_reject() -> None:
        await manager.pairing_reject(platform, code)

    # "pairing.approve" is in change_gate.DM_ONLY_KINDS and BUTTON_ONLY_KINDS:
    # the card goes to the user's direct messages only, and no receipt runs it.
    actor = {"kind": "chat", "pane_id": "", "pane_name": label, "workspace": ""}
    decision = await change_gate.authorize(actor, "pairing.approve", f"Let {label} give commands through the bot",
                                           [target], str(request.get("workspace_path") or ""), "",
                                           apply=apply, on_reject=on_reject)
    if decision.decision == "request":
        _PAIRING_CARDS[(platform, code)] = decision.request_id
    return decision.answer()


@core.server.tool()
async def channels_pairing_approve_request(
    platform: str, code: str, ctx: Context, bind_pane: str = "", bind_pane_id: str = "", reason: str = "",
) -> dict[str, Any]:
    """Ask the user to let a person in (a code from channels_pairing_requests).

    Letting someone in lets them drive a pane, so only the user decides it:
    on a card in their Telegram direct messages (or in Navide), which no
    instruction of theirs can press for them. Name `bind_pane` (as in
    cli_send) or `bind_pane_id` to have the user's approval also bind that
    person's chat to the pane, in one press. Returns {ok, status:
    "pending_confirmation", request_id}; follow it with
    change_request_status.
    """
    from agent_team_backend import change_gate

    caller, failure = _pane_caller(ctx)
    if failure is not None:
        return failure
    manager = _manager()
    if manager is None:
        return dict(_NOT_RUNNING)
    wanted = normalize_code(code)
    req = next((r for r in manager.store.list_pairing(platform or None) if r.code == wanted), None)
    if req is None:
        return {"ok": False, "error": "no pairing request has that code (it may have expired)",
                "error_code": "unknown-code"}
    bind: dict[str, str] = {}
    if bind_pane or bind_pane_id:
        result, failure = core._resolve_pane_target(caller, caller.pane_id, bind_pane, bind_pane_id)
        if failure is not None:
            return failure
        bind = {"bind_pane_id": result.pane.pane_id, "bind_pane": result.pane.name,
                "workspace_path": result.pane.workspace_path}
    asked = _PAIRING_CARDS.get((req.platform, req.code))
    waiting = change_gate.requests.get(asked) if asked else None
    if waiting is not None and waiting.status == "pending" and not bind:
        # The card the person's message filed is still waiting: that one is the question.
        return {"ok": True, "status": "pending_confirmation", "request_id": asked,
                "note": "The user confirms or turns this down on the card; change_request_status "
                        "(request_id, wait_s) tells you which."}
    return await file_pairing_card({"platform": req.platform, "account": req.account, "code": req.code,
                                    "label": manager.gate.label(req), "chat_id": req.chat_id}, bind,
                                   core._scheduler_actor(caller).get("pane_name") or "")


@core.server.tool()
async def channels_bot_remove_request(platform: str, account: str, ctx: Context, reason: str = "",
                                      user_instruction: str = "") -> dict[str, Any]:
    """Ask the user to remove a bot from Navide.

    Removing deletes the bot's stored credential, the people let in and its
    bindings, so the user decides it on a confirmation card. Returns {ok, id,
    status: "pending", expires_at, note}; channels_request_status(id) follows
    it.

    `user_instruction`: the receipt of the user's own instruction to remove
    it (see change_request_status). A valid one removes the bot at once —
    {ok, status: "executed", results} — and the chat the instruction came
    from is told first, since it may go with the bot.
    """
    caller, failure = _pane_caller(ctx)
    if failure is not None:
        return failure
    manager = _manager()
    if manager is None:
        return dict(_NOT_RUNNING)
    if (platform, account) not in manager.store.accounts():
        return {"ok": False, "error": f"no bot {platform}/{account} is set up", "error_code": "unknown-bot"}
    label, detail = _bot_item(manager, platform, account)
    return await _gated_request(caller, "channel_bot.remove", "bot-remove", reason=reason,
                                target={"platform": platform, "account": account}, label=label, detail=detail,
                                workspace=core._caller_workspace(caller), user_instruction=user_instruction)


@core.server.tool()
async def channels_allowed(platform: str = "") -> dict[str, Any]:
    """List the people let in to give a bot commands.

    Read-only; any caller may use it. Returns {ok, entries: [{platform,
    account, sender_id, sender_name, added_at, source, shared}]}: `account`
    is the bot, `shared` marks a Telegram id that stands for many people.
    channels_allow_remove takes one off; letting someone in is the user's
    alone, in the Channels settings page.
    """
    manager = _manager()
    if manager is None:
        return dict(_NOT_RUNNING)
    return _scrub(manager.allow_list(platform or None))


def speaker_refusal(receipt: Any, items: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Refuse the whole removal when it names the chat account the instruction
    came from (its receipt's channel, bot and sender). A receipt from this
    computer has no such account, and nothing is refused for it."""
    from agent_team_backend import change_gate_text

    ref = getattr(receipt, "chat_ref", None) or {}
    sender = str(ref.get("sender_id") or "")
    if not ref.get("channel") or not sender:
        return None
    speaker = f"{ref['channel']}/{ref.get('account') or DEFAULT_ACCOUNT}/{sender}"
    if all(str(item.get("id")) != speaker for item in items):
        return None
    return {"ok": False, "code": "CHANGE_REFUSED", "error": change_gate_text.speaker_refusal_text(str(ref.get("lang") or ""))}


@core.server.tool()
async def channels_allow_remove(platform: str, sender_id: str, ctx: Context, account: str = "",
                                user_instruction: str = "") -> dict[str, Any]:
    """Take someone off a bot's allowed list, so they can no longer give it commands.

    `sender_id` and `account` (the bot; the default bot when left out) are
    as channels_allowed lists them. `user_instruction`: the receipt of the
    user's own instruction to remove them (see change_request_status). A
    valid one removes them at once — {ok, status: "executed", results} — and
    the chat the instruction came from is told first. Without one, the user is asked: {ok, status:
    "pending_confirmation", request_id, ...}; change_request_status(request_id,
    wait_s) follows it.
    Removing counts toward the deletions one instruction may make. The chat
    account the instruction came from cannot remove itself: {ok: false,
    code: "CHANGE_REFUSED"}, and nobody is removed.
    """
    from agent_team_backend import change_gate

    caller, failure = _pane_caller(ctx)
    if failure is not None:
        return failure
    manager = _manager()
    if manager is None:
        return dict(_NOT_RUNNING)
    bot = account or DEFAULT_ACCOUNT
    entries = manager.allow_list(platform or None).get("entries") or []
    mine = [e for e in entries if e.get("platform") == platform and str(e.get("sender_id")) == str(sender_id)
            and (e.get("account") or DEFAULT_ACCOUNT) == bot]
    if not mine:
        return {"ok": False, "error": f"{sender_id} is not on the allowed list of {platform}/{bot}",
                "error_code": "not-allowed"}
    label, detail = _person_item(manager, entries, mine[0])

    async def apply(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = await manager.allow_remove(platform, str(sender_id), bot)
        return [{"id": item["id"], "ok": bool(out.get("ok")),
                 **({} if out.get("ok") else {"error": str(out.get("error") or "not removed")})} for item in items]

    items = [{"id": f"{platform}/{bot}/{sender_id}", "label": label, "detail": detail}]
    actor = core._scheduler_actor(caller)
    if user_instruction:
        from agent_team_backend import user_commands

        checked = user_commands.verify(user_instruction, str(actor.get("pane_id") or ""))
        refused = None if isinstance(checked, user_commands.Refusal) else speaker_refusal(checked, items)
        if refused is not None:
            # Audited like any refusal, the sender by a hash only (S4).
            ref = hashlib.sha256(f"{platform}/{bot}/{sender_id}".encode()).hexdigest()[:16]
            await change_gate._audit_refused(  # noqa: SLF001
                "pairing.remove", actor, [{"id": f"{platform}/{bot}/{ref}", "label": label}], "speaker_self")
            return refused
    answer = await change_gate.run(
        actor, "pairing.remove", "", items, core._caller_workspace(caller), user_instruction, apply,
    )
    return _scrub(answer)


@core.server.tool()
async def channels_request_status(id: str, ctx: Context, wait_s: float = 0) -> dict[str, Any]:  # noqa: A002
    """Where a channels request you made stands.

    `id` is what channels_bind, channels_bot_add_fill,
    channels_pairing_approve_request, channels_bot_remove_request,
    channels_managed_bot_create or channels_link_code answered. `wait_s` (at
    most 60) waits for it to settle. Returns {ok, id, kind, status, result,
    error, reason, target, created_at, expires_at}: status is pending,
    applying, completed, failed, rejected (the user said no) or expired. A
    link code still waiting on the user adds `pairing_code`. Only the pane
    that made a request can read it; a backend restart forgets every request
    ({ok: false, error_code: "unknown-request"}).
    """
    caller, failure = _pane_caller(ctx)
    if failure is not None:
        return failure
    record = await agent_requests.wait(id, wait_s)
    if record is None or record["requester"].get("pane_id") != caller.pane_id:
        return {"ok": False, "error": "no request with that id is yours (a restart forgets them)",
                "error_code": "unknown-request"}
    view = {"ok": True, **_scrub(agent_requests.public(record))}
    view.pop("requester", None)
    manager = _manager()
    if record["kind"] == "link" and record["status"] == "pending" and manager is not None:
        pairing_code = agent_requests.link_stage(manager, record["target"]["code"])
        if pairing_code:
            view["pairing_code"] = pairing_code
    return view


_GROUP_WHY = "Anyone in a group chat would read the pane."


#: Platforms whose direct chat is one to one by its nature and cannot gain members. A
#: Matrix "direct" room is a guess from its member count and can be joined later, and a
#: plugin bridge's is whatever the plugin says: a bind there stays the user's to allow.
_ONE_TO_ONE_DMS = frozenset({"telegram", "slack", "discord", "mattermost", "feishu", "dingtalk", "imessage"})


def _bind_needs_user(manager: Any, platform: str, account: str, chat_id: str, cross_workspace: bool) -> str:
    """Why a bind is the user's to allow, or "" when an agent may make it."""
    if cross_workspace:
        return "The pane is in another workspace."
    try:
        chats = manager.locations(platform, account).get("locations") or []
    except ValueError:
        return ""  # the bind itself answers the bad id
    chat = next((c for c in chats if str(c.get("chat_id")) == str(chat_id)), None)
    if chat is None:
        return "The bot has not seen this chat."
    # A DM names one sender whose approval can be checked; anyone in a group may read
    # what the pane says, so the user decides. Each platform's adapter tells a DM from a
    # group ("direct" as the manager remembers it); the sender is the one the chat was
    # remembered with, as a Slack or Discord DM's id is not its sender's. A Telegram
    # DM's id is its sender's.
    if platform not in _ONE_TO_ONE_DMS or str(chat.get("kind") or "") not in TELEGRAM_DIRECT_KINDS:
        return _GROUP_WHY
    sender = str(chat.get("sender_id") or "") or (str(chat_id) if platform == "telegram" else "")
    if not sender or not manager.gate.is_allowed(platform, sender, account):
        return "Nobody in this chat has been let in yet."
    return ""


_PLATFORM_NAMES = {
    "telegram": "Telegram", "discord": "Discord", "slack": "Slack", "feishu": "Feishu", "dingtalk": "DingTalk",
    "matrix": "Matrix", "mattermost": "Mattermost", "imessage": "iMessage",
}


def _bot_name(bot: dict[str, Any]) -> str:
    status = bot.get("status") if isinstance(bot.get("status"), dict) else {}
    return str(bot.get("name") or status.get("display_name") or status.get("identity") or bot.get("account") or "")


def _bot_item(manager: Any, platform: str, account: str) -> tuple[str, dict[str, Any]]:
    """(label, detail) for a bot on a card: its name, the platform, and when
    another bot has the same name, its handle (never its account id: when it
    has no handle, the card only says another item has the same name)."""
    bots = [(p.get("platform"), b) for p in manager.list().get("platforms") or [] for b in p.get("accounts") or []]
    mine = next((b for plat, b in bots if plat == platform and b.get("account") == account), {"account": account})
    name = _bot_name(mine)
    qualifier = _PLATFORM_NAMES.get(platform, platform)
    if any(_bot_name(b) == name and (plat, b.get("account")) != (platform, account) for plat, b in bots):
        status = mine.get("status") if isinstance(mine.get("status"), dict) else {}
        identity = str(status.get("identity") or "")
        if not identity:
            return name, {"qualifier": qualifier, "same_name": True}
        qualifier += f" · {identity}"
    return name, {"qualifier": qualifier}


def _person_item(manager: Any, entries: list[dict[str, Any]], entry: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """(label, detail) for a person on a card: their name and the bot's
    (the platform's when the bot has none); when another person on that
    bot's list has the same name, the card says so (never their id)."""
    from agent_team_backend.change_gate_text import clean

    platform = str(entry.get("platform") or "")
    account = entry.get("account") or DEFAULT_ACCOUNT
    name = clean(entry.get("sender_name") or "")
    bot_name, _ = _bot_item(manager, platform, account)
    detail: dict[str, Any] = {"qualifier": clean(bot_name) or _PLATFORM_NAMES.get(platform, platform)}
    if any(e is not entry and e.get("platform") == platform and (e.get("account") or DEFAULT_ACCOUNT) == account
           and clean(e.get("sender_name") or "") == name for e in entries):
        detail["same_name"] = True
    return name, detail


def _chat_title(chat: dict[str, Any]) -> str:
    return str(chat.get("title") or chat.get("name") or "")


def _chat_item(manager: Any, platform: str, account: str, chat_id: str) -> dict[str, Any]:
    """A chat as a bind card names it: its title, and beside a same-titled
    chat of any bot, whether it is a group or a DM and which bot is in it
    (never its chat id)."""
    try:
        mine = manager.locations(platform, account).get("locations") or []
    except ValueError:
        mine = []
    chat = next((c for c in mine if str(c.get("chat_id")) == str(chat_id)), None) or {}
    title = _chat_title(chat)
    shown: dict[str, Any] = {"chat": title}
    try:
        everywhere = [(b["platform"], b["account"], c) for b in manager.all_locations().get("bots") or []
                      for c in b.get("locations") or []]
    except (AttributeError, KeyError, ValueError):
        everywhere = [(platform, account, c) for c in mine]
    def kind_of(c: dict[str, Any]) -> str:
        kind = str(c.get("kind") or c.get("type") or "")
        return ("direct" if kind in ("private", "direct", "dm") else "group") if kind else ""

    twins = [(p, a, c) for p, a, c in everywhere
             if _chat_title(c) == title and (p, a, str(c.get("chat_id"))) != (platform, account, str(chat_id))]
    if not title or twins:
        if kind_of(chat):
            shown["chat_kind"] = kind_of(chat)
        shown["bot"], bot_detail = _bot_item(manager, platform, account)
        if bot_detail.get("qualifier", "").count(" · "):  # the bot's handle, when its name is shared
            shown["bot"] += " " + bot_detail["qualifier"].split(" · ", 1)[1]
        # Still not told apart (same kind, same bot name): say so rather than show an id.
        if any(kind_of(c) == kind_of(chat) and _bot_item(manager, p, a)[0] == _bot_item(manager, platform, account)[0]
               for p, a, c in twins):
            shown["same_name"] = True
    return shown


def _pane_label(pane: Any) -> str:
    """A pane's name; with its workspace when a pane elsewhere has the same name."""
    from pathlib import PurePath

    from agent_team_backend import agent_messaging

    if not any(p.name == pane.name and p.pane_id != pane.pane_id for p in agent_messaging.list_panes()):
        return pane.name
    return f"{pane.name} · {PurePath(str(pane.workspace_path or '')).name}"


async def _gated_request(caller: Any, gate_kind: str, kind: str, *, reason: str, target: dict[str, Any],
                         label: str, workspace: str, user_instruction: str,
                         detail: dict[str, Any] | None = None) -> dict[str, Any]:
    """A request the user's own instruction may carry out (gate_bridge): done
    at once with a valid one, else filed as before and also confirmable in
    the chat the instruction came from."""
    from agent_team_backend import agent_window_actions, gate_bridge

    manager = _manager()
    if manager is None:
        return dict(_NOT_RUNNING)
    item_id = f"{target['platform']}/{target['account']}" + (f"/{target['chat_id']}" if target.get("chat_id") else "")

    async def direct(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = await agent_requests.carry_out(manager, kind, target)
        return [_item_result(item_id, bool(out.get("ok")), out.get("error"), {"target": _scrub(target)})]

    async def via_area(area_id: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = await agent_requests.decide(manager, area_id, True)
        record = out.get("request") or {}
        ok = bool(out.get("ok")) and record.get("status") == "completed"
        return [_item_result(item_id, ok, record.get("error") or out.get("error"), {"target": _scrub(target)})]

    async def reject_area(area_id: str) -> None:
        await agent_requests.decide(manager, area_id, False)

    routed = await gate_bridge.route(
        core._scheduler_actor(caller), gate_kind, "",
        [{"id": item_id, "label": label, "workspace": workspace, **({"detail": detail} if detail else {})}],
        core._caller_workspace(caller), user_instruction, area=agent_requests.AREA,
        direct=direct, via_area=via_area, reject_area=reject_area,
    )
    if routed is not None and routed.answer is not None:
        agent_window_actions.record(f"channels_request:{kind}", core._caller_view(caller), target,
                                    ok=bool(routed.answer.get("ok")), error=str(routed.answer.get("error") or ""))
        return _scrub(routed.answer)
    answer = await _file_request(caller, kind, reason=reason, target=target,
                                 chat_place=routed.chat_place if routed is not None else "")
    if routed is not None:
        if answer.get("ok"):
            routed.link(answer["id"])
        else:
            await routed.abandon(str(answer.get("error") or "not filed"))
    return answer


def _item_result(item_id: str, ok: bool, error: Any, after: dict[str, Any]) -> dict[str, Any]:
    return {"id": item_id, "ok": ok, **({"after": after} if ok else {"error": str(error or "refused")})}


async def _file_request(caller: Any, kind: str, *, reason: str, target: dict[str, Any],
                        draft: dict[str, Any] | None = None, chat_place: str = "") -> dict[str, Any]:
    """File a request for the main window, record it, show it, answer the agent.

    ``chat_place``: the chat its card went to (gate_bridge), which can decide
    it too, so it is filed with no main window open."""
    from agent_team_backend import agent_window_actions, app

    who = core._caller_view(caller)
    if not chat_place and not app.has_main_window():
        agent_window_actions.record(f"channels_request:{kind}", who, target, ok=False, error="no main window")
        return {"ok": False, "error": "no Navide main window is open to decide it", "error_code": "no-main-window"}
    record = agent_requests.registry.file(kind, who, reason, target, draft=draft)
    agent_window_actions.record(f"channels_request:{kind}", who, {**target, "request_id": record["id"]}, ok=True)
    await agent_requests.announce(record)
    answer = {"ok": True, "id": record["id"], "status": record["status"], "expires_at": record["expires_at"],
              "note": _REQUEST_NOTE_CHAT.format(where=chat_place) if chat_place else _REQUEST_NOTE}
    if target.get("why"):
        answer["why"] = target["why"]
    return answer


def _pane_caller(ctx: Context) -> tuple[Any, dict[str, Any] | None]:
    try:
        caller = core._resolve_caller(ctx)
    except core.CallerUnknown as err:
        return None, {"ok": False, "error": str(err), "error_code": "caller-unknown"}
    if caller.kind != "pane":
        return caller, dict(_PANE_CALLER_REQUIRED)
    return caller, None


# ── helpers for the tools that change something ─────────────────────────────


_PANE_CALLER_REQUIRED = {
    "ok": False,
    "error": "only a CLI pane can change chat channels, so the record can say which pane did it; "
             "ask the user to do it in Settings → Channels",
    "error_code": "pane-caller-required",
}


def _bad_request(err: Exception) -> dict[str, Any]:
    return {"ok": False, "error": str(err), "error_code": "bad-request"}


async def _sync(value: dict[str, Any]) -> dict[str, Any]:
    return value


def _own_pane(ctx: Context, pane: str, pane_id: str, *,
              allow_other_workspace: bool = False) -> tuple[Any, Any, dict[str, Any] | None]:
    """(caller, target, failure): a pane in the caller's own workspace. With
    ``allow_other_workspace`` any pane resolves and the target is the whole
    resolution (``.pane``, ``.cross_workspace``) for the caller to judge."""
    try:
        caller = core._resolve_caller(ctx)
    except core.CallerUnknown as err:
        return None, None, {"ok": False, "error": str(err), "error_code": "caller-unknown"}
    if caller.kind != "pane":
        return caller, None, dict(_PANE_CALLER_REQUIRED)
    if not pane and not pane_id:
        pane_id = caller.pane_id
    result, failure = core._resolve_pane_target(caller, caller.pane_id, pane, pane_id)
    if failure is not None:
        return caller, None, failure
    if allow_other_workspace:
        return caller, result, None
    if result.cross_workspace:
        return caller, None, {
            "ok": False,
            "error": "that pane is in another workspace; binding it to a chat is the user's call — "
                     'open the Channels page with ui_invoke ui.settings.open {tab: "channels"} and ask them',
            "error_code": "cross-workspace",
        }
    return caller, result.pane, None


async def _act(ctx: Context, tool: str, target: dict[str, Any], run: Any, *, caller: Any = None) -> dict[str, Any]:
    """Run one change on the manager, record it with the caller and show it in Navide."""
    from agent_team_backend import agent_window_actions, app
    from agent_team_backend.ipc import make_event

    if caller is None:
        try:
            caller = core._resolve_caller(ctx)
        except core.CallerUnknown as err:
            return {"ok": False, "error": str(err), "error_code": "caller-unknown"}
    if caller.kind != "pane":
        # The record names the pane that made each change; a host or external
        # client has none, so its changes are the user's, in Settings → Channels.
        return dict(_PANE_CALLER_REQUIRED)
    manager = _manager()
    if manager is None:
        return dict(_NOT_RUNNING)
    try:
        answer = await run(manager)
    except ValueError as err:
        answer = _bad_request(err)
    answer = _scrub(answer)
    if not answer.get("ok") and "error_code" not in answer:
        answer["error_code"] = "channels-refused"
    who = core._caller_view(caller)
    agent_window_actions.record(tool, who, target, ok=bool(answer.get("ok")), error=str(answer.get("error") or ""))
    if answer.get("ok"):
        await app.broadcast_main_windows(make_event("channels.agent_action", {
            "tool": tool, "caller": who.get("address") or who.get("kind", ""), "target": target,
        }))
    return answer
