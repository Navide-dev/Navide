"""``local_accounts.status``: one read-only summary of the credentials Navide
keeps on this machine, for Settings › Local accounts.

It lists names and states only. Every row is rebuilt field by field from a
whitelist, so nothing a source adds later (a masked hint, a token fragment)
can ride along: no secret value, and no part of one, ever leaves this module.
Each section is read on its own, so one source that fails or is not running
marks only its own section unavailable.

Git accounts and plugin secrets live in the Electron main process; the window
reads those itself through its own IPC, also without values.

Response::

    {
      "cli": {"available": bool, "storage": {agentKey: "keychain" | "file"},
              "agents": [{"agent", "accounts": [{"id", "name", "kind", "email", "signed_in"}]}]},
      "bots": {"available": bool, "storage": "keychain" | "file",
               "items": [{"platform", "account", "name", "enabled", "state"}]},
      "webhooks": {"available": bool, "storage": "keychain" | "dpapi" | "file",
                   "triggers": int, "enabled": int},
    }

Main windows only, like the pages it summarises.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from . import osplat
from .credential_vault import DEFAULT_SLOT_ID
from .ipc import make_error, make_response
from .profiles_store import SUPPORTED_AGENT_KEYS

log = logging.getLogger(__name__)


def _is_macos() -> bool:
    # Where the Keychain backs the vault (credential_vault, webhook_keystore).
    return osplat.platform_id == "darwin"


# A run this long of token characters is not a name or an email anyone
# types; it is a credential a buggy or hostile source put in a name field
# (bot tokens, PATs, API keys, hex secrets all match). Emails split at "@"
# and ".", names at spaces, so real ones stay well under it.
_TOKEN_RUN = re.compile(r"[A-Za-z0-9_\-+/=:]{24,}")


def _str(value: Any) -> str:
    """A whitelisted text field: a string with no credential-shaped run in
    it, else empty."""
    if not isinstance(value, str) or _TOKEN_RUN.search(value):
        return ""
    return value[:200]


def _cli_section() -> dict[str, Any]:
    # The same identity view cli_profiles.list answers with.
    from . import app, ws_handlers

    doc = app.cli_profiles_store.list()
    identities = ws_handlers._profile_account_view()["identities"]
    agents = []
    for agent_key in SUPPORTED_AGENT_KEYS:
        rows = identities.get(agent_key) or {}
        names = {DEFAULT_SLOT_ID: _str(doc.get("defaultNames", {}).get(agent_key))}
        kinds = {DEFAULT_SLOT_ID: "login"}
        for p in doc.get("profiles", []):
            if p.get("agentKey") == agent_key:
                names[p["id"]] = _str(p.get("name"))
                kinds[p["id"]] = "api-key" if p.get("authKind") == "api-key" else "login"
        accounts = []
        for slot_id, name in names.items():
            ident = rows.get(slot_id) or {}
            signed_in = ident.get("signedIn") is True
            # The built-in Default row is always there; list it only when
            # something is signed in to it.
            if slot_id == DEFAULT_SLOT_ID and not signed_in:
                continue
            accounts.append({
                "id": _str(slot_id),
                "name": name,
                "kind": kinds[slot_id],
                "email": _str(ident.get("email")),
                "signed_in": signed_in,
            })
        if accounts:
            agents.append({"agent": agent_key, "accounts": accounts})
    # Navide's own slot copies: the Keychain for claude on macOS, owner-only
    # files everywhere else (credential_vault).
    storage = {a["agent"]: ("keychain" if _is_macos() and a["agent"] == "claude" else "file") for a in agents}
    return {"available": True, "storage": storage, "agents": agents}


def _bot_state(status: Any, enabled: bool) -> str:
    if not enabled:
        return "disabled"
    if not isinstance(status, dict):
        return "stopped"
    if status.get("connected") is True:
        return "connected"
    if status.get("lifecycle") == "blocked" or status.get("last_error"):
        return "error"
    return "stopped"


def _bots_section() -> dict[str, Any]:
    from .channels import get_manager

    manager = get_manager()
    if manager is None:
        return {"available": False}
    items = []
    for platform in manager.list().get("platforms", []):
        for bot in platform.get("accounts", []) or []:
            if not bot.get("configured"):
                continue
            enabled = bot.get("enabled") is True
            items.append({
                "platform": _str(platform.get("platform")),
                "account": _str(bot.get("account")),
                "name": _str(bot.get("name")),
                "enabled": enabled,
                "state": _bot_state(bot.get("status"), enabled),
            })
    return {"available": True, "storage": "keychain" if _is_macos() else "file", "items": items}


def _webhooks_section() -> dict[str, Any]:
    from . import webhook_keystore, webhook_service

    service = webhook_service.current()
    if service is None:
        return {"available": False}
    triggers = service.store.list()
    protection = webhook_keystore.protection()
    return {
        "available": True,
        "storage": protection if protection in ("keychain", "dpapi", "file") else "file",
        "triggers": len(triggers),
        "enabled": sum(1 for t in triggers if t.get("enabled") is True),
    }


def _safe(name: str, build: Any) -> dict[str, Any]:
    try:
        return build()
    except Exception as exc:  # noqa: BLE001 - one source failing must not hide the others
        # The type only: a failing source's message may carry what it read.
        log.warning("local_accounts: the %s section could not be read (%s)", name, type(exc).__name__)
        return {"available": False}


def build_status() -> dict[str, Any]:
    """Blocking reads (files, the Keychain's attributes); run in a thread."""
    return {
        "cli": _safe("cli", _cli_section),
        "bots": _safe("bots", _bots_section),
        "webhooks": _safe("webhooks", _webhooks_section),
    }


async def local_accounts_status(session: Any, msg_id: str, msg_type: str, payload: dict) -> None:
    from . import app

    if not app.is_main_window(session):
        await session.send_json(make_error(msg_id, msg_type, "FORBIDDEN", "only a Navide main window may do this"))
        return
    await session.send_json(make_response(msg_id, msg_type, await asyncio.to_thread(build_status)))


HANDLERS = {"local_accounts.status": local_accounts_status}
