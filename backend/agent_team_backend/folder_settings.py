"""What the settings a folder brings would do, as far as they can be read: for
the card of folder_start alone. Nothing is decided by it, and what cannot be
read is said so rather than left out."""

from __future__ import annotations

import json
import os
import re
import time
from itertools import islice
from typing import Any

RUNS, ADDRESS, TOOLS, UNSURE = "runs", "address", "tools", "unsure"
#: More files than are read for the card.
MANY = "many"

_RUNS = frozenset({
    "hooks", "command", "commands", "statusline", "apikeyhelper", "awsauthrefresh", "awscredentialexport",
    "gcpauthrefresh", "otelheadershelper", "notify", "discoverycommand", "calltoolcommand", "tooldiscoverycommand",
    "toolcallcommand", "exec", "script", "scripts", "lintcmd", "testcmd", "plugin", "plugins", "enabledplugins",
    "extraknownmarketplaces", "extensions", "nodeoptions", "ldpreload", "path",
})
_ADDRESS = re.compile(r"(baseurl|apibase|apiurl|apihost|endpoint|proxy|apikey|authtoken|accesstoken|modelproviders|"
                      r"customheaders)$|^(provider|providers)$")
_TOOLS = frozenset({"mcp", "mcpserver", "mcpservers"})
#: A larger file is not read: one is gone over in a few milliseconds, so that
#: nothing else in the backend waits for it.
_READ_MAX = 64 * 1024
_FILES_MAX = 200
# Both go over the text once: what never ends runs to the end of the text, so
# nothing is started over from a later place in it.
_LINE_KEY = re.compile(r"^[ \t]*(?:export[ \t]+)?[\"']?([\w.-]+)[\"']?[ \t]*[:=]", re.MULTILINE)
# TOML by the names alone, inline tables included. Parsing it takes minutes for
# a name of many parts, and nothing else runs for up to a second of that.
_TOML_NAME = re.compile(r"(?<![\w.-])([\w.-]++)[\"']?[ \t]*+=|^[ \t]*+\[++([^\]\n]++)", re.MULTILINE)
_COMMENT = re.compile(r'("(?:\\.|[^"\\])*(?:"|\\?\Z))|//[^\n]*|/\*.*?(?:\*/|\Z)', re.DOTALL)


#: Among the names of a file: it has some that were not made out.
_NOT_ALL = "?"
# A name of TOML written another way: with an escape, with a space in it, or
# with a space or a quote next to the dot between two.
_ODD = re.compile(r"\\|\.[ \t\"']|[ \t\"']\.|[\w.-][ \t]++[\w.-]++[\"'][ \t]*+=")
_PLAIN_TABLE = re.compile(r"\[++[^\]\\\n]++\]++[ \t]*+(?:#|\Z)")


def _odd_name(line: str) -> bool:
    line = line.strip()
    if line.startswith("#") or _PLAIN_TABLE.match(line):
        return False
    odd = _ODD.search(line)
    return line.startswith("[") or odd is not None and "=" in line[odd.start():]


def _plain(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _keys(value: Any) -> set[str]:
    found: set[str] = set()
    left = [value]
    while left:
        value = left.pop()
        if isinstance(value, dict):
            found.update(map(_plain, value))
            left.extend(value.values())
        elif isinstance(value, list):
            left.extend(value)
    return found


def _read(path: str) -> set[str]:
    """The names set in one file. Raises when it is of no known form."""
    if os.path.getsize(path) > _READ_MAX:
        raise ValueError("too large")
    with open(path, encoding="utf-8-sig") as fh:
        body = fh.read()
    name = os.path.basename(path)
    if name.endswith((".json", ".jsonc")):
        try:
            return _keys(json.loads(body))
        except ValueError:
            return _keys(json.loads(re.sub(r",(\s*[}\]])", r"\1", _COMMENT.sub(lambda m: m.group(1) or "", body))))
    if name.endswith(".toml"):
        names = [m.group(1) or m.group(2) for m in _TOML_NAME.finditer(body)]
        if not names and body.strip():
            raise ValueError("no names")
        odd = {_NOT_ALL} if any(map(_odd_name, body.splitlines())) else set()
        return odd | {_plain(part) for name in names for part in name.split(".")}
    if name.endswith((".yml", ".yaml")) or name.startswith(".env"):
        found = set(map(_plain, _LINE_KEY.findall(body)))
        return found | ({"command"} if name == ".envrc" else set())
    raise ValueError("no known form")


def kinds(path: str, until: float = float("inf")) -> list[str]:
    """What the file or folder ``path`` would do; ``UNSURE`` with it when a part
    of it cannot be read, is still unread at ``until``, or says none of it. What
    a link leads to away from where ``path`` is is not read."""
    near = os.path.join(os.path.realpath(os.path.dirname(path)), "")
    if not os.path.realpath(path).startswith(near):
        return [UNSURE]
    files = [path]
    found: set[str] = set()
    if os.path.isdir(path):
        files = list(islice(
            (os.path.join(base, name) for base, _folders, names in os.walk(path) for name in names), _FILES_MAX + 1))
        if len(files) > _FILES_MAX or not files:
            found.add(MANY if files else UNSURE)
    for file in sorted(files)[:_FILES_MAX]:
        if time.monotonic() > until:
            found.add(UNSURE)
            break
        try:
            keys = _read(file) if os.path.isfile(file) and os.path.realpath(file).startswith(near) else None
        except (OSError, ValueError, RecursionError):
            keys = None
        here = set() if keys is None else {
            *([RUNS] if keys & _RUNS else []), *([TOOLS] if keys & _TOOLS else []),
            *([ADDRESS] if any(map(_ADDRESS.search, keys)) else []),
        }
        found |= here or {UNSURE}
        if keys and _NOT_ALL in keys:
            found.add(UNSURE)
    return [kind for kind in (RUNS, ADDRESS, TOOLS, UNSURE, MANY) if kind in found]
