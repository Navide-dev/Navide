"""Consents the Electron Host asks for on the change gate's card.

A plugin that wants to do something only the user may allow (change files in
a workspace, start its backend for the first time, send text to a pane...)
used to wait on a native dialog on this computer. The Host now asks here
instead: the request becomes a change gate request, so the user answers it on
the desktop card or in a chat, whichever comes first. The Host carries the
change out itself once told it was allowed; the gate only records the answer.

No answer in ``ASK_TTL_S`` is a refusal, and so is a backend the Host cannot
reach (the Host decides that side). Only the Host's own authenticated
session may ask: neither a plugin nor a window reaches this.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
import weakref
from typing import Any, Awaitable, Callable

from . import change_gate
from .ipc import make_error, make_event, make_response

log = logging.getLogger(__name__)

#: How long a plugin waits for the user before the answer is "no". Shorter
#: than the gate's own expiry: a plugin (or the agent behind it) is blocked
#: on the answer, not coming back for it later.
ASK_TTL_S = 5 * 60
ASK_EVENT = "change_gate.host.ask"
DECIDED_EVENT = "change_gate.host.decided"
#: The Host stopped waiting (its own timer ran out): the card goes with it.
WITHDRAW = "change_gate.host.withdraw"
#: The kinds the Host may ask for. Each one has its card wording in
#: change_gate_text.
KINDS: frozenset[str] = frozenset({
    "plugin.workspace_write", "plugin.agent_write", "plugin.backend_run",
    "plugin.web_port", "plugin.browser_write",
    "plugin.git_account_add", "plugin.git_account_bind", "plugin.git_account_use",
    "plugin.issue_dispatch", "plugin.issue_spawn",
    "plugin.share_publish", "plugin.share_chat", "plugin.keybindings",
    "plugin.send_to_pane", "plugin.web_credential_use", "plugin.web_credential_enter",
    # aiCli.openAgents: one card for the whole batch, a row per pane.
    "plugin.open_panes",
    # groupChat.create / setMembers adding panes the plugin did not open: one
    # card, a row per pane.
    "plugin.group_members",
    # A high-risk saved sign-in: answered on the main window's card only
    # (change_gate.NOTICE_ONLY_KINDS); chats get a notice without buttons.
    "plugin.web_credential_use_high",
    # 0.2.59: one batch of actions an agent asked a plugin to take (the
    # agentConfirm capability). The main window's card only, never a chat
    # (change_gate.WINDOW_ONLY_KINDS), and open for a minute.
    "plugin.action_confirm",
})
#: Kinds that wait for less than ASK_TTL_S. The Host withdraws the card at the
#: same moment (src/main/plugins/agentConfirm.ts AGENT_CONFIRM_TTL_MS).
KIND_TTL_S: dict[str, float] = {"plugin.action_confirm": 60}
#: Allowed, then checked and filled in by the Host: recorded and told only once it says so (``filled``).
FILLS = frozenset({"plugin.web_credential_use", "plugin.web_credential_use_high"})
ITEMS_MAX = 50
#: The risks a plugin may declare for an agentConfirm batch
#: (packages/plugin-contracts/src/agentConfirm.ts AGENT_CONFIRM_RISKS).
RISKS: frozenset[str] = frozenset({"low", "medium", "high"})
POLL_S = 0.25

#: request id -> the task waiting for its outcome.
_watchers: dict[str, asyncio.Task[None]] = {}
#: request id -> the Host session that asked, and alone may withdraw it.
_owners: dict[str, Any] = {}
#: (session, the Host's own reference) -> the request id it asked for. The
#: Host may give up before the reply carrying the id reaches it.
_refs: dict[tuple[int, str], str] = {}
#: References a Host withdrew before its ask was handled (each message is its
#: own task, so the withdraw can overtake the ask).
_given_up: set[tuple[int, str]] = set()
#: Asks allowed at once because Guard is off, until their answer is told.
_allowed: set[str] = set()
#: Host sessions that ended: an ask still being filed for one is withdrawn as
#: soon as its card exists, since no answer can reach it.
_ended: weakref.WeakSet[Any] = weakref.WeakSet()
REF_MAX = 128


def _lines(value: Any) -> list[str]:
    """Every line, none dropped: what the user approves is all of it."""
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for entry in value:
        if isinstance(entry, str):
            out.extend(entry.split("\n"))
    return out


def _document(value: Any) -> dict[str, str] | None:
    """A plan document the item is about, as the Plans window opens it."""
    if not isinstance(value, dict):
        return None
    workspace, rel = value.get("workspace_path"), value.get("rel_path")
    if not (isinstance(workspace, str) and isinstance(rel, str) and workspace and rel):
        return None
    if len(workspace) > 4096 or len(rel) > 4096:
        return None
    return {"workspace_path": workspace, "rel_path": rel}


def _targets(payload: dict[str, Any]) -> list[dict[str, Any]] | None:
    raw = payload.get("items")
    if not isinstance(raw, list) or not raw or len(raw) > ITEMS_MAX:
        return None
    targets = []
    for n, entry in enumerate(raw):
        if not isinstance(entry, dict) or not isinstance(entry.get("label"), str):
            return None
        target: dict[str, Any] = {"id": str(entry.get("id") or n), "label": entry["label"]}
        lines = _lines(entry.get("lines"))
        if lines:
            target["detail"] = {"text_lines": lines}
        risk, destination = entry.get("risk"), entry.get("destination")
        if (risk is not None and risk not in RISKS) or (destination is not None and not isinstance(destination, str)):
            return None
        if risk is not None:
            # The plugin's own reading of an agentConfirm batch; the card
            # warns on it (change_gate_text).
            target.setdefault("detail", {})["risk"] = risk
        if destination is not None and destination.strip():
            # Where the batch acts or sends data: its own line on the card.
            target.setdefault("detail", {})["destination"] = destination.strip()
        document = _document(entry.get("document"))
        if document is not None:
            # Not a line of the card: the desktop card's "Open document"
            # button, so the user can read what is published first.
            target.setdefault("detail", {})["open_document"] = document
        targets.append(target)
    return targets


async def ask(payload: dict[str, Any]) -> dict[str, Any]:
    """File the Host's consent request: ``{ok, request_id}``. :func:`watch`
    then tells whoever asked what the user answered."""
    kind = str(payload.get("kind") or "")
    plugin = payload.get("plugin") if isinstance(payload.get("plugin"), dict) else {}
    name = str(plugin.get("name") or plugin.get("id") or "")
    targets = _targets(payload)
    if kind not in KINDS or not name or targets is None:
        return {"ok": False, "error_code": "bad-request", "error": "unknown kind or malformed request"}
    workspace = str(payload.get("workspace") or "")
    actor = {"kind": "plugin", "plugin_id": str(plugin.get("id") or ""), "pane_id": str(payload.get("pane_id") or ""),
             "pane_name": name, "workspace": workspace}

    async def apply(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        # The Host carries it out once told: nothing to do here.
        if filled and payload.get("broke_off") is True:
            return [{"id": item["id"], "ok": False, "error": change_gate.BROKE_OFF} for item in items]
        later = {"later": True} if kind in FILLS and not filled else {}
        return [{"id": item["id"], "ok": True, **later} for item in items]

    filled = str(payload.get("filled") or "")
    if filled and kind in FILLS:
        rec = change_gate.requests.get(filled)
        if rec is not None:
            await change_gate._carry_out(kind, rec.actor, rec.items, apply, rec.receipt, filled, rec.why, rec.decided_by)
        elif filled.startswith("unasked-"):
            off = change_gate.Decision("execute", change_gate.guard_off.WHY, guard_off=True)
            await change_gate.carry_out(off, actor, kind, targets, apply)
        else:  # allowed before this backend started
            log.warning("host_consent: %s was filled in, its request %s is gone: not recorded", kind, filled)
        return {"filled": True}

    decision = await change_gate.authorize(actor, kind, name, targets, workspace, "", apply=apply,
                                           ttl_s=KIND_TTL_S.get(kind, ASK_TTL_S))
    if decision.decision == "execute":
        # Guard is off: allowed unasked. The answer goes the usual way, by watch().
        await change_gate.carry_out(decision, actor, kind, targets, apply)
        request_id = f"unasked-{uuid.uuid4().hex[:12]}"
        _allowed.add(request_id)
        return {"ok": True, "request_id": request_id}
    if decision.decision != "request":
        return {"ok": False, "error_code": "refused", "error": decision.reason}
    return {"ok": True, "request_id": decision.request_id}


def watch(request_id: str, tell: Callable[[str, str], Awaitable[None]]) -> None:
    """Run ``tell(request_id, answer)`` once the request is answered or lapses:
    ``answer`` is "allow", "deny" (the user said no) or "none" (no answer)."""
    _watchers[request_id] = asyncio.get_running_loop().create_task(_watch(request_id, tell))


_ANSWERS = {"completed": "allow", "rejected": "deny"}


async def _watch(request_id: str, tell: Callable[[str, str], Awaitable[None]]) -> None:
    answer = "none"
    try:
        while True:
            if request_id in _allowed:
                answer = "allow"
                break
            rec = change_gate.requests.get(request_id)
            if rec is None or rec.status in change_gate.FINAL:
                answer = _ANSWERS.get(rec.status, "none") if rec is not None else "none"
                break
            await asyncio.sleep(POLL_S)
    finally:
        _allowed.discard(request_id)
        _watchers.pop(request_id, None)
        _owners.pop(request_id, None)
        for key in [k for k, rid in _refs.items() if rid == request_id]:
            del _refs[key]
        try:
            await tell(request_id, answer)
        except Exception as err:  # noqa: BLE001 — the Host's own timer answers "no"
            log.warning("host_consent: could not tell the Host about %s: %s", request_id, err)


async def ws_ask(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """{kind, plugin: {id, name}, workspace?, pane_id?, items: [{id, label, lines?, risk?, destination?}]}
    -> {ok, request_id} ({filled} for one with ``filled``); the answer follows as ``change_gate.host.decided``
    {request_id, answer: "allow" | "deny" | "none"} on the same session."""
    if not getattr(session, "host_authenticated", False):
        await session.send_json(make_error(msg_id, msg_type, "FORBIDDEN", "only the Navide Host can ask this"))
        return

    async def tell(request_id: str, answer: str) -> None:
        await session.send_json(make_event(DECIDED_EVENT, {"request_id": request_id, "answer": answer}))

    payload = payload if isinstance(payload, dict) else {}
    ref = _ref(session, payload)
    result = await ask(payload)
    if result.get("ok"):
        request_id = str(result["request_id"])
        if session in _ended:
            await withdraw(request_id)
            await session.send_json(make_response(msg_id, msg_type, result))
            return
        _owners[request_id] = session
        if ref is not None:
            _refs[ref] = request_id
            if ref in _given_up:
                _given_up.discard(ref)
                await withdraw(request_id)
    await session.send_json(make_response(msg_id, msg_type, result))
    if result.get("ok"):
        watch(str(result["request_id"]), tell)


def _ref(session: Any, payload: dict[str, Any]) -> tuple[int, str] | None:
    """The Host's own reference for an ask, scoped to its session."""
    ref = payload.get("client_ref")
    if not isinstance(ref, str) or not ref or len(ref) > REF_MAX:
        return None
    return (id(session), ref)


async def withdraw(request_id: str) -> bool:
    """Nobody is waiting on the answer any more: the card stops taking one,
    so an Allow pressed later is not recorded as a change carried out."""
    _owners.pop(request_id, None)
    for key in [k for k, rid in _refs.items() if rid == request_id]:
        del _refs[key]
    return await change_gate.settle(request_id, "expired")


async def ws_withdraw(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    """{request_id} or {client_ref} -> {ok}: the Host that asked gave up
    waiting, with or without the id the reply to its ask carried."""
    payload = payload if isinstance(payload, dict) else {}
    request_id = str(payload.get("request_id") or "")
    ref = _ref(session, payload)
    if not request_id and ref is not None and getattr(session, "host_authenticated", False):
        request_id = _refs.get(ref, "")
        if not request_id:
            # Its ask has not been handled yet: withdrawn as soon as it is.
            _given_up.add(ref)
            await session.send_json(make_response(msg_id, msg_type, {"ok": True}))
            return
    if not getattr(session, "host_authenticated", False) or _owners.get(request_id) is not session:
        await session.send_json(make_error(msg_id, msg_type, "FORBIDDEN", "only the Host that asked can withdraw it"))
        return
    await session.send_json(make_response(msg_id, msg_type, {"ok": await withdraw(request_id)}))


async def drop_owner(session: Any) -> None:
    """The Host's session ended: no answer can reach whoever asked on it."""
    _ended.add(session)
    for request_id in [rid for rid, owner in _owners.items() if owner is session]:
        await withdraw(request_id)
    for key in [k for k in _given_up if k[0] == id(session)]:
        _given_up.discard(key)


def _reset_for_test() -> None:
    for task in list(_watchers.values()):
        task.cancel()
    _watchers.clear()
    _owners.clear()
    _refs.clear()
    _given_up.clear()
    _allowed.clear()
    _ended.clear()
