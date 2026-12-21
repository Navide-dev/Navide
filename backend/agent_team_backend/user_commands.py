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

import hashlib
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any

RECEIPT_TTL_S = 30 * 60
MAX_HOPS = 3
SOURCES = ("telegram", "discord", "slack", "local")
#: Ids look like ``uc_<22 url-safe chars>``; anything else is not one of ours.
_PREFIX = "uc_"

#: Refusal reasons verify()/relay() answer with.
UNKNOWN = "unknown"
EXPIRED = "expired"
WRONG_PANE = "wrong-pane"
TOO_MANY_HOPS = "too-many-hops"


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

    def __bool__(self) -> bool:  # a refusal is never a usable receipt
        return False


#: What an agent passes as ``user_instruction`` for the user's last line typed
#: into its own pane (that line carries no visible id).
LOCAL = "local"

_lock = threading.Lock()
_receipts: dict[str, Receipt] = {}
#: pane id -> the receipt of the last line the user typed there, until
#: anything else is put into that pane.
_local_latest: dict[str, str] = {}
_now = time.time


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
    for rid in [r for r, rec in _receipts.items() if rec.expires_at <= now]:
        del _receipts[rid]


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
        _receipts[rid] = Receipt(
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


def note_typed(pane_id: str, data: str) -> list[str]:
    """Feed keyboard input the user sent to ``pane_id`` from the window.

    Each Enter submits the line typed so far: a receipt is issued for it (see
    :func:`issue_local`). Escape sequences are dropped and backspace applied,
    so the receipt holds roughly the line the user saw. An Enter that follows
    ESC (Shift/Alt+Enter in most CLIs) is a newline inside the line, not a
    submit. Returns the receipt ids issued.
    """
    if not pane_id or not data:
        return []
    issued: list[str] = []
    buf = _typed.get(pane_id, "")
    i = 0
    while i < len(data):
        ch = data[i]
        if ch == "\x1b" and i + 1 < len(data) and data[i + 1] in "\r\n":
            buf += "\n"
            i += 2
            continue
        if ch == "\x1b":
            m = _ESCAPE.match(data, i)
            i = m.end() if m else i + 1
            continue
        if ch in "\r\n":
            line = buf.strip()
            buf = ""
            if line:
                issued.append(issue_local(pane_id, line))
        elif ch in "\x7f\b":
            buf = buf[:-1]
        elif ch == "\x15":  # Ctrl-U: kill line
            buf = ""
        elif ch == "\x03":  # Ctrl-C
            buf = ""
        elif ch >= " " or ch == "\t":
            buf += ch
        i += 1
    _typed[pane_id] = buf[-_TYPED_MAX:]
    return issued


def carries_no_words(data: str) -> bool:
    """True when ``data`` is nothing but escape sequences and control keys: a
    terminal's own answers (focus, mouse) or keys such as Enter and Ctrl-U,
    which put no words in front of an agent."""
    return all(ch < " " or ch == "\x7f" for ch in _ESCAPE.sub("", data))


#: pane id -> {receipt id: deadline} for receipts on their way into that pane
#: (a delivery that carries one): the injection that types them in does not
#: void them. Injections into a pane go in order, so one typed in while a
#: receipt is in transit came before it; a receipt whose envelope never goes in
#: (a failed or cancelled delivery) is dropped at its deadline.
#: Each entry is [deadline, the inject id of the envelope that carries it]:
#: once its envelope has started (the id appeared), any other injection voids it.
_in_transit: dict[str, dict[str, list[Any]]] = {}
TRANSIT_TTL_S = 600


def forget_local(pane_id: str, keep: str = "") -> None:
    """Something other than the user was put into ``pane_id``: the agent's
    next turn may be acting on that, so no instruction it holds vouches any
    more: "local", a chat receipt or one relayed to it. ``keep`` is the
    receipt the incoming delivery itself carries; it stays, on its way in."""
    with _lock:
        _local_latest.pop(pane_id, None)
        for rid in [r for r, rec in _receipts.items() if r != keep and _same_pane(rec.pane_id, pane_id)]:
            del _receipts[rid]
        if keep and keep in _receipts:
            _in_transit[pane_id] = {keep: [_now() + TRANSIT_TTL_S, None]}
        else:
            _in_transit.pop(pane_id, None)
    _typed.pop(pane_id, None)


def injected(pane_id: str, text: str, inject_id: str) -> None:
    """Text was typed into ``pane_id`` by Navide (not the user's keyboard), as
    part of the injection ``inject_id``; ``text`` is that injection so far.
    Every instruction the pane holds is void, but for the receipt on its way
    in (forget_local's ``keep``): it stays through the injection that carries
    it, and goes with the next one."""
    now = _now()
    with _lock:
        transit: dict[str, list[Any]] = {}
        for rid, (deadline, carrier) in _in_transit.get(pane_id, {}).items():
            if deadline <= now or (carrier is not None and carrier != inject_id):
                continue  # expired, or its envelope is in and this is something else
            transit[rid] = [deadline, inject_id if carrier is None and rid in text else carrier]
        held = [r for r, rec in _receipts.items() if _same_pane(rec.pane_id, pane_id)]
        _local_latest.pop(pane_id, None)
        for rid in held:
            if rid not in transit:
                del _receipts[rid]
        if transit:
            _in_transit[pane_id] = transit
        else:
            _in_transit.pop(pane_id, None)
    _typed.pop(pane_id, None)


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
    if rec is None:
        return Refusal(UNKNOWN, "no such receipt (it may have expired, or Navide restarted)")
    return rec


def verify(receipt_id: str, caller_pane_id: str) -> Receipt | Refusal:
    """The receipt, if it may vouch for a change ``caller_pane_id`` makes."""
    if str(receipt_id or "").strip() == LOCAL:
        receipt_id = _resolve_local(caller_pane_id)
        if not receipt_id:
            return Refusal(UNKNOWN, "nothing the user typed into this pane since the last message from elsewhere")
    rec = _lookup(receipt_id, _now())
    if isinstance(rec, Refusal):
        return rec
    if not _same_pane(rec.pane_id, caller_pane_id):
        return Refusal(WRONG_PANE, "that instruction was given to another pane")
    return rec


#: What :func:`origin_of` answers.
ORIGIN_LOCAL = "local"
ORIGIN_CHAT = "chat"
ORIGIN_UNKNOWN = "unknown"


def origin_of(pane_id: str) -> tuple[str, str | None]:
    """Where the instruction ``pane_id`` is acting on came from, as its
    receipts tell: ``(origin, channel)``.

    The newest live receipt the pane holds decides, the same receipts the
    Guard switch reads (settings_changes._local_instruction): one for a line
    the user typed here is ``local``; one for a chat message (or relayed from
    one) is ``chat`` with its channel. With none (nothing the user said, or
    something else put into the pane since) it is ``unknown``: a plugin must
    treat that as "not known to be local". Nothing an agent passes changes it.
    """
    now = _now()
    with _lock:
        live = [rec for rec in _receipts.values() if rec.expires_at > now]
    held = [rec for rec in live if _same_pane(rec.pane_id, pane_id)]
    if not held:
        return ORIGIN_UNKNOWN, None
    newest = max(held, key=lambda rec: rec.issued_at)
    if newest.source == LOCAL and not newest.chat_ref:
        return ORIGIN_LOCAL, None
    channel = newest.source if newest.source != LOCAL else str((newest.chat_ref or {}).get("channel") or "")
    # A chat with no name says nothing a plugin can check: not known to be local.
    return (ORIGIN_CHAT, channel) if channel else (ORIGIN_UNKNOWN, None)


def relay(receipt_id: str, sender_pane_id: str, recipient_pane_id: str) -> Receipt | Refusal:
    """Hand an instruction ``sender_pane_id`` holds on to ``recipient_pane_id``."""
    parent = verify(receipt_id, sender_pane_id)
    if isinstance(parent, Refusal):
        return parent
    if parent.hops >= MAX_HOPS:
        return Refusal(TOO_MANY_HOPS, f"an instruction may be passed on at most {MAX_HOPS} times")
    if not recipient_pane_id:
        return Refusal(UNKNOWN, "no recipient pane")
    rid = _PREFIX + secrets.token_urlsafe(16)
    child = Receipt(
        receipt_id=rid, pane_id=recipient_pane_id, source=parent.source, text=parent.text,
        chat_ref=parent.chat_ref, issued_at=_now(), expires_at=parent.expires_at,
        parent_id=parent.receipt_id, root_id=parent.root_id, hops=parent.hops + 1,
        chain=(*parent.chain, recipient_pane_id), workspace=parent.workspace,
    )
    with _lock:
        _receipts[rid] = child
    return child


def _reset_for_test() -> None:
    with _lock:
        _receipts.clear()
        _local_latest.clear()
        _in_transit.clear()
    _typed.clear()
