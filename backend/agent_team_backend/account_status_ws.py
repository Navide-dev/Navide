"""``cli_profiles.account_status``: what the Accounts page shows next to each
account besides its quota — whether a login still works (cli_login_check) and
this month's spend estimate of each API key account (spend_reminder).

Registered on import (app imports this module next to ws_handlers). Reads only
what Navide already holds: no credential is read and no vendor is asked.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from .ipc import make_response
from .ws_handlers import handler

if TYPE_CHECKING:
    from .app import Session

DEFAULT_SLOT_ID = "__default__"


def login_states(store: Any) -> dict[str, dict[str, str]]:
    """``{agent: {slot id: state}}`` for every sign-in account and each CLI's
    Default row. API key accounts are left out: they have no login."""
    from . import api_key_accounts, cli_login_check
    from .profiles_store import SUPPORTED_AGENT_KEYS

    doc = store.list()
    defaults = doc.get("defaults") or {}
    states: dict[str, dict[str, str]] = {}
    for agent in SUPPORTED_AGENT_KEYS:
        active = str(defaults.get(agent) or DEFAULT_SLOT_ID)
        states[agent] = {
            DEFAULT_SLOT_ID: cli_login_check.login_state(agent, DEFAULT_SLOT_ID, in_use=active == DEFAULT_SLOT_ID)
        }
    for profile in doc.get("profiles") or []:
        agent = str(profile.get("agentKey") or "")
        slot = str(profile.get("id") or "")
        if not agent or not slot or api_key_accounts.is_api_key(profile):
            continue
        active = str(defaults.get(agent) or DEFAULT_SLOT_ID)
        states.setdefault(agent, {})[slot] = cli_login_check.login_state(agent, slot, in_use=active == slot)
    return states


def account_status() -> dict[str, Any]:
    """The payload. Blocking (the account store and the cost ledger)."""
    from . import app, spend_reminder

    return {
        "loginStates": login_states(app.cli_profiles_store),
        "apiKeySpend": spend_reminder.estimates(app.cost_ledger, app.cli_profiles_store),
    }


@handler("cli_profiles.account_status")
async def cli_profiles_account_status(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    await session.send_json(make_response(msg_id, msg_type, await asyncio.to_thread(account_status)))
