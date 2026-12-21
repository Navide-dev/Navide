"""Refuses a widget definition or data that carries a credential.

The chat redaction (``channels.redact.redact_secret_strict``) is the base. On
top of it, every string is also checked with invisible characters (zero
width, bidi controls) and whitespace taken out, each list's and object's
strings are checked joined together (so a token split into pieces or into an
array of characters is still one token), so are the strings that follow one
another in layout order across the whole tree (a token split over sibling
rows or nodes), and the token shapes that have a
prefix of their own (``ghp_``, ``AKIA``, ``sk-``…), a JWT and a bearer token
are each checked on their own. A 64-character hex string (a git SHA) is not a
credential and passes.
"""

from __future__ import annotations

import json
import re
from typing import Any

from agent_team_backend.channels.redact import redact_secret_strict

#: Zero-width characters, bidi controls and the BOM: dropped before scanning.
INVISIBLE_RE = re.compile(r"[­᠎​-‏‪-‮⁠-⁤⁦-⁯﻿]")
_SPACE_RE = re.compile(r"\s+")

#: A token's own prefix: a key at any length past 8 characters. Not inside a
#: word (``task-runner`` holds "sk-").
_TOKEN_PREFIX = re.compile(
    r"(?<![A-Za-z0-9])(?:sk-|sk_|pk_|rk_|ghp_|gho_|ghs_|ghu_|ghr_|github_pat_|glpat-|xox[abprs]-|AKIA|ASIA|AIza)"
    r"[A-Za-z0-9_-]{8,}")
_JWT = re.compile(r"eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}")
#: "Bearer <token>" with the space already taken out; the token part must
#: look like one (a digit and an upper-case letter or a symbol), so prose
#: about bearer authentication passes.
_BEARER = re.compile(r"(?i)(?<![A-Za-z0-9])bearer([A-Za-z0-9._~+/=-]{16,})")
_BEARER_TOKEN_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._~+/=-")


def _normalized(text: str) -> str:
    return _SPACE_RE.sub("", INVISIBLE_RE.sub("", text))


def _bearer_token(match: re.Match[str]) -> bool:
    token = match.group(1)
    return any(c.isdigit() for c in token) and any(c.isupper() or c in "._~+/=-" for c in token)


def _flagged(text: str, *, bearer: bool = True) -> bool:
    if not text:
        return False
    if redact_secret_strict(text) != text:
        return True
    if _TOKEN_PREFIX.search(text) or _JWT.search(text):
        return True
    return bearer and any(_bearer_token(m) for m in _BEARER.finditer(text))


def _strings(value: Any, out: list[str]) -> None:
    """Every string in ``value``, object keys included, depth first."""
    if isinstance(value, str):
        out.append(value)
    elif isinstance(value, dict):
        for key, item in value.items():
            out.append(str(key))
            _strings(item, out)
    elif isinstance(value, list):
        for item in value:
            _strings(item, out)


def _containers(value: Any) -> list[list[str]]:
    """The strings directly inside each list and object (keys and values)."""
    groups: list[list[str]] = []
    if isinstance(value, dict):
        groups.append([str(k) for k in value] + [v for v in value.values() if isinstance(v, str)])
        for item in value.values():
            groups.extend(_containers(item))
    elif isinstance(value, list):
        groups.append([v for v in value if isinstance(v, str)])
        for item in value:
            groups.extend(_containers(item))
    return groups


#: How far past its first piece a token split over consecutive strings is looked for.
_RUN_WINDOW = 600
#: How much of a string's end a split token's head may sit in.
_TAIL = 128
#: How far back the tail may move to the start of the word it cut into.
_WORD_BACK = 1024
_TOKEN_CHAR = re.compile(r"[A-Za-z0-9_-]")


def _in_order(value: Any, keys: list[str], values: list[str], mixed: list[str]) -> None:
    """The tree's object keys, its strings, and both with its numbers, each
    in layout (depth-first) order."""
    if isinstance(value, str):
        values.append(value)
        mixed.append(value)
    elif isinstance(value, bool) or value is None:
        return
    elif isinstance(value, (int, float)):
        mixed.append(str(value))
    elif isinstance(value, dict):
        for key, item in value.items():
            keys.append(str(key))
            mixed.append(str(key))
            _in_order(item, keys, values, mixed)
    elif isinstance(value, list):
        for item in value:
            _in_order(item, keys, values, mixed)


def _tail(piece: str) -> str:
    """The last :data:`_TAIL` characters, from the start of the word they cut
    into (so "task-runner" never turns into "sk-runner") when that start is
    at most :data:`_WORD_BACK` further back; past a word longer than that,
    from the next word, or, when the text ends in that word, its last
    :data:`_TAIL` characters."""
    cut = max(0, len(piece) - _TAIL)
    back = cut
    while back > 0 and _TOKEN_CHAR.match(piece[back - 1]) and cut - back < _WORD_BACK:
        back -= 1
    if back == 0 or not _TOKEN_CHAR.match(piece[back - 1]):
        return piece[back:]
    ahead = cut
    while ahead < len(piece) and _TOKEN_CHAR.match(piece[ahead]):
        ahead += 1
    return piece[ahead:] if ahead < len(piece) else piece[cut:]


def _split_over(strings: list[str]) -> bool:
    """A token spread over consecutive strings: from each string's tail, the
    strings after it joined on, up to :data:`_RUN_WINDOW` characters past it.
    Starting at every string keeps a prefix's own boundary (``ghp_`` after
    "Status")."""
    raw = [s for s in strings if _normalized(s)]
    pieces = [_normalized(s) for s in raw]
    for start in range(len(pieces) - 1):
        # The tail is cut from the text with its invisible characters taken out and each run of
        # spaces made one: padding cannot push a head out of it, and a space still marks a word.
        compact = _SPACE_RE.sub(" ", INVISIBLE_RE.sub("", raw[start])).strip()
        window, end = _normalized(_tail(compact)), start + 1
        head = len(window)
        while end < len(pieces) and len(window) - head < _RUN_WINDOW:
            window += pieces[end]
            end += 1
        # The bearer shape only where "Bearer" ends its string: "Bearer" prose followed by
        # any digit in the next string would otherwise pass for a token.
        if _flagged(window, bearer=False):
            return True
        token_head = _bearer_at_end(compact)
        if token_head is not None and any(
                _bearer_token(m) for m in _BEARER.finditer("bearer" + token_head + window[head:])):
            return True
    return False


def _bearer_at_end(text: str) -> str | None:
    """The start of a token when ``text`` ends in the word "Bearer" (a colon
    allowed) or in it and that start; else None. Word boundaries as in
    :data:`_BEARER`: only an ASCII letter or digit joins a word. One pass from
    the end and one along the run it finds, so a long string costs no more
    than reading it."""
    cut = len(text)
    while cut > 0 and text[cut - 1] in _BEARER_TOKEN_CHARS:
        cut -= 1
    run = text[cut:]
    low, at = run.lower(), run.lower().find("bearer")
    while at != -1:
        # The leftmost "Bearer" that starts a word, as the anchored pattern found it.
        if not _ascii_alnum(run[at - 1] if at else text[cut - 1] if cut else ""):
            return run[at + 6:]
        at = low.find("bearer", at + 1)
    rest = text[:cut].rstrip()
    rest = rest[:-1] if rest.endswith(":") else rest
    if rest.lower().endswith("bearer") and not _ascii_alnum(rest[-7:-6]):
        return run
    return None


def _ascii_alnum(char: str) -> bool:
    return len(char) == 1 and char.isascii() and char.isalnum()


def holds_secret(value: Any) -> bool:
    """Whether ``value`` (plain JSON) carries what looks like a credential."""
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
    if _flagged(text) or _flagged(INVISIBLE_RE.sub("", text)):
        return True
    strings: list[str] = []
    _strings(value, strings)
    for item in strings:
        if _flagged(item) or _flagged(_normalized(item)):
            return True
    for group in _containers(value):
        if len(group) > 1 and _flagged(_normalized("".join(group))):
            return True
    keys: list[str] = []
    values: list[str] = []
    mixed: list[str] = []
    _in_order(value, keys, values, mixed)
    return _split_over(values) or _split_over(keys) or _split_over(mixed)
