"""WS request handlers for ``channels.*`` (registered at the end of ws_handlers.py).

Thin: validate the payload shape, call the manager, answer ``{ok, error?, ...}``.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from ..db_executor import run_in_db_thread
from ..ipc import make_response
from . import agent_requests, get_manager
from .manager import ChannelManager
from .store import CHAT_RATE_SETTING_MAX, DEFAULT_ACCOUNT

if TYPE_CHECKING:
    from ..app import Session

log = logging.getLogger(__name__)


def _s(payload: dict, key: str) -> str:
    value = payload.get(key)
    return str(value).strip() if value is not None else ""


def _account(payload: dict) -> str:
    """The bot a request is about; older windows send none and mean "default"."""
    return _s(payload, "account") or DEFAULT_ACCOUNT


async def _share_open_notify(m: ChannelManager) -> dict[str, Any]:
    """The switch, whether Navide Cloud is connected and whether its server does share
    links (the window shows the switch only when both hold). Without Cloud nothing is
    asked of the server: the link state is the cheap read, never the Keychain; with it,
    the server is asked once per connection (share_links.ensure_supported)."""
    from .. import server_link, share_links, sync_keyring

    connected = server_link.link_state() == server_link.STATE_CONNECTED
    supported = False
    if connected:
        try:
            supported = await share_links.ensure_supported(share_links.ServerLinksClient())
        except (share_links.ShareError, sync_keyring.KeyringError) as exc:
            log.info("channels: asking whether the server does share links failed: %s", exc)
    return {"ok": True, "enabled": m.store.share_open_notify(), "cloudConnected": connected,
            "shareSupported": supported}


async def _dispatch(m: ChannelManager, msg_type: str, p: dict) -> dict[str, Any]:
    if msg_type == "channels.list":
        return {"ok": True, **m.list()}
    if msg_type == "channels.configure":
        config = p.get("config") or {}
        secret = p.get("secret")
        if not isinstance(config, dict) or (secret is not None and not isinstance(secret, dict)):
            return {"ok": False, "error": "config and secret must be objects"}
        return await m.configure(_s(p, "platform"), config, secret or None, _account(p))
    if msg_type == "channels.quick_add":
        config = p.get("config") or {}
        secret = p.get("secret")
        if not isinstance(config, dict) or (secret is not None and not isinstance(secret, dict)):
            return {"ok": False, "error": "config and secret must be objects"}
        return await m.quick_add(_s(p, "platform"), config, secret or None, _account(p), _s(p, "link_target"))
    if msg_type == "channels.managed_create":
        return m.managed_create(_s(p, "manager_account") or DEFAULT_ACCOUNT, _s(p, "username"), _s(p, "name"))
    if msg_type == "channels.set_enabled":
        return await m.set_enabled(_s(p, "platform"), bool(p.get("enabled")), _account(p))
    if msg_type == "channels.confirm_plugin_hosts":
        return await m.confirm_plugin_hosts(_s(p, "platform"), _account(p))
    if msg_type == "channels.rename_account":
        return await m.rename_account(_s(p, "platform"), _account(p), _s(p, "name"))
    if msg_type == "channels.set_global_enabled":
        return await m.set_global_enabled(bool(p.get("enabled")))
    if msg_type == "channels.remove":
        return await m.remove(_s(p, "platform"), _s(p, "account") or None)
    if msg_type == "channels.pairing.list":
        return m.pairing_list(_s(p, "platform") or None)
    if msg_type == "channels.pairing.approve":
        return await m.pairing_approve(_s(p, "platform"), _s(p, "code"))
    if msg_type == "channels.pairing.reject":
        return await m.pairing_reject(_s(p, "platform"), _s(p, "code"))
    if msg_type == "channels.link.create":
        return m.link_create(_s(p, "platform"), _s(p, "target"), _account(p))
    if msg_type == "channels.allow.list":
        return m.allow_list(_s(p, "platform") or None)
    if msg_type == "channels.allow.remove":
        return await m.allow_remove(_s(p, "platform"), _s(p, "sender_id"), _account(p))
    if msg_type == "channels.locations":
        if p.get("all") is True:
            return m.all_locations()
        return m.locations(_s(p, "platform"), _account(p))
    if msg_type == "channels.bind" and _s(p, "group_chat_id"):
        return await m.group_chats.bind(_s(p, "group_chat_id"), _s(p, "platform"), _s(p, "mode"), _s(p, "chat_id"),
                                        _s(p, "thread_id"), _s(p, "title"), verbosity=_s(p, "verbosity"),
                                        account=_account(p))
    if msg_type == "channels.bind":
        return await m.bind(_s(p, "pane_id"), _s(p, "pane_name"), _s(p, "platform"), _s(p, "mode"),
                            _s(p, "chat_id"), _s(p, "thread_id"), _s(p, "title"), verbosity=_s(p, "verbosity"),
                            account=_account(p))
    if msg_type == "channels.unbind" and _s(p, "group_chat_id"):
        return await m.group_chats.unbind(_s(p, "group_chat_id"))
    if msg_type == "channels.unbind":
        return await m.unbind(_s(p, "pane_id"), reason=_s(p, "reason"), pane_name=_s(p, "pane_name"))
    if msg_type == "channels.park":
        return await m.park(_s(p, "pane_id"), pane_name=_s(p, "pane_name"), workspace_path=_s(p, "workspace_path"),
                            session_id=_s(p, "session_id"), agent=_s(p, "agent"))
    if msg_type == "channels.wake":
        return await m.wake_from_app(_s(p, "pane_id"), fresh=bool(p.get("fresh")))
    if msg_type == "channels.rebind":
        return await m.rebind(_s(p, "from_pane_id"), _s(p, "to_pane_id"))
    if msg_type == "channels.set_binding_options" and _s(p, "group_chat_id"):
        return await m.group_chats.set_verbosity(_s(p, "group_chat_id"), _s(p, "verbosity"))
    if msg_type == "channels.set_binding_options":
        return await m.set_binding_options(_s(p, "pane_id"), _s(p, "verbosity"))
    if msg_type == "channels.bindings":
        return m.bindings()
    if msg_type == "channels.overview":
        return m.overview()
    if msg_type == "channels.unbind_many":
        pane_ids = p.get("pane_ids")
        if not isinstance(pane_ids, list) or not all(isinstance(x, str) and x for x in pane_ids):
            return {"ok": False, "error": "pane_ids must be a list of pane ids"}
        return await m.unbind_many(pane_ids)
    if msg_type == "channels.focus_pane":
        return m.focus_pane(_s(p, "pane_id"))
    if msg_type == "channels.get_share_open_notify":
        return await _share_open_notify(m)
    if msg_type == "channels.share_targets":
        return m.share_targets()
    if msg_type == "channels.get_chat_rate":
        return {"ok": True, "max": m.store.chat_rate_max()}
    if msg_type == "channels.set_chat_rate":
        value = p.get("max")
        if value is not None and (not isinstance(value, int) or isinstance(value, bool)
                                  or not 1 <= value <= CHAT_RATE_SETTING_MAX):
            return {"ok": False, "error": f"max must be null or a whole number from 1 to {CHAT_RATE_SETTING_MAX}"}
        await run_in_db_thread(m.store.set_chat_rate_max, value)
        return {"ok": True, "max": m.store.chat_rate_max()}
    if msg_type == "channels.get_chat_language":
        return {"ok": True, "language": m.store.chat_language()}
    if msg_type == "channels.set_chat_language":
        try:
            await m.set_chat_language(p.get("language"))
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "language": m.store.chat_language()}
    if msg_type == "channels.set_share_open_notify":
        await run_in_db_thread(m.store.set_share_open_notify, bool(p.get("enabled")))
        return await _share_open_notify(m)
    return {"ok": False, "error": f"unknown request {msg_type}"}


MESSAGE_TYPES = (
    "channels.list", "channels.configure", "channels.quick_add", "channels.managed_create", "channels.set_enabled", "channels.rename_account",
    "channels.confirm_plugin_hosts",
    "channels.set_global_enabled",
    "channels.remove", "channels.pairing.list", "channels.pairing.approve", "channels.pairing.reject",
    "channels.link.create", "channels.allow.list", "channels.allow.remove", "channels.locations", "channels.bind",
    "channels.unbind", "channels.park", "channels.wake", "channels.rebind", "channels.bindings", "channels.set_binding_options",
    "channels.overview", "channels.unbind_many", "channels.focus_pane",
    "channels.get_share_open_notify", "channels.set_share_open_notify", "channels.share_targets",
    "channels.get_chat_rate", "channels.set_chat_rate",
    "channels.get_chat_language", "channels.set_chat_language",
    "channels.agent_request.list", "channels.agent_request.decide", "channels.agent_request.finish",
)


async def _agent_request(session: "Session", m: ChannelManager, msg_type: str, p: dict) -> dict[str, Any]:
    """An agent's request (channels_* MCP tools): only a main window lists or decides one."""
    from .. import app

    if not app.is_main_window(session):
        return {"ok": False, "error": "only a Navide main window decides agent requests"}
    if msg_type == "channels.agent_request.list":
        return {"ok": True, "requests": [agent_requests.public(r) for r in agent_requests.registry.pending()]}
    if msg_type == "channels.agent_request.decide":
        return await agent_requests.decide(m, _s(p, "id"), p.get("approve") is True)
    return await agent_requests.finish(_s(p, "id"), p.get("ok") is True, _s(p, "account"), _s(p, "error"))


async def handle(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    manager = get_manager()
    if manager is None:
        result: dict[str, Any] = {"ok": False, "error": "chat channels are not running"}
    else:
        try:
            if msg_type.startswith("channels.agent_request."):
                result = await _agent_request(session, manager, msg_type, payload or {})
            else:
                result = await _dispatch(manager, msg_type, payload or {})
        except ValueError as exc:
            result = {"ok": False, "error": str(exc)}
        except Exception as exc:  # noqa: BLE001 — answer instead of dropping the request
            log.exception("channels: %s failed", msg_type)
            result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    await session.send_json(make_response(msg_id, msg_type, result))
