"""Chat messages that failed to send, kept on disk and sent again.

A mirrored message (``Mirror.post``) or a notice (``Mirror.send(keep=True)``) that the
platform refused or never took is written to ``channel_outbound`` as the text that was
going out, by Guard's switch as it was then, and is sent again as it is kept; never a file,
never one with buttons. A background loop sends each one again with a growing delay (RETRY_BASE_S doubling, capped at RETRY_CAP_S), a
restart sending everything kept before it at once. One that still fails after RETRY_MAX_TRIES tries
or RETRY_FOR_S (URGENT_FOR_S for a notice only worth reading soon) is dropped, and the main bot's direct chats are told how many did not
get through; when the main bot's own messages are the ones lost, only the error ledger
hears of it (telling that chat would fail the same way).

A reply to a chat (``keep_reply``) is kept only when it is sure that it did not go out, and
is sent again once at most, when its bot is connected. When that fails, or REPLY_FOR_S has
passed, it is never sent: its own chat is told, in the words it is told a lost reply in. Such
a row counts ``tries`` below zero.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Any, Callable

from . import outgoing
from .base import Location
from .store import DEFAULT_ACCOUNT
from .text import chunk_for

if TYPE_CHECKING:
    from .manager import ChannelManager

log = logging.getLogger(__name__)

RETRY_MAX_TRIES = 10
RETRY_FOR_S = 24 * 3600.0
#: A notice that is only worth reading soon (an endpoint down, the app not answering, a
#: disk filling up, an account to sign in again or whose sign-in lapsed): given up after
#: this, never sent late.
URGENT_FOR_S = 3600.0
#: A reply that did not go out answers what was asked just now: never sent later than this.
REPLY_FOR_S = 3600.0
#: ``tries`` of a kept reply: its one more try is still to come / used up, so that only
#: telling the chat is left (counted down from there, one for each time that failed).
REPLY_WAITS = -1
REPLY_LOST = -2
#: ``owner`` of the notice that a message waits for a prompt, before the message's id: sent
#: again only while it still waits. After a restart the message is told of anew.
HELD_NOTICE = "held:"
RETRY_BASE_S = 30.0
RETRY_CAP_S = 3600.0
RETRY_TICK_S = 30.0
RETRY_BATCH = 50


def next_delay(tries: int) -> float:
    return min(RETRY_BASE_S * (2 ** max(0, tries - 1)), RETRY_CAP_S)


async def send_pieces(box: Any, platform: str, text: str, owner: str, *, reply_to: str = "",
                      plain: bool = False) -> tuple[list[str], str, Exception | None]:
    """Send ``text`` cut as the platform cuts it, one piece at a time: the ids sent, the
    text not sent yet ("" when all went) and the error that stopped it (None)."""
    pieces = chunk_for(platform, text) or [text]
    ids: list[str] = []
    for i, piece in enumerate(pieces):
        parts, j = [piece], 0
        try:
            if (out := outgoing.words(piece)) != piece:  # a mask may be longer than what it hides
                parts = chunk_for(platform, out)
            for j, part in enumerate(parts):
                ids += await box.submit(part, owner, None, reply_to if i == j == 0 else "", plain, first=True)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — the caller keeps what is left
            return ids, "\n".join([*(parts[j:] if j else [piece]), *pieces[i + 1:]]), exc
    return ids, "", None


def _direct_sender(loc: Location) -> str | None:
    """The person a direct chat is with, where its id says (Telegram: the user's id;
    DingTalk: "user:<id>"); None where the chat id is not the person's (Discord, Slack
    and the rest: their direct chats are a channel of their own, checked by binding only)."""
    if loc.platform == "telegram":
        return loc.chat_id
    if loc.platform == "dingtalk" and loc.chat_id.startswith("user:"):
        return loc.chat_id[len("user:"):]
    return None


class OutboundRetry:
    def __init__(self, manager: "ChannelManager", wall: Callable[[], float] = time.time) -> None:
        self.m = manager
        self._wall = wall
        self._task: asyncio.Task[None] | None = None

    def keep(self, loc: Location, text: str, owner: str = "",
             buttons: list[tuple[str, str]] | None = None, keep_for: float = RETRY_FOR_S) -> None:
        """Remember a message that did not go out, to be sent again. One with buttons never
        is: a button arriving late would answer a prompt or a card that has moved on."""
        if not text.strip() or buttons:
            return
        now = self._wall()
        try:
            self.m.store.add_outbound(loc, owner, text, now, now + next_delay(1), now + keep_for)
        except Exception as exc:  # noqa: BLE001 — losing it is what happened before
            log.warning("channels: a message that was not sent could not be kept: %s", exc)

    def keep_reply(self, loc: Location, text: str, owner: str = "") -> bool:
        """Remember a reply that surely did not go out, for its one more try. ``text`` "": it
        is not to be sent, and the chat is still to be told. False when it could not be kept."""
        now = self._wall()
        try:
            self.m.store.add_outbound(loc, owner, text, now, now + next_delay(1), now + REPLY_FOR_S,
                                      REPLY_WAITS if text else REPLY_LOST)
        except Exception as exc:  # noqa: BLE001
            log.warning("channels: a reply that was not sent could not be kept: %s", exc)
            return False
        return True

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = self.m._spawn(self._loop())

    async def _loop(self) -> None:
        # The first pass, right after a (re)start, sends everything kept before it at once.
        everything = True
        while True:
            try:
                await self.run_due(everything=everything)
                everything = False
            except Exception as exc:  # noqa: BLE001 — the loop must outlive one bad pass
                log.warning("channels: resending kept messages failed: %s", exc)
            await asyncio.sleep(RETRY_TICK_S)

    async def run_due(self, *, everything: bool = False) -> int:
        """Send every kept message that is due (``everything``: every kept one); returns how
        many went out."""
        now = self._wall()
        rows = await asyncio.to_thread(self.m.store.due_outbound, float("inf") if everything else now, RETRY_BATCH)
        sent = 0
        lost: list[dict[str, Any]] = []
        told: set[str] = set()  # chats told in this pass that replies to them are lost
        for row in rows:
            loc = Location(row["platform"], row["account"], row["chat_id"], row["thread_id"])
            if int(row["tries"]) < 0:
                sent += await self._reply_due(row, loc, now, told)
                continue
            owner = row["owner"]
            if owner.startswith(HELD_NOTICE):
                if not self.m._still_held(loc, owner[len(HELD_NOTICE):]):
                    await asyncio.to_thread(self.m.store.drop_outbound, row["id"])
                    continue
                owner = ""
            if now >= float(row["expires_at"]):
                # Its time has passed: given up unsent, never delivered late.
                await asyncio.to_thread(self.m.store.drop_outbound, row["id"])
                lost.append(row)
                continue
            if not self._still_wanted(loc):
                # Unbound, paused or no longer allowed since it was kept: it goes nowhere.
                await asyncio.to_thread(self.m.store.drop_outbound, row["id"])
                continue
            box = self.m.mirror._outbox(loc)
            if box is None:
                left, exc = row["text"], RuntimeError(f"{loc.platform} is not connected")
            else:
                _, left, exc = await send_pieces(box, loc.platform, row["text"], owner)
            if exc is not None:
                tries = int(row["tries"]) + 1
                if tries >= RETRY_MAX_TRIES or now + next_delay(tries) >= float(row["expires_at"]):
                    await asyncio.to_thread(self.m.store.drop_outbound, row["id"])
                    lost.append(row)
                    log.warning("channels: a kept message to %s dropped after %d tries: %s",
                                loc.platform, tries, exc)
                else:
                    # Only what did not go out is tried again, not the pieces already in the chat.
                    await asyncio.to_thread(self.m.store.bump_outbound, row["id"], tries, now + next_delay(tries),
                                            left)
                continue
            await asyncio.to_thread(self.m.store.drop_outbound, row["id"])
            sent += 1
        if lost:
            await self._tell_lost(lost)
        return sent

    async def _reply_due(self, row: dict[str, Any], loc: Location, now: float, told: set[str]) -> bool:
        """Send a kept reply its one more time, or tell its chat that it is lost; whether it went.
        A chat is told once for all of them."""
        tries = int(row["tries"])
        if not self._still_wanted(loc) or now >= float(row["created_at"]) + RETRY_FOR_S:
            await asyncio.to_thread(self.m.store.drop_outbound, row["id"])
            return False
        box = self.m.mirror._outbox(loc)
        adapter = self.m._adapters.get((loc.platform, loc.account))
        if box is None or adapter is None or not adapter.status.connected:
            # Waiting is not a try. Not due at every pass, so it never keeps the rest out of one.
            await asyncio.to_thread(self.m.store.bump_outbound, row["id"], tries, now + next_delay(2), row["text"])
            return False
        if tries == REPLY_WAITS:
            # Used up before it is sent: stopped half way, it may have gone, so it is not sent again.
            tries = REPLY_LOST
            await asyncio.to_thread(self.m.store.bump_outbound, row["id"], tries, now + next_delay(1), "")
            if now < float(row["expires_at"]):
                _, _, exc = await send_pieces(box, loc.platform, row["text"], row["owner"])
                if exc is None:
                    await asyncio.to_thread(self.m.store.drop_outbound, row["id"])
                    return True
                from . import share_cmds

                log.warning("channels: a kept reply to %s failed again: %s", loc.platform,
                            share_cmds.mask_links(str(exc)))
        if loc.key() in told or await self.m._tell_reply_lost(loc):
            told.add(loc.key())
            await asyncio.to_thread(self.m.store.drop_lost_replies, loc, now, REPLY_LOST)
        else:
            tries -= 1
            await asyncio.to_thread(self.m.store.bump_outbound, row["id"], tries, now + next_delay(-tries), "")
        return False

    def _still_wanted(self, loc: Location) -> bool:
        """What a new message there would need now: the place is still bound (and not
        paused), and a direct chat's sender is still on the bot's allowlist."""
        key = loc.key()
        if not any(b.location().key() == key for b in (*self.m.store.bindings(),
                                                        *self.m.store.group_chat_bindings())):
            return False
        if self.m._kind_at(loc) != "direct":
            return True
        sender = _direct_sender(loc)
        return sender is None or self.m.gate.is_allowed(loc.platform, sender, loc.account)

    async def _tell_lost(self, lost: list[dict[str, Any]]) -> None:
        from .. import error_ledger
        from . import redact

        main = [r for r in lost if r["account"] == DEFAULT_ACCOUNT]
        others = len(lost) - len(main)
        if main:
            where = ", ".join(sorted({r["platform"] for r in main}))
            error_ledger.record("backend", "error", "channels.outbound_lost", redact.redact_always(
                                f"{len(main)} message(s) to the main bot's chats ({where}) could not be sent"))
        if others:
            from . import notices

            text = notices.text(await self.m._lang(), "outbound_lost", n=others)
            for b in self.m._main_bot_chats():
                try:
                    await self.m.mirror.send(b.location(), redact.redact_outgoing(text))
                except Exception as exc:  # noqa: BLE001
                    log.warning("channels: telling %s about lost messages failed: %s", b.platform, exc)
