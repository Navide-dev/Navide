"""Keep chat-platform credentials out of logs without touching log levels.

httpx logs every request URL at INFO, and the Telegram Bot API puts the token
in the URL (``/bot<token>/method``). A filter on the ``httpx`` logger rewrites
that segment, plus any registered secret substring, before the record is
emitted.
"""

from __future__ import annotations

import logging
import re

_BOT_SEGMENT_RE = re.compile(r"/bot[^/\s\"']+/")
REDACTED = "<redacted>"
MIN_SECRET_LEN = 8


class SecretRedactFilter(logging.Filter):
    def __init__(self) -> None:
        super().__init__()
        self._secrets: set[str] = set()

    def add_secret(self, secret: str) -> None:
        if isinstance(secret, str) and len(secret) >= MIN_SECRET_LEN:
            self._secrets.add(secret)

    def redact(self, text: str) -> str:
        text = _BOT_SEGMENT_RE.sub(f"/bot{REDACTED}/", text)
        for secret in self._secrets:
            if secret in text:
                text = text.replace(secret, REDACTED)
        return text

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001 — a malformed record is not ours to break
            return True
        redacted = self.redact(message)
        if redacted != message:
            record.msg = redacted
            record.args = None
        return True


_filter = SecretRedactFilter()


def install(logger_name: str = "httpx") -> SecretRedactFilter:
    """Attach the shared filter once; the logger's level is left untouched."""
    logger = logging.getLogger(logger_name)
    if _filter not in logger.filters:
        logger.addFilter(_filter)
    return _filter


def add_secret(secret: str) -> None:
    _filter.add_secret(secret)


#: What looks like a secret whether or not it was registered. One set, shared
#: by every caller of redact_text (the chat, a card, the key detection).
#: A private key block, whole: with no end line (a preview cut it off), up to
#: the first character that is not part of its body.
_PEM_BLOCK = re.compile(
    r"-----BEGIN[A-Z0-9 ]*PRIVATE KEY-----(?:.*?-----END[A-Z0-9 ]*PRIVATE KEY-----|[A-Za-z0-9+/=\s]*)", re.S)
#: A JSON (or quoted) key a credential sits under; its value is masked, its quotes kept.
_SECRET_NAME = (r"(?:[a-z0-9_.-]*(?:api|access|secret|private|client|auth|signing|encryption|master)[_.-]?key"
                r"|[a-z0-9_.-]*token|[a-z0-9_.-]*secret|[a-z0-9_.-]*pass(?:word|wd)|pwd"
                r"|[a-z0-9_.-]*credentials?|authorization|auth)")
_QUOTED_SECRET = re.compile(r"(?i)([\"']" + _SECRET_NAME + r"[\"']\s*:\s*)([\"'])(?:\\.|(?!\2)[^\\])+\2")
#: A URL query value that is a credential by its name (?key=, &access_token=).
_SECRET_QUERY = re.compile(
    r"(?i)([?&;][a-z0-9_.-]*(?:key|token|secret|password|passwd|sig|signature|auth)=)[^&#\s]+")
#: ``-k <value>``: not when what follows is a flag, a path or a URL (curl's -k takes none).
_SHORT_K = re.compile(r"(?<!\S)(-k(?:=|\s+))(['\"]?)(?![-/.~]|https?://)[^\s'\"]+")
#: A long run of base64; ``_long_base64`` tells a key from a path or a hash.
_BASE64_RUN = re.compile(r"(?<![A-Za-z0-9+/_-])[A-Za-z0-9+/_-]{40,}={0,2}(?![A-Za-z0-9+/=_-])")


def _long_base64(match: re.Match[str]) -> str:
    run = match.group(0)
    core = run.rstrip("=")
    mixed = (sum(c.isdigit() for c in core) >= 2 and sum(c.isupper() for c in core) >= 4
             and sum(c.islower() for c in core) >= 4)
    path = "/" in core and "+" not in core and not run.endswith("=")
    return REDACTED if mixed and not path else run


def redact_text(text: str) -> str:
    """``text`` with every registered secret (and bot-token URL segment) masked,
    and what looks like one: a private key block, a credential's JSON value or
    URL query value, ``-k``'s value, a long base64 run."""
    text = _PEM_BLOCK.sub(REDACTED, _filter.redact(text))
    text = _QUOTED_SECRET.sub(lambda m: m.group(1) + m.group(2) + REDACTED + m.group(2), text)
    text = _SECRET_QUERY.sub(r"\1" + REDACTED, text)
    text = _SHORT_K.sub(r"\1\2" + REDACTED, text)
    return _BASE64_RUN.sub(_long_base64, text)


_EMAIL_RE = re.compile(r"(?<![\w.%+-])([A-Za-z0-9])[A-Za-z0-9._%+-]*@((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})")


def mask_emails(text: str) -> str:
    """``text`` with each email address cut to its first character and its
    domain (``r***@example.com``), for text pushed to a chat."""
    return _EMAIL_RE.sub(r"\1***@\2", text)
