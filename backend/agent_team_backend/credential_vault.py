"""Per-account credential slots for CLI agents.

Profiles no longer isolate a CLI's whole config home: every agent runs
against the user's real home, and a profile is only a credential slot.
Switching the active account captures the live credentials into the outgoing
account's slot and restores the incoming account's slot into the live
location. The reserved slot ``__default__`` holds the unmanaged original
login while a managed account is active. Every agent — claude included —
follows the same model: the active account's secret lives in the live
location and the slots are cold backups.

Live credential locations (relative to the real home):

    claude  macOS: Keychain generic password, service
            ``Claude Code-credentials`` (file fallback
            ``~/.claude/.credentials.json``); elsewhere the file only.
            The display-only ``oauthAccount`` object lives at the top level
            of ``~/.claude.json``.
    codex   ``~/.codex/auth.json``
    kimi    ``~/.kimi-code/credentials/kimi-code.json``
    grok    ``~/.grok/auth.json``

Slot storage:

    claude on macOS  backend-owned Keychain item
                     ``Navide CLI account claude-<slot_id>`` for the secret,
                     plus ``oauth-account.json`` (display info, not a secret)
                     in the slot directory
    claude elsewhere a 0600 file in the slot directory
    other agents     the OS secret store: on macOS a backend-owned Keychain
                     item ``Navide CLI account <agentKey>-<slot_id>``, on Linux
                     the Secret Service item with the same name (through
                     ``secret-tool``, when present); a 0600 file under
                     ``<profiles_root>/<agentKey>/<slot_id>/`` on Windows
                     (DPAPI-wrapped) and on Linux without a Secret Service.
                     Reads fall back to that file, and
                     ``migrate_slot_files_to_secret_store`` moves old files in.

All Keychain access goes through an injectable ``security_runner`` (and all
Secret Service access through ``secret_tool_runner``) so tests never touch the
real stores.
"""

from __future__ import annotations

import asyncio
import base64
import getpass
import hashlib
import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .applog import app_data_dir, default_app_data_dir
from .cloud_secrets import SECURITY_LINE_MAX_BYTES
from . import osplat
from .osplat import secret_files
from .cli_vendors.registry import vendor as _cli_vendor_spec
from .profiles_store import (
    CLAUDE_ENV_OVERRIDES,
    PROFILE_HOME_DIRNAME,
    SUPPORTED_AGENT_KEYS,
    canonical_path_str,
    default_profiles_root,
)

log = logging.getLogger("agent_team_backend.credential_vault")

# Dedicated pool for blocking credential I/O (Keychain ``security``
# subprocesses, 0600 secret files). Every one of these calls runs while its
# agent's ``switch_lock`` is held, so it must never queue behind unrelated
# work: on asyncio's shared default executor a burst of CLI spawn probes can
# occupy every worker, leaving the lock holder waiting for a thread and the
# lock held indefinitely. One worker per profile agent: ``switch_lock`` already
# serializes vault work per agent, so ``len(SUPPORTED_AGENT_KEYS)`` is the true
# concurrency ceiling. Sizing it smaller would requeue the very calls this pool
# exists to unblock — a 10s Keychain ``security`` timeout each, against the
# 30s spawn-side lock budget.
_VAULT_EXECUTOR = ThreadPoolExecutor(
    max_workers=len(SUPPORTED_AGENT_KEYS), thread_name_prefix="vault-io"
)


async def vault_to_thread(fn: Callable, *args):
    """``asyncio.to_thread`` for credential I/O, pinned to ``_VAULT_EXECUTOR``.

    Use this — never ``asyncio.to_thread`` — for anything called while holding
    an agent's ``switch_lock``.
    """
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_VAULT_EXECUTOR, fn, *args)


# Reserved slot for the unmanaged original login (defaults[agent] = null).
DEFAULT_SLOT_ID = "__default__"

CLAUDE_LIVE_KEYCHAIN_SERVICE = "Claude Code-credentials"
_SLOT_SERVICE_PREFIX = "Navide CLI account "

# A non-claude slot secret in the OS secret store is stored as this prefix +
# base64(UTF-8): one line whatever the CLI wrote (codex's auth.json is
# pretty-printed, and ``security -i`` reads one command per line), and exactly
# the same bytes back. A value without the prefix is returned as it is.
_SLOT_STORE_PREFIX = "navide-b64:"
# A value too long for one ``security -i`` line is split over part items
# ``<service> part <gen>.<i>``; the main item then holds this prefix +
# ``<gen>:<count>``. A new generation is written before the main item points
# at it, so an interrupted write leaves the previous value whole.
_SLOT_PARTS_PREFIX = "navide-parts:"
_SLOT_PART_CHARS = 3000
# Beside a slot whose secret is in the OS store: a non-secret file holding the
# item name. Its mtime stands in for the secret's (stale login-home check) and
# its presence tells the credential-store adoption that the slot is in use.
SLOT_STORE_MARKER_SUFFIX = ".in-secret-store"
# Secret Service attribute naming Navide's items (``secret-tool``).
_SECRET_TOOL_APP = "navide-cli-account"

# Backend-owned secrets that are not a CLI vendor's credential (the
# Navide-Server access token is the first). Same storage rules as a slot
# secret — Keychain on macOS, a 0600 file elsewhere — so there is one place
# where "how Navide stores a secret" is decided.
_APP_SECRET_SERVICE_PREFIX = "Navide secret "
_APP_SECRET_DIRNAME = "__secrets__"

#: Characters a Windows filename may not hold. A secret's name is written by
#: the caller, not by a person, and one of them carries an account namespace
#: after a colon — which on NTFS opens an alternate data stream rather than a
#: file, so the write failed with "the parameter is incorrect" and sync could
#: not keep a key on Windows at all. The platform with no Keychain is the one
#: where this file IS the secret, so the failure was total there.
_FILENAME_RESERVED = '<>:"/\\|?*'


def _filename_for(name: str) -> str:
    """*name* as a filename every supported platform accepts.

    Percent-escaped, and ``%`` with it so the mapping stays one-to-one. Every
    name that is already a legal filename — which is all of the fixed ones —
    maps to itself, so no stored secret moves.
    """
    out = []
    for ch in name:
        if ch == "%" or ch in _FILENAME_RESERVED or ord(ch) < 32:
            out.append(f"%{ord(ch):02X}")
        else:
            out.append(ch)
    return "".join(out)


# Secret file name inside a slot directory, per agent.
_SLOT_FILES = {
}

# Live secret file path segments, relative to the real home.
_LIVE_FILES = {
}

_OAUTH_ACCOUNT_SLOT_FILE = "oauth-account.json"

# Isolated config home a login pane runs in, inside the profile's slot dir.
# The CLI completes its login there without touching the live credentials;
# the usage poller then harvests it into the slot and removes it.
LOGIN_HOME_DIRNAME = "login-home"
# For a CLI that cannot be given an isolated home, the login pane signs in
# against the LIVE store and would overwrite the active account. Before the
# pane starts the vault snapshots the live credential into this file INSIDE
# THE SLOT DIR (no login home is created — that directory means "isolated
# login" to the handlers). The harvest parks whatever the CLI wrote into the
# profile's slot and puts the snapshot back, so "add account" never costs the
# account that was signed in. Private file (a secret); JSON {secret, scope}.
# ``login_pending`` is the one predicate covering both kinds of login.
_PRE_LOGIN_SNAPSHOT_FILE = ".pre-login-live.json"
# A finished sign-in's snapshot the Trash refused, set aside for a retry at
# the next start (never deleted permanently).
_TRASH_PENDING_SUFFIX = ".trash-pending"

# A claude account's own CLAUDE_CONFIG_DIR, inside the profile's slot dir.
# The account signs in there once and Claude Code keeps, refreshes and locks
# that login itself; Navide only points panes at the directory and never
# reads, copies or writes the token. A different name from the legacy profile
# home (``PROFILE_HOME_DIRNAME``) on purpose: the legacy promotion and the
# login harvest read that home and may delete its Keychain item.
ACCOUNT_DIR_DIRNAME = "config-dir"

# The same for a CLI that relocates its config home with one variable: the
# account's own CODEX_HOME / KIMI_CODE_HOME, inside the profile's slot dir
# (the owner of the real home excepted). See ``account_home_path``.
ACCOUNT_HOME_AGENTS = frozenset({"codex", "kimi"})
ACCOUNT_HOME_DIRNAME = "account-home"
#: Where kimi's login folder entries other than the login live once every
#: account has its own login folder.
KIMI_SHARED_CREDENTIALS_DIRNAME = "shared-credentials"
#: Beside a codex API key account's slot: its key, shown by the real
#: ~/.codex/auth.json link while that account is the active one.
API_KEY_LIVE_DIRNAME = "api-key-live"

# Beside the config dir, in the slot dir: the change stamp of a config-dir
# login a pane reported expired (``mark_account_dir_expired``). Not a secret.
_ACCOUNT_DIR_EXPIRED_FILE = ".config-dir-expired"

# Entries of ~/.claude an account dir shares with the real home by symlink, so
# sessions, settings (Navide's hooks) and the user's skills follow the user,
# not the account. ``(name, is_dir)``. Runtime state (daemon, locks, ide,
# session-env, shell snapshots) is deliberately not shared: it belongs to the
# process tree of one config dir. Linked only when the real entry exists,
# except ``_CLAUDE_ALWAYS_SHARED``, which a pane may create first.
CLAUDE_SHARED_ENTRIES: tuple[tuple[str, bool], ...] = (
    ("projects", True),
    ("file-history", True),
    ("todos", True),
    ("tasks", True),
    ("history.jsonl", False),
    ("settings.json", False),
    ("settings.local.json", False),
    ("CLAUDE.md", False),
    ("skills", True),
    ("plugins", True),
    ("agents", True),
    ("commands", True),
    ("output-styles", True),
    ("keybindings.json", False),
)
_CLAUDE_ALWAYS_SHARED = frozenset({"projects", "settings.json"})
# Present in a signed-in account dir whose settings.json is Navide's copy of
# the user's with env credentials left out (see prepare_account_dir), so the
# copy is replaced by the link again once the user's file no longer needs it.
_ENV_STRIPPED_SETTINGS_MARKER = ".navide-settings-copy"
# Shared files the CLI only appends to: two copies that drifted apart are
# merged line by line instead of one replacing the other.
_CLAUDE_APPEND_ONLY = frozenset({"history.jsonl"})

# Top-level ``~/.claude.json`` keys copied into a new account dir's own
# ``.claude.json`` so its first pane skips onboarding and keeps folder trust
# and user MCP servers. Never ``oauthAccount`` or any API-key field: the
# account's identity comes from its own sign-in. ``mcpServers`` is re-synced
# on every prepare so MCP edits keep reaching every account.
_CLAUDE_SEED_KEYS = (
    "hasCompletedOnboarding",
    "lastOnboardingVersion",
    "theme",
    "editorMode",
    "projects",
    "mcpServers",
    "bypassPermissionsModeAccepted",
    "customApiKeyResponses",
    "hasAcknowledgedCostThreshold",
    "hasIdeOnboardingBeenShown",
    "shiftEnterKeyBindingInstalled",
    "autoUpdates",
)
# How each user-level key is merged into an account dir that already has a
# ``.claude.json`` (every spawn): a decision the user already made in the real
# one reaches the dir, and none the dir made itself is overwritten. Booleans
# are "seen / accepted" flags, so true wins; anything else fills only a key the
# dir lacks. ``mcpServers`` is not here: the real list replaces the dir's.
_CLAUDE_FLAG_KEYS = frozenset({
    "hasCompletedOnboarding",
    "bypassPermissionsModeAccepted",
    "hasAcknowledgedCostThreshold",
    "hasIdeOnboardingBeenShown",
    "shiftEnterKeyBindingInstalled",
})
# Per-project fields merged the same way into a project the dir already knows
# (trust, tool approvals, project MCP choices). Lists are unioned.
_CLAUDE_PROJECT_KEYS = (
    "hasTrustDialogAccepted",
    "hasCompletedProjectOnboarding",
    "allowedTools",
    "mcpServers",
    "enabledMcpjsonServers",
    "disabledMcpjsonServers",
    "hasClaudeMdExternalIncludesApproved",
    "hasClaudeMdExternalIncludesWarningShown",
)

# Where each CLI writes its secret inside an isolated login home, relative to
# the login-home dir. Env vars and layouts mirror the pre-refactor config-home
# isolation (verified in commit 0bcfcf8^): claude uses CLAUDE_CONFIG_DIR (macOS
# secret in a path-hashed Keychain item — see harvest_legacy_claude_home),
# codex CODEX_HOME, kimi KIMI_CODE_HOME, grok a HOME shim with a real ``.grok``
# dir one level in.
_LOGIN_HOME_SECRET_FILES = {
}

# Where each CLI kept its secret inside a legacy persistent profile home,
# relative to the home dir (claude used the path-hashed Keychain item /
# ``.credentials.json`` — see ``_claude_profile_home_secret``). Only read by
# the one-time profile-home promotion; spawns no longer use these homes.
_PROFILE_HOME_SECRET_FILES = {
}


def _apply_vendor_credential_files() -> None:
    """Overlay migrated vendors' credential layouts onto the legacy tables.

    One-file-per-vendor bridge: a vendor's round moves its entries from the
    literals above into its ``cli_vendors/<key>.py`` spec and deletes them
    here; this overlay keeps the four tables complete either way, so the 16
    lookup/membership/iteration sites in this module stay untouched."""
    from .cli_vendors.registry import VENDORS

    for key, spec in VENDORS.items():
        if spec.slot_file is not None:
            _SLOT_FILES[key] = spec.slot_file
        if spec.live_file is not None:
            _LIVE_FILES[key] = spec.live_file
        if spec.login_home_secret_file is not None:
            _LOGIN_HOME_SECRET_FILES[key] = spec.login_home_secret_file
        if spec.profile_home_secret_file is not None:
            _PROFILE_HOME_SECRET_FILES[key] = spec.profile_home_secret_file


_apply_vendor_credential_files()


def _parse_json_dict(raw: str | None) -> dict | None:
    if raw is None:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _claude_oauth_expires_at(secret: str | None) -> float | None:
    """Epoch-ms token expiry from a claude credentials JSON
    (``claudeAiOauth.expiresAt``); None when absent or unparsable."""
    data = _parse_json_dict(secret)
    oauth = data.get("claudeAiOauth") if data else None
    expires = oauth.get("expiresAt") if isinstance(oauth, dict) else None
    if isinstance(expires, bool) or not isinstance(expires, (int, float)):
        return None
    return float(expires)


def _claude_home_secret_is_fresher(home_secret: str | None, slot_secret: str) -> bool:
    """True when the first credential's token expiry is at least as new as the
    second's. Anthropic OAuth refresh tokens rotate, and a legacy profile home
    was refreshed in place by its running CLI while the slot only changed on
    capture/harvest — so the profile-home promotion (and the stale-home-copy
    check in ``harvest_login_home``) must prefer the home copy unless the slot
    is strictly newer (a fresh re-login harvest). When either side has no
    parsable expiry the comparison is impossible and returns False ("cannot
    prove fresher")."""
    home_exp = _claude_oauth_expires_at(home_secret)
    slot_exp = _claude_oauth_expires_at(slot_secret)
    return home_exp is not None and slot_exp is not None and home_exp >= slot_exp


def _is_older_login_of_same_account(live: "LiveCredentials", stored: "LiveCredentials") -> bool:
    """True when ``live`` is the same claude account as ``stored`` (both
    emails known and equal) with a strictly older token expiry. A non-finite
    expiry (Infinity/NaN) proves nothing."""
    live_exp = _claude_oauth_expires_at(live.secret)
    stored_exp = _claude_oauth_expires_at(stored.secret)
    if (
        live_exp is None or stored_exp is None
        or not (math.isfinite(live_exp) and math.isfinite(stored_exp))
        or live_exp >= stored_exp
    ):
        return False
    emails = [
        creds.account.get("emailAddress") if isinstance(creds.account, dict) else None
        for creds in (live, stored)
    ]
    return all(isinstance(e, str) and e for e in emails) and emails[0].casefold() == emails[1].casefold()


def _claude_credential_is_wiped(secret: str | None) -> bool:
    """True when a claude credentials JSON keeps its ``claudeAiOauth`` wrapper
    but holds neither token. Claude Code empties ``accessToken`` and
    ``refreshToken`` in place when the server rejects a refresh
    (``invalid_grant``), leaving a structurally valid blob that carries no
    credential at all. Such a blob must never be mirrored into a slot: it would
    replace that account's only surviving refresh token with empty strings and
    the account could only be recovered by signing in again."""
    data = _parse_json_dict(secret)
    oauth = data.get("claudeAiOauth") if data else None
    if not isinstance(oauth, dict):
        return False
    return not (oauth.get("accessToken") or oauth.get("refreshToken"))


def _finite_ms(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def claude_login_ends_at(secret: str | None) -> float | None:
    """Epoch-ms end of a claude login (``refreshTokenExpiresAt``): the hard
    limit no renewal moves. None when the credential does not carry it. Only
    the timestamp leaves this function."""
    data = _parse_json_dict(secret)
    oauth = data.get("claudeAiOauth") if data else None
    return _finite_ms(oauth.get("refreshTokenExpiresAt")) if isinstance(oauth, dict) else None


def claude_login_usable(secret: str | None, *, now_ms: float | None = None) -> bool:
    """Whether a claude credential can still sign in: both tokens present, no
    ``loginEnded`` recorded by Claude Code (it writes ``"time_limit"`` when the
    hard limit passed), and the hard limit not passed."""
    data = _parse_json_dict(secret)
    oauth = data.get("claudeAiOauth") if data else None
    if not isinstance(oauth, dict) or not oauth.get("accessToken") or not oauth.get("refreshToken"):
        return False
    if oauth.get("loginEnded"):
        return False
    ends = _finite_ms(oauth.get("refreshTokenExpiresAt"))
    now = time.time() * 1000 if now_ms is None else now_ms
    return ends is None or ends > now


def claude_login_freshness(secret: str | None) -> tuple[float, float] | None:
    """How new a claude login is, as a sortable key: its hard sign-in limit
    (``claude_login_ends_at``; 0 when absent), then its access-token expiry
    (``expiresAt`` — set when the token was obtained, so it orders two logins
    by when they were taken). None when neither is readable: nothing can be
    proven then. Says nothing about whether the login is usable
    (``claude_login_usable`` does)."""
    data = _parse_json_dict(secret)
    oauth = data.get("claudeAiOauth") if data else None
    if not isinstance(oauth, dict):
        return None
    ends = claude_login_ends_at(secret)
    taken = _finite_ms(oauth.get("expiresAt"))
    if ends is None and taken is None:
        return None
    return (ends or 0.0, taken or 0.0)


class CredentialVaultError(RuntimeError):
    """A credential read/write against the live location or a slot failed."""


class CredentialScopeError(CredentialVaultError):
    """The call named no provider scope the vendor declares (or one it takes
    none for): nothing was read, so it says nothing about a login."""


#: Shape of the injectable Keychain runner: takes the `security` argv (plus
#: optional stdin) and returns (returncode, stdout). Named for the annotation
#: on CredentialVault.__init__, which had no definition to resolve to.
SecurityRunner = Callable[..., tuple[int, str]]


def _default_security_runner(args: list[str], input_text: str | None = None) -> tuple[int, str]:
    proc = subprocess.run(
        ["/usr/bin/security", *args],
        input=input_text,
        capture_output=True,
        text=True,
        timeout=10,
    )
    out = proc.stdout
    # Always appended: besides error text, `find-generic-password -g` prints
    # the password itself on stderr.
    if proc.stderr:
        out = (out + "\n" if out else "") + proc.stderr.strip()
    return proc.returncode, out


def _dev_web_secrets_dir() -> Path | None:
    """Dev web mode's file vault directory, or None. dev_web_vault is excluded
    from release builds, so there the import fails and nothing changes."""
    try:
        from . import dev_web_vault
    except ImportError:
        return None
    return dev_web_vault.secrets_dir()


#: Same shape for ``secret-tool`` (libsecret): argv after the program name,
#: optional stdin, (returncode, stdout).
SecretToolRunner = Callable[..., tuple[int, str]]


def _secret_tool_runner_for(path: str) -> SecretToolRunner:
    def run(args: list[str], input_text: str | None = None) -> tuple[int, str]:
        proc = subprocess.run(
            [path, *args], input=input_text, capture_output=True, text=True, timeout=10,
        )
        return proc.returncode, proc.stdout

    return run


def is_packaged_production_app() -> bool:
    """True only in the packaged app on its own data directory — the one gate
    for touching state shared with the installed app (here: slot copies go to
    the OS secret store, and the one-time move runs, only when this is True). A source checkout (``sys.frozen`` unset — the
    signal ``claude_login_expiry`` and the frozen-env code already use), the
    dev web mode and any isolated backend (``AGENT_TEAM_DATA_DIR``) keep the
    files exactly as before: the slot root is shared by every backend on the
    machine, so a dev run must never move the installed app's sign-ins."""
    return (
        bool(getattr(sys, "frozen", False))
        and not os.environ.get("AGENT_TEAM_DATA_DIR")
        and not os.environ.get("NAVIDE_DEV_WEB")
    )


def _find_secret_tool() -> str | None:
    return shutil.which("secret-tool")


def _default_trash(path: Path) -> None:
    osplat.move_to_trash(str(path))


def _encode_slot_secret(secret: str) -> str:
    return _SLOT_STORE_PREFIX + base64.b64encode(secret.encode("utf-8")).decode("ascii")


def _decode_slot_secret(value: str) -> str | None:
    if not value.startswith(_SLOT_STORE_PREFIX):
        return value
    try:
        return base64.b64decode(value[len(_SLOT_STORE_PREFIX):], validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None


def _kc_quote(value: str) -> str:
    """Quote a value for the `security -i` interactive command parser."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _parse_security_password(out: str) -> str:
    """The password from `security find-generic-password -g` output.

    `-w` prints a password verbatim when every byte is printable ASCII and as
    bare lowercase hex otherwise, so a plaintext secret that is itself hex
    cannot be told apart from an encoded one. `-g` marks the form instead:
    `password: "<verbatim>"` or `password: 0x<HEX>  "<escaped>"` (and a bare
    `password: ` when empty). Raises ValueError when no such line is present
    or the hex is not UTF-8.
    """
    for line in reversed(out.splitlines()):
        if not line.startswith("password:"):
            continue
        value = line[len("password:"):].removeprefix(" ")
        if value.startswith("0x"):
            return bytes.fromhex(value[2:].split(" ", 1)[0]).decode("utf-8")
        if len(value) >= 2 and value[0] == value[-1] == '"':
            return value[1:-1]
        if not value.strip():
            return ""
        break
    raise ValueError("no password line in security output")


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def _read_private_text(path: Path) -> str | None:
    """A file written by ``_write_private``; None when absent or unreadable."""
    try:
        return secret_files.read_private(path).decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _write_private(path: Path, text: str) -> None:
    """Atomically write an owner-only file this vault alone reads back (a
    slot or app secret): the content lands in a same-directory tmp file
    that then replaces the target, so a crash or a full disk mid-write can
    never leave a truncated or world-readable secret. Read it back with
    ``_read_private_text`` — the platform may wrap the content."""
    secret_files.write_private(path, text.encode("utf-8"))


def _write_live_file(path: Path, text: str) -> None:
    """Same guarantees, plain content: the CLI itself reads this file."""
    secret_files.write_private_plain(path, text.encode("utf-8"))


def _is_link(path: Path) -> bool:
    """A symlink or a Windows directory junction (``is_symlink`` is False for
    a junction)."""
    return path.is_symlink() or os.path.isjunction(path)


def _shares(entry: Path, target: Path) -> bool:
    """Whether an account-dir entry shows the real-home ``target``: a link,
    the same file (hardlink), an identical copy, or nothing on either side."""
    if _is_link(entry):
        return True
    try:
        if not entry.exists():
            return not target.exists()
        if not entry.is_file() or not target.is_file():
            return False
        return os.path.samefile(entry, target) or entry.read_bytes() == target.read_bytes()
    except OSError:
        return False


def _version_key(value: object) -> tuple[int, ...]:
    parts = re.findall(r"\d+", value) if isinstance(value, str) else []
    return tuple(int(p) for p in parts)


def _merge_value(name: str, ours: object, theirs: object, *, flags: frozenset[str]) -> object:
    if isinstance(ours, list) and isinstance(theirs, list):
        return ours + [item for item in theirs if item not in ours]
    if name in flags:
        return ours is True or theirs is True
    return ours


def _merge_claude_user_state(current: dict, real: dict) -> dict:
    """``current`` (an account dir's ``.claude.json``) with the user-level
    state of the real ``~/.claude.json`` folded in, idempotently: only the
    keys in ``_CLAUDE_SEED_KEYS`` (never ``oauthAccount``, ``userID`` or any
    key field), a value the dir lacks is filled, a flag the user accepted is
    accepted, a list gains what it lacks, and a value the dir set itself
    stays. ``mcpServers`` follows the real file."""
    merged = dict(current)
    for key in _CLAUDE_SEED_KEYS:
        if key not in real:
            continue
        theirs = real[key]
        if key not in merged or key == "mcpServers":
            merged[key] = theirs
        elif key == "customApiKeyResponses":
            merged[key] = _merge_api_key_responses(merged[key], theirs)
        elif key == "projects":
            merged[key] = _merge_projects(merged[key], theirs)
        elif key == "lastOnboardingVersion":
            if _version_key(theirs) > _version_key(merged[key]):
                merged[key] = theirs
        else:
            merged[key] = _merge_value(key, merged[key], theirs, flags=_CLAUDE_FLAG_KEYS)
    return merged


def _merge_api_key_responses(ours: object, theirs: object) -> object:
    """The user's answers to "use this API key?" (key-suffix hashes, as Claude
    Code stores them): a hash the dir already answered keeps its answer."""
    if not isinstance(ours, dict) or not isinstance(theirs, dict):
        return ours
    answered = {
        item for name in ("approved", "rejected")
        for item in (ours.get(name) if isinstance(ours.get(name), list) else [])
    }
    merged = dict(ours)
    for name in ("approved", "rejected"):
        new = [item for item in (theirs.get(name) or []) if item not in answered] \
            if isinstance(theirs.get(name), list) else []
        if new:
            merged[name] = list(merged.get(name) or []) + new
    return merged


def _merge_projects(ours: object, theirs: object) -> object:
    """A project the dir has never seen is copied whole, as the first seed
    does; one it knows gains the trust and approval fields it lacks."""
    if not isinstance(ours, dict) or not isinstance(theirs, dict):
        return ours
    merged = dict(ours)
    flags = frozenset(k for k in _CLAUDE_PROJECT_KEYS if k.startswith("has"))
    for path, entry in theirs.items():
        mine = merged.get(path)
        if not isinstance(entry, dict):
            continue
        if not isinstance(mine, dict):
            merged[path] = entry
            continue
        project = dict(mine)
        for key in _CLAUDE_PROJECT_KEYS:
            if key not in entry:
                continue
            if key not in project:
                project[key] = entry[key]
            elif isinstance(project[key], dict) and isinstance(entry[key], dict):
                project[key] = {**entry[key], **project[key]}
            else:
                project[key] = _merge_value(key, project[key], entry[key], flags=flags)
        merged[path] = project
    return merged


def _create_junction(target: Path, link: Path) -> None:
    """Directory junction at ``link`` pointing at ``target``. Windows only;
    unlike a symlink it needs no privilege (no Developer Mode)."""
    import _winapi  # noqa: PLC0415 — Windows-only module

    _winapi.CreateJunction(os.fspath(target), os.fspath(link))


def _make_link(link: Path, target: Path, *, is_dir: bool, method: str) -> None:
    if method == "junction":
        _create_junction(target, link)
    else:
        link.symlink_to(target, target_is_directory=is_dir)


def _link_target(raw: str) -> str:
    """A symlink's target as it was written: Windows' ``os.readlink`` returns
    it as an extended-length path (``\\\\?\\`` / ``\\\\?\\UNC\\``), which never
    equals the plain path the link was created from."""
    if raw.startswith("\\\\?\\UNC\\"):
        return "\\\\" + raw[len("\\\\?\\UNC\\"):]
    if raw.startswith("\\\\?\\"):
        return raw[len("\\\\?\\"):]
    return raw


def legacy_claude_keychain_service(config_dir: Path | str) -> str:
    """Keychain service Claude Code used under CLAUDE_CONFIG_DIR isolation:
    the fixed service name suffixed with sha256(config-dir string)[:8]."""
    digest = hashlib.sha256(canonical_path_str(config_dir).encode("utf-8")).hexdigest()
    return f"{CLAUDE_LIVE_KEYCHAIN_SERVICE}-{digest[:8]}"


#: navide.db key: the slot migration moved old copies to the Trash and the
#: main window has not said so yet.
SLOT_TRASH_NOTICE_KV_KEY = "credential-vault:slot-trash-notice"


def record_slot_trash_notice(db, *, now: int) -> None:
    db.kv_set(SLOT_TRASH_NOTICE_KV_KEY, {"pending": True}, now=now)


def take_slot_trash_notice(db, *, now: int) -> bool:
    """True exactly once after a migration trashed something; marked shown in
    the same call."""
    state = db.kv_get(SLOT_TRASH_NOTICE_KV_KEY)
    if not isinstance(state, dict) or not state.get("pending"):
        return False
    db.kv_set(SLOT_TRASH_NOTICE_KV_KEY, {"pending": False}, now=now)
    return True


@dataclass
class LiveCredentials:
    """A point-in-time credential snapshot for one agent.

    ``secret`` is the raw credential payload (JSON text) or ``None`` when
    logged out. ``account`` is claude's display-only ``oauthAccount`` object.
    """

    secret: str | None = None
    account: dict | None = None


class CredentialVault:
    def __init__(
        self,
        *,
        root: Path | None = None,
        real_home: Path | None = None,
        security_runner: SecurityRunner | None = None,
        platform: str | None = None,
        stores=None,
        home_owner: Callable[[str], str] | None = None,
        secret_tool_runner: SecretToolRunner | None = None,
        trash: Callable[[Path], None] | None = None,
        secret_store: bool | None = None,
    ) -> None:
        self._root = Path(canonical_path_str(root or default_profiles_root()))
        self._real_home = Path(real_home or Path.home())
        self._security = security_runner or _default_security_runner
        # Slot copies in the OS store: the packaged app only (see
        # ``is_packaged_production_app``). A vault given a platform (tests, tools)
        # is told explicitly or keeps the store on.
        if secret_store is None:
            secret_store = is_packaged_production_app() if platform is None else True
        self._secret_store_enabled = secret_store
        # Only a vault on the real platform looks for ``secret-tool`` itself:
        # one given a platform (tests, tools) uses the runner it was handed,
        # so no test can reach a real Secret Service.
        if (secret_store and secret_tool_runner is None and platform is None
                and sys.platform.startswith("linux")):
            found = _find_secret_tool()
            secret_tool_runner = _secret_tool_runner_for(found) if found else None
        self._secret_tool = secret_tool_runner
        self._secret_service_failed = False
        self._trash = trash or _default_trash
        self._platform = platform or sys.platform
        self._dev_web_secrets = _dev_web_secrets_dir()
        self._switch_locks: dict[str, asyncio.Lock] = {}
        self.stores = stores
        # ``CliProfilesStore.get_home_owner``: which slot's login lives in the
        # real home. None (tests, tools) = the built-in Default, as before.
        self.home_owner = home_owner

    def switch_lock(self, agent_key: str) -> asyncio.Lock:
        """Per-agent lock serializing credential swaps and opportunistic
        harvests against the shared OS credential locations (Keychain / files).
        Concurrent switches on the same agent — multiple windows, or a switch
        racing the usage poller's harvest — would otherwise interleave their
        capture/restore steps and clobber a slot (worst case: the ``__default__``
        original login). Acquire in the event loop before any ``switch``/
        ``harvest`` call. Kept on the instance so each test gets a fresh lock
        bound to its own event loop."""
        lock = self._switch_locks.get(agent_key)
        if lock is None:
            lock = asyncio.Lock()
            self._switch_locks[agent_key] = lock
        return lock

    # ---- locations ----

    @property
    def _is_macos(self) -> bool:
        return self._platform == "darwin"

    @property
    def _app_secrets_in_keychain(self) -> bool:
        """App secrets live in the Keychain on macOS, unless dev web mode's
        file vault is on; files everywhere else."""
        return self._is_macos and self._dev_web_secrets is None

    def slot_dir(self, agent_key: str, slot_id: str) -> Path:
        return self._root / agent_key / slot_id

    def _slot_service(self, agent_key: str, slot_id: str) -> str:
        return f"{_SLOT_SERVICE_PREFIX}{agent_key}-{slot_id}"

    # ---- non-claude slot secrets in the OS secret store ----

    def _slot_store(self) -> str:
        """Where a non-claude slot secret is kept: ``keychain`` (macOS),
        ``secret-service`` (Linux with ``secret-tool``) or ``file``. Always
        ``file`` outside the packaged app."""
        if not self._secret_store_enabled:
            return "file"
        if self._is_macos:
            return "keychain"
        if self._platform.startswith("linux") and self._secret_tool is not None:
            return "secret-service"
        return "file"

    def slot_secrets_in_plain_file(self) -> bool:
        """True where saved sign-ins are protected only by file permissions:
        Linux without a Secret Service, or one that refused a write. Windows
        files are DPAPI-encrypted and macOS uses the Keychain."""
        if not self._secret_store_enabled or not self._platform.startswith("linux"):
            return False
        return self._secret_tool is None or self._secret_service_failed

    def _slot_secret_path(self, agent_key: str, slot_id: str, slot_file: str | None = None) -> Path:
        return self.slot_dir(agent_key, slot_id) / (slot_file or _SLOT_FILES[agent_key])

    def _slot_store_marker(self, agent_key: str, slot_id: str) -> Path:
        path = self._slot_secret_path(agent_key, slot_id)
        return path.with_name(path.name + SLOT_STORE_MARKER_SUFFIX)

    def _secret_tool_attrs(self, service: str) -> list[str]:
        return ["application", _SECRET_TOOL_APP, "service", service]

    def _store_read(self, agent_key: str, slot_id: str) -> str | None:
        """The slot secret from the OS store; None when absent or unreadable
        (the caller then falls back to the file)."""
        service = self._slot_service(agent_key, slot_id)
        if self._slot_store() == "keychain":
            value = self._read_split_item(service)
        else:
            try:
                rc, out = self._secret_tool(["lookup", *self._secret_tool_attrs(service)], None)
            except Exception as err:  # noqa: BLE001
                log.warning("secret service read %s failed (%s)", service, type(err).__name__)
                return None
            value = out.rstrip("\n") if rc == 0 and out else None
        if value is None:
            return None
        decoded = _decode_slot_secret(value)
        if decoded is None:
            log.warning("secret store item %s is not readable", service)
        return decoded

    def _store_write(self, agent_key: str, slot_id: str, secret: str) -> bool:
        """Put the slot secret in the OS store. A Keychain failure raises (as
        claude's slot does); a Secret Service failure returns False so the
        caller keeps the file and the notice shows."""
        service = self._slot_service(agent_key, slot_id)
        value = _encode_slot_secret(secret)
        if self._slot_store() == "keychain":
            self._write_keychain_parts(service, value)
            return True
        try:
            rc, _ = self._secret_tool(
                ["store", f"--label={service}", *self._secret_tool_attrs(service)], value,
            )
        except Exception as err:  # noqa: BLE001
            log.warning("secret service write %s failed (%s)", service, type(err).__name__)
            rc = -1
        if rc != 0:
            self._secret_service_failed = True
            log.warning("secret service write %s failed; keeping a private file", service)
            return False
        return True

    @staticmethod
    def _parts_header(value: str | None) -> tuple[str, int] | None:
        if not value or not value.startswith(_SLOT_PARTS_PREFIX):
            return None
        gen, _, count = value[len(_SLOT_PARTS_PREFIX):].partition(":")
        return (gen, int(count)) if gen and count.isdigit() else None

    def _read_keychain_parts(self, service: str, header: str, *, strict: bool = False) -> str | None:
        parsed = self._parts_header(header)
        if parsed is None:
            return None
        gen, count = parsed
        parts = []
        for i in range(count):
            part = self._keychain_read(f"{service} part {gen}.{i}", strict=strict)
            if part is None:
                return None
            parts.append(part)
        return "".join(parts)

    def _delete_keychain_parts(self, service: str, header: str | None) -> None:
        parsed = self._parts_header(header)
        if parsed is not None:
            gen, count = parsed
            for i in range(count):
                self._keychain_delete(f"{service} part {gen}.{i}")

    def _read_split_item(self, service: str, *, strict: bool = False) -> str | None:
        """A Navide-owned Keychain item that may be split into parts."""
        value = self._keychain_read(service, strict=strict)
        if value is not None and value.startswith(_SLOT_PARTS_PREFIX):
            return self._read_keychain_parts(service, value, strict=strict)
        return value

    def _delete_split_item(self, service: str) -> None:
        self._delete_keychain_parts(service, self._keychain_read(service))
        self._keychain_delete(service)

    def _write_keychain_parts(self, service: str, value: str) -> None:
        """Write a slot value to its Keychain item, through ``security -i``
        only: a value too long for one line goes into part items first."""
        old = self._keychain_read(service)
        if len(value) <= _SLOT_PART_CHARS:
            self._keychain_write(service, value)
        else:
            gen = os.urandom(4).hex()
            chunks = [value[i:i + _SLOT_PART_CHARS] for i in range(0, len(value), _SLOT_PART_CHARS)]
            for i, chunk in enumerate(chunks):
                self._keychain_write(f"{service} part {gen}.{i}", chunk)
            self._keychain_write(service, f"{_SLOT_PARTS_PREFIX}{gen}:{len(chunks)}")
        self._delete_keychain_parts(service, old)

    def _store_delete(self, agent_key: str, slot_id: str) -> None:
        service = self._slot_service(agent_key, slot_id)
        if self._slot_store() == "keychain":
            self._delete_split_item(service)
            return
        try:
            self._secret_tool(["clear", *self._secret_tool_attrs(service)], None)
        except Exception as err:  # noqa: BLE001
            log.warning("secret service delete %s failed (%s)", service, type(err).__name__)

    def _trash_file(self, path: Path) -> bool:
        try:
            self._trash(path)
        except Exception as err:  # noqa: BLE001
            log.warning("could not move %s to the Trash (%s); left in place", path, type(err).__name__)
            return False
        return True

    def read_slot_document(
        self, agent_key: str, slot_id: str, slot_file: str | None = None
    ) -> str | None:
        """A non-claude slot's whole stored document: the OS store first, then
        a file not yet migrated (or written where no store exists). The one
        store-then-file slot read; ``slot_file`` names the file for a vendor
        that no longer declares one (a retired slot read once by a migration)."""
        if self._slot_store() != "file":
            value = self._store_read(agent_key, slot_id)
            if value is not None:
                return value
        return _read_private_text(self._slot_secret_path(agent_key, slot_id, slot_file))


    def slot_document_present(self, agent_key: str, slot_id: str) -> bool:
        """Whether a non-claude slot holds a stored document. Unlike
        ``read_slot_document``, raises when that cannot be told: the store
        refused the read, or what is there cannot be read. The caller must not
        take that for signed out."""
        kind = self._slot_store()
        if kind != "file":
            service = self._slot_service(agent_key, slot_id)
            if kind == "keychain":
                value = self._read_split_item(service, strict=True)
                lost = value is None and self._keychain_read(service, strict=True) is not None
            else:
                rc, out = self._secret_tool(["lookup", *self._secret_tool_attrs(service)], None)
                value = out.rstrip("\n") if rc == 0 and out else None
                # A lookup that fails answers like one that finds nothing.
                lost = value is None and self._slot_store_marker(agent_key, slot_id).exists()
            if lost or (value is not None and _decode_slot_secret(value) is None):
                raise RuntimeError("the stored sign-in could not be read")
            if value is not None:
                return True
        try:
            secret_files.read_private(self._slot_secret_path(agent_key, slot_id)).decode("utf-8")
        except FileNotFoundError:
            return False
        return True

    def discard_slot_document(
        self, agent_key: str, slot_id: str, slot_file: str | None = None
    ) -> bool:
        """Remove a slot's stored copy wherever it is: the OS store item is
        deleted and a file goes to the Trash (raises when the volume has no
        usable Trash; the file then stays). False when there was neither."""
        found = False
        if self._slot_store() != "file" and self._store_read(agent_key, slot_id) is not None:
            self._store_delete(agent_key, slot_id)
            found = True
        path = self._slot_secret_path(agent_key, slot_id, slot_file)
        path.with_name(path.name + SLOT_STORE_MARKER_SUFFIX).unlink(missing_ok=True)
        if path.is_file():
            self._trash(path)
            found = True
        return found

    def _write_slot_document(self, agent_key: str, slot_id: str, secret: str | None) -> None:
        path = self._slot_secret_path(agent_key, slot_id)
        marker = self._slot_store_marker(agent_key, slot_id)
        if secret is None:
            if self._slot_store() != "file":
                self._store_delete(agent_key, slot_id)
            path.unlink(missing_ok=True)
            marker.unlink(missing_ok=True)
            return
        if self._slot_store() != "file" and self._store_write(agent_key, slot_id, secret):
            _write_private(marker, self._slot_service(agent_key, slot_id))
            if path.exists():
                # An older copy from before the move; the store now wins.
                self._trash_file(path)
            return
        _write_private(path, secret)

    def migrate_slot_files_to_secret_store(self, agent_keys=None) -> int:
        """One-time move of non-claude slot files into the OS secret store.

        Each file is written to the store, read back and compared; only a
        verified copy sends the file to the Trash (never a permanent delete).
        A file that cannot be read, a store that refuses the write, or a store
        already holding a different value leaves the file where it is.
        Idempotent and safe to interrupt: a rerun finds the store already
        holding the same value and finishes the move. Deleted accounts'
        archives are not touched. Returns the number of files moved. Call
        inside each agent's ``switch_lock`` (see ``migrate_slot_secrets``)."""
        if self._slot_store() == "file":
            return 0
        moved = 0
        for agent_key in agent_keys if agent_keys is not None else list(_SLOT_FILES):
            if agent_key == "claude" or agent_key not in _SLOT_FILES:
                continue
            base = self._root / agent_key
            if not base.is_dir():
                continue
            for path in sorted(base.glob("*/" + _SLOT_FILES[agent_key])):
                slot_id = path.parent.name
                if ".deleted-" in slot_id or not path.is_file():
                    continue
                if self._migrate_slot_file(agent_key, slot_id, path):
                    moved += 1
        return moved

    def _migrate_slot_file(self, agent_key: str, slot_id: str, path: Path) -> bool:
        text = _read_private_text(path)
        if text is None:
            log.warning("slot migration: %s/%s file unreadable; left in place", agent_key, slot_id)
            return False
        stored = self._store_read(agent_key, slot_id)
        if stored is None:
            try:
                if not self._store_write(agent_key, slot_id, text):
                    return False
            except CredentialVaultError as err:
                log.warning("slot migration: %s/%s not moved: %s", agent_key, slot_id, err)
                return False
            stored = self._store_read(agent_key, slot_id)
        if stored != text:
            log.warning(
                "slot migration: %s/%s store copy differs or did not read back; file left in place",
                agent_key, slot_id,
            )
            return False
        _write_private(self._slot_store_marker(agent_key, slot_id), self._slot_service(agent_key, slot_id))
        return self._trash_file(path)

    async def migrate_slot_secrets(self) -> int:
        """Startup wrapper: ``migrate_slot_files_to_secret_store`` per agent,
        under that agent's ``switch_lock``. Never raises. Returns how many
        files went to the Trash."""
        total = 0
        if self._slot_store() == "file":
            return total
        for agent_key in list(_SLOT_FILES):
            if agent_key == "claude":
                continue
            try:
                async with self.switch_lock(agent_key):
                    moved = await vault_to_thread(
                        self.migrate_slot_files_to_secret_store, [agent_key]
                    )
                if moved:
                    total += moved
                    log.info("moved %d %s sign-in copies into the secret store", moved, agent_key)
            except Exception as err:  # noqa: BLE001
                log.warning("slot migration for %s failed: %s", agent_key, err)
        return total

    def require_store_mutation(self, agent_key: str) -> None:
        if self.stores is not None:
            self.stores.require_mutation(agent_key)

    def _live_file(self, agent_key: str) -> Path:
        if self.stores is not None and self.stores.enabled(agent_key):
            return self.stores.path(agent_key)
        spec = _cli_vendor_spec(agent_key)
        if spec is not None and spec.live_file_resolver is not None:
            try:
                return spec.live_file_resolver(self._real_home)
            except ValueError as err:
                # The vendor knows the layout in use cannot be swapped
                # (droid's per-directory key-file mode): say so, do nothing.
                raise CredentialVaultError(f"{agent_key}: {err}") from err
        if agent_key not in _LIVE_FILES:
            raise CredentialVaultError(f"{agent_key} has no live credential file on this platform")
        return self._real_home.joinpath(*_LIVE_FILES[agent_key])

    def _claude_config_json(self) -> Path:
        return self._real_home / ".claude.json"

    # ---- Keychain primitives (injectable runner; never the real Keychain
    # in tests) ----

    def _keychain_read(
        self, service: str, *, strict: bool = False, account: str | None = None
    ) -> str | None:
        """Read a generic-password item. A missing item (exit code 44 /
        "could not be found") is a legitimate signed-out state and returns
        None. Any other failure (locked keychain, denied access, timeout) is
        indistinguishable from signed-out, so with ``strict=True`` it raises
        instead — capture paths must never mistake a transient read failure
        for a logout and erase the slot. Read-only display paths keep the
        lax default (a transient failure shows as signed-out, harmless).
        ``account`` narrows the lookup to one account attribute — a vendor
        that keeps several logins under one service name (copilot) needs it,
        and a vendor sharing a generic service name (antigravity's "gemini")
        must not read another program's item."""
        args = ["find-generic-password", "-s", service]
        if account:
            args += ["-a", account]
        try:
            rc, out = self._security(args + ["-g"], None)
        except Exception as err:  # noqa: BLE001
            if strict:
                raise CredentialVaultError(
                    f"keychain read failed for {service!r}: {err}"
                ) from err
            log.warning("keychain read %s failed: %s", service, err)
            return None
        if rc != 0:
            if rc == 44 or "could not be found" in out:
                return None  # item does not exist: signed out
            if strict:
                lines = out.strip().splitlines()
                detail = lines[-1][:200] if lines else ""
                raise CredentialVaultError(
                    f"keychain read failed for {service!r} (rc {rc})"
                    + (f": {detail}" if detail else "")
                )
            log.warning("keychain read %s failed (rc %s)", service, rc)
            return None
        try:
            secret = _parse_security_password(out)
        except ValueError as err:
            # The message only, never the error: a decode error quotes bytes.
            if strict:
                raise CredentialVaultError(
                    f"keychain read failed for {service!r}: unparsable output"
                ) from err
            log.warning("keychain read %s failed: unparsable output", service)
            return None
        return secret or None

    def _keychain_write(
        self, service: str, secret: str, *, account: str | None = None,
        argv_hex_if_oversized: bool = False,
    ) -> None:
        # Refuse a multi-line payload BEFORE touching the item: `security -i`
        # parses one command per line, so it would store everything up to the
        # first newline and fail on the rest — leaving a truncated, unusable
        # credential behind (observed: an item reduced to "{").
        if "\n" in secret:
            raise CredentialVaultError(
                f"refusing to write a multi-line secret for {service!r}"
            )
        # -U updates in place when the item already exists. The account
        # attribute mirrors what the CLIs use (the login user name).
        # Interactive mode (-i) takes the command on stdin so the secret
        # never appears in the argv, which any local process can read via
        # the process table.
        account = account or getpass.getuser()
        command = " ".join(
            [
                "add-generic-password",
                "-U",
                "-a", _kc_quote(account),
                "-s", _kc_quote(service),
                "-w", _kc_quote(secret),
            ]
        )
        if len(command.encode("utf-8")) <= SECURITY_LINE_MAX_BYTES:
            rc, out = self._security(["-i"], command + "\n")
        elif not argv_hex_if_oversized:
            # `security -i` reads 4096-byte lines: a longer command runs its
            # first 4095 bytes as a whole one, storing a TRUNCATED secret, and
            # only then fails. The value never goes on the argv instead (any
            # local process can read the process table), so an oversized
            # write is refused before the item is touched. Navide's own slot
            # items split a long value over several items (``_store_write``).
            raise CredentialVaultError(
                f"keychain write refused for {service!r}: "
                f"{len(command.encode('utf-8'))}-byte value exceeds the security -i line limit"
            )
        else:
            # The two exceptions (commander decision, 2026-12-16, pending a
            # VM-verified Security.framework replacement): Claude Code's own
            # items, which it reads verbatim and so cannot be split — the live
            # item and an account dir's path-hashed item. Past the
            # `security -i` line the value goes on the argv, hex-encoded, as
            # Claude Code itself does for the same items. Only write_live's
            # claude branch and write_claude_login pass
            # ``argv_hex_if_oversized``.
            log.warning(
                "keychain write %s: %d-byte command exceeds the security -i "
                "line limit; using argv",
                service, len(command.encode("utf-8")),
            )
            try:
                rc, out = self._security(
                    [
                        "add-generic-password", "-U", "-a", account, "-s", service,
                        "-X", secret.encode("utf-8").hex(),
                    ],
                    None,
                )
            except Exception as err:  # noqa: BLE001
                # A TimeoutExpired carries the full argv, hex secret included:
                # never let it propagate, and `from None` keeps it out of any
                # logged traceback.
                raise CredentialVaultError(
                    f"keychain write failed for {service!r} "
                    f"({type(err).__name__})"
                ) from None
        if rc != 0:
            # Only `security`'s own error line ("security: ..."): on a failed
            # command it also echoes the command, and with it the secret.
            lines = out.strip().splitlines()
            detail = lines[-1][:200] if lines and lines[-1].startswith("security:") else ""
            raise CredentialVaultError(
                f"keychain write failed for {service!r} (security exited {rc})"
                + (f": {detail}" if detail else "")
            )

    def _keychain_delete(self, service: str, *, account: str | None = None) -> None:
        # A missing item is fine — deletion is idempotent.
        args = ["delete-generic-password", "-s", service]
        if account:
            args += ["-a", account]
        self._security(args, None)

    # ---- vendor adapters (declared on the spec, mechanics here) ----

    @staticmethod
    def _switch_spec(agent_key: str):
        spec = _cli_vendor_spec(agent_key)
        return spec.account_switch if spec is not None else None

    def _require_scope(self, agent_key: str, scope: str | None) -> str | None:
        """Validate a profile's provider ``scope`` against the vendor's
        declaration. A per-provider store demands one of its declared scopes
        — never an arbitrary client string, never a whole-file fallback that
        would carry other providers along; every other vendor takes none."""
        switch = self._switch_spec(agent_key)
        scopes = switch.scopes if switch is not None else ()
        if scopes:
            if scope is None and len(scopes) == 1:
                # One declared provider: a caller predating the scope field
                # (and every profile of that vendor) can only mean it.
                return scopes[0]
            if scope not in scopes:
                raise CredentialScopeError(
                    f"{agent_key} needs a provider scope from {list(scopes)}, got {scope!r}"
                )
            return scope
        if scope:
            raise CredentialScopeError(f"{agent_key} takes no provider scope, got {scope!r}")
        return None

    def _is_vendor_keychain(self, agent_key: str) -> bool:
        """True when this vendor's live secret is one or more macOS Keychain
        items declared on its spec (claude keeps its own branches)."""
        switch = self._switch_spec(agent_key)
        return (
            agent_key != "claude"
            and self._is_macos
            and switch is not None
            and switch.store == "keychain"
            and bool(switch.keychain_items)
        )

    def _read_vendor_keychain(self, agent_key: str, *, strict: bool) -> str | None:
        """Every declared item as one JSON payload ``{"keychain": {"<service>|<account>": secret}}``
        — the slot stores exactly this so a restore puts each item back where
        it came from. None when no item exists (signed out)."""
        switch = self._switch_spec(agent_key)
        found: dict[str, str] = {}
        for service, account in switch.keychain_items:
            value = self._keychain_read(service, strict=strict, account=account or None)
            if value is not None:
                found[f"{service}|{account}"] = value
        if not found:
            return None
        return json.dumps({"keychain": found}, separators=(",", ":"))

    def _write_vendor_keychain(self, agent_key: str, secret: str | None) -> None:
        switch = self._switch_spec(agent_key)
        items = _parse_json_dict(secret)
        stored = items.get("keychain") if items else None
        if secret is not None and not isinstance(stored, dict):
            raise CredentialVaultError(
                f"{agent_key} slot payload is not a keychain item map"
            )
        for service, account in switch.keychain_items:
            value = stored.get(f"{service}|{account}") if isinstance(stored, dict) else None
            if isinstance(value, str) and value:
                self._keychain_write(service, value, account=account or None)
            else:
                self._keychain_delete(service, account=account or None)

    def _extract(self, agent_key: str, document: str | None, scope: str) -> str | None:
        switch = self._switch_spec(agent_key)
        try:
            return switch.extract(document, scope)
        except Exception as err:  # noqa: BLE001 — a vendor bug must not look like a logout
            raise CredentialVaultError(f"{agent_key} credential extract failed: {err}") from err

    def _merge(self, agent_key: str, document: str | None, scope: str, portion: str | None) -> str:
        switch = self._switch_spec(agent_key)
        try:
            merged = switch.merge(document, scope, portion)
        except Exception as err:  # noqa: BLE001
            raise CredentialVaultError(f"{agent_key} credential merge failed: {err}") from err
        if not isinstance(merged, str):
            raise CredentialVaultError(f"{agent_key} credential merge returned no document")
        return merged

    # ---- live credentials ----

    def read_live(
        self, agent_key: str, *, strict: bool = False, scope: str | None = None
    ) -> LiveCredentials:
        """``strict=True`` raises on a transient Keychain failure instead of
        reporting signed-out — required on capture paths (see _keychain_read).
        ``scope`` selects one provider entry of a per-provider store (see
        ``_require_scope``); the secret is then that entry alone."""
        if agent_key == "claude":
            secret = (
                self._keychain_read(CLAUDE_LIVE_KEYCHAIN_SERVICE, strict=strict)
                if self._is_macos else None
            )
            if secret is None:
                secret = _read_text(self._live_file("claude"))
            return LiveCredentials(secret=secret, account=self._read_live_oauth_account())
        scope = self._require_scope(agent_key, scope)
        if self._is_vendor_keychain(agent_key):
            return LiveCredentials(secret=self._read_vendor_keychain(agent_key, strict=strict))
        document = _read_text(self._live_file(agent_key))
        if scope is not None:
            return LiveCredentials(secret=self._extract(agent_key, document, scope))
        return LiveCredentials(secret=document)

    def write_live(
        self, agent_key: str, creds: LiveCredentials, *, scope: str | None = None
    ) -> None:
        self.require_store_mutation(agent_key)
        if agent_key == "claude":
            if creds.secret is None:
                if self._is_macos:
                    self._keychain_delete(CLAUDE_LIVE_KEYCHAIN_SERVICE)
                self._live_file("claude").unlink(missing_ok=True)
            elif self._is_macos:
                # Sole caller allowed the argv fallback (see _keychain_write).
                self._keychain_write(
                    CLAUDE_LIVE_KEYCHAIN_SERVICE, creds.secret, argv_hex_if_oversized=True
                )
                # Stale file credentials would shadow-report the old account.
                self._live_file("claude").unlink(missing_ok=True)
            else:
                _write_live_file(self._live_file("claude"), creds.secret)
            self._write_live_oauth_account(creds.account)
            return
        scope = self._require_scope(agent_key, scope)
        if self._is_vendor_keychain(agent_key):
            self._write_vendor_keychain(agent_key, creds.secret)
            return
        if scope is not None:
            # Targeted rewrite: only this provider's entry changes; the rest
            # of the CLI's document (other providers, settings, comments) is
            # carried through by the vendor's ``merge``.
            path = self._live_file(agent_key)
            merged = self._merge(agent_key, _read_text(path), scope, creds.secret)
            switch = self._switch_spec(agent_key)
            companions: tuple[tuple[Path, str | None], ...] = ()
            if switch is not None and switch.companion_writes is not None:
                # Derived before anything is written: a refusal here (mcode's
                # region guard) leaves the live store exactly as it was.
                try:
                    companions = switch.companion_writes(path, merged, scope)
                except Exception as err:  # noqa: BLE001
                    raise CredentialVaultError(
                        f"{agent_key} companion credential files failed: {err}"
                    ) from err
            _write_live_file(path, merged)
            for companion_path, text in companions:
                if text is None:
                    companion_path.unlink(missing_ok=True)
                else:
                    _write_live_file(companion_path, text)
            return
        if creds.secret is None:
            self._live_file(agent_key).unlink(missing_ok=True)
        else:
            _write_live_file(self._live_file(agent_key), creds.secret)

    def clear_live(self, agent_key: str, *, scope: str | None = None) -> None:
        self.write_live(agent_key, LiveCredentials(), scope=scope)

    # ---- app secrets (not tied to a CLI vendor or an account slot) ----

    def _app_secret_suffix(self) -> str:
        """`@<digest>` for a backend running beside the shipped install, else "".

        Keyed on the **data directory**, which is the thing that actually makes
        two backends separate: ``AGENT_TEAM_DATA_DIR`` is what the dev launcher
        sets, and what a packaged build under test is given.

        This used to be keyed on ``self._root``, the CLI-profiles root — and
        that root is ``~/.navide/cli-profiles`` for every process, because
        nothing passes one (``app.py`` constructs ``CredentialVault()`` with no
        argument) and it is not derived from the data directory. So the branch
        was unreachable: a dev backend and the installed app computed the same
        service name, exactly what the docstring said it had fixed. Two runs
        with different ``AGENT_TEAM_DATA_DIR`` values are now the test.

        What that cost, on this machine, on 2026-09-05: a packaged backend
        started a few times for release checks wrote the shared
        ``navide-device-trust`` entry under its own code signature; the Keychain
        ACL followed the writer, the dev backend could no longer read the item
        it could still see, and the trust store failed closed with every pairing
        gone.

        The default install keeps the unsuffixed name. That is the whole reason
        for the branch: suffixing unconditionally would be tidier and would sign
        out every shipped install exactly once, to fix a collision only a second
        data directory can cause.
        """
        current = canonical_path_str(app_data_dir())
        if current == canonical_path_str(default_app_data_dir()):
            return ""
        return "@" + hashlib.sha256(current.encode("utf-8")).hexdigest()[:8]

    def app_secret_path(self, name: str) -> Path:
        """The file fallback, isolated the same way and for the same reason.

        Isolating only the Keychain would leave two backends sharing this file:
        it is read whenever the Keychain has no answer, and it is the whole
        story on a platform that has no Keychain.
        """
        if self._dev_web_secrets is not None:
            from . import dev_web_vault
            return dev_web_vault.secret_path(self._dev_web_secrets, _filename_for(name))
        return self._root / (_APP_SECRET_DIRNAME + self._app_secret_suffix()) / _filename_for(name)

    def app_secret_service(self, name: str) -> str:
        """Keychain service for a backend-owned secret, per data directory."""
        return _APP_SECRET_SERVICE_PREFIX + name + self._app_secret_suffix()

    def read_app_secret(self, name: str) -> str | None:
        """Read a backend-owned secret, or None when it was never stored.

        **Strict, and on macOS the file is not a fallback.** Both halves of that
        sentence were the other way round, and together they made one hole.

        Strict, because a locked keychain, a dismissed authorisation dialog and
        a ``security`` timeout all used to come back as ``None`` — the same
        answer as "never stored". A caller cannot tell those apart and the two
        demand opposite responses: one is "wait and try again", the other is
        "this machine has nothing". The two misreadings do not cost the same
        either, which is what settles the direction: reading a transient failure
        as "nothing" sends a caller down a path that erases real state, while
        reading a genuine absence as a failure costs one retry. Anything that is
        not an unambiguous "no such item" is therefore a failure.

        And on macOS the file is not consulted at all, because on macOS the file
        is never *written*: ``write_app_secret`` deletes it after every Keychain
        write, precisely so a leftover cannot shadow the real item. A file
        present on this platform is therefore a leftover from another one or
        something somebody put there — never content this program authenticated.
        Reading it was the only thing giving it any authority.
        """
        if self._app_secrets_in_keychain:
            return self._keychain_read(self.app_secret_service(name), strict=True)
        return _read_private_text(self.app_secret_path(name))

    def write_app_secret(self, name: str, secret: str | None) -> None:
        """Store *secret*, or erase it when None. ``_keychain_write`` refuses a
        multi-line payload, so a caller serialising JSON must keep it on one
        line."""
        if secret is None:
            if self._app_secrets_in_keychain:
                self._keychain_delete(self.app_secret_service(name))
            self.app_secret_path(name).unlink(missing_ok=True)
            return
        if self._app_secrets_in_keychain:
            self._keychain_write(self.app_secret_service(name), secret)
            # A leftover file from a run on another platform would shadow the
            # Keychain item on the next read.
            self.app_secret_path(name).unlink(missing_ok=True)
        else:
            _write_private(self.app_secret_path(name), secret)

    def _read_live_oauth_account(self, *, strict: bool = False) -> dict | None:
        raw = _read_text(self._claude_config_json())
        if raw is None:
            return None
        try:
            data = json.loads(raw)
        except ValueError:
            if strict:
                raise
            return None
        account = data.get("oauthAccount") if isinstance(data, dict) else None
        return account if isinstance(account, dict) else None

    def _write_live_oauth_account(self, account: dict | None) -> None:
        """Set/remove the top-level ``oauthAccount`` in ``~/.claude.json``,
        preserving every other key. Written atomically (same-directory tmp
        file + ``os.replace``, keeping the original file's mode) — this file
        is the user's whole Claude config, and a crash or full disk mid-write
        must never corrupt it."""
        path = self._claude_config_json()
        raw = _read_text(path)
        try:
            data = json.loads(raw) if raw is not None else {}
        except ValueError:
            log.warning("%s is not valid JSON; leaving oauthAccount untouched", path)
            return
        if not isinstance(data, dict):
            return
        if account is None:
            if "oauthAccount" not in data:
                return
            data.pop("oauthAccount")
        else:
            data["oauthAccount"] = account
        tmp = path.with_name(path.name + ".tmp")
        try:
            mode = path.stat().st_mode & 0o777
        except OSError:
            mode = None
        try:
            tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            if mode is not None:
                os.chmod(tmp, mode)
            os.replace(tmp, path)
        except OSError as err:
            tmp.unlink(missing_ok=True)
            raise CredentialVaultError(f"cannot update {path}: {err}") from err

    # ---- slots ----

    def read_slot(
        self, agent_key: str, slot_id: str, *, scope: str | None = None
    ) -> LiveCredentials:
        slot = self.slot_dir(agent_key, slot_id)
        if agent_key == "claude" and self.claude_single_login():
            # One login per account: the "slot" is that login, wherever the
            # account's CLI keeps it. Navide holds no copy of its own.
            return self.read_claude_login(slot_id)
        if agent_key in ACCOUNT_HOME_AGENTS and self._account_home_routes(agent_key, slot_id):
            # Same for codex / kimi: the account's own config home.
            return self.read_account_home(agent_key, slot_id)
        if agent_key == "claude":
            if self._is_macos:
                secret = self._read_split_item(self._slot_service(agent_key, slot_id))
            else:
                secret = _read_private_text(slot / _SLOT_FILES["claude"])
            account_raw = _read_private_text(slot / _OAUTH_ACCOUNT_SLOT_FILE)
            account = None
            if account_raw is not None:
                try:
                    parsed = json.loads(account_raw)
                    account = parsed if isinstance(parsed, dict) else None
                except ValueError:
                    account = None
            return LiveCredentials(secret=secret, account=account)
        scope = self._require_scope(agent_key, scope)
        stored = self.read_slot_document(agent_key, slot_id)
        if scope is not None:
            # A per-provider slot document has the vendor's own shape, one
            # key per scope, so the reserved ``__default__`` slot can park
            # several providers side by side without one overwriting another.
            return LiveCredentials(secret=self._extract(agent_key, stored, scope))
        return LiveCredentials(secret=stored)

    def _claude_profile_home_secret(self, slot_id: str) -> str | None:
        """The credential a managed claude profile's own persistent home holds
        — the copy a running CLI refreshes in place. None when the home has
        none (no pane has run for this profile yet)."""
        home = self.profile_home_path("claude", slot_id)
        return (
            self._keychain_read(legacy_claude_keychain_service(home))
            if self._is_macos
            else _read_text(home / ".credentials.json")
        )

    def resolve_claude_credentials(
        self, slot_id: str, *, active: bool
    ) -> LiveCredentials:
        """Read the credential a Claude account currently uses: the active
        account owns the live location, a parked account its slot snapshot.
        Read-only: never captures, restores, switches, or writes credentials.
        """
        if self.claude_single_login():
            return self.read_claude_login(slot_id)
        return self.read_live("claude") if active else self.read_slot("claude", slot_id)

    def write_slot(
        self,
        agent_key: str,
        slot_id: str,
        creds: LiveCredentials,
        *,
        scope: str | None = None,
    ) -> None:
        slot = self.slot_dir(agent_key, slot_id)
        if agent_key == "claude" and self.claude_single_login():
            # No Navide copy of a claude login exists any more: Claude Code
            # keeps the account's one login in its own dir. A caller still
            # mirroring into a slot (switch capture, harvests) changes nothing.
            log.info("claude slot %s is not written: one login per account", slot_id)
            return
        if agent_key in ACCOUNT_HOME_AGENTS and self._account_home_routes(agent_key, slot_id):
            # The account's CLI keeps its one login in the account home.
            log.info("%s slot %s is not written: one login per account", agent_key, slot_id)
            return
        if agent_key == "claude":
            # A wiped credential holds no token to store, and writing it would
            # replace the account's only surviving refresh token with empty
            # strings (see ``_claude_credential_is_wiped``). Every path that
            # mirrors a credential into a slot — switch capture, login-home and
            # legacy-home harvest, startup promotion — funnels through here, so
            # the guard lives here rather than at each call site. The stored
            # secret is left as it is; the display-only account still updates.
            # An explicit ``None`` keeps clearing the slot: that is a real
            # sign-out, not a wipe.
            wiped = _claude_credential_is_wiped(creds.secret)
            if wiped:
                log.warning(
                    "refusing to store a wiped claude credential in slot %s; "
                    "keeping the one already stored", slot_id,
                )
            if self._is_macos:
                service = self._slot_service(agent_key, slot_id)
                if creds.secret is None:
                    self._delete_split_item(service)
                elif not wiped:
                    # Navide's own item: a long login is split over parts,
                    # never put on the argv.
                    self._write_keychain_parts(service, creds.secret)
            elif creds.secret is None:
                (slot / _SLOT_FILES["claude"]).unlink(missing_ok=True)
            elif not wiped:
                _write_private(slot / _SLOT_FILES["claude"], creds.secret)
            account_file = slot / _OAUTH_ACCOUNT_SLOT_FILE
            if creds.account is None:
                account_file.unlink(missing_ok=True)
            else:
                _write_private(account_file, json.dumps(creds.account, indent=2))
            return
        scope = self._require_scope(agent_key, scope)
        if scope is not None:
            merged = self._merge(
                agent_key, self.read_slot_document(agent_key, slot_id), scope, creds.secret
            )
            self._write_slot_document(agent_key, slot_id, merged)
            return
        self._write_slot_document(agent_key, slot_id, creds.secret)

    def slot_is_empty(
        self, agent_key: str, slot_id: str, *, scope: str | None = None
    ) -> bool:
        return self.read_slot(agent_key, slot_id, scope=scope).secret is None

    def slot_account(self, agent_key: str, slot_id: str) -> dict | None:
        """The slot's display-only account info (claude's ``oauthAccount``)."""
        return self.read_slot(agent_key, slot_id).account

    def live_account(self, agent_key: str, *, strict: bool = False) -> dict | None:
        """The live display-only account info — claude's ``oauthAccount`` in
        ``~/.claude.json``, read WITHOUT touching the Keychain. The credential
        watcher re-reads this on every write to that file (Claude Code rewrites
        it constantly), and telling one account from another needs no secret.
        None for the other agents, which have no such block. ``strict=True``
        raises on unparsable JSON (a file caught mid-write) instead of reading
        it as signed out."""
        return self._read_live_oauth_account(strict=strict) if agent_key == "claude" else None

    def identity(
        self,
        agent_key: str,
        slot_id: str | None = None,
        *,
        scope: str | None = None,
        strict: bool = False,
    ) -> dict:
        """Display-only identity for one account slot (``slot_id=None`` = the
        live state, i.e. the currently active account). ``signedIn`` reflects
        whether an actual credential secret exists — a claude blob Claude Code
        wiped in place carries none, so it does not count (see
        ``_claude_credential_is_wiped``). claude's ``oauthAccount`` email is
        display-only (a long-lived-token login carries no oauthAccount but is
        still signed in). Reads files — plus, for
        claude on macOS, the Keychain — so call off the event loop.
        Returns ``{"email": str | None, "signedIn": bool}``; never raises unless
        ``strict=True``, which surfaces a failed read (a transient Keychain
        failure included) instead of reporting it as signed out."""
        try:
            if agent_key == "claude":
                # The active row reads the live state (~/.claude.json account
                # + live secret), a parked row its slot snapshot.
                base = (
                    self.read_live("claude", strict=strict) if slot_id is None
                    else self.read_slot("claude", slot_id)
                )
                email = (
                    base.account.get("emailAddress")
                    if isinstance(base.account, dict) else None
                )
                email = email if isinstance(email, str) and email else None
                signed_in = (
                    base.secret is not None
                    and not _claude_credential_is_wiped(base.secret)
                )
                return {"email": email, "signedIn": signed_in}
            spec = _cli_vendor_spec(agent_key)
            switch = spec.account_switch if spec is not None else None
            if scope is None and switch is not None and len(switch.scopes) > 1:
                # The CLI as a whole (no provider named): signed in when ANY
                # declared provider entry holds a credential. The scoped
                # answer is what the accounts UI and the switch use; this one
                # keeps the spawn-time "signed out" advisory honest.
                return {
                    "email": None,
                    "signedIn": any(
                        self.identity(agent_key, slot_id, scope=candidate, strict=strict)["signedIn"]
                        for candidate in switch.scopes
                    ),
                }
            if slot_id is None:
                secret = self.read_live(agent_key, strict=strict, scope=scope).secret
            else:
                secret = self.read_slot(agent_key, slot_id, scope=scope).secret
            if spec is not None and spec.identity_from_secret is not None:
                return spec.identity_from_secret(secret)
            # kimi (and any future agent without an identity field): presence
            # of a token is all we can show.
            data = _parse_json_dict(secret)
            return {"email": None, "signedIn": bool(data and data.get("access_token"))}
        except Exception:  # noqa: BLE001 — identity is display-only, never fatal
            if strict:
                raise
            return {"email": None, "signedIn": False}

    # ---- account switching ----

    def capture(
        self, agent_key: str, slot_id: str, *, scope: str | None = None
    ) -> LiveCredentials:
        """Mirror the live credential state — the credentials ``slot_id``
        currently runs on — into the slot (a logged-out state empties the
        slot). Returns the snapshot. Reads strictly: a transient Keychain
        failure aborts BEFORE any slot is written — emptying the slot on a
        misread would lose the account's token globally. A claude credential
        whose tokens Claude Code wiped in place leaves the slot's stored secret
        alone (``write_slot``); the returned snapshot still mirrors the live
        state so callers can roll it back."""
        self.require_store_mutation(agent_key)
        creds = self.read_live(agent_key, strict=True, scope=scope)
        pending = self._sign_in_pending_live_marker(agent_key, slot_id)
        if (
            agent_key == "claude"
            and pending.exists()
            and _is_older_login_of_same_account(
                creds, self.read_slot(agent_key, slot_id, scope=scope)
            )
        ):
            # The slot holds a sign-in through Navide that never reached live
            # (e.g. its restore failed), and live still runs on this account's
            # older token: keep the newer one. Only in that window — outside
            # it live is the account's current token, whatever its expiry.
            return creds
        self.write_slot(agent_key, slot_id, creds, scope=scope)
        pending.unlink(missing_ok=True)
        return creds

    def restore(self, agent_key: str, slot_id: str, *, scope: str | None = None) -> None:
        """Make ``slot_id`` the active account: its slot content becomes the
        live credentials, and an empty slot clears them (the CLI then prompts
        a fresh login). A claude account never moves its login into the live
        location once each account keeps its own (``claude_single_login``):
        a no-op, so a switch cannot overwrite the home owner's login."""
        if agent_key == "claude" and self.claude_single_login():
            log.info("claude login of %s not restored to live: one login per account", slot_id)
            return
        if self.account_home_single_login(agent_key):
            log.info("%s login of %s not restored to live: one login per account", agent_key, slot_id)
            return
        self.refuse_dev_live_switch(agent_key)
        self.write_live(agent_key, self.read_slot(agent_key, slot_id, scope=scope), scope=scope)
        self._sign_in_pending_live_marker(agent_key, slot_id).unlink(missing_ok=True)

    def _api_key_slot_marker(self, agent_key: str, slot_id: str) -> Path:
        return self.slot_dir(agent_key, slot_id) / ".api-key"

    def mark_api_key_slot(self, agent_key: str, slot_id: str) -> None:
        """Record that this claude slot belongs to an API key account. It holds
        no login, so restoring it would clear the live login."""
        marker = self._api_key_slot_marker(agent_key, slot_id)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.touch()

    def is_api_key_slot(self, agent_key: str, slot_id: str | None) -> bool:
        return (
            agent_key == "claude" and bool(slot_id)
            and self._api_key_slot_marker(agent_key, str(slot_id)).exists()
        )

    def _sign_in_pending_live_marker(self, agent_key: str, slot_id: str) -> Path:
        """Set while a claude sign-in harvested into the slot has not been
        restored to live; ``capture`` keeps it over an older live token of the
        same account until then."""
        return self.slot_dir(agent_key, slot_id) / ".sign-in-pending-live"

    def move_sign_in_pending_live(self, agent_key: str, from_slot_id: str, to_slot_id: str) -> None:
        """Carry a pending-live sign-in marker along with the sign-in when it
        is folded into another slot; the source keeps none."""
        source = self._sign_in_pending_live_marker(agent_key, from_slot_id)
        if not source.exists():
            return
        target = self._sign_in_pending_live_marker(agent_key, to_slot_id)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.touch()
        source.unlink(missing_ok=True)

    def switch(
        self,
        agent_key: str,
        from_slot_id: str,
        to_slot_id: str,
        *,
        scope: str | None = None,
    ) -> None:
        """Atomically capture the outgoing account into ``from_slot_id`` and
        bring ``to_slot_id`` live. On a restore failure the captured snapshot is
        written back so the live state is never lost. ``scope`` (per-provider
        stores) names the one provider entry both sides of the swap touch."""
        if self.is_api_key_slot(agent_key, from_slot_id) or self.is_api_key_slot(agent_key, to_slot_id):
            raise CredentialVaultError("a claude API key account is never swapped into the live login")
        if not (agent_key == "claude" and self.claude_single_login()):
            self.refuse_dev_live_switch(agent_key)
        outgoing = self.capture(agent_key, from_slot_id, scope=scope)
        try:
            self.restore(agent_key, to_slot_id, scope=scope)
        except Exception as err:
            try:
                self.write_live(agent_key, outgoing, scope=scope)
            except Exception as rollback_err:  # noqa: BLE001
                log.error(
                    "credential rollback for %s failed after restore error: %s",
                    agent_key, rollback_err,
                )
            raise CredentialVaultError(
                f"switching {agent_key} credentials failed: {err}"
            ) from err

    def refuse_dev_live_switch(self, agent_key: str) -> None:
        """A source checkout, dev web or isolated backend never rewrites the
        user's real live login (``~/.codex/auth.json``, ``~/.kimi-code``, …):
        the installed app and the CLI itself run on it, and the slot copies a
        dev backend would swap in can be stale (the installed app keeps them
        in the OS secret store, which a dev backend does not read). Raises
        before anything is read or written; the packaged app is unaffected."""
        if is_packaged_production_app():
            return
        try:
            live = Path(canonical_path_str(self._live_file(agent_key)))
        except CredentialVaultError:
            return
        home = Path(canonical_path_str(Path.home()))
        if live == home or home in live.parents:
            raise CredentialVaultError(
                f"a development or isolated backend does not switch {agent_key} accounts: "
                f"it would rewrite {live}, the login the installed app and the CLI use; "
                "switch accounts in the installed app"
            )

    def harvest(self, agent_key: str, slot_id: str, *, scope: str | None = None) -> bool:
        """Opportunistically fill an EMPTY slot from the live credentials the
        account currently runs on (the user just logged in inside a pane).
        No-op when the slot already holds a secret or nothing is signed in — a
        claude credential whose tokens were wiped counts as nothing.
        Returns True when something was harvested."""
        self.require_store_mutation(agent_key)
        if agent_key == "claude" and self.claude_single_login():
            return False
        if self.account_home_single_login(agent_key):
            return False
        if not self.slot_is_empty(agent_key, slot_id, scope=scope):
            return False
        creds = self.read_live(agent_key, scope=scope)
        if creds.secret is None:
            return False
        if agent_key == "claude" and _claude_credential_is_wiped(creds.secret):
            return False
        self.write_slot(agent_key, slot_id, creds, scope=scope)
        return True

    def delete_slot_secrets(self, agent_key: str, slot_id: str) -> None:
        """Cleanup for a profile deletion: remove the secrets the store's
        archive-by-rename cannot carry, plus any pending login home. The store
        keeps file-based slot secrets inside the renamed slot directory, but
        claude's macOS slot Keychain item (and a claude login home's
        path-hashed item) would be stranded forever. Idempotent; call inside
        ``switch_lock(agent_key)`` BEFORE the store renames the slot dir."""
        home = self.login_home_path(agent_key, slot_id)
        if home.is_dir():
            if agent_key == "claude" and self._is_macos:
                self._keychain_delete(legacy_claude_keychain_service(home))
            shutil.rmtree(home, ignore_errors=True)
        if not self._login_isolated(agent_key) and self.login_pending(agent_key, slot_id):
            # Deleting a profile mid-sign-in: whatever the CLI wrote into the
            # live store belongs to the account being deleted, and the one
            # that was active before must come back — otherwise the next
            # switch would capture the deleted login into the active slot.
            try:
                self.discard_pending_login(agent_key, slot_id)
            except CredentialVaultError as err:
                log.warning("restoring the pre-login %s credential failed: %s", agent_key, err)
        self._drop_pre_login_snapshot(agent_key, slot_id)
        if agent_key != "claude" and agent_key in _SLOT_FILES and self._slot_store() != "file":
            # The archived slot dir cannot carry a secret-store item.
            self._store_delete(agent_key, slot_id)
        if agent_key == "claude":
            if self._is_macos:
                self._delete_split_item(self._slot_service(agent_key, slot_id))
                if slot_id != DEFAULT_SLOT_ID:
                    # The account's own config-dir login is a Keychain item
                    # named after the dir; once the slot dir is archived by
                    # rename nothing can reach it, so it goes with the account.
                    self._keychain_delete(
                        legacy_claude_keychain_service(self.account_dir_path(slot_id))
                    )
            (self.slot_dir(agent_key, slot_id) / _OAUTH_ACCOUNT_SLOT_FILE).unlink(
                missing_ok=True
            )

    def harvest_legacy_claude_home(self, slot_id: str, legacy_home: Path) -> bool:
        """Capture a legacy CLAUDE_CONFIG_DIR home's credentials into a slot.

        Under CLAUDE_CONFIG_DIR isolation, Claude Code stored the secret in a
        Keychain item whose service is suffixed with a hash of the config-dir
        path (see ``legacy_claude_keychain_service``); the non-macOS fallback
        is ``<home>/.credentials.json``. Display info comes from the legacy
        home's own ``.claude.json``. Returns True when a secret was captured —
        a home whose tokens Claude Code wiped counts as having none, so the
        caller leaves it in place instead of reporting a successful capture.
        """
        secret = None
        if self._is_macos:
            secret = self._keychain_read(legacy_claude_keychain_service(legacy_home))
        if secret is None:
            secret = _read_text(legacy_home / ".credentials.json")
        account = None
        raw = _read_text(legacy_home / ".claude.json")
        if raw is not None:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict) and isinstance(parsed.get("oauthAccount"), dict):
                    account = parsed["oauthAccount"]
            except ValueError:
                pass
        if secret is None or _claude_credential_is_wiped(secret):
            return False
        self.write_slot("claude", slot_id, LiveCredentials(secret=secret, account=account))
        if self._is_macos:
            # The slot owns the credential now; the legacy item would strand
            # a token copy in the Keychain forever (its config dir is archived
            # and no CLI reads it again). Deletion is idempotent.
            self._keychain_delete(legacy_claude_keychain_service(legacy_home))
        return True

    # ---- isolated login homes ----

    def login_home_path(self, agent_key: str, slot_id: str) -> Path:
        return self.slot_dir(agent_key, slot_id) / LOGIN_HOME_DIRNAME

    def _refresh_grok_login_shim(self, login_home: Path) -> Path:
        """Build/refresh the HOME shim for a grok login pane (shim lives one
        level in, at ``<login_home>/home``)."""
        return self._populate_grok_shim(login_home / "home")

    def _populate_grok_shim(self, shim: Path) -> Path:
        """Build/refresh a grok HOME shim at ``shim``.

        The shim mirrors every top-level entry of the real home via symlink so
        the CLI (and the pane's login shell) still sees the user's shell
        config, except ``.grok`` which is a real directory inside the shim —
        that's where grok keeps its credentials. Refreshing on every spawn
        picks up new real-home entries and drops dangling symlinks (ported from
        the pre-refactor ``refresh_grok_home_shim``)."""
        shim.mkdir(parents=True, exist_ok=True)
        (shim / ".grok").mkdir(exist_ok=True)
        # ``.grok`` stays a real dir (it holds the isolated ``auth.json``), but
        # the session database is shared: symlink grok.db (+ its sqlite -wal /
        # -shm sidecars) back to the real ~/.grok so sessions follow the user,
        # not the account.
        real_grok = self._real_home / ".grok"
        for name in ("grok.db", "grok.db-wal", "grok.db-shm"):
            self._link_shared(shim / ".grok" / name, real_grok / name, is_dir=False)
        try:
            for entry in shim.iterdir():
                if entry.is_symlink() and not entry.exists():
                    entry.unlink(missing_ok=True)
        except OSError as err:
            log.warning("grok shim cleanup in %s failed: %s", shim, err)
        try:
            real_entries = list(self._real_home.iterdir())
        except OSError as err:
            log.warning("cannot list real home %s for grok shim: %s", self._real_home, err)
            real_entries = []
        for src in real_entries:
            if src.name == ".grok":
                continue
            dst = shim / src.name
            if dst.exists() or dst.is_symlink():
                continue
            try:
                dst.symlink_to(src, target_is_directory=src.is_dir())
            except OSError as err:
                log.warning("grok shim symlink %s -> %s failed: %s", dst, src, err)
        return shim

    def _login_isolated(self, agent_key: str) -> bool:
        """Does a login pane of this CLI get its own credential store?"""
        if agent_key in ("claude", "grok"):
            return True
        spec = _cli_vendor_spec(agent_key)
        return spec is not None and spec.login_home_env is not None

    def _pre_login_snapshot_path(self, agent_key: str, slot_id: str) -> Path:
        return self.slot_dir(agent_key, slot_id) / _PRE_LOGIN_SNAPSHOT_FILE

    def _drop_pre_login_snapshot(self, agent_key: str, slot_id: str) -> None:
        """The sign-in finished or was cancelled: the snapshot goes to the
        Trash, never a permanent delete. Where the Trash refuses it, the
        sign-in still ends — the file is renamed out of the "pending" name —
        and ``trash_leftover_pre_login_snapshots`` retries at the next start."""
        path = self._pre_login_snapshot_path(agent_key, slot_id)
        if not path.is_file() or self._trash_file(path):
            return
        try:
            os.replace(path, path.with_name(path.name + _TRASH_PENDING_SUFFIX))
        except OSError as err:
            log.warning("could not set aside %s (%s)", path, type(err).__name__)

    def trash_leftover_pre_login_snapshots(self) -> int:
        """Startup retry: pre-login snapshots set aside because the Trash
        refused them go to the Trash now. Returns how many went."""
        moved = 0
        if not self._root.is_dir():
            return moved
        for path in sorted(self._root.glob("*/*/" + _PRE_LOGIN_SNAPSHOT_FILE + _TRASH_PENDING_SUFFIX)):
            if path.is_file() and self._trash_file(path):
                moved += 1
        return moved

    def login_pending(self, agent_key: str, slot_id: str) -> bool:
        """Is a sign-in for this profile started and not yet harvested? True
        for an isolated login home that still exists, and for a non-isolated
        login whose pre-login snapshot is still held. The handlers' "login in
        progress" guards must ask this, not ``login_home_path().is_dir()``,
        or a CLI without isolation is switchable mid-sign-in."""
        if self._login_isolated(agent_key):
            return self.login_home_path(agent_key, slot_id).is_dir()
        return self._pre_login_snapshot_path(agent_key, slot_id).is_file()

    def discard_pending_login(
        self, agent_key: str, slot_id: str, *, scope: str | None = None
    ) -> bool:
        """End a sign-in that was cancelled, failed or timed out. A completed
        write is still parked (never lost), the pre-login credential is put
        back, and the pending marker is removed. Returns True when a
        credential was parked. Isolated logins keep their home for the
        ordinary harvest; only the non-isolated kind needs this."""
        if self._login_isolated(agent_key):
            return False
        parked = self.harvest_login_home(agent_key, slot_id, scope=scope)
        self._drop_pre_login_snapshot(agent_key, slot_id)
        return parked

    def _pre_login_snapshot(self, agent_key: str, slot_id: str) -> tuple[bool, str | None, str | None]:
        """``(present, secret, scope)`` of the snapshot a non-isolated login
        holds; ``present`` False when there is none."""
        raw = _read_private_text(self._pre_login_snapshot_path(agent_key, slot_id))
        data = _parse_json_dict(raw)
        if data is None or "secret" not in data:
            return False, None, None
        secret = data.get("secret")
        scope = data.get("scope")
        return (
            True,
            secret if isinstance(secret, str) else None,
            scope if isinstance(scope, str) else None,
        )

    def login_spawn_env(
        self, agent_key: str, slot_id: str, *, scope: str | None = None
    ) -> tuple[dict[str, str], list[str]]:
        """Env for spawning ``agent_key``'s login pane inside the profile's
        isolated login home: ``(env_set, env_remove)``. Creates the login home
        (0700 — it will hold fresh credentials). A CLI with no way to relocate
        its credential file gets no isolation — an empty pair means "sign in
        against the real home" — and its login home holds only a snapshot of
        the live credential taken now (see ``_PRE_LOGIN_SNAPSHOT_FILE``).
        ``scope`` is the profile's provider scope for a per-provider store.
        Blocking I/O — call off the event loop."""
        self.require_store_mutation(agent_key)
        if agent_key not in _SLOT_FILES:
            raise ValueError(f"unsupported agent for CLI login homes: {agent_key!r}")
        spec = _cli_vendor_spec(agent_key)
        if not self._login_isolated(agent_key):
            # No isolation lever exists for this CLI (kilo: only the
            # general-purpose XDG_DATA_HOME, which would relocate every
            # XDG-aware program in the pane; copilot/cursor/antigravity keep
            # one machine-wide store). The sign-in runs against the real home
            # and REPLACES the live credential, so the active account's copy
            # is snapshotted first, into a login home that exists for that
            # snapshot alone (and so the switch handler and the poller treat
            # the profile as "login pending" until it is harvested).
            scope = self._require_scope(agent_key, scope)
            live = self.read_live(agent_key, strict=True, scope=scope)
            _write_private(
                self._pre_login_snapshot_path(agent_key, slot_id),
                json.dumps({"secret": live.secret, "scope": scope}),
            )
            return {}, []
        if agent_key == "claude":
            # One login per account: the sign-in lands where the account runs
            # (``claude_config_dir``) and Claude Code keeps it there — no
            # login home, nothing for Navide to harvest, copy or put live.
            return self.claude_spawn_env(slot_id, login=True)
        if self.account_home_single_login(agent_key):
            # One login per account: the sign-in lands in the account's own
            # home and the CLI keeps it there — nothing to harvest or copy.
            return self.account_home_spawn_env(agent_key, slot_id)
        home = self.login_home_path(agent_key, slot_id)
        secret_files.make_private_dir(home)  # the home will hold fresh secrets
        home_str = canonical_path_str(home)
        if spec is not None and spec.login_home_env is not None:
            return {spec.login_home_env: home_str}, []
        # grok: HOME shim; its .grok dir lives one level in.
        shim = self._refresh_grok_login_shim(Path(home_str))
        return {"HOME": canonical_path_str(shim)}, []

    def login_secret_present(
        self, agent_key: str, slot_id: str, *, scope: str | None = None
    ) -> bool:
        """True when the isolated login home already holds the CLI's secret
        file (file-based agents only — claude's Keychain secret has no cheap
        peek and its sign-in command exits on completion anyway). For a
        per-provider store the file must hold the profile's scope entry."""
        if not self._login_isolated(agent_key):
            # The CLI wrote to the live store: the login is complete once the
            # live credential differs from the pre-login snapshot.
            present, before, snap_scope = self._pre_login_snapshot(agent_key, slot_id)
            if not present:
                return False
            try:
                live = self.read_live(agent_key, scope=scope or snap_scope).secret
            except CredentialVaultError:
                return False
            return live is not None and live != before
        segments = _LOGIN_HOME_SECRET_FILES.get(agent_key)
        if segments is None:
            return False
        path = self.login_home_path(agent_key, slot_id).joinpath(*segments)
        if not path.is_file():
            return False
        scope = self._require_scope(agent_key, scope)
        if scope is None:
            return True
        try:
            return self._extract(agent_key, _read_text(path), scope) is not None
        except CredentialVaultError:
            return False

    def _login_home_is_stale(self, agent_key: str, slot_id: str, home: Path) -> bool:
        """True when the slot already holds a NEWER credential than the login
        home — an old leftover home (e.g. found by the startup sweep long
        after a later re-login) must not overwrite it. Conservative: an empty
        slot or any missing mtime keeps the normal overwrite behavior.
        claude's Keychain entries carry no mtime, so the home directory itself
        stands in for the home's secret and the slot's ``oauth-account.json``
        for the slot's."""
        if not self._login_isolated(agent_key):
            return False
        try:
            if agent_key == "claude":
                if self.read_slot("claude", slot_id).secret is None:
                    return False
            elif self.read_slot_document(agent_key, slot_id) is None:
                return False
            slot = self.slot_dir(agent_key, slot_id)
            if agent_key == "claude":
                home_mtime = home.stat().st_mtime
                slot_mtime = (slot / _OAUTH_ACCOUNT_SLOT_FILE).stat().st_mtime
            else:
                home_mtime = home.joinpath(
                    *_LOGIN_HOME_SECRET_FILES[agent_key]
                ).stat().st_mtime
                marker = self._slot_store_marker(agent_key, slot_id)
                slot_file = marker if marker.exists() else slot / _SLOT_FILES[agent_key]
                slot_mtime = slot_file.stat().st_mtime
        except OSError:
            return False
        return home_mtime < slot_mtime

    def harvest_login_home(
        self, agent_key: str, slot_id: str, *, scope: str | None = None
    ) -> bool:
        """Capture a finished isolated login into the profile's slot.

        Overwrites the slot — the user just re-logged this account, so the
        login home's credentials win over whatever the slot held — unless the
        home is STALE (the slot was re-signed after the home was written), in
        which case the home is discarded untouched. On success the login home
        is deleted; a login home without credentials yet (login still in
        progress or abandoned) is a no-op and stays for a later poll. Call
        inside ``switch_lock(agent_key)``."""
        if not self._login_isolated(agent_key):
            # The CLI signed in against the live store. Park what it wrote
            # into this profile's slot and put the pre-login credential back
            # so the account that was active stays active (and its own slot
            # untouched); switching to the new account is a separate, normal
            # switch. Nothing written yet = login still pending: no-op. The
            # slot is written BEFORE the live store is touched, so a failure
            # in between leaves the new login parked and the old one live.
            present, before, snap_scope = self._pre_login_snapshot(agent_key, slot_id)
            if not present:
                return False
            scope = self._require_scope(agent_key, scope if scope is not None else snap_scope)
            live = self.read_live(agent_key, strict=True, scope=scope)
            if live.secret is None or live.secret == before:
                return False
            self.write_slot(agent_key, slot_id, live, scope=scope)
            self.write_live(agent_key, LiveCredentials(secret=before), scope=scope)
            self._drop_pre_login_snapshot(agent_key, slot_id)
            return True
        home = self.login_home_path(agent_key, slot_id)
        if not home.is_dir():
            return False
        if agent_key == "claude" and self.claude_single_login():
            # A login home left from before one login per account is folded
            # into the account's login by the startup migration, which
            # compares the copies; harvesting it into a slot would not count.
            return False
        if self._login_home_is_stale(agent_key, slot_id, home):
            log.info("discarding stale %s login home for slot %s", agent_key, slot_id)
            if agent_key == "claude" and self._is_macos:
                self._keychain_delete(legacy_claude_keychain_service(home))
            shutil.rmtree(home, ignore_errors=True)
            return False
        if agent_key == "claude":
            # Same locations as a legacy CLAUDE_CONFIG_DIR home: path-hashed
            # Keychain item (deleted after capture) or .credentials.json, plus
            # the home's own .claude.json for the display-only oauthAccount.
            if not self.harvest_legacy_claude_home(slot_id, home):
                return False
            self._sign_in_pending_live_marker("claude", slot_id).touch()
            # The user just re-logged this account, so the login must win. The
            # legacy profile-home promotion (promote_profile_home_secrets)
            # keeps a home copy whose expiry is not older than the slot's — an
            # obsolete copy whose expiresAt outlives the new login's (e.g. a
            # revoked long-lived token with a far-future expiry) would shadow
            # the fresh login at every startup. Drop the home copy only in
            # that case; otherwise leave it for any still-running panes
            # spawned in this profile's home before the unification.
            profile_home = self.profile_home_path(agent_key, slot_id)
            new_secret = self.read_slot("claude", slot_id).secret
            home_service = legacy_claude_keychain_service(profile_home)
            home_file = profile_home / ".credentials.json"
            home_secret = (
                self._keychain_read(home_service) if self._is_macos else _read_text(home_file)
            )
            if (
                new_secret is not None
                and home_secret != new_secret
                and _claude_home_secret_is_fresher(home_secret, new_secret)
            ):
                if self._is_macos:
                    self._keychain_delete(home_service)
                else:
                    try:
                        home_file.unlink(missing_ok=True)
                    except OSError as err:
                        log.warning("stale profile-home credential cleanup failed: %s", err)
        else:
            scope = self._require_scope(agent_key, scope)
            secret = _read_text(home.joinpath(*_LOGIN_HOME_SECRET_FILES[agent_key]))
            if secret is not None and scope is not None:
                secret = self._extract(agent_key, secret, scope)
            if secret is None:
                return False
            self.write_slot(agent_key, slot_id, LiveCredentials(secret=secret), scope=scope)
        shutil.rmtree(home, ignore_errors=True)
        return True

    # ---- per-account config dirs (claude) ----

    def account_dir_path(self, slot_id: str) -> Path:
        """The claude account's own ``CLAUDE_CONFIG_DIR``. Byte-for-byte
        stable: Claude Code names the Keychain item after a hash of this exact
        string. The built-in Default account has one only once another
        account owns the real ``~/.claude`` (see ``claude_home_owner``)."""
        if not slot_id or (
            slot_id == DEFAULT_SLOT_ID and self.claude_home_owner() == DEFAULT_SLOT_ID
        ):
            raise ValueError("the Default account uses the real ~/.claude")
        return Path(canonical_path_str(self.slot_dir("claude", slot_id) / ACCOUNT_DIR_DIRNAME))

    def _keychain_item_exists(self, service: str) -> bool:
        """Whether a generic-password item exists, asking for its attributes
        only — the secret is never read (no ``-g``/``-w``)."""
        return self._keychain_item_stamp(service)[0]

    def _keychain_item_stamp(self, service: str) -> tuple[bool, str | None]:
        """``(exists, modification stamp)`` of a generic-password item, from
        its attributes only — the secret is never read (no ``-g``/``-w``).
        The stamp is the raw ``mdat`` value, or None when it is not printed."""
        try:
            rc, out = self._security(["find-generic-password", "-s", service], None)
        except Exception as err:  # noqa: BLE001
            log.warning("keychain lookup %s failed: %s", service, err)
            return False, None
        if rc != 0:
            return False, None
        for line in out.splitlines():
            marker = '"mdat"<timedate>='
            if marker in line:
                return True, line.split(marker, 1)[1].strip() or None
        return True, None

    def _account_dir_login_stamp(self, slot_id: str) -> tuple[bool, str | None]:
        """``(present, change stamp)`` of the login inside the account dir:
        the Keychain item's modification date on macOS, the credentials
        file's mtime elsewhere. Never the credential itself."""
        directory = self.account_dir_path(slot_id)
        if not directory.is_dir():
            return False, None
        if self._is_macos:
            return self._keychain_item_stamp(legacy_claude_keychain_service(directory))
        try:
            return True, str((directory / ".credentials.json").stat().st_mtime_ns)
        except OSError:
            return False, None

    def _account_dir_expired_marker(self, slot_id: str) -> Path:
        return self.slot_dir("claude", slot_id) / _ACCOUNT_DIR_EXPIRED_FILE

    def _account_dir_expired_stamp(self, slot_id: str) -> str | None:
        raw = _read_private_text(self._account_dir_expired_marker(slot_id))
        return (raw.strip() or None) if raw is not None else None

    def account_dir_secret(self, slot_id: str, *, strict: bool = False) -> str | None:
        """The login Claude Code keeps in the account's own config dir: its
        path-hashed Keychain item on macOS, ``.credentials.json`` elsewhere.
        None when the dir or its login does not exist. Read only to judge the
        login's state and end time; never logged or copied. ``strict=True``
        raises when the login is there but cannot be read."""
        directory = self.account_dir_path(slot_id)
        if not directory.is_dir():
            return None
        if self._is_macos:
            return self._keychain_read(legacy_claude_keychain_service(directory), strict=strict)
        login = directory / ".credentials.json"
        return login.read_text(encoding="utf-8") if strict else _read_text(login)

    def account_dir_login_state(self, slot_id: str) -> str:
        """``"absent"`` (no login in the dir), ``"ended"`` (Claude Code emptied
        its tokens, recorded ``loginEnded``, or its hard limit passed) or
        ``"signed-in"``. Raises when the login cannot be read (a refused
        Keychain prompt): that says nothing about it. Blocking (``security``
        on macOS)."""
        present, _ = self._account_dir_login_stamp(slot_id)
        if not present:
            return "absent"
        return "signed-in" if claude_login_usable(self.account_dir_secret(slot_id, strict=True)) else "ended"

    def account_dir_signed_in(self, slot_id: str) -> bool:
        """Whether the account's own config dir holds a login that can still
        sign in. A dead one (see ``account_dir_login_state``) does not count,
        and neither does one a pane reported expired, until it changes — a new
        sign-in rewrites it. The mark survives a restart. Blocking."""
        if self.is_api_key_slot("claude", slot_id):
            return True
        present, stamp = self._account_dir_login_stamp(slot_id)
        if not present:
            return False
        expired_at = self._account_dir_expired_stamp(slot_id)
        if expired_at is not None:
            if stamp is None or stamp == expired_at:
                return False
            self._account_dir_expired_marker(slot_id).unlink(missing_ok=True)
        return claude_login_usable(self.account_dir_secret(slot_id))

    def mark_account_dir_expired(self, slot_id: str) -> bool:
        """A pane on this account dir reported its login expired. Until the
        login changes the dir no longer counts as signed in, and panes fall
        back to the live credential. Returns False when no change stamp can be
        read — nothing could ever clear the mark, so none is set. Kept in the
        slot dir, so a restart does not send panes back to the dead login."""
        present, stamp = self._account_dir_login_stamp(slot_id)
        if not present or stamp is None:
            return False
        try:
            _write_private(self._account_dir_expired_marker(slot_id), stamp)
        except (OSError, CredentialVaultError) as err:
            log.warning("cannot record the expired config-dir login of %s: %s", slot_id, err)
            return False
        return True

    def account_dir_identity(self, slot_id: str) -> dict | None:
        """The ``oauthAccount`` Claude Code recorded in the account dir's own
        ``.claude.json`` (display only, not a secret), or None."""
        try:
            directory = self.account_dir_path(slot_id)
        except ValueError:
            return None
        parsed = _parse_json_dict(_read_text(directory / ".claude.json"))
        account = parsed.get("oauthAccount") if parsed else None
        return account if isinstance(account, dict) else None

    def prepare_account_dir(self, slot_id: str) -> Path:
        """Create or refresh the account dir and return it: owner-only, the
        shared ``~/.claude`` entries linked in, and its ``.claude.json`` seeded
        once from the real one (user MCP servers re-synced every time).
        Credentials are never touched. Blocking — call off the event loop."""
        directory = self.account_dir_path(slot_id)
        secret_files.make_private_dir(directory)
        real = self._real_home / ".claude"
        api_key = self.is_api_key_slot("claude", slot_id)
        from . import api_key_accounts

        # A credential in the user's settings env (ANTHROPIC_AUTH_TOKEN, ...)
        # would outrank this account's own sign-in once Claude Code loads it,
        # so a signed-in account dir then gets a copy without it instead of
        # the link. With no such entry the link stays, as it always was.
        stripped: dict | None = None
        if not api_key:
            user_settings, carried = api_key_accounts.user_settings_without_env_credentials(self)
            stripped = user_settings if carried else None
        marker = directory / _ENV_STRIPPED_SETTINGS_MARKER
        if not api_key and stripped is None and marker.exists():
            # Navide's copy, no longer needed: drop it so the link below
            # replaces it rather than migrating it into the real home.
            settings_copy = directory / "settings.json"
            if not _is_link(settings_copy):
                settings_copy.unlink(missing_ok=True)
            marker.unlink(missing_ok=True)
        for name, is_dir in CLAUDE_SHARED_ENTRIES:
            if (api_key or stripped is not None) and name == "settings.json":
                continue  # Its own copy names the key's helper, or leaves the env credentials out.
            target = real / name
            if name in _CLAUDE_ALWAYS_SHARED or target.exists() or target.is_symlink():
                self._link_shared(directory / name, target, is_dir=is_dir)
        if api_key:
            api_key_accounts.write_account_dir_settings(self, directory, slot_id)
        elif stripped is not None:
            settings_copy = directory / "settings.json"
            if _is_link(settings_copy):
                settings_copy.unlink()
            secret_files.write_private_plain(settings_copy, json.dumps(stripped, indent=2).encode("utf-8"))
            secret_files.write_private_plain(marker, b"")
        self._seed_account_dir_config(directory)
        return directory

    def _seed_account_dir_config(self, directory: Path) -> None:
        real = _parse_json_dict(_read_text(self._claude_config_json())) or {}
        path = directory / ".claude.json"
        raw = _read_text(path)
        if raw is None:
            seed = {key: real[key] for key in _CLAUDE_SEED_KEYS if key in real}
            try:
                _write_live_file(path, json.dumps(seed, indent=2))
            except OSError as err:
                log.warning("cannot seed %s: %s", path, err)
            return
        current = _parse_json_dict(raw)
        if current is None:
            return
        merged = _merge_claude_user_state(current, real)
        if merged == current:
            return
        try:
            _write_live_file(path, json.dumps(merged, indent=2))
        except OSError as err:
            log.warning("cannot sync the user's Claude Code state into %s: %s", path, err)

    def account_dir_spawn_env(self, slot_id: str) -> tuple[dict[str, str], list[str]]:
        """``(env_set, env_remove)`` that runs claude on the account's own
        config dir. The API-key overrides are removed for the same reason a
        login pane removes them: they would outrank the account's login."""
        return (
            {"CLAUDE_CONFIG_DIR": os.fspath(self.account_dir_path(slot_id))},
            list(CLAUDE_ENV_OVERRIDES),
        )

    # ---- one login per claude account ----
    #
    # Every claude account keeps exactly one login, in its own config dir, and
    # Claude Code refreshes it there. One account — recorded in the profiles
    # store — owns the real ``~/.claude``; every other one, the built-in
    # Default included once it is not the owner, has ``account_dir_path``.

    def claude_single_login_marker(self) -> Path:
        return self._root / "claude" / ".single-login"

    def claude_single_login(self) -> bool:
        """Set by ``claude_login_migration`` once the home owner is recorded:
        from then on no claude login is copied into a slot or into the live
        location — each account's one login stays where its CLI keeps it."""
        return self.claude_single_login_marker().exists()

    def read_claude_login_home(self, slot_id: str, *, strict: bool = False) -> LiveCredentials:
        """A login left in the account's pre-migration login home (an
        unfinished or unharvested sign-in), for the migration to compare."""
        home = self.login_home_path("claude", slot_id)
        if not home.is_dir():
            return LiveCredentials()
        secret = None
        if self._is_macos:
            secret = self._keychain_read(legacy_claude_keychain_service(home), strict=strict)
        if secret is None:
            secret = _read_text(home / ".credentials.json")
        parsed = _parse_json_dict(_read_text(home / ".claude.json"))
        account = parsed.get("oauthAccount") if parsed else None
        return LiveCredentials(secret=secret, account=account if isinstance(account, dict) else None)

    def remove_claude_login_home(self, slot_id: str) -> None:
        home = self.login_home_path("claude", slot_id)
        if self._is_macos:
            self._keychain_delete(legacy_claude_keychain_service(home))
        shutil.rmtree(home, ignore_errors=True)

    def read_claude_slot_copy(self, slot_id: str, *, strict: bool = False) -> LiveCredentials:
        """The Navide slot copy of a claude login (pre-migration storage),
        whatever ``claude_single_login`` says."""
        slot = self.slot_dir("claude", slot_id)
        if self._is_macos:
            secret = self._read_split_item(self._slot_service("claude", slot_id), strict=strict)
        else:
            secret = _read_private_text(slot / _SLOT_FILES["claude"])
        parsed = _parse_json_dict(_read_private_text(slot / _OAUTH_ACCOUNT_SLOT_FILE))
        return LiveCredentials(secret=secret, account=parsed)

    def remove_claude_slot_copy(self, slot_id: str) -> None:
        """Delete the Navide slot copy of a claude login (its display
        account file stays: it names the account, it holds no secret)."""
        if self._is_macos:
            self._delete_split_item(self._slot_service("claude", slot_id))
        (self.slot_dir("claude", slot_id) / _SLOT_FILES["claude"]).unlink(missing_ok=True)
        self._sign_in_pending_live_marker("claude", slot_id).unlink(missing_ok=True)

    def claude_home_owner(self) -> str:
        """The slot id whose login lives in the real ``~/.claude``."""
        if self.home_owner is None:
            return DEFAULT_SLOT_ID
        return self.home_owner("claude") or DEFAULT_SLOT_ID

    def claude_owns_home(self, slot_id: str | None) -> bool:
        return (slot_id or DEFAULT_SLOT_ID) == self.claude_home_owner()

    def claude_config_dir(self, slot_id: str | None) -> Path:
        """The one directory a claude account's login lives in: the real
        ``~/.claude`` for the home owner, its own config dir otherwise. The
        only answer to "where does this account run" — spawn, sign-in and the
        migration all ask it."""
        slot = slot_id or DEFAULT_SLOT_ID
        if self.claude_owns_home(slot):
            return self._real_home / ".claude"
        return self.account_dir_path(slot)

    def claude_login_service(self, slot_id: str | None) -> str:
        """The Keychain item Claude Code keeps this account's login in. The
        real home's item has no path suffix — Claude Code adds one whenever
        ``CLAUDE_CONFIG_DIR`` is set, even to ``~/.claude``."""
        if self.claude_owns_home(slot_id):
            return CLAUDE_LIVE_KEYCHAIN_SERVICE
        return legacy_claude_keychain_service(self.claude_config_dir(slot_id))

    def claude_spawn_env(
        self, slot_id: str | None, *, login: bool = False
    ) -> tuple[dict[str, str], list[str]]:
        """``(env_set, env_remove)`` running claude on the account's one
        login. The home owner runs with ``CLAUDE_CONFIG_DIR`` removed (set,
        it would point Claude Code at a path-hashed Keychain item that holds
        nothing); every other account on its own dir, prepared first.

        A regular pane in the real ``~/.claude`` keeps an API key or auth
        token it inherits from the user's shell, exactly as a live pane did
        before (0.2.50): someone who runs claude on a key with no Navide
        account must keep doing so. Only a sign-in (``login``) and a Navide
        account's own dir drop them, so they cannot outrank that login — an
        API key account's dir names its key through its own settings."""
        if self.claude_owns_home(slot_id):
            return {}, ["CLAUDE_CONFIG_DIR", *(CLAUDE_ENV_OVERRIDES if login else ())]
        directory = self.prepare_account_dir(slot_id or DEFAULT_SLOT_ID)
        return {"CLAUDE_CONFIG_DIR": os.fspath(directory)}, list(CLAUDE_ENV_OVERRIDES)

    def claude_signed_in(self, slot_id: str | None) -> bool:
        """Whether the account's one login can be used: present, not emptied
        by Claude Code after a refused refresh, not past its hard sign-in
        limit. Blocking (a ``security`` call on macOS)."""
        slot = slot_id or DEFAULT_SLOT_ID
        if not self.claude_owns_home(slot):
            return self.account_dir_signed_in(slot)
        return claude_login_usable(self.read_live("claude").secret)

    def claude_login_unreadable(self, slot_id: str | None) -> bool:
        """Whether the account's login cannot be read right now (a locked
        keychain, a file in use or without access), so that nobody can say it
        is signed out. A login that does not exist is not unreadable. Only the
        answer leaves here: not why, and nothing of the login. Blocking."""
        slot = slot_id or DEFAULT_SLOT_ID
        try:
            home = self.claude_owns_home(slot)
            if self._is_macos:
                if self._keychain_read(self.claude_login_service(slot), strict=True) is not None or not home:
                    return False
            path = self._live_file("claude") if home else self.account_dir_path(slot) / ".credentials.json"
            with path.open("rb") as login:
                login.read(1)
        except (FileNotFoundError, NotADirectoryError):
            return False
        except (OSError, CredentialVaultError):
            return True
        return False

    def read_claude_login(self, slot_id: str | None, *, strict: bool = False) -> LiveCredentials:
        """The account's one login and display account. Read only by the
        startup migration, which has to compare copies; nothing else reads a
        token Claude Code owns."""
        slot = slot_id or DEFAULT_SLOT_ID
        if self.claude_owns_home(slot):
            return self.read_live("claude", strict=strict)
        return self.read_claude_dir_copy(slot, strict=strict)

    def clear_claude_login(self, slot_id: str | None) -> None:
        """Sign the account out: remove its one login, wherever it lives. For
        the home owner that is the live login (and its display account)."""
        slot = slot_id or DEFAULT_SLOT_ID
        if self.claude_owns_home(slot):
            self.clear_live("claude")
        else:
            self.remove_claude_dir_copy(slot)

    def claude_login_identity(self, slot_id: str | None) -> dict | None:
        """The display-only ``oauthAccount`` of the account's one login."""
        if self.claude_owns_home(slot_id):
            return self._read_live_oauth_account()
        return self.account_dir_identity(slot_id or DEFAULT_SLOT_ID)

    def read_claude_dir_copy(self, slot_id: str, *, strict: bool = False) -> LiveCredentials:
        """The login inside ``account_dir_path(slot_id)``, whoever owns the
        real home — the home owner's old config dir still holds one until the
        migration clears it."""
        directory = self.account_dir_path(slot_id)
        secret = None
        if self._is_macos:
            secret = self._keychain_read(legacy_claude_keychain_service(directory), strict=strict)
        if secret is None:
            secret = _read_text(directory / ".credentials.json")
        return LiveCredentials(secret=secret, account=self.account_dir_identity(slot_id))

    def remove_claude_dir_copy(self, slot_id: str) -> None:
        self.remove_claude_dir_login_at(self.account_dir_path(slot_id))

    def remove_claude_dir_login_at(self, directory: Path) -> None:
        """Remove the login Claude Code keeps for config dir ``directory``."""
        if self._is_macos:
            self._keychain_delete(legacy_claude_keychain_service(directory))
        (directory / ".credentials.json").unlink(missing_ok=True)

    def write_claude_login(self, slot_id: str | None, creds: LiveCredentials) -> None:
        """Put a login where the account's CLI reads it (startup migration
        only: Claude Code writes its own logins). The display account goes
        into that dir's ``.claude.json``; every other key there is kept."""
        slot = slot_id or DEFAULT_SLOT_ID
        if creds.secret is None or _claude_credential_is_wiped(creds.secret):
            raise CredentialVaultError("refusing to write an empty claude login")
        if self.claude_owns_home(slot):
            account = creds.account if creds.account is not None else self._read_live_oauth_account()
            self.write_live("claude", LiveCredentials(secret=creds.secret, account=account))
            return
        directory = self.prepare_account_dir(slot)
        if self._is_macos:
            # The second caller allowed the argv fallback (see _keychain_write):
            # Claude Code reads this account dir's item verbatim.
            self._keychain_write(
                self.claude_login_service(slot), creds.secret, argv_hex_if_oversized=True
            )
        else:
            # Plain, owner-only: Claude Code reads this file itself. The
            # vault's own wrapped format (DPAPI on Windows) would leave the
            # CLI — and read_claude_dir_copy — with bytes it cannot parse.
            _write_live_file(directory / ".credentials.json", creds.secret)
        if creds.account is not None:
            path = directory / ".claude.json"
            data = _parse_json_dict(_read_text(path)) or {}
            data["oauthAccount"] = creds.account
            _write_live_file(path, json.dumps(data, indent=2))

    # ---- one config home per account (codex, kimi) ----
    #
    # The claude model above, for a CLI that relocates its config home with
    # one variable (CODEX_HOME, KIMI_CODE_HOME): every login account keeps
    # its one login in ``<slot>/account-home``, where the CLI signs in and
    # refreshes it, and Navide points each pane at the home of the account it
    # runs on. The CLI's real home stays the active account's for codex / kimi
    # run outside Navide: its login entry (``~/.codex/auth.json``, kimi's
    # ``~/.kimi-code/credentials`` folder) is a link to the ACTIVE account's,
    # swapped in one rename on each switch. Codex 0.172 writes auth.json in
    # place, through the link; kimi-code 0.39 writes its login as a temp file
    # renamed inside the credentials folder, which the folder link carries
    # into the account's home. Navide never copies a login. API key accounts
    # keep their key in the slot and get no account home.

    def account_home_single_login_marker(self, agent_key: str) -> Path:
        return self._root / agent_key / ".single-login"

    def account_homes_allowed(self) -> bool:
        """Whether this backend may move codex / kimi to account homes: only
        the packaged app on its own data dir (``is_packaged_production_app``,
        the gate the slot secret store uses). The profiles folder and
        ``~/.codex`` / ``~/.kimi-code`` are shared by every backend on the
        machine, so a source checkout, dev web or isolated backend would
        otherwise migrate the installed app's accounts; it keeps the old swap
        flow instead."""
        return is_packaged_production_app()

    def account_home_single_login(self, agent_key: str) -> bool:
        """Set by ``account_home_migration`` once every login of
        ``agent_key`` moved into its account's own home: from then on a
        switch moves no credential and the vault keeps no token copy.
        Always False where ``account_homes_allowed`` says no."""
        return (
            agent_key in ACCOUNT_HOME_AGENTS
            and self.account_home_single_login_marker(agent_key).exists()
            and self.account_homes_allowed()
        )

    def real_account_home(self, agent_key: str) -> Path:
        """The CLI's own config home in the real home."""
        segments = _LIVE_FILES[agent_key]
        return self._real_home / segments[0]

    def real_login_entry(self, agent_key: str) -> Path:
        """The entry of the real home that holds the login: codex's
        ``auth.json``, kimi's ``credentials`` folder."""
        return self.real_account_home(agent_key) / _LOGIN_HOME_SECRET_FILES[agent_key][0]

    def account_home_path(self, agent_key: str, slot_id: str | None) -> Path:
        """The one config home an account's login lives in."""
        slot = slot_id or DEFAULT_SLOT_ID
        return Path(canonical_path_str(self.slot_dir(agent_key, slot) / ACCOUNT_HOME_DIRNAME))

    def account_home_secret_path(self, agent_key: str, slot_id: str | None) -> Path:
        return self.account_home_path(agent_key, slot_id).joinpath(*_LOGIN_HOME_SECRET_FILES[agent_key])

    def has_account_home(self, agent_key: str, slot_id: str | None) -> bool:
        """Whether the slot is a login account with a home of its own. An API
        key account never gets one, so its key stays in the slot."""
        return self.account_home_path(agent_key, slot_id).is_dir()

    def _account_home_routes(self, agent_key: str, slot_id: str) -> bool:
        """Does a slot read or write go to the account home instead of the
        slot? Only after the migration, and only for a login account."""
        return self.account_home_single_login(agent_key) and self.has_account_home(agent_key, slot_id)

    def read_account_home(self, agent_key: str, slot_id: str | None) -> LiveCredentials:
        """The account's own login, read where its CLI keeps it. In memory
        only: callers never store it anywhere else."""
        return LiveCredentials(secret=_read_text(self.account_home_secret_path(agent_key, slot_id)))

    def account_home_signed_in(self, agent_key: str, slot_id: str | None) -> bool:
        """Whether the account's home holds a login the CLI can start on."""
        if not self.has_account_home(agent_key, slot_id):
            return False
        secret = self.read_account_home(agent_key, slot_id).secret
        spec = _cli_vendor_spec(agent_key)
        if spec is not None and spec.identity_from_secret is not None:
            try:
                return bool(spec.identity_from_secret(secret).get("signedIn"))
            except Exception:  # noqa: BLE001 — unreadable is not signed in
                return False
        data = _parse_json_dict(secret)
        return bool(data and data.get("access_token"))

    def account_home_stamp(self, agent_key: str, slot_id: str | None) -> tuple[int, int, int] | None:
        """``(inode, mtime_ns, size)`` of the account's login file, None when
        absent. Tells a new sign-in from the old one without reading it."""
        try:
            st = self.account_home_secret_path(agent_key, slot_id).stat()
        except OSError:
            return None
        return (st.st_ino, st.st_mtime_ns, st.st_size)

    def prepare_account_home(self, agent_key: str, slot_id: str | None) -> Path:
        """Create or refresh the account's home (0700) and return it. For kimi every entry of the real ``~/.kimi-code`` is linked in except
        the login folder, so sessions, settings and MCP servers follow the
        user, not the account, and the login folder's other entries come from
        one shared folder (codex panes take those from the real home through
        their pane home, so a codex account home holds only its login).
        Credentials are never touched. Blocking."""
        home = self.account_home_path(agent_key, slot_id)
        if home.is_symlink():
            return home  # a deleted account's home, linked to the active one
        secret_files.make_private_dir(home)
        if agent_key == "kimi":
            self._link_kimi_shared(home)
        return home

    def kimi_shared_credentials(self) -> Path:
        """The entries of kimi's login folder other than the login (MCP
        sign-ins and the like), shared by every account's login folder."""
        return self._root / "kimi" / KIMI_SHARED_CREDENTIALS_DIRNAME

    def _link_kimi_shared(self, home: Path) -> None:
        real = self.real_account_home("kimi")
        credentials = _LOGIN_HOME_SECRET_FILES["kimi"]
        login_dir, login_file = credentials[0], credentials[-1]
        names = {"sessions"}
        try:
            names.update(entry.name for entry in real.iterdir())
        except OSError:
            pass
        for name in sorted(names):
            if name == login_dir or name.startswith(".credentials.navide-"):
                continue
            target = real / name
            self._link_shared(home / name, target, is_dir=name == "sessions" or target.is_dir())
        own = home / login_dir
        secret_files.make_private_dir(own)
        try:
            siblings = list(self.kimi_shared_credentials().iterdir())
        except OSError:
            siblings = []
        for entry in siblings:
            if entry.name != login_file:
                self._link_shared(own / entry.name, entry, is_dir=entry.is_dir())

    def account_home_spawn_env(
        self, agent_key: str, slot_id: str | None
    ) -> tuple[dict[str, str], list[str]]:
        """``(env_set, env_remove)`` running the CLI on the account's home,
        prepared first."""
        spec = _cli_vendor_spec(agent_key)
        var = spec.login_home_env if spec is not None else None
        if not var:
            raise CredentialVaultError(f"{agent_key} has no config home variable")
        home = self.prepare_account_home(agent_key, slot_id)
        return {var: canonical_path_str(home)}, []

    def write_account_home(self, agent_key: str, slot_id: str, secret: str) -> None:
        """Put a login into an account's home (the startup migration only:
        afterwards the CLI writes its own logins). The home appears complete
        or not at all: it is built beside the slot and renamed into place, so
        a crash never leaves a home that hides the slot's copy."""
        final = self.account_home_path(agent_key, slot_id)
        if final.exists():
            raise CredentialVaultError(f"{agent_key} account home of {slot_id} already exists")
        staging = final.with_name(f".{ACCOUNT_HOME_DIRNAME}.new")
        shutil.rmtree(staging, ignore_errors=True)
        secret_files.make_private_dir(staging)
        target = staging.joinpath(*_LOGIN_HOME_SECRET_FILES[agent_key])
        secret_files.make_private_dir(target.parent)
        _write_live_file(target, secret)
        if _read_text(target) != secret:
            shutil.rmtree(staging, ignore_errors=True)
            raise CredentialVaultError(f"{agent_key} login did not read back from the account home")
        os.replace(staging, final)

    def real_entry_is_navide_link(self, agent_key: str) -> bool:
        """The real login entry is a link Navide made (a symlink or junction;
        on Windows without symlinks, codex's is a hardlink to an account's
        file, told by its link count)."""
        entry = self.real_login_entry(agent_key)
        if _is_link(entry):
            return True
        if agent_key == "codex" and os.name == "nt":
            try:
                return entry.stat().st_nlink > 1
            except OSError:
                return False
        return False

    def adopt_real_login(self, agent_key: str, slot_id: str) -> bool:
        """Where the real login entry is not Navide's link — before the
        migration, or after an older Navide, a sign-out or a sign-in outside
        Navide replaced it — the login in it belongs to ``slot_id``, the
        account active when it was written: it moves into that account's
        home (the home's older login goes to the Trash) and the entry becomes
        the link. Nothing is copied: codex's file is hardlinked into the home,
        kimi's login folder is moved, each step one rename, so codex / kimi
        outside Navide never find the entry missing. Returns True when it
        adopted. Blocking; call inside ``switch_lock(agent_key)``."""
        entry = self.real_login_entry(agent_key)
        if not os.path.lexists(entry) or self.real_entry_is_navide_link(agent_key):
            return False
        home = self.prepare_account_home(agent_key, slot_id)
        if agent_key == "codex":
            own = home / "auth.json"
            if not (own.exists() and os.path.samefile(own, entry)):
                staging = home / ".auth.json.navide-new"
                staging.unlink(missing_ok=True)
                os.link(entry, staging)
                if own.exists():
                    osplat.move_to_trash(os.fspath(own))
                os.replace(staging, own)
            self._swap_real_link(agent_key, own, is_dir=False)
            return True
        self._adopt_kimi_folder(entry, home)
        return True

    def _adopt_kimi_folder(self, entry: Path, home: Path) -> None:
        login_file = _LOGIN_HOME_SECRET_FILES["kimi"][-1]
        shared = self.kimi_shared_credentials()
        secret_files.make_private_dir(shared)
        own = home / _LOGIN_HOME_SECRET_FILES["kimi"][0]
        secret_files.make_private_dir(own)
        for item in sorted(entry.iterdir()):
            if item.name == login_file or item.name.startswith("."):
                continue
            dest = shared / item.name
            if os.path.lexists(dest):
                osplat.move_to_trash(os.fspath(item))
            else:
                os.replace(item, dest)
            self._link_shared(own / item.name, dest, is_dir=dest.is_dir())
        self._hardlink_login(entry / login_file, own / login_file)
        aside = entry.with_name(f".credentials.navide-{os.urandom(4).hex()}")
        os.rename(entry, aside)
        try:
            self._place_real_link(entry, own, is_dir=True)
        except Exception:
            os.rename(aside, entry)
            raise
        # A login kimi wrote in the instant between is newer: it is the one.
        self._hardlink_login(aside / login_file, own / login_file)
        (aside / login_file).unlink(missing_ok=True)  # the home keeps its inode
        try:
            aside.rmdir()
        except OSError:
            osplat.move_to_trash(os.fspath(aside))

    def _hardlink_login(self, src: Path, own: Path) -> None:
        if not src.is_file() or (own.exists() and os.path.samefile(own, src)):
            return
        staging = own.with_name(f".{own.name}.navide-new")
        staging.unlink(missing_ok=True)
        os.link(src, staging)
        if own.exists():
            osplat.move_to_trash(os.fspath(own))
        os.replace(staging, own)

    def _place_real_link(self, entry: Path, target: Path, *, is_dir: bool) -> None:
        methods = osplat.paths.shared_link_methods(is_dir=is_dir)
        method = methods[0] if methods else "symlink"
        if method in ("hardlink", "copy"):
            os.link(target, entry)
        else:
            _make_link(entry, target, is_dir=is_dir, method=method)

    def _swap_real_link(self, agent_key: str, target: Path, *, is_dir: bool) -> None:
        """Replace the real login entry with a link to ``target`` in one
        rename (Windows cannot rename over a junction: there the old one is
        removed first)."""
        entry = self.real_login_entry(agent_key)
        entry.parent.mkdir(parents=True, exist_ok=True)
        tmp = entry.with_name(f".{entry.name}.navide-link-{os.urandom(4).hex()}")
        self._place_real_link(tmp, target, is_dir=is_dir)
        try:
            if is_dir and os.name == "nt" and os.path.lexists(entry):
                os.rmdir(entry)
            os.replace(tmp, entry)
        except Exception:
            if is_dir and _is_link(tmp):
                os.rmdir(tmp) if os.name == "nt" else tmp.unlink()
            else:
                tmp.unlink(missing_ok=True)
            raise

    def _api_key_live_file(self, agent_key: str, slot_id: str) -> Path:
        return self.slot_dir(agent_key, slot_id) / API_KEY_LIVE_DIRNAME / _LOGIN_HOME_SECRET_FILES[agent_key][0]

    def point_real_login(self, agent_key: str, slot_id: str, *, api_key: bool = False) -> None:
        """Make the real login entry a link to ``slot_id``'s, the account
        just made active, in one rename. A codex API key account has no home:
        its key (read through the vault) is written beside its slot for the
        link to show, as the switch used to write it into the live file, and
        removed again when another account becomes active. Refuses while the
        entry is not Navide's link (``adopt_real_login`` first). Blocking;
        call inside ``switch_lock(agent_key)``."""
        entry = self.real_login_entry(agent_key)
        if os.path.lexists(entry) and not self.real_entry_is_navide_link(agent_key):
            raise CredentialVaultError(f"the real {agent_key} login is not Navide's link; adopt it first")
        previous = os.readlink(entry) if entry.is_symlink() else None
        if api_key:
            target = self._api_key_live_file(agent_key, slot_id)
            secret = self.read_slot(agent_key, slot_id).secret
            if not secret:
                raise CredentialVaultError(f"{agent_key} API key account {slot_id} holds no key")
            secret_files.make_private_dir(target.parent)
            _write_live_file(target, secret)
            is_dir = False
        else:
            home = self.prepare_account_home(agent_key, slot_id)
            target = home / _LOGIN_HOME_SECRET_FILES[agent_key][0]
            is_dir = agent_key == "kimi"
            if is_dir:
                secret_files.make_private_dir(target)
        self._swap_real_link(agent_key, target, is_dir=is_dir)
        if previous is not None:
            old = Path(_link_target(previous))
            if old.parent.name == API_KEY_LIVE_DIRNAME and old != target:
                old.unlink(missing_ok=True)

    def active_account_home(self, agent_key: str, store) -> Path:
        """The home the active account's login is in: its own, or for an
        API key account the real one (which shows its key)."""
        active = str(store.list()["defaults"].get(agent_key) or DEFAULT_SLOT_ID)
        home = self.account_home_path(agent_key, active)
        if home.is_dir() and not home.is_symlink():
            return home
        return self.real_account_home(agent_key)

    def redirect_account_home(self, agent_key: str, slot_id: str, target: Path) -> None:
        """Leave a link where ``slot_id``'s home was, to ``target``: a pane
        still running on that home (its CODEX_HOME link or KIMI_CODE_HOME)
        then reads ``target``'s login instead of losing its own."""
        link = self.account_home_path(agent_key, slot_id)
        link.parent.mkdir(parents=True, exist_ok=True)
        if link.is_symlink():
            link.unlink()
        if not link.exists():
            os.symlink(os.fspath(target), os.fspath(link), target_is_directory=True)

    def make_account_home(self, agent_key: str, slot_id: str) -> None:
        """An empty home for a login account with no login yet (migration:
        it signs in there later). No-op for an existing home."""
        self.prepare_account_home(agent_key, slot_id)

    # ---- legacy persistent isolated homes ----

    def profile_home_path(self, agent_key: str, slot_id: str) -> Path:
        """The persistent config home a managed account's regular panes used
        to run in (legacy). Spawns no longer relocate a CLI's config home, but
        an existing home can still host panes spawned before the unification
        and hold the freshest copy of the account's credentials — the startup
        promotion (``promote_profile_home_secrets``) reads it, and the log
        readers keep enumerating it for old session files. The literal path
        must be byte-for-byte stable: claude derives its Keychain item name
        from a hash of ``CLAUDE_CONFIG_DIR``."""
        return self.slot_dir(agent_key, slot_id) / PROFILE_HOME_DIRNAME

    # ---- shared-home symlinks (only credentials stay isolated) ----
    #
    # An isolated home (today only the grok login shim) isolates ONLY the
    # credential secret; everything shareable is symlinked back to the user's
    # real home so panes share one session store regardless of which account
    # is active.

    def _ensure_target_base(self, target: Path, *, is_dir: bool) -> None:
        """Make sure a shared symlink can be written through: the target dir
        itself for a directory link, or the target's parent for a file link
        (the file is created by the CLI on first write, through the symlink)."""
        base = target if is_dir else target.parent
        created = self._new_in_claude_home(base)
        try:
            base.mkdir(parents=True, exist_ok=True)
        except OSError as err:
            log.warning("cannot ensure shared target base %s: %s", target, err)
            return
        if created:
            self._announce_claude_home("note", base, "created for signed-in accounts")

    def _new_in_claude_home(self, path: Path) -> bool:
        """Whether ``path`` is under the real ``~/.claude`` and not there yet.
        The path test comes first, so a link elsewhere (grok's, made while
        its ``switch_lock`` is held) costs no I/O. Never raises."""
        try:
            return path.is_relative_to(self._real_home / ".claude") and not path.is_dir()
        except Exception:  # noqa: BLE001 — a disclosure check never fails a link
            return False

    def _announce_claude_home(self, kind: str, target: Path, detail: str) -> None:
        """Disclose a change in the real ``~/.claude`` (the required
        convenience feature claude.account-homes): only a log row and a
        notice. Never raises into the vault operation that made the change."""
        try:
            if not target.is_relative_to(self._real_home / ".claude"):
                return
            from . import convenience_wiring

            if kind == "note":
                convenience_wiring.note("claude.account-homes", target, detail=detail)
            else:
                convenience_wiring.changed("claude.account-homes", target, detail=detail)
        except Exception as err:  # noqa: BLE001
            log.warning("announcing %s failed: %s", target, err)

    def _migrate_file(self, src: Path, target: Path) -> bool:
        """Move a real file that shadows a shared link into the real home.
        Never overwrites an existing real-home file; a clash moves ``src``
        aside into a sibling ``<name>.unmerged`` quarantine so it stops
        shadowing the shared link (leaving it in place would keep the file
        unshared on every future spawn). Returns True only when ``src`` was
        moved away (so the caller may replace it with a symlink)."""
        try:
            if target.exists():
                quarantine = src.with_name(src.name + ".unmerged")
                log.warning(
                    "shared target %s already exists; quarantining %s at %s",
                    target, src, quarantine,
                )
                shutil.move(os.fspath(src), os.fspath(quarantine))
                return True
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(os.fspath(src), os.fspath(target))
            self._announce_claude_home("changed", target, f"moved from {src}")
            return True
        except OSError as err:
            log.warning("migrating %s -> %s failed: %s", src, target, err)
            return False

    def _migrate_dir(self, src: Path, target: Path) -> bool:
        """Merge a real directory that shadows a shared link (session/projects
        data written under the old whole-home isolation) into the real home.
        A name clash never overwrites the real copy: the clashing file is
        moved into a sibling ``<name>.unmerged`` quarantine instead of being
        left in place, so one stale file cannot keep the whole store unshared
        forever (an unshared ``projects`` hides every resumable session from
        the CLI — the "No conversation found" restart loop). ``src`` is
        removed only once every file drained; a src that could not be fully
        merged is left in place unshared. Returns True only when ``src`` was
        fully drained and removed."""
        quarantine = src.with_name(src.name + ".unmerged")
        try:
            target.mkdir(parents=True, exist_ok=True)
            drained = True
            for root, _dirs, files in os.walk(src):
                rel = Path(root).relative_to(src)
                for name in files:
                    dest = target / rel / name
                    if dest.exists():
                        # Never overwrite the real copy; quarantine ours.
                        dest = quarantine / rel / name
                        log.warning(
                            "shared target already has %s; quarantining at %s",
                            rel / name, dest,
                        )
                    try:
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(os.fspath(Path(root) / name), os.fspath(dest))
                    except OSError as err:
                        log.warning("migrating %s -> %s failed: %s", Path(root) / name, dest, err)
                        drained = False
            if not drained:
                log.warning("kept %s unshared: could not fully merge into %s", src, target)
                return False
            shutil.rmtree(src, ignore_errors=True)
            self._announce_claude_home("changed", target, f"merged from {src}")
            return True
        except OSError as err:
            log.warning("migrating dir %s -> %s failed: %s", src, target, err)
            return False

    def _link_shared(self, dst: Path, target: Path, *, is_dir: bool) -> None:
        """Point ``dst`` at the shared real-home ``target`` via symlink.

        Idempotent (refreshed on every spawn) and data-safe: an already-correct
        symlink is a no-op; a dangling/wrong symlink is repointed; a real
        dir/file left by an earlier whole-home-isolation build is migrated back
        into the real home first (see ``_migrate_dir``/``_migrate_file``) and,
        only if fully drained, replaced with the symlink. Every IO path is
        guarded — a failure only logs and lets the spawn proceed against the
        isolated home, never raising.

        Where a file cannot be symlinked (Windows without Developer Mode) it
        is shared by hardlink or copy instead (``_share_file``)."""
        methods = osplat.paths.shared_link_methods(is_dir=is_dir)
        if methods and methods[0] in ("hardlink", "copy"):
            self._share_file(dst, target, methods)
            return
        method = methods[0] if methods else None
        try:
            if _is_link(dst):
                if _link_target(os.readlink(dst)) == os.fspath(target):
                    self._ensure_target_base(target, is_dir=is_dir)
                    return
                dst.unlink()  # stale/wrong link -> repoint
            elif dst.exists():
                if method is None or not self._link_works_beside(dst, target, is_dir=is_dir, method=method):
                    # Draining into the real home with no link to put back
                    # would hide every session from the CLI on this config
                    # dir (Windows without Developer Mode: "No conversation
                    # found" on each resume). Leave it unshared, in place.
                    log.warning("cannot link %s -> %s; left unshared in place", dst, target)
                    return
                migrated = (
                    self._migrate_dir(dst, target) if is_dir
                    else self._migrate_file(dst, target)
                )
                if not migrated:
                    return  # could not drain safely; leave unshared
            if method is None:
                log.warning("cannot link %s -> %s; left unshared", dst, target)
                return
            self._ensure_target_base(target, is_dir=is_dir)
            _make_link(dst, target, is_dir=is_dir, method=method)
        except OSError as err:
            log.warning("shared-home link %s -> %s failed: %s", dst, target, err)

    def _link_works_beside(self, dst: Path, target: Path, *, is_dir: bool, method: str) -> bool:
        """Prove a link can be made next to ``dst`` before draining it: a
        junction can still fail on one volume (FAT, some network shares)."""
        probe = dst.with_name(f".{dst.name}.navide-link-probe")
        try:
            if _is_link(probe):
                probe.unlink()
            self._ensure_target_base(target, is_dir=is_dir)
            _make_link(probe, target, is_dir=is_dir, method=method)
            probe.unlink()
            return True
        except OSError as err:
            log.warning("cannot link beside %s (%s): %s", dst, method, err)
            return False

    def _share_file(self, dst: Path, target: Path, methods: tuple[str, ...]) -> None:
        """Share a file without a symlink: one inode by hardlink, else a copy.

        Run on every spawn, so it also heals what the CLI did meanwhile: a
        copy it wrote to, or a hardlink an atomic save replaced, is folded
        back into the real home first (``_reconcile_file``). A real file the
        account dir made before the real home had one moves there. A working
        symlink (Developer Mode on earlier) is kept. Never raises."""
        try:
            if _is_link(dst):
                if _link_target(os.readlink(dst)) == os.fspath(target):
                    return
                dst.unlink()
            if not target.exists():
                if not dst.exists() or not self._migrate_file(dst, target):
                    return  # nothing to share yet, or kept in place
            elif dst.exists():
                if os.path.samefile(dst, target):
                    return
                self._reconcile_file(dst, target)
            for method in methods:
                try:
                    if method == "hardlink":
                        os.link(target, dst)
                    else:
                        shutil.copy2(target, dst)
                    return
                except OSError as err:
                    log.warning("cannot share %s -> %s by %s: %s", dst, target, method, err)
            log.warning("cannot share %s -> %s; left unshared", dst, target)
        except OSError as err:
            log.warning("shared-home file %s -> %s failed: %s", dst, target, err)

    def _reconcile_file(self, dst: Path, target: Path) -> None:
        """Fold a drifted account-dir copy into the real home, then take it
        away so the shared file can replace it. An append-only file gains the
        lines it lacks; any other file takes the newer copy, written into the
        real one in place so every hardlink to it keeps sharing. An older copy
        that differs is quarantined beside it as ``<name>.unmerged``."""
        ours, theirs = dst.read_bytes(), target.read_bytes()
        if ours != theirs and dst.name in _CLAUDE_APPEND_ONLY:
            known = set(theirs.splitlines())
            extra = [line for line in ours.splitlines() if line and line not in known]
            if extra:
                with target.open("ab") as fh:
                    if theirs and not theirs.endswith(b"\n"):
                        fh.write(b"\n")
                    fh.write(b"\n".join(extra) + b"\n")
                self._announce_claude_home("changed", target, f"merged from {dst}")
        elif ours != theirs and dst.stat().st_mtime > target.stat().st_mtime:
            with target.open("r+b") as fh:
                fh.write(ours)
                fh.truncate()
            self._announce_claude_home("changed", target, f"updated from {dst}")
        elif ours != theirs:
            dst.replace(dst.with_name(dst.name + ".unmerged"))
            return
        dst.unlink()

    def account_dir_unshared(self, slot_id: str) -> list[str]:
        """The always-shared entries of the account dir that are not linked to
        the real home (sessions or Navide's settings stay per account)."""
        directory = self.account_dir_path(slot_id)
        api_key = self.is_api_key_slot("claude", slot_id)
        real = self._real_home / ".claude"
        own_settings = api_key or (directory / _ENV_STRIPPED_SETTINGS_MARKER).exists()
        return [
            name for name in sorted(_CLAUDE_ALWAYS_SHARED)
            if not (own_settings and name == "settings.json") and not _shares(directory / name, real / name)
        ]

    # ---- one-time promotion of legacy profile-home credentials ----

    def _promote_profile_home(
        self, agent_key: str, profile_id: str, *, active: bool, scope: str | None = None
    ) -> None:
        """Promote the credentials a legacy profile home still holds into the
        profile's slot. Read-only towards the home — a pane spawned before the
        unification may still be running in it, so nothing in the home is ever
        modified or removed. claude compares token expiries (the home copy was
        refreshed in place by its running CLI, so it wins unless the slot is
        strictly newer — a fresh re-login harvest); other agents only fill an
        empty slot."""
        home = self.profile_home_path(agent_key, profile_id)
        if not home.is_dir():
            return
        if agent_key == "claude":
            home_secret = self._claude_profile_home_secret(profile_id)
            if home_secret is None:
                return
            slot = self.read_slot("claude", profile_id)
            if home_secret == slot.secret:
                return
            if slot.secret is not None and not _claude_home_secret_is_fresher(
                home_secret, slot.secret
            ):
                return
            # The active profile owns the live ~/.claude.json display account;
            # a parked profile keeps whatever its slot already carries.
            account = self._read_live_oauth_account() if active else slot.account
            self.write_slot(
                "claude", profile_id, LiveCredentials(secret=home_secret, account=account)
            )
            return
        if agent_key not in _PROFILE_HOME_SECRET_FILES:
            return  # the vendor never had legacy isolated homes
        scope = self._require_scope(agent_key, scope)
        if self.read_slot(agent_key, profile_id, scope=scope).secret is not None:
            return
        secret = _read_text(home.joinpath(*_PROFILE_HOME_SECRET_FILES[agent_key]))
        if secret is not None and scope is not None:
            secret = self._extract(agent_key, secret, scope)
        if secret is not None:
            self.write_slot(agent_key, profile_id, LiveCredentials(secret=secret), scope=scope)

    def _claude_live_unified_marker(self) -> Path:
        return self._root / "claude" / ".live-unified"

    def _homes_promoted_marker(self, agent_key: str) -> Path:
        return self._root / agent_key / ".homes-promoted"

    def _logout_announced_marker(self, agent_key: str) -> Path:
        """Set while the user's sign-out outside Navide has been told; a
        startup that finds a login again clears it."""
        return self._root / agent_key / ".logout-announced"

    def _unify_claude_live(self, active_id: str | None) -> None:
        """One-shot (marker-guarded) alignment of claude's live location with
        the active account. Under the pre-unification model a managed claude
        profile never owned the live location: while it was active, the live
        secret still belonged to the reserved default account. Left as is, the
        first unified switch away from that profile would capture the default
        account's token into the profile's slot (cross-account corruption). So
        exactly once: park the live secret in the default slot (keeping that
        slot's own display account) and publish the active profile's slot into
        the live location. Must run at most once SUCCESSFULLY — after that the
        live secret belongs to the active profile, and re-running would park
        it in the default slot instead. The marker is therefore written only
        on success: a failed attempt leaves the live state as the default
        secret (park is idempotent), so the next startup retries safely —
        writing the marker on failure would freeze the pre-unification state
        forever and the next switch's capture would park the default token
        into the profile's slot (cross-account corruption)."""
        marker = self._claude_live_unified_marker()
        if marker.exists():
            return
        try:
            if active_id and active_id != DEFAULT_SLOT_ID:
                live = self.read_live("claude", strict=True)
                if live.secret is not None:
                    default_slot = self.read_slot("claude", DEFAULT_SLOT_ID)
                    self.write_slot(
                        "claude",
                        DEFAULT_SLOT_ID,
                        LiveCredentials(secret=live.secret, account=default_slot.account),
                    )
                self.restore("claude", active_id)
        except Exception as err:  # noqa: BLE001 — retried on next startup
            log.warning(
                "claude live unification failed (will retry on next startup): %s",
                err,
            )
            return
        try:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.touch()
        except OSError as err:
            log.warning("cannot write claude live-unification marker: %s", err)

    def _promote_agent_profile_homes(
        self,
        agent_key: str,
        profile_ids: list[str],
        active_id: str | None,
        scopes: dict[str, str | None] | None = None,
    ) -> None:
        scopes = scopes or {}
        # One-shot per agent: re-running the promotion every startup would let
        # a legacy home copy with a far-future expiresAt (e.g. a revoked
        # long-lived token) repeatedly overwrite a slot's newer credentials.
        # The marker is written only after every profile promoted cleanly —
        # a failed profile leaves it unwritten so the next startup retries.
        promoted_marker = self._homes_promoted_marker(agent_key)
        # Set on an earlier startup: the live login was published then, so an
        # empty one now is the user signing out outside Navide.
        promoted_before = promoted_marker.exists()
        if not promoted_before:
            all_promoted = True
            for profile_id in profile_ids:
                try:
                    self._promote_profile_home(
                        agent_key, profile_id, active=profile_id == active_id,
                        scope=scopes.get(profile_id),
                    )
                except Exception as err:  # noqa: BLE001
                    all_promoted = False
                    log.warning(
                        "promoting %s/%s profile-home credentials failed: %s",
                        agent_key, profile_id, err,
                    )
            if all_promoted:
                try:
                    promoted_marker.parent.mkdir(parents=True, exist_ok=True)
                    promoted_marker.touch()
                except OSError as err:
                    log.warning(
                        "cannot write %s homes-promoted marker: %s", agent_key, err
                    )
        if agent_key == "claude":
            self._unify_claude_live(active_id)
        if not active_id or active_id == DEFAULT_SLOT_ID:
            return
        # Repair: a managed account is active but the live location is empty
        # (e.g. its secret only ever existed in the legacy profile home) —
        # publish the freshly promoted slot so panes are signed in.
        try:
            active_scope = scopes.get(active_id)
            # Strict: a transient Keychain failure is no empty live login.
            live_empty = self.read_live(agent_key, strict=True, scope=active_scope).secret is None
            announced = self._logout_announced_marker(agent_key)
            if not live_empty:
                announced.unlink(missing_ok=True)
            if (
                live_empty
                and self.read_slot(agent_key, active_id, scope=active_scope).secret is not None
            ):
                # The convenience feature credentials.auto-repair: announced,
                # skipped when off. A sign-out made outside Navide is never
                # undone; the user is told instead.
                from .convenience_wiring import prompt_live_logout, repair_live_login

                if promoted_before:
                    # One sign-out, one prompt: not again on every startup.
                    if not announced.exists() and prompt_live_logout(agent_key):
                        announced.parent.mkdir(parents=True, exist_ok=True)
                        announced.touch()
                    return
                repair_live_login(
                    agent_key, active_id,
                    lambda: self.restore(agent_key, active_id, scope=active_scope),
                    reason="the live login was empty",
                )
        except Exception as err:  # noqa: BLE001
            log.warning(
                "restoring active %s account after promotion failed: %s",
                agent_key, err,
            )

    async def promote_profile_home_secrets(self, store) -> None:
        """One-time, non-destructive migration off per-profile isolated homes:
        for every profile whose legacy home still holds credentials, promote
        them into the profile's slot, then make sure the active account's
        credentials are in the live location (see ``_unify_claude_live`` and
        the empty-live repair). Homes are only read — never modified or
        removed. Idempotent: re-running finds the slots already up to date.
        Serialized per agent with ``switch_lock`` so it cannot interleave with
        an account switch or a usage-poller harvest."""
        try:
            doc = await asyncio.to_thread(store.list)
        except Exception as err:  # noqa: BLE001
            log.warning("profile-home promotion: cannot read profile registry: %s", err)
            return
        for agent_key in _SLOT_FILES:
            profile_ids = [
                str(p["id"]) for p in doc["profiles"]
                if p.get("agentKey") == agent_key and p.get("id")
            ]
            scopes = {
                str(p["id"]): (p.get("scope") or None) for p in doc["profiles"]
                if p.get("agentKey") == agent_key and p.get("id")
            }
            active_id = doc["defaults"].get(agent_key)
            try:
                async with self.switch_lock(agent_key):
                    await vault_to_thread(
                        self._promote_agent_profile_homes,
                        agent_key, profile_ids, active_id, scopes,
                    )
            except Exception as err:  # noqa: BLE001
                log.warning("profile-home promotion for %s failed: %s", agent_key, err)
