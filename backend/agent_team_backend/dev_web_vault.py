"""Dev web mode only: keep app secrets in owner-only files, not the Keychain.

The isolated backend that dev web mode starts (scripts/dev-web/devWebPlugin.ts)
cannot reach the macOS Keychain on purpose: a fake ``security`` goes first on
its PATH and sandbox-exec denies the real one. Every app secret write (the
Navide-Server device token among them) therefore failed there, so that backend
could never link to a relay. The launcher turns this on for its own backend
only, and the vault then keeps app secrets as files under the dev web run dir.

Active only when ``NAVIDE_DEV_WEB`` is exactly "1" and
``NAVIDE_DEV_WEB_SECRETS_DIR`` is set. That directory must lie inside
``NAVIDE_DEV_WEB_DIR``; anything else is refused. It is created 0700 and every
file in it is written 0600 by the vault's own private-file writer.

Never shipped: agent_team_backend.spec excludes this module, so a release
build cannot import it, and scripts/check-no-dev-web.mjs fails a backend build
whose archive still names it.
"""

from __future__ import annotations

import os
from pathlib import Path

from .osplat import secret_files


class DevWebVaultError(RuntimeError):
    """The file vault was asked for and its location is not allowed."""


def secrets_dir() -> Path | None:
    """The directory app secrets live in, or None when the file vault is off."""
    if os.environ.get("NAVIDE_DEV_WEB") != "1":
        return None
    wanted = os.environ.get("NAVIDE_DEV_WEB_SECRETS_DIR", "").strip()
    if not wanted:
        return None
    run_dir = os.environ.get("NAVIDE_DEV_WEB_DIR", "").strip()
    if not run_dir:
        raise DevWebVaultError("NAVIDE_DEV_WEB_SECRETS_DIR needs NAVIDE_DEV_WEB_DIR")
    root = Path(os.path.realpath(run_dir))
    target = Path(os.path.realpath(wanted))
    if target == root or not target.is_relative_to(root):
        raise DevWebVaultError(f"refusing secrets dir {target}: not inside {root}")
    secret_files.make_private_dir(target)
    return target


def secret_path(directory: Path, filename: str) -> Path:
    """``directory / filename``, refused unless the file sits directly in it."""
    path = directory / filename
    if filename in ("", ".", "..") or path.parent != directory:
        raise DevWebVaultError(f"refusing secret file name {filename!r}")
    return path
