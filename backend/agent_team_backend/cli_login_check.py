"""Whether a CLI account's login still works, for accounts other than claude.

Two parts. The usage poll reads only the account each CLI runs on now; when
that read is refused, usage_service tells the user (identity_notice). This
module covers the accounts that are not in use ("parked"), which nothing else
looks at, and answers ``cli_accounts_list``'s ``loginState``.

Parked accounts are checked locally and never over the network: a parked
credential is not sent anywhere.

- cursor: the session token Navide keeps for the account carries its own end
  time. A token past it with no renewal token left (or a renewal token past
  its own end) cannot sign in again: told once, like any other lapse.
- codex: what it keeps renews itself on the CLI's next run, and only the
  vendor can say whether that will still work — so a parked codex account
  reads "unknown" (or "signed-out" when it holds nothing).

Only states leave this module, never a credential or any part of one. Runs in
the packaged app only, like claude_login_expiry (``NAVIDE_LOGIN_EXPIRY=1``
opts a dev backend in), so a dev or test backend never reads real logins.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any

log = logging.getLogger(__name__)

OK = "ok"
EXPIRED = "expired"
SIGNED_OUT = "signed-out"
UNKNOWN = "unknown"
LOGIN_STATES = (OK, EXPIRED, SIGNED_OUT, UNKNOWN)

#: The CLIs whose parked accounts are looked at here.
PARKED_AGENTS = ("cursor", "codex")
#: A parked account's login ends in days, not minutes.
CHECK_EVERY_S = 30 * 60.0
DEFAULT_SLOT_ID = "__default__"

_last_check: float | None = None
#: ``(agent, slot id) -> state`` of the parked accounts at the last look.
_states: dict[tuple[str, str], str] = {}


def notice_subject(agent: str, slot_id: str) -> str:
    """Its own notice, apart from the one the usage poll raises for the account
    in use, so a parked look never clears what a refused read told."""
    return f"{agent}:{slot_id}:parked"


def cli_name(agent: str) -> str:
    """The CLI's product name without the maker ("Codex CLI (OpenAI)" -> "Codex CLI")."""
    from .cli_vendors.registry import VENDORS

    spec = VENDORS.get(agent)
    label = str(getattr(spec, "label", "") or agent)
    return re.sub(r"\s*\([^)]*\)\s*$", "", label) or agent


def account_label(agent: str, slot_id: str) -> str:
    """The name the user knows the account by: its own name, the name given to
    a CLI's Default row, or "Default"."""
    from . import app

    store = getattr(app, "cli_profiles_store", None)
    if store is None:
        return slot_id
    if slot_id == DEFAULT_SLOT_ID:
        try:
            names = store.list().get("defaultNames") or {}
        except Exception:  # noqa: BLE001
            names = {}
        return str(names.get(agent) or "Default")
    profile = store.get(slot_id)
    return str((profile or {}).get("name") or slot_id)


def cursor_slot_state(secret: str | None, now: float | None = None) -> str:
    """A parked cursor slot's state from the end times in its own tokens."""
    from .cli_vendors.base import keychain_payload_items
    from .cli_vendors.cursor import (
        CURSOR_KEYCHAIN_ACCOUNT, CURSOR_KEYCHAIN_SERVICE, CURSOR_REFRESH_KEYCHAIN_SERVICE, _cursor_jwt_claims,
    )

    items = keychain_payload_items(secret)
    access = items.get(f"{CURSOR_KEYCHAIN_SERVICE}|{CURSOR_KEYCHAIN_ACCOUNT}")
    refresh = items.get(f"{CURSOR_REFRESH_KEYCHAIN_SERVICE}|{CURSOR_KEYCHAIN_ACCOUNT}")
    if not access:
        return SIGNED_OUT
    now = time.time() if now is None else now

    def ends(token: str) -> float | None:
        claims = _cursor_jwt_claims(token) or {}
        exp = claims.get("exp")
        return float(exp) if isinstance(exp, (int, float)) and not isinstance(exp, bool) else None

    access_end = ends(access)
    if access_end is None:
        return UNKNOWN
    if now < access_end:
        return OK
    if not refresh:
        return EXPIRED
    refresh_end = ends(refresh)
    if refresh_end is not None and now >= refresh_end:
        return EXPIRED
    # A renewal token whose end cannot be read: the CLI may still renew it.
    return UNKNOWN


def parked_state(vault: Any, agent: str, slot_id: str) -> str:
    """A parked account's state, read from its own slot. Blocking."""
    try:
        secret = vault.read_slot(agent, slot_id).secret
    except Exception as err:  # noqa: BLE001 — unreadable tells nothing either way
        log.info("login check: %s slot %s unreadable: %s", agent, slot_id, type(err).__name__)
        return UNKNOWN
    if secret is None:
        return SIGNED_OUT
    if agent == "cursor":
        return cursor_slot_state(secret)
    return UNKNOWN


def _parked_accounts(store: Any) -> list[tuple[str, str, bool]]:
    """``(agent, slot id, in use)`` for every login account of PARKED_AGENTS."""
    from . import api_key_accounts

    doc = store.list()
    defaults = doc.get("defaults") or {}
    found: list[tuple[str, str, bool]] = []
    for agent in PARKED_AGENTS:
        active = str(defaults.get(agent) or DEFAULT_SLOT_ID)
        slots = [DEFAULT_SLOT_ID] + [
            str(p["id"]) for p in doc.get("profiles") or []
            if p.get("agentKey") == agent and p.get("id") and not api_key_accounts.is_api_key(p)
        ]
        found.extend((agent, slot, slot == active) for slot in slots)
    return found


def _look(vault: Any, store: Any) -> dict[tuple[str, str], str | None]:
    """``{(agent, slot): state}``; None for the account in use (not looked at). Blocking."""
    return {
        (agent, slot): None if in_use else parked_state(vault, agent, slot)
        for agent, slot, in_use in _parked_accounts(store)
    }


async def check(*, force: bool = False) -> None:
    """Look at every parked account; at most every CHECK_EVERY_S unless
    ``force``. Tells a parked login that can no longer sign in, once; clears it
    once it can again (or the account is in use, where the usage poll tells).
    Never raises."""
    global _last_check
    from . import claude_login_expiry

    if not claude_login_expiry.enabled() and not force:
        return
    mono = time.monotonic()
    if not force and _last_check is not None and mono - _last_check < CHECK_EVERY_S:
        return
    _last_check = mono
    from . import app, identity_notice

    try:
        looked = await asyncio.to_thread(_look, app.credential_vault, app.cli_profiles_store)
    except Exception as err:  # noqa: BLE001
        log.warning("login check: the accounts could not be read: %s", type(err).__name__)
        return
    _states.clear()
    for (agent, slot), state in looked.items():
        subject = notice_subject(agent, slot)
        try:
            if state is None or state in (OK, SIGNED_OUT):
                await identity_notice.report("cli", subject, identity_notice.OK)
            if state is None:
                continue
            _states[(agent, slot)] = state
            if state == EXPIRED:
                await identity_notice.report("cli", subject, identity_notice.NEEDS_LOGIN,
                                             account_label(agent, slot), cli=cli_name(agent))
        except Exception as err:  # noqa: BLE001
            log.warning("login check: the notice for %s %s failed: %s", agent, slot, err)


def recheck() -> None:
    """A sign-in just landed: look again now. Never raises."""
    global _last_check
    _last_check = None
    try:
        task = asyncio.get_running_loop().create_task(check())
    except RuntimeError:
        return
    _RECHECKS.add(task)
    task.add_done_callback(_RECHECKS.discard)


_RECHECKS: set[asyncio.Task] = set()


def login_state(agent: str, slot_id: str, *, in_use: bool, api_key: bool = False) -> str:
    """ok / expired / signed-out / unknown for one account, from what Navide
    already holds: open sign-in notices, the last parked look and the usage
    poll's last reading. Reads no credential."""
    from . import identity_notice
    from .usage_service import service

    if api_key:
        return UNKNOWN
    for key in (f"cli:{agent}:{slot_id}", f"cli:{notice_subject(agent, slot_id)}"):
        if identity_notice.open_lapse(key) in (identity_notice.NEEDS_LOGIN, identity_notice.EXPIRED):
            return EXPIRED
    if not in_use and (agent, slot_id) in _states:
        return _states[(agent, slot_id)]
    snap = service.account_snapshots.get(agent, {}).get(slot_id)
    if snap is None and in_use and agent != "claude":
        snap = service.snapshots.get(agent)
    status = (snap or {}).get("status")
    if status == "expired":
        return EXPIRED
    if status == "no-credentials":
        return SIGNED_OUT
    if status == "ok" and not (snap or {}).get("stale"):
        return OK
    return UNKNOWN


def _reset_for_tests() -> None:
    global _last_check
    _last_check = None
    _states.clear()
