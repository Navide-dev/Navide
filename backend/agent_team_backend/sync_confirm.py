"""Which synced content is asked about before it leaves this machine.

Content is let through when it reads as something known — words, version
numbers, package names, paths. Anything else is asked about: a question costs
one click, and an answer holds until the content changes
(``sync_scopes.confirm_item``). Pure functions over what would be sent; the
Guard switch plays no part here.
"""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any
from urllib.parse import unquote

from . import native_mcp

#: A word that is only letters is no longer than this
#: (``modelcontextprotocol`` is 20).
MAX_WORD = 20
#: Text without a space in it is read up to this length (a url's own limit,
#: ``mcp_settings``) and asked about beyond it: some of the rules below take
#: time that grows with the square of that length.
MAX_UNBROKEN = 2048
#: The same for a word of a prompt, of which there may be many.
MAX_PROSE_WORD = 512
#: A container image pinned by digest: public, and always exactly this shape.
_IMAGE_DIGEST_RE = re.compile(r"@sha256:[0-9a-f]{64}(?![0-9A-Za-z])")
#: ``name:password@host`` written without a scheme. ``npm:pkg@1`` is a
#: package alias, not a login.
_LOGIN_RE = re.compile(r"(?<![^\s/=\"'])(?!(?:npm|jsr):)[^\s/:@]{1,256}:[^\s/@]{1,256}@[^\s@]")
#: Parts of a name whose value is asked about, next to the names
#: ``native_mcp`` already has emptied by the time this looks.
_VALUE_NAMES = frozenset({
    "pass", "passwd", "passwort", "passcode", "passphrase", "password", "pwd", "pw", "pin", "pat", "jwt", "dsn",
    "cred", "creds", "credential", "credentials", "session", "sid", "sig", "signature", "otp", "auth", "bearer",
    "token", "secret", "key", "apikey", "cookie", "license", "licence",
})
#: The same at the end of a name written in one word: ``PGPASSWORD``, ``dbpass``.
_VALUE_NAME_END_RE = re.compile(r"(?<!com)(?<!by)pass$|(?:password|passwd|pwd|secret|token|apikey)$")
#: ``NAME=value`` and ``NAME: value``, wherever they stand (a url's query too).
_PAIR_RE = re.compile(r"(?<![A-Za-z0-9_.-])([A-Za-z0-9_.-]{1,128})\s*[=:]\s*[^\s&;,]")
#: Short flags that take a login or a key in some tools.
_SHORT_FLAGS = frozenset({"-u", "-k", "-p", "-P", "-a", "-w"})
#: What follows them harmlessly: a port, a port mapping, a uid:gid, a folder.
_PLAIN_VALUE_RE = re.compile(r"^(?:\d{1,5}(?:[.:]\d{1,5})*(?:/(?:tcp|udp))?|\.{0,2}/.*)$")
_CONSONANTS_RE = re.compile(r"[bcdfghjklmnpqrstvwxz]{5}", re.IGNORECASE)


def _word(text: str) -> bool:
    if len(text) > MAX_WORD or len(re.findall(r"[a-z][A-Z]", text)) > 2:
        return False
    return len(text) < 6 or not _CONSONANTS_RE.search(text)


def _known(part: str) -> bool:
    if part.isdigit():
        return len(part) <= 8
    if part.isalpha():
        return _word(part)
    if len(part) <= 6:
        return True
    named = re.fullmatch(r"([A-Za-z]+)\d{1,4}", part)
    return named is not None and _word(named.group(1))


def _named(name: str) -> bool:
    """Whether *name* (``DB_PASS``, ``--mysql-pwd``, ``sessionId``) says its
    value is one to ask about."""
    split = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    parts = re.split(r"[^a-z]+", split.lower())
    return any(part in _VALUE_NAMES or _VALUE_NAME_END_RE.search(part) for part in parts)


def _flag_value(words: list[str]) -> bool:
    """Whether a flag that takes something to ask about is given a value."""
    for flag, value in zip(words, words[1:]):
        # Another flag is not a value; ``-sunshine`` may be one.
        if not value or value.startswith("--") or re.fullmatch(r"-[A-Za-z]", value):
            continue
        if flag in _SHORT_FLAGS:
            if flag == "-k" or not _PLAIN_VALUE_RE.match(value):
                return True
        elif re.fullmatch(r"--?[A-Za-z][A-Za-z0-9_.-]*", flag) and _named(flag):
            return True
    return False


def _grouped(text: str) -> bool:
    """Whether *text* holds a key written in short groups: ``AB12CD-EF34GH``,
    ``AB12-CDEF-EF56``, or four and more groups of one length."""
    for chunk in re.split(r"[^A-Za-z0-9 _-]+", text):
        groups = [group for group in re.split(r"[ _-]+", chunk) if group]
        mixed = [
            g for g in groups
            if len(g) >= 4 and not g.isalpha() and not g.isdigit() and not re.fullmatch(r"[A-Za-z]+\d{1,4}", g)
        ]
        if len(mixed) >= 2:
            return True
        run: list[str] = []
        for group in groups:
            if len(group) < 4:
                run = []
                continue
            run = [*run, group] if run and len(run[-1]) == len(group) else [group]
            if len(run) >= 4 or (len(run) >= 3 and not "".join(run).isalpha()):
                return True
    return False


def unclear(text: str) -> bool:
    """Whether *text* holds a part that does not read as something known."""
    # NFKC: a full-width letter is read as the letter it stands for.
    plain = _IMAGE_DIGEST_RE.sub("", unicodedata.normalize("NFKC", unquote(text)))
    parts = [part for part in re.split(r"[^A-Za-z0-9]+", plain) if part]
    if not all(_known(part) for part in parts) or any(len(word) > MAX_UNBROKEN for word in plain.split()):
        return True
    if native_mcp._TOKEN_SHAPE_RE.search(plain) or _LOGIN_RE.search(plain):
        return True
    words = plain.split()
    # The rules the record is stripped by, applied inside a longer text too
    # (``sh -c "NAME=value cmd"``).
    if list(native_mcp._mask_args(tuple(words), placeholder="")) != words or _flag_value(words):
        return True
    if any(_named(pair.group(1)) for pair in _PAIR_RE.finditer(plain)) or _grouped(plain):
        return True
    # Several short mixed groups in a row read as a licence key.
    mixed = [p for p in parts if not p.isalpha() and (not p.isdigit() or len(p) >= 4)]
    return len(mixed) >= 3


def _other_script(text: str) -> bool:
    """Whether *text* is written in letters none of the rules above read. A
    path is let through: folders are named in every language."""
    return "/" not in text and "\\" not in text and any(c.isalpha() and not c.isascii() for c in text)


def mcp_fields(record: Any) -> list[str]:
    """The fields of an MCP record, as it would be sent, to ask about. Every
    field it carries is read, one this build does not know included."""
    if not isinstance(record, dict):
        return ["record"]
    out: list[str] = []
    for key, value in record.items():
        if key in ("transport", "enabled") or value in (None, ""):
            continue
        if isinstance(value, dict):
            texts = [str(name) for name in value]
            if key not in ("env", "headers"):
                texts.append(json.dumps(value))
        elif isinstance(value, list):
            texts = [item if isinstance(item, str) else json.dumps(item) for item in value]
        else:
            texts = [str(value)]
        if any(unclear(text) or _other_script(text) for text in texts) or (key == "args" and _flag_value(texts)):
            out.append(str(key))
    return out


def text_fields(record: Any, names: tuple[str, ...]) -> list[str]:
    """The fields *names* of a record of prose to ask about, read word by
    word: a long text holds many numbers that mean nothing together."""
    from .settings_bundle import _SECRET_HINT_RE

    if not isinstance(record, dict):
        return ["record"]
    out: list[str] = []
    for name in names:
        value = record.get(name)
        if not isinstance(value, str):
            continue
        words = [word for word in re.split(r"[^\x21-\x7e]+", unicodedata.normalize("NFKC", value)) if word]
        if any(len(word) > MAX_PROSE_WORD or unclear(word) for word in words) or _flag_value(words) \
                or _SECRET_HINT_RE.search(value):
            out.append(name)
    return out
