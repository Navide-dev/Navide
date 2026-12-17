"""An answer note quotes the option it picked, after its number."""
from __future__ import annotations

from agent_team_backend.channels import relay


def test_a_picked_option_is_quoted_after_its_number() -> None:
    answer = {"kind": "question", "option": 2}
    assert relay.describe_answer(answer, "zh-TW", ["Keep", "Discard"]) == "選項 2「Discard」"
    assert relay.describe_answer(answer, "en-US", ["Keep", "Discard"]) == 'Option 2 "Discard"'


def test_without_options_the_note_stays_the_number() -> None:
    assert relay.describe_answer({"kind": "question", "option": 2}, "zh-TW") == "選項 2"
    assert relay.describe_answer({"kind": "question", "option": 5}, "zh-TW", ["Keep"]) == "選項 5"


def test_a_free_text_row_is_not_quoted() -> None:
    answer = {"kind": "question", "option": 3, "text": "mine"}
    assert relay.describe_answer(answer, "zh-TW", ["Keep", "Discard", "Type something."]) == "選項 3（自由輸入）"


def test_multi_select_quotes_the_rows_without_their_boxes() -> None:
    options = ["[✔] Lint", "[ ] Unit tests", "[ ] Type something"]
    answer = {"kind": "multi", "options": [1, 2, 3], "text": "docs"}
    assert relay.describe_answer(answer, "zh-TW", options) == "選項 1、2、3「Lint、Unit tests」（含自由輸入）"


def test_a_long_option_is_cut() -> None:
    note = relay.describe_answer({"kind": "question", "option": 1}, "en-US", ["x" * 200])
    assert note == 'Option 1 "' + "x" * 79 + '…"'


def test_permission_answers_are_unchanged() -> None:
    assert relay.describe_answer({"kind": "permission", "choice": "allow"}, "zh-TW", ["Yes", "No"]) == "允許"


def test_every_language_can_quote() -> None:
    for lang in relay.STRINGS:
        assert "Keep" in relay.describe_answer({"kind": "question", "option": 1}, lang, ["Keep"])
