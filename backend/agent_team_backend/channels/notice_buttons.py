"""Buttons on the chat notices that used to send the user back to the Navide window.

A notice offers what the window would: reconnect a pane, bring it back, download an
update, carry on a pipeline, point a schedule at another pane, reopen a webhook,
resume a plugin. Each button's callback data is a short token (``nv4:nb:<action>:<token>``)
standing for the action and its arguments, kept here in memory for TTL_S: Telegram
allows 64 bytes of callback data, too few for pane and job ids.

Who may press: the user in person (``ChannelManager.counts_as_user``), the same rule
as every other approval from a chat; an allowed sender pressing in a group is told to
press it in the direct chat instead. A token works until its action is done: one press
that did what it stands for spends it, so a second press cannot do it again. A press of
a token that is gone (spent, expired, or the backend restarted since) says so, and where
the action alone tells which card it was, the current card is sent again with live buttons.
"""

from __future__ import annotations

import logging
import secrets
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from . import notice_text

if TYPE_CHECKING:
    from .base import InboundMessage
    from .manager import ChannelManager

log = logging.getLogger(__name__)

CALLBACK_PREFIX = "nv4:nb:"
#: How long a notice's buttons keep working.
TTL_S = 48 * 3600
#: The most live tokens; the oldest go first past it.
MAX_TOKENS = 4096

#: A handler's answer for a press refused for good: the token is spent, though nothing was done.
REFUSED = "refused"

#: Returns True when the press did what the button stands for, which spends its token
#: (REFUSED spends it too); anything else gives it back for another press.
Handler = Callable[["ChannelManager", "InboundMessage", dict[str, Any], str], Awaitable[bool | str | None]]
Refresh = Callable[["ChannelManager", "InboundMessage", str], Awaitable[None]]


@dataclass(frozen=True)
class Entry:
    action: str
    args: dict[str, Any]
    at: float


class Registry:
    """Token -> (action, args), for TTL_S or until its action is done."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._items: OrderedDict[str, Entry] = OrderedDict()

    def issue(self, action: str, **args: Any) -> str:
        """The callback data of a new button for ``action`` with ``args``."""
        self._prune()
        token = secrets.token_urlsafe(9)
        self._items[token] = Entry(action, dict(args), self._clock())
        while len(self._items) > MAX_TOKENS:
            self._items.popitem(last=False)
        return f"{CALLBACK_PREFIX}{action}:{token}"

    def lookup(self, data: str) -> tuple[str, Entry | None]:
        """(action, entry) for a press; entry None when the token is gone or never was."""
        action, _, token = data[len(CALLBACK_PREFIX):].partition(":")
        self._prune()
        entry = self._items.get(token)
        if entry is None or entry.action != action or self._clock() - entry.at >= TTL_S:
            return action, None
        return action, entry

    def take(self, data: str) -> tuple[str, Entry | None]:
        """Like lookup, and the token is held out while its press runs: a second press
        meanwhile finds it gone. ``give_back`` returns it when the action was not done."""
        action, entry = self.lookup(data)
        if entry is not None:
            del self._items[data[len(CALLBACK_PREFIX):].partition(":")[2]]
        return action, entry

    def give_back(self, data: str, entry: Entry) -> None:
        token = data[len(CALLBACK_PREFIX):].partition(":")[2]
        if self._clock() - entry.at < TTL_S:
            self._items[token] = entry

    def _prune(self) -> None:
        cutoff = self._clock() - TTL_S
        while self._items:
            token, entry = next(iter(self._items.items()))
            if entry.at >= cutoff:
                break
            del self._items[token]

    def clear(self) -> None:
        self._items.clear()


REGISTRY = Registry()
#: action -> what a press does.
ACTIONS: dict[str, Handler] = {}
#: action -> how to send that kind of card again when its token is gone.
REFRESH: dict[str, Refresh] = {}


def action(code: str, *, refresh: Refresh | None = None) -> Callable[[Handler], Handler]:
    """Register ``code``'s press handler (and, optionally, how to resend its card)."""

    def register(fn: Handler) -> Handler:
        ACTIONS[code] = fn
        if refresh is not None:
            REFRESH[code] = refresh
        return fn

    return register


def button(lang: str, key: str, code: str, **args: Any) -> tuple[str, str]:
    """A (label, callback data) pair for a notice."""
    return notice_text.text(lang, key), REGISTRY.issue(code, **args)


async def press_in_group(manager: "ChannelManager", msg: "InboundMessage") -> None:
    """An allowed sender pressed a notice button in a group: only the direct chat acts."""
    await manager._reply(msg, notice_text.text(await manager._lang(), "press_in_private"))


async def press(manager: "ChannelManager", msg: "InboundMessage") -> None:
    """A notice button was pressed by the user in person: do what it stands for."""
    lang = await manager._lang()
    code, entry = REGISTRY.take(msg.callback_data)
    handler = ACTIONS.get(code)
    if entry is None or handler is None:
        await manager._reply(msg, notice_text.text(lang, "expired"))
        refresh = REFRESH.get(code)
        if refresh is not None:
            try:
                await refresh(manager, msg, lang)
            except Exception as exc:  # noqa: BLE001 — the expired reply already went out
                log.warning("channels: resending the %s card failed: %s", code, exc)
        return
    done = False
    try:
        done = await handler(manager, msg, entry.args, lang) in (True, REFUSED)
    except Exception as exc:  # noqa: BLE001 — a press always gets an answer
        log.warning("channels: notice button %s failed: %s", code, exc)
        await manager._reply(msg, notice_text.text(lang, "failed"))
    finally:
        if not done:
            REGISTRY.give_back(msg.callback_data, entry)
