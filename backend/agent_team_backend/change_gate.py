"""One gate for changes an agent makes on the user's behalf.

A change tool calls :func:`run` (or :func:`authorize`, when it applies the
change itself). The gate decides:

* ``refuse`` — the change touches who or what this machine trusts (pairing,
  devices, credentials, passwords, keys, App Lock, yolo, sync, bot
  credentials, Guard allow prefixes). Only the user changes those, in the
  window; a receipt does not help.
* ``execute`` — the agent passed ``user_instruction``, a receipt
  (:mod:`user_commands`) for an instruction the user gave to this very pane,
  still fresh, the change stays inside the caller's workspace, and it can be
  undone (:data:`ALWAYS_ASK`). The change runs at once.
* ``request`` — anything else: no receipt, a receipt that does not hold, a
  change outside the workspace, or one that cannot be undone. A confirmation request is filed; the user ticks
  the items to apply in the window (or on Telegram) and the change runs for
  those. The agent learns the outcome from ``change_request_status``.

Every change carried out through the gate — executed or confirmed — writes
one audit row per item (``change_audit``: instruction text, agent, before and
after), and a summary goes back to where the instruction came from: the
Telegram chat it was sent in, or a notice in the window.
"""

from __future__ import annotations

import asyncio
import contextvars
import copy
import json
import logging
import secrets
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from . import user_commands
from .change_gate_text import IRREVERSIBLE_DELETES, NOTICE_ONLY_KINDS, STILL_WORKING

log = logging.getLogger(__name__)

REQUEST_TTL_S = 15 * 60
REQUEST_WAIT_MAX_S = 60
#: How long executed items wait for more of the same instruction before one
#: summary goes back (an agent deleting eight jobs makes eight calls).
SUMMARY_SETTLE_S = 3.0
AUDIT_KEEP = 5000
REQUEST_EVENT = "change_gate.request.changed"
EXECUTED_EVENT = "change_gate.executed"
FINAL = ("completed", "failed", "rejected", "expired")
_COMPONENT = "change_audit"

#: Kind prefixes that are the user's alone. A kind is ``<area>.<verb>``;
#: anything under these areas is refused before a receipt is even read.
TRUST_KINDS = (
    "pairing", "device", "credential", "password", "key", "app_lock", "sync", "bot_credential",
)
#: Kinds whose card goes to a direct chat only, never a group: the one the
#: instruction came from when it is direct, else the user's (find_user_chat);
#: with none, the window alone.
DM_ONLY_KINDS = frozenset({"pairing.approve", "channel.bind_group", "channel.bind_new_chat",
                           # T9: letting another machine in, pairing it, and
                           # what cannot be undone about it. Block, unblock and
                           # "not now" go where they were asked, as other changes.
                           "device.approve_access", "device.confirm_pairing",
                           "device.unpair", "device.rebuild_trust",
                           # The developer application carries the user's
                           # legal name and contact email.
                           "developer.apply",
                           # A site sign-in with a saved credential, and the
                           # computer's dialog asking for one: never in a group.
                           "plugin.web_credential_use", "plugin.web_credential_enter",
                           "plugin.web_credential_use_high",
                           # Letting an API key account be billed (auto-switch
                           # onto it, or agents opening panes on it): the card
                           # goes to the user's own direct chat, never a group.
                           "account.api_key_spend_on"})
#: Kinds only a press on their card carries out: a valid instruction still asks.
BUTTON_ONLY_KINDS = frozenset({"pairing.approve", "channel.bind_group", "channel.bind_new_chat",
                               # An agent never turns on spending on a key by
                               # itself, not even with the user's instruction.
                               "account.api_key_spend_on"})
#: Kinds that lower a protection under Guard's master switch, as switching
#: Guard off does (settings_changes.NEVER_FROM_A_CHAT): an instruction that
#: came from a chat app is refused, and their card is the main window's
#: only, never a chat's. An instruction typed on this computer carries them
#: out; a source that is no chat app (the paired Navide app, once it has
#: one) is not refused here.
WINDOW_ONLY_KINDS = frozenset({"plugin.network_off", "webhook.unattended_on",
                               # 0.2.59: a plugin's confirmation for actions on
                               # this computer is answered at the computer.
                               "plugin.action_confirm"})
# NOTICE_ONLY_KINDS (change_gate_text): a high-risk saved sign-in is
# answered on the main window's card alone, where the Host then asks for
# Touch ID or the system password. Its chat card is a notice: no buttons are
# made for it, and decide_by_button refuses it whatever token comes.
#: Kinds a paired phone may one day approve with its own Face ID. No such
#: path exists yet, so today only the main window decides them. When the
#: paired Navide app gets one, its approval is accepted for these kinds only,
#: next to decide_by_button (never through a chat button), and only with the
#: phone's own biometric proof.
PHONE_BIOMETRIC_KINDS = frozenset({"plugin.web_credential_use_high"})
#: The receipt sources that are chat apps.
CHAT_SOURCES = frozenset({"telegram", "discord", "slack"})
WINDOW_ONLY_REFUSAL = ("this lowers a protection under Guard, which is changed only on this computer: an "
                       "instruction from a chat cannot do it. Ask the user to tell you in the pane here, or "
                       "to change it on the Guard page in Settings → Security")
#: Kinds under a trust area that are not the user's alone: taking a person off
#: a bot's allowed list is an ordinary removal; letting one in is asked by a card
#: only the user's press confirms. Other trust kinds stay refused.
TRUST_EXCEPTIONS = ("pairing.remove",
                    # T9: another machine's knock on a pane, answered on its card
                    # (remote_consent): no instruction ever comes with one.
                    "device.approve_access",
                    # T9: the six digits of a pairing, compared on its card; Allow
                    # is the window's "the digits match".
                    "device.confirm_pairing",
                    # T9: the account window's buttons on another machine, as
                    # tools (mcp_server/device_tools): asked, or run on the
                    # user's own instruction like any other change.
                    "device.block", "device.unblock", "device.unpair", "device.defer",
                    "device.rebuild_trust",
                    *sorted(DM_ONLY_KINDS | BUTTON_ONLY_KINDS))
#: Verbs that remove something.
DELETE_VERBS = ("remove", "delete", "purge")
#: Kinds whose summary goes to the chat before the change runs, not after:
#: removing a bot can take the very chat the instruction came from with it,
#: and removing a person can be removing the one who gave the instruction.
#: Changes that cannot be undone: asked on the card even with the user's own
#: instruction, so the person sees that before it happens.
#: A yanked plugin version is not brought back: new installs never get it again.
#: Deleting a plan moves it to the Trash, but is asked on the card all the same.
ALWAYS_ASK = ("device.unpair", "device.rebuild_trust", "plugin_version.yank", "plan.delete",
              *sorted(IRREVERSIBLE_DELETES))
NOTICE_FIRST = ("channel_bot.remove", "pairing.remove")

Apply = Callable[[list[dict[str, Any]]], Awaitable[list[dict[str, Any]]]]


def is_trust_kind(kind: str) -> bool:
    if kind in TRUST_EXCEPTIONS:
        return False
    area = str(kind or "").split(".", 1)[0]
    return area in TRUST_KINDS


def is_delete_kind(kind: str) -> bool:
    return str(kind or "").rsplit(".", 1)[-1] in DELETE_VERBS


# ── audit ───────────────────────────────────────────────────────────────────


def _create_schema(cur: Any) -> None:
    cur.execute(
        "CREATE TABLE change_audit ("
        " id TEXT PRIMARY KEY, ts REAL NOT NULL, kind TEXT NOT NULL, target_id TEXT NOT NULL,"
        " label TEXT NOT NULL, before_json TEXT NOT NULL, after_json TEXT NOT NULL,"
        " actor_json TEXT NOT NULL, instruction_json TEXT NOT NULL, status TEXT NOT NULL,"
        " request_id TEXT)"
    )
    cur.execute("CREATE INDEX change_audit_ts ON change_audit (ts)")


def _add_decided_by(cur: Any) -> None:
    # Who answered a request: "desktop", "<chat channel>:<chat id>", "mobile:<phone id>"; NULL when not known.
    cur.execute("ALTER TABLE change_audit ADD COLUMN decided_by TEXT")


class ChangeAudit:
    def __init__(self, db: Any) -> None:
        self._db = db
        db.migrate(_COMPONENT, 1, _create_schema)
        db.migrate(_COMPONENT, 2, _add_decided_by)

    def add(self, *, kind: str, target_id: str, label: str, before: Any, after: Any,
            actor: dict[str, Any], instruction: dict[str, Any], status: str,
            request_id: str | None = None, decided_by: str | None = None) -> dict[str, Any]:
        row = {
            "id": uuid.uuid4().hex[:12], "ts": time.time(), "kind": kind, "target_id": target_id,
            "label": label, "before": before, "after": after, "actor": dict(actor),
            "instruction": dict(instruction), "status": status, "request_id": request_id,
        }
        if decided_by:
            row["decided_by"] = decided_by
        with self._db.transaction() as cur:
            cur.execute(
                "INSERT INTO change_audit (id, ts, kind, target_id, label, before_json, after_json,"
                " actor_json, instruction_json, status, request_id, decided_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (row["id"], row["ts"], kind, target_id, label, _dump(before), _dump(after),
                 _dump(row["actor"]), _dump(row["instruction"]), status, request_id, decided_by or None),
            )
            cur.execute(
                "DELETE FROM change_audit WHERE id NOT IN"
                " (SELECT id FROM change_audit ORDER BY ts DESC LIMIT ?)", (AUDIT_KEEP,),
            )
        return row

    def by_request(self, request_id: str) -> list[dict[str, Any]]:
        """The rows one request left, oldest first."""
        with self._db.transaction() as cur:
            rows = cur.execute("SELECT * FROM change_audit WHERE request_id = ? ORDER BY ts",
                               (request_id,)).fetchall()
        return [_row(r) for r in rows]

    def recent(self, limit: int = 50, kind: str = "") -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM change_audit", ()
        if kind:
            sql, args = sql + " WHERE kind = ?", (kind,)
        with self._db.transaction() as cur:
            rows = cur.execute(sql + " ORDER BY ts DESC LIMIT ?", (*args, max(1, min(int(limit), 500)))).fetchall()
        return [_row(r) for r in rows]


def _row(r: Any) -> dict[str, Any]:
    return {"id": r["id"], "ts": r["ts"], "kind": r["kind"], "target_id": r["target_id"],
            "label": r["label"], "before": json.loads(r["before_json"]), "after": json.loads(r["after_json"]),
            "actor": json.loads(r["actor_json"]), "instruction": json.loads(r["instruction_json"]),
            "status": r["status"], "request_id": r["request_id"],
            **({"decided_by": r["decided_by"]} if r["decided_by"] else {})}


def settled(request_id: str, pane_id: str) -> dict[str, Any] | None:
    """How a request of ``pane_id`` that is no longer held went, rebuilt from
    the audit (the live record is dropped REQUEST_TTL_S after it lapses).
    None when the audit has nothing of that pane's under that id."""
    rows = [r for r in audit().by_request(request_id) if (r["actor"].get("pane_id") or "") == pane_id]
    if not request_id or not pane_id or not rows:
        return None
    statuses = {r["status"] for r in rows}
    status = ("completed" if "confirmed" in statuses else "failed" if "failed" in statuses
              else rows[-1]["status"])
    return {
        "request_id": request_id, "kind": rows[0]["kind"], "summary": rows[0]["label"],
        "items": [{"id": r["target_id"], "label": r["label"], "checked": r["status"] in ("confirmed", "failed")}
                  for r in rows],
        "status": status,
        "result": [{"id": r["target_id"], "ok": r["status"] == "confirmed",
                    **({"error": r["after"].get("error")} if r["status"] == "failed" and isinstance(r["after"], dict)
                       else {})} for r in rows] if status in ("completed", "failed") else None,
        "error": None, "settled_at": rows[-1]["ts"],
    }


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


_audit: ChangeAudit | None = None


def audit() -> ChangeAudit:
    global _audit
    if _audit is None:
        from . import app

        _audit = ChangeAudit(app.database)
    return _audit


def _set_audit_for_test(value: ChangeAudit | None) -> None:
    global _audit
    _audit = value


# ── requests ────────────────────────────────────────────────────────────────


@dataclass
class _Request:
    request_id: str
    kind: str
    summary: str
    actor: dict[str, Any]
    workspace: str
    items: list[dict[str, Any]]
    instruction: dict[str, Any]
    why: str
    apply: Apply | None
    created_at: float
    expires_at: float
    status: str = "pending"
    result: list[dict[str, Any]] | None = None
    error: str | None = None
    #: Single-use tokens for chat buttons: token -> decision ("approve"/"reject").
    button_tokens: dict[str, str] = field(default_factory=dict)
    #: The instruction behind it, if any (never shown: its id is usable).
    receipt: Any = None
    #: The chat its card went to, if any: where "resend" sends it again.
    chat_ref: dict[str, Any] | None = None
    #: Neither an instruction nor a chat asked for it: the agent did by itself.
    unasked: bool = False
    #: False for a request that mirrors one an older registry shows in the window
    #: itself (gate_bridge): it only carries the chat buttons, so it is neither
    #: announced to the window nor listed there.
    window: bool = True
    #: async () -> None, run when the user turns the request down here; False:
    #: it was already being carried out elsewhere, so the turning down did not take.
    on_reject: Callable[[], Awaitable[bool | None]] | None = None
    #: Turned down in its chat while the computer was carrying it out: that
    #: chat hears how it went once it is settled.
    rejected_too_late: bool = False
    #: Approved in its chat while the computer, deciding it first, was still
    #: carrying it out: that chat hears how it went once it is settled.
    awaiting_outcome: bool = False
    #: Who answered it (decide's ``decided_by``), written to its audit rows.
    decided_by: str | None = None

    def public(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id, "kind": self.kind, "summary": self.summary,
            "requester": {k: self.actor.get(k, "") for k in ("kind", "pane_id", "pane_name", "workspace")},
            "workspace": self.workspace, "items": copy.deepcopy(self.items),
            "instruction": copy.deepcopy(self.instruction), "why": self.why,
            "status": self.status, "result": copy.deepcopy(self.result), "error": self.error,
            "created_at": self.created_at, "expires_at": self.expires_at, "unasked": self.unasked,
            "button_only": self.kind in BUTTON_ONLY_KINDS,
        }


class Requests:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._records: dict[str, _Request] = {}
        #: Requests that just expired, still to be written to the audit.
        self._lapsed: list[_Request] = []

    def _audit_lapsed(self) -> None:
        with self._lock:
            lapsed, self._lapsed = self._lapsed, []
        for rec in lapsed:
            _audit_items(rec, "expired")

    def file(self, ttl_s: float | None = None, **fields: Any) -> _Request:
        now = time.time()
        ttl = REQUEST_TTL_S if ttl_s is None else ttl_s
        rec = _Request(request_id=uuid.uuid4().hex, created_at=now, expires_at=now + ttl, **fields)
        with self._lock:
            self._expire(now)
            self._records[rec.request_id] = rec
        return rec

    def get(self, request_id: str) -> _Request | None:
        with self._lock:
            self._expire(time.time())
            rec = self._records.get(request_id)
        self._audit_lapsed()
        return rec

    def pending(self) -> list[_Request]:
        with self._lock:
            self._expire(time.time())
            out = [r for r in self._records.values() if r.status == "pending"]
        self._audit_lapsed()
        return out

    def claim(self, request_id: str) -> _Request | None:
        """Take a pending request for deciding; None when it is not pending.
        Claimed under the lock, so two clicks never both apply it."""
        with self._lock:
            self._expire(time.time())
            rec = self._records.get(request_id)
            if rec is not None and rec.status == "pending":
                rec.status = "deciding"
                rec.button_tokens.clear()
            else:
                rec = None
        self._audit_lapsed()
        return rec

    def _expire(self, now: float) -> None:
        for rec in self._records.values():
            if rec.status == "pending" and rec.expires_at <= now:
                rec.status = "expired"
                rec.button_tokens.clear()
                self._lapsed.append(rec)
        for rid in [i for i, r in self._records.items()
                    if r.status in FINAL and r.expires_at + REQUEST_TTL_S <= now]:
            del self._records[rid]

    def _reset_for_test(self) -> None:
        with self._lock:
            self._records.clear()
            self._lapsed.clear()


requests = Requests()



# ── hooks (set by the app; tests replace them) ─────────────────────────────

#: async (request_public) -> None: show a request in every main window.
announce_request: Callable[[dict[str, Any]], Awaitable[None]] | None = None
#: async (chat_ref, request_public) -> False when its buttons were not shown: put
#: the request with buttons in a chat.
post_request_to_chat: Callable[[dict[str, Any], dict[str, Any]], Awaitable[bool | None]] | None = None
#: async (chat_ref, text, items) -> None: tell the chat an instruction was carried out.
post_summary_to_chat: Callable[[dict[str, Any], str, list[dict[str, Any]]], Awaitable[None]] | None = None
#: async (payload) -> None: tell the window an instruction was carried out.
notify_window: Callable[[dict[str, Any]], Awaitable[None]] | None = None
#: async (pane_id, text) -> None: tells the pane that filed a request that it
#: expired unanswered (it would otherwise only learn by asking).
notify_requester: Callable[[str, str], Awaitable[None]] | None = None
#: async (actor) -> chat_ref or None: the user's direct chat for a request no
#: chat asked for (the pane's own or one above's; none: the window only).
find_user_chat: Callable[[dict[str, Any], dict[str, Any] | None], Awaitable[dict[str, Any] | None]] | None = None
#: async (request_public) -> None, each time a request the window shows is
#: filed or settled, beside announce_request: the paired phones' cards
#: (server_link). A listener must not wait on anything slow: decide awaits it.
request_listeners: list[Callable[[dict[str, Any]], Awaitable[None]]] = []
#: async (chat_ref, request) -> None: tell the user's direct chat that a
#: WINDOW_ONLY_KINDS request waits on the computer. A notice only: no buttons,
#: nothing in the chat answers it, and nothing follows it (decided, expired).
post_notice_to_chat: Callable[[dict[str, Any], dict[str, Any]], Awaitable[None]] | None = None


# ── deciding ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Decision:
    decision: str  # "execute" | "request" | "refuse"
    reason: str = ""
    receipt: user_commands.Receipt | None = None
    request_id: str = ""

    def answer(self) -> dict[str, Any]:
        """The MCP answer for a decision that did not execute."""
        if self.decision == "refuse":
            return {"ok": False, "code": "CHANGE_REFUSED", "error": self.reason}
        return {"ok": True, "status": "pending_confirmation", "request_id": self.request_id,
                "reason": self.reason,
                "note": "The user confirms or turns this down in Navide; change_request_status "
                        "(request_id, wait_s) tells you which."}


def _instruction(receipt: user_commands.Receipt | None, why: str) -> dict[str, Any]:
    if receipt is None:
        return {"source": "agent", "why": why}
    return {"source": receipt.source, **receipt.public()}


def _normalize_ws(path: str) -> str:
    try:
        from . import agent_messaging

        return agent_messaging._normalize_workspace(path)
    except Exception:  # noqa: BLE001
        return str(path or "").rstrip("/")


def _cross_workspace(actor: dict[str, Any], workspace: str, targets: list[dict[str, Any]]) -> bool:
    """Fails closed: an unknown workspace on either side counts as outside."""
    own = _normalize_ws(str(actor.get("workspace") or ""))
    if not own or not workspace:
        return True
    spaces = [workspace] + [str(t.get("workspace") or workspace) for t in targets]
    return any(_normalize_ws(s) != own for s in spaces)


async def authorize(actor: dict[str, Any], kind: str, summary: str, targets: list[dict[str, Any]],
                    workspace: str = "", user_instruction: str = "", *, apply: Apply | None = None,
                    chat_ref: dict[str, Any] | None = None, window: bool = True,
                    on_reject: Callable[[], Awaitable[bool | None]] | None = None,
                    ttl_s: float | None = None, ask_why: str = "") -> Decision:
    """Decide what happens to a change. On "request", the request is filed and
    announced; ``apply`` runs later for the items the user ticks. ``ttl_s``
    is how long it waits for the user before it lapses (None: REQUEST_TTL_S).
    ``ask_why``: this one change is asked on the card even with an
    instruction, for that reason.

    ``targets`` are ``{id, label, workspace?, before?, after?}``.
    """
    if is_trust_kind(kind):
        why = "this changes what this machine trusts; only the user can change it, in Navide"
        await _audit_refused(kind, actor, targets, why)
        return Decision("refuse", why)
    receipt: user_commands.Receipt | None = None
    why = "no instruction from the user came with this change"
    if user_instruction:
        checked = user_commands.verify(user_instruction, str(actor.get("pane_id") or ""))
        if isinstance(checked, user_commands.Refusal):
            why = f"the instruction could not be used: {checked.detail}"
        else:
            receipt = checked
    if receipt is not None and kind in WINDOW_ONLY_KINDS and (
        receipt.source in CHAT_SOURCES or (receipt.chat_ref or {}).get("channel")
    ):
        await _audit_refused(kind, actor, targets, WINDOW_ONLY_REFUSAL)
        return Decision("refuse", WINDOW_ONLY_REFUSAL)
    if receipt is not None and kind in BUTTON_ONLY_KINDS:
        why = "only the user's press on the card confirms this"
    elif receipt is not None:
        if kind == "plan.delete":
            why = "deleting a plan is asked on the card even with an instruction"
        elif kind in ALWAYS_ASK:
            why = "this cannot be undone, so it is asked on the card even with an instruction"
        elif ask_why:
            why = ask_why
        elif _cross_workspace(actor, workspace, targets) or (
            receipt.workspace and _normalize_ws(receipt.workspace) != _normalize_ws(str(actor.get("workspace") or ""))
        ):
            why = "the change reaches outside the workspace the instruction was given in"
        else:
            return Decision("execute", receipt=receipt)
    rec = requests.file(
        kind=kind, summary=summary[:500], actor=dict(actor), workspace=workspace,
        items=[{**_item(t), "checked": True} for t in targets],
        instruction=_instruction(receipt, why), why=why, apply=apply, receipt=receipt,
        window=window, on_reject=on_reject, ttl_s=ttl_s,
        unasked=receipt is None and not chat_ref,
    )
    _expiry_timers[rec.request_id] = asyncio.get_running_loop().create_task(_expire_at(rec))
    await _announce(rec)
    ref = (receipt.chat_ref if receipt is not None else None) or chat_ref
    if kind in WINDOW_ONLY_KINDS:
        ref = None
        _send_window_notice(rec)
    elif kind in DM_ONLY_KINDS or (not ref and rec.unasked):
        # A direct-only card goes back to the chat it came from only when that
        # chat is direct; a group never sees it, the window always does.
        prefer, ref = (ref if kind in DM_ONLY_KINDS else None), None
        if find_user_chat is not None:
            try:
                ref = await find_user_chat(dict(actor), prefer)
            except Exception as err:  # noqa: BLE001 — the window still has it
                log.warning("change_gate: could not find a chat for a request: %s", err)
    if ref and ref.get("channel") and post_request_to_chat is not None:
        rec.chat_ref = dict(ref)
        _send_card(rec)
    return Decision("request", reason=why, receipt=receipt, request_id=rec.request_id)


def _send_window_notice(rec: _Request) -> None:
    """In the background, the user's direct chat (as find_user_chat finds it for
    a direct-only card, never a group) hears that ``rec`` waits on the computer.
    ``rec.chat_ref`` stays unset: no resend, /pending or press reaches it."""
    if find_user_chat is None or post_notice_to_chat is None:
        return

    async def run() -> None:
        try:
            ref = await find_user_chat(dict(rec.actor), None)
            if ref and ref.get("channel") and rec.status == "pending":
                await post_notice_to_chat(dict(ref), rec.public())
        except Exception as err:  # noqa: BLE001 — the window still has it
            log.warning("change_gate: the computer-only notice for %s failed: %s", rec.request_id, err)

    task = asyncio.get_running_loop().create_task(run())
    _notice_sends.add(task)
    task.add_done_callback(_notice_sends.discard)


_SUMMARY_WORDED = ("setting", "from", "to", "qualifier", "same_name", "pane", "chat", "chat_kind", "bot",
                   # what a developer folder's reload gave it (plugin_admin_tools)
                   "new_permissions", "capabilities", "untrusted",
                   # how many keys an exported settings bundle had masked (gated_system_tools)
                   "masked_keys",
                   # group chat panes from another workspace (gated_admin_tools)
                   "elsewhere",
                   # what making an existing pane a commander moved (gated_admin_tools)
                   "moves")


def _summary_detail(item: dict[str, Any]) -> dict[str, Any]:
    """What the summary after a change needs of its detail: which way a pin
    or archive went, so each way is named under its own heading."""
    detail = item.get("detail") if isinstance(item.get("detail"), dict) else {}
    way = {k: detail[k] for k in ("pinned", "archived") if isinstance(detail.get(k), bool)}
    # A setting's change, a chat, what tells a same-named item apart: the
    # summary words the item by them as the card did.
    way.update({k: copy.deepcopy(v) for k, v in detail.items() if k in _SUMMARY_WORDED})
    return {"detail": way} if way else {}


def _item(target: dict[str, Any]) -> dict[str, Any]:
    """One item as a request shows it. ``detail`` is what would change (new
    values), so the user confirms the change itself and not only its name.
    ``label_key`` names an item Navide gives the name of (a Default account,
    an untitled link): its label stays empty rather than showing the id.
    ``hint`` tells it apart from a same-named one (never an id)."""
    named = isinstance(target.get("label_key"), str) and target["label_key"]
    label = str(target.get("label") or ("" if named else target.get("id")) or "")
    return {"id": str(target.get("id") or ""), "label": label,
            **({"label_key": target["label_key"]} if named else {}),
            **({"hint": copy.deepcopy(target["hint"])} if target.get("hint") else {}),
            **({"workspace": target["workspace"]} if target.get("workspace") else {}),
            **({"detail": copy.deepcopy(target["detail"])} if target.get("detail") else {}),
            # The summary after it is a disclosure (change_gate.executed).
            **({"disclose": True} if target.get("disclose") is True else {})}


#: Kinds whose old value is kept for the audit only. A plugin setting may be
#: a string a plugin keeps something private in, which the agent changing it
#: has no business reading.
AUDIT_ONLY_BEFORE = frozenset({"plugin.setting"})


async def run(actor: dict[str, Any], kind: str, summary: str, targets: list[dict[str, Any]],
              workspace: str, user_instruction: str, apply: Apply, *, window: bool = True,
              on_reject: Callable[[], Awaitable[bool | None]] | None = None, ask_why: str = "",
              chat_ref: dict[str, Any] | None = None) -> dict[str, Any]:
    """Authorize, then carry the change out at once or file it for the user.

    ``apply(items)`` performs the change for the given items and answers one
    result per item: ``{id, ok, before?, after?, error?}``.
    """
    decision = await authorize(actor, kind, summary, targets, workspace, user_instruction, apply=apply,
                               window=window, on_reject=on_reject, ask_why=ask_why, chat_ref=chat_ref)
    if decision.decision != "execute":
        return decision.answer()
    results = await _carry_out(kind, actor, [_item(t) for t in targets], apply, decision.receipt, None)
    return {"ok": all(r.get("ok") for r in results), "status": "executed", "results": results}


async def _carry_out(kind: str, actor: dict[str, Any], items: list[dict[str, Any]], apply: Apply,
                     receipt: user_commands.Receipt | None, request_id: str | None,
                     why: str = "", decided_by: str | None = None) -> list[dict[str, Any]]:
    first = kind in NOTICE_FIRST
    if first:
        key = _queue_summary(kind, actor, receipt, [_shown(i) for i in items])
        entry = _pending_summaries.get(key)
        if entry and entry["task"] is not None:
            entry["task"].cancel()
        await flush_summary(key)
    instruction = _instruction(receipt, why)
    # What a change handed elsewhere is summed up with: registered by
    # defer() before apply hands it on, so an outcome that comes back
    # before apply returns still finds it.
    handing = {"entry": {"kind": kind, "actor": dict(actor), "receipt": receipt, "instruction": instruction,
                         "request_id": request_id},
               "items": {i["id"]: i for i in items}, "keys": set()}
    token = _handing.set(handing)
    try:
        results = await apply(items)
    except BaseException:
        for key in handing["keys"]:
            _deferred.pop(key, None)
        raise
    finally:
        _handing.reset(token)
    handed = {str(r["deferred"]) for r in results if r.get("ok") and r.get("deferred")}
    for key in handing["keys"] - handed:
        _deferred.pop(key, None)  # deferred, then not handed on after all
    by_id = {r.get("id"): r for r in results}
    labels = {i["id"]: i["label"] for i in items}
    done: list[dict[str, Any]] = []
    from .db_executor import run_in_db_thread

    for item in items:
        res = by_id.get(item["id"]) or {"id": item["id"], "ok": False, "error": "not applied"}
        if res.get("error") == STILL_WORKING:
            continue  # its outcome is audited when it is settled
        if not res.get("ok"):
            await run_in_db_thread(lambda item=item, res=res: audit().add(
                kind=kind, target_id=item["id"], label=labels[item["id"]], before=res.get("before"),
                after={"error": str(res.get("error") or "")}, actor=actor, instruction=instruction,
                status="failed", request_id=request_id, decided_by=decided_by,
            ))
            continue
        await run_in_db_thread(lambda item=item, res=res: audit().add(
            kind=kind, target_id=item["id"], label=labels[item["id"]], before=res.get("before"),
            after=res.get("after"), actor=actor, instruction=instruction,
            status="confirmed" if request_id else "executed", request_id=request_id, decided_by=decided_by,
        ))
        if res.get("deferred"):
            # Carried out elsewhere (a main window installs a plugin): the
            # chat hears how it went once that is known (finish_deferred).
            if str(res["deferred"]) not in handing["keys"]:
                _deferred[str(res["deferred"])] = {**handing["entry"], "item": _shown(item)}
            continue
        done.append({**_shown(item), **({"no_record": True} if res.get("no_record") is True else {})})
    if done and not first:
        _queue_summary(kind, actor, receipt, done)
    if kind in AUDIT_ONLY_BEFORE:
        # The old value stays in the audit; the agent, the request's status
        # and its broadcast never carry it back out.
        results = [{k: v for k, v in r.items() if k != "before"} for r in results]
    return results


# ── summaries ───────────────────────────────────────────────────────────────


def _shown(item: dict[str, Any]) -> dict[str, Any]:
    """An item as a summary names it."""
    return {"id": item["id"], "label": item["label"],
            **({"label_key": item["label_key"]} if item.get("label_key") else {}),
            **({"hint": copy.deepcopy(item["hint"])} if item.get("hint") else {}),
            **({"disclose": True} if item.get("disclose") is True else {}),
            **_summary_detail(item)}

_pending_summaries: dict[str, dict[str, Any]] = {}

#: Approved changes another part of Navide still carries out, by the key
#: their apply answered with (``deferred``): summed up once it is done.
_deferred: dict[str, dict[str, Any]] = {}


#: The change an apply is carrying out right now (_carry_out), for defer().
_handing: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar("change_gate_handing", default=None)


def defer(key: str, item_id: str) -> None:
    """Called by an apply just before it hands item ``item_id`` on to be
    carried out elsewhere under ``key`` (the ``deferred`` it answers with):
    its outcome may come back (finish_deferred) before the apply returns."""
    handing = _handing.get()
    item = handing["items"].get(item_id) if handing is not None else None
    if item is None:
        return
    _deferred[key] = {**handing["entry"], "item": _shown(item)}
    handing["keys"].add(key)


def deferred(key: str) -> dict[str, Any] | None:
    """A deferred change still waiting for its outcome: ``kind``, ``item``,
    ``receipt`` (None for one approved on a card with no usable instruction)."""
    return _deferred.get(key)


#: Deferred changes another window settled for the one carrying them out
#: (recovery), by key: what the chat was told, until that window reports or
#: ``until`` passes (skills_approvals.LATE_FINISH_TTL_S, as long as the
#: registry waits for that report).
_recovered: dict[str, dict[str, Any]] = {}


def _forget_unreported() -> None:
    now = time.time()
    for key in [key for key, entry in _recovered.items() if entry["until"] <= now]:
        del _recovered[key]


async def finish_deferred(key: str, status: str, error: str | None = None, *,
                          recovered: bool = False, late: bool = False) -> None:
    """A deferred change is done (``completed``) or could not be (``failed``):
    the summary goes out as for any other change, a failure is told to the
    chat the instruction or the press came from, and to the audit.

    ``recovered``: another window settled it while the one carrying it out
    may still report; ``late``: that report, which corrects the chat when
    it went the other way."""
    if late:
        await _correct(key, status, error)
        return
    entry = _deferred.pop(key, None)
    if entry is None or status == "superseded":
        return  # superseded: a new request carries it on
    _forget_unreported()
    if recovered:
        from .skills_approvals import LATE_FINISH_TTL_S

        _recovered[key] = {**entry, "told": status, "until": time.time() + LATE_FINISH_TTL_S}
    if status == "completed":
        _queue_summary(entry["kind"], entry["actor"], entry["receipt"], [entry["item"]])
        return
    from .db_executor import run_in_db_thread

    item = entry["item"]
    await run_in_db_thread(lambda: audit().add(
        kind=entry["kind"], target_id=item["id"], label=item["label"], before=None,
        after={"error": str(error or "")}, actor=entry["actor"], instruction=entry["instruction"],
        status="failed", request_id=entry["request_id"],
    ))
    receipt = entry["receipt"]
    ref = dict(receipt.chat_ref) if receipt else {}
    if not ref.get("channel") or post_summary_to_chat is None:
        return  # the window that carried it out already says so
    from .change_gate_text import change_failure_text

    try:
        await post_summary_to_chat(ref, change_failure_text(entry["kind"], item, str(error or ""), ref.get("lang", "")),
                                   [item])
    except Exception as err:  # noqa: BLE001 — only the notice failed
        log.warning("change_gate: failure notice failed: %s", err)


async def _correct(key: str, status: str, error: str | None) -> None:
    """The window that carried a recovered change out reports how it really
    went: a chat told otherwise hears it, once."""
    _forget_unreported()
    entry = _recovered.pop(key, None)
    if entry is None or entry["told"] == status:
        return
    item = entry["item"]
    if status == "failed":
        from .db_executor import run_in_db_thread

        await run_in_db_thread(lambda: audit().add(
            kind=entry["kind"], target_id=item["id"], label=item["label"], before=None,
            after={"error": str(error or "")}, actor=entry["actor"], instruction=entry["instruction"],
            status="failed", request_id=entry["request_id"],
        ))
    receipt = entry["receipt"]
    ref = dict(receipt.chat_ref) if receipt else {}
    if not ref.get("channel") or post_summary_to_chat is None:
        return  # the window says so itself
    from .change_gate_text import correction_text

    try:
        await post_summary_to_chat(ref, correction_text(entry["kind"], item, status, str(error or ""),
                                                        ref.get("lang", "")), [item])
    except Exception as err:  # noqa: BLE001 — only the notice failed
        log.warning("change_gate: correction failed: %s", err)


def _queue_summary(kind: str, actor: dict[str, Any], receipt: user_commands.Receipt | None,
                   done: list[dict[str, Any]]) -> str:
    key = f"{receipt.root_id if receipt else 'agent'}|{kind}|{actor.get('pane_id', '')}"
    entry = _pending_summaries.get(key)
    if entry is None:
        entry = _pending_summaries[key] = {
            "kind": kind, "actor": dict(actor), "items": [],
            "chat_ref": dict(receipt.chat_ref) if receipt else {}, "task": None,
            "instruction": receipt.text if receipt else "",
            "source": receipt.source if receipt else "agent",
        }
    entry["items"].extend(done)
    if entry["task"] is not None:
        entry["task"].cancel()
    entry["task"] = asyncio.get_running_loop().create_task(_flush_later(key))
    return key


async def _flush_later(key: str) -> None:
    try:
        await asyncio.sleep(SUMMARY_SETTLE_S)
    except asyncio.CancelledError:
        return
    await flush_summary(key)


async def flush_summary(key: str) -> None:
    entry = _pending_summaries.pop(key, None)
    if entry is None:
        return
    payload = {"kind": entry["kind"], "items": entry["items"], "count": len(entry["items"]),
               "pane_id": entry["actor"].get("pane_id", ""), "pane_name": entry["actor"].get("pane_name", ""),
               "workspace": entry["actor"].get("workspace", ""),
               "instruction": entry["instruction"], "source": entry["source"]}
    ref = entry["chat_ref"]
    to_chat = bool(ref.get("channel")) and post_summary_to_chat is not None
    if to_chat:
        try:
            from .change_gate_text import summary_text

            await post_summary_to_chat(ref, summary_text(payload, ref.get("lang", "")), entry["items"])
        except Exception as err:  # noqa: BLE001 — the change is done; only the notice failed
            log.warning("change_gate: chat summary failed: %s", err)
    # An instruction typed into the pane is answered in the window too,
    # even when the pane is bound to a chat, and even when the chat failed.
    if (not to_chat or entry["source"] == "local") and notify_window is not None:
        try:
            await notify_window(payload)
        except Exception as err:  # noqa: BLE001 — the change is done; only the notice failed
            log.warning("change_gate: window summary failed: %s", err)


async def flush_all_summaries() -> None:
    """Send every summary still settling (tests, shutdown)."""
    for key in list(_pending_summaries):
        entry = _pending_summaries.get(key)
        if entry and entry["task"] is not None:
            entry["task"].cancel()
        await flush_summary(key)


# ── the user's answer ───────────────────────────────────────────────────────


async def decide(request_id: str, approve: bool, selected: list[str] | None = None,
                 decided_by: str | None = None) -> dict[str, Any]:
    """The user approves (the ticked items, or all) or turns a request down.
    ``decided_by`` says where ("desktop", "telegram:<chat id>",
    "mobile:<phone id>"); it goes into the audit rows the decision writes."""
    rec = requests.claim(request_id)
    if rec is None:
        known = requests.get(request_id)
        if known is None:
            return {"ok": False, "error_code": "unknown-request", "error": "no such request"}
        return {"ok": False, "error_code": "not-pending", "error": f"the request is {known.status}"}
    rec.decided_by = decided_by or None
    from .db_executor import run_in_db_thread

    if not approve:
        # Recorded as turned down only once the side carrying it out agrees.
        if rec.on_reject is not None:
            try:
                taken = await rec.on_reject()
            except Exception as err:  # noqa: BLE001 — the request is turned down either way
                log.warning("change_gate: on_reject failed for %s: %s", rec.request_id, err)
                taken = None
            if taken is False:
                # Its buttons stay spent; the side carrying it out settles it.
                rec.status = "pending"
                rec.rejected_too_late = True
                return {"ok": False, "error_code": "not-pending", "error": "the request is being carried out"}
        rec.status = "rejected"
        await run_in_db_thread(_audit_items, rec, "rejected")
        await _announce(rec)
        return {"ok": True, "status": "rejected"}
    chosen = rec.items if selected is None else [i for i in rec.items if i["id"] in set(selected)]
    for item in rec.items:
        item["checked"] = item in chosen
    left_out = [i for i in rec.items if i not in chosen]
    if left_out:
        await run_in_db_thread(_audit_items, rec, "rejected", left_out)
    if not chosen:
        rec.status = "rejected"
        await _announce(rec)
        return {"ok": True, "status": "rejected"}
    if rec.apply is None:
        rec.status = "failed"
        rec.error = "nothing can carry this change out any more"
        await run_in_db_thread(_audit_items, rec, "failed", chosen)
        await _announce(rec)
        return {"ok": False, "error_code": "no-apply", "error": rec.error}
    try:
        results = await _carry_out(rec.kind, rec.actor, [dict(i) for i in chosen], rec.apply, rec.receipt,
                                   rec.request_id, rec.why, rec.decided_by)
    except Exception as err:  # noqa: BLE001
        rec.status, rec.error = "failed", str(err)
        await run_in_db_thread(_audit_items, rec, "failed", chosen)
        await _announce(rec)
        reason = getattr(err, "code", "")
        return {"ok": False, "error_code": "apply-failed", "error": str(err),
                **({"reason_code": reason} if isinstance(reason, str) and reason else {})}
    if any(r.get("error") == STILL_WORKING for r in results):
        # Still being carried out elsewhere: settled from there, as a request
        # still pending (its buttons stay spent).
        rec.status, rec.result, rec.awaiting_outcome = "pending", results, True
        return {"ok": True, "status": "waiting", "results": results}
    rec.status, rec.result = "completed", results
    await _announce(rec)
    return {"ok": True, "status": "completed", "results": results}


async def settle(request_id: str, status: str, error: str | None = None, *, no_record: bool = False) -> bool:
    """End a still-pending request that was decided elsewhere (the older
    registry it mirrors): its chat buttons stop working. False when it was
    not pending (already decided here, or gone). ``no_record``: applied, but
    no change record was kept."""
    rec = requests.claim(request_id)
    if rec is None:
        return False
    rec.status, rec.error = status, error
    from .db_executor import run_in_db_thread

    await run_in_db_thread(_audit_items, rec, "confirmed" if status == "completed" else status)
    await _announce(rec)
    ref = dict(rec.chat_ref or {})
    if (rec.rejected_too_late or rec.awaiting_outcome) and status in ("completed", "failed") and ref.get("channel") \
            and post_summary_to_chat is not None:
        from .change_gate_text import decided_elsewhere_text

        try:
            await post_summary_to_chat(ref, decided_elsewhere_text(status, ref.get("lang", ""), no_record),
                                       [_shown(i) for i in rec.items])
        except Exception as err:  # noqa: BLE001 — only the notice failed
            log.warning("change_gate: outcome notice failed: %s", err)
    return True


#: async (request) -> None, each time its card reached a chat (sent again by
#: /pending to another chat as well): what follows the card there.
card_posted: list[Callable[[_Request], Awaitable[None]]] = []


async def _post_card(rec: _Request) -> None:
    """Send ``rec``'s card to its chat with a new pair of buttons; any pair
    sent before no longer answers it. A request decided or expired before
    its turn came sends nothing."""
    if rec.status != "pending":
        return
    # A notice-only card gets no buttons: nothing in the chat answers it.
    rec.button_tokens = {} if rec.kind in NOTICE_ONLY_KINDS else {
        secrets.token_urlsafe(12): "approve", secrets.token_urlsafe(12): "reject"}
    try:
        shown = await post_request_to_chat(rec.chat_ref, {**rec.public(), "buttons": dict(rec.button_tokens)})
    except Exception as err:  # noqa: BLE001 — the window still has it
        log.warning("change_gate: could not post request to chat: %s", err)
        shown = False
    if shown is False:
        # Nothing reached the chat: no button there may answer it.
        rec.button_tokens = {}
        return
    for hook in list(card_posted):
        try:
            await hook(rec)
        except Exception as err:  # noqa: BLE001 — the card itself is there
            log.warning("change_gate: what follows a card failed: %s", err)


async def resend_in_chat(here: Callable[[dict[str, Any]], bool]) -> int:
    """The user asked, in a chat (``here`` tells its chat_ref), for its cards
    again: each request there still waiting is sent again whole, with new
    buttons. The count sent; 0 when none waits (the reply is not about a card)."""
    waiting = [rec for rec in requests.pending() if rec.chat_ref and here(rec.chat_ref)]
    if post_request_to_chat is not None:
        for rec in waiting:
            _send_card(rec)
    return len(waiting)


async def resend_all_to(chat_ref: dict[str, Any]) -> int:
    """/pending in the user's direct message: every request still waiting,
    wherever its card went (or none did), is sent to ``chat_ref`` again whole,
    with new buttons; the request follows to that chat. The count sent."""
    if post_request_to_chat is None:
        return 0
    waiting = [rec for rec in requests.pending() if rec.kind not in WINDOW_ONLY_KINDS]
    for rec in waiting:
        rec.chat_ref = dict(chat_ref)
        _send_card(rec)
    return len(waiting)


def _send_card(rec: _Request) -> None:
    """Send ``rec``'s card in the background: a card of many messages takes a
    while, and the agent's call or the chat must not wait on it. A card sent
    again for the same request goes after the one still on its way."""
    before = _card_sends.get(rec.request_id)

    async def run() -> None:
        if before is not None:
            await asyncio.wait({before})  # its own failure is logged by its own callback
        await _post_card(rec)

    task = asyncio.get_running_loop().create_task(run())
    _card_sends[rec.request_id] = task

    def done(t: asyncio.Task[None]) -> None:
        if _card_sends.get(rec.request_id) is t:
            del _card_sends[rec.request_id]
        if not t.cancelled() and t.exception() is not None:
            log.warning("change_gate: sending the card of %s failed: %s", rec.request_id, t.exception())

    task.add_done_callback(done)


async def cards_sent() -> None:
    """Wait for every card (and computer-only notice) on its way to a chat (tests)."""
    while _card_sends or _notice_sends:
        await asyncio.gather(*list(_card_sends.values()), *list(_notice_sends), return_exceptions=True)


async def decide_by_button(token: str, presser_is_allowed: bool, *,
                           pressed_in: dict[str, Any] | None) -> dict[str, Any]:
    """A chat button press. The token is spent on first use; a press by anyone
    not on the allowlist does nothing, and a press anywhere but the chat the
    card went to (``pressed_in``: the chat it came from) answers nothing."""
    if not presser_is_allowed:
        return {"ok": False, "error_code": "not-allowed", "error": "only people on the allowlist can answer this"}
    for rec in requests.pending():
        decision = rec.button_tokens.get(token)
        if decision is not None and rec.kind in NOTICE_ONLY_KINDS:
            return {"ok": False, "error_code": "window-only",
                    "error": "this is confirmed on the computer, not in a chat"}
        if decision is not None:
            if not (rec.chat_ref and pressed_in and same_chat(rec.chat_ref, pressed_in)):
                return {"ok": False, "error_code": "wrong-chat", "error": "this card is not in this chat"}
            chat = f"{rec.chat_ref.get('channel') or ''}:{rec.chat_ref.get('chat_id') or ''}"
            return await decide(rec.request_id, decision == "approve", decided_by=chat)
    return {"ok": False, "error_code": "spent", "error": "this button was already used or has expired"}


def same_chat(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Whether two chat refs name one chat (one thread of it)."""
    def key(ref: dict[str, Any]) -> tuple[str, ...]:
        return (str(ref.get("channel") or ""), str(ref.get("account") or "default"),
                str(ref.get("chat_id") or ""), str(ref.get("thread_id") or ""))
    return key(a) == key(b)


async def wait(request_id: str, wait_s: float) -> dict[str, Any] | None:
    deadline = time.monotonic() + max(0.0, min(float(wait_s or 0), REQUEST_WAIT_MAX_S))
    while True:
        rec = requests.get(request_id)
        if rec is None or rec.status not in ("pending", "deciding") or time.monotonic() >= deadline:
            return rec.public() if rec else None
        await asyncio.sleep(0.25)


def _audit_items(rec: _Request, status: str, items: list[dict[str, Any]] | None = None) -> None:
    """Write what became of a request that changed nothing (rejected, expired,
    failed): every outcome is on record, not only what was carried out."""
    try:
        for item in rec.items if items is None else items:
            audit().add(kind=rec.kind, target_id=item["id"], label=item.get("label", ""), before=None,
                        after=None, actor=rec.actor, instruction=rec.instruction, status=status,
                        request_id=rec.request_id, decided_by=rec.decided_by)
    except Exception as err:  # noqa: BLE001 — the decision stands either way
        log.warning("change_gate: could not audit %s request %s: %s", status, rec.request_id, err)


async def _audit_refused(kind: str, actor: dict[str, Any], targets: list[dict[str, Any]], why: str) -> None:
    from .db_executor import run_in_db_thread

    def write() -> None:
        try:
            for t in targets:
                item = _item(t)
                audit().add(kind=kind, target_id=item["id"], label=item["label"], before=None, after=None,
                            actor=actor, instruction={"source": "agent", "why": why}, status="refused")
        except Exception as err:  # noqa: BLE001
            log.warning("change_gate: could not audit a refusal: %s", err)

    await run_in_db_thread(write)


async def _announce(rec: _Request) -> None:
    if not rec.window:
        return
    if announce_request is not None:
        try:
            await announce_request(rec.public())
        except Exception as err:  # noqa: BLE001
            log.warning("change_gate: announce failed: %s", err)
    for listener in list(request_listeners):
        try:
            await listener(rec.public())
        except Exception as err:  # noqa: BLE001 — the window has it either way
            log.warning("change_gate: a request listener failed: %s", err)


#: request id -> the task that writes its expiry to the audit when it lapses.
_expiry_timers: dict[str, asyncio.Task[None]] = {}
#: Cards on their way to a chat, by request id (_send_card).
_card_sends: dict[str, asyncio.Task[None]] = {}
#: Computer-only notices on their way to a chat (_send_window_notice).
_notice_sends: set[asyncio.Task[None]] = set()


async def _expire_at(rec: _Request) -> None:
    """Expire a request on time: its audit row is written when it lapses, not
    on the next read (Requests.get does the expiring and the writing)."""
    try:
        await asyncio.sleep(max(0.0, rec.expires_at - time.time()) + 0.01)
        requests.get(rec.request_id)
        if rec.status == "expired":
            await _tell_expired(rec)
    finally:
        _expiry_timers.pop(rec.request_id, None)


async def _tell_expired(rec: _Request) -> None:
    pane_id = str(rec.actor.get("pane_id") or "") if rec.actor.get("kind") == "pane" else ""
    if not pane_id or not rec.window or notify_requester is None:
        return
    minutes = max(1, round((rec.expires_at - rec.created_at) / 60))
    text = (f"Your change request {rec.request_id} ({rec.kind}: {rec.summary[:120]}) expired: nobody "
            f"answered it within {minutes} min, so nothing was changed. change_request_status reports it "
            "as expired; ask again if it is still needed.")
    try:
        await notify_requester(pane_id, text)
    except Exception as err:  # noqa: BLE001 — the request stays expired either way
        log.warning("change_gate: could not tell %s that request %s expired: %s", pane_id, rec.request_id, err)


def _reset_for_test() -> None:
    global announce_request, post_request_to_chat, post_summary_to_chat, notify_window, find_user_chat
    global notify_requester, post_notice_to_chat
    for task in [*_expiry_timers.values(), *_card_sends.values(), *_notice_sends]:
        task.cancel()
    _expiry_timers.clear()
    _card_sends.clear()
    _notice_sends.clear()
    requests._reset_for_test()
    _deferred.clear()
    _recovered.clear()
    for entry in _pending_summaries.values():
        if entry.get("task") is not None:
            entry["task"].cancel()
    _pending_summaries.clear()
    announce_request = post_request_to_chat = post_summary_to_chat = notify_window = find_user_chat = None
    post_notice_to_chat = None
    notify_requester = None
