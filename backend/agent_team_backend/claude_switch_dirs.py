"""Where a claude pane runs, for the account switch (plan fb667e, scheme A).

Every claude account has exactly one login, in its own config dir; one
account owns the real ``~/.claude``. An account switch moves no credential:
it re-points the pane at the target account's dir and restarts it with
``--resume``. These calls are the switch's only view of that layout, which
the credential vault owns (``claude_config_dir`` and its siblings).
Blocking (directory, Keychain).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


def config_dir(vault: Any, slot_id: str | None) -> Path:
    return Path(vault.claude_config_dir(slot_id))


def is_home(vault: Any, slot_id: str | None) -> bool:
    """Whether the account's dir is the real ``~/.claude``."""
    return bool(vault.claude_owns_home(slot_id))


def spawn_env(vault: Any, slot_id: str | None) -> tuple[dict[str, str], list[str]]:
    """``(env_set, env_remove)`` that runs claude on the account's dir."""
    env_set, env_remove = vault.claude_spawn_env(slot_id)
    return dict(env_set), list(env_remove)


def signed_in(vault: Any, slot_id: str | None) -> bool:
    """Whether the account's dir holds a login the CLI can start on. An
    unreadable login is not a usable one."""
    try:
        return bool(vault.claude_signed_in(slot_id))
    except Exception:  # noqa: BLE001
        return False


def sign_in_unknown(vault: Any, slot_id: str | None) -> bool:
    """For an account ``signed_in`` said no to: whether that is not known,
    because its login could not be read. One that reads by now was not
    readable a moment ago."""
    unreadable = getattr(vault, "claude_login_unreadable", None)
    return unreadable is not None and (bool(unreadable(slot_id)) or signed_in(vault, slot_id))
