"""``notifications/tools/list_changed`` for the CLIs known to act on it.

/plan-mcp is stateless with JSON responses: a POST can carry no notification,
and the only way to reach a client unprompted is the GET stream it opens
itself (the one :mod:`agent_team_backend.mcp_connect_watch` follows). So:

- ``initialize`` advertises ``tools.listChanged: true`` only to a pane whose
  CLI vendor declares ``mcp_tools_list_changed`` (grade A or B evidence, see
  :class:`agent_team_backend.cli_vendors.base.VendorSpec`). Every other caller
  gets the initialize response it always got, byte for byte.
- Only such a pane's GET stream is recorded; when the visible tool list
  changes (a built-in plugin enabled or disabled, a plugin agent-tools
  snapshot applied) each recorded stream is sent the notification.

Nothing else changes: the core still pre-registers every tool, plan_* among
them, for every caller, so a CLI that ignores the notification sees the list
it always saw.
"""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import json
import logging
from typing import Any

from mcp import types
from mcp.shared.message import SessionMessage

_log = logging.getLogger(__name__)

#: The /plan-mcp request being served: (caller, HTTP method). Set by the ASGI
#: endpoint before the SDK starts the request's server task, which copies it.
_request: contextvars.ContextVar[tuple[Any, str] | None] = contextvars.ContextVar(
    "plan_mcp_list_changed_request", default=None
)

#: Live GET streams of supported panes: write stream -> (loop, pane id).
_streams: dict[Any, tuple[asyncio.AbstractEventLoop, str]] = {}
#: Fingerprint of the tools/list last announced (None = not yet taken).
_fingerprint: str | None = None
_check_lock: asyncio.Lock | None = None


def set_request(caller: Any, method: str) -> contextvars.Token:
    return _request.set((caller, method))


def reset_request(token: contextvars.Token) -> None:
    _request.reset(token)


def caller_supports(caller: Any) -> bool:
    """Whether ``caller`` is a pane whose CLI vendor acts on list_changed."""
    if caller is None or getattr(caller, "kind", "") != "pane" or not caller.pane_id:
        return False
    from agent_team_backend import agent_messaging
    from agent_team_backend.cli_vendors.registry import vendor

    pane = agent_messaging.get(caller.pane_id)
    spec = vendor(pane.agent_key) if pane is not None else None
    return bool(spec is not None and spec.mcp_tools_list_changed)


def _current_supports() -> bool:
    current = _request.get()
    return current is not None and caller_supports(current[0])


def install(lowlevel: Any) -> None:
    """Wrap the low-level server's per-request hooks (the session manager
    calls both once per request, inside the request's context)."""
    original_options = lowlevel.create_initialization_options
    original_run = lowlevel.run

    def create_initialization_options(notification_options: Any = None, experimental_capabilities: Any = None) -> Any:
        if notification_options is None and _current_supports():
            from mcp.server.lowlevel import NotificationOptions

            notification_options = NotificationOptions(tools_changed=True)
        options = original_options(notification_options, experimental_capabilities)
        from agent_team_backend.mcp_server.plugin_agent_tools import instructions_for

        current = _request.get()
        instructions = instructions_for(current[0] if current is not None else None)
        if instructions is not None:
            options = options.model_copy(update={"instructions": instructions})
        return options

    async def run(read_stream: Any, write_stream: Any, initialization_options: Any, *args: Any, **kwargs: Any) -> Any:
        current = _request.get()
        record = current is not None and current[1] == "GET" and caller_supports(current[0])
        if record:
            await _take_baseline()
            _streams[write_stream] = (asyncio.get_running_loop(), current[0].pane_id)
        try:
            return await original_run(read_stream, write_stream, initialization_options, *args, **kwargs)
        finally:
            if record:
                _streams.pop(write_stream, None)
                _forget_baseline_when_idle()

    lowlevel.create_initialization_options = create_initialization_options
    lowlevel.run = run


async def _visible_fingerprint() -> str:
    from agent_team_backend.mcp_server.server import list_visible_tools

    tools = await list_visible_tools()
    text = json.dumps(
        [tool.model_dump(mode="json", by_alias=True, exclude_none=True) for tool in tools],
        sort_keys=True, separators=(",", ":"), ensure_ascii=True,
    )
    return hashlib.sha256(text.encode()).hexdigest()


async def _take_baseline() -> None:
    global _fingerprint
    if _fingerprint is None:
        _fingerprint = await _visible_fingerprint()


def _forget_baseline_when_idle() -> None:
    """With no stream left nothing tracks the list, so the next stream takes a
    fresh baseline instead of comparing against one older than its own view."""
    global _fingerprint
    if not _streams:
        _fingerprint = None


def recorded_panes() -> list[str]:
    return sorted(pane for _, pane in _streams.values())


async def check() -> int:
    """Announce a changed tools/list to every recorded stream; returns how many
    were sent the notification. With no stream recorded nothing is computed."""
    global _fingerprint, _check_lock
    if not _streams:
        _fingerprint = None
        return 0
    if _check_lock is None:
        _check_lock = asyncio.Lock()
    async with _check_lock:
        now = await _visible_fingerprint()
        if now == _fingerprint:
            return 0
        _fingerprint = now
        sent = 0
        for stream, (loop, pane) in list(_streams.items()):
            if loop is asyncio.get_running_loop():
                sent += await _send(stream, pane)
            else:
                future = asyncio.run_coroutine_threadsafe(_send(stream, pane), loop)
                try:
                    sent += await asyncio.wrap_future(future)
                except Exception as err:  # noqa: BLE001 - one stream never stops the others
                    _log.warning("tools/list_changed to pane %s not sent: %s", pane, err)
        _log.info("tools/list changed: notified %d supported pane stream(s)", sent)
        return sent


async def _send(stream: Any, pane: str) -> int:
    message = SessionMessage(
        types.JSONRPCMessage(types.JSONRPCNotification(jsonrpc="2.0", method="notifications/tools/list_changed"))
    )
    try:
        await stream.send(message)
    except Exception as err:  # noqa: BLE001 - a closed stream is simply gone
        _streams.pop(stream, None)
        _forget_baseline_when_idle()
        _log.debug("tools/list_changed to pane %s dropped: %s", pane, err)
        return 0
    return 1


def schedule_check() -> None:
    """Run :func:`check` soon on the running loop; never raises."""
    if not _streams:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    task = loop.create_task(check(), name="plan-mcp-tools-list-changed")
    _pending.add(task)
    task.add_done_callback(_done)


_pending: set[asyncio.Task[int]] = set()


def _done(task: asyncio.Task[int]) -> None:
    _pending.discard(task)
    if not task.cancelled() and task.exception() is not None:
        _log.warning("tools/list_changed check failed: %s", task.exception())


def _reset_for_test() -> None:
    global _fingerprint, _check_lock
    _streams.clear()
    _fingerprint = None
    _check_lock = None
