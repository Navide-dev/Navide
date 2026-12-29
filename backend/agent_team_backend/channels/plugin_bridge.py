"""Chat platforms a Navide plugin provides (API 1.5.0 ``contributes.channelAdapters``).

A plugin adapter is not a module here. The Electron Host announces the adapters of
the installed, enabled plugins (``channels.bridge.adapters``); a bot of one is a
``PluginChannelAdapter``, which implements ``ChannelAdapter`` by asking the Host
(``channels.bridge.request``) to forward each call to the plugin's own sandboxed
backend. Inbound messages and status come back as ``channels.bridge.inbound`` and
``channels.bridge.status``.

What stays the manager's, unchanged: the sender gate and pairing, allowlists, pane
bindings, mirroring, redaction (the plugin receives already-redacted text), and the
taint mark a delivered chat message puts on its pane.

What a plugin adapter does not get:

- **The credential.** Secret fields go to the Host, which keeps them in memory and
  substitutes them (``{{secret.<ref>.<key>}}``) only into the plugin's network
  requests to the hosts its adapter declares (channelBridge.ts in the Host). The
  plugin learns ``ref``, an opaque handle, and never a token.
- **Approvals.** A permission prompt mirrored to a plugin chat cannot be answered
  from it (TA-4 open question 2, shape 1): the plugin is the only witness of who
  spoke, so an answer through it would let a plugin approve a command by itself.
- **Buttons, files, new threads.** Not in this version.

The ``source`` seam (``InboundSource``) is where a message enters: today the Host's
subscription to the plugin backend. A webhook source (a platform that pushes to a
public URL) is a second source feeding the same ``on_inbound``, with no change to
the adapter or the manager.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import secrets
import time
from typing import TYPE_CHECKING, Any, Protocol

from ..ipc import make_error, make_response
from ..pending_registry import TIMEOUT, PendingRegistry
from . import redact
from .base import (
    AdapterStatus,
    Capabilities,
    ChannelSendError,
    Emit,
    InboundMessage,
    Location,
)
from .registry import PluginPlatform, parse_plugin_platform, plugin_platform, set_plugin_platforms
from .text import chunk_text

if TYPE_CHECKING:
    from ..app import Session

log = logging.getLogger(__name__)

REQUEST_TYPE = "channels.bridge.request"
RESULT_TYPE = "channels.bridge.result"
ADAPTERS_TYPE = "channels.bridge.adapters"
INBOUND_TYPE = "channels.bridge.inbound"
STATUS_TYPE = "channels.bridge.status"
MESSAGE_TYPES = (RESULT_TYPE, ADAPTERS_TYPE, INBOUND_TYPE, STATUS_TYPE)

#: A start may wait for the user to allow the plugin's native backend.
START_TIMEOUT_S = 120.0
#: One send, edit or typing call: the Host bounds the plugin's call at 30s.
CALL_TIMEOUT_S = 35.0
STOP_TIMEOUT_S = 10.0

# Inbound field limits: the plugin is untrusted, so every field is bounded.
_ID_MAX = 256
_NAME_MAX = 128
_TEXT_MAX = 32_000

_pending: PendingRegistry[dict[str, Any]] = PendingRegistry()
# The running plugin bots, by the ref the Host knows them by.
_live: dict[str, "PluginChannelAdapter"] = {}


class InboundSource(Protocol):
    """Where a plugin bot's messages come from. ``HostSubscriptionSource`` is the only
    one now; a webhook source is the planned second."""

    async def open(self, adapter: "PluginChannelAdapter") -> dict[str, Any]: ...

    async def close(self, adapter: "PluginChannelAdapter") -> None: ...


async def ask_host(op: str, args: dict[str, Any], timeout: float) -> dict[str, Any]:
    """The Host's answer to one bridge operation; ``{"ok": False, ...}`` when none came."""
    from .. import app
    from ..ipc import make_event

    request_id = f"cb:{secrets.token_hex(16)}"
    future = _pending.register(request_id)
    try:
        sent = await app.unicast_host(make_event(REQUEST_TYPE, {"request_id": request_id, "op": op, **args}))
        if not sent:
            return {"ok": False, "error": "Navide Host is not connected", "error_code": "HOST_UNAVAILABLE"}
        answer = await _pending.wait(request_id, future, timeout=timeout)
    finally:
        _pending.discard(request_id)
    if answer is TIMEOUT or not isinstance(answer, dict):
        return {"ok": False, "error": "Navide Host did not answer", "error_code": "HOST_TIMEOUT"}
    return answer


class HostSubscriptionSource:
    """The Host binds the plugin's backend, keeps a subscription to its
    ``channel.inbound`` / ``channel.status`` events open and calls ``channel.start``."""

    async def open(self, adapter: "PluginChannelAdapter") -> dict[str, Any]:
        return await ask_host("start", adapter.start_args(), START_TIMEOUT_S)

    async def close(self, adapter: "PluginChannelAdapter") -> None:
        await ask_host("stop", {"ref": adapter.ref}, STOP_TIMEOUT_S)


def _error_text(answer: dict[str, Any], fallback: str) -> str:
    error = answer.get("error")
    if isinstance(error, dict):
        error = error.get("message")
    text = error if isinstance(error, str) and error.strip() else fallback
    return redact.redact_text(text[:300])


class PluginChannelAdapter:
    """One bot of a plugin platform; every call goes through the Host."""

    def __init__(self, spec: PluginPlatform, config: dict[str, Any], secret: dict[str, Any],
                 *, account: str = "default", source: InboundSource | None = None) -> None:
        self.spec = spec
        self.platform = spec.platform
        self.account = account
        self.capabilities = Capabilities(
            threads=False, create_location=False, edit=spec.edit, typing=spec.typing,
            buttons=False, text_limit=spec.text_limit,
        )
        self.status = AdapterStatus()
        self.plugin_id = spec.plugin_id
        self.plugin_version = spec.plugin_version
        secret_keys = {f.key for f in spec.fields if f.secret}
        plain_keys = {f.key for f in spec.fields if not f.secret}
        self._secret = {k: str(v) for k, v in secret.items() if k in secret_keys and isinstance(v, str) and v}
        missing = [f.label for f in spec.fields if not f.optional and not (
            self._secret.get(f.key) if f.secret else str(config.get(f.key) or "").strip())]
        if missing:
            raise ValueError(f"missing {', '.join(missing)}")
        for value in self._secret.values():
            redact.add_secret(value)
        self._config = {k: str(config.get(k) or "").strip() for k in plain_keys if str(config.get(k) or "").strip()}
        # Opaque: names this bot to the Host and the plugin; never derived from the secret.
        self.ref = secrets.token_hex(16)
        self._source: InboundSource = source or HostSubscriptionSource()
        self._emit: Emit | None = None
        self._open_task: asyncio.Task[None] | None = None

    def start_args(self) -> dict[str, Any]:
        return {
            "ref": self.ref, "platform": self.platform, "plugin_id": self.plugin_id,
            "plugin_version": self.plugin_version, "adapter_id": self.spec.adapter_id,
            "account": self.account, "config": dict(self._config), "secret": dict(self._secret),
        }

    # --- lifecycle ------------------------------------------------------------

    async def start(self, emit: Emit) -> None:
        self._emit = emit
        _live[self.ref] = self
        self.status.lifecycle = "starting"
        self._open_task = asyncio.ensure_future(self._open())

    async def _open(self) -> None:
        try:
            answer = await self._source.open(self)
        except Exception as exc:  # noqa: BLE001 — surfaced as the bot's status
            answer = {"ok": False, "error": str(exc)}
        if _live.get(self.ref) is not self:
            return
        if answer.get("ok") is not True:
            self.status.lifecycle = "blocked"
            self.status.connected = False
            self.status.last_error = _error_text(answer, "the plugin could not start this bot")
            log.warning("channels: %s/%s did not start: %s", self.platform, self.account, self.status.last_error)
            return
        if self.status.lifecycle == "starting":
            self.status.lifecycle = "recovering"  # until the plugin reports itself connected

    async def stop(self) -> None:
        if _live.get(self.ref) is self:
            del _live[self.ref]
        if self._open_task is not None and not self._open_task.done():
            self._open_task.cancel()
        self.status.lifecycle = "stopped"
        self.status.connected = False
        try:
            await self._source.close(self)
        except Exception:  # noqa: BLE001
            log.exception("channels: stopping %s/%s at the Host failed", self.platform, self.account)

    # --- outbound -------------------------------------------------------------

    async def _call(self, op: str, args: dict[str, Any]) -> dict[str, Any]:
        if _live.get(self.ref) is not self:
            raise ChannelSendError(f"{self.spec.display_name} bot is not running")
        answer = await ask_host(op, {"ref": self.ref, **args}, CALL_TIMEOUT_S)
        if answer.get("ok") is not True:
            # A plugin call that may have reached the platform is never retried.
            raise ChannelSendError(_error_text(answer, f"{self.spec.display_name} did not take the message"),
                                   retryable=answer.get("error_code") == "HOST_UNAVAILABLE")
        result = answer.get("result")
        return result if isinstance(result, dict) else {}

    async def send_text(
        self, loc: Location, text: str, *, buttons: list[tuple[str, str]] | None = None
    ) -> list[str]:
        ids: list[str] = []
        for chunk in chunk_text(text, self.capabilities.text_limit) or [text or "…"]:
            result = await self._call("send", {"chatId": loc.chat_id, "threadId": loc.thread_id, "text": chunk})
            message_id = result.get("messageId")
            ids.append(message_id[:_ID_MAX] if isinstance(message_id, str) else "")
        return ids

    async def edit_text(self, loc: Location, message_id: str, text: str) -> None:
        if not self.capabilities.edit:
            return
        await self._call("edit", {"chatId": loc.chat_id, "threadId": loc.thread_id,
                                  "messageId": message_id, "text": text[: self.capabilities.text_limit]})

    async def send_typing(self, loc: Location) -> None:
        if not self.capabilities.typing:
            return
        try:
            await self._call("typing", {"chatId": loc.chat_id, "threadId": loc.thread_id})
        except ChannelSendError:
            pass  # a typing indicator is best effort

    async def create_location(self, chat_id: str, title: str) -> Location:
        raise ChannelSendError(f"{self.spec.display_name} cannot create a chat from Navide")

    def token_fingerprint(self) -> str:
        """sha256 of the secret fields, the key of the manager's token lease."""
        canonical = json.dumps(self._secret, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        return hashlib.sha256(f"{self.platform}\0{canonical}".encode()).hexdigest()

    # --- what the plugin reports ---------------------------------------------

    def on_status(self, raw: dict[str, Any]) -> None:
        connected = raw.get("connected") is True
        reconnected = connected and not self.status.connected
        self.status.connected = connected
        identity, name, error = raw.get("identity"), raw.get("displayName"), raw.get("error")
        if isinstance(identity, str):
            self.status.identity = identity.strip()[:_NAME_MAX]
        if isinstance(name, str):
            self.status.display_name = name.strip()[:_NAME_MAX]
        if connected:
            self.status.lifecycle = "ready"
            self.status.last_error = ""
            self.status.reconnect_attempts = 0
            if reconnected:  # one still connected may say so again and again
                self.status.last_connected_at = time.time()
        else:
            self.status.lifecycle = "blocked" if raw.get("fatal") is True else "recovering"
            self.status.last_error = redact.redact_text(error.strip()[:300]) if isinstance(error, str) else ""

    def to_inbound(self, raw: dict[str, Any]) -> InboundMessage | None:
        """The plugin's message as an InboundMessage, or None when any field is off."""
        def text_of(key: str, limit: int, required: bool = False) -> str | None:
            value = raw.get(key, "")
            if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
                return None
            return value

        chat_id, sender_id, message_id = (text_of(k, _ID_MAX, True) for k in ("chatId", "senderId", "messageId"))
        thread_id, reply_to_id = text_of("threadId", _ID_MAX), text_of("replyToId", _ID_MAX)
        sender_name, text = text_of("senderName", _NAME_MAX), text_of("text", _TEXT_MAX, True)
        is_direct, ts = raw.get("isDirect"), raw.get("ts", time.time())
        if (None in (chat_id, sender_id, message_id, thread_id, reply_to_id, sender_name, text)
                or not isinstance(is_direct, bool)
                or isinstance(ts, bool) or not isinstance(ts, (int, float)) or not math.isfinite(ts)):
            return None
        return InboundMessage(
            platform=self.platform, account=self.account, chat_id=chat_id or "", thread_id=thread_id or "",
            sender_id=sender_id or "", sender_name=(sender_name or "").strip() or (sender_id or ""),
            text=text or "", message_id=message_id or "", is_direct=is_direct, ts=float(ts),
            reply_to_id=reply_to_id or "",
        )


def create_plugin_adapter(platform: str, config: dict[str, Any], secret: dict[str, Any]) -> PluginChannelAdapter:
    spec = plugin_platform(platform)
    if spec is None:
        raise ValueError(f"{platform}: the Navide plugin providing it is not installed or not enabled")
    return PluginChannelAdapter(spec, config, secret, account=str(config.get("account") or "default"))


# --- the Host's side of the bridge ---------------------------------------------------


async def on_inbound(payload: dict[str, Any]) -> bool:
    adapter = _live.get(str(payload.get("ref") or ""))
    raw = payload.get("message")
    if adapter is None or adapter._emit is None or not isinstance(raw, dict):  # noqa: SLF001
        return False
    msg = adapter.to_inbound(raw)
    if msg is None:
        log.warning("channels: %s/%s sent a malformed message; dropped", adapter.platform, adapter.account)
        return False
    adapter.status.last_inbound_at = time.time()
    await adapter._emit(msg)  # noqa: SLF001
    return True


def on_status(payload: dict[str, Any]) -> bool:
    adapter = _live.get(str(payload.get("ref") or ""))
    raw = payload.get("status")
    if adapter is None or not isinstance(raw, dict):
        return False
    adapter.on_status(raw)
    return True


async def on_adapters(payload: dict[str, Any]) -> None:
    raw = payload.get("adapters")
    parsed = [p for p in (parse_plugin_platform(a) for a in (raw if isinstance(raw, list) else [])) if p]
    set_plugin_platforms(parsed)
    from . import get_manager

    manager = get_manager()
    if manager is not None:
        await manager.refresh_plugin_platforms()


async def handle(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    """The Host's bridge messages; only the authenticated Host session may send them."""
    if not getattr(session, "host_authenticated", False):
        await session.send_json(make_error(msg_id, msg_type, "UNAUTHORIZED", "Host session is not authenticated"))
        return
    if not isinstance(payload, dict):
        await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", f"{msg_type} is malformed"))
        return
    if msg_type == RESULT_TYPE:
        request_id, response = payload.get("request_id"), payload.get("response")
        if not isinstance(request_id, str) or not isinstance(response, dict):
            await session.send_json(make_error(msg_id, msg_type, "BAD_REQUEST", f"{msg_type} is malformed"))
            return
        result: dict[str, Any] = {"delivered": _pending.resolve(request_id, response)}
    elif msg_type == ADAPTERS_TYPE:
        await on_adapters(payload)
        # The Host stops any bot it still runs that this process no longer
        # knows (a restarted backend), so a plugin never keeps an orphan loop.
        result = {"ok": True, "live": sorted(_live)}
    elif msg_type == INBOUND_TYPE:
        result = {"delivered": await on_inbound(payload)}
    else:
        result = {"delivered": on_status(payload)}
    await session.send_json(make_response(msg_id, msg_type, result))
