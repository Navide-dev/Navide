"""Keep chat-platform credentials out of logs without touching log levels.

httpx logs every request URL at INFO, and the Telegram Bot API puts the token
in the URL (``/bot<token>/method``). A filter on the ``httpx`` logger rewrites
that segment, plus any registered secret substring, before the record is
emitted.
"""

from __future__ import annotations

import logging
import re

from . import secret_values

_BOT_SEGMENT_RE = re.compile(r"/bot[^/\s\"']+/")
REDACTED = "<redacted>"
MIN_SECRET_LEN = 8

#: Why a send failed, as this computer keeps it (the log, the error ledger, the
#: error a window is given): masked while Guard is on (True) or always (False).
#: Navide's own bot credentials are masked either way. False needs a line in the
#: release notes: with Guard off, these still leave out keys and passwords.
SEND_FAILURE_FOLLOWS_GUARD = True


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
#: by every caller of redact_text (the chat, a card): only shapes that ordinary
#: chat text does not have. redact_secret_strict adds the looser ones.
#: A private key block, whole: with no end line (a preview cut it off), up to
#: the first character that is not part of its body.
_PEM_BLOCK = re.compile(
    r"-----BEGIN[A-Z0-9 ]*PRIVATE KEY-----(?:.*?-----END[A-Z0-9 ]*PRIVATE KEY-----|[A-Za-z0-9+/=\s]*)", re.S)
#: A JSON (or quoted) key a credential sits under; its value is masked, its quotes kept.
#: A password, a secret or a token: its value is masked whatever it is.
_ALWAYS_NAME = re.compile(r"(?i)[a-z0-9_.-]*(?:pass(?:word|wd)|secret|token)|pwd")
_SECRET_NAME = (r"(?:[a-z0-9_.-]*(?:pass(?:word|wd)|secret|token)|pwd"
                r"|[a-z0-9_.-]*key|[a-z0-9_.-]*credentials?|authorization|auth)")
_QUOTED_SECRET = re.compile(r"(?i)([\"'](" + _SECRET_NAME + r")[\"']\s*:\s*)([\"'])((?:\\.|(?!\3)[^\\])+)\3")
#: Under an ambiguous name (auth, *key), every value but one word or a known
#: setting is masked.
_KEY_MIN = 16
_ONE_WORD = re.compile(r"[A-Z]?[a-z]+|[A-Z]+")
_SAFE_VALUES = frozenset({"basic", "bearer", "none", "oauth", "true", "false", "null"})
#: A URL query value that is a credential by its name: an exact one
#: (?key=, &access_token=), or one ending in _password, _token, _secret,
#: _api_key (or with hyphens).
_SECRET_QUERY = re.compile(
    r"(?i)([?&;](?:key|api_key|apikey|access_token|token|secret|client_secret|password|sig|signature"
    r"|[a-z0-9_.-]*[_-](?:password|token|secret|api[_-]key))=)[^&#\s]+")
#: An API key header (``x-api-key: …``).
_KEY_HEADER = re.compile(r"(?i)((?<![\w-])(?:[a-z0-9-]*-)?api-key\s*:\s*)[^\s\"']+")


def _quoted_secret(match: re.Match[str]) -> str:
    value = match.group(4)
    if not _ALWAYS_NAME.fullmatch(match.group(2)) and (
            _ONE_WORD.fullmatch(value) or value.lower() in _SAFE_VALUES):
        return match.group(0)
    return match.group(1) + match.group(3) + REDACTED + match.group(3)


def redact_text(text: str) -> str:
    """``text`` with every registered secret (and bot-token URL segment) masked,
    and what looks like one: a private key block, a credential's JSON value,
    URL query value or API key header."""
    text = _PEM_BLOCK.sub(REDACTED, _filter.redact(text))
    text = _QUOTED_SECRET.sub(_quoted_secret, text)
    text = _KEY_HEADER.sub(r"\1" + REDACTED, text)
    return _SECRET_QUERY.sub(r"\1" + REDACTED, text)


#: ``-k <value>``: not when what follows is a flag, a path or a URL (curl's -k
#: takes none); masked only when the value looks like a key (``_keylike``).
_SHORT_K = re.compile(r"(?<!\S)(-k(?:=|\s+))(['\"]?)(?![-/.~]|https?://)([^\s'\"]+)")
#: A token's own prefix: a value starting with one is a key at any length.
_TOKEN_PREFIX = re.compile(r"(?:sk-|sk_|pk_|rk_|ghp_|gho_|ghs_|ghu_|github_pat_|glpat-|xox[abprs]-|AKIA|ASIA|AIza)"
                           r"[A-Za-z0-9_-]{8,}")
#: A long run of base64, url-safe too; ``_long_base64`` tells a key from a
#: path, a hash or a name (snake_case, CamelCase).
_BASE64_RUN = re.compile(r"(?<![A-Za-z0-9+/_-])[A-Za-z0-9+/_-]{40,}={0,2}(?![A-Za-z0-9+/=_-])")
#: A word inside a name (``Account``, ``quota``): a name is mostly these.
_NAME_WORD = re.compile(r"[A-Z]?[a-z]{2,}")


def _wordy(core: str) -> bool:
    """Whether ``core`` is mostly words, as a CamelCase or snake_case name is."""
    letters = sum(c.isalnum() for c in core)
    return letters > 0 and sum(map(len, _NAME_WORD.findall(core))) * 2 >= letters


def _keylike(value: str) -> bool:
    """``-k``'s value is a key: a token prefix, or 16+ characters mixing lower
    and upper case and digits that are not mostly words."""
    if _TOKEN_PREFIX.fullmatch(value):
        return True
    return (len(value) >= _KEY_MIN and any(c.islower() for c in value) and any(c.isupper() for c in value)
            and any(c.isdigit() for c in value) and not _wordy(value))


def _short_k(match: re.Match[str]) -> str:
    return match.group(1) + match.group(2) + REDACTED if _keylike(match.group(3)) else match.group(0)


def _long_base64(match: re.Match[str]) -> str:
    run = match.group(0)
    core = run.rstrip("=")
    mixed = (sum(c.isdigit() for c in core) >= 2 and sum(c.isupper() for c in core) >= 4
             and sum(c.islower() for c in core) >= 4)
    path = "/" in core and "+" not in core and not run.endswith("=")
    return REDACTED if mixed and not path and not _wordy(core) else run


def redact_secret_strict(text: str) -> str:
    """redact_text, plus shapes ordinary chat text can have, for text shown
    where a key must never get through (a synced record's card): ``-k``'s value
    when it looks like a key, and a long base64 run."""
    text = _SHORT_K.sub(_short_k, redact_text(text))
    return _BASE64_RUN.sub(_long_base64, text)


def redact_outgoing(text: str) -> str:
    """Text on its way to a chat platform: what redact_text masks, as it masks
    it, and every value ``secret_values`` finds written out in ``text``. While
    Guard is off only the registered secrets (Navide's own bot credentials)."""
    return redact_always(text) if secret_values.on() else secret_values.mask(text, _registered())


def redact_always(text: str) -> str:
    """What redact_outgoing masks while Guard is on, whatever its switch says:
    for the log and the windows, which are not a chat."""
    return secret_values.mask(text, [
        (_BOT_SEGMENT_RE, f"/bot{REDACTED}/"), *_registered(), (_PEM_BLOCK, REDACTED), (_QUOTED_SECRET, _quoted_secret),
        (_KEY_HEADER, r"\1" + REDACTED), (_SECRET_QUERY, r"\1" + REDACTED)], always=True)


def redact_failure(text: str) -> str:
    """Why a send failed, or the file it was, as this computer keeps it."""
    return redact_outgoing(text) if SEND_FAILURE_FOLLOWS_GUARD else redact_always(text)


def mask_error(error: BaseException) -> None:
    """Mask what a platform's refusal says, which may quote the message, and what
    it was raised from, for the log and the error ledger (``redact_failure``).
    ``refusal`` still has it as it came, for the chat."""
    error.said = str(error)  # type: ignore[attr-defined]
    seen: set[int] = set()
    at: BaseException | None = error
    while at is not None and id(at) not in seen:
        seen.add(id(at))
        at.args = tuple(redact_failure(arg) if isinstance(arg, str) else arg for arg in at.args)
        if isinstance(said := getattr(at, "description", None), str):
            at.description = redact_failure(said)  # type: ignore[attr-defined]
        at = at.__cause__ or at.__context__


def refusal(error: BaseException) -> str:
    """Why a message was not sent, as a chat is told it: by Guard's switch."""
    return redact_outgoing(getattr(error, "said", None) or str(error))


def _registered() -> list[secret_values.Step]:
    return [(re.compile(re.escape(secret)), REDACTED) for secret in _filter._secrets]


_EMAIL_RE = re.compile(r"(?<![\w.%+-])([A-Za-z0-9])[A-Za-z0-9._%+-]*@((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})")


def mask_emails(text: str) -> str:
    """``text`` with each email address cut to its first character and its
    domain (``r***@example.com``), for text pushed to a chat."""
    return _EMAIL_RE.sub(r"\1***@\2", text)
