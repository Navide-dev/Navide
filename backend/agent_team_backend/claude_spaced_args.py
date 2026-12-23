"""Keep a space out of Navide's own path arguments to claude.

Claude Code 2.1.347 refuses to start when a value holding whitespace is
followed by another option word ("Not starting: a file name may have added
--add-dir. If it is for another program, put -- ahead of that program. ..."):
it takes the value for a file name a wildcard split into words, and names the
option that follows. On macOS Navide's app data dir is
``~/Library/Application Support/Agent-Team``, so the ``--mcp-config`` and
``--settings`` files it hands every Claude pane tripped it.

Two changes, both only to arguments Navide wrote (``<flag> <quote_arg(path)>``
with the path under the app data dir), never to the user's own:

- ``--mcp-config`` and ``--settings`` reach their files through a symlink to
  the app data dir that has no space in its path
  (``~/.navide/app-data-links/<hash>``);
- ``--add-dir`` keeps its real path, which is the one its trust record is
  filed under (claude_skills_trust), and moves to the end of the command, so
  no option follows it.

Nothing is linked or moved when the data dir has no space (Linux, most
Windows installs) or when no space-free link can be made (a home dir with a
space in it, a symlink the platform refuses): the command then only has
``--add-dir`` moved last. Older Claude Code reads the same arguments the same
way, so no version check is needed.
"""

from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path
from typing import Any

from .osplat import paths

log = logging.getLogger("agent_team_backend.claude_spaced_args")

#: Flags whose file Navide writes under its app data dir.
LINKED_FLAGS = ("--mcp-config", "--settings")
ADD_DIR = "--add-dir"
LINKS_DIR = (".navide", "app-data-links")


def _spaced(value: str) -> bool:
    return any(c.isspace() for c in value)


def alias_root(data_dir: Path, home: Path) -> Path | None:
    """A space-free symlink to ``data_dir``, made or repaired as needed.
    None when ``data_dir`` has no space or no such link can be made."""
    if not _spaced(str(data_dir)):
        return None
    link = home.joinpath(*LINKS_DIR, hashlib.sha256(str(data_dir).encode("utf-8")).hexdigest()[:12])
    if _spaced(str(link)):
        return None
    try:
        if link.is_symlink() and os.readlink(link) == str(data_dir):
            return link
        link.parent.mkdir(parents=True, exist_ok=True)
        staged = link.with_name(f"{link.name}.{os.getpid()}.tmp")
        if staged.is_symlink() or staged.exists():
            staged.unlink()
        os.symlink(data_dir, staged, target_is_directory=True)
        os.replace(staged, link)
        return link
    except (OSError, NotImplementedError) as err:
        log.warning("no space-free link to %s: %s", data_dir, err)
        return None


def rewrite(command: Any, *, data_dir: Path, home: Path) -> Any:
    """``command`` (a string, or a shell wrapper whose last element is the
    real command) with Navide's own path arguments rearranged as above."""
    text = str(command[-1]) if isinstance(command, list) else str(command or "")
    prefix = str(data_dir) + os.sep
    updated = text
    if _spaced(str(data_dir)):
        for flag in LINKED_FLAGS:
            for value in _flag_values(text, flag):
                if not value.startswith(prefix):
                    continue
                old = f"{flag} {paths.quote_arg(value)}"
                if old not in updated:
                    continue
                root = alias_root(data_dir, home)
                if root is None:
                    break
                new = f"{flag} {paths.quote_arg(str(root / value[len(prefix):]))}"
                updated = updated.replace(old, new, 1)
    for value in _flag_values(text, ADD_DIR):
        if not (value.startswith(prefix) and _spaced(value)):
            continue
        span = f"{ADD_DIR} {paths.quote_arg(value)}"
        if f" {span}" in updated and not updated.endswith(span):
            updated = updated.replace(f" {span}", "", 1) + f" {span}"
    if updated == text:
        return command
    if isinstance(command, list):
        return [*command[:-1], updated]
    return updated


def _flag_values(text: str, flag: str) -> list[str]:
    from .osplat import terminal_backend

    try:
        tokens = terminal_backend.parse_command(text)
    except (ValueError, OSError):
        return []
    return [after for before, after in zip(tokens, tokens[1:]) if before == flag]
