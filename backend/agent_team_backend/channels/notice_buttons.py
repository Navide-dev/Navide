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
A pane's health buttons (PERSISTED) are kept on disk and survive a restart.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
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

#: A pane's health buttons (bring back, reclaim, reclaim anyway, restart, reconnect, bring
#: back now, which conversation) are
#: also kept on disk: they are the card a user comes back to after Navide restarted, and
#: "this button has expired" there left them nothing to press (12-17).
PERSISTED = frozenset({"rs", "rk", "rf", "rb", "rc", "ro", "cs"})
STORE_NAME = "notice-buttons.json"

#: What a handler returns for a refusal pressing again cannot change: the token is spent,
#: as it is by True (the press did what the button stands for); anything else gives it back.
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
    """Token -> (action, args), for TTL_S or until its action is done. Given ``store``,
    the tokens of PERSISTED actions are also kept in that file (0600), so they survive
    a restart."""

    def __init__(self, clock: Callable[[], float] = time.monotonic,
                 store: Callable[[], Path] | None = None, wall: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._items: OrderedDict[str, Entry] = OrderedDict()
        self._store = store
        self._wall = wall

    def issue(self, action: str, **args: Any) -> str:
        """The callback data of a new button for ``action`` with ``args``."""
        self._prune()
        token = secrets.token_urlsafe(9)
        entry = Entry(action, dict(args), self._clock())
        self._items[token] = entry
        while len(self._items) > MAX_TOKENS:
            self._items.popitem(last=False)
        self._keep(token, entry)
        return f"{CALLBACK_PREFIX}{action}:{token}"

    def lookup(self, data: str) -> tuple[str, Entry | None]:
        """(action, entry) for a press; entry None when the token is gone or never was."""
        action, _, token = data[len(CALLBACK_PREFIX):].partition(":")
        self._prune()
        entry = self._items.get(token) or self._kept(token)
        if entry is None or entry.action != action or self._clock() - entry.at >= TTL_S:
            return action, None
        return action, entry

    def take(self, data: str) -> tuple[str, Entry | None]:
        """Like lookup, and the token is held out while its press runs: a second press
        meanwhile finds it gone. ``give_back`` returns it when the action was not done."""
        action, entry = self.lookup(data)
        if entry is not None:
            token = data[len(CALLBACK_PREFIX):].partition(":")[2]
            self._items.pop(token, None)
            self._drop(token)
        return action, entry

    def give_back(self, data: str, entry: Entry) -> None:
        token = data[len(CALLBACK_PREFIX):].partition(":")[2]
        if self._clock() - entry.at < TTL_S:
            self._items[token] = entry
            self._keep(token, entry)

    def _prune(self) -> None:
        cutoff = self._clock() - TTL_S
        while self._items:
            token, entry = next(iter(self._items.items()))
            if entry.at >= cutoff:
                break
            del self._items[token]

    def clear(self) -> None:
        self._items.clear()

    # ── the PERSISTED tokens on disk ──────────────────────────────────────

    def _read(self) -> dict[str, Any]:
        if self._store is None:
            return {}
        try:
            data = json.loads(self._store().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        now = self._wall()
        return {t: e for t, e in data.items() if isinstance(e, dict) and now - float(e.get("at") or 0) < TTL_S}

    def _write(self, data: dict[str, Any]) -> None:
        if self._store is None:
            return
        path = self._store()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False)
            os.replace(tmp, path)
        except OSError:
            log.warning("channels: notice buttons not kept on disk", exc_info=True)

    def _keep(self, token: str, entry: Entry) -> None:
        if self._store is None or entry.action not in PERSISTED:
            return
        data = self._read()
        data[token] = {"action": entry.action, "args": entry.args,
                       "at": self._wall() - (self._clock() - entry.at)}
        while len(data) > MAX_TOKENS:
            data.pop(next(iter(data)))
        self._write(data)

    def _kept(self, token: str) -> Entry | None:
        """A PERSISTED token issued before this backend started."""
        kept = self._read().get(token) if self._store is not None else None
        if not kept or kept.get("action") not in PERSISTED or not isinstance(kept.get("args"), dict):
            return None
        age = self._wall() - float(kept["at"])
        return Entry(str(kept["action"]), dict(kept["args"]), self._clock() - age)

    def _drop(self, token: str) -> None:
        if self._store is None:
            return
        data = self._read()
        if data.pop(token, None) is not None:
            self._write(data)


def _store_path() -> Path:
    from ..applog import app_data_dir

    return app_data_dir() / STORE_NAME


REGISTRY = Registry(store=_store_path)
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
