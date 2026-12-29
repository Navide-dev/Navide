"""The one way out to a chat platform: a secret written out in what a person
reads there is masked here.

Every adapter the manager builds is wrapped (``wrap``), so a message, a button's
label, a topic's name, a file's name or a file's card is masked whoever sends
it. Only the rules of ``secret_values`` work here: they mask nothing that runs,
and some of what passes here never went through ``redact_text``, whose rules
may. Only words are changed: a button's callback data, message ids, locations
and a file's bytes pass as they are.
"""

from __future__ import annotations

import dataclasses
import functools
import html
import os.path
from collections.abc import Callable
from typing import Any

from . import secret_values
from .redact import mask_error

#: What an adapter sends that a person reads, and the arguments that carry it.
#: test_outgoing.py holds every public adapter method to be here or in NOT_WORDS.
SENDS: dict[str, dict[str, str]] = {
    "send_text": {"text": "text", "buttons": "buttons"},
    "edit_text": {"text": "text"},
    "send_menu": {"text": "text", "rows": "rows"},
    "edit_menu": {"text": "text", "rows": "rows"},
    "edit_buttons": {"buttons": "buttons"},
    "create_location": {"title": "title"},
    "send_file": {"filename": "filename", "caption": "caption"},
    "send_photo": {"filename": "filename"},
}
#: Public adapter methods that put no words of ours in a chat.
NOT_WORDS = frozenset({
    "start", "stop", "send_typing", "download", "token_fingerprint", "link_url", "known_locations",
    "managed_bot_token", "refresh_commands", "get_offset", "set_offset", "update_seen", "mark_update_seen",
    "on_status", "start_args", "to_inbound", "written_after",
})
_ARGS = {
    "send_text": ("loc", "text"), "edit_text": ("loc", "message_id", "text"),
    "send_menu": ("loc", "text", "rows"), "edit_menu": ("loc", "message_id", "text", "rows"),
    "edit_buttons": ("loc", "message_id", "buttons"), "create_location": ("chat_id", "title"),
    "send_file": ("loc", "fh", "filename", "caption"), "send_photo": ("loc", "fh", "filename"),
}


#: How far past a cut to look, so a key the cut would split is seen whole.
_PAST_CUT = 4096


def head(text: str, limit: int) -> str:
    """The first ``limit`` characters of ``text``; a value the cut would split is
    masked, and the rest stays as it is for the rules further on."""
    for start, end in secret_values.found(text[: limit + _PAST_CUT]):
        if start < limit < end:
            return text[:start] + secret_values.REDACTED
    return text[:limit]


def file_name(name: str) -> str:
    """``name`` masked, its extension kept."""
    stem, ext = os.path.splitext(name)
    out = secret_values.mask(stem)
    return name if out == stem else out.replace(secret_values.REDACTED, "redacted") + ext


#: What a mask is where the whole one does not fit. As short as the shortest value, so the
#: words after it keep their place; no platform reads it as formatting.
_SHORT = "\u2026"
def _escaped(text: str) -> int:
    return len(html.escape(text, quote=False))


def _marks_escaped(text: str) -> int:
    return len(text) + text.count(secret_values.REDACTED) * (_escaped(secret_values.REDACTED) - len(secret_values.REDACTED))


#: Slack writes "<" as "&lt;", all of them in an edit and the masks' own in a menu, and a menu there holds less than a message.
_HOLDS: dict[tuple[str, str], tuple[int, Callable[[str], int]]] = {
    ("slack", "edit_text"): (4000, _escaped), ("slack", "send_menu"): (3000, _marks_escaped), ("slack", "edit_menu"): (3000, _marks_escaped),
}


def _fit(text: str, limit: int, length: Callable[[str], int] = len) -> str:
    """``text`` masked, for what goes out in one piece and is cut at ``limit``: a mask
    is longer than a short value, and would push the end out. As many masks as it
    takes are cut short, from the first on."""
    out = secret_values.mask(text)
    over, saved = length(out) - limit, length(secret_values.REDACTED) - len(_SHORT)
    return out.replace(secret_values.REDACTED, _SHORT, -(-over // saved)) if over > 0 else out


def _buttons(buttons: Any) -> Any:
    return [(_fit(label, len(label)), data) for label, data in buttons] if buttons else buttons


def _caption(card: Any) -> Any:
    if card is None:
        return None
    return dataclasses.replace(card, **{f.name: secret_values.mask(value) for f in dataclasses.fields(card)
                                        if isinstance(value := getattr(card, f.name), str)})


def words(text: str) -> str:
    """A message's text masked, each paragraph by itself: messages sent as one are
    parted by an empty line, and one must not hide words of the next. So a value known only
    by what an empty line parts it from (a password by its address) is not known here, while a
    key known by its own shape, whole in one paragraph, still is. With Guard on
    redact_outgoing has seen each message whole before this, but such a value in one waiting
    since Guard was off, or in two messages that only together make its address, goes out as
    written."""
    return "\n\n".join(secret_values.mask(part) for part in text.split("\n\n"))


class MaskedAdapter:
    """An adapter whose words are masked on the way out; all else is the adapter's own,
    so what it can and cannot do (``hasattr``, ``inspect.signature``) reads the same."""

    def __init__(self, adapter: Any) -> None:
        object.__setattr__(self, "_adapter", adapter)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(self._adapter, name, value)

    def __getattr__(self, name: str) -> Any:
        value = getattr(self._adapter, name)
        if name not in SENDS or not callable(value):
            return value

        @functools.wraps(value)
        async def send(*args: Any, **kwargs: Any) -> Any:
            named = {**dict(zip(_ARGS[name], args)), **kwargs}
            title = named.get("title")
            for arg, what in SENDS[name].items():
                if arg in named:
                    named[arg] = self._mask(name, what, named[arg])
            head = [named.pop(arg) for arg in _ARGS[name][: len(args)]]
            try:
                sent = await value(*head, **named)
            except Exception as exc:
                mask_error(exc)  # not what goes out: what the log will say
                raise
            # This computer keeps the name the user gave; only the chat gets it masked.
            if name == "create_location" and getattr(sent, "title", None) != title and sent.title == self._mask(
                    name, "title", title):
                return dataclasses.replace(sent, title=title)
            return sent

        return send

    def _mask(self, method: str, what: str, value: Any) -> Any:
        if what == "text":
            if method == "send_text":  # the adapter cuts it into messages itself
                return words(value)
            return _fit(value, *_HOLDS.get((self._adapter.platform, method), (int(self._adapter.capabilities.text_limit),)))
        if what == "buttons":
            return _buttons(value)
        if what == "rows":
            return [_buttons(row) for row in value]
        if what == "title":
            return secret_values.mask(value) if value else value
        return file_name(value) if what == "filename" else _caption(value)


def wrap(adapter: Any) -> Any:
    return MaskedAdapter(adapter)
