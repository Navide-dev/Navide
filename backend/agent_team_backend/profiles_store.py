"""CLI account profile registry.

Each supported CLI agent (claude/codex/kimi/grok) can register multiple named
account profiles. Every agent runs against the user's real home (sessions and
settings are shared); a profile is only a credential slot under
``~/.navide/cli-profiles/<agentKey>/<profileId>`` — switching the active
account swaps credentials between that slot and the real home (see
``credential_vault``). Spawns get no per-profile env isolation.

Path strings must be stable byte-for-byte across calls: the legacy-home
migration derives Keychain service names from the literal path string
(sha256 prefix), so the same profile must always produce the identical
absolute, NFC-normalised, no-trailing-slash path.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from .applog import app_data_dir
from .db import DB_FILENAME, Database

log = logging.getLogger("agent_team_backend.cli_profiles")

PROFILES_FILE = "cli-profiles.json"
_KV_KEY = "cli_profiles"
PROFILES_SCHEMA_VERSION = 1
# The built-in Default account's slot id (credential_vault.DEFAULT_SLOT_ID).
DEFAULT_SLOT_ID = "__default__"
# antigravity is excluded on purpose: its OAuth token lives in a fixed-name
# macOS Keychain entry, so config-home isolation cannot separate accounts.
def _supported_agent_keys() -> tuple[str, ...]:
    """Multi-account support = the vendor declares a credential slot layout.
    Derived from the registry so a vendor's spec is the single source."""
    from .cli_vendors.registry import VENDORS

    # Preserve the pre-registry ordering (claude, codex, kimi, grok) — the
    # tuple's order has always been what ships to the frontend, and the
    # registry itself is alphabetical for contributors.
    order = {"claude": 0, "codex": 1, "kimi": 2, "grok": 3}
    keys = [k for k, spec in VENDORS.items() if spec.slot_file is not None]
    return tuple(sorted(keys, key=lambda k: (order.get(k, len(order)), k)))


SUPPORTED_AGENT_KEYS = _supported_agent_keys()


def _key_only_agent_keys() -> tuple[str, ...]:
    """CLIs with no sign-in accounts that still take API key accounts (the
    vendor declares ``api_key`` but no credential slot layout)."""
    from .cli_vendors.registry import VENDORS

    return tuple(sorted(
        k for k, spec in VENDORS.items() if spec.slot_file is None and spec.api_key is not None
    ))


KEY_ONLY_AGENT_KEYS = _key_only_agent_keys()
# CLIs where the user is asked once about a key an earlier version has for new
# panes; it goes on being used meanwhile. Not codex: its key did nothing there
# and is used from the update on, as the user decided (2026-12-29).
ASK_PANE_DEFAULT_KEYS = ("claude",)


def declared_scopes(agent_key: str) -> tuple[str, ...]:
    """Provider scopes a profile of ``agent_key`` may bind to — the vendor's
    ``account_switch.scopes``; () for a whole-file vendor."""
    from .cli_vendors.registry import vendor

    spec = vendor(agent_key)
    switch = spec.account_switch if spec is not None else None
    return switch.scopes if switch is not None else ()


def profile_scope(profile: dict[str, Any] | None, agent_key: str | None = None) -> str | None:
    """The provider scope a profile's credentials belong to, as the vault
    wants it: the profile's stored ``scope``; for a vendor declaring exactly
    one scope the profile may predate the field and still means that one;
    None for whole-file vendors. A profile of a multi-scope vendor with no
    stored scope stays None — the vault then refuses to guess, which is the
    intended fail-closed answer for an unattributable credential."""
    key = agent_key or (str(profile.get("agentKey")) if profile else "")
    scopes = declared_scopes(key) if key else ()
    if not scopes:
        return None
    stored = profile.get("scope") if profile else None
    if isinstance(stored, str) and stored in scopes:
        return stored
    return scopes[0] if len(scopes) == 1 else None
# Env vars that override Claude Code's OAuth login when they leak in from the
# parent environment — they must never reach a spawn while a managed claude
# account (a non-null default profile) is active.
CLAUDE_ENV_OVERRIDES = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def canonical_path_str(path: Path | str) -> str:
    """Absolute, NFC-normalised path string without a trailing slash."""
    return unicodedata.normalize("NFC", os.path.normpath(os.path.abspath(str(path))))


def default_profiles_root() -> Path:
    """Root that holds every persisted profile home, one subdir per agent key."""
    return Path.home() / ".navide" / "cli-profiles"


# Persistent per-profile config-home subdir inside a slot dir. Legacy: a
# managed account's regular panes used to run with their CLI config home
# relocated here. Spawns no longer use these homes, but an existing one can
# still host panes spawned before the unification and holds old session
# files, so the log readers, attribution and resume preflight keep
# enumerating it (and the startup promotion reads its credentials once —
# see credential_vault.promote_profile_home_secrets).
PROFILE_HOME_DIRNAME = "home"

# Dropped into a deleted slot's ``.deleted-*`` archive when removing it failed
# (a locked or unwritable file), so a later sweep finishes the job. Archives
# without it predate the purge and are left for the user to decide on.
PURGE_PENDING_MARKER = ".navide-purge-pending"


def profile_config_homes(agent_key: str, root: Path | None = None) -> list[Path]:
    """Existing persistent config homes for every profile of ``agent_key``.

    Each is ``<profiles_root>/<agentKey>/<profileId>/home`` — the directory a
    managed pane runs its CLI config home in. Scan-based (mirrors codex's
    ``~/.codex-panes/*`` enumeration) so it is stateless across restarts and
    needs no spawn-time registration: the process-global readers and resume
    preflight can see every home without any per-pane context. Returns [] when
    the agent has no profile homes yet.
    """
    base = (root or default_profiles_root()) / agent_key
    if not base.is_dir():
        return []
    homes: list[Path] = []
    try:
        for slot in sorted(base.iterdir()):
            home = slot / PROFILE_HOME_DIRNAME
            if home.is_dir():
                homes.append(home)
    except OSError:
        pass
    return homes


_AUTO_NAME_RE = re.compile(r"^Account (\d+)$")


def _next_auto_name(
    profiles: list[dict[str, Any]], agent_key: str, exclude_id: str | None = None
) -> str:
    """The name the Accounts pane would mint for a new profile of
    ``agent_key``: max existing "Account N" + 1, "Account 1" being the
    built-in Default (mirrors CliAccountsPane.vue's generator). Deletions
    leave gaps, so counting rows could mint a duplicate label."""
    numbers = [
        int(m.group(1))
        for p in profiles
        if p.get("agentKey") == agent_key and p.get("id") != exclude_id
        for m in [_AUTO_NAME_RE.match(str(p.get("name") or ""))]
        if m is not None
    ]
    return f"Account {max(numbers) + 1 if numbers else 2}"


def _empty_doc() -> dict[str, Any]:
    return {
        "schemaVersion": PROFILES_SCHEMA_VERSION,
        "profiles": [],
        # None = built-in default (the user's real home; no env injection).
        "defaults": {key: None for key in SUPPORTED_AGENT_KEYS},
        # User alias for each agent's built-in Default slot; absent = unnamed.
        "defaultNames": {},
        # The account new panes start on, when it differs from the account the
        # live credential belongs to (``defaults``): a claude account that runs
        # on its own config dir is chosen here without swapping anything.
        # Absent = new panes follow ``defaults``.
        "paneDefaults": {},
        # The pane default automatic switching chose, not the user. It counts
        # only while it still is the pane default.
        "autoPaneDefaults": {},
        # The pane default the user chose in a version that keeps this, or
        # answered for since. See ``_unanswered_pane_default``.
        "confirmedPaneDefaults": {},
        # The order the user ranked each agent's accounts in, slot ids with
        # the built-in Default as "__default__". Automatic switching tries
        # accounts in this order; absent = the quota-based ranking.
        "slotOrder": {},
        # The slot whose login lives in the agent's real home (claude:
        # ``~/.claude``); every other account signs in inside its own config
        # dir. Absent = the built-in Default, the layout before one login per
        # account. Set once by ``claude_login_migration``.
        "homeOwners": {},
    }


MAX_NAME_LENGTH = 64


def _clean_name(name: str) -> str:
    """A user-given alias as stored: NFC, control (Cc) and format (Cf)
    characters dropped, surrounding whitespace trimmed. An alias longer than
    ``MAX_NAME_LENGTH`` is rejected rather than truncated, so what is saved is
    always what the user typed."""
    kept = "".join(
        ch for ch in unicodedata.normalize("NFC", name)
        if unicodedata.category(ch) not in ("Cc", "Cf")
    ).strip()
    if len(kept) > MAX_NAME_LENGTH:
        raise ValueError(f"account name is longer than {MAX_NAME_LENGTH} characters")
    return kept


class HomeOwnerError(ValueError):
    """The account's login lives in the real home: move the ownership
    (``claude_login_migration.release_claude_home``) before deleting it."""


class CliProfilesStore:
    """SQLite-backed registry of CLI account profiles (kv document, lazy dirs)."""

    def __init__(
        self,
        path: Path | None = None,
        profiles_root: Path | None = None,
        db: Database | None = None,
    ) -> None:
        self._path = path or (app_data_dir() / PROFILES_FILE)
        self._db = db or Database(self._path.parent / DB_FILENAME)
        self._profiles_root = Path(
            canonical_path_str(profiles_root or default_profiles_root())
        )
        self._lock = threading.Lock()

    @property
    def path(self) -> Path:
        return self._db.path

    @property
    def profiles_root(self) -> Path:
        return self._profiles_root

    # ---- persistence ----

    @staticmethod
    def _normalize_doc(data: Any) -> dict[str, Any] | None:
        if not isinstance(data, dict):
            return None
        doc = _empty_doc()
        profiles = data.get("profiles")
        if isinstance(profiles, list):
            doc["profiles"] = [p for p in profiles if isinstance(p, dict)]
        defaults = data.get("defaults")
        if isinstance(defaults, dict):
            for key in SUPPORTED_AGENT_KEYS:
                value = defaults.get(key)
                doc["defaults"][key] = str(value) if value else None
        default_names = data.get("defaultNames")
        if isinstance(default_names, dict):
            for key in SUPPORTED_AGENT_KEYS:
                value = default_names.get(key)
                if isinstance(value, str) and value.strip():
                    doc["defaultNames"][key] = value
        pane_defaults = data.get("paneDefaults")
        if isinstance(pane_defaults, dict):
            for key in SUPPORTED_AGENT_KEYS + KEY_ONLY_AGENT_KEYS:
                value = pane_defaults.get(key)
                if isinstance(value, str) and value:
                    doc["paneDefaults"][key] = value
        auto_defaults = data.get("autoPaneDefaults")
        if isinstance(auto_defaults, dict):
            doc["autoPaneDefaults"] = {k: v for k, v in auto_defaults.items() if v and doc["paneDefaults"].get(k) == v}
        confirmed = data.get("confirmedPaneDefaults")
        if isinstance(confirmed, dict):
            doc["confirmedPaneDefaults"] = {k: v for k, v in confirmed.items() if v and doc["paneDefaults"].get(k) == v}
        slot_order = data.get("slotOrder")
        if isinstance(slot_order, dict):
            for key in SUPPORTED_AGENT_KEYS:
                value = slot_order.get(key)
                if isinstance(value, list):
                    ids = list(dict.fromkeys(str(v) for v in value if isinstance(v, str) and v))
                    if ids:
                        doc["slotOrder"][key] = ids
        home_owners = data.get("homeOwners")
        if isinstance(home_owners, dict):
            for key in SUPPORTED_AGENT_KEYS:
                value = home_owners.get(key)
                if isinstance(value, str) and value:
                    doc["homeOwners"][key] = value
        return doc

    def _import_legacy(self, cur: Any, data: Any) -> None:
        doc = self._normalize_doc(data)
        if doc is not None:
            self._db.kv_set(_KV_KEY, doc, now=int(time.time()))
        else:
            log.warning("legacy cli-profiles.json malformed; starting empty")

    def _read(self) -> dict[str, Any]:
        data = self._db.kv_get(_KV_KEY)
        if data is None:
            self._db.import_json(_KV_KEY, self._path, self._import_legacy)
            data = self._db.kv_get(_KV_KEY)
        if data is None:
            # Dev-mode seeding: copy the installed app's registry the first
            # time a dev data dir starts empty (kept from the JSON era).
            main_dir_file = self._path.parent.parent / "Agent-Team" / PROFILES_FILE
            if main_dir_file.exists():
                try:
                    seed = json.loads(main_dir_file.read_text(encoding="utf-8"))
                    doc = self._normalize_doc(seed)
                    if doc is not None:
                        self._write(doc)
                        return doc
                except Exception as seed_err:  # noqa: BLE001
                    log.warning("seeding cli profiles from %s failed: %s", main_dir_file, seed_err)
            return _empty_doc()
        doc = self._normalize_doc(data)
        if doc is None:
            log.warning("stored cli-profiles document malformed; starting empty")
            return _empty_doc()
        return doc

    def _write(self, doc: dict[str, Any]) -> None:
        self._db.kv_set(_KV_KEY, doc, now=int(time.time()))

    # ---- public API ----

    @staticmethod
    def _unanswered_pane_default(doc: dict[str, Any], agent_key: str) -> str:
        """The API key an earlier version has for new panes, which the user has
        not answered for, or "". Not one automatic switching chose."""
        chosen = doc["paneDefaults"].get(agent_key) or ""
        if agent_key not in ASK_PANE_DEFAULT_KEYS or not chosen or agent_key in doc["autoPaneDefaults"]:
            return ""
        if doc["confirmedPaneDefaults"].get(agent_key) == chosen:
            return ""
        return chosen if any(p.get("id") == chosen and p.get("authKind") == "api-key" for p in doc["profiles"]) else ""

    def _pane_default_asks(self, doc: dict[str, Any]) -> dict[str, str]:
        """The keys to ask about now: none while the active account is a key,
        as panes are billed by usage as it is."""
        keys = {p.get("id") for p in doc["profiles"] if p.get("authKind") == "api-key"}
        return {
            k: chosen for k in ASK_PANE_DEFAULT_KEYS
            if (chosen := self._unanswered_pane_default(doc, k)) and doc["defaults"].get(k) not in keys
        }

    def list(self) -> dict[str, Any]:
        doc = self._read()
        return {
            "profiles": doc["profiles"],
            "defaults": doc["defaults"],
            "defaultNames": doc["defaultNames"],
            "paneDefaults": doc["paneDefaults"],
            "paneDefaultAsks": self._pane_default_asks(doc),
            "slotOrder": doc["slotOrder"],
            "homeOwners": doc["homeOwners"],
        }

    def get(self, profile_id: str) -> dict[str, Any] | None:
        for p in self._read()["profiles"]:
            if p.get("id") == profile_id:
                return p
        return None

    def get_default_profile(self, agent_key: str) -> dict[str, Any] | None:
        doc = self._read()
        default_id = doc["defaults"].get(agent_key)
        if not default_id:
            return None
        for p in doc["profiles"]:
            if p.get("id") == default_id:
                return p
        return None

    def create(
        self, *, agent_key: str, name: str, scope: str | None = None
    ) -> dict[str, Any]:
        self._validate_agent_key(agent_key)
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("profile name is required")
        scopes = declared_scopes(agent_key)
        if scopes:
            if scope is None and len(scopes) == 1:
                scope = scopes[0]
            if scope not in scopes:
                raise ValueError(
                    f"profile scope for {agent_key!r} must be one of "
                    f"{', '.join(scopes)}; got {scope!r}"
                )
        elif scope:
            raise ValueError(f"agent {agent_key!r} takes no profile scope")
        with self._lock:
            doc = self._read()
            existing = {p.get("id") for p in doc["profiles"]}
            profile_id = uuid4().hex[:8]
            while profile_id in existing:
                profile_id = uuid4().hex[:8]
            profile = {
                "id": profile_id,
                "agentKey": agent_key,
                "name": clean_name,
                "createdAt": _now_iso(),
            }
            if scope:
                profile["scope"] = scope
            if _AUTO_NAME_RE.match(clean_name):
                # Named after the email it signs in with, once that is known
                # (adopt_email_name). Only accounts added from here on: an
                # existing "Account N" keeps its name.
                profile["nameFromEmail"] = True
            doc["profiles"].append(profile)
            self._write(doc)
            return profile

    def create_api_key(
        self, *, agent_key: str, name: str, last4: str, monthly_reminder_usd: float | None,
        scope: str | None = None,
    ) -> dict[str, Any]:
        """An API key account: ``create`` plus the fields that mark the kind.
        The key itself is never here; see ``api_key_accounts``."""
        self._validate_agent_key(agent_key, key_only=True)
        with self._lock:
            doc = self._read()
            existing = {p.get("id") for p in doc["profiles"]}
            profile_id = uuid4().hex[:8]
            while profile_id in existing:
                profile_id = uuid4().hex[:8]
            profile = {
                "id": profile_id,
                "agentKey": agent_key,
                "name": name,
                "createdAt": _now_iso(),
                "authKind": "api-key",
                "last4": last4,
                "monthlyReminderUsd": monthly_reminder_usd,
                "autoSwitch": False,
                "allowAgents": False,
            }
            if scope:
                profile["scope"] = scope
            doc["profiles"].append(profile)
            self._write(doc)
            return profile

    def update_api_key(self, profile_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        """Change fields of an API key account. Refuses any other account."""
        with self._lock:
            doc = self._read()
            for profile in doc["profiles"]:
                if profile.get("id") == profile_id and profile.get("authKind") == "api-key":
                    profile.update(changes)
                    self._write(doc)
                    return profile
        raise KeyError(profile_id)

    def rename(self, profile_id: str, name: str) -> dict[str, Any]:
        """Change the display name only — the home directory never moves.
        A blank name drops the user's alias: the profile goes back to an
        auto-generated "Account N" and counts as non-custom again."""
        clean_name = _clean_name(name)
        with self._lock:
            doc = self._read()
            for p in doc["profiles"]:
                if p.get("id") == profile_id:
                    if clean_name:
                        p["name"] = clean_name
                        p["nameIsCustom"] = True
                    else:
                        p["name"] = _next_auto_name(
                            doc["profiles"], str(p.get("agentKey") or ""), profile_id
                        )
                        p.pop("nameIsCustom", None)
                    p.pop("nameFromEmail", None)
                    self._write(doc)
                    return p
            raise KeyError(f"profile not found: {profile_id}")

    def adopt_email_name(self, profile_id: str, email: str) -> bool:
        """Name a newly added account after the email it signed in with, once:
        only a row ``create`` marked (``nameFromEmail``) and the user has not
        renamed. An email too long for a name leaves "Account N". True when
        the name changed."""
        try:
            clean = _clean_name(email)
        except ValueError:
            clean = ""
        with self._lock:
            doc = self._read()
            for p in doc["profiles"]:
                if p.get("id") != profile_id or not p.get("nameFromEmail"):
                    continue
                p.pop("nameFromEmail", None)
                if clean and not p.get("nameIsCustom"):
                    p["name"] = clean
                self._write(doc)
                return bool(clean) and p["name"] == clean
        return False

    def set_default_name(self, agent_key: str, name: str) -> dict[str, str]:
        """Alias the built-in Default slot of ``agent_key``; a blank name
        clears it back to unnamed. Returns every agent's Default alias."""
        self._validate_agent_key(agent_key)
        clean_name = _clean_name(name)
        with self._lock:
            doc = self._read()
            if clean_name:
                doc["defaultNames"][agent_key] = clean_name
            else:
                doc["defaultNames"].pop(agent_key, None)
            self._write(doc)
            return doc["defaultNames"]

    def delete(self, profile_id: str) -> dict[str, Any]:
        """Unregister the profile and remove its slot dir — it holds the
        account's login files and transcripts. The dir is first renamed aside
        (frees the path at once, as before) and then purged. When the rename
        is refused (Windows: a file in it is open) the slot is purged in
        place. Whatever cannot be removed is marked for
        ``purge_pending_archives``."""
        self.purge_pending_archives()
        with self._lock:
            doc = self._read()
            profile = next(
                (p for p in doc["profiles"] if p.get("id") == profile_id), None
            )
            if profile is None:
                raise KeyError(f"profile not found: {profile_id}")
            if doc["homeOwners"].get(str(profile.get("agentKey") or "")) == profile_id:
                # Deleting it would leave the real home's login with no
                # account: the ownership moves first, or nothing is deleted.
                raise HomeOwnerError(
                    f"profile {profile_id} owns the real home's login; move it first"
                )
            doc["profiles"] = [p for p in doc["profiles"] if p.get("id") != profile_id]
            for key, value in list(doc["defaults"].items()):
                if value == profile_id:
                    doc["defaults"][key] = None
            for key, value in list(doc["paneDefaults"].items()):
                if value == profile_id:
                    doc["paneDefaults"].pop(key)
            for key, ids in list(doc["slotOrder"].items()):
                if profile_id in ids:
                    doc["slotOrder"][key] = [i for i in ids if i != profile_id]
            self._write(doc)
        home = self.home_path(profile)
        if home.exists():
            base = f"{home.name}.deleted-{time.time_ns()}"
            target = home.with_name(base)
            suffix = 1
            while target.exists():
                target = home.with_name(f"{base}-{suffix}")
                suffix += 1
            try:
                home.rename(target)
            except OSError as err:
                log.warning("could not archive profile home %s: %s", home, err)
                self._purge_archive(profile, home)
            else:
                self._purge_archive(profile, target)
        return {"profiles": doc["profiles"], "defaults": doc["defaults"]}

    def _is_purgeable_archive(self, agent_key: str, profile_id: str, path: Path) -> bool:
        """Only a real (non-symlink) ``<root>/<agent>/<id>.deleted-*`` dir of
        a supported agent — or the slot ``<root>/<agent>/<id>`` itself when
        its rename was refused; callers check that id is unregistered — whose
        agent dir is not a link out of the root. The built-in Default slot
        (the user's own CLI home) never qualifies."""
        if (
            agent_key not in SUPPORTED_AGENT_KEYS
            or not profile_id
            or profile_id == "__default__"
            or profile_id.startswith(".")
            or any(sep in profile_id for sep in ("/", "\\"))
            or not (
                path.name == profile_id or path.name.startswith(f"{profile_id}.deleted-")
            )
        ):
            return False
        agent_dir = self._profiles_root / agent_key
        if Path(canonical_path_str(path.parent)) != agent_dir:
            return False
        real_root = os.path.realpath(self._profiles_root)
        if os.path.realpath(agent_dir) != os.path.join(real_root, agent_key):
            return False
        return path.is_dir() and not path.is_symlink()

    def _purge_archive(self, profile: dict[str, Any], archive: Path) -> bool:
        agent_key = str(profile.get("agentKey") or "")
        if not self._is_purgeable_archive(agent_key, str(profile.get("id") or ""), archive):
            log.warning("left deleted profile home %s in place (not a managed slot)", archive)
            return False
        failed: list[str] = []
        # Symlinks inside are unlinked, never followed. A file that cannot go
        # (open on Windows) is skipped; everything else is still removed.
        try:
            shutil.rmtree(archive, onexc=lambda _fn, path, _err: failed.append(path))
        except OSError as err:
            failed.append(str(err))
        if not os.path.lexists(archive):
            return True
        log.warning(
            "could not remove %d item(s) of deleted profile home %s", len(failed), archive
        )
        try:
            (archive / PURGE_PENDING_MARKER).touch()
        except OSError as err:
            log.warning("could not mark %s for a later purge: %s", archive, err)
        return False

    def purge_pending_archives(self) -> int:
        """Retry removing the archives an earlier delete could not purge, and
        the marked slots whose rename was refused, if their id is still not
        registered. Anything without the pending marker is never touched.
        Returns how many were removed."""
        removed = 0
        for agent_key in SUPPORTED_AGENT_KEYS:
            agent_dir = self._profiles_root / agent_key
            try:
                entries = list(os.scandir(agent_dir))
            except OSError:
                continue
            for entry in entries:
                name = entry.name
                archive = Path(entry.path)
                profile_id = name.split(".deleted-", 1)[0]
                if not (archive / PURGE_PENDING_MARKER).is_file():
                    continue
                target = {"agentKey": agent_key, "id": profile_id}
                if ".deleted-" in name:
                    if self._purge_archive(target, archive):
                        removed += 1
                    continue
                # A slot still at its own path: the lock keeps a create from
                # registering the id between the check and the purge.
                with self._lock:
                    registered = any(
                        p.get("id") == profile_id for p in self._read()["profiles"]
                    )
                    if not registered and self._purge_archive(target, archive):
                        removed += 1
        return removed

    def set_default(self, agent_key: str, profile_id: str | None) -> dict[str, Any]:
        self._validate_agent_key(agent_key)
        with self._lock:
            doc = self._read()
            if profile_id:
                profile = next(
                    (p for p in doc["profiles"] if p.get("id") == profile_id), None
                )
                if profile is None:
                    raise KeyError(f"profile not found: {profile_id}")
                if profile.get("agentKey") != agent_key:
                    raise ValueError(
                        f"profile {profile_id} does not belong to agent {agent_key!r}"
                    )
                doc["defaults"][agent_key] = profile_id
            else:
                doc["defaults"][agent_key] = None
            self._write(doc)
            return doc["defaults"]

    def get_pane_default(self, agent_key: str) -> str | None:
        """The profile id new panes of ``agent_key`` start on, or None to
        follow the active default."""
        return self._read()["paneDefaults"].get(agent_key) or None

    def pane_default_is_automatic(self, agent_key: str) -> bool:
        """Whether automatic switching chose the pane default, not the user."""
        return agent_key in self._read()["autoPaneDefaults"]

    def set_pane_default(
        self, agent_key: str, profile_id: str | None, *, automatic: bool = False,
    ) -> dict[str, str]:
        """Choose the account new panes start on without touching the live
        credential; None clears the choice. Returns every pane default.
        A CLI with no sign-in accounts takes only its API key accounts.
        ``automatic``: chosen by automatic switching. An account the user had
        already chosen stays the user's choice."""
        self._validate_agent_key(agent_key, key_only=True)
        with self._lock:
            doc = self._read()
            if not automatic:
                doc["autoPaneDefaults"].pop(agent_key, None)
                doc["confirmedPaneDefaults"].pop(agent_key, None)
                if profile_id:
                    doc["confirmedPaneDefaults"][agent_key] = profile_id
            elif profile_id and doc["paneDefaults"].get(agent_key) != profile_id:
                doc["autoPaneDefaults"][agent_key] = profile_id
            if profile_id:
                profile = next(
                    (p for p in doc["profiles"] if p.get("id") == profile_id), None
                )
                if profile is None:
                    raise KeyError(f"profile not found: {profile_id}")
                if profile.get("agentKey") != agent_key:
                    raise ValueError(
                        f"profile {profile_id} does not belong to agent {agent_key!r}"
                    )
                if agent_key in KEY_ONLY_AGENT_KEYS and profile.get("authKind") != "api-key":
                    raise ValueError(f"{agent_key!r} takes API key accounts only")
                doc["paneDefaults"][agent_key] = profile_id
            else:
                doc["paneDefaults"].pop(agent_key, None)
            self._write(doc)
            return doc["paneDefaults"]

    def drop_automatic_pane_default(self, agent_key: str) -> str:
        """New panes follow the active account again, if automatic switching
        chose another for them. The user's own choice stays. What went, or ""."""
        with self._lock:
            doc = self._read()
            chosen = doc["autoPaneDefaults"].pop(agent_key, "")
            if chosen:
                doc["paneDefaults"].pop(agent_key, None)
                self._write(doc)
            return chosen

    def get_home_owner(self, agent_key: str) -> str:
        """The slot id whose login lives in ``agent_key``'s real home; the
        built-in Default (``__default__``) when none was recorded."""
        return self._read()["homeOwners"].get(agent_key) or DEFAULT_SLOT_ID

    def set_home_owner(self, agent_key: str, slot_id: str) -> dict[str, str]:
        """Record which account's login lives in the real home. ``slot_id``
        is ``__default__`` or a profile of that agent. Returns every owner."""
        self._validate_agent_key(agent_key)
        with self._lock:
            doc = self._read()
            if slot_id != DEFAULT_SLOT_ID and not any(
                p.get("id") == slot_id and p.get("agentKey") == agent_key
                for p in doc["profiles"]
            ):
                raise KeyError(f"profile not found: {slot_id}")
            doc["homeOwners"][agent_key] = slot_id
            self._write(doc)
            return doc["homeOwners"]

    def set_slot_order(self, agent_key: str, slot_ids: list[str]) -> dict[str, list[str]]:
        """Rank ``agent_key``'s accounts for automatic switching. Every id
        must be the built-in Default (``__default__``) or a profile of that
        agent, listed once; an empty list clears the order. Returns every
        agent's order."""
        self._validate_agent_key(agent_key)
        with self._lock:
            doc = self._read()
            known = {DEFAULT_SLOT_ID} | {
                str(p.get("id")) for p in doc["profiles"] if p.get("agentKey") == agent_key
            }
            ids = [str(i) for i in slot_ids]
            if len(set(ids)) != len(ids):
                raise ValueError("account order lists an account twice")
            unknown = [i for i in ids if i not in known]
            if unknown:
                raise ValueError(f"account order names unknown accounts: {', '.join(unknown)}")
            if ids:
                doc["slotOrder"][agent_key] = ids
            else:
                doc["slotOrder"].pop(agent_key, None)
            self._write(doc)
            return doc["slotOrder"]

    def home_path(self, profile: dict[str, Any]) -> Path:
        return Path(
            canonical_path_str(
                self._profiles_root / str(profile["agentKey"]) / str(profile["id"])
            )
        )

    def ensure_home(self, profile: dict[str, Any]) -> Path:
        home = self.home_path(profile)
        home.mkdir(parents=True, exist_ok=True)
        return home

    def _validate_agent_key(self, agent_key: str, *, key_only: bool = False) -> None:
        """``key_only``: CLIs that take only API key accounts pass too."""
        if key_only and agent_key in KEY_ONLY_AGENT_KEYS:
            return
        if agent_key not in SUPPORTED_AGENT_KEYS:
            raise ValueError(
                f"unsupported agent for CLI profiles: {agent_key!r} "
                f"(supported: {', '.join(SUPPORTED_AGENT_KEYS)})"
            )
