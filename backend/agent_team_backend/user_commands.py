"""Receipts for instructions the user gave in person.

When Navide puts a message into a CLI pane that it knows the user wrote — a
Telegram direct message from an allowlisted sender, or text the user submitted in the
window — it issues a *receipt* for that pane and puts the receipt id into the
message envelope. An agent acting on that instruction passes the id back as
``user_instruction`` on a change tool; :mod:`change_gate` checks it here and,
when it holds, carries the change out without asking the user again.

A receipt is good for one pane and ``RECEIPT_TTL_S`` seconds. An agent may
hand an instruction on to another pane (``cli_send(on_behalf_of=...)``): the
recipient then gets a *relayed* receipt that remembers the whole chain, and a
chain longer than ``MAX_HOPS`` relays is refused. A relayed receipt expires
with the one it came from.

Receipts live in this process's memory only. They are never written to a log,
a file or anything that leaves the machine, and a restart forgets them — the
instruction is then simply confirmed the ordinary way.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import secrets
import threading
import time
from dataclasses import dataclass, field, replace
from typing import Any

log = logging.getLogger(__name__)

RECEIPT_TTL_S = 30 * 60
FOLLOWED_TTL_S = 5 * 60  # once the user said more in the same chat, while the pane has yet to be given that
MAX_HOPS = 3
SOURCES = ("telegram", "discord", "slack", "local")
#: Ids look like ``uc_<22 url-safe chars>``; anything else is not one of ours.
_PREFIX = "uc_"

#: Refusal reasons verify()/relay() answer with.
UNKNOWN = "unknown"
EXPIRED = "expired"
WRONG_PANE = "wrong-pane"
TOO_MANY_HOPS = "too-many-hops"
SAID_MORE = "said-more"


@dataclass(frozen=True)
class Receipt:
    receipt_id: str
    pane_id: str
    source: str
    text: str
    chat_ref: dict[str, Any]
    issued_at: float
    expires_at: float
    #: The receipt this one was relayed from ("" for an original).
    parent_id: str = ""
    #: The original receipt of the chain (itself for an original).
    root_id: str = ""
    #: Relays between the user and this pane: 0 for an original.
    hops: int = 0
    #: Pane ids the instruction passed through, the user's own pane first.
    chain: tuple[str, ...] = field(default_factory=tuple)
    #: The workspace of the pane the user spoke to; a relay keeps it, so an
    #: instruction never vouches for a change in another project.
    workspace: str = ""
    outlasted: bool = False  #: Other words came since (:func:`_end`): not for what is asked with Guard off too.
    followed: str = ""  #: The user said more in the same chat since; once voided, by which injection.
    cut_at: float = float("inf")  #: Followed: from when it needs what was said to have gone in (:func:`_unread`).
    behind: str = ""  #: The receipt it was made from while that had later words unread (:func:`_not_read`).

    def goes_on(self, said: list[Receipt]) -> bool:
        """Whether the same user said one of ``said`` in the same chat, both to this pane in person."""
        chat = [[r.chat_ref.get(k) for k in ("channel", "account", "chat_id", "sender_id")] for r in (self, *said) if not r.hops]
        return bool(self.chat_ref.get("sender_id")) and not self.hops and chat[0] in chat[1:]

    def public(self) -> dict[str, Any]:
        """What an audit row or a change request may show about the receipt.
        Never the id itself (it is usable while it lives): ``ref`` names the
        instruction, the same for every hop of it."""
        return {
            "ref": hashlib.sha256(self.root_id.encode()).hexdigest()[:16], "source": self.source,
            "text": self.text, "hops": self.hops, "chain": list(self.chain),
            "issued_at": self.issued_at, "workspace": self.workspace,
        }


@dataclass(frozen=True)
class Refusal:
    reason: str
    detail: str
    #: The instruction refused for this one change though it stands for others (:func:`verify`, ``latest``).
    standing: Receipt | None = None

    def __bool__(self) -> bool:  # a refusal is never a usable receipt
        return False


#: What an agent passes as ``user_instruction`` for the user's last line typed
#: into its own pane (that line carries no visible id).
LOCAL = "local"

_lock = threading.Lock()
_receipts: dict[str, Receipt] = {}
#: Receipts given in a chat, or passed on, that other words voided, until they
#: would have expired: only to know which chat to ask again in and to say why.
#: Nothing here vouches.
_voided: dict[str, Receipt] = {}
#: pane id -> when the newest line the user typed there that other words voided
#: would have expired. Never what the line said: only for a card's wording.
_typed_voided: dict[str, float] = {}
#: pane id -> the receipt of the last line the user typed there, until
#: anything else is put into that pane.
_local_latest: dict[str, str] = {}
#: receipt id -> the receipts of what the user said after it in the same chat -> how far that got:
#: "coming", "typed" (in, but the CLI may still hold it back from an agent at work), "in" or "lost".
_said_after: dict[str, dict[str, str]] = {}
#: Receipts that other words came after while Guard, or asking again, was off, and left alone
#: then: void once both are on (:func:`_both_on_again`). True: only for being as 0.2.59, so not
#: for what Guard keeps (:func:`verify`, ``strict``). In memory like the receipts.
_spared: dict[str, bool] = {}
_now = time.time

#: What :func:`origin_of` answers by: a second record of the receipts, kept by the
#: rules of 0.2.59, where a message ends an instruction as it is sent and one in
#: the queue is held for TRANSIT_TTL_S. It vouches for nothing.
_origin: dict[str, Receipt] = {}
#: pane id -> {receipt id: [deadline, inject id]}, as _in_transit.
_origin_transit: dict[str, dict[str, list[Any]]] = {}
#: pane id -> how much of _typed was there when a message was last sent to it:
#: 0.2.59 dropped that much, so it makes no line.
_origin_typed: dict[str, int] = {}


def _origin_sent(pane_id: str, keep: str = "") -> None:
    for rid in [r for r, rec in _origin.items() if r != keep and _same_pane(rec.pane_id, pane_id)]:
        del _origin[rid]
    if keep in _origin:
        _origin_transit[pane_id] = {keep: [_now() + TRANSIT_TTL_S, None]}
    else:
        _origin_transit.pop(pane_id, None)
    _origin_typed[pane_id] = len(_typed.get(pane_id, ""))


def _origin_injected(pane_id: str, text: str, inject_id: str) -> None:
    now, transit = _now(), {}
    for rid, (deadline, carrier) in _origin_transit.pop(pane_id, {}).items():
        if deadline > now and carrier in (None, inject_id):
            transit[rid] = [deadline, inject_id if carrier is None and rid in text else carrier]
    for rid in [r for r, rec in _origin.items() if r not in transit and _same_pane(rec.pane_id, pane_id)]:
        del _origin[rid]
    if transit:
        _origin_transit[pane_id] = transit


def _same_pane(a: str, b: str) -> bool:
    """Whether two pane ids name the same pane now (a reattach mints a new id
    and leaves the old one as an alias)."""
    if not a or not b:
        return False
    if a == b:
        return True
    try:
        from . import agent_messaging

        ea, eb = agent_messaging.current(a), agent_messaging.current(b)
    except Exception:  # noqa: BLE001 — no registry (tests): ids must match exactly
        return False
    return ea is not None and eb is not None and ea.pane_id == eb.pane_id


def _workspace_of(pane_id: str) -> str:
    try:
        from . import agent_messaging

        entry = agent_messaging.current(pane_id)
    except Exception:  # noqa: BLE001
        return ""
    return entry.workspace_path if entry is not None else ""


def _purge(now: float) -> None:
    for held in (_receipts, _voided, _origin):
        for rid in [r for r, rec in held.items() if rec.expires_at <= now]:
            del held[rid]
    for rid in [r for r in _said_after if r not in _receipts and r not in _voided]:
        del _said_after[rid]
    for rid in [r for r in _spared if r not in _receipts and r not in _voided]:
        del _spared[rid]
    for pane in [p for p, until in _typed_voided.items() if until <= now]:
        del _typed_voided[pane]


def _arrived(text: str, how: str = "in") -> None:
    """The agent is given ``text``. Typed or pushed in is not that yet: it may be cut short, go back
    to the queue or not be submitted, so for those the window's report counts (:func:`settled`)."""
    for after in _said_after.values():
        after.update((rid, how) for rid in after if rid in text and after[rid] != "in")


def turn_ended(pane_id: str) -> None:
    """The agent's turn ended: what was typed in during it is read before it does anything more. Only Claude
    Code's Stop hook says so. The window's own guess, by silence, may come while an agent still works: with
    any other CLI what was typed in stays unread, and an instruction before it is asked for until it expires."""
    with _lock:
        for rid, after in _said_after.items():
            rec = _receipts.get(rid) or _voided.get(rid)
            if rec is not None and _same_pane(rec.pane_id, pane_id):
                after.update((later, "in") for later, how in after.items() if how == "typed")


def _not_read(rid: str) -> bool:
    """Whether the user said more after ``rid`` that the agent is not known to have read."""
    return any(how != "in" for how in _said_after.get(rid, {}).values())


def _unread(rid: str) -> Refusal | None:
    """Why ``rid`` has to wait: the user said more since, which may take it back, and the pane was not given it."""
    after = list(_said_after.get(rid, {}).values())
    if coming := after.count("coming"):
        return Refusal(SAID_MORE, f"the user said more in the same chat after that instruction, and {coming} of those messages "
                       "have not come into this pane yet. They come in once this turn ends: read them, then decide whether "
                       "the instruction still stands")
    if "lost" in after:
        return Refusal(UNKNOWN, "a later message from the user never reached this pane, so the user is asked again")
    return None


def _look_first(rid: str) -> Refusal | None:
    """:func:`_unread`, and for what did go in a look at it: typed in while the agent works, it waits in the
    CLI's own queue, and the agent sees it with its next tool answer. This refusal is one, and names the
    receipt to go on with: calls sent along with this one cannot know it, however late they run."""
    if (why := _unread(rid)) is not None:
        return why
    if not (after := _said_after.get(rid)):
        return None
    looked = _PREFIX + secrets.token_urlsafe(16)
    _receipts[looked] = replace(rec := _receipts[rid], receipt_id=looked, behind=rec.behind or (rid if _not_read(rid) else ""))
    return Refusal(SAID_MORE, f"the user said more in the same chat after that instruction (messages: {len(after)}). Look at that "
                   f"first; if the instruction still stands, send this again with on_behalf_of={looked}")


def _void(rid: str) -> None:
    rec = _receipts.pop(rid)
    if rec.chat_ref or rec.hops:
        _voided[rid] = rec
    elif rec.source == LOCAL and not rec.hops:
        _typed_voided[rec.pane_id] = max(rec.expires_at, _typed_voided.get(rec.pane_id, 0.0))


def _end(rid: str) -> None:
    """Other words reached the pane: they void the receipt, or are only noted on it (:func:`_outlasts_messages`),
    and then not those that ended nothing in 0.2.59 (_origin): nothing is asked that was not asked then."""
    if _as_in_0259() and rid in _origin:
        _spared[rid] = True
        return
    if _outlasts_messages():
        _receipts[rid] = replace(_receipts[rid], outlasted=True)
    else:
        _void(rid)


def _both_on_again() -> None:
    """With Guard and asking again both on, what other words came after while either was off is void, as
    it would be had both been on. Asked before each use, so it holds however the switches were written."""
    if _as_in_0259():
        return
    with _lock:
        for rid in [r for r, rec in _receipts.items() if rec.outlasted or r in _spared]:
            _void(rid)
        for pane in [p for p, rid in _local_latest.items() if rid not in _receipts]:
            del _local_latest[pane]


def issue(pane_id: str, source: str, text: str, chat_ref: dict[str, Any] | None = None) -> str:
    """Issue a receipt for an instruction the user gave to ``pane_id``."""
    if source not in SOURCES:
        raise ValueError(f"source must be one of {SOURCES}")
    if not pane_id:
        raise ValueError("pane_id is required")
    now = _now()
    rid = _PREFIX + secrets.token_urlsafe(16)
    with _lock:
        _purge(now)
        _receipts[rid] = _origin[rid] = Receipt(
            receipt_id=rid, pane_id=pane_id, source=source, text=str(text or "")[:4000],
            chat_ref=dict(chat_ref or {}), issued_at=now, expires_at=now + RECEIPT_TTL_S,
            root_id=rid, chain=(pane_id,), workspace=_workspace_of(pane_id),
        )
    return rid


def issue_local(pane_id: str, text: str) -> str:
    """A receipt for a line the user typed into ``pane_id`` and submitted; it
    becomes what ``user_instruction="local"`` means for that pane."""
    rid = issue(pane_id, "local", text)
    with _lock:
        _local_latest[pane_id] = rid
    return rid


_ESCAPE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
#: pane id -> what the user has typed there since their last Enter.
_typed: dict[str, str] = {}
_TYPED_MAX = 8000
_PASTE_START, _PASTE_END = "\x1b[200~", "\x1b[201~"
#: Panes in the middle of a bracketed paste -> an end marker cut off by the end
#: of the last write (a long paste arrives in pieces).
_pasting: dict[str, str] = {}


def note_typed(pane_id: str, data: str) -> list[str]:
    """Feed keyboard input the user sent to ``pane_id`` from the window.

    Each Enter submits the line typed so far: a receipt is issued for it (see
    :func:`issue_local`). Escape sequences are dropped and backspace applied,
    so the receipt holds roughly the line the user saw. An Enter that follows
    ESC (Shift/Alt+Enter in most CLIs) is a newline inside the line, not a
    submit; so is a line break inside a bracketed paste. Returns the receipt
    ids issued.
    """
    if not pane_id or not data:
        return []
    issued: list[str] = []
    buf = _typed.get(pane_id, "")
    pasting = pane_id in _pasting
    data = _pasting.pop(pane_id, "") + data
    before = _origin_typed.pop(pane_id, 0)
    i = 0
    while i < len(data):
        before = min(before, len(buf))
        ch = data[i]
        if pasting:
            if data.startswith(_PASTE_END, i):
                pasting = False
                i += len(_PASTE_END)
                continue
            if ch == "\x1b" and _PASTE_END.startswith(data[i:]):
                break  # the rest of the marker comes with the next write
            if ch in "\r\n":
                buf += "\n"
            elif ch >= " " or ch == "\t":
                buf += ch
            i += 1
            continue
        if data.startswith(_PASTE_START, i):
            pasting = True
            i += len(_PASTE_START)
            continue
        if ch == "\x1b" and i + 1 < len(data) and data[i + 1] in "\r\n":
            buf += "\n"
            i += 2
            continue
        if ch == "\x1b":
            m = _ESCAPE.match(data, i)
            i = m.end() if m else i + 1
            continue
        if ch in "\r\n":
            line, since = buf.strip(), buf[before:].strip()
            buf = ""
            if line:
                issued.append(issue_local(pane_id, line))
                if not since:
                    with _lock:
                        _origin.pop(issued[-1], None)
        elif ch in "\x7f\b":
            buf = buf[:-1]
        elif ch == "\x15":  # Ctrl-U: kill line
            buf = ""
        elif ch == "\x03":  # Ctrl-C
            buf = ""
        elif ch >= " " or ch == "\t":
            buf += ch
        i += 1
    if pasting:
        _pasting[pane_id] = data[i:]
    _typed[pane_id] = buf[-_TYPED_MAX:]
    _origin_typed[pane_id] = max(0, min(before, len(buf)) - max(0, len(buf) - _TYPED_MAX))
    return issued


def carries_no_words(data: str) -> bool:
    """True when ``data`` is nothing but escape sequences and control keys: a
    terminal's own answers (focus, mouse) or keys such as Enter and Ctrl-U,
    which put no words in front of an agent."""
    return all(ch < " " or ch == "\x7f" for ch in _ESCAPE.sub("", data))


#: pane id -> {receipt id: deadline} for receipts on their way into that pane
#: (a delivery that carries one): the injection that types them in does not
#: void them. Injections into a pane go in order, so one typed in while a
#: receipt is in transit came before it, however long it waits; one whose envelope
#: never goes in (a failed or cancelled delivery) is dropped by :func:`settled`.
#: Each entry is [deadline, the inject id of the envelope that carries it]:
#: once its envelope has started (the id appeared), any other injection voids it.
#: The deadline is only for those in _went_in, which 0.2.59 kept that long.
_in_transit: dict[str, dict[str, list[Any]]] = {}
TRANSIT_TTL_S = 600
#: Receipts whose envelope was handed over while that voided nothing (Guard off):
#: _in_transit still has them waiting, as in 0.2.59. Once Guard is on they are not.
_went_in: set[str] = set()
#: pane id -> {message key: until when} for messages that have yet to void what the pane
#: holds (:func:`sent`): each does when the agent is given it, Guard on or off, and is
#: owed until its window says it went in. "" is one whose window gives it no key: owed
#: until anything goes in.
_owed: dict[str, dict[str, float]] = {}
#: message key -> the receipt that message carries, until its window says what became of it.
_carried: dict[str, str] = {}
#: (pane id, a pane its agent was shown) -> when, the last time.
_seen: dict[tuple[str, str], float] = {}


def _outlasts_messages() -> bool:
    """Whether other panes' messages leave the user's instructions alone, however they reach the agent: the user
    turned off asking again after one. The one place this is decided; Guard's own switch is not part of it."""
    from .guard import runtime

    return runtime.switched_off("recheck")


def _as_in_0259() -> bool:
    """Whether other words end only what they ended in 0.2.59: Guard, or asking again after a message, is off."""
    from .guard import runtime

    return _outlasts_messages() or (HANDOVER_FOLLOWS_GUARD and runtime.master_cached() is False)


def owes(pane_id: str) -> bool:
    """Whether a message on its way to ``pane_id`` has yet to void what it holds."""
    now = _now()
    return any(until > now for pane, keys in list(_owed.items()) if _same_pane(pane, pane_id) for until in list(keys.values()))


def _something_went_in(pane_id: str) -> None:
    for pane in [p for p in _owed if _same_pane(p, pane_id)]:
        _owed[pane].pop("", None)


def _carry(msg_key: str, receipt: str) -> None:
    for key in [k for k, rid in _carried.items() if rid not in _receipts]:
        del _carried[key]
    if msg_key and receipt in _receipts:
        _carried[msg_key] = receipt


def settled(msg_key: str, ok: bool, read: bool = False, withdrawn: bool = False) -> None:
    """The window says what became of the message ``msg_key``: it went in (``ok``), the agent
    having ``read`` it itself or not, or it did not. One that did not may still be read in the
    history, so it stays owed for as long as an instruction given by now lasts. One of the user's
    own that did not go in is missing for what they said before it, unless ``withdrawn``."""
    with _lock:
        rid = _carried.pop(msg_key, "") if msg_key else ""
        if ok:
            _arrived(rid, "in" if read else "typed")
        for after in _said_after.values() if not ok else ():
            if withdrawn:
                after.pop(rid, None)
            elif rid in after:
                after[rid] = "lost"
        for held in _in_transit.values():
            if rid in held and held[rid][1] is None and rid not in _went_in:
                del held[rid]  # it did not go in with its envelope, and no longer will
        panes = [pane for pane, keys in _owed.items() if msg_key and msg_key in keys]
        for pane in panes:
            if ok:
                del _owed[pane][msg_key]
            else:
                _owed[pane][msg_key] = _now() + RECEIPT_TTL_S
    for pane in panes if ok and read else ():
        handed_over(pane, "", "read")


def forget_local(pane_id: str, keep: str = "", msg_key: str = "", in_window: bool = False) -> None:
    """Something other than the user was put into ``pane_id``: the agent's
    next turn may be acting on that, so no instruction it holds vouches any
    more: "local", a chat receipt or one relayed to it. ``keep`` is the
    receipt the incoming delivery (``msg_key``) itself carries; it stays, on its way in.
    ``in_window``: a message that only waits in its window, of which 0.2.59 did not hear."""
    with _lock:
        if not in_window:
            _origin_sent(pane_id, keep)
        _carry(msg_key, keep)
        _local_latest.pop(pane_id, None)
        came, stay = [_receipts[keep]] if keep in _receipts else [], set()
        for rid in [r for r, rec in _receipts.items() if r != keep and _same_pane(rec.pane_id, pane_id)]:
            if (rec := _receipts[rid]).goes_on(came):
                stay.add(rid)
                _receipts[rid] = replace(rec, followed="chat", cut_at=min(rec.cut_at, _now() + FOLLOWED_TTL_S))
                _said_after.setdefault(rid, {})[keep] = "coming"
            else:
                _void(rid)
        if not stay:  # what a waiting message has yet to void
            _something_went_in(pane_id)
        if keep and keep in _receipts:
            waiting = {r: t for r, t in _in_transit.get(pane_id, {}).items() if r in stay - _went_in}
            _in_transit[pane_id] = {**waiting, keep: [_now() + TRANSIT_TTL_S, None]}
        else:
            _in_transit.pop(pane_id, None)
    if not in_window:
        _typed.pop(pane_id, None)


async def sent(pane_id: str, receipt: str = "", sender: str = "", msg_key: str = "") -> None:
    """A message from another pane, or a notice of Navide's (``msg_key``), is on its way to ``pane_id``, carrying
    ``receipt`` if any. Only waiting, it voids nothing, Guard on or off: it does once the agent is given it
    (:func:`injected`, :func:`handed_over`). Where neither would run for it, a
    pane with no terminal, it voids now, as :func:`forget_local`. So does one from
    a pane (``sender``) looked at since the instruction: the agent may have read there what it says."""
    from . import app

    live = app._TERMINALS is not None and bool(app._TERMINALS.live_session_ids_for_pane(pane_id))
    if not live and not _outlasts_messages():
        return forget_local(pane_id, keep=receipt, msg_key=msg_key, in_window=not msg_key)
    with _lock:
        if msg_key:
            _origin_sent(pane_id, receipt)
        _carry(msg_key, receipt)
        _owed.setdefault(pane_id, {})[msg_key] = float("inf")
        looked = max((at for (by, shown), at in _seen.items() if _same_pane(by, pane_id) and _same_pane(shown, sender)), default=0.0) if live else _now()
        coming = {receipt} | {rid for pane, held in _in_transit.items() if _same_pane(pane, pane_id)
                  for rid, (_, carrier) in held.items() if carrier is None and rid not in _went_in}
        for rid in [r for r, rec in _receipts.items() if rec.issued_at <= looked and r not in coming and _same_pane(rec.pane_id, pane_id)]:
            _end(rid)
        if receipt in _receipts:
            _in_transit.setdefault(pane_id, {})[receipt] = [_now() + TRANSIT_TTL_S, None]


def injected(pane_id: str, text: str, inject_id: str) -> None:
    """Text was typed into ``pane_id`` by Navide (not the user's keyboard), as
    part of the injection ``inject_id``; ``text`` is that injection so far.
    Every instruction the pane holds is void, but for the receipt on its way
    in (forget_local's ``keep``): it stays through the injection that carries
    it, and goes with the next one."""
    now = _now()
    lasts = _outlasts_messages()
    strict = lasts or _handover_counts_now() or owes(pane_id)
    with _lock:
        _origin_injected(pane_id, text, inject_id)
        transit: dict[str, list[Any]] = {}
        for rid, (deadline, carrier) in _in_transit.get(pane_id, {}).items():
            if rid not in _receipts or _receipts[rid].expires_at <= now or (carrier is not None and carrier != inject_id) or (
                    rid in _went_in and (strict or deadline <= now)):
                continue  # expired, or its envelope is in and this is something else
            transit[rid] = [deadline, inject_id if carrier is None and rid in text else carrier]
        said = [_receipts[r] for r, (_, carrier) in transit.items() if carrier == inject_id and r in _receipts]
        for rid, rec in [(r, rec) for ended in (_voided, _receipts) for r, rec in ended.items() if rec.followed == inject_id and rec.goes_on(said)]:
            _receipts[rid] = replace(rec, outlasted=False)  # its first part did not say yet whose words these are
            _voided.pop(rid, None)
        held = [r for r, rec in _receipts.items() if _same_pane(rec.pane_id, pane_id) and not (rec.followed and rec.goes_on(said))]
        if not transit:  # one left standing is still owed
            _something_went_in(pane_id)
        if not lasts:
            _local_latest.pop(pane_id, None)
        for rid in held:
            if rid not in transit:
                if not (rec := _receipts[rid]).outlasted:
                    _receipts[rid] = replace(rec, followed=rec.followed and inject_id)
                _end(rid)
            elif rid in _went_in and rid not in text:  # with Guard off these leave it alone
                _spared.setdefault(rid, False)
        if transit:
            _in_transit[pane_id] = transit
        else:
            _in_transit.pop(pane_id, None)
    _typed.pop(pane_id, None)


#: Whether words handed over without being typed in (:func:`handed_over`,
#: :func:`messages_read`) void what a pane holds. True: only while Guard is on or a
#: message is owed (_owed); otherwise instructions last as they did in 0.2.59. False: always.
#: Either way the user can turn it off by its own switch.
HANDOVER_FOLLOWS_GUARD = True
#: How long to wait for Guard's switch when nothing has read it yet.
GUARD_READ_S = 2.0


def _handover_counts_now() -> bool:
    """:func:`handover_counts` as far as it is known, for a caller that cannot wait."""
    from .guard import runtime

    return (not HANDOVER_FOLLOWS_GUARD or runtime.master_cached() is True) and not _outlasts_messages()


def went_in(pane_id: str, text: str) -> None:
    """``text`` was handed over while :func:`handover_counts` said no. Voids nothing."""
    seen_while_off(pane_id, text)
    with _lock:
        _went_in.intersection_update(_receipts)
        _went_in.update(rid for rid in _receipts if rid in text)
        _arrived(text)


def seen_while_off(pane_id: str, text: str) -> None:
    """The agent was given ``text`` while that voids nothing: only noted, for :func:`_both_on_again`."""
    with _lock:
        waiting = {rid for held in _in_transit.values() for rid, (_, carrier) in held.items() if carrier is None and rid not in _went_in}
        said = [rec for rid, rec in _receipts.items() if rid in text]
        for rid, rec in _receipts.items():
            if rid not in waiting and rid not in text and _same_pane(rec.pane_id, pane_id) and not (rec.followed and rec.goes_on(said)):
                _spared.setdefault(rid, False)


async def handover_counts(pane_id: str = "") -> bool:
    """Ask before calling either of the two, with the pane. Right after the start nothing has
    read Guard's switch: it is read then, and counts as on only when it cannot be."""
    from .guard import runtime

    if _outlasts_messages() or not HANDOVER_FOLLOWS_GUARD or owes(pane_id):
        return True
    guard = runtime.master_cached()
    if guard is None:
        try:
            guard = await asyncio.wait_for(asyncio.to_thread(lambda: runtime.store().master_enabled()), GUARD_READ_S)
        except Exception as error:  # noqa: BLE001 — unknown counts as on
            log.warning("user_commands: Guard's switch could not be read: %r", error)
    return guard is not False


def handed_over(pane_id: str, text: str, handover_id: str) -> None:
    """``text`` is about to be handed to the agent in ``pane_id`` without being
    typed in (a turn-end hand-over, or the agent reading its own messages).

    Every instruction the pane holds is void, as with :func:`injected`, but for
    a receipt whose own envelope has not gone in yet: however long that envelope
    has waited, and under whichever of the pane's ids it was filed. A receipt
    whose envelope ``text`` is stays until the next text. A line the user is
    still typing is left alone: nothing was written to the input box."""
    with _lock:
        _arrived(text)
        waiting: set[str] = set()
        for pane in [p for p in _in_transit if _same_pane(p, pane_id)]:
            left = {rid: [deadline, handover_id if rid in text else None]
                    for rid, (deadline, carrier) in _in_transit[pane].items() if carrier is None and rid not in _went_in}
            if left:
                _in_transit[pane] = left
                waiting |= left.keys()
            else:
                del _in_transit[pane]
        if not waiting:
            _something_went_in(pane_id)
        said = [_receipts[r] for r in waiting if r in text and r in _receipts]
        for rid in [r for r, rec in _receipts.items() if r not in waiting and _same_pane(rec.pane_id, pane_id) and not (rec.followed and rec.goes_on(said))]:
            _end(rid)
        for pane in [p for p, rid in _local_latest.items() if rid not in _receipts and _same_pane(p, pane_id)]:
            del _local_latest[pane]


#: (pane id, message uid, digest of the text shown) the agent has read already,
#: oldest first: reading the same words again is nothing new to it. In memory
#: like the receipts themselves, so both start over together.
_read_before: dict[tuple[str, str, str], None] = {}
_READ_BEFORE_MAX = 5000


def messages_read(pane_id: str, rows: list[dict[str, Any]], counts: bool = True) -> None:
    """The agent in ``pane_id`` is about to be shown ``rows``, messages others
    sent it: ``{uid, status, kind?, text}``. Words that never went into the
    pane (still waiting, failed, cancelled, or an ack, which never goes in)
    void what it holds, the first time they are shown. A delivered message did
    that when it went in, so looking back at it changes nothing. ``counts``: what
    :func:`handover_counts` said; if not, this voids nothing."""
    unseen = []
    for row in rows:
        if row.get("status") == "delivered" and row.get("kind") != "ack":
            continue
        text, uid = str(row.get("text") or ""), str(row.get("uid") or "")
        key = (pane_id, uid, hashlib.sha256(text.encode("utf-8", "replace")).hexdigest())
        if not text or (uid and key in _read_before):
            continue
        if counts and not _outlasts_messages():  # those that ended nothing do once they are read with the switch on
            _read_before[key] = None
        unseen.append(text)
    while len(_read_before) > _READ_BEFORE_MAX:
        del _read_before[next(iter(_read_before))]
    if unseen and not counts:
        seen_while_off(pane_id, "\n".join(unseen))
    elif unseen:
        handed_over(pane_id, "\n".join(unseen), "read:" + secrets.token_hex(8))


def others_seen(pane_id: str, shown: list[str]) -> None:
    """Its agent is about to be shown the words of other panes (``shown``): a message still waiting may say the same,
    so it counts as read. One they send later may too (:func:`sent`)."""
    _seen.update({(pane_id, pane): _now() for pane in shown})
    if owes(pane_id):
        unkeyed = [pane for pane, keys in list(_owed.items()) if "" in keys and _same_pane(pane, pane_id)]
        handed_over(pane_id, "", "seen")
        for pane in unkeyed:
            _owed[pane][""] = float("inf")  # the message itself is still to come


def _resolve_local(caller_pane_id: str) -> str:
    with _lock:
        rid = _local_latest.get(caller_pane_id)
        if rid is None:
            for pane, candidate in _local_latest.items():
                if _same_pane(pane, caller_pane_id):
                    return candidate
    return rid or ""


def _lookup(receipt_id: str, now: float) -> Receipt | Refusal:
    rid = str(receipt_id or "").strip()
    if not rid.startswith(_PREFIX):
        return Refusal(UNKNOWN, "that is not a receipt Navide issued")
    with _lock:
        rec = _receipts.get(rid)
        if rec is not None and rec.expires_at <= now:
            del _receipts[rid]
            return Refusal(EXPIRED, "the instruction is more than 30 minutes old")
        if rec is not None and rec.cut_at <= now and (why := _unread(rid)) is not None:
            return why
        voided = rid in _voided
    if voided:
        return Refusal(UNKNOWN, "the pane was given other words after that instruction, so the user is asked again")
    if rec is None:
        return Refusal(UNKNOWN, "no such receipt (it may have expired, or Navide restarted)")
    return rec


def heard_since(rec: Receipt) -> bool:
    """Whether the pane was given other words after ``rec``, also those that ended nothing in 0.2.59: what
    asks for the user's latest word, and is no matter of Guard's, goes by this."""
    return rec.outlasted or _spared.get(rec.receipt_id, False)


def last_heard(rec: Receipt) -> bool:
    """Whether ``rec`` is the last the pane was given, whatever is off: :func:`heard_since` leaves out
    words that void nothing with Guard off."""
    return not rec.outlasted and rec.receipt_id not in _spared


def verify(receipt_id: str, caller_pane_id: str, strict: bool = False, latest: bool = False) -> Receipt | Refusal:
    """The receipt, if it may vouch for a change ``caller_pane_id`` makes. ``strict``: for what Guard keeps
    (guard_off.keeps), which other words end though they ended nothing in 0.2.59. ``latest``: for what cannot
    be taken back (guard_off.needs_latest); with both switches on it needs all the user said since to be read."""
    _both_on_again()
    if str(receipt_id or "").strip() == LOCAL:
        receipt_id = _resolve_local(caller_pane_id)
        if not receipt_id:
            return Refusal(UNKNOWN, "nothing the user typed into this pane since the last message from elsewhere")
    rec = _lookup(receipt_id, _now())
    if isinstance(rec, Refusal):
        return rec
    if not _same_pane(rec.pane_id, caller_pane_id):
        return Refusal(WRONG_PANE, "that instruction was given to another pane")
    if latest and not _as_in_0259():
        with _lock:
            behind = _not_read(rec.receipt_id) or _not_read(rec.behind)
        if behind:
            return Refusal(SAID_MORE, "the user said more in the same chat after that instruction, and it is not known "
                           "to have been read here, so the user is asked again", standing=rec)
    if strict and heard_since(rec):
        if not _outlasts_messages() and not rec.outlasted:
            return Refusal(UNKNOWN, "the pane was given other words after that instruction, so the user is asked again")
        return replace(rec, outlasted=True)
    return rec


def voided_in_chat(receipt_id: str, caller_pane_id: str) -> dict[str, Any]:
    """The chat an instruction ``caller_pane_id`` held was given in, once other
    words voided it: where its card belongs. Empty for any other id."""
    rid = str(receipt_id or "").strip()
    with _lock:
        rec = _voided.get(rid) or (_receipts.get(rid) if _spared.get(rid) else None)
    if rec is None or rec.expires_at <= _now() or not _same_pane(rec.pane_id, caller_pane_id):
        return {}
    return dict(rec.chat_ref)


def voided_here(receipt_id: str, caller_pane_id: str) -> bool:
    """Whether ``receipt_id`` is an instruction the user gave this very pane
    that other words voided. It decides only what a card says, never whether
    the change is asked. False when unsure: one relayed from another pane, one
    expired, or none given; and with Guard off, where cards read as in 0.2.59."""
    if not _handover_counts_now():
        return False
    given, now = str(receipt_id or "").strip(), _now()
    with _lock:
        if given == LOCAL:
            return any(until > now and _same_pane(pane, caller_pane_id) for pane, until in _typed_voided.items())
        rec = _voided.get(given)
    return rec is not None and not rec.hops and rec.expires_at > now and _same_pane(rec.pane_id, caller_pane_id)


#: What :func:`origin_of` answers.
ORIGIN_LOCAL = "local"
ORIGIN_CHAT = "chat"
ORIGIN_UNKNOWN = "unknown"


def origin_of(pane_id: str) -> tuple[str, str | None]:
    """Where the instruction ``pane_id`` is acting on came from, as its
    receipts tell: ``(origin, channel)``.

    The newest live receipt the pane holds decides, by the rules of 0.2.59
    (_origin), not by whether it still vouches for a change: one for a line
    the user typed here is ``local``; one for a chat message (or relayed from
    one) is ``chat`` with its channel. With none (nothing the user said, or
    something else put into the pane since) it is ``unknown``: a plugin must
    treat that as "not known to be local". Nothing an agent passes changes it.
    """
    now = _now()
    with _lock:
        live = [rec for rec in _origin.values() if rec.expires_at > now]
    held = [rec for rec in live if _same_pane(rec.pane_id, pane_id)]
    if not held:
        return ORIGIN_UNKNOWN, None
    newest = max(held, key=lambda rec: rec.issued_at)
    if newest.outlasted:
        return ORIGIN_UNKNOWN, None
    if newest.source == LOCAL and not newest.chat_ref:
        return ORIGIN_LOCAL, None
    channel = newest.source if newest.source != LOCAL else str((newest.chat_ref or {}).get("channel") or "")
    # A chat with no name says nothing a plugin can check: not known to be local.
    return (ORIGIN_CHAT, channel) if channel else (ORIGIN_UNKNOWN, None)


async def reads_first() -> bool:
    """Whether an instruction is passed on only after a look at what the user said after it
    (:func:`relay`). Not while Guard, or asking again after a message, is off."""
    return not _outlasts_messages() and await handover_counts()


def relay(receipt_id: str, sender_pane_id: str, recipient_pane_id: str, read_first: bool = False) -> Receipt | Refusal:
    """Hand an instruction ``sender_pane_id`` holds on to ``recipient_pane_id``. ``read_first``: :func:`reads_first`."""
    parent = verify(receipt_id, sender_pane_id)
    if isinstance(parent, Refusal):
        return parent
    if parent.hops >= MAX_HOPS:
        return Refusal(TOO_MANY_HOPS, f"an instruction may be passed on at most {MAX_HOPS} times")
    if not recipient_pane_id:
        return Refusal(UNKNOWN, "no recipient pane")
    with _lock:
        unread = (_look_first if read_first else _unread)(parent.receipt_id)
        not_read = _not_read(parent.receipt_id)
    if unread is not None and read_first:
        return unread
    rid = _PREFIX + secrets.token_urlsafe(16)
    child = Receipt(
        receipt_id=rid, pane_id=recipient_pane_id, source=parent.source, text=parent.text,
        chat_ref=parent.chat_ref, issued_at=_now(), expires_at=parent.expires_at if unread is None else min(parent.expires_at, parent.cut_at),
        parent_id=parent.receipt_id, root_id=parent.root_id, hops=parent.hops + 1,
        chain=(*parent.chain, recipient_pane_id), workspace=parent.workspace, outlasted=parent.outlasted,
        behind=parent.behind or (parent.receipt_id if not_read else ""),
    )
    with _lock:
        _receipts[rid] = child
        if parent.receipt_id in _spared:
            _spared[rid] = _spared[parent.receipt_id]
        if parent.receipt_id in _origin:
            _origin[rid] = child
    return child


def _reset_for_test() -> None:
    with _lock:
        _receipts.clear()
        _voided.clear()
        _typed_voided.clear()
        _local_latest.clear()
        _said_after.clear()
        _spared.clear()
        _in_transit.clear()
        _went_in.clear()
        _owed.clear()
        _carried.clear()
        _seen.clear()
        _origin.clear()
        _origin_transit.clear()
        _origin_typed.clear()
    _typed.clear()
    _pasting.clear()
    _read_before.clear()
