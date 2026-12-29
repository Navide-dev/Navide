"""A name or a row too long for a phone is masked before it is cut: what is left
of a key no longer looks like one, and the card's own masking comes after. It goes
by Guard's switch (channels.secret_values.on): what a phone gets is always sealed."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from . import mobile_mask

#: How much of a name, a row or a label is read, and of what a card says: far more than it is cut to.
_READ_MAX = 1000
_BODY_READ_MAX = 16_000
#: The value after a flag: a synced card's rule, but only for a word that begins with the dash.
_FLAG = re.compile(r"(?i)((?<![a-z0-9_.-])--?(?:[a-z0-9_.]+-)*(?:password|passwd|token|secret|api-key|apikey)(?:=|\s+)['\"]?)[^\s'\"]+")
#: A host with its port and the words right after it, which are no password: "localhost", or a name or number with a dot.
_PORT = re.compile(r"(?i)://(?:localhost|[\w-]+(?:\.[\w-]+)+):\d{1,5}(?:,|[^\x00-\x7f\u2022])")
#: A run of letters mobile_mask would read again from each of its parts, looked for from its first one only.
_LONG_RUN = re.compile(r"(?<![A-Za-z0-9_.-])[A-Za-z0-9_.-]{257,}")
#: A word and, where it ends as what names or announces a value does, or a "=" or ":" follows, the next one too.
_WORDS = re.compile(r"""(?i)\S+(?:(?:(?<=[:=])|(?<=[:=]["'])|(?<=bearer)|(?<=basic)|(?<=token)|(?<=secret)|(?<=passwd)"""
                    r"""|(?<=password)|(?<=api-key)|(?<=apikey)|(?<=-k))\s+\S+|\s+[:=]\s*\S+)*""")
_KEY_BEGINS = re.compile(r"-----BEGIN[A-Z0-9 ]*PRIVATE KEY-----")
_KEY_ENDS = re.compile(r"-----END[A-Z0-9 ]*PRIVATE KEY-----")
_FOR_A_PHONE: ContextVar[bool] = ContextVar("words_for_a_phone", default=False)


@contextmanager
def for_a_phone() -> Iterator[None]:
    """While a card's words are put together for a phone."""
    token = _FOR_A_PHONE.set(True)
    try:
        yield
    finally:
        _FOR_A_PHONE.reset(token)


def as_written() -> bool:
    """Whether what is put together is for a phone while Guard is off."""
    from .channels import secret_values

    return _FOR_A_PHONE.get() and not secret_values.on()


def mask(text: str) -> str:
    """``text``, after channels.redact, as a phone may see it. mobile_mask goes first: it knows a value only whole."""
    from .channels import redact, secret_values

    text = _FLAG.sub(rf"\1{mobile_mask.MASK}", mobile_mask.mask_secrets(hide_long_runs(text)))
    text = redact._SHORT_K.sub(lambda m: m[1] + m[2] + mobile_mask.MASK if redact._keylike(m[3]) else m[0], text)
    out, last = "", 0
    for start, end in sorted(set(secret_values._sign_ins(text))):
        if end > last and not _PORT.match(text, text.rfind("://", 0, start)):
            out += text[last:max(start, last)] + mobile_mask.MASK
            last = end
    return out + text[last:]


def hide_long_runs(text: str) -> str:
    """``text`` with each word that has a very long run in it masked whole, and the value it is the name of."""
    return _WORDS.sub(lambda m: mobile_mask.MASK if _LONG_RUN.search(m[0]) else m[0], text)


def cut(text: str, limit: int) -> str | None:
    """``text`` masked as a phone's card is and within ``limit``; None when that is
    not for a phone, or there is nothing to mask: cut as anywhere else."""
    if not _FOR_A_PHONE.get():
        return None
    masked = shown(text, _READ_MAX)
    return None if masked == text else mobile_mask.cut_chars(masked, limit)


def read_max(limit: int) -> int:
    """How much is read of what is cut to ``limit``."""
    return _READ_MAX if limit <= 300 else _BODY_READ_MAX


def shown(text: str, most: int = _BODY_READ_MAX, *, always: bool = False) -> str:
    """What is read of ``text``, masked as a phone may see it, its share links cut. While
    Guard is off it is as written but for Navide's own bot credentials, unless ``always``.
    A rule that masks the last word takes the "…" right behind it as well: it is put
    back after the mask, or nothing would say that the text goes on."""
    from .channels import redact, secret_values, share_cmds

    if not always and not secret_values.on():
        # One more than is read, so that the cut after this says that the text goes on.
        return redact.redact_outgoing(text)[:most + 1]
    read = beginning(text, most)
    masked = mask(share_cmds.mask_links(redact.redact_text(read)))
    goes_on = read != text or text.endswith(mobile_mask.MASK + mobile_mask.ELLIPSIS)
    return masked + mobile_mask.ELLIPSIS if goes_on and not masked.endswith(mobile_mask.ELLIPSIS) else masked


def beginning(text: str, most: int = _BODY_READ_MAX) -> str:
    """What is read of ``text``, with "…" where it goes on: nothing of the word it is cut in, nor of
    a value in a quote that is open there after its quoted name, for a half of it is not known as one."""
    if len(text) <= most:
        return text
    # Chinese has no spaces: its marks end a word too, but not in what may be an address or a value.
    read = re.match(r"(?s)(?:.*\s)?(?:[^\s:=@/'\"]{3,}[\u3001\u3002\uff01\uff0c\uff1a\uff1b\uff1f])?", text[:most])[0]
    for quote in "\"'":
        plain = re.sub(r"\\.", "  ", read, flags=re.S)  # an escaped quote ends nothing
        at = plain.rfind(quote)
        before = plain[:max(at, 0)].rstrip()
        if before.endswith(":") and before[:-1].rstrip().endswith(('"', "'")):  # "password": "…
            read = read[:at]
    # Nor of a private key whose end is not read: one with headers is known as a whole only.
    open_key = _KEY_BEGINS.search(read, max((m.end() for m in _KEY_ENDS.finditer(read)), default=0))
    return read[:open_key.start() if open_key else None].rstrip() + mobile_mask.ELLIPSIS
