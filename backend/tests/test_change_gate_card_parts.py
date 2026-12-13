"""A confirmation card shows every item and every value in full (0.2.58, S3):
a card too long for one chat message goes out as several, numbered, cut
between items, and within an item only between its lines unless one line
alone is too long. Lengths count the text as Telegram is sent it: HTML."""

from __future__ import annotations

import re
from typing import Any

from agent_team_backend import change_gate_text
from agent_team_backend.channels.text import markdown_to_telegram_html

LANGS = ("zh-TW", "en")
PART = re.compile(r"^(?:（(\d+)/(\d+)）|\((\d+)/(\d+)\) )")
CONTINUED = {"zh-TW": "（接上則）", "en": "(continued)"}


def _fits(text: str) -> bool:
    return len(text) <= 4000 and len(markdown_to_telegram_html(text)) <= 4096


def _job(label: str, **detail: Any) -> dict[str, Any]:
    return {"id": label, "label": label, "detail": detail}


def _request(*items: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "scheduler.update", "summary": "s", "requester": {"pane_name": "lead"}, "items": list(items)}


def _prompt(n: int) -> str:
    # "&", "<" and quotes grow when escaped: the HTML is longer than the text.
    return ("Run <step> & check \"x\" " * n).strip()


def _numbered(parts: list[str], lang: str) -> list[str]:
    """The parts without their numbers, after checking them."""
    bodies = []
    for i, part in enumerate(parts, 1):
        m = PART.match(part)
        assert m, part[:40]
        assert [g for g in m.groups() if g] == [str(i), str(len(parts))]
        assert _fits(part), (i, len(part), len(markdown_to_telegram_html(part)))
        bodies.append(part[m.end():])
    return bodies


def test_a_long_instruction_shows_whole_on_the_card() -> None:
    prompt = _prompt(300)
    request = _request(_job("Nightly", action={"kind": "message", "workspace": "/w", "pane_id": "p",
                                               "pane_name": "worker", "text": prompt}))
    for lang in LANGS:
        assert prompt in change_gate_text.card_text(request, lang)
        parts = change_gate_text.card_parts(request, lang, _fits)
        assert len(parts) > 1
        bodies = _numbered(parts, lang)
        # One line too long for a message: cut inside it, continued after.
        assert all(body.startswith(CONTINUED[lang] + "\n") for body in bodies[1:])
        rebuilt = bodies[0] + "".join(body[len(CONTINUED[lang]) + 1:] for body in bodies[1:])
        assert prompt in rebuilt


def test_a_short_card_is_one_message_without_a_number() -> None:
    request = _request(_job("Nightly", name="Daily"))
    for lang in LANGS:
        parts = change_gate_text.card_parts(request, lang, _fits)
        assert parts == [change_gate_text.card_text(request, lang)]
        assert not PART.match(parts[0])


def test_a_long_card_is_cut_between_items_and_numbered() -> None:
    names = [f"Job {i}" for i in range(6)]
    request = _request(*(_job(name, name=f"{name} renamed", action={
        "kind": "message", "workspace": "/w", "pane_id": "p", "pane_name": "worker", "text": _prompt(40)})
        for name in names))
    for lang in LANGS:
        whole = change_gate_text.card_text(request, lang)
        parts = change_gate_text.card_parts(request, lang, _fits)
        assert len(parts) == 3, [len(p) for p in parts]
        bodies = _numbered(parts, lang)
        assert not any(body.startswith(CONTINUED[lang]) for body in bodies)
        # Every part ends where an item ends: together they are the card.
        assert "\n".join(bodies) == whole
        for name in names:
            holding = [b for b in bodies if f"• {name}\n" in b + "\n"]
            assert len(holding) == 1
            block = whole.split(f"• {name}\n", 1)[1].split("\n• ", 1)[0]
            assert block in holding[0]


def test_one_item_too_long_for_a_message_is_cut_between_its_lines() -> None:
    lines_of = {"name": "A" * 2500, "action": {"kind": "message", "workspace": "/w", "pane_id": "p",
                                               "pane_name": "worker", "text": _prompt(80)}}
    request = _request(_job("Huge", **lines_of))
    for lang in LANGS:
        whole = change_gate_text.card_text(request, lang).split("\n")
        parts = change_gate_text.card_parts(request, lang, _fits)
        assert len(parts) == 2
        bodies = _numbered(parts, lang)
        assert bodies[1].startswith(CONTINUED[lang] + "\n")
        shown = bodies[0].split("\n") + bodies[1].split("\n")[1:]
        # No line was cut: each is whole, in order, in one part.
        assert shown == whole
