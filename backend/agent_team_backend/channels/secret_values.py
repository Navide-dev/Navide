"""Where a text holds a secret that is written out, and masking by place.

Every rule here answers with the start and end of a value in the text as it
was given; none of them rewrites it. ``mask`` adds those places to the ones
the older rules (``redact``, Guard) cover and puts the text together once, so
one rule never works on what another left behind.

A value is what is written out and nothing else. One that goes on with a
variable is left alone, and so is a quoted one with a space or a shell's mark
in it: which quotes are open is not known for sure, and what stands there may
run. So what a shell runs is never masked by a rule in this file.
"""

from __future__ import annotations

import base64
import re
from collections.abc import Callable, Iterable, Iterator

REDACTED = "<redacted>"


def on() -> bool:
    """Whether what goes to a chat is masked: while Guard's master switch and
    the masking's own are on. Asked for each text, so a switch counts from the
    next message on. As in guard.engine.switched_off, a switch that cannot be
    read, or was not read yet, counts as on."""
    from ..guard import runtime

    try:
        return runtime.master_cached() is not False and not runtime.switched_off("mask")
    except Exception:  # noqa: BLE001
        return True


#: One older rule: its pattern, and what ``pattern.sub`` puts in.
Step = tuple[re.Pattern[str], "str | Callable[[re.Match[str]], str]"]
Span = tuple[int, int]

#: Private-use characters: a mask set aside while a text is worked on.
_SET_ASIDE = "-"
_SET_ASIDE_ONE = f"[{_SET_ASIDE}]"
_CJK_ENDS = "，。、；：！？（）「」『』【】《》“”‘’"
#: What is written out and runs nothing, whatever quotes it stands in: no space, quote or
#: backtick, nothing a shell ends a word at, nothing it fills in. An escaped character is
#: a part of it, but for a quote, or a line break written as text.
_SAID = rf"(?:[^\s'\"`$;&|<>()\\{_SET_ASIDE}{_CJK_ENDS}]|\\[^\s'\"`$;&|<>()nrt{_SET_ASIDE}])+"
_WRITTEN = re.compile(_SAID)
#: Where a value with no quotes ends though no space stands there: any character that is not
#: ASCII (other writing, a sign, an emoji), or the "]" of a link. An address writes these as %XX.
_GOES_ON = re.compile(r"[\]\u0080-\U0010ffff]")
#: A value left out already: a mask, or dots for one.
_MASKED = re.compile(r"[*•….]+")


def _value(text: str, start: int) -> Span | None:
    """The written-out value that begins at ``start``, its quotes left out."""
    quote = text[start:start + 1] if text[start:start + 1] in ("'", '"') else ""
    m = _WRITTEN.match(text, start + len(quote))
    if not m:
        return None
    said = m.group(0) if quote else _GOES_ON.split(m.group(0), maxsplit=1)[0]
    if _MASKED.fullmatch(said):
        return None
    after = text[m.start() + len(said):m.start() + len(said) + 1]
    if after == "$" or quote and after != quote:  # a part is filled in, or it goes on with what may run
        return None
    end = m.start() + len(said if quote else said.rstrip(",.:"))
    return (m.start(), end) if end > m.start() else None


# ── the rules ─────────────────────────────────────────────────────────────

#: An address's sign-in: up to the last "@" of its host part, nothing before it that ends a word.
_SIGN_IN = re.compile(rf"(?i)(?<![a-z0-9])[a-z][a-z0-9+.-]{{1,20}}://([^\s/?#'\"`<>$;&|()\\{_SET_ASIDE}]+)@")
#: A sign-in whose password is masked already: its name is looked at still.
_NAME_BESIDE_MASK = re.compile(rf"(?i)(?<![a-z0-9])[a-z][a-z0-9+.-]{{1,20}}://([\w.%+-]+):(?:<redacted>|[*\u2022]+|{_SET_ASIDE_ONE})@")
#: The same where the password has a "/" in it, which an address that is right has not: never a port and a path.
_SIGN_IN_SLASH = re.compile(rf"(?i)(?<![a-z0-9])[a-z][a-z0-9+.-]{{1,20}}://[\w.%+-]+:(?!\d{{1,5}}/)"
                            rf"([^\s@/?#'\"`<>$;&|()\\{_SET_ASIDE}]{{0,200}}/[^\s@?#'\"`<>$;&|()\\{_SET_ASIDE}]{{0,200}})(?<!/)@")
#: A sign-in a line break cut, with what a box draws around the break; no part has a space in it.
_PART = rf"(?:[^\s@:?#'\"`<>$;&|()\\{_SET_ASIDE}\u2500-\u257f]|:(?!//)){{0,400}}"
_BREAK = r"[ \t\u2500-\u257f]*\n[ \t\u2500-\u257f]*"
_SIGN_IN_BROKEN = re.compile(rf"(?i)(?<![a-z0-9])[a-z][a-z0-9+.-]{{1,20}}://({_PART}(?:{_BREAK}{_PART}){{1,12}})@")
#: A host that is whole: what comes on the next line is no part of it.
_WHOLE_HOST = re.compile(r"(?i)(?:[\w-]+\.)+[^\W\d_]{2,}(?::\d{1,5})?(?:/.*)?|[\w.-]+:\d{2,5}(?:/.*)?|localhost(?:/.*)?")
#: After the "@", a host with a path: no command's name goes on so.
_HOST_AND_PATH = re.compile(rf"(?i)(?:{_BREAK})?(?:(?:[\w-]+\.)+[a-z]{{2,}}|localhost)(?::\d{{1,5}})?/")
_SIGN_IN_NAMES = frozenset({"oauth2", "x-access-token", "x-token-auth", "gitlab-ci-token", "token", "user", "root", "admin"})
_NOT_BREAK = re.compile(r"[^\s\u2500-\u257f]+")
_FRAGMENT = re.compile(r"(?i)#(?:[\w.-]+=[\w.%+-]*&)*(?:access_token|id_token|refresh_token|auth_token|token|api_?key|key|secret|password)=")
_PREFIXED = re.compile(r"(?:sk-|sk_|pk_|rk_|gh[pousr]_|github_pat_|glpat-|xox[abprs]-|AKIA|ASIA|AIza)[A-Za-z0-9_-]{8,}")


def like_a_key(value: str) -> bool:
    """Whether what stands alone is a key and not a name."""
    return bool(_PREFIXED.match(value)) or len(value) >= 16 or (
        len(value) >= 8 and any(c.isdigit() for c in value) and any(c.isupper() for c in value)
        and any(c.islower() for c in value))


def _token_for_a_name(name: str) -> bool:
    """A token where the name goes, as in "https://<token>:x-oauth-basic@"; an address or a name is none."""
    return bool(_PREFIXED.match(name)) or "." not in name and "%" not in name and (
        _mixed(name) or any(re.search(r"\d", run) and re.search(r"[A-Za-z]", run) for run in re.findall(r"[A-Za-z0-9]{16,}", name)))


def _sign_ins(text: str) -> Iterator[Span]:
    for m in _SIGN_IN.finditer(text):
        name, colon, password = m.group(1).partition(":")
        said = password if colon else name
        if colon and _token_for_a_name(name):
            yield m.start(1), m.start(1) + len(name)
        if said and not _MASKED.fullmatch(said) and (colon or like_a_key(said)):
            yield m.end(1) - len(said), m.end(1)
    for m in _NAME_BESIDE_MASK.finditer(text):
        if _token_for_a_name(m.group(1)):
            yield m.span(1)
    for m in _SIGN_IN_SLASH.finditer(text):
        yield m.span(1)


def _mixed(value: str) -> bool:
    """Whether letters, capitals and digits change places in ``value`` as they do in a key, not in a name."""
    kinds = ["d" if c.isdigit() else "u" if c.isupper() else "l" if c.isalpha() else "" for c in value]
    return bool(_PREFIXED.match(value)) or len(value) >= 12 and sum(a != b and a != "" != b for a, b in zip(kinds, kinds[1:])) >= max(4, len(value) / 5)


def _like_a_part(value: str) -> bool:
    """Whether ``value``, a line by itself, is a part of a key and no command's
    name, as "installEverythingNow2", "x86_64-gcc", "md5sha1sum" and "./a1.sh" are.
    A key has digits all through it, or letters that make no words."""
    if len(value) < 7 or "." in value or "/" in value or value[0] in "~-@":
        return False
    for run in re.split(r"[^A-Za-z0-9]+", value):
        turns = len(re.findall(r"(?<=\d)(?=[A-Za-z])|(?<=[A-Za-z])(?=\d)", run))
        if turns >= max(3, len(run) / 8) and (len(run) >= 16 or len(run) >= 8 and re.search(r"[A-Z]", run) and re.search(r"[a-z]", run)):
            return True
        letters = re.findall(r"[A-Za-z]", run)
        loose = re.findall(r"[A-Za-z]", re.sub(r"[A-Z][a-z]{2,}|[a-z]{3,}|[A-Z]{3,}", "", run))
        if len(run) >= 7 and len(loose) >= max(4, len(letters) * 0.3):
            return True
    return False


def _broken_sign_ins(text: str) -> Iterator[Span]:
    """A sign-in's password or token on more than one line, each part by itself.
    A next line may be a command, with an "@" in it or before a line that has
    one: what is not surely a sign-in has to look like a key, and so has every
    line after the first."""
    for m in _SIGN_IN_BROKEN.finditer(text):
        parts = [p.span() for p in _NOT_BREAK.finditer(text, *m.span(1))]
        if not parts:
            continue
        said = "".join(text[a:b] for a, b in parts)
        first = text[m.start(1):parts[0][1]] if parts[0][0] == m.start(1) else ""
        if _WHOLE_HOST.fullmatch(first) and not (
                _mixed(first.partition(":")[2]) or _mixed(first.partition("/")[0])):
            continue
        at_host = _HOST_AND_PATH.match(text, m.end()) and not _WHOLE_HOST.fullmatch(first)
        name, colon, password = said.partition(":")
        if colon and "/" not in name:
            if len(first) > len(name):  # broken in the password, or that is a port
                sure = not re.match(r"\d{1,5}(?:/|$)", first[len(name) + 1:])
            else:  # broken in the name: a next line may begin with "tool:v2@latest"
                sure = first in ("", name) or at_host or name.lower() in _SIGN_IN_NAMES
            hide = [(0, len(name))] if _token_for_a_name(name) else []
            if sure and password and not re.match(r"\d{1,5}/", password) or _mixed(password):
                hide.append((len(name) + 1, len(said)))
        else:
            host, slash, _ = first.partition("/")
            if first and not (_mixed(said) or at_host and "/" not in said) or slash and not _mixed(host):
                continue
            hide = [(0, len(said))]
        if said.endswith("/"):
            continue
        at = 0
        for a, b in parts:
            for start, end in hide:
                span = (a + max(0, start - at), min(b, a + end - at))
                if span[0] < span[1]:
                    part = text[slice(*span)]
                    if a == m.start(1) or _like_a_part(part):
                        yield span
            at += b - a


#: The address a fragment belongs to, up to its "#".
_ADDRESS = re.compile(r"(?i)(?:^|[^a-z0-9])[a-z][a-z0-9+.-]{1,20}://[^\s'\"`<>$;|()\\]+$")


def _fragments(text: str) -> Iterator[Span]:
    for m in _FRAGMENT.finditer(text):
        word = re.split(r"\s", text[max(0, m.start() - 2000):m.start()])[-1]
        if "://" in word and _ADDRESS.search(word) and (span := _value(text, m.end())):
            yield span


# ── tokens known by their shape, wherever they stand ───────────────────────
#
# The whole shape, its length and its letters: a script, a branch or a file whose
# name only begins like one is shown.

_TOKENS = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    r"gh[pousr]_[A-Za-z0-9]{36,255}|github_pat_[A-Za-z0-9]{22}_[A-Za-z0-9]{59}"
    r"|(?:AKIA|ASIA)[A-Z2-7]{16}"
    r"|SG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}"
    r"|sk-ant-[a-z]{2,8}[0-9]{2}-[A-Za-z0-9_-]{80,}|sk-(?:proj|svcacct|admin)-[A-Za-z0-9_-]{40,}|sk-or-v1-[0-9a-f]{64}"
    r"|xox[abprs]-(?:[0-9]{9,}-){2,3}[A-Za-z0-9]{24,}|xapp-[0-9]-[A-Z0-9]{9,}-[0-9]{9,}-[0-9a-f]{64}"
    r"|xoxe(?:\.xox[bp])?-[0-9]-[A-Za-z0-9]{100,}"
    r")(?![A-Za-z0-9_-])")
#: Shapes a name may have as well: these have capitals and small letters, or letters and digits, too.
_GITLAB = re.compile(r"(?<![A-Za-z0-9])glpat-(?=[^\s.]*[A-Z])(?=[^\s.]*[a-z])(?:[A-Za-z0-9_-]{27,300}\.[0-9a-z]{2}\.[0-9a-z]{9}|[A-Za-z0-9_-]{20})(?![A-Za-z0-9_-])")
_SK = re.compile(r"(?<![A-Za-z0-9])sk-(?=[a-zA-Z]*[0-9])(?=[0-9]*[a-zA-Z])[A-Za-z0-9]{32,}(?![A-Za-z0-9_-])")
_JWT = re.compile(r"(?<![A-Za-z0-9])(eyJ[A-Za-z0-9_-]{8,2000})\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{20,}")


def _tokens(text: str) -> Iterator[Span]:
    for pattern in (_TOKENS, _GITLAB, _SK):
        yield from (m.span() for m in pattern.finditer(text))


def _jwt(text: str) -> Iterator[Span]:
    for m in _JWT.finditer(text):
        try:  # its first part says how it is signed
            head = base64.urlsafe_b64decode(m.group(1) + "=" * (-len(m.group(1)) % 4))
        except ValueError:
            continue
        if b'"alg"' in head:
            yield m.span()


RULES: tuple[Callable[[str], Iterable[Span]], ...] = (
    _sign_ins,
    _broken_sign_ins,
    _fragments,
    _tokens,
    _jwt,
)


# ── putting it together ───────────────────────────────────────────────────

class _Trace:
    """A text as the older rules rewrite it, one after another, and what each
    mask in it stands for in the text as it was given."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.masks: list[tuple[int, Span]] = []  # where a mask stands now, and for what

    def _given(self, place: int, *, end: bool) -> int:
        """``place`` of the text now, in the text as given."""
        shift = 0
        for at, (start, stop) in self.masks:
            if at >= place:
                break
            if place < at + len(REDACTED):
                return stop if end else start
            shift = stop - (at + len(REDACTED))
        return place + shift

    def step(self, pattern: re.Pattern[str], repl: str | Callable[[re.Match[str]], str]) -> None:
        found: list[Span] = []
        for m in pattern.finditer(self.text):
            old, new = m.group(0), m.expand(repl) if isinstance(repl, str) else repl(m)
            if new == old:
                continue
            at = new.find(REDACTED)
            while at >= 0 and not (old.startswith(new[:at]) and old[at:].endswith(new[at + len(REDACTED):])):
                at = new.find(REDACTED, at + 1)
            if at < 0:
                raise ValueError("a rule may only put a mask in")
            found.append((m.start() + at, m.end() - (len(new) - at - len(REDACTED))))
        if not found:
            return
        given = [(self._given(a, end=False), self._given(b, end=True)) for a, b in found]
        out, last, masks, old_masks = [], 0, [], list(self.masks)
        size = 0
        for (a, b), span in zip(found, given):
            for at, stood in old_masks:
                if last <= at < a:
                    masks.append((size + at - last, stood))
            out += [self.text[last:a], REDACTED]
            size += a - last
            masks.append((size, span))
            size += len(REDACTED)
            last = b
        masks += [(size + at - last, stood) for at, stood in old_masks if at >= last]
        self.text, self.masks = "".join(out) + self.text[last:], masks


def found(text: str) -> list[Span]:
    """Where ``RULES`` find a value, in order; nowhere while Guard is off."""
    return _found(text) if on() else []


def _found(text: str) -> list[Span]:
    return sorted({span for rule in RULES for span in rule(text)})


def mask(text: str, steps: Iterable[Step] = (), *, always: bool = False) -> str:
    """``text`` with what ``steps`` mask, each as before and in their order,
    and every value ``RULES`` find in ``text`` itself. ``always``: whatever
    Guard's switch says, for what is not a chat's."""
    trace = _Trace(text)
    for pattern, repl in steps:
        trace.step(pattern, repl)
    new = _found(text) if always else found(text)
    if not new:
        return trace.text
    hidden: list[list[int]] = []
    spans = sorted([(a, b, False) for _, (a, b) in trace.masks] + [(a, b, True) for a, b in new])
    was_new = False
    for a, b, is_new in spans:
        if hidden and (a < hidden[-1][1] or a == hidden[-1][1] and (is_new or was_new)):
            hidden[-1][1] = max(hidden[-1][1], b)
            was_new = was_new or is_new
        else:
            hidden.append([a, b])
            was_new = is_new
    out, last = [], 0
    for a, b in hidden:
        out += [text[last:a], REDACTED]
        last = b
    return "".join(out) + text[last:]
