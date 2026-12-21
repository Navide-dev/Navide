"""API key accounts: a CLI account that pays by usage instead of a login.

An API key is one more kind of account in ``cli_profiles``. A profile carrying
``authKind: "api-key"`` is that kind; a profile without the field is a login
account and none of this code touches it.

A Claude key goes to the OS secret store through ``cloud_secrets.write``, under
a backend-owned name: the Keychain on macOS, an owner-only file on Linux. A
Codex key lives in the account's slot, as the ``auth.json`` ``codex login
--with-api-key`` writes. The profile holds only the key's last four characters,
the spend reminder and the automatic-switch opt-in. Secrets are not a sync
scope, so a key never reaches Navide Cloud, a shared bundle or a settings
export, and no message here returns one.

A claude API key account has no login in its slot, and restoring an empty slot
clears the live login. ``CredentialVault.mark_api_key_slot`` records the slot so
the vault refuses to swap it.

A codex API key account is the opposite: its slot holds the ``auth.json`` that
``codex login --with-api-key`` writes, so the existing switch swaps it like any
login and the pane restarts onto it. Live and slot are the same file content
then, and the next switch captures live back over the slot, so the slot of the
active account is not written or removed here.
"""

from __future__ import annotations

import asyncio
import getpass
import json
import logging
import os
import shlex
import shutil
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Mapping

import httpx

from . import cloud_secrets, osplat
from .cli_vendors.base import API_KEY_ENV, API_KEY_PANE_MARKER
from .credential_vault import LiveCredentials, vault_to_thread
from .http_ssl import default_ssl_context
from .ipc import make_event, make_response

if TYPE_CHECKING:
    from .app import Session

log = logging.getLogger("agent_team_backend.api_keys")

AUTH_KIND = "api-key"
HELPER_FILE = "navide-api-key-helper"
#: The helper on Windows: a PowerShell script, run through powershell.exe.
WINDOWS_HELPER_FILE = HELPER_FILE + ".ps1"
#: osplat._windows.DPAPI_MAGIC, which cannot be imported off Windows: the
#: header its ``write_private`` puts before DPAPI-wrapped content.
DPAPI_MAGIC = b"NAVIDE-DPAPI-1\n"
TAKEOVER_EVENT = "quota_failover.api_key_takeover"
CLAUDE_LOGIN_POLICY_KEYS = ("forceLoginOrgUUID", "forceLoginMethod")
MANAGED_CLAUDE_SETTINGS = (
    Path("/Library/Application Support/ClaudeCode/managed-settings.json"),
    Path("/etc/claude-code/managed-settings.json"),
)


def _declared_agent_keys() -> tuple[str, ...]:
    """The CLIs that take an API key account: those whose vendor spec declares
    how the key reaches a pane (``VendorSpec.api_key``)."""
    from .cli_vendors.registry import VENDORS

    order = {"claude": 0, "codex": 1}
    keys = [key for key, spec in VENDORS.items() if spec.api_key is not None]
    return tuple(sorted(keys, key=lambda key: (order.get(key, len(order)), key)))


#: The CLIs that take an API key account.
SUPPORTED_AGENT_KEYS = _declared_agent_keys()
#: The CLIs whose key lives in the account's slot, swapped by the existing
#: switch. The others keep it in the OS secret store.
_SLOT_KEY_AGENTS = ("codex",)
NAME_MAX_CHARS = 60
SECRET_MAX_CHARS = 512
MONTHLY_REMINDER_MAX_USD = 1_000_000
PROBE_TIMEOUT_S = 10.0

# A Claude subscription token also starts with the Anthropic prefix. It is not
# an API key: it spends the subscription, and storing it is a different
# decision with different terms.
_ANTHROPIC_OAUTH_PREFIX = "sk-ant-" + "oat"
_ANTHROPIC_PREFIX = "sk-ant-"
_OPENAI_PROJECT_PREFIX = "sk-" + "proj-"
_GITHUB_CLASSIC_PREFIX = "gh" + "p_"
_GEMINI_PREFIX = "AI" + "za"
#: Prefixes only one vendor issues, and the CLI that takes those keys. A key
#: with one of them pasted for any other single-vendor CLI is the wrong key; a
#: key with none of them is let through.
_VENDOR_PREFIXES: tuple[tuple[str, str], ...] = (
    (_ANTHROPIC_PREFIX, "claude"),
    (_OPENAI_PROJECT_PREFIX, "codex"),
    ("xai-", "grok"),
    (_GEMINI_PREFIX, "antigravity"),
    ("github_" + "pat_", "copilot"),
    ("gh" + "o_", "copilot"),
    (_GITHUB_CLASSIC_PREFIX, "copilot"),
)
_QWEN_CODING_PLAN_PREFIX = "sk-" + "sp-"
#: For a CLI that takes keys from several providers: the CLI whose prefix
#: (``_VENDOR_PREFIXES``) a key for that provider carries. A key with another
#: vendor's prefix is the wrong key for the provider.
_SCOPE_PREFIX_OWNER = {
    "anthropic": "claude", "openai": "codex", "google": "antigravity", "gemini": "antigravity", "xai": "grok",
}


class ApiKeyError(Exception):
    """A request that cannot be served. Never carries a key."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def validate_secret(agent_key: str, raw: Any, scope: str | None = None) -> str:
    """The key to store, or an ``ApiKeyError`` saying what is wrong with it."""
    if not isinstance(raw, str):
        raise ApiKeyError("invalid-secret", "Paste the API key.")
    secret = raw.strip()
    if not secret:
        raise ApiKeyError("invalid-secret", "Paste the API key.")
    if len(secret) > SECRET_MAX_CHARS:
        raise ApiKeyError("invalid-secret", "This is too long to be an API key.")
    if any(not 0x21 <= ord(char) <= 0x7E for char in secret):
        raise ApiKeyError("invalid-secret", "An API key has no spaces or line breaks.")
    if secret.startswith(_ANTHROPIC_OAUTH_PREFIX):
        raise ApiKeyError(
            "subscription-token",
            "This is a subscription token, not an API key. Create an API key in the Claude Console.",
        )
    if agent_key == "codex" and secret.startswith(_ANTHROPIC_PREFIX):
        raise ApiKeyError("wrong-vendor", "This is an Anthropic key. Codex needs an OpenAI key.")
    if agent_key == "claude" and secret.startswith(_OPENAI_PROJECT_PREFIX):
        raise ApiKeyError("wrong-vendor", "This is an OpenAI key. Claude Code needs an Anthropic key.")
    spec = delivery(agent_key)
    if spec is not None and not spec.env_vars_by_scope:
        owner = next((agent for prefix, agent in _VENDOR_PREFIXES if secret.startswith(prefix)), agent_key)
        if owner != agent_key:
            raise ApiKeyError("wrong-vendor", "This key belongs to a different vendor.")
    if agent_key == "copilot" and secret.startswith(_GITHUB_CLASSIC_PREFIX):
        raise ApiKeyError(
            "classic-token",
            "Copilot ignores classic tokens. Create a fine-grained token with the Copilot Requests permission.",
        )
    if agent_key == "antigravity" and not secret.startswith(_GEMINI_PREFIX):
        raise ApiKeyError("not-gemini-key", "Paste a Gemini API key. It starts with AIza.")
    if spec is not None and spec.env_vars_by_scope and isinstance(scope, str):
        owner = next((agent for prefix, agent in _VENDOR_PREFIXES if secret.startswith(prefix)), None)
        if owner is not None and owner not in (agent_key, _SCOPE_PREFIX_OWNER.get(scope)):
            raise ApiKeyError("wrong-vendor", "This key belongs to a different vendor.")
    if agent_key == "qwen" and not secret.startswith(_QWEN_CODING_PLAN_PREFIX):
        raise ApiKeyError("not-coding-plan-key", "Paste a Coding Plan API key. It starts with sk-sp-.")
    return secret


def _validate_scope(agent_key: str, raw: Any) -> str | None:
    """The provider a key account of a multi-provider CLI is for. None for a
    CLI whose key needs none (its ``env_vars``); the only one when the CLI
    offers just one and nothing else."""
    spec = delivery(agent_key)
    scopes = [name for name, _ in spec.env_vars_by_scope]
    if raw is None and (not scopes or spec.env_vars):
        return None
    if raw is None and len(scopes) == 1:
        return scopes[0]
    if raw not in scopes:
        raise ApiKeyError("invalid-scope", "Choose the provider this key is for.")
    return raw


def _validate_agent(raw: Any) -> str:
    if raw not in SUPPORTED_AGENT_KEYS:
        raise ApiKeyError("unsupported-agent", "API keys are not supported for this CLI yet.")
    return raw


_PLATFORM_BY_IMPL = {"_darwin": "darwin", "_linux": "linux", "_windows": "win32"}


def delivery(agent_key: str) -> Any:
    """The vendor's ``ApiKeyDelivery``, or None when it takes no API keys."""
    from .cli_vendors.registry import VENDORS

    spec = VENDORS.get(agent_key)
    return spec.api_key if spec is not None else None


def delivery_view() -> dict[str, dict[str, Any]]:
    """What the accounts screen needs per CLI: whether a key works on this
    computer and whether other programs can read it once a pane has it."""
    here = _PLATFORM_BY_IMPL.get(osplat.impl_name, "")
    view = {}
    for agent_key in SUPPORTED_AGENT_KEYS:
        spec = delivery(agent_key)
        view[agent_key] = {
            "method": spec.method,
            "available": here in spec.platforms,
            "readableByOtherPrograms": spec.readable_by_other_programs,
            "perPane": spec.per_pane or agent_key == "claude",
            "scopes": [name for name, _ in spec.env_vars_by_scope],
            "keyIgnoredNow": _key_ignored(spec),
            "keyIgnoredScopes": _key_ignored_scopes(spec),
        }
    return view


def _key_ignored(spec: Any) -> bool:
    if spec.key_ignored is None:
        return False
    try:
        return bool(spec.key_ignored(Path.home()))
    except Exception:  # noqa: BLE001 - a hint only; never breaks the accounts screen
        return False


def _key_ignored_scopes(spec: Any) -> list[str]:
    if spec.key_ignored_scopes is None:
        return []
    try:
        return sorted(spec.key_ignored_scopes(_real_home()))
    except Exception:  # noqa: BLE001 - a hint only; never breaks the accounts screen
        return []


def _real_home() -> Path:
    from .mcp_server import pane_home

    return pane_home.real_home()


def agents_may_use(profile: Mapping[str, Any] | None) -> bool:
    """May a commander or another agent open a pane on this account? A key
    spends money, so only when the user turned ``allowAgents`` on for it."""
    return is_api_key(profile) and profile.get("allowAgents") is True


#: Terminal metadata naming the API key account one pane runs on by itself
#: (its environment or its own config dir). Set by the backend only.
PANE_KEY_METADATA_KEY = "api_key_profile_id"


def pane_key_profile(directory: Path) -> str:
    """The API key account whose key sits in this pane config dir, or ""."""
    try:
        return (directory / API_KEY_PANE_MARKER).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def pane_key_for_spawn(agent_key: str, pin: Any, home: Path | None, *, resuming: bool) -> str:
    """The API key account a pane of a config-file CLI runs on by itself, or ""
    for the shared login.

    A resumed pane keeps the key its own dir already holds, while that account
    exists and the pane's recorded pin names it too: whatever runs in the pane
    can write the marker, so the marker alone never puts a pane on a key. A new
    pane runs on its pin when the pin is an API key account other than the
    live one: the live account reaches it through the shared login, so a
    switch still moves it."""
    spec = delivery(agent_key)
    if spec is None or spec.write_pane_config is None:
        return ""
    chosen = str(pin or "")
    if resuming and (home is None or pane_key_profile(home) != chosen):
        return ""
    profile = _store().get(chosen) if chosen else None
    if not is_api_key(profile) or profile.get("agentKey") != agent_key:
        return ""
    if not resuming and _store().list()["defaults"].get(agent_key) == chosen:
        return ""
    return chosen


def apply_pane_key(agent_key: str, directory: Path, profile_id: str) -> bool:
    """Write ``profile_id``'s key into one pane's own config dir, with the
    marker naming the account; with "" take out a key written there before.
    The shared config is never touched. True when a key was taken out, so
    the caller links the shared login back."""
    spec = delivery(agent_key)
    if spec is None or spec.write_pane_config is None:
        return False
    marker = directory / API_KEY_PANE_MARKER
    if profile_id:
        secret = read_secret(_require(profile_id))
        try:
            spec.write_pane_config(directory, secret)
            osplat.secret_files.write_private_plain(marker, profile_id.encode("utf-8"))
        except OSError as err:
            log.warning("api key pane write failed (%s)", type(err).__name__)
            raise ApiKeyError("store-failed", "Could not give the API key to this pane.") from None
        return False
    if not marker.exists():
        return False
    spec.write_pane_config(directory, None)
    marker.unlink()
    return True


def drop_pane_keys(agent_key: str, directories: Any, profile_id: str) -> None:
    """Take ``profile_id``'s key out of every pane config dir holding it."""
    for directory in directories:
        if directory.is_dir() and not directory.is_symlink() and pane_key_profile(directory) == profile_id:
            apply_pane_key(agent_key, directory, "")


def _pane_dirs(agent_key: str) -> list[Path]:
    """The per-pane config dirs a config-file CLI's keys can sit in."""
    if agent_key != "codex":
        return []
    from . import app

    root = app.codex_home_manager.panes_root
    return list(root.iterdir()) if root.is_dir() else []


def pane_env(agent_key: str, profile_id: Any) -> dict[str, str]:
    """The variables that carry the key into one pane, for a CLI that takes
    its key from the environment. ``{}`` for any other CLI or account."""
    spec = delivery(agent_key)
    if spec is None or spec.method != API_KEY_ENV:
        return {}
    profile = _store().get(str(profile_id or ""))
    if not is_api_key(profile) or profile.get("agentKey") != agent_key:
        return {}
    secret = read_secret(profile)
    scope = profile.get("scope")
    value = spec.env_value_format.format(scope=scope, key=secret) if spec.env_value_format else secret
    scoped = spec.scope_env(scope, _real_home()) if spec.scope_env is not None else {}
    return {**dict(spec.env_fixed), **scoped, **{name: value for name in spec.env_vars_for(scope)}}


#: Under the pane shims' root: ``<agent>/<pane id>`` per key pane of a CLI
#: with a ``KeyHome``. In the user's home, outside the repo, iCloud's
#: Desktop and Documents folders and every Navide Cloud sync scope.
KEY_HOMES_DIR = "api-key"


def _key_homes_root() -> Path:
    from .mcp_server import pane_home

    return pane_home.panes_root() / KEY_HOMES_DIR


def prepare_key_home(agent_key: str, profile_id: Any, pane_id: str) -> dict[str, str]:
    """For a CLI that reads its key from a file in its data folder
    (``ApiKeyDelivery.key_home``): build this pane's own folder and return the
    variables pointing the CLI at it. ``{}`` for any other CLI or account, and
    when the folder cannot be built (the pane then runs on the user's own
    sign-in)."""
    from .mcp_server import pane_home

    spec = delivery(agent_key)
    home = spec.key_home if spec is not None else None
    if home is None or not pane_home._SAFE_PANE_ID.match(pane_id or ""):
        return {}
    profile = _store().get(str(profile_id or ""))
    if not is_api_key(profile) or profile.get("agentKey") != agent_key:
        return {}
    if not osplat.paths.symlinks_available():
        log.warning("no symbolic links: %s key pane %s runs on the user's sign-in", agent_key, pane_id)
        return {}
    real = _real_home().joinpath(*home.real_dir)
    folder = _key_homes_root() / agent_key / pane_id
    try:
        user = (real / home.key_file).read_text(encoding="utf-8")
    except (OSError, ValueError):
        user = None
    try:
        pane_home._mirror(folder, real, {home.key_file})
        content = home.write(user, read_secret(profile), profile.get("scope"))
        osplat.secret_files.write_private_plain(folder / home.key_file, content.encode("utf-8"))
    except OSError as err:
        log.warning("%s key pane folder failed (%s)", agent_key, type(err).__name__)
        drop_key_home(pane_id)
        return {}
    return {home.env_var: str(folder), **{name: str(real.joinpath(*rel)) for name, rel in home.shared_env}}


def drop_key_home(pane_id: str) -> None:
    """Remove ``pane_id``'s key folders, the key with them."""
    from .mcp_server import pane_home

    if not pane_home._SAFE_PANE_ID.match(pane_id or ""):
        return
    root = _key_homes_root()
    if not root.is_dir():
        return
    for agent_dir in root.iterdir():
        folder = agent_dir / pane_id
        if folder.is_dir() and not folder.is_symlink():
            shutil.rmtree(folder, ignore_errors=True)


def sweep_key_homes() -> None:
    """At startup, before any pane is live: whatever key folders a previous
    run left behind (a crash, a pane that never exited cleanly)."""
    root = _key_homes_root()
    if root.is_dir() and not root.is_symlink():
        shutil.rmtree(root, ignore_errors=True)


def apply_pane_config(agent_key: str, metadata: Mapping[str, Any], env: dict[str, str]) -> str | None:
    """Point a key pane's config document at its key, for a CLI that reads
    the key from config (``ApiKeyDelivery.config_env``). Runs after Navide's
    own wiring wrote that document and merges into it. A pane that runs on no
    key of its own is left exactly as it is. Returns a line for the pane when
    the document cannot take the key."""
    spec = delivery(agent_key)
    profile_id = metadata.get(PANE_KEY_METADATA_KEY)
    if spec is None or not spec.config_env or not profile_id:
        return None
    profile = _store().get(str(profile_id))
    if not is_api_key(profile) or profile.get("agentKey") != agent_key:
        return None
    variables = spec.env_vars_for(profile.get("scope"))
    try:
        document = json.loads(env.get(spec.config_env) or "{}")
    except ValueError:
        document = None
    if not isinstance(document, dict) or not variables:
        log.warning("%s for %s is not a JSON object; API key not wired", spec.config_env, agent_key)
        return f"{spec.config_env} is not a JSON object; this pane may not use its API key"
    node = document
    path = [step.format(scope=profile.get("scope")) for step in spec.config_env_key_path]
    for step in path[:-1]:
        child = node.get(step)
        node[step] = child = dict(child) if isinstance(child, dict) else {}
        node = child
    node[path[-1]] = "{env:" + variables[0] + "}"
    env[spec.config_env] = json.dumps(document, separators=(",", ":"))
    return None


def _validate_name(raw: Any) -> str:
    name = raw.strip() if isinstance(raw, str) else ""
    if not name or len(name) > NAME_MAX_CHARS:
        raise ApiKeyError("invalid-name", f"Enter a name of up to {NAME_MAX_CHARS} characters.")
    return name


def _validate_reminder(raw: Any) -> float | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ApiKeyError("invalid-reminder", "Enter the monthly reminder as an amount in USD.")
    if not 0 < raw <= MONTHLY_REMINDER_MAX_USD:
        raise ApiKeyError("invalid-reminder", "Enter the monthly reminder as an amount above zero.")
    return float(raw)


SECRET_NAME_PREFIX = "cli-api-key-"


def is_api_key(profile: Mapping[str, Any] | None) -> bool:
    """The one test every new branch starts with. A login profile has no
    ``authKind``."""
    return bool(profile) and profile.get("authKind") == AUTH_KIND


def is_active_api_key_account(agent_key: str, store: Any) -> bool:
    """Is the live credential of this slot-keyed CLI an API key account's? The
    usage poll stops here: its endpoint is the subscription's, and the key must
    not be sent there."""
    if agent_key not in _SLOT_KEY_AGENTS or store is None:
        return False
    doc = store.list()
    active = doc["defaults"].get(agent_key)
    keys = [p for p in doc["profiles"] if p.get("agentKey") == agent_key and is_api_key(p)]
    if not keys:
        return False
    return any(p.get("id") == active for p in keys) or _live_key_is_ours(agent_key, keys)


def _live_key_is_ours(agent_key: str, keys: list[dict[str, Any]]) -> bool:
    """A switch that stopped midway leaves one of our keys live while the
    default still names a login. A key the user set up outside Navide is not
    ours, and stays as it always was."""
    try:
        data = json.loads(_vault().read_live(agent_key).secret or "")
        live = data.get("OPENAI_API_KEY") if data.get("auth_mode") == "apikey" else None
    except Exception:  # noqa: BLE001 - a failed read leaves the poll as it was
        return False
    return isinstance(live, str) and any(live[-4:] == p.get("last4") for p in keys)


def held_from_auto_switch(slot_id: str) -> bool:
    """An API key account spends money, so failover leaves it alone until the
    user turns on ``autoSwitch`` for it."""
    profile = _store().get(slot_id)
    return is_api_key(profile) and not profile.get("autoSwitch")


def _vault() -> Any:
    from . import app

    return app.credential_vault


def _store() -> Any:
    from . import app

    return app.cli_profiles_store


def _store_secret(profile_id: str, secret: str | None) -> None:
    try:
        cloud_secrets.write(_vault(), SECRET_NAME_PREFIX + profile_id, secret)
    except Exception as err:  # noqa: BLE001 - the message may quote the service, never the key
        log.warning("api key secret write failed (%s)", type(err).__name__)
        raise ApiKeyError("store-failed", "Could not save to this computer's keychain.") from None


#: Item written and erased by ``store_available``. Holds no key.
STORE_CHECK_NAME = SECRET_NAME_PREFIX + "store-check"


def store_available() -> bool:
    """Whether a key can be saved on this computer right now, found by writing
    a throwaway value where keys go and erasing it. Lets the add form warn
    before the user fills it in instead of failing on Save."""
    try:
        cloud_secrets.write(_vault(), STORE_CHECK_NAME, "navide-store-check")
        cloud_secrets.write(_vault(), STORE_CHECK_NAME, None)
    except Exception as err:  # noqa: BLE001 - any failure means a save would fail too
        log.info("api key store check failed (%s)", type(err).__name__)
        return False
    return True


def _sets_forced_login(path: Path) -> bool:
    """Does this Codex config set ``forced_login_method``? A file that exists
    and cannot be read may set it, so it counts as setting it."""
    try:
        return "forced_login_method" in tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return True


def _codex_system_config() -> Path:
    """``ProgramData`` is set on Windows and nowhere else."""
    program_data = os.environ.get("ProgramData")
    if program_data:
        return Path(program_data, "OpenAI", "Codex", "config.toml")
    return Path("/etc/codex/config.toml")


def login_policy_blocks(agent_key: str) -> bool:
    """Whoever set the CLI's login policy decides how it signs in, so no API key
    account is added under one. Read once and never worked around."""
    if agent_key == "claude":
        return _claude_login_policy()
    return _codex_login_policy() if agent_key == "codex" else False


def _codex_login_policy() -> bool:
    user_config = _vault()._live_file("codex").with_name("config.toml")
    return _sets_forced_login(user_config) or _sets_forced_login(_codex_system_config())


def _auth_json(secret: str) -> str:
    from .cli_vendors.codex import api_key_auth_json

    return api_key_auth_json(secret)


def _write_key(agent_key: str, profile_id: str, secret: str | None) -> None:
    if agent_key not in _SLOT_KEY_AGENTS:
        _store_secret(profile_id, secret)
        return
    try:
        _vault().write_slot(
            agent_key, profile_id, LiveCredentials(secret=None if secret is None else _auth_json(secret)),
        )
    except Exception as err:  # noqa: BLE001 - the message may quote the path, never the key
        log.warning("api key slot write failed (%s)", type(err).__name__)
        raise ApiKeyError("store-failed", "Could not save the API key on this computer.") from None


def _read_slot_key(profile: Mapping[str, Any]) -> str:
    try:
        stored = _vault().read_slot(str(profile["agentKey"]), str(profile["id"])).secret
        data = json.loads(stored) if stored is not None else None
    except Exception as err:  # noqa: BLE001
        log.warning("api key slot read failed (%s)", type(err).__name__)
        raise ApiKeyError("store-failed", "Could not read the API key on this computer.") from None
    secret = data.get("OPENAI_API_KEY") if isinstance(data, dict) else None
    if not isinstance(secret, str) or not secret:
        raise ApiKeyError("secret-missing", "This account no longer holds its API key. Paste it again.")
    return secret


def _refuse_if_live(profile: Mapping[str, Any]) -> None:
    agent_key = profile["agentKey"]
    if agent_key in _SLOT_KEY_AGENTS and _store().list()["defaults"].get(agent_key) == profile["id"]:
        raise ApiKeyError("account-active", "This account is in use. Switch to another account first.")


def key_present(profile: Mapping[str, Any]) -> bool:
    """Whether the account still holds its key, read the way ``read_secret``
    reads it. Never returns or logs the key."""
    try:
        return bool(read_secret(profile))
    except ApiKeyError as err:
        return err.code != "secret-missing"


def read_secret(profile: Mapping[str, Any]) -> str:
    """Backend use only. No message handler may return this value."""
    if profile.get("agentKey") in _SLOT_KEY_AGENTS:
        return _read_slot_key(profile)
    try:
        secret = _vault().read_app_secret(SECRET_NAME_PREFIX + str(profile["id"]))
    except Exception as err:  # noqa: BLE001
        log.warning("api key secret read failed (%s)", type(err).__name__)
        raise ApiKeyError("store-failed", "Could not read from this computer's keychain.") from None
    if secret is None:
        raise ApiKeyError("secret-missing", "This API key is no longer in the keychain. Paste it again.")
    return secret


def _require(profile_id: Any) -> dict[str, Any]:
    profile = _store().get(str(profile_id or ""))
    if not is_api_key(profile):
        raise ApiKeyError("not-found", "This API key account no longer exists.")
    return profile


def _claude_login_policy() -> bool:
    for path in (_vault()._real_home / ".claude" / "settings.json", *MANAGED_CLAUDE_SETTINGS):
        try:
            settings = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(settings, dict) and any(key in settings for key in CLAUDE_LOGIN_POLICY_KEYS):
            return True
    return False


def pane_default_slot(agent_key: str) -> str:
    """The pane default when it is an API key account, else "". Reads the same
    choice ``cli_profiles.set_pane_default`` stores."""
    from . import app

    getter = getattr(app.cli_profiles_store, "get_pane_default", None)
    chosen = getter(agent_key) if callable(getter) else None
    profile = app.cli_profiles_store.get(chosen) if chosen else None
    return str(chosen) if is_api_key(profile) and profile.get("agentKey") == agent_key else ""


def wake_verdict(agent_key: str, recorded_pin: str) -> str:
    """What an API key means for a chat's wake of a pane recorded on
    ``recorded_pin``: "key" when it can only come back on that key, "unclear"
    when it might come back on a key it was not on, or off the one it was on,
    and "" when no key is involved.

    The key a new spawn lands on is claude's pane default or codex's live
    account. Whether a restored claude pane keeps its pin or follows that
    default is the window's to say (``accountFollow``), and a pane reopened
    without a placeholder always follows it. So only a pin equal to that key
    gives the same answer both ways."""
    if agent_key not in SUPPORTED_AGENT_KEYS:
        return ""
    target = pane_default_slot(agent_key)
    if agent_key in _SLOT_KEY_AGENTS:
        active = _store().list()["defaults"].get(agent_key)
        target = active if active and is_api_key(_store().get(active)) else ""
        if not target and is_active_api_key_account(agent_key, _store()):
            return "unclear"  # A switch that stopped midway left a key live.
    if not target and not is_api_key(_store().get(recorded_pin)):
        return ""
    return "key" if recorded_pin == target else "unclear"


def logins_first(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The same ranking with API key accounts last: an account that costs
    nothing more is always tried before one that charges by use."""
    return sorted(candidates, key=lambda row: is_api_key(_store().get(str(row["slotId"]))))


def _record_move(service: Any, incident: Any, profile_id: str) -> None:
    from .quota_failover import Transaction

    now = service._now()
    move = Transaction(
        incident=incident, agent_key=incident.agent_key, auth_scope=incident.auth_scope,
        from_slot_id=incident.outgoing_slot_id, to_slot_id=profile_id, automatic=True,
        idempotency_key=f"auto:{incident.id}:{profile_id}", switch_mode="restart",
        restart_strategy="resume", epoch=incident.epoch, now=now,
    )
    move.state, move.swapped, move.committed_at = "committed", True, now
    service.store.record(move, now=now)


async def _folder_login_with_quota(service: Any, incident: Any) -> dict[str, Any] | None:
    """The subscription account with the most confirmed quota that signed in
    only inside its own config dir. Its slot is empty, so failover reads it as
    signed out and no swap can reach it, but a pane pinned to it runs on it.
    Only a current reading counts: a guess here would stop a pane that a key
    could have kept running."""
    try:
        rows = await service.candidates("claude")
    except Exception as err:  # noqa: BLE001 - the key stays the answer, as it was
        log.warning("api key takeover: candidates unavailable (%s)", type(err).__name__)
        return None
    rows = [
        row for row in rows
        if row["excluded"] == "signed-out" and row["tier"] == "fresh-headroom"
        and row["slotId"] != incident.outgoing_slot_id
    ]

    def usable() -> list[dict[str, Any]]:
        vetoed = service._ledger_vetoes("claude", [str(row["slotId"]) for row in rows])
        found = []
        for row in rows:
            profile = _store().get(row["slotId"])
            if profile is None or is_api_key(profile) or row["slotId"] in vetoed:
                continue
            if _vault().account_dir_signed_in(row["slotId"]):
                found.append(row)
        return found

    best = max(await vault_to_thread(usable), key=lambda row: row["headroom"] or 0.0, default=None)
    return _store().get(best["slotId"]) if best else None


async def take_over(service: Any, incident: Any) -> bool:
    """Every login is out: move the panes on claude's live login to an API key
    account the user opened to this. Claude's live login is never swapped for a
    key, so instead of a transaction the new default goes to ``paneDefaults``
    and each window reopens its panes, leaving any that are busy.

    A subscription account with confirmed quota in its own folder is not out,
    so it takes the panes instead of the key, the same way and at no charge.

    Runs only when the live login itself ran out: a pinned account running out
    leaves the live login's quota unspent, and that must cost nothing. Counts
    against the automatic-switch budget like any other swap."""
    from . import app

    if incident.agent_key != "claude" or incident.outgoing_slot_id != service._current_slot("claude"):
        return False
    target = next(
        (p for p in _store().list()["profiles"]
         if p.get("agentKey") == "claude" and is_api_key(p) and p.get("autoSwitch") is True
         and p.get("id") != incident.outgoing_slot_id),
        None,
    )
    if target is None or login_policy_blocks("claude"):
        return False
    if service.audit_degraded:
        service._stop_incident(incident, "api-key-takeover-paused")
        return True
    if service._budget_retry_after("claude", incident.auth_scope) > 0:
        service._stop_incident(incident, "auto_budget_exhausted")
        return True
    folder_login = await _folder_login_with_quota(service, incident)
    outcome = "folder-login-takeover" if folder_login else "api-key-takeover"
    target = folder_login or target
    # The same row an automatic swap writes, so this move counts against the
    # same 10-minute spacing. Written first: a move that cannot be counted is not
    # made.
    try:
        _record_move(service, incident, target["id"])
    except Exception as err:  # noqa: BLE001
        log.warning("api key takeover not recorded (%s)", type(err).__name__)
        service._stop_incident(incident, f"{outcome}-unrecorded")
        return True
    try:
        panes = [
            row["paneId"] for row in service._affected_terminals(incident.auth_scope)
            if row.get("paneId") and row.get("credentialSource") == "vault"
        ]
        _store().set_pane_default("claude", target["id"])
    except Exception as err:  # noqa: BLE001
        log.warning("api key takeover not applied (%s)", type(err).__name__)
        service._stop_incident(incident, f"{outcome}-failed")
        return True
    service._stop_incident(incident, outcome)
    await app.broadcast_main_windows(make_event(TAKEOVER_EVENT, {
        "agentKey": "claude", "profileId": target["id"], "name": target.get("name"), "paneIds": panes,
        "paid": folder_login is None,
    }))
    from .ws_handlers import _broadcast_profiles_changed

    # The move is done and told; a list that stays stale until the next read
    # must not turn it into a failed quota report.
    try:
        await _broadcast_profiles_changed("api-key")
    except Exception as err:  # noqa: BLE001
        log.warning("api key takeover: accounts refresh failed (%s)", type(err).__name__)
    return True


def _is_windows(vault: Any) -> bool:
    return getattr(vault, "_platform", "") == "win32"


def helper_file(vault: Any) -> str:
    return WINDOWS_HELPER_FILE if _is_windows(vault) else HELPER_FILE


def _windows_helper_script(vault: Any, name: str) -> str:
    """Print the key from its DPAPI-wrapped file: only the same Windows
    account can unwrap it (osplat._windows ``write_private``)."""
    path = str(vault.app_secret_path(name)).replace("'", "''")
    magic = DPAPI_MAGIC.decode("ascii").rstrip("\n")
    return (
        "$ErrorActionPreference = 'Stop'\r\n"
        "Add-Type -AssemblyName System.Security\r\n"
        f"$bytes = [System.IO.File]::ReadAllBytes('{path}')\r\n"
        f"$magic = [System.Text.Encoding]::ASCII.GetBytes('{magic}' + [char]10)\r\n"
        "$wrapped = $bytes[$magic.Length..($bytes.Length - 1)]\r\n"
        "$plain = [System.Security.Cryptography.ProtectedData]::Unprotect("
        "[byte[]]$wrapped, $null, [System.Security.Cryptography.DataProtectionScope]::CurrentUser)\r\n"
        "[Console]::Out.Write([System.Text.Encoding]::UTF8.GetString($plain))\r\n"
    )


def _helper_command(vault: Any, helper: Path) -> str:
    """The ``apiKeyHelper`` value. On Windows it runs the script through
    powershell.exe, with forward slashes so cmd and Git Bash read it alike."""
    if _is_windows(vault):
        return (
            "powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass "
            f'-File "{helper.as_posix()}"'
        )
    return shlex.quote(str(helper))


def _helper_script(vault: Any, profile_id: str) -> str:
    name = SECRET_NAME_PREFIX + profile_id
    if _is_windows(vault):
        return _windows_helper_script(vault, name)
    if vault._app_secrets_in_keychain:
        read = (
            f"/usr/bin/security find-generic-password -a {shlex.quote(getpass.getuser())} "
            f"-s {shlex.quote(vault.app_secret_service(name))} -w"
        )
    else:
        read = f"cat {shlex.quote(str(vault.app_secret_path(name)))}"
    return f"#!/bin/sh\nexec {read}\n"


#: Credential variables a copied settings.json's env may not carry into a key pane.
_SETTINGS_ENV_CREDENTIALS = frozenset({"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"})


def user_settings_without_env_credentials(vault: Any) -> tuple[dict[str, Any], bool]:
    """The user's ``~/.claude/settings.json`` with the credential variables
    taken out of its ``env``, and whether it carried any.

    Claude Code loads settings' env into its own process, where a credential
    outranks the account the pane runs on (its key helper, or its own
    sign-in): the pane would bill the user's own token while showing the
    account. Other entries (ANTHROPIC_BASE_URL and the like) stay."""
    try:
        user = json.loads((vault._real_home / ".claude" / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        user = {}
    settings = dict(user) if isinstance(user, dict) else {}
    env = settings.get("env")
    if not isinstance(env, dict):
        return settings, False
    kept = {k: v for k, v in env.items() if k not in _SETTINGS_ENV_CREDENTIALS}
    settings["env"] = kept
    return settings, len(kept) != len(env)


def write_account_dir_settings(vault: Any, directory: Path, profile_id: str) -> None:
    """Point this account dir at a helper that prints the key on demand, so the
    key never sits in a pane's environment or in a file Claude Code reads.

    ``settings.json`` is the user's own, copied rather than linked, plus
    ``apiKeyHelper``. It is refreshed on every spawn. The helper holds no key:
    it only names where the key is stored."""
    helper = directory / helper_file(vault)
    osplat.secret_files.write_private_plain(helper, _helper_script(vault, profile_id).encode("utf-8"))
    helper.chmod(0o700)
    # The spawn strips credentials from the environment (CLAUDE_ENV_OVERRIDES);
    # the copied settings must not bring them back.
    user, _ = user_settings_without_env_credentials(vault)
    settings = {**user, "apiKeyHelper": _helper_command(vault, helper)}
    target = directory / "settings.json"
    if target.is_symlink():
        target.unlink()
    osplat.secret_files.write_private_plain(target, json.dumps(settings, indent=2).encode("utf-8"))


def create(
    agent_key: Any, name: Any, secret: Any, monthly_reminder: Any = None, scope: Any = None,
) -> dict[str, Any]:
    agent = _validate_agent(agent_key)
    if _PLATFORM_BY_IMPL.get(osplat.impl_name, "") not in delivery(agent).platforms:
        raise ApiKeyError("unsupported-platform", "API key accounts for this CLI are not available on this computer yet.")
    clean_name = _validate_name(name)
    reminder = _validate_reminder(monthly_reminder)
    clean_scope = _validate_scope(agent, scope)
    clean_secret = validate_secret(agent, secret, clean_scope)
    if login_policy_blocks(agent):
        raise ApiKeyError("login-policy", "This CLI's login policy does not allow adding an API key account.")
    profile = _store().create_api_key(
        agent_key=agent, name=clean_name, last4=clean_secret[-4:], monthly_reminder_usd=reminder,
        scope=clean_scope,
    )
    try:
        if agent not in _SLOT_KEY_AGENTS:
            _vault().mark_api_key_slot(agent, profile["id"])
        _write_key(agent, profile["id"], clean_secret)
    except Exception:
        _store().delete(profile["id"])
        raise
    return profile


def update(profile_id: Any, fields: Mapping[str, Any]) -> dict[str, Any]:
    profile = _require(profile_id)
    changes: dict[str, Any] = {}
    if "name" in fields:
        changes["name"] = _validate_name(fields["name"])
    if "monthlyReminderUsd" in fields:
        changes["monthlyReminderUsd"] = _validate_reminder(fields["monthlyReminderUsd"])
    if "autoSwitch" in fields:
        if not isinstance(fields["autoSwitch"], bool):
            raise ApiKeyError("invalid-auto-switch", "Choose on or off.")
        changes["autoSwitch"] = fields["autoSwitch"]
    if "allowAgents" in fields:
        if not isinstance(fields["allowAgents"], bool):
            raise ApiKeyError("invalid-allow-agents", "Choose on or off.")
        changes["allowAgents"] = fields["allowAgents"]
    updated = _store().update_api_key(profile["id"], changes)
    if changes.get("monthlyReminderUsd") is not None:
        _note_reminder_amount(profile["id"], changes["monthlyReminderUsd"])
    return updated


def _note_reminder_amount(profile_id: str, amount: float) -> None:
    """Tell spend_reminder the amount just set, so a lowering made between
    two calls is still known as one."""
    from . import app, spend_reminder

    db = getattr(app, "database", None)
    if db is None:
        return
    try:
        spend_reminder.note_amount(db, profile_id, spend_reminder.month_window()[0], amount)
    except Exception as err:  # noqa: BLE001 - the amount is saved; only the reminder bookkeeping missed it
        log.warning("spend reminder: noting the amount failed (%s)", type(err).__name__)


def replace_secret(profile_id: Any, secret: Any) -> dict[str, Any]:
    profile = _require(profile_id)
    _refuse_if_live(profile)
    clean_secret = validate_secret(profile["agentKey"], secret, profile.get("scope"))
    _write_key(profile["agentKey"], profile["id"], clean_secret)
    return _store().update_api_key(profile["id"], {"last4": clean_secret[-4:]})


def delete(profile_id: Any) -> None:
    profile = _require(profile_id)
    _refuse_if_live(profile)
    from .ws_handlers import _running_account_dir_terminals, _running_api_key_terminals, _running_login_terminals

    if (
        _running_login_terminals(profile["agentKey"], profile["id"])
        or _running_account_dir_terminals(profile["id"])
        or _running_api_key_terminals(profile["id"])
    ):
        raise ApiKeyError("account-in-use", "A pane is using this account. Close it before deleting the account.")
    drop_pane_keys(profile["agentKey"], _pane_dirs(profile["agentKey"]), profile["id"])
    # The secret goes first: a failure keeps the account, so the key is never
    # left behind with nothing in the app pointing at it.
    _write_key(profile["agentKey"], profile["id"], None)
    (_vault().account_dir_path(profile["id"]) / helper_file(_vault())).unlink(missing_ok=True)
    _store().delete(profile["id"])


def _probe_request(agent_key: str, secret: str) -> tuple[str, dict[str, str]]:
    if agent_key == "claude":
        return "https://api.anthropic.com/v1/models?limit=1", {"x-api-key": secret, "anthropic-version": "2023-06-01"}
    return "https://api.openai.com/v1/models", {"Authorization": f"Bearer {secret}"}


async def _http_status(url: str, headers: dict[str, str]) -> int:
    async with httpx.AsyncClient(timeout=PROBE_TIMEOUT_S, verify=await default_ssl_context(), follow_redirects=False) as client:
        return (await client.get(url, headers=headers)).status_code


async def probe(
    agent_key: str,
    secret: str,
    fetch_status: Callable[[str, dict[str, str]], Awaitable[int]] = _http_status,
) -> str:
    """Ask the vendor whether the key works. ``ok``, ``rejected``, or
    ``unknown`` when the answer says nothing about the key (offline, rate
    limited, a vendor outage). Sent only to the vendor that issued the key, so
    a CLI with no known endpoint is never probed."""
    if agent_key not in ("claude", "codex"):
        return "unknown"
    url, headers = _probe_request(agent_key, secret)
    try:
        status = await fetch_status(url, headers)
    except Exception as err:  # noqa: BLE001 - offline is an answer, and the error text stays out of logs
        log.info("api key probe failed (%s)", type(err).__name__)
        return "unknown"
    if status == 200:
        return "ok"
    return "rejected" if status in (401, 403) else "unknown"


async def _broadcast(reason: str) -> None:
    from .ws_handlers import _broadcast_profiles_changed

    await _broadcast_profiles_changed(reason)


async def _answer(session: "Session", msg_id: str, msg_type: str, work: Callable[[], Awaitable[dict[str, Any]]]) -> None:
    from . import app

    try:
        # Plugin windows share this socket. Keys are managed from Settings only.
        if not app.is_main_window(session):
            raise ApiKeyError("main-window-only", "API keys can only be managed in Settings.")
        result = await work()
    except ApiKeyError as err:
        result = {"ok": False, "error": err.message, "error_code": err.code}
    except Exception as err:  # noqa: BLE001 - answer instead of dropping; the payload may hold a key
        log.warning("%s failed (%s)", msg_type, type(err).__name__)
        result = {"ok": False, "error": "Something went wrong.", "error_code": "internal-error"}
    await session.send_json(make_response(msg_id, msg_type, result))


async def _under_switch_lock(profile_id: Any, work: Callable[..., Any], *args: Any) -> Any:
    """A switch reads who is active and captures that slot, so a change to a
    slot must not land in between."""
    profile = await asyncio.to_thread(_require, profile_id)
    async with _vault().switch_lock(str(profile["agentKey"])):
        return await vault_to_thread(work, *args)


async def ws_create(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    async def work() -> dict[str, Any]:
        profile = await asyncio.to_thread(
            create, payload.get("agentKey"), payload.get("name"), payload.get("secret"),
            payload.get("monthlyReminderUsd"), payload.get("scope"),
        )
        await _broadcast("api-key")
        return {"ok": True, "profile": profile}

    await _answer(session, msg_id, msg_type, work)


async def ws_update(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    async def work() -> dict[str, Any]:
        fields = {
            name: payload[name]
            for name in ("name", "monthlyReminderUsd", "autoSwitch", "allowAgents") if name in payload
        }
        profile = await asyncio.to_thread(update, payload.get("id"), fields)
        await _broadcast("api-key")
        return {"ok": True, "profile": profile}

    await _answer(session, msg_id, msg_type, work)


async def ws_replace_secret(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    async def work() -> dict[str, Any]:
        profile = await _under_switch_lock(payload.get("id"), replace_secret, payload.get("id"), payload.get("secret"))
        await _broadcast("api-key")
        return {"ok": True, "profile": profile}

    await _answer(session, msg_id, msg_type, work)


async def ws_delete(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    async def work() -> dict[str, Any]:
        await _under_switch_lock(payload.get("id"), delete, payload.get("id"))
        await _broadcast("api-key")
        return {"ok": True}

    await _answer(session, msg_id, msg_type, work)


async def ws_test(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    """Try a pasted key (``agentKey`` + ``secret``) or a stored one (``id``)."""

    async def work() -> dict[str, Any]:
        profile_id = payload.get("id")
        if profile_id is not None:
            profile = await asyncio.to_thread(_require, profile_id)
            agent = str(profile["agentKey"])
            secret = await asyncio.to_thread(read_secret, profile)
        else:
            agent = _validate_agent(payload.get("agentKey"))
            secret = validate_secret(agent, payload.get("secret"), payload.get("scope"))
        return {"ok": True, "result": await probe(agent, secret)}

    await _answer(session, msg_id, msg_type, work)


async def ws_store_check(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    """Whether a key can be saved here right now (store_available)."""

    async def work() -> dict[str, Any]:
        return {"ok": True, "available": await vault_to_thread(store_available)}

    await _answer(session, msg_id, msg_type, work)


MESSAGE_HANDLERS: dict[str, Callable[..., Any]] = {
    "cli_profiles.api_key_store_check": ws_store_check,
    "cli_profiles.api_key_create": ws_create,
    "cli_profiles.api_key_update": ws_update,
    "cli_profiles.api_key_replace": ws_replace_secret,
    "cli_profiles.api_key_delete": ws_delete,
    "cli_profiles.api_key_test": ws_test,
}
