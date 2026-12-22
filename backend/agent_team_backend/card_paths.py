"""The paths on a confirmation card that leaves this computer.

A full path names the user and often a client or a project. A card sent away
says a file by its path inside the workspace; outside it, by its last folder
and its name (``…/Downloads/report.pdf``), so two files of one name still read
apart. In a command or a value only the user's own folder is replaced, by
``~``: what is approved has to read in full. The window keeps the full path.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

#: Detail fields that hold one path.
PATH_FIELDS = frozenset({"location", "folder", "path", "workspace", "cwd"})
#: Fields a path can be inside of, among other words.
_WORDS_WITH_PATHS = frozenset({"command", "args", "new_value", "from", "to", "text_lines"})
#: A user's own folder on macOS, Linux or Windows.
_HOME = r"(?:/Users/[^/\\\s'\":]+|/home/[^/\\\s'\":]+|/root|[A-Za-z]:[\\/]Users[\\/][^/\\\s'\":]+)"
_UNDER_HOME = re.compile(rf"(?<![\w.~/\\]){_HOME}(?=[/\\\s'\":,;)]|$)")
_ABSOLUTE = re.compile(r"(?:/|~[/\\]|[A-Za-z]:[\\/]|\\\\).*", re.S)


def _parts(path: str) -> list[str]:
    return [p for p in re.split(r"[/\\]+", path) if p]


def _tail(parts: list[str], root: str) -> str:
    """``parts`` under ``root`` ("~" or ""): all of a short one, else the last two."""
    if len(parts) > 2:
        return "/".join([*([root] if root else []), "\u2026", *parts[-2:]])
    return "/".join([root, *parts])


def _home_out(text: str) -> str:
    """``text`` with every user's own folder in it said as ``~``, and nothing else changed."""
    home = str(Path.home())
    if len(_parts(home)) > 1:
        text = re.sub(rf"(?<![\w.~/\\]){re.escape(home)}(?=[/\\]|[^\w.-]|$)", "~", text)
    return _UNDER_HOME.sub("~", text)


def short_path(path: str, workspace: str = "") -> str:
    """One path as a card sent away says it; a relative one, or a name, as it is."""
    if not _ABSOLUTE.fullmatch(path):
        return path
    parts, root = _parts(path), _parts(workspace)
    if ".." in parts:
        return _home_out(path)  # where it leads is not where it reads
    if root and len(parts) > len(root) and parts[:len(root)] == root:
        return "/".join(parts[len(root):])
    home = _parts(str(Path.home()))
    if parts[:1] == ["~"]:
        return _tail(parts[1:], "~")
    if len(home) > 1 and parts[:len(home)] == home:
        return _tail(parts[len(home):], "~")
    under = re.match(rf"{_HOME}(?=[/\\]|$)", path)
    if under:
        return _tail(_parts(path[under.end():]), "~")
    return "\u2026/" + "/".join(parts[-2:]) if len(parts) > 2 else path


def _within(value: Any) -> Any:
    if isinstance(value, str):
        return _home_out(value)
    if isinstance(value, dict):
        return {k: v if k == "label_key" else _within(v) for k, v in value.items()}
    return [_within(v) for v in value] if isinstance(value, (list, tuple)) else value


def _detail(detail: dict[str, Any], workspace: str) -> dict[str, Any]:
    out = dict(detail)
    for key, value in detail.items():
        if key in PATH_FIELDS and isinstance(value, str):
            out[key] = short_path(value, workspace)
        elif key in _WORDS_WITH_PATHS:
            out[key] = _within(value)
        elif key == "sync" and isinstance(value, dict):
            out[key] = _detail(value, workspace)
    return out


def short(request: dict[str, Any]) -> dict[str, Any]:
    """``request`` with the paths of its items shortened; itself unchanged.
    A text the user is asked to read (a memory file, a note) stays as written."""
    workspace = str(request.get("workspace") or (request.get("requester") or {}).get("workspace") or "")
    items = []
    for item in request.get("items") or []:
        if isinstance(item, dict):
            item = dict(item)
            if isinstance(item.get("detail"), dict):
                item["detail"] = _detail(item["detail"], workspace)
            for key in ("label", "hint"):
                if isinstance(item.get(key), str):
                    one = _ABSOLUTE.fullmatch(item[key]) and " " not in item[key]
                    item[key] = short_path(item[key], workspace) if one else _home_out(item[key])
        items.append(item)
    return {**request, "items": items}
