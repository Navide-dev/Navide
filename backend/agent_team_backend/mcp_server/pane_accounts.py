"""Which account a pane actually runs on, for cli_get_status and cli_accounts_list.

Read-only: it reads what the backend already holds and changes nothing. Three
facts, all existing state:

  - the live terminal's metadata, which the spawn sets (and only the spawn):
    for claude the account whose folder the pane runs in (``profile_id``) and
    whether it is fixed there (``credential_source`` "account-dir");
  - the pane's bookkeeping pin (pane_account_history), the account it was
    filed under at spawn or by a failover re-bind;
  - the vendor's active account in the account store, which is whose
    credential every pane NOT in an account dir is running on right now.

Nothing here reads a credential, asks a window, or touches the vault.
"""

from __future__ import annotations

from typing import Any

#: The built-in Default row's id (cli_profiles' DEFAULT_SLOT_ID).
DEFAULT_ACCOUNT_ID = "__default__"


def _account_dir_profile(pane_id: str) -> tuple[str, bool]:
    """``(account, fixed)`` for ``pane_id``'s live terminal: the claude account
    whose folder it runs in (plan fb667e, scheme A: every claude pane runs in
    one, the real ~/.claude for the account that owns it — the spawn records
    it as ``profile_id``), and whether the pane is fixed there (an account
    switch does not reach it). ``("", False)`` for a pane on a vendor's live
    credential, or with no terminal."""
    from agent_team_backend import agent_messaging, app
    from agent_team_backend.ws_handlers import ACCOUNT_DIR_METADATA_KEY

    lookups = [(tid, getattr(getattr(owner, "terminals", None), "get", None))
               for tid, owner in list(app._PTY_OWNERS.items())]  # noqa: SLF001
    terms = [lookup(tid) if callable(lookup) else None for tid, lookup in lookups]
    # The pane's own terminal first: one it just replaced may not be closed yet.
    for term in sorted(terms, key=lambda t: getattr(t, "pane_id", None) != pane_id):
        if term is None or getattr(term, "closed", False):
            continue
        # A window reload gives the pane a new id; its terminal keeps the old one.
        term_pane = str(getattr(term, "pane_id", None) or "")
        if pane_id not in (term_pane, agent_messaging.resolve_alias(term_pane)):
            continue
        metadata = getattr(term, "metadata", {}) or {}
        in_dir = str(metadata.get(ACCOUNT_DIR_METADATA_KEY) or "")
        if getattr(term, "agent_key", "") == "claude" and not metadata.get("login_profile_id"):
            fixed = str(metadata.get("credential_source") or "") == "account-dir"
            return str(metadata.get("profile_id") or in_dir), fixed
        if str(metadata.get("credential_source") or "") == "account-dir" and not metadata.get("login_profile_id"):
            # A codex / kimi pane fixed to another account's own config home.
            return str(metadata.get("profile_id") or ""), True
        return in_dir, bool(in_dir)
    return "", False


def _live_profile(doc: dict[str, Any], agent_key: str) -> str:
    """The vendor's active account, read as cli_accounts_list's `active` reads it."""
    return str((doc.get("defaults") or {}).get(agent_key) or DEFAULT_ACCOUNT_ID)


def pane_account(pane_id: str, agent_key: str, doc: dict[str, Any]) -> dict[str, Any] | None:
    """{profile_id, runs_on, live_profile_id, pin, switch_pending} for one pane, or None for a
    vendor Navide keeps no accounts for. ``doc`` is cli_profiles_store.list()."""
    from agent_team_backend import app
    from agent_team_backend.profiles_store import SUPPORTED_AGENT_KEYS

    if agent_key not in SUPPORTED_AGENT_KEYS:
        return None
    live = _live_profile(doc, agent_key)
    account_dir, fixed = _account_dir_profile(pane_id)
    profile = account_dir or live
    return {
        "profile_id": profile,
        "runs_on": "account-dir" if fixed else "live",
        "live_profile_id": live,
        "pin": app.pane_account_history.current_profile(pane_id),
        # A switch swaps no credential under a claude pane: until its restart
        # lands, a following one still runs on the account it started on.
        "switch_pending": agent_key == "claude" and not fixed and profile != live,
    }


def pane_status_account(pane_id: str, agent_key: str) -> dict[str, Any] | None:
    """pane_account with the store read here. Blocking (the store is a
    file): call it off the loop."""
    from agent_team_backend import app
    from agent_team_backend.profiles_store import SUPPORTED_AGENT_KEYS

    if agent_key not in SUPPORTED_AGENT_KEYS:
        return None
    return pane_account(pane_id, agent_key, app.cli_profiles_store.list())


def pane_rows(doc: dict[str, Any], agent: str = "") -> list[dict[str, Any]]:
    """One row per local pane of a vendor with accounts, in cli_accounts_list's
    camelCase: {paneId, name, address, agentKey, profileId, runsOn, switchPending}. ``agent``
    narrows it to one vendor key."""
    from agent_team_backend import agent_messaging

    rows: list[dict[str, Any]] = []
    for entry in agent_messaging.list_panes():
        if agent and entry.agent_key != agent:
            continue
        account = pane_account(entry.pane_id, entry.agent_key, doc)
        if account is None:
            continue
        if not entry.realized:
            # Runs on nothing until the user opens it; which account that will be is not known here.
            account = {"profile_id": "", "runs_on": "not-open", "switch_pending": False}
        rows.append({
            "paneId": entry.pane_id,
            "name": entry.name,
            "address": entry.qualified_name,
            "agentKey": entry.agent_key,
            "profileId": account["profile_id"],
            "runsOn": account["runs_on"],
            "switchPending": account["switch_pending"],
        })
    return rows
