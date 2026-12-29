"""After an automatic quota switch: the record and the chat notice (plan agent-0-2-42_3f728e P3).

quota_failover tells its commit listeners about every switch that moved
credentials. An automatic one (the user set "Switch automatically") is the
one switch nobody clicked, so it goes where the other unattended switches go:
a row in account_switch_log (source "failover") and a notice to the bound
direct chats, with a "switch back" button where the chat has one. A switch
the user started from the window's announcement is their own click and is
left out, as a click in Settings is.

Everything here runs after the commit, on its own task: a failure is logged
and never reaches the switch.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable

log = logging.getLogger(__name__)

REQUESTER = "quota-failover"
_DEFAULT_SLOT_ID = "__default__"

_remove: Callable[[], None] | None = None
_remove_stuck: Callable[[], None] | None = None
_remove_confirmation: Callable[[], None] | None = None
# transaction id -> the chat requests asking about it.
_asked: dict[str, list[str]] = {}
# incident id -> the chats told that its panes went on by an API key.
_told_on_key: dict[str, set[str]] = {}


def account_name(app: Any, agent_key: str, profile_id: str) -> str:
    """The name the user gave the account (never an email lookup of its own)."""
    if profile_id == _DEFAULT_SLOT_ID:
        names = app.cli_profiles_store.list().get("defaultNames") or {}
        return str(names.get(agent_key) or "Default")
    profile = app.cli_profiles_store.get(profile_id) or {}
    return str(profile.get("name") or profile_id)


def chat_name(app: Any, agent_key: str, profile_id: str) -> tuple[str, bool]:
    """The name a chat shows for the account, as the desktop pane header chip names it
    (accountChipLabel): the user's alias, else the signed-in email's local part, else the
    given name. ``(label, builtin)``: builtin when the built-in Default has none of them,
    so the chat words it in its own language. Never the whole email."""
    if profile_id == _DEFAULT_SLOT_ID:
        alias = str((app.cli_profiles_store.list().get("defaultNames") or {}).get(agent_key) or "")
        name = ""
    else:
        profile = app.cli_profiles_store.get(profile_id) or {}
        name = str(profile.get("name") or profile_id)
        alias = name if profile.get("nameIsCustom") else ""
    if alias:
        return alias, False
    email = (app.credential_vault.identity(agent_key, profile_id) or {}).get("email")
    if isinstance(email, str) and "@" in email and email.index("@") > 0:
        return email[: email.index("@")], False
    return (name, False) if name else ("Default", True)


async def on_commit(event: dict[str, Any]) -> None:
    if not event.get("automatic"):
        return
    from . import api_key_accounts, app

    agent_key = str(event.get("agentKey") or "")
    from_id = str(event.get("fromSlotId") or _DEFAULT_SLOT_ID)
    to_id = str(event.get("toSlotId") or _DEFAULT_SLOT_ID)
    needs_login = bool(event.get("needsLogin"))
    from_name = await asyncio.to_thread(account_name, app, agent_key, from_id)
    to_name = await asyncio.to_thread(account_name, app, agent_key, to_id)
    # The audit row keeps the given names; only the chat gets the email-derived one.
    from_chat, from_builtin = await asyncio.to_thread(chat_name, app, agent_key, from_id)
    to_chat, to_builtin = await asyncio.to_thread(chat_name, app, agent_key, to_id)
    row_id = await asyncio.to_thread(
        app.account_switch_log.record_request,
        source="failover", requester=REQUESTER, agent_key=agent_key, to_profile_id=to_id,
        to_name=to_name, reason=f"quota ran out on {from_name}",
    )
    if row_id is not None:
        state = str(event.get("state") or "")
        await asyncio.to_thread(
            app.account_switch_log.finish, row_id,
            "switched" if state == "committed" else (state or "unknown"),
            code="target-needs-login" if needs_login else None,
            from_profile_id=from_id, from_name=from_name, to_name=to_name,
        )
    from .channels import get_manager

    manager = get_manager()
    if manager is None:
        return
    pane_ids = event.get("paneIds")
    on_key = not needs_login and api_key_accounts.is_api_key(app.cli_profiles_store.get(to_id))
    await manager.notify_failover_switch(
        agent_key=agent_key, pane_ids=[str(p) for p in pane_ids] if isinstance(pane_ids, list) else [],
        from_id=from_id, from_label=from_chat, from_builtin=from_builtin,
        to_id=to_id, to_label=to_chat, to_builtin=to_builtin, needs_login=needs_login,
        **({"on_key": True} if on_key else {}),
    )


def panes_moved(incident: Any, pane_ids: list[str], *, paid: bool) -> None:
    """The panes of a run are reopened on another account without a switch
    (api_key_accounts.take_over, quota_failover._move_to_current): tell their
    chats once when that one charges, and again only after a subscription
    account took them."""
    from .channels import get_manager
    from .quota_failover import _listener_done

    if not paid:
        _told_on_key.pop(incident.id, None)
        return
    manager = get_manager()
    if manager is not None:
        asyncio.ensure_future(manager.notify_on_key(
            agent_key=incident.agent_key, pane_ids=pane_ids, told=_told_on_key.setdefault(incident.id, set()),
        )).add_done_callback(_listener_done)


def _duration(seconds: float) -> str:
    minutes = max(0, int(seconds // 60))
    return f"{minutes // 60}h{minutes % 60:02d}m" if minutes >= 60 else f"{minutes}m"


def _follows(agent_key: str, pane_id: str) -> bool:
    """Whether the pane still moves by itself once it is free: a claude pane
    known not to be fixed to its account. False when that cannot be told."""
    from .mcp_server.pane_accounts import _account_dir_profile

    account, fixed = _account_dir_profile(pane_id)
    return agent_key == "claude" and bool(account) and not fixed


async def on_stuck(event: dict[str, Any]) -> float | None:
    """A stopped continuation is still open (or just expired): tell the chats,
    so an incident nobody saw in the window does not sit for hours. Returns the
    seconds until those that just heard another notice may hear it."""
    from datetime import datetime

    from . import app
    from .channels import get_manager

    manager = get_manager()
    about = event["about"]
    if manager is None or not about:
        return None
    expires_in = ""
    raw = event.get("expiresAt")
    if isinstance(raw, str) and raw:
        try:
            left = datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp() - time.time()
            expires_in = _duration(left)
        except ValueError:
            expires_in = ""
    agent_key = str(event.get("agentKey") or "")
    pane_ids = event.get("paneIds")
    pane_ids = [str(p) for p in pane_ids] if isinstance(pane_ids, list) else []
    # The panes on the account this run is about: only their chats read which pane
    # it names, not the chat of a pane on another spent account.
    own = set(pane_ids)
    if event.get("outgoingSlotId") not in about:
        pane_ids = []
    accounts = []
    for account in event.get("accounts") or []:
        label, builtin = await asyncio.to_thread(chat_name, app, agent_key, account["slotId"])
        accounts.append({"label": label, "builtin": builtin, "resets_at": str(account["resetsAt"] or ""),
                         "pane_ids": account["paneIds"], "round": str(account.get("round") or "")})
        if account["slotId"] == event.get("outgoingSlotId"):
            own.update(account["paneIds"])
        if account["slotId"] in about:
            pane_ids = sorted({*pane_ids, *account["paneIds"]})
    where = {"at": float(event["at"]), "held": bool(event.get("held")),
             "accounts": accounts, "first_pane": str(event.get("firstPaneId") or ""),
             "spent_round": str(event.get("round") or ""), "capped": bool(event.get("capped")),
             "force": bool(event.get("force")), "joined": bool(event.get("joined"))}
    if event.get("spent"):
        first = not event.get("reminders")
        await manager.notify_quota_spent(
            agent_key=agent_key, pane_ids=pane_ids, resets_at=str(event.get("resetsAt") or ""),
            # A chat waiting on a pane that ran out hears it from its own run,
            # which says nothing while no reset is known.
            told_pane_ids=[str(p) for p in event.get("reportedPaneIds") or []]
            if first and event.get("resetsAt") else [],
            **where,
        )
        return manager.spent_notice_wait(agent_key, where["at"])
    blocked = event.get("blockedPane")
    held = event.get("heldPane")
    current = str(event.get("currentSlotId") or _DEFAULT_SLOT_ID)
    names = [await asyncio.to_thread(chat_name, app, agent_key, slot_id)
             for slot_id in (str(event.get("targetSlotId") or current), current)]
    unread = [str(slot_id) for slot_id in event.get("heldSlotIds") or []]
    # One is named, first one the user can remove; the next stop names the next.
    key_held = next((slot_id for slot_id in unread if slot_id != _DEFAULT_SLOT_ID), unread[0] if unread else "")
    await manager.notify_failover_stuck(
        target=names[0], current=names[1], all_spent=bool(event.get("allSpent")),
        back_at=event.get("backAt") if isinstance(event.get("backAt"), str) else None,
        key_held=await asyncio.to_thread(chat_name, app, agent_key, key_held) if key_held else None,
        key_held_builtin=key_held == _DEFAULT_SLOT_ID, key_held_why=str(event.get("heldWhy") or ""),
        agent_key=agent_key,
        pane_ids=pane_ids,
        reason=str(event.get("reason") or "unknown"),
        minutes=max(0, int(event.get("stoppedForSec") or 0) // 60),
        expires_in=expires_in, final=bool(event.get("final")),
        blocked_pane=blocked if isinstance(blocked, dict) else None,
        held_pane=held if isinstance(held, dict) else None,
        held_follows=isinstance(held, dict) and _follows(agent_key, str(held.get("paneId") or "")),
        busy_panes=event.get("busyPanes") or [], own_panes=own, given_up_at=event.get("givenUpAt"),
        **where,
    )
    return manager.spent_notice_wait(agent_key, where["at"])


async def on_confirmation(event: dict[str, Any]) -> None:
    """A switch onto a CLI that cannot resume waits for the user to accept a new
    conversation: the bound direct chats of its panes are asked too, besides the
    window's dialog; the first answer wins. Once it stops waiting, the cards still
    open stop answering."""
    from . import app, change_gate
    from .channels import get_manager

    tx_id = str(event.get("transactionId") or "")
    if not tx_id:
        return
    if event.get("state") != "awaiting-confirmation":
        for request_id in _asked.pop(tx_id, []):
            await change_gate.settle(request_id, "completed")
        return
    manager = get_manager()
    if manager is None:
        return
    agent_key = str(event.get("agentKey") or "")
    to_label, _ = chat_name(app, agent_key, str(event.get("toSlotId") or _DEFAULT_SLOT_ID))

    async def confirm() -> None:
        await app.quota_failover.confirm(tx_id)

    async def cancel() -> None:
        await app.quota_failover.cancel_confirmation(tx_id)

    ids = await manager.ask_new_conversation(agent_key=agent_key, pane_ids=list(event.get("paneIds") or []),
                                             to_label=to_label, confirm=confirm, cancel=cancel)
    if ids:
        _asked[tx_id] = list(ids)


def install() -> None:
    global _remove, _remove_stuck, _remove_confirmation
    from .quota_failover import add_commit_listener, add_confirmation_listener, add_stuck_listener

    if _remove is None:
        _remove = add_commit_listener(on_commit)
    if _remove_stuck is None:
        _remove_stuck = add_stuck_listener(on_stuck)
    if _remove_confirmation is None:
        _remove_confirmation = add_confirmation_listener(on_confirmation)


def uninstall() -> None:
    global _remove, _remove_stuck, _remove_confirmation
    if _remove_confirmation is not None:
        _remove_confirmation()
        _remove_confirmation = None
    if _remove is not None:
        _remove()
        _remove = None
    if _remove_stuck is not None:
        _remove_stuck()
        _remove_stuck = None
