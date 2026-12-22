"""What made a CLI take a turn: the category the cost ledger files each call under.

A log reader calls :func:`classify` on every prompt record it passes and keeps
the answer until the next one, so a call is filed under the prompt it answers.
Only the category leaves this module; the prompt's words are never stored.

Navide writes its messages into a pane inside an envelope whose hint carries the
message key. The sending side notes what the message was (a schedule, a group
chat, ...) under that key (:func:`note_message`), because the envelope alone
cannot tell a schedule from another host message. Text Navide types without an
envelope (a spawned pane's task, a continue nudge) is noted by its first
characters (:func:`note_injected`). Both notes live in memory for as long as a
prompt takes to reach the transcript. A prompt that cannot be told apart is
UNCLASSIFIED, never guessed.
"""

from __future__ import annotations

import re
import time
from collections import OrderedDict
from threading import Lock

UNCLASSIFIED = ""
TYPED = "typed"
CHAT = "chat"
PANE = "pane"
SCHEDULE = "schedule"
GROUP = "group"
BACKGROUND = "background"
SUBAGENT = "subagent"
OTHER = "other"

_NOTES_MAX = 4096
#: How long an injected text may take to show up as a prompt record.
_INJECTED_TTL_S = 1800.0
#: How long it still answers after the first record matched it: a transcript has
#: more than one reader, but the same words typed later are the user's own.
_MATCHED_TTL_S = 60.0
_HEAD_CHARS = 64
#: How far into a prompt its opening is looked for (a wrapper may precede it).
_SCAN_CHARS = 4000

_ENVELOPE = re.compile(r"^[ \t]*\[Navide MSG\] from: \S", re.MULTILINE)
_NOTICE = "[Navide MSG]"
#: The key in the envelope's reply hint: whole, or its last 8 characters.
_KEY = re.compile(r"---MSG-START--- to: [^\n]*? re: ([^\s，]+)|；訊息 ([^\s）]{1,8})）")
_PASTED = re.compile(r"\s*<pasted_content\b[^>]*>\s*")
_TASK_NOTIFICATION = "<task-notification>"
_STOP_HOOK = "Stop hook feedback"

_lock = Lock()
_messages: OrderedDict[str, str] = OrderedDict()
_injected: OrderedDict[str, tuple[str, float]] = OrderedDict()


def note_message(msg_key: str, origin: str) -> None:
    """``msg_key`` is about to be handed to a pane as an ``origin`` message."""
    if not msg_key or not origin:
        return
    with _lock:
        _messages[msg_key] = origin
        _messages.move_to_end(msg_key)
        while len(_messages) > _NOTES_MAX:
            _messages.popitem(last=False)


def note_injected(text: str, origin: str = OTHER) -> None:
    """Navide is typing ``text`` into a pane itself. A note already held for the
    same text keeps its more telling category (a spawn's task is noted before
    the window types it)."""
    head = _head(text)
    if not head:
        return
    now = time.monotonic()
    with _lock:
        held = _injected.get(head)
        if held is not None and held[1] > now and origin == OTHER:
            origin = held[0]
        _injected[head] = (origin, now + _INJECTED_TTL_S)
        _injected.move_to_end(head)
        while len(_injected) > _NOTES_MAX:
            _injected.popitem(last=False)


def classify(text: str, *, notification: bool = False) -> str:
    """The category of one prompt. ``notification``: the CLI marks the record as
    its own task notification rather than something submitted to it."""
    body = _PASTED.sub("", text or "", count=1) if _PASTED.match(text or "") else (text or "")
    body = body.lstrip()
    if notification or body.startswith(_TASK_NOTIFICATION):
        # A Stop hook hands messages over in the same wrapper a finished
        # background task uses; only what is inside tells them apart.
        if _STOP_HOOK not in body[:_SCAN_CHARS]:
            return BACKGROUND
        found = _ENVELOPE.search(body)
        return _message_origin(body[found.start():]) if found else OTHER
    if _ENVELOPE.match(body):
        return _message_origin(body)
    if body.startswith(_NOTICE):
        return OTHER
    return _injected_origin(body) or TYPED


def _message_origin(envelope: str) -> str:
    key = ""
    for whole, tail in _KEY.findall(envelope):
        key = whole or tail  # the hint is the last line: what the body quotes comes first
    if not key:
        return UNCLASSIFIED
    with _lock:
        noted = _messages.get(key)
        if noted is None and len(key) <= 8:
            noted = next((o for k, o in reversed(_messages.items()) if k.endswith(key)), None)
    if noted is not None:
        return noted
    # Not noted: sent before this backend started, or pane to pane inside one
    # window. A host's key says nothing about what the host was doing.
    if len(key) <= 8 or key.startswith("host:"):
        return UNCLASSIFIED
    return OTHER if key.startswith("external:") else PANE


def _injected_origin(body: str) -> str:
    """The noted category of a prompt Navide typed; '' when nobody noted it."""
    start = _squash(body[:_SCAN_CHARS])
    now = time.monotonic()
    with _lock:
        for head in [h for h, (_o, until) in _injected.items() if until <= now]:
            del _injected[head]
        for head, (origin, until) in reversed(_injected.items()):
            # A short text ("continue") is only that text, not any prompt that
            # starts with it.
            if start == head or (len(head) == _HEAD_CHARS and start.startswith(head)):
                _injected[head] = (origin, min(until, now + _MATCHED_TTL_S))
                return origin
    return ""


def _squash(text: str) -> str:
    """Without whitespace and control characters: the CLI re-wraps what it is typed."""
    return "".join(ch for ch in re.sub(r"\x1b\[[0-9;?]*[~A-Za-z]", "", text) if ch.isprintable() and not ch.isspace())


def _head(text: str) -> str:
    return _squash((text or "")[:_SCAN_CHARS])[:_HEAD_CHARS]


def reset_for_tests() -> None:
    with _lock:
        _messages.clear()
        _injected.clear()
