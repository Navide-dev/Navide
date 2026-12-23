"""antigravity's ask_question with several questions, answered one at a time
from chat: each card says where in the questionnaire it is, and one that
expires part way says the questionnaire was not sent (agy hands it to the
agent only once the last question is answered). Prompts rewritten from the
structure of a real capture; the questions are neutral stand-ins."""

from agent_team_backend.channels import notices, relay

Q1 = "Question\nQuestion 1/2: Which area should be done first?"
Q2 = "Question\nQuestion 2/2: How should the work be split?"
ROWS = ["Area A", "Area B", "Write-in..."]


def _request(prompt: str) -> relay.RelayRequest:
    return relay.RelayRequest(id="q1", pane_id="p", kind="question", options=list(ROWS),
                              loc=relay.Location("telegram", "bot", "chat"), prompt=prompt,
                              agent_key="antigravity")


def test_question_step_reads_the_question_number() -> None:
    assert relay.question_step(Q1) == (1, 2)
    assert relay.question_step(Q2) == (2, 2)
    assert relay.question_step("Question 1/1: one only") is None
    assert relay.question_step("Do you want to proceed?") is None


def test_the_card_says_which_question_it_is() -> None:
    assert "第 1／2 題" in relay.prompt_text(_request(Q1), Q1, "zh-TW")
    assert "Question 2 of 2" in relay.prompt_text(_request(Q2), Q2, "en-US")


def test_a_single_question_card_has_no_step_line() -> None:
    one = "Question 1/1: Which area?"
    assert "1／1" not in relay.prompt_text(_request(one), one, "zh-TW")


def test_the_write_in_row_is_answered_with_reply_text() -> None:
    request = _request(Q1)
    assert relay.answer_payload(request, "3", "Split by owner") == {"kind": "question", "option": 3, "text": "Split by owner"}
    assert relay.answer_payload(request, "3") is None
    assert not any(data.endswith(":3") for _, data in relay.buttons_for(request))


def test_an_expired_card_part_way_says_the_questionnaire_was_not_sent() -> None:
    key, kw = relay.expired_note(_request(Q2))
    assert notices.text("zh-TW", key, **kw) == "⚠️ 問卷還沒送出，停在第 2 題"
    assert relay.expired_note(_request("Do you want to proceed?")) == ("relay_expired", {})


def test_every_language_has_the_new_lines() -> None:
    for lang in relay.STRINGS:
        assert "{n}" in relay.STRINGS[lang]["question_step"] and "{m}" in relay.STRINGS[lang]["question_step"]
        assert "{n}" in notices.text(lang, "relay_questionnaire_stopped", n="{n}")
