"""Where a claude pane runs, for the account switch (plan fb667e, scheme A).

Every claude account has exactly one login, in its own config dir; one
account owns the real ``~/.claude``. An account switch moves no credential:
it re-points the pane at the target account's dir and restarts it with
``--resume``. These three calls are the switch's only view of that layout.

The credential vault owns the layout (``claude_config_dir``,
``claude_spawn_env``, ``claude_signed_in``). Until a vault provides them,
the fallbacks below read the same layout from what the vault already has:
the owner of ``~/.claude`` is the profiles store's ``homeOwners["claude"]``
when recorded, else the built-in Default. Blocking (directory, Keychain).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .credential_vault import ACCOUNT_DIR_DIRNAME, DEFAULT_SLOT_ID

AGENT = "claude"
#: Spawn environment that makes claude use the real ~/.claude: any
#: CLAUDE_CONFIG_DIR, even one naming ~/.claude, moves Claude Code onto a
#: path-hashed Keychain item that holds no login.
_HOME_ENV_REMOVE = ("CLAUDE_CONFIG_DIR",)


def _slot(slot_id: str | None) -> str:
    return str(slot_id or DEFAULT_SLOT_ID)


def home_owner() -> str:
    """The account whose login lives in the real ``~/.claude``."""
    from . import app

    getter = getattr(app.cli_profiles_store, "get_home_owner", None)
    owner = getter(AGENT) if callable(getter) else None
    return str(owner or DEFAULT_SLOT_ID)


def config_dir(vault: Any, slot_id: str | None) -> Path:
    slot = _slot(slot_id)
    fn = getattr(vault, "claude_config_dir", None)
    if callable(fn):
        return Path(fn(slot))
    if slot == home_owner():
        return Path(vault._real_home) / ".claude"
    if slot == DEFAULT_SLOT_ID:
        return Path(vault.slot_dir(AGENT, slot)) / ACCOUNT_DIR_DIRNAME
    return Path(vault.account_dir_path(slot))


def is_home(vault: Any, slot_id: str | None) -> bool:
    """Whether the account's dir is the real ``~/.claude``."""
    fn = getattr(vault, "claude_owns_home", None)
    if callable(fn):
        return bool(fn(_slot(slot_id)))
    home =Path(vault._real_home) / ".claude"
    return os.path.normcase(os.fspath(config_dir(vault, slot_id))) == os.path.normcase(os.fspath(home))


def spawn_env(vault: Any, slot_id: str | None) -> tuple[dict[str, str], list[str]]:
    """``(env_set, env_remove)`` that runs claude on the account's dir."""
    slot = _slot(slot_id)
    fn = getattr(vault, "claude_spawn_env", None)
    if callable(fn):
        env_set, env_remove = fn(slot)
        return dict(env_set), list(env_remove)
    if is_home(vault, slot):
        return {}, list(_HOME_ENV_REMOVE)
    if slot != DEFAULT_SLOT_ID:
        vault.prepare_account_dir(slot)
        env_set, env_remove = vault.account_dir_spawn_env(slot)
        return dict(env_set), list(env_remove)
    return {"CLAUDE_CONFIG_DIR": os.fspath(config_dir(vault, slot))}, []


def signed_in(vault: Any, slot_id: str | None) -> bool:
    """Whether the account's dir holds a login the CLI can start on."""
    slot = _slot(slot_id)
    fn = getattr(vault, "claude_signed_in", None)
    if callable(fn):
        return bool(fn(slot))
    try:
        if is_home(vault, slot):
            return vault.read_live(AGENT).secret is not None
        if slot == DEFAULT_SLOT_ID:
            return False
        return bool(vault.account_dir_signed_in(slot))
    except Exception:  # noqa: BLE001 — an unreadable login is not a usable one
        return False
