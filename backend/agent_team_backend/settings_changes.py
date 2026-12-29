"""Changes an agent makes to settings (plan cli-settings-mcp_9b3777).

The settings_* MCP tools land here. A tier ``a`` change is written at once,
recorded in ``settings_audit`` and shown in every main window with an undo
button (``settings.agent_changed``). A tier ``b`` change is only a draft: it
is held as a request (``settings.agent_request.changed``) that a main
window's own WS session approves or turns down (``settings.agent_request.decide``);
an agent reaches Navide through MCP alone and has no such session. A tier
``c`` setting is refused before anything is read.

Undo (``settings.revert`` from a main window, settings_reset with a change id
from an agent) writes the value the change replaced. From a main window it is
the user's own click; from an agent it is tiered like any other change.

The audit keeps the newest ``AUDIT_KEEP`` rows, and both values of each as they
were, to go back to: a rule the user wrote may read as a secret, so whatever
shows a row masks it (change_log). A tier c setting never reaches it.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import threading
import time
import uuid
from typing import Any

from . import change_gate, guard_off
from . import settings_registry as reg
from .guard.store import SWITCHES, switch_key
from .ipc import make_error, make_event, make_response

log = logging.getLogger(__name__)

AUDIT_KEEP = 1000
REQUEST_TTL_S = 15 * 60
REQUEST_WAIT_MAX_S = 60
CHANGED_EVENT = "settings.agent_changed"
REQUEST_EVENT = "settings.agent_request.changed"
FINAL = ("completed", "failed", "rejected", "expired")
_COMPONENT = "settings_audit"
#: The own switches of the protections under Guard, held to the same rules as
#: Guard's own: in both lists below.
GUARD_SWITCHES = tuple(map(switch_key, SWITCHES))
#: The name gate_bridge links this registry's requests under.
AREA = "settings"
#: Tier b changes the user's instruction does not carry: they lower this
#: machine's protection (Guard off), so only the main window decides them.
MAIN_WINDOW_ONLY = ("guard.enabled", "guard.commands_enabled", *GUARD_SWITCHES)
#: Actor kind of a paired phone (mobile_settings): decided like the user's own
#: private chat, so its tier b changes are confirmed on a card on the phone and
#: need no main window.
PHONE_ACTOR = "phone"
#: Called with (event, record) after every applied change (CHANGED_EVENT) and
#: every request announcement (REQUEST_EVENT); paired phones listen here.
listeners: list[Any] = []
#: Settings never switched from a chat, on or off: an instruction from any
#: chat is refused, one the user typed into the pane on this computer applies
#: at once, and with none the card is the main window's only.
NEVER_FROM_A_CHAT = ("guard.enabled", "guard.commands_enabled", *GUARD_SWITCHES)
GUARD_ONLY_HERE = ("Guard can only be switched on this computer: an instruction from a chat cannot "
                   "switch it. Ask the user to tell you in the pane here, or to switch it in Settings → Security.")


def _local_instruction(user_instruction: str, gate_actor: dict[str, Any] | None) -> bool | None:
    """Whether a usable ``user_instruction`` was typed on this computer (True)
    or came from a chat (False); None when it vouches for nothing. Anything
    that is not a local receipt counts as a chat, whatever the platform."""
    from . import user_commands

    if not user_instruction or gate_actor is None:
        return None
    checked = user_commands.verify(user_instruction, str(gate_actor.get("pane_id") or ""), strict=True, latest=True)
    if isinstance(checked, user_commands.Refusal):
        return None
    return (None if checked.outlasted else True) if checked.source == user_commands.LOCAL and not checked.chat_ref else False


def _create_schema(cur: Any) -> None:
    cur.execute(
        "CREATE TABLE settings_audit ("
        " id TEXT PRIMARY KEY, ts REAL NOT NULL, key TEXT NOT NULL,"
        " old_json TEXT NOT NULL, new_json TEXT NOT NULL, tier TEXT NOT NULL,"
        " actor_json TEXT NOT NULL, reason TEXT NOT NULL, status TEXT NOT NULL,"
        " request_id TEXT, reverts TEXT, reverted_by TEXT)"
    )
    cur.execute("CREATE INDEX settings_audit_ts ON settings_audit (ts)")


class SettingsAudit:
    def __init__(self, db: Any) -> None:
        self._db = db
        db.migrate(_COMPONENT, 1, _create_schema)

    def add(self, *, key: str, old: Any, new: Any, tier: str, actor: dict[str, Any], reason: str,
            status: str, request_id: str | None = None, reverts: str | None = None) -> dict[str, Any]:
        row = {
            "id": uuid.uuid4().hex[:12], "ts": time.time(), "key": key, "old": old, "new": new,
            "tier": tier, "actor": dict(actor), "reason": change_gate._hide(reason[:500]), "status": status,
            "request_id": request_id, "reverts": reverts, "reverted_by": None,
        }
        with self._db.transaction() as cur:
            cur.execute(
                "INSERT INTO settings_audit (id, ts, key, old_json, new_json, tier, actor_json, reason,"
                " status, request_id, reverts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (row["id"], row["ts"], key, json.dumps(old), json.dumps(new), tier,
                 json.dumps(row["actor"], ensure_ascii=False), row["reason"], status, request_id, reverts),
            )
            if reverts:
                cur.execute("UPDATE settings_audit SET reverted_by = ? WHERE id = ?", (row["id"], reverts))
            cur.execute(
                "DELETE FROM settings_audit WHERE id NOT IN"
                " (SELECT id FROM settings_audit ORDER BY ts DESC LIMIT ?)", (AUDIT_KEEP,),
            )
        return row

    def get(self, change_id: str) -> dict[str, Any] | None:
        with self._db.transaction() as cur:
            row = cur.execute("SELECT * FROM settings_audit WHERE id = ?", (change_id,)).fetchone()
        return _row(row) if row else None

    def recent(self, key: str = "", limit: int = 20) -> list[dict[str, Any]]:
        sql = "SELECT * FROM settings_audit"
        args: tuple[Any, ...] = ()
        if key:
            sql += " WHERE key = ?"
            args = (key,)
        sql += " ORDER BY ts DESC LIMIT ?"
        with self._db.transaction() as cur:
            rows = cur.execute(sql, (*args, max(1, min(int(limit), AUDIT_KEEP)))).fetchall()
        return [_row(r) for r in rows]


def _row(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"], "ts": row["ts"], "key": row["key"], "old": json.loads(row["old_json"]),
        "new": json.loads(row["new_json"]), "tier": row["tier"], "actor": json.loads(row["actor_json"]),
        "reason": row["reason"], "status": row["status"], "request_id": row["request_id"],
        "reverts": row["reverts"], "reverted_by": row["reverted_by"],
    }


_audit: SettingsAudit | None = None


def audit() -> SettingsAudit:
    global _audit
    if _audit is None:
        from . import app

        _audit = SettingsAudit(app.database)
    return _audit


def _set_audit_for_test(value: SettingsAudit | None) -> None:
    global _audit
    _audit = value


# ── requests (tier b drafts) ──────────────────────────────────────────────


class Requests:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._records: dict[str, dict[str, Any]] = {}

    def file(self, *, key: str, value: Any, previous: Any, reason: str, requester: dict[str, Any],
             reverts: str | None = None) -> dict[str, Any]:
        now = time.time()
        record = {
            "approval_id": uuid.uuid4().hex, "key": key, "value": copy.deepcopy(value),
            "previous": copy.deepcopy(previous), "reason": reason[:500], "requester": dict(requester),
            "reverts": reverts, "status": "pending", "change_id": None, "error": None,
            "created_at": now, "expires_at": now + REQUEST_TTL_S,
        }
        with self._lock:
            self._expire()
            self._records[record["approval_id"]] = record
            return copy.deepcopy(record)

    def get(self, approval_id: str) -> dict[str, Any] | None:
        with self._lock:
            self._expire()
            record = self._records.get(approval_id)
            return copy.deepcopy(record) if record else None

    def pending(self) -> list[dict[str, Any]]:
        with self._lock:
            self._expire()
            return [copy.deepcopy(r) for r in self._records.values() if r["status"] == "pending"]

    def claim(self, approval_id: str) -> dict[str, Any] | None:
        """Take a pending request for applying; None when it is not pending.
        Claimed under the lock, so of two deciders only the first applies it;
        an applying request is neither listed nor expired until it is settled."""
        with self._lock:
            self._expire()
            record = self._records.get(approval_id)
            if record is None or record["status"] != "pending":
                return None
            record["status"] = "applying"
            return copy.deepcopy(record)

    def settle(self, approval_id: str, status: str, **fields: Any) -> dict[str, Any] | None:
        """Move a pending (or claimed) request on; None when it is unknown or already settled."""
        with self._lock:
            self._expire()
            record = self._records.get(approval_id)
            if record is None or record["status"] not in ("pending", "applying"):
                return None
            record["status"] = status
            record.update(fields)
            return copy.deepcopy(record)

    def _expire(self) -> None:
        now = time.time()
        for record in self._records.values():
            if record["status"] == "pending" and record["expires_at"] <= now:
                record["status"] = "expired"
        for approval_id in [i for i, r in self._records.items()
                            if r["status"] in FINAL and r["expires_at"] + REQUEST_TTL_S <= now]:
            del self._records[approval_id]

    def _reset_for_test(self) -> None:
        with self._lock:
            self._records.clear()


requests = Requests()


async def wait(approval_id: str, wait_s: float) -> dict[str, Any] | None:
    deadline = time.monotonic() + max(0.0, min(float(wait_s or 0), REQUEST_WAIT_MAX_S))
    while True:
        record = requests.get(approval_id)
        if record is None or record["status"] not in ("pending", "applying") or time.monotonic() >= deadline:
            return record
        await asyncio.sleep(0.25)


# ── applying ──────────────────────────────────────────────────────────────


def label(spec: reg.Spec) -> dict[str, Any]:
    return {"key": spec.key, "title": spec.title, "label_key": spec.label_key, "settings_path": spec.settings_path}


def _request_view(record: dict[str, Any]) -> dict[str, Any]:
    """A request as the window's card reads it."""
    from . import telemetry

    spec = reg.lookup(record["key"])
    return {**record, "setting": label(spec) if spec else None,
            "not_sent_yet": telemetry.turned_on_unsent(record["key"], record["value"])}


async def _announce_change(row: dict[str, Any], spec: reg.Spec) -> None:
    from . import app

    await app.broadcast_main_windows(make_event(CHANGED_EVENT, {**row, "setting": label(spec)}))
    await _notify(CHANGED_EVENT, row)


async def _notify(event: str, record: dict[str, Any]) -> None:
    import logging

    for listener in list(listeners):
        try:
            await listener(event, copy.deepcopy(record))
        except Exception:  # noqa: BLE001 - a listener never stops the change
            logging.getLogger(__name__).exception("settings listener failed on %s", event)


async def _announce_request(record: dict[str, Any]) -> None:
    from . import app

    await app.broadcast_main_windows(make_event(REQUEST_EVENT, _request_view(record)))
    await _notify(REQUEST_EVENT, record)
    if record["status"] in FINAL:
        from . import gate_bridge

        await gate_bridge.settled(AREA, record["approval_id"], record["status"], record.get("error"),
                                  no_record=record.get("no_record") is True)


def _refusal(code: str, error: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "error": error, "error_code": code, **extra}


def human_only(spec: reg.Spec) -> dict[str, Any]:
    return _refusal(
        "settings_human_only",
        f"{spec.title} is the user's to change, in {spec.settings_path}. {spec.description} "
        'Open it for them with ui_invoke ui.settings.open.',
        settings_path=spec.settings_path,
    )


async def _write(spec: reg.Spec, value: Any, base: Any = reg.MISSING) -> None:
    """``base`` is the value the change was asked against: a list setting
    then writes only what the change itself adds and drops."""
    assert spec.store is not None and spec.tier != "c"
    if spec.store.change is not None and base is not reg.MISSING:
        await spec.store.change(base, value)
    else:
        await spec.store.write(value)


async def _apply(spec: reg.Spec, old: Any, new: Any, *, tier: str, actor: dict[str, Any], reason: str,
                 status: str, request_id: str | None = None, reverts: str | None = None,
                 base: Any = reg.MISSING, written: dict[str, Any] | None = None) -> dict[str, Any]:
    """``written["done"]`` is set once the value itself is written, and
    ``written["change_id"]`` once its audit row is."""
    from .db_executor import run_in_db_thread

    await _write(spec, new, base)
    if actor.get("pane_id") and await guard_off.read_outside(actor):
        actor = {**actor, "read_outside": True}  # said beside the change in the list of changes
    if written is not None:
        written["done"] = True
    row = await run_in_db_thread(
        lambda: audit().add(key=spec.key, old=old, new=new, tier=tier, actor=actor, reason=reason,
                            status=status, request_id=request_id, reverts=reverts)
    )
    if written is not None:
        written["change_id"] = row["id"]
    await _announce_change(row, spec)
    return row


async def propose(key: str, value: Any, *, actor: dict[str, Any], reason: str,
                  reverts: str | None = None, user_instruction: str = "",
                  gate_actor: dict[str, Any] | None = None) -> dict[str, Any]:
    """An agent's change: applied (tier a), filed for the user (tier b) or refused.

    A tier b change goes through the change gate first (gate_bridge): the
    user's own instruction applies it at once; with none, the card goes to
    the user's chat too (Guard's stays the main window's)."""
    from . import app

    spec = reg.lookup(key)
    if spec is None:
        return _refusal("unknown-setting", f"no setting {key!r}; settings_list shows them")
    if spec.tier == "c" or (actor.get("kind") == PHONE_ACTOR and spec.key in MAIN_WINDOW_ONLY):
        return human_only(spec)
    if spec.key in NEVER_FROM_A_CHAT:
        local = _local_instruction(user_instruction, gate_actor)
        if local is False:
            return _refusal("not-from-a-chat", GUARD_ONLY_HERE, settings_path=spec.settings_path)
        if local is None:
            user_instruction = ""  # vouches for nothing: the main window's card only
    try:
        new = reg.coerce(spec, value)
    except reg.InvalidValue as err:
        return _refusal("invalid-value", f"{spec.key} {err}", range=reg.describe(spec)["range"])
    old = await reg.read(spec)
    if old == new and type(old) is type(new):
        return {"ok": True, "status": "unchanged", "key": spec.key, "value": old}
    tier = reg.tier_for(spec, old, new)
    if tier == "a":
        try:
            row = await _apply(spec, old, new, tier=tier, actor=actor, reason=reason, status="applied",
                               reverts=reverts)
        except ValueError as err:
            return _refusal("invalid-value", str(err))
        return {"ok": True, "status": "applied", "key": spec.key, "previous": old, "value": new,
                "change_id": row["id"]}
    routed = None
    if gate_actor is not None and (user_instruction or spec.key not in NEVER_FROM_A_CHAT):
        routed = await _route(spec, old, new, actor=actor, reason=reason, reverts=reverts,
                              user_instruction=user_instruction, gate_actor=gate_actor)
        if routed.answer is not None:
            return routed.answer
    on_phone = actor.get("kind") == PHONE_ACTOR
    if not app.has_main_window() and not on_phone and not (routed is not None and routed.in_chat):
        if routed is not None:
            await routed.abandon("no main window")
        return _refusal("no-main-window", "no Navide main window is open for the user to confirm this change")
    from .change_gate import where_to_answer

    record = requests.file(key=spec.key, value=new, previous=old, reason=reason, requester=actor, reverts=reverts)
    if routed is not None:
        routed.link(record["approval_id"])
    await _announce_request(record)
    return {"ok": True, "status": "needs-user", "key": spec.key, "previous": old, "value": new,
            "approval_id": record["approval_id"], "expires_at": record["expires_at"],
            "note": (CARD_IN_CHAT_NOTE.format(where=routed.chat_place)
                     if routed is not None and routed.in_chat else CARD_IN_NAVIDE_NOTE)
                    + " settings_request_status tells you whether it was confirmed or turned down. "
                    + where_to_answer(routed.gate_id if routed is not None else "")}


#: What an agent is told about a tier b request: where its confirmation card
#: went, so it never sends the user to a window that may not be open.
CARD_IN_CHAT_NOTE = "A confirmation card was sent in {where}; waiting for the user to press it."
CARD_IN_NAVIDE_NOTE = "A confirmation card was sent in Navide; waiting for the user to press it."


def _shown(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False) if isinstance(value, (bool, type(None))) else str(value)


async def _route(spec: reg.Spec, old: Any, new: Any, *, actor: dict[str, Any], reason: str,
                 reverts: str | None, user_instruction: str, gate_actor: dict[str, Any]) -> Any:
    from . import gate_bridge

    async def direct(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        current = await reg.read(spec)
        try:
            row = await _apply(spec, current, new, tier="b", actor=actor, reason=reason, status="approved",
                               reverts=reverts, base=old)
        except ValueError as err:
            return [{"id": spec.key, "ok": False, "error": str(err)}]
        return [{"id": spec.key, "ok": True, "before": current, "after": new, "change_id": row["id"]}]

    async def via_area(approval_id: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = await decide(approval_id, True, decider=DECIDER_CHAT)
        if out.get("error_code") == "not-pending":
            # Decided elsewhere first: the chat hears how that went, once it has.
            record = await wait(approval_id, REQUEST_WAIT_MAX_S)
            if record is not None and record["status"] == "completed":
                out = {"ok": True, "status": "completed", "change_id": record["change_id"],
                       **({"no_record": True} if record.get("no_record") is True else {})}
            elif record is not None and record["status"] == "rejected":
                out = {"ok": False, "error": REJECTED_ELSEWHERE}
            elif record is not None and record["status"] in ("pending", "applying"):
                out = {"ok": False, "error": STILL_WORKING}  # the chat hears the result later
            elif record is not None:
                out = {"ok": False, "error": f"the request is {record['status']}"}
        if out.get("ok") and out.get("status") == "completed":
            return [{"id": spec.key, "ok": True, "before": old, "after": new, "change_id": out["change_id"],
                     **({"no_record": True} if out.get("no_record") is True else {})}]
        return [{"id": spec.key, "ok": False, "error": str(out.get("error") or "not applied")}]

    async def reject_area(approval_id: str) -> bool:
        # False: another decider is applying it, so this turning down did not take.
        return (await decide(approval_id, False, decider=DECIDER_CHAT)).get("error_code") != "not-pending"

    from .change_gate_text import REJECTED_ELSEWHERE, STILL_WORKING, discloses

    routed = await gate_bridge.route(
        gate_actor, "setting.set", "",
        [{"id": spec.key, "label": f"{spec.title}: {_shown(old)} → {_shown(new)}",
          "detail": {"setting": spec.key, "from": old, "to": new},
          **({"disclose": True} if discloses(spec.key, new) else {})}],
        str(gate_actor.get("workspace") or ""), user_instruction, area=AREA,
        direct=direct, via_area=via_area, reject_area=reject_area,
        window_only=spec.key in NEVER_FROM_A_CHAT,
    )
    assert routed is not None  # setting.set is no trust kind
    return routed


async def reset(key: str = "", change_id: str = "", *, actor: dict[str, Any], reason: str,
                user_instruction: str = "", gate_actor: dict[str, Any] | None = None) -> dict[str, Any]:
    """Back to the default (``key``) or to what one change replaced (``change_id``)."""
    if change_id:
        from .db_executor import run_in_db_thread

        row = await run_in_db_thread(lambda: audit().get(change_id))
        if row is None:
            return _refusal("unknown-change", "no change with that id (only the newest are kept)")
        if row["reverted_by"]:
            return _refusal("already-reverted", "that change was already undone", reverted_by=row["reverted_by"])
        value = row["old"]
        spec = reg.lookup(row["key"])
        if spec is not None and spec.store is not None and spec.store.change is not None and spec.tier != "c":
            # As the window's undo (base=row["new"]): only what that change
            # added and dropped is taken back, on top of the value in force.
            current, before, after = await reg.read(spec), row["old"], row["new"]
            value = ([v for v in current if v in before or v not in after]
                     + [v for v in before if v not in after and v not in current])
        return await propose(row["key"], value, actor=actor, reason=reason, reverts=change_id,
                             user_instruction=user_instruction, gate_actor=gate_actor)
    spec = reg.lookup(key)
    if spec is None:
        return _refusal("unknown-setting", f"no setting {key!r}; settings_list shows them")
    if spec.tier == "c":
        return human_only(spec)
    return await propose(spec.key, spec.default, actor=actor, reason=reason,
                         user_instruction=user_instruction, gate_actor=gate_actor)


async def revert_by_user(change_id: str) -> dict[str, Any]:
    """The undo button in a main window: the user's own click, so no tier check
    (a tier c setting is never in the audit)."""
    from .db_executor import run_in_db_thread

    row = await run_in_db_thread(lambda: audit().get(change_id))
    if row is None:
        return _refusal("unknown-change", "no change with that id")
    if row["reverted_by"]:
        return _refusal("already-reverted", "already undone")
    spec = reg.lookup(row["key"])
    if spec is None or spec.tier == "c" or spec.store is None:
        return _refusal("unknown-setting", "this setting can no longer be changed here")
    old = await reg.read(spec)
    try:
        undo = await _apply(spec, old, row["old"], tier=row["tier"], actor={"kind": "user"},
                            reason="undo", status="reverted", reverts=change_id, base=row["new"])
    except ValueError as err:
        return _refusal("invalid-value", str(err))
    return {"ok": True, "change_id": undo["id"], "value": row["old"]}


#: Who decides a tier b request: a main window (the default), the user's own
#: chat through the change gate, or a paired phone's card.
DECIDER_WINDOW = "window"
DECIDER_CHAT = "chat"
DECIDER_PHONE = "phone"


async def decide(approval_id: str, approve: bool, *, decider: str = DECIDER_WINDOW) -> dict[str, Any]:
    """A main window approves or turns down a tier b request; a chat or a phone
    may too, except for a MAIN_WINDOW_ONLY setting, which only a main window
    decides (the request stays pending). The request is claimed before anything
    is awaited: of two deciders the first wins and the other is answered
    not-pending."""
    known = requests.get(approval_id)
    if known is None:
        return _refusal("unknown-request", "no such request (a restart forgets them)")
    if decider != DECIDER_WINDOW and known["key"] in MAIN_WINDOW_ONLY:
        return _refusal("main-window-only", "only the Navide main window decides this change")
    record = requests.claim(approval_id)
    if record is None:
        known = requests.get(approval_id)
        if known is None:
            return _refusal("unknown-request", "no such request (a restart forgets them)")
        return _refusal("not-pending", f"the request is {known['status']}")
    if not approve:
        settled = requests.settle(approval_id, "rejected")
        await _announce_request(settled or record)
        return {"ok": True, "status": "rejected"}
    spec = reg.lookup(record["key"])
    if spec is None or spec.tier == "c":
        settled = requests.settle(approval_id, "failed", error="setting not available")
        await _announce_request(settled or record)
        return _refusal("unknown-setting", "this setting can no longer be changed here")
    written: dict[str, Any] = {}
    try:
        old = await reg.read(spec)
        row = await _apply(spec, old, record["value"], tier="b", actor=record["requester"],
                           reason=record["reason"], status="approved", request_id=approval_id,
                           reverts=record["reverts"], base=record["previous"], written=written)
    except BaseException as err:
        # Never left applying. Once the value is written the setting did
        # change: completed, whatever came after (the audit failing, a cancel).
        cancelled = isinstance(err, asyncio.CancelledError)
        if written.get("done") and (cancelled or isinstance(err, Exception)):
            change_id = written.get("change_id")
            kept = {"change_id": change_id} if change_id else {"no_record": True}
            settled = requests.settle(approval_id, "completed", **kept)
            await _announce_request(settled or record)
            if cancelled:
                raise
            log.warning("settings: %s was written, then %s", spec.key, type(err).__name__)
            return {"ok": True, "status": "completed", "change_id": change_id, **kept}
        if isinstance(err, ValueError):
            settled = requests.settle(approval_id, "failed", error=str(err))
            await _announce_request(settled or record)
            return _refusal("invalid-value", str(err))
        # Never left applying, and the error goes on up.
        settled = requests.settle(approval_id, "failed", error=str(err) or type(err).__name__)
        if cancelled or isinstance(err, Exception):
            await _announce_request(settled or record)
        raise
    settled = requests.settle(approval_id, "completed", change_id=row["id"])
    await _announce_request(settled or record)
    return {"ok": True, "status": "completed", "change_id": row["id"]}


async def withdraw(approval_id: str, error: str) -> bool:
    """Settle a pending request as failed without applying it (its requester
    could not be shown the card); every window drops it. Only while it is
    still pending: one a decider has claimed is left to that decider."""
    if requests.claim(approval_id) is None:
        return False
    settled = requests.settle(approval_id, "failed", error=error)
    if settled is None:
        return False
    await _announce_request(settled)
    return True


def public_request(record: dict[str, Any]) -> dict[str, Any]:
    view = copy.deepcopy(record)
    view.pop("requester", None)
    return view


# ── WS (main windows only) ────────────────────────────────────────────────


async def _main_only(session: Any, msg_id: str, msg_type: str) -> bool:
    from . import app

    if app.is_main_window(session):
        return True
    await session.send_json(make_error(msg_id, msg_type, "FORBIDDEN", "only a Navide main window can do this"))
    return False


async def ws_request_list(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    if not await _main_only(session, msg_id, msg_type):
        return
    items = [_request_view(record) for record in requests.pending()]
    await session.send_json(make_response(msg_id, msg_type, {"ok": True, "requests": items}))


async def ws_request_decide(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    if not await _main_only(session, msg_id, msg_type):
        return
    result = await decide(str(payload.get("approval_id") or ""), payload.get("approve") is True)
    await session.send_json(make_response(msg_id, msg_type, result))


async def ws_revert(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    if not await _main_only(session, msg_id, msg_type):
        return
    result = await revert_by_user(str(payload.get("change_id") or ""))
    await session.send_json(make_response(msg_id, msg_type, result))


HANDLERS = {
    "settings.agent_request.list": ws_request_list,
    "settings.agent_request.decide": ws_request_decide,
    "settings.revert": ws_revert,
}
