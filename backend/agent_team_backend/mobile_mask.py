"""Masking credentials out of what goes to a phone, before it is sealed.

A port of the relay's ``maskSecrets`` (Navide-Server server/src/mobile-relay.ts,
SECRET_PATTERNS and MASK), character for character: with end-to-end
encryption the relay no longer sees the text, so this computer masks it
first. apps/docs/mobile/vectors/mobile-mask-v1.json holds the cases both sides
must agree on.

JavaScript and Python regular expressions differ in ways that matter here,
and each is matched explicitly rather than left to the defaults:

- ``\\s`` is JavaScript's whitespace set (``_JS_SPACE``), not Python's.
- ``\\b``, ``\\d`` and case folding are ASCII only (``re.ASCII``), as in a
  JavaScript pattern without the ``u`` flag.
- ``$`` without the ``m`` flag is the end of the input (``\\Z``).
- The text is matched as UTF-16 code units, as JavaScript sees it: a
  character outside the BMP counts as two, so length limits such as
  ``{4,}`` agree on emoji.
"""

from __future__ import annotations

import re
from collections.abc import Callable

MASK = "••••••"

#: JavaScript's \s (WhiteSpace and LineTerminator).
_JS_SPACE = "\t\n\v\f\r    -     　﻿"
_S = f"[{_JS_SPACE}]"

_A = re.ASCII
PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(-----END [A-Z ]*PRIVATE KEY-----|\Z)", _A),
    re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{16,}", _A),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}", _A),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}", _A),
    re.compile(r"\bglpat-[A-Za-z0-9_-]{16,}", _A),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}", _A),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b", _A),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b", _A),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}", _A),
    re.compile(r"\bnv[ms]_[A-Za-z0-9_-]{20,}", _A),
    re.compile(rf"\b(Bearer|Basic){_S}+[A-Za-z0-9._~+/=-]{{12,}}", _A | re.IGNORECASE),
    # Written another way than the relay's, with the same result: the relay looks from each
    # part of a name, this from its beginning only, so a long one takes no longer.
    re.compile(
        r"(?<![A-Za-z0-9_.-])(?=[A-Za-z0-9_.-]*?(?:api[_-]?key|secret|token|passw(?:or)?d|pwd|private[_-]?key|access[_-]?key))"
        rf"([A-Za-z0-9_.-]++)({_S}*+[:=]{_S}*[\"']?)([^{_JS_SPACE}\"'&,;•]{{4,}})",
        _A | re.IGNORECASE,
    ),
    re.compile(r"\b(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[A-Za-z])[A-Za-z0-9_-]{40,}", _A),
)

_BEARER = re.compile(r"(Bearer|Basic)\Z", _A | re.IGNORECASE)


def _to_units(text: str) -> str:
    """Each character outside the BMP as its two surrogate code units."""
    out = []
    for ch in text:
        point = ord(ch)
        if point < 0x10000:
            out.append(ch)
        else:
            point -= 0x10000
            out.append(chr(0xD800 + (point >> 10)) + chr(0xDC00 + (point & 0x3FF)))
    return "".join(out)


def _from_units(units: str) -> str:
    return units.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


def _replace(match: re.Match[str]) -> str:
    # The relay's callback is (m, a, b): with two or more groups those are
    # groups 1 and 2; with fewer, ``b`` is not a string and the whole match
    # is masked.
    groups = match.groups()
    a = groups[0] if groups else None
    b = groups[1] if len(groups) > 1 else None
    if a is not None and _BEARER.match(a):
        return f"{a} {MASK}"
    if a is not None and b is not None and re.search(r"[:=]", b):
        return f"{a}{b}{MASK}"
    return MASK


def mask_secrets(text: str) -> str:
    """``text`` with anything that looks like a credential replaced by MASK."""
    out = _to_units(text)
    for pattern in PATTERNS:
        out = pattern.sub(_replace, out)
    return _from_units(out)


# ---- mask, then cut ------------------------------------------------------------

ELLIPSIS = "…"


def _mask_spans(text: str) -> list[tuple[int, int]]:
    spans, start = [], text.find(MASK)
    while start != -1:
        spans.append((start, start + len(MASK)))
        start = text.find(MASK, start + len(MASK))
    return spans


def _cut(text: str, limit: int, width: Callable[[str], int]) -> str:
    """``text`` within ``limit`` (measured by ``width``), ending in "…" when
    cut, and never inside a mask: a cut that would land in one drops the
    whole mask, so a half "•••" never stands for a value that was there."""
    if width(text) <= limit:
        return text
    room = limit - width(ELLIPSIS)
    end, used = 0, 0
    for ch in text:
        w = width(ch)
        if used + w > room:
            break
        used += w
        end += 1
    for start, stop in _mask_spans(text):
        if start < end < stop:
            end = start
            break
    return text[:end] + ELLIPSIS


def _utf16(text: str) -> int:
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def _utf8(text: str) -> int:
    return len(text.encode("utf-8"))


def cut_utf16(text: str, limit: int) -> str:
    """Cut already-masked text to ``limit`` UTF-16 code units."""
    return _cut(text, limit, _utf16)


def cut_chars(text: str, limit: int) -> str:
    """Cut already-masked text to ``limit`` characters (code points)."""
    return _cut(text, limit, len)


def cut_utf8(text: str, limit: int) -> str:
    """Cut already-masked text to ``limit`` UTF-8 bytes."""
    return _cut(text, limit, _utf8)


def mask_and_cut_utf16(text: str, limit: int) -> str:
    """Mask first, then cut to ``limit`` UTF-16 code units (prompt title, body
    and option labels): cutting first could split a key so that what is left
    no longer looks like one, and would go out in the clear."""
    return _cut(mask_secrets(text), limit, _utf16)


def mask_and_cut_utf8(text: str, limit: int) -> str:
    """Mask first, then cut to ``limit`` UTF-8 bytes (a reply's text)."""
    return _cut(mask_secrets(text), limit, _utf8)
