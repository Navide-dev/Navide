"""Startup migration to one login per claude account.

Before it, a claude account's login could exist in up to four places — the
Navide slot (``Navide CLI account claude-<id>``), the account's config dir,
the live ``~/.claude`` login of the active account, and a login home left by
an unfinished sign-in — and nothing kept them in step, so one copy after
another went stale. Afterwards each account has exactly one login, in
``vault.claude_config_dir(slot)``, refreshed by Claude Code itself:

1. The account active now becomes the owner of the real ``~/.claude`` (its
   login is already there), recorded in the profiles store. The built-in
   Default then gets a config dir of its own like every other account.
2. Per account, the newest usable copy becomes the account's one login. A
   copy only ever replaces an older one: logins are ordered by their hard
   sign-in limit (``refreshTokenExpiresAt``), then by when they were taken
   (``expiresAt``). A copy that cannot be ordered, or that names another
   account, is kept and reported, never written over.
3. Only once the one login reads back as written are the other copies
   removed — each backed up first to an owner-only file on this machine
   (``<profiles_root>/claude/.login-backups``: never inside a synced
   folder, excluded from Time Machine on macOS, deleted after 7 days by the
   purge every app start runs).
4. An account left without a usable login is told through the identity
   notice (window + chats, with a sign-in button).

Idempotent: a second run finds one login per account and nothing to move. A
failure is logged and announced; it never stops the app from starting, and
the next startup retries what is left.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from .credential_vault import (
    DEFAULT_SLOT_ID,
    CredentialVault,
    LiveCredentials,
    _parse_json_dict,
    _read_private_text,
    _write_private,
    claude_login_freshness,
    claude_login_usable,
    vault_to_thread,
)
from .osplat import secret_files

log = logging.getLogger("agent_team_backend.claude_login_migration")

BACKUP_DIRNAME = ".login-backups"
BACKUP_TTL_S = 7 * 24 * 3600
#: Written once a pass left nothing to do; later startups only purge backups.
DONE_MARKER = ".single-login-migrated"
FAILED_EVENT = "claude.login_migration_failed"

# What happened to one account (the report lists account name + action).
KEPT = "kept"              # its one login was already the newest usable copy
PROMOTED = "promoted"      # a newer copy became its one login
NEEDS_LOGIN = "needs-login"  # had a login, no usable copy left
NO_LOGIN = "no-login"      # never had a login anywhere: nothing to tell
UNDECIDED = "undecided"    # a copy could not be ordered or names another account; kept
FAILED = "failed"


@dataclass
class AccountResult:
    slot_id: str
    action: str
    owns_home: bool = False
    removed: list[str] = field(default_factory=list)  # copy names, never content
    kept: list[str] = field(default_factory=list)
    error: str = ""


def _now_ms() -> float:
    return time.time() * 1000.0


def _email(creds: LiveCredentials) -> str | None:
    account = creds.account if isinstance(creds.account, dict) else None
    email = account.get("emailAddress") if account else None
    return email.casefold() if isinstance(email, str) and email else None


def _state(creds: LiveCredentials, now_ms: float) -> str:
    """``absent`` / ``dead`` (wiped, or past its hard limit) / ``usable`` /
    ``unknown`` (a token whose age cannot be read). Usability is
    ``claude_login_usable``'s answer."""
    if creds.secret is None:
        return "absent"
    if not claude_login_usable(creds.secret, now_ms=now_ms):
        return "dead"
    return "usable" if claude_login_freshness(creds.secret) is not None else "unknown"


# ---- backups (owner-only, this machine only, 7 days) ----

def backup_dir(vault: CredentialVault) -> Path:
    return vault.slot_dir("claude", BACKUP_DIRNAME)


#: Folders a sync client uploads, relative to the home. A backup must never
#: sit inside one, through a symlink or otherwise.
_SYNCED_ROOTS = (
    ("Library", "Mobile Documents"),  # iCloud Drive
    ("Library", "CloudStorage"),      # Dropbox / OneDrive / Google Drive (File Provider)
    ("Dropbox",),
    ("OneDrive",),
    ("Google Drive",),
    ("iCloud Drive",),
)


class BackupNotLocal(RuntimeError):
    """The backup folder could not be proven to stay on this machine."""


def _tmutil(args: list[str]) -> tuple[int, str]:
    """Run ``tmutil`` (macOS); tests replace this."""
    done = subprocess.run(
        ["tmutil", *args], capture_output=True, text=True, timeout=30, check=False,
    )
    return done.returncode, done.stdout or ""


def _ensure_local_only(vault: CredentialVault, directory: Path) -> None:
    """Prove the backup folder stays on this machine, or raise: not inside a
    synced folder (its real path, so a symlink cannot hide one), and on
    macOS excluded from Time Machine — checked every time, added when
    missing, and checked again."""
    real = Path(os.path.realpath(directory))
    home = Path(os.path.realpath(vault._real_home))
    for parts in _SYNCED_ROOTS:
        synced = home.joinpath(*parts)
        if real == synced or synced in real.parents:
            raise BackupNotLocal(f"the login backups would sit in a synced folder ({'/'.join(parts)})")
    if not vault._is_macos:
        return

    def excluded() -> bool:
        rc, out = _tmutil(["isexcluded", os.fspath(real)])
        return rc == 0 and "[Excluded]" in out

    try:
        if excluded():
            return
        _tmutil(["addexclusion", os.fspath(real)])
        if excluded():
            return
    except Exception as err:  # noqa: BLE001
        raise BackupNotLocal(f"tmutil failed: {type(err).__name__}") from None
    raise BackupNotLocal("the login backups could not be excluded from Time Machine")


def _backup(vault: CredentialVault, slot_id: str, source: str, creds: LiveCredentials) -> None:
    """Save one copy before it is removed. Raises when it cannot be saved, or
    when the folder cannot be proven local: nothing is removed without its
    backup. The file name starts with its time (ns), so the purge never has
    to open a backup to age it."""
    directory = backup_dir(vault)
    secret_files.make_private_dir(directory)
    _ensure_local_only(vault, directory)
    name = f"{time.time_ns()}-{slot_id}-{source}.json"
    _write_private(directory / name, json.dumps({
        "slot": slot_id,
        "source": source,
        "secret": creds.secret,
        "account": creds.account,
    }))


def _saved_at(path: Path) -> float | None:
    stamp = path.name.split("-", 1)[0]
    if stamp.isdigit():
        return int(stamp) / 1e9
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def purge_backups(vault: CredentialVault, *, now: float | None = None) -> int:
    """Delete backups 7 days old or older; run at every app start. Safe to
    repeat and to race: a missing folder or a file already gone is no error.
    Never opens a backup. Returns how many went."""
    directory = backup_dir(vault)
    now = time.time() if now is None else now
    try:
        entries = list(directory.iterdir())
    except OSError:
        return 0
    removed = 0
    for path in entries:
        if path.is_symlink() or not path.is_file():
            continue
        saved = _saved_at(path)
        if saved is None or now - saved < BACKUP_TTL_S:
            continue
        try:
            path.unlink()
            removed += 1
        except FileNotFoundError:
            pass
        except OSError as err:
            log.warning("cannot remove an expired login backup: %s", type(err).__name__)
    return removed


# ---- the migration ----

def _claude_slot_ids(vault: CredentialVault, doc: dict) -> list[str]:
    ids = [DEFAULT_SLOT_ID]
    for profile in doc.get("profiles") or []:
        pid = str(profile.get("id") or "")
        if profile.get("agentKey") != "claude" or not pid or pid in ids:
            continue
        if vault.is_api_key_slot("claude", pid):
            continue  # an API key account holds no login
        ids.append(pid)
    return ids


def _record_owner(vault: CredentialVault, store, doc: dict, slot_ids: list[str]) -> None:
    """Step 1, once: the active account owns ``~/.claude`` (its login is
    there already); then switch the vault to one login per account."""
    if not (doc.get("homeOwners") or {}).get("claude"):
        active = (doc.get("defaults") or {}).get("claude") or DEFAULT_SLOT_ID
        if active not in slot_ids:
            active = DEFAULT_SLOT_ID
        store.set_home_owner("claude", active)
    marker = vault.claude_single_login_marker()
    if not marker.exists():
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.touch()


def _consolidate(vault: CredentialVault, slot_id: str, now_ms: float) -> AccountResult:
    owns = vault.claude_owns_home(slot_id)
    result = AccountResult(slot_id=slot_id, action=KEPT, owns_home=owns)
    current = vault.read_claude_login(slot_id, strict=True)
    others: dict[str, LiveCredentials] = {
        "slot": vault.read_claude_slot_copy(slot_id, strict=True),
        "login-home": vault.read_claude_login_home(slot_id, strict=True),
    }
    if owns and slot_id != DEFAULT_SLOT_ID:
        # The account ran on its own config dir before it owned ~/.claude.
        others["old-config-dir"] = vault.read_claude_dir_copy(slot_id, strict=True)
    others = {k: v for k, v in others.items() if v.secret is not None}

    cur_state = _state(current, now_ms)
    who = _email(current)
    if who is None:
        # Nothing names the account in its own dir yet: the slot's record does.
        who = next((e for e in (_email(c) for c in others.values()) if e), None)

    def _same_account(creds: LiveCredentials) -> bool:
        email = _email(creds)
        return who is None or email is None or email == who

    winner = current if cur_state == "usable" else None
    candidates = [
        (name, creds) for name, creds in others.items()
        if _state(creds, now_ms) == "usable" and _same_account(creds)
    ]
    candidates.sort(key=lambda item: claude_login_freshness(item[1].secret), reverse=True)
    best_name, best = candidates[0] if candidates else (None, None)

    if best is not None and best.secret != current.secret:
        newer = winner is None or (
            claude_login_freshness(best.secret) > claude_login_freshness(current.secret)
        )
        if newer and cur_state == "unknown":
            # The current login's age cannot be read: no proof the copy is newer.
            newer = False
            result.action = UNDECIDED
        if newer:
            if current.secret is not None:
                _backup(vault, slot_id, "current", current)
            account = best.account if best.account is not None else current.account
            vault.write_claude_login(slot_id, LiveCredentials(secret=best.secret, account=account))
            check = vault.read_claude_login(slot_id, strict=True)
            if check.secret != best.secret:
                raise RuntimeError(f"the {best_name} copy did not read back from the config dir")
            current, cur_state, winner = check, "usable", check
            result.action = PROMOTED

    # Clean up only behind a verified one login, or when every copy is dead.
    for name, creds in others.items():
        state = _state(creds, now_ms)
        removable = False
        if creds.secret == current.secret:
            removable = True
        elif not _same_account(creds) or state == "unknown":
            removable = False
        elif state == "dead":
            removable = True
        elif winner is not None and state == "usable":
            removable = claude_login_freshness(creds.secret) <= claude_login_freshness(winner.secret)
        if not removable:
            result.kept.append(name)
            continue
        _backup(vault, slot_id, name, creds)
        if name == "slot":
            vault.remove_claude_slot_copy(slot_id)
        elif name == "login-home":
            vault.remove_claude_login_home(slot_id)
        else:
            vault.remove_claude_dir_copy(slot_id)
        result.removed.append(name)

    if result.action == PROMOTED:
        return result
    if winner is None:
        undecided = cur_state == "unknown" or bool(result.kept)
        had_login = current.secret is not None or bool(others)
        result.action = UNDECIDED if undecided else (NEEDS_LOGIN if had_login else NO_LOGIN)
    else:
        result.action = UNDECIDED if result.kept else KEPT
    return result


def migrate(vault: CredentialVault, store, *, now_ms: float | None = None) -> list[AccountResult]:
    """Blocking; call inside ``switch_lock("claude")``, off the event loop."""
    done = vault.slot_dir("claude", DONE_MARKER)
    if done.exists():
        return []
    now_ms = _now_ms() if now_ms is None else now_ms
    doc = store.list()
    slot_ids = _claude_slot_ids(vault, doc)
    _record_owner(vault, store, doc, slot_ids)
    results: list[AccountResult] = []
    for slot_id in slot_ids:
        try:
            results.append(_consolidate(vault, slot_id, now_ms))
        except Exception as err:  # noqa: BLE001 — one account never stops the rest
            # The message only: a vault error never quotes a secret, and
            # anything else is cut to its type.
            detail = str(err) if err.__class__.__name__ == "CredentialVaultError" else type(err).__name__
            log.warning("claude login migration for %s failed: %s", slot_id, detail)
            results.append(AccountResult(slot_id=slot_id, action=FAILED, error=detail))
    if all(r.action in (KEPT, PROMOTED, NEEDS_LOGIN, NO_LOGIN) for r in results):
        try:
            done.parent.mkdir(parents=True, exist_ok=True)
            done.touch()
        except OSError as err:
            log.warning("cannot write the claude login migration marker: %s", err)
    return results


def release_claude_home(vault: CredentialVault, store, slot_id: str) -> bool:
    """Before ``slot_id`` is deleted: if it owns ``~/.claude``, give the real
    home to the built-in Default so its login never belongs to no account.
    Default's own login (its config dir) moves into ``~/.claude``; with none,
    ``~/.claude`` is signed out and Default needs a sign-in. The leaving
    account's login is backed up first. Raises on any failure — the caller
    must then not delete the account. Returns True when ownership moved.
    Blocking; call inside ``switch_lock("claude")``.

    A crash before the owner is recorded leaves the account undeleted and a
    retry writes the same login again; Default's old dir copy is removed only
    after the owner is recorded (a crash in between leaves an unused copy).
    """
    if slot_id == DEFAULT_SLOT_ID or not vault.claude_owns_home(slot_id):
        return False
    default_dir = vault.account_dir_path(DEFAULT_SLOT_ID)  # gone once Default owns ~/.claude
    leaving = vault.read_live("claude", strict=True)
    default = vault.read_claude_dir_copy(DEFAULT_SLOT_ID, strict=True)
    if leaving.secret is not None and leaving.secret != default.secret:
        _backup(vault, slot_id, "home-on-delete", leaving)
    if default.secret is not None:
        vault.write_live("claude", default)
        if vault.read_live("claude", strict=True).secret != default.secret:
            raise RuntimeError("Default's login did not read back from ~/.claude")
    else:
        vault.clear_live("claude")
    store.set_home_owner("claude", DEFAULT_SLOT_ID)
    if default.secret is not None:
        vault.remove_claude_dir_login_at(default_dir)
    return True


def _label(store, slot_id: str) -> str:
    if slot_id == DEFAULT_SLOT_ID:
        return "Default"
    try:
        profile = store.get(slot_id)
    except Exception:  # noqa: BLE001
        profile = None
    return str(profile.get("name") or slot_id) if profile else slot_id


async def _tell(store, results: list[AccountResult]) -> None:
    from . import identity_notice

    for result in results:
        if result.action != NEEDS_LOGIN:
            continue
        try:
            await identity_notice.report(
                "cli", f"claude:{result.slot_id}", identity_notice.NEEDS_LOGIN,
                _label(store, result.slot_id),
            )
        except Exception as err:  # noqa: BLE001
            log.warning("claude login migration: the sign-in notice failed: %s", err)


async def _announce_failure(failed: list[str]) -> None:
    try:
        from . import app
        from .ipc import make_event

        await app.broadcast_main_windows(make_event(FAILED_EVENT, {"accounts": failed}))
    except Exception as err:  # noqa: BLE001
        log.warning("claude login migration: the failure event failed: %s", err)


async def run_at_startup(vault: CredentialVault, store) -> list[AccountResult]:
    """The app's startup hook. Never raises."""
    try:
        await asyncio.to_thread(purge_backups, vault)
    except Exception as err:  # noqa: BLE001
        log.warning("purging old claude login backups failed: %s", type(err).__name__)
    try:
        async with vault.switch_lock("claude"):
            results = await vault_to_thread(migrate, vault, store)
    except Exception as err:  # noqa: BLE001
        log.error("claude login migration failed (retried on next startup): %s", type(err).__name__)
        await _announce_failure([])
        return []
    for result in results:
        log.info(
            "claude login migration: %s %s (removed %s, kept %s)",
            result.slot_id, result.action, ",".join(result.removed) or "-",
            ",".join(result.kept) or "-",
        )
    failed = [r.slot_id for r in results if r.action == FAILED]
    if failed:
        await _announce_failure(failed)
    await _tell(store, results)
    return results
