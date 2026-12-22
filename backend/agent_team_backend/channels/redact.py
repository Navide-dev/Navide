"""Keep chat-platform credentials out of logs without touching log levels.

httpx logs every request URL at INFO, and the Telegram Bot API puts the token
in the URL (``/bot<token>/method``). A filter on the ``httpx`` logger rewrites
that segment, plus any registered secret substring, before the record is
emitted.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable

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


#: The words Guard's ``name=value`` and ``--flag value`` shapes key on.
_NAMED_SECRET = re.compile(r"(?i)password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key")
_NAME_TAIL = re.compile(r"[A-Za-z0-9_\-]*$")
_SHELL_VAR = re.compile(r"\$\{?[A-Za-z_][A-Za-z0-9_]*\}?")
_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uff66-\uff9f]")
_PLAIN_WORDS = frozenset({"ok", "none", "null", "true", "false"})


#: One character for one, so a match's positions hold in the original text.
_HALF_WIDTH = str.maketrans("＝：", "=:")


#: Ends a named value as a space does.
_CJK_PUNCT = "，。、；！？（）［］｛｝【】《》〈〉「」『』“”‘’"
_LEADING_PUNCT = re.compile(f"[{_CJK_PUNCT},;]*")
_FIRST_PIECE = re.compile(f"[^{_CJK_PUNCT},;]*")


def _sub_half_width(pattern: re.Pattern[str], repl: Callable[[re.Match[str]], tuple[str, int]], text: str) -> str:
    """``pattern.sub`` matched on the half-width text; what does not match
    stays as it was written. ``repl`` answers what to put in and where the
    search goes on, which may be before the match's end."""
    half = text.translate(_HALF_WIDTH)
    out, last = [], 0
    while m := pattern.search(half, last):
        new, end = repl(m)
        out += [text[last:m.start()], new]
        last = end
    return "".join(out) + text[last:]


#: The next named value in the same run, which is judged on its own.
_NEXT_NAMED = re.compile(
    f"(?<=[{_CJK_PUNCT}&'\",;])[A-Za-z0-9_\\-]*(?:{_NAMED_SECRET.pattern.removeprefix('(?i)')})\\s*[=:＝：]", re.I)
_TO_SPACE = re.compile(r"\S*")


def _named_value_end(name: str, text: str, start: int, end: int) -> tuple[bool, int, int]:
    """Whether to mask the value in ``text[start:end]``, and from where to
    where. It ends at the first comma, semicolon or CJK punctuation mark.
    What follows it, up to the next named value, may still be the secret
    (改成「<key>」) or the rest of it (ab，cd12): with an ASCII letter or digit
    there, all of it is masked. A value that is certainly no secret is kept
    only when nothing up to the next space has one."""
    first = _LEADING_PUNCT.match(text, start, end).end()
    if first == end:
        return True, start, end
    stop = _FIRST_PIECE.match(text, first, end).end()
    plain = _named_value_is_not_a_secret(name, text[first:stop])
    limit = _TO_SPACE.match(text, stop).end() if plain else end
    following = _NEXT_NAMED.search(text, stop, limit)
    if re.search(r"[A-Za-z0-9]", text[stop:following.start() if following else limit]):
        return True, first, limit
    return not plain, first, stop


def _named_value_is_not_a_secret(name: str, value: str) -> bool:
    """Only values that are certainly no secret; anything else stays masked."""
    name = name.lower().strip("-")
    if name == "pwd" and value[:1] in ("/", "~"):
        return True  # a working directory
    if "token" in name and value.isdigit() and not re.search(r"password|passwd|secret|api[_-]?key|access[_-]?key", name):
        return True  # a usage count
    if _CJK.search(value) and not re.search(r"[A-Za-z0-9]", value):
        return True  # words, not a key: "已更新" (a key followed by words is not this)
    return bool(_SHELL_VAR.fullmatch(value) or value.lower() in _PLAIN_WORDS)


def redact_outgoing(text: str) -> str:
    """Pane text on its way to a chat platform: ``redact_text`` plus Guard's
    secret shapes (bare token prefixes, JWTs, ``KEY=value``, bearer values,
    URL passwords), as the copy kept in navide.db is masked. Guard's
    ``name=value`` and ``--flag value`` shapes keep a value that is certainly
    no secret (``_named_value_is_not_a_secret``), so a report stays readable.
    A full-width ``＝`` or ``：`` counts as ``=`` or ``:``, and a comma,
    semicolon or CJK punctuation mark ends a named value. Guard itself is unchanged."""
    from ..guard.engine import _SECRET_PATTERNS

    for pattern, repl in _SECRET_PATTERNS:
        named = "passwd" in pattern.pattern

        def mask(m: re.Match[str], repl: str = repl, source: str = text, named: bool = named) -> tuple[str, int]:
            # Every replacement is the match's own head and tail around the
            # mask; both are cut from the text as it was written.
            head, _, tail = m.expand(repl).partition(REDACTED)
            start, end = m.start() + len(head), m.end() - len(tail)
            if named:
                word = _NAMED_SECRET.search(head)
                name = _NAME_TAIL.search(source[:m.start()]).group(0) + head[: word.end()] if word else head
                masked, start, end = _named_value_end(name, source, start, end)
                return source[m.start():start] + (REDACTED if masked else source[start:end]), end
            return source[m.start():start] + REDACTED + source[end:m.end()], m.end()

        text = _sub_half_width(pattern, mask, text)
    return redact_text(text)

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


_EMAIL_RE = re.compile(r"(?<![\w.%+-])([A-Za-z0-9])[A-Za-z0-9._%+-]*@((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})")


def mask_emails(text: str) -> str:
    """``text`` with each email address cut to its first character and its
    domain (``r***@example.com``), for text pushed to a chat."""
    return _EMAIL_RE.sub(r"\1***@\2", text)
