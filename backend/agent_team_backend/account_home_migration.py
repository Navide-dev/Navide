"""Startup migration to one config home per codex / kimi account.

Before it, Navide kept a copy of every parked account's login in its slot and
swapped copies in and out of the CLI's live file (``~/.codex/auth.json``,
``~/.kimi-code/credentials/kimi-code.json``) on each switch, so only one
account could run at a time and a token the CLI refreshed in one place went
stale in the other. Afterwards every login account has one login, in its own
config home (``CredentialVault.account_home_path``), refreshed by the CLI:

1. The account active now gets its home first: the login in the real home
   (codex's ``auth.json``, kimi's login folder) moves into it — hardlinked
   or renamed, never copied — and the real entry becomes a link to it, so
   codex / kimi run outside Navide keep running on the active account (and
   follow every later switch, ``CredentialVault.point_real_login``).
2. Every other login account gets ``<slot>/account-home`` holding the login
   its slot held — read through the vault (``read_slot``, the OS secret
   store first), never from the slot file — or an empty home it signs in to
   later. An unharvested sign-in left in a login home is folded into the
   slot first.
3. Then the vault stops copying: slot reads and writes of a login account go
   to its home, a switch moves no credential (it repoints the real link), and
   panes run on the home of the account they are on.

API key accounts keep their key in the slot and get no home. The slot copies
are left where they are (nothing removes or rewrites them); once the home
exists no read reaches them.

Only the installed app's backend migrates: a dev, dev-web or other isolated
backend (``CredentialVault.account_homes_allowed``) shares the real profiles
folder and ``~/.codex`` / ``~/.kimi-code`` with it, so it neither migrates nor
honours a migration and keeps the old swap flow.

Idempotent: a home that exists is never written again, and the vault's
``.single-login`` marker ends the migration for good. On every later start
``relink_active`` puts the real link back if something replaced it. A failure is logged;
the next startup retries what is left. While an account with the live login
is an API key account the migration waits, because that key is not a login
any account could own.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from .credential_vault import (
    ACCOUNT_HOME_AGENTS,
    DEFAULT_SLOT_ID,
    CredentialVault,
    vault_to_thread,
)

log = logging.getLogger("agent_team_backend.account_home_migration")

ACTIVE = "active"          # the real home's login moved into its home; the real entry links to it
MIGRATED = "migrated"      # its slot's login now lives in its own home
NO_LOGIN = "no-login"      # nothing to move; it signs in to its home later
EXISTING = "existing"      # an earlier run already made its home
FAILED = "failed"


@dataclass
class AccountResult:
    agent_key: str
    slot_id: str
    action: str
    error: str = ""


def _login_slot_ids(store, agent_key: str) -> tuple[list[str], set[str]]:
    """``(login slot ids incl. the built-in Default, API key slot ids)``."""
    from .api_key_accounts import is_api_key

    doc = store.list()
    ids = [DEFAULT_SLOT_ID]
    keys: set[str] = set()
    for profile in doc["profiles"]:
        if profile.get("agentKey") != agent_key or not profile.get("id"):
            continue
        if is_api_key(profile):
            keys.add(str(profile["id"]))
        else:
            ids.append(str(profile["id"]))
    return ids, keys


def _migrate_slot(vault: CredentialVault, agent_key: str, slot_id: str) -> AccountResult:
    if vault.has_account_home(agent_key, slot_id):
        return AccountResult(agent_key, slot_id, EXISTING)
    if vault.login_pending(agent_key, slot_id):
        # A sign-in finished in a login home nobody harvested: it is newer
        # than the slot's copy (the vault keeps the slot when it is not).
        vault.harvest_login_home(agent_key, slot_id)
    secret = vault.read_slot(agent_key, slot_id).secret
    if secret is None:
        vault.make_account_home(agent_key, slot_id)
        return AccountResult(agent_key, slot_id, NO_LOGIN)
    vault.write_account_home(agent_key, slot_id, secret)
    return AccountResult(agent_key, slot_id, MIGRATED)


def migrate(vault: CredentialVault, store, agent_key: str) -> list[AccountResult]:
    """Blocking; call inside ``switch_lock(agent_key)``, off the event loop."""
    if agent_key not in ACCOUNT_HOME_AGENTS or not vault.account_homes_allowed():
        # A dev / isolated backend never migrates the installed app's accounts.
        return []
    if vault.account_home_single_login(agent_key):
        return []
    slot_ids, key_slots = _login_slot_ids(store, agent_key)
    active = (store.list().get("defaults") or {}).get(agent_key) or DEFAULT_SLOT_ID
    if active in key_slots:
        log.info("%s account homes wait: the active account is an API key account", agent_key)
        return []
    if active not in slot_ids:
        active = DEFAULT_SLOT_ID
    try:
        # First, and alone: the real login becomes the active account's, the
        # real entry its link. Nothing else moves unless this worked.
        vault.adopt_real_login(agent_key, active)
        vault.point_real_login(agent_key, active)
    except Exception as err:  # noqa: BLE001 — retried on the next start
        detail = str(err) if err.__class__.__name__ == "CredentialVaultError" else type(err).__name__
        log.warning("%s account home migration for %s failed: %s", agent_key, active, detail)
        return [AccountResult(agent_key, active, FAILED, detail)]
    results: list[AccountResult] = [AccountResult(agent_key, active, ACTIVE)]
    for slot_id in slot_ids:
        if slot_id == active:
            continue
        try:
            results.append(_migrate_slot(vault, agent_key, slot_id))
        except Exception as err:  # noqa: BLE001 — one account never stops the rest
            detail = str(err) if err.__class__.__name__ == "CredentialVaultError" else type(err).__name__
            log.warning("%s account home migration for %s failed: %s", agent_key, slot_id, detail)
            results.append(AccountResult(agent_key, slot_id, FAILED, detail))
    if all(r.action != FAILED for r in results):
        marker = vault.account_home_single_login_marker(agent_key)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.touch()
    return results


def relink_active(vault: CredentialVault, store, agent_key: str) -> None:
    """After the migration, on every start: a real login entry something
    else replaced (an older Navide's switch, a sign-out or sign-in outside
    Navide) is adopted by the active account and linked again. Blocking;
    call inside ``switch_lock(agent_key)``."""
    if not vault.account_home_single_login(agent_key):
        return
    from . import account_homes

    active = (store.list().get("defaults") or {}).get(agent_key) or DEFAULT_SLOT_ID
    account_homes.point_real_home(vault, store, agent_key, active, active)


async def run_at_startup(vault: CredentialVault, store) -> list[AccountResult]:
    """The app's startup hook. Never raises."""
    results: list[AccountResult] = []
    for agent_key in sorted(ACCOUNT_HOME_AGENTS):
        try:
            async with vault.switch_lock(agent_key):
                was_done = await vault_to_thread(vault.account_home_single_login, agent_key)
                done = await vault_to_thread(migrate, vault, store, agent_key)
                if was_done:
                    await vault_to_thread(relink_active, vault, store, agent_key)
        except Exception as err:  # noqa: BLE001
            log.error("%s account home migration failed (retried on next startup): %s",
                      agent_key, type(err).__name__)
            continue
        for result in done:
            log.info("%s account home migration: %s %s", agent_key, result.slot_id, result.action)
        results.extend(done)
    return results
