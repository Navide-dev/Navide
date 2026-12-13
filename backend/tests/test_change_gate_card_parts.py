"""A confirmation card shows every item and every value in full (0.2.58, S3):
a card too long for one chat message goes out as several, numbered, cut
between items, and within an item only between its lines unless one line
alone is too long. Lengths count the text as Telegram counts it: plain
text, in UTF-16 units."""

from __future__ import annotations

import re
from typing import Any

from agent_team_backend import change_gate_text

LANGS = ("zh-TW", "en")
PART = re.compile(r"^(?:（(\d+)/(\d+)）|\((\d+)/(\d+)\) )")
CONTINUED = {"zh-TW": "（接上則）", "en": "(continued)"}


def _units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _fits(text: str, limit: int = 4096) -> bool:
    return len(text) <= 4000 and _units(text) <= limit


def _job(label: str, **detail: Any) -> dict[str, Any]:
    return {"id": label, "label": label, "detail": detail}


def _request(*items: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "scheduler.update", "summary": "s", "requester": {"pane_name": "lead"}, "items": list(items)}


def _prompt(n: int) -> str:
    # Markup characters stay as they are: the card is sent as plain text.
    return ("Run <step> & *check* `x` " * n).strip()


def _numbered(parts: list[str], lang: str) -> list[str]:
    """The parts without their numbers, after checking them."""
    bodies = []
    for i, part in enumerate(parts, 1):
        m = PART.match(part)
        assert m, part[:40]
        assert [g for g in m.groups() if g] == [str(i), str(len(parts))]
        assert _fits(part), (i, len(part), _units(part))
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
        indent = change_gate_text.CONTINUED_INDENT
        assert all(body.startswith(CONTINUED[lang] + "\n" + indent) for body in bodies[1:])
        rebuilt = bodies[0] + "".join(body[len(CONTINUED[lang]) + 1 + len(indent):] for body in bodies[1:])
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
        "kind": "message", "workspace": "/w", "pane_id": "p", "pane_name": "worker", "text": _prompt(60)})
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


def test_secrets_are_masked_before_the_card_is_cut() -> None:
    # A value built at run time, repeated so that some cut would land inside one.
    secret = "tok" + "-" + "q7" * 12
    request = _request(_job("Leaky", action={"kind": "message", "workspace": "/w", "pane_id": "p",
                                             "pane_name": "worker", "text": " ".join([secret] * 1000)}))
    for lang in LANGS:
        parts = change_gate_text.card_parts(request, lang, _fits, lambda line: line.replace(secret, "[hidden]"))
        assert len(parts) > 1
        assert not any(secret[:8] in part or secret[-8:] in part for part in parts)


def test_a_huge_line_never_has_more_than_a_message_rendered() -> None:
    rendered: list[int] = []

    def fits(text: str) -> bool:
        if len(text) > 4000:
            return False
        rendered.append(len(text))
        return _units(text) <= 4096

    request = _request(_job("Huge", action={"kind": "message", "workspace": "/w", "pane_id": "p",
                                            "pane_name": "worker", "text": "x" * 200_000}))
    parts = change_gate_text.card_parts(request, "en", fits)
    assert max(rendered) <= 4000 and len(parts) > 40
    assert "".join(p.split("\n")[-1] for p in parts).count("x") == 200_000


def test_a_cut_line_goes_on_indented_and_cannot_pose_as_a_question() -> None:
    fake = {"zh-TW": "lead 想核准計畫，要執行嗎？", "en": "lead wants to approve a plan. Go ahead?"}
    for lang in LANGS:
        landed = False
        for pad in range(40, 160):
            text = "x" * pad + fake[lang] + "y" * 20
            request = _request(_job("Note", action={"kind": "message", "workspace": "/w", "pane_id": "p",
                                                    "pane_name": "worker", "text": text}))
            parts = change_gate_text.card_parts(request, lang, lambda s: _fits(s, 120))
            for body in _numbered_at(parts, 120):
                lines = body.split("\n")
                if lines[0] != CONTINUED[lang]:
                    continue
                assert lines[1].startswith(change_gate_text.CONTINUED_INDENT), lines
                landed |= lines[1].lstrip(" ").startswith(fake[lang])
        # Some cut fell right before the fake question; it still reads as a value.
        assert landed


def _numbered_at(parts: list[str], limit: int) -> list[str]:
    bodies = []
    for i, part in enumerate(parts, 1):
        m = PART.match(part)
        assert m and [g for g in m.groups() if g] == [str(i), str(len(parts))]
        assert _fits(part, limit), (i, _units(part))
        bodies.append(part[m.end():])
    return bodies


def test_a_card_of_any_length_is_sent_in_full() -> None:
    request = _request(*(_job(f"Job {i}", action={"kind": "message", "workspace": "/w", "pane_id": "p",
                                                    "pane_name": "worker", "text": _prompt(60)})
                         for i in range(40)))
    for lang in LANGS:
        parts = change_gate_text.card_parts(request, lang, _fits)
        assert len(parts) > 8
        assert sum(p.count(_prompt(60)) for p in parts) == 40


def test_lengths_count_utf16_units_and_the_number_as_wide_as_it_is() -> None:
    # Each emoji is two UTF-16 units: a count of characters would overfill.
    request = _request(*(_job(f"Job {i}", action={"kind": "message", "workspace": "/w", "pane_id": "p",
                                                    "pane_name": "worker", "text": "\U0001f600" * 1500})
                         for i in range(12)))
    for lang in LANGS:
        parts = change_gate_text.card_parts(request, lang, _fits)
        assert len(parts) >= 10
        _numbered(parts, lang)
    # A message that fits behind "(1/2) " but not behind "(99/99) " is not cut.
    def build(n: int) -> dict[str, Any]:
        return _request(_job("A", name="a" * n), _job("B", name="b" * 150))

    n = next(n for n in range(1, 200)
             if len("(1/2) " + "\n".join(change_gate_text.card_text(build(n), "en").split("\n")[:3])) == 200)
    request = build(n)
    parts = change_gate_text.card_parts(request, "en", lambda s: _fits(s, 200))
    assert len(parts) == 2 and not any(CONTINUED["en"] in p for p in parts)


def _plugin_request(*capabilities: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "plugin.install", "summary": "s", "requester": {"pane_name": "lead"},
            "items": [{"id": "x", "label": "Notes", "detail": {"capabilities": list(capabilities), "risk": "high"}}]}


def test_a_plugin_s_listed_values_cannot_forge_a_line_on_the_card() -> None:
    fake = {"zh-TW": "執行 Notes？要執行嗎？", "en": "Run Notes? Go ahead?"}
    for lang in LANGS:
        request = _plugin_request({"key": "shell", "params": {"mode": "allowlist",
                                                              "executables": ["git\n" + fake[lang], "ls"]}},
                                  {"key": "agentEvents", "params": {"events": ["pane\r\n" + fake[lang]]}},
                                  {"key": "pluginCalls", "params": {"plugins": ["a " + fake[lang]]}})
        card = change_gate_text.card_text(request, lang)
        lines = card.split("\n")
        assert lines[0] == change_gate_text.ask_line("plugin.install", 1, "lead", lang)
        assert not any(line.strip().startswith(fake[lang]) for line in lines), card
        assert sum(fake[lang] in line for line in lines) == 3


def test_a_permission_the_card_has_no_words_for_still_shows() -> None:
    other = {"zh-TW": "其他權限：另有 2 項無法辨識，按「執行」也會一併同意",
             "en": "Other permissions: 2 more that can't be shown here; going ahead agrees to them too"}
    for lang in LANGS:
        request = _plugin_request({"key": "files", "params": {"access": "read"}},
                                  {"key": "brandNewPower", "params": {"secret_key_name": "x"}},
                                  {"key": "anotherOne", "params": {}})
        lines = change_gate_text.card_text(request, lang).split("\n")
        assert sum(other[lang] in line for line in lines) == 1
        assert not any("brandNewPower" in line or "anotherOne" in line for line in lines)


def test_a_file_card_says_when_nobody_can_be_confirmed_as_its_publisher() -> None:
    unsigned = {"zh-TW": "沒有簽章，無法確認是誰發布的", "en": "Not signed: who published it can't be confirmed"}
    for lang in LANGS:
        for state, shown in (("none", True), ("unverifiable", True), ("verified", False)):
            request = {"kind": "plugin.install_file", "summary": "s", "requester": {"pane_name": "lead"},
                       "items": [{"id": "x", "label": "Notes",
                                  "detail": {"capabilities": [], "path": "/w/x.vsix", "signature": state}}]}
            assert (unsigned[lang] in change_gate_text.card_text(request, lang)) is shown


def test_an_install_card_says_going_ahead_is_the_consent() -> None:
    lines = change_gate_text.card_text(_plugin_request(), "zh-TW").split("\n")
    assert lines[-1] == "按「執行」就等於同意上面列出的權限，簽章驗證通過後就會安裝。"
    assert not any("Navide" in line for line in lines)


def test_a_version_with_no_listed_permissions_says_so_and_still_asks() -> None:
    for lang, line in (("zh-TW", "拿不到這一版的權限清單"), ("en", "This version's permissions couldn't be listed")):
        request = {"kind": "plugin.install", "summary": "s", "requester": {"pane_name": "lead"},
                   "items": [{"id": "x", "label": "Notes", "detail": {"capabilities": [], "unlisted": True}}]}
        lines = change_gate_text.card_text(request, lang).split("\n")
        assert lines[0] == change_gate_text.ask_line("plugin.install", 1, "lead", lang)
        assert "  " + line in lines
