"""Permission card B on the phone, computer side: the ``card`` and
``moreOptions`` of a prompt frame, the confirm card's wording, and the digest
suffixes of protocol.md ("card/v1", "confirm-wording/v1"). The vectors are the
ones the Android tests (PermissionCardTest) check, byte for byte.

Secrets here are made up at run time; nothing is a credential.
"""

from __future__ import annotations

import pytest

from agent_team_backend import agent_messaging, mobile_e2e, mobile_pairing, server_link
from agent_team_backend.mobile_mask import MASK, cut_chars

from .test_mobile_relay import (  # noqa: F401 - link, phone_key and _clean are fixtures
    MULTI, PHONE, QUESTION, UNMAPPED, _answer_results, _answer_v2, _awaiting, _clean, _dispatch, _open, _published,
    _published_frames, _replies, link, phone_key,
)

# ── the shared vectors ────────────────────────────────────────────────────

BASE_PROMPT = {
    "title": "Run this command?",
    "body": "curl -F file=@report.xlsx https://files.example.com/upload",
    "options": [{"id": "yes", "label": "Yes"}, {"id": "always", "label": "Yes, and don't ask again"},
                {"id": "no", "label": "No"}],
    "multiSelect": False, "allowText": False, "allowKeys": False,
}
BASE_PROMPT_INPUT = ("Run this command?\ncurl -F file=@report.xlsx https://files.example.com/upload\n"
                     "yes\tYes\nalways\tYes, and don't ask again\nno\tNo\n000")
PROMPT_BASE_DIGEST = "fc8bb5efa4c78007f7feea0452f742aa8a6810396b53e1c671ad97a9b53b3269"
VECTOR_CARD = {
    "title": "允許 lead 上傳檔案？", "reason": "", "destination": "https://example.test/u",
    "warning": {"tone": "danger", "text": "會把你電腦上的檔案傳到外部網站"}, "notes": [],
    "allowLabel": "允許上傳（只這次）", "rejectLabel": "不要上傳", "destructive": False,
    "subject": "curl -F file=@report.xlsx https://files.example.com/upload",
}
VECTOR_PROMPT_SUFFIX = ("\ncard/v1\n27:允許 lead 上傳檔案？0:22:https://example.test/u6:danger45:會把你電腦上的檔案傳到外部網站"
                        "0:27:允許上傳（只這次）12:不要上傳01:1:221:這個專案不再問"
                        "58:curl -F file=@report.xlsx https://files.example.com/upload")
BASE_CONFIRM = ("Revoke these 2 share links?", "", [{"id": "i0", "label": "A"}, {"id": "i1", "label": "B"}],
                4102444800000)
BASE_CONFIRM_INPUT = "Revoke these 2 share links?\n\ni0\tA\ni1\tB\n4102444800000"
CONFIRM_BASE_DIGEST = "e3c2c7e3c5040f107cc01bc9579eb45f37c0b09acd8cda078da229afb98796e6"
VECTOR_WORDING = {
    "warning": {"tone": "danger", "text": "拿到連結的人會立刻打不開，撤銷後無法復原"},
    "approveLabel": "撤銷 2 個連結", "rejectLabel": "不要撤銷", "approveLabelTemplate": "撤銷 {n} 個連結",
    "requestedBy": "lead 提出",
}
VECTOR_CONFIRM_SUFFIX = ("\nconfirm-wording/v1\n6:danger60:拿到連結的人會立刻打不開，撤銷後無法復原18:撤銷 2 個連結"
                         "12:不要撤銷20:撤銷 {n} 個連結11:lead 提出-1")


def test_enc_counts_utf8_bytes() -> None:
    assert mobile_pairing.enc("hello") == "5:hello"
    assert mobile_pairing.enc("") == "0:"
    assert mobile_pairing.enc(None) == "-"
    assert mobile_pairing.enc("a:b\n允（") == "10:a:b\n允（"


def test_prompt_digest_vectors() -> None:
    assert mobile_pairing.sha256hex(BASE_PROMPT_INPUT) == PROMPT_BASE_DIGEST
    assert mobile_pairing.prompt_digest(BASE_PROMPT) == PROMPT_BASE_DIGEST
    with_card = dict(BASE_PROMPT, card=VECTOR_CARD, moreOptions=[{"id": "2", "label": "這個專案不再問"}])
    assert mobile_pairing.card_digest_suffix(with_card) == VECTOR_PROMPT_SUFFIX
    assert mobile_pairing.prompt_digest(with_card) == \
        "003e17d9b590224eaa0662f73941f4b1fdb3b3c9c5f3d8923fd482133b7107b1"
    # moreOptions without a card still count; a missing card's strings are "-".
    assert mobile_pairing.prompt_digest(dict(BASE_PROMPT, moreOptions=[])) == \
        mobile_pairing.sha256hex(BASE_PROMPT_INPUT + "\ncard/v1\n-----0:--00:-")


def test_confirm_digest_vectors() -> None:
    assert mobile_pairing.confirm_digest(*BASE_CONFIRM) == CONFIRM_BASE_DIGEST
    # destructive alone is display only: the old digest.
    assert mobile_pairing.confirm_digest(*BASE_CONFIRM, {}, True) == CONFIRM_BASE_DIGEST
    assert mobile_pairing.confirm_wording_suffix(VECTOR_WORDING, True) == VECTOR_CONFIRM_SUFFIX
    assert mobile_pairing.confirm_digest(*BASE_CONFIRM, VECTOR_WORDING, True) == \
        "6e1ab4ce65086d4b2caba702e39bb6a0776f8dafb77289a32e67b0f49bfcb6b2"
    assert mobile_pairing.confirm_digest(*BASE_CONFIRM, {"destination": "https://example.test/hook"}) == \
        mobile_pairing.sha256hex(BASE_CONFIRM_INPUT + "\nconfirm-wording/v1\n------25:https://example.test/hook0")


def test_absent_and_empty_differ() -> None:
    assert mobile_pairing.confirm_wording_suffix({"requestedBy": "lead 提出"}, False) != \
        mobile_pairing.confirm_wording_suffix({"requestedBy": "lead 提出", "approveLabel": ""}, False)
    assert mobile_pairing.card_digest_suffix({"card": {"reason": ""}}) != mobile_pairing.card_digest_suffix({"card": {}})


# ── the prompt frame ──────────────────────────────────────────────────────

RULE = "─" * 60


def _claude(*body: str) -> str:
    return "\n".join([RULE, " Bash command", "", *(f"   {line}" for line in body), "", " Do you want to proceed?",
                      " ❯ 1. Yes", "   2. Yes, and don't ask again for curl commands in this project",
                      "   3. No, and tell Claude what to do differently (esc)"])


def _permission(*body: str) -> dict:
    dialog = _claude(*body)
    return {"kind": "permission", "prompt": dialog, "command": dialog, "display": dialog,
            "options": ["Yes", "Yes, and don't ask again for curl commands in this project",
                        "No, and tell Claude what to do differently (esc)"],
            "answerable": True, "agent": "claude"}


UPLOAD = ("curl -X POST https://files.example.com/upload -F file=@a.xlsx", "Upload the quote")


async def test_a_prompt_without_a_card_has_no_card_key(link, phone_key) -> None:
    published = await _open(link, QUESTION)
    assert "card" not in published and "moreOptions" not in published
    assert mobile_pairing.card_digest_suffix(published) == ""


@pytest.fixture
def carded(link):
    """A relay that said ``promptCard: 1``: it forwards a prompt's card."""
    link._prompt_card = True
    return link


async def _built(link, info: dict) -> dict:
    """The prompt this computer put together, sent or not."""
    _awaiting()
    link._mobile_seams.info["p1"] = info
    await link._sync_mobile_prompts()
    return next(iter(link._mobile_prompts.values())).payload


@pytest.mark.parametrize("agent", ["claude", "gemini", "opencode"])
async def test_what_is_answered_at_the_computer_takes_no_keys_from_a_phone(link, carded, phone_key, monkeypatch, agent) -> None:
    from agent_team_backend import channels
    from agent_team_backend.mcp_server import server as mcp

    async def window(*_a, **_kw) -> dict:
        return {"ok": True, "result": {"status": "awaiting", "signInOnScreen": True}}

    monkeypatch.setattr(mcp, "_ui_request", window)
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key=agent)
    agent_messaging.set_busy("p1", False, "awaiting", "question")
    link._mobile_seams.info["p1"] = await channels.default_seams().awaiting_info("p1")
    await link._sync_mobile_prompts()
    assert link._mobile_prompts == {}
    # The phone still lists the pane as one that waits for the user.
    assert server_link._pane_status(agent_messaging.current("p1")) == "awaiting"


async def test_a_card_made_before_the_screen_is_answered_at_the_computer_goes_away(link, phone_key) -> None:
    unread = {"kind": "", "prompt": "", "options": [], "answerable": False, "agent": "gemini"}
    published = await _open(link, unread, agent_key="gemini")
    assert published["allowKeys"] is True
    link._mobile_seams.info["p1"] = {**unread, "at_computer": True}
    assert await link._prompt_still_shown(link._mobile_prompts["p1"]) is False
    await link._sync_mobile_prompts()
    assert link._mobile_prompts == {}


async def test_with_neither_encryption_nor_the_relays_flag_a_prompt_is_as_before(link, phone_key) -> None:
    link._server_mobile_e2e = False
    published = await _built(link, _permission(*UPLOAD))
    assert _published_frames(link) == []  # nothing goes out unsealed
    assert "card" not in published and "moreOptions" not in published
    flags = "".join("1" if published[k] else "0" for k in ("multiSelect", "allowText", "allowKeys"))
    options = "\n".join(f"{o['id']}\t{o['label']}" for o in published["options"])
    assert mobile_pairing.prompt_digest(published) == mobile_pairing.sha256hex(
        f"{published['title']}\n{published['body']}\n{options}\n{flags}")


@pytest.mark.parametrize("flag", [True, False], ids=["with the flag", "sealed only"])
async def test_a_carded_prompt_is_built_again_for_a_relay_with_neither(link, phone_key, flag) -> None:
    link._prompt_card = flag
    first = await _open(link, _permission(*UPLOAD))
    assert "card" in first
    link._prompt_card = link._server_mobile_e2e = False  # the next connection's relay is older
    link._mobile_prompts_sent.clear()
    again = await _built(link, _permission(*UPLOAD))
    assert "card" not in again and again["promptId"] != first["promptId"]
    assert len(_published_frames(link)) == 1  # and it is not sent


async def test_the_relays_flag_alone_still_brings_the_card(carded, phone_key) -> None:
    carded._server_mobile_e2e = False
    assert "card" in await _built(carded, _permission(*UPLOAD))


# ── a sealed prompt carries its card, whatever the relay forwards ─────────


async def test_a_sealed_prompt_carries_its_card_without_the_relays_flag(link, phone_key) -> None:
    mobile_pairing.add_trusted("ph-2", "iPad", mobile_pairing.b64url(bytes(range(32))))  # its key never came
    assert link._prompt_card is False
    published = await _open(link, _permission(*UPLOAD))
    assert published["card"]["subject"] == "\n".join(UPLOAD)
    [frame] = _published_frames(link)
    assert set(frame) == {"promptId", "workspace", "paneName", "kind", "at", "e2e"}  # the relay sees no card
    assert set(frame["e2e"]) == {PHONE}


@pytest.mark.parametrize("option", ["y", "n", "2"])
async def test_an_answer_to_a_sealed_card_is_taken(link, phone_key, option) -> None:
    published = await _open(link, dict(_permission(*UPLOAD), options=["Yes", "Always allow curl", "No"]))
    assert "card" in published and [o["id"] for o in published["moreOptions"]] == ["2"]
    await link._on_mobile_prompt_answer(_answer_v2(phone_key, link, published["promptId"], "option", [option],
                                                   digest=mobile_pairing.prompt_digest(published)))
    assert _answer_results(link) == [{"promptId": published["promptId"], "state": "delivered"}]


async def test_every_field_of_a_sealed_card_is_masked(link, phone_key, monkeypatch) -> None:
    token = "sk-" + "a1B2" * 8  # made up here, not a credential
    words = f"with {token}"
    _card_with(monkeypatch, title=words, reason=words, destination=words, notes=[words], allow_label=words,
               reject_label=words, subject=words, warning={"key": "x", "tone": "warn", "text": words},
               more_options=[{"option": 2, "label": words}])
    published = await _open(link, _permission(*UPLOAD))
    assert token not in repr(published)
    card = published["card"]
    shown = [card[k] for k in ("title", "reason", "destination", "allowLabel", "rejectLabel", "subject")]
    assert {*shown, *card["notes"], card["warning"]["text"], published["moreOptions"][0]["label"]} == {f"with {MASK}"}


async def test_a_prompt_too_long_with_its_card_goes_without_it(link, phone_key, monkeypatch) -> None:
    _card_with(monkeypatch, subject="指" * 4000, notes=["註" * 200] * 10)
    published = await _open(link, dict(_permission(*UPLOAD), display="標題\n" + "內" * 4000))
    assert "card" not in published and "moreOptions" not in published
    assert published["body"] == "內" * 4000


@pytest.mark.parametrize("fits", [True, False], ids=["with its card", "too long for it"])
async def test_an_answer_is_checked_against_the_copy_that_was_sent(link, phone_key, monkeypatch, fits) -> None:
    asked = _permission(*UPLOAD)
    if not fits:
        _card_with(monkeypatch, subject="指" * 4000, notes=["註" * 200] * 10)
        asked["display"] = "標題\n" + "內" * 4000
    sent = await _open(link, asked)
    assert ("card" in sent) is fits
    # What the phone would have hashed, had it been sent the other copy.
    other = {k: v for k, v in sent.items() if k not in ("card", "moreOptions")} if fits else dict(sent, card=VECTOR_CARD)
    for shown in (other, sent):
        await link._on_mobile_prompt_answer(_answer_v2(phone_key, link, sent["promptId"], "option", ["y"],
                                                       digest=mobile_pairing.prompt_digest(shown)))
    assert _answer_results(link) == [{"promptId": sent["promptId"], "state": "rejected", "reason": "changed"},
                                     {"promptId": sent["promptId"], "state": "delivered"}]


@pytest.mark.parametrize("over", [0, 1], ids=["at the limit", "one byte over"])
async def test_the_card_goes_up_to_the_size_limit(link, phone_key, monkeypatch, over) -> None:
    first = await _open(link, _permission(*UPLOAD))
    size = len(server_link._prompt_inner({k: v for k, v in first.items() if k != "at"}).encode("utf-8"))
    await link._clear_mobile_prompt("p1")
    link.sent.clear()
    monkeypatch.setitem(mobile_e2e.INNER_MAX, "prompt", size - over)
    published = await _open(link, _permission(*UPLOAD))
    assert ("card" in published) is (over == 0)


@pytest.mark.parametrize("info", [QUESTION, MULTI, UNMAPPED], ids=["question", "multi", "unmapped"])
async def test_other_sealed_prompts_have_no_card(link, phone_key, info) -> None:
    published = await _open(link, info)
    assert "card" not in published and "moreOptions" not in published


async def test_a_permission_prompt_carries_the_card(carded, phone_key) -> None:
    link = carded
    published = await _open(link, _permission(*UPLOAD))
    card = published["card"]
    assert set(card) >= {"title", "reason", "destination", "notes", "allowLabel", "rejectLabel", "subject"}
    assert card["subject"] == "\n".join(UPLOAD)
    assert card["destination"] == "https://files.example.com/upload"
    # The desktop's dialog is desktop-only: never on the phone, never in the digest.
    assert "dialog" not in card and "dialog" not in published
    assert [o["id"] for o in published["options"]][0] == "y" and published["options"][-1]["id"] == "n"
    assert all(o["id"] in {x["id"] for x in published["options"]} for o in published.get("moreOptions", []))
    prompt = next(iter(link._mobile_prompts.values()))
    assert mobile_pairing.prompt_digest(published) == mobile_pairing.prompt_digest(prompt.payload)
    assert mobile_pairing.card_digest_suffix(published).startswith("\ncard/v1\n")


async def test_the_card_text_is_masked(carded, phone_key) -> None:
    link = carded
    key = "sk-" + "a1B2" * 8  # made up here, not a credential
    published = await _open(link, _permission(f"curl -H 'X-Key: {key}' https://files.example.com/upload"))
    text = repr(published)
    assert key not in text
    assert MASK in published["card"]["subject"]


@pytest.fixture(params=[True, False], ids=["guard on", "guard off"])
def switch(request, monkeypatch) -> bool:
    from agent_team_backend.channels import secret_values

    monkeypatch.setattr(secret_values, "on", lambda: request.param)
    return request.param


def _hidden_from_a_phone(monkeypatch) -> dict[str, str]:
    """Texts a phone does not get whole while Guard is on, by what hides them: made up here, not credentials."""
    from agent_team_backend.channels import redact

    value = "Ab3x" + "Y7qLm2Zp9Wd4"
    monkeypatch.setattr(redact._filter, "_secrets", {"bot-" + value})
    return {"registered": f"use bot-{value}", "quoted": f'{{"password": "{value}"}}', "header": f"X-Api-Key: {value}",
            "query": f"https://files.example.com/?token={value}", "name": f"DB_PASSWORD={value}", "shape": "use sk-" + value * 2}


@pytest.mark.parametrize("how", ["registered", "quoted", "header", "query", "name", "shape"])
async def test_a_phone_is_masked_by_guards_switch(carded, phone_key, monkeypatch, switch, how) -> None:
    """As a chat: with Guard off a prompt and its card are as written, but for Navide's own bot credentials."""
    text, value = _hidden_from_a_phone(monkeypatch)[how], "Ab3x" + "Y7qLm2Zp9Wd4"
    asked = await _open(carded, dict(QUESTION, prompt=f"{text}\n{text}", options=[text, "Other"]))
    allowed = await _open(carded, _permission(text, text))
    assert "card" in allowed
    if switch or how == "registered":
        assert all(value not in part and part for part in (asked["title"], asked["body"], asked["options"][0]["label"]))
        assert value not in repr(allowed)
    else:
        assert (asked["title"], asked["body"]) == (text, text) and value in allowed["card"]["subject"]


@pytest.mark.parametrize("how", ["registered", "quoted", "header", "query", "name", "shape"])
async def test_a_reply_to_a_phone_is_masked_by_guards_switch(link, phone_key, monkeypatch, switch, how) -> None:
    text, value = _hidden_from_a_phone(monkeypatch)[how], "Ab3x" + "Y7qLm2Zp9Wd4"
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    await link._on_mobile_dispatch(_dispatch(phone_key))
    await link.publish_mobile_reply("p1", "mobile:Pixel", f"done: {text}")
    [reply] = _replies(link)
    if switch or how == "registered":
        assert reply["text"].startswith("done: ") and value not in reply["text"]
    else:
        assert reply["text"] == f"done: {text}"


async def test_a_destination_a_line_break_cut_is_as_before_whatever_guards_switch_says(carded, phone_key, switch) -> None:
    half = "Ab3x" + "Y7qL"  # made up here, not a credential
    published = await _open(carded, _permission(f"curl https://me:{half}", "m2Zp9Wd4@files.example.com/x"))
    assert published["card"]["destination"] == f"https://me:{half}"  # what 0.2.59 sends


async def test_a_sign_in_on_a_button_is_masked_before_it_is_cut(carded, phone_key) -> None:
    row = "Use https://me:" + "Ab3x" + "Y7qLm2Zp9Wd4" * 3 + "@files.example.com/x"  # made up here, not a credential
    asked = await _open(carded, dict(QUESTION, options=[row, "Other"]))
    assert asked["options"][0]["label"] == cut_chars(f"1. Use https://me:{MASK}@files.example.com/x", 40)


async def test_a_sign_in_in_more_options_is_masked_before_it_is_cut(carded, phone_key) -> None:
    row = "Always ftp://me:" + "Ab3x" + "Y7qLm2Zp9Wd4" * 3 + "@files.example.com/x"  # made up here, not a credential
    asked = dict(_permission(*UPLOAD), options=["Yes", row, "No"])
    published = await _open(carded, asked)
    [more] = published["moreOptions"]
    assert more["id"] == "2" and more in published["options"]  # the same words in both places
    assert more["label"] == cut_chars(f"永遠允許：Always ftp://me:{MASK}@files.example.com/x", 40)


async def test_a_button_is_masked_before_it_is_cut(carded, phone_key) -> None:
    value = "Ab3x" + "Y7qLm2Zp9Wd4"  # made up here, not a credential
    asked = await _open(carded, dict(QUESTION, options=["Use this one: token=" + value * 2, "Other"]))
    said = asked["options"][0]["label"]
    assert "Use this one" in said and value[:3] not in said and len(said) <= 40


VALUE = "Ab3x" + "Y7qLm2Zp9Wd4"  # made up here, not a credential
#: What a command commonly gives a key as, and what a phone sees of it.
GIVEN = [("deploy --api-key {} now", "deploy --api-key {} now"), ("deploy --auth-token={} now", "deploy --auth-token={} now"),
         ('deploy --password "{}" now', 'deploy --password "{}" now'), ("使用--token {} 部署", "使用--token {} 部署"),
         ("git clone https://me:{}@git.example.com/x", "git clone https://me:{}@git.example.com/x"),
         ("git clone https://{}@git.example.com/x", "git clone https://{}@git.example.com/x"),
         ("git clone https://me:{0}/{0}@git.example.com/x", "git clone https://me:{}@git.example.com/x"),
         ("tool -k {} run", "tool -k {} run")]


@pytest.mark.parametrize(("said", "seen"), GIVEN)
async def test_a_value_a_command_gives_is_masked_on_a_prompt(carded, phone_key, said: str, seen: str) -> None:
    text, shown = said.format(VALUE), seen.format(MASK)
    asked = await _open(carded, dict(QUESTION, prompt=f"{text}\n{text}", options=[text, "Other"]))
    assert (asked["title"], asked["body"]) == (shown, shown)
    assert VALUE[:3] not in asked["options"][0]["label"]
    allowed = await _open(carded, _permission(text))
    assert allowed["card"]["subject"] == shown and VALUE not in repr(allowed)


@pytest.mark.parametrize(("said", "seen"), GIVEN)
async def test_a_value_a_command_gives_is_masked_in_a_reply(link, phone_key, said: str, seen: str) -> None:
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    await link._on_mobile_dispatch(_dispatch(phone_key))
    await link.publish_mobile_reply("p1", "mobile:Pixel", said.format(VALUE))
    assert _replies(link)[0]["text"] == seen.format(MASK)


async def _reply(link, phone_key, text: str) -> str:
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    await link._on_mobile_dispatch(_dispatch(phone_key))
    await link.publish_mobile_reply("p1", "mobile:Pixel", text)
    return _replies(link)[0]["text"]


@pytest.mark.parametrize("said", [
    "手機上看得到全部的內容，沒有空白。" * 500,
    "see https://files.example.com/" + "a-folder/" * 200 + "?" + "&".join(f"page{n}=next" for n in range(200)),
    "```python\n" + "    result = compute(first_value, second_value)\n" * 300 + "```",
    "a" * 256 + " and more",
])
async def test_an_ordinary_long_reply_is_whole(link, phone_key, said: str) -> None:
    assert await _reply(link, phone_key, said) == said


@pytest.mark.parametrize("written", ["{long}={v}", "{long} = {v}", "{long}: {v}", "{long}:\n{v}", '{long}="{v}"', "x;{v},{long}", "{long},{v}", "{long};Bearer {v}",
                                     "{long} : password : {v}", "{long} : Bearer {v}", "{long};--token {v}", '{long}= "{v}"'])
async def test_a_very_long_run_is_masked_with_what_stands_by_it(link, phone_key, written: str) -> None:
    said = "before " + written.format(long="ab-" * 86, v=VALUE) + " after"
    assert await _reply(link, phone_key, said) == f"before {MASK} after"


def test_no_long_run_is_left_to_be_read(monkeypatch, record_property) -> None:
    """How long the worst took is written down, and decides nothing."""
    import re
    import time

    from agent_team_backend import mobile_words

    worst = {"one run": "ab-" * 21_845, "runs as long as may be": ("ab-" * 85 + "a,") * 255, "names": ("pwd-" * 64 + " ") * 255,
             "names before spaces": ("pwd-" * 64).ljust(65_536),
             "digits": ("1-" * 128 + " ") * 255, "beginnings of a token": ("eyJ-" * 64 + " ") * 255,
             "ends as a name": "token " * 10_922, "colons": "a : " * 16_384, "dashes": "--a-" * 16_384, "addresses": "https://a:b" * 5_957}
    for name, text in worst.items():
        started = time.perf_counter()
        read = mobile_words.hide_long_runs(text)
        mobile_words.mask(read)
        took = time.perf_counter() - started
        record_property(name, f"{took:.3f}")
        print(f"{name}: {took:.3f} s")
        assert max(map(len, re.findall(r"[A-Za-z0-9_.-]+", read)), default=0) <= 256


@pytest.mark.parametrize("over", [1, 6, 12, 18, 24])
@pytest.mark.parametrize("written", ["{0}{1}", "token={0}{1}", '5" {{"password": "{0} {1}"}}'])
async def test_only_the_beginning_of_a_very_long_reply_is_read(link, phone_key, monkeypatch, written: str, over: int) -> None:
    from agent_team_backend import mobile_words, server_link

    read: list[int] = []
    mask = mobile_words.mobile_mask.mask_secrets
    monkeypatch.setattr(mobile_words.mobile_mask, "mask_secrets", lambda text: (read.append(len(text)), mask(text))[1])
    first, second = VALUE[:12], "Kd8v" + "R5tNc6Hj"  # made up here, not a credential
    filler = "ab-" * 21_000 + " "  # masked as one: the cut is within what a reply has room for
    text = filler + "word " * 1_000
    text = text[:server_link.MOBILE_REPLY_MAX - over - 1] + " " + written.format(first, second) + " tail" * 5_000
    said = await _reply(link, phone_key, text)
    assert read and max(read) <= server_link.MOBILE_REPLY_MAX + 1
    assert "word" in said and said.endswith("\u2026") and first[:3] not in said and second[:3] not in said


def test_the_phones_own_rules_go_first() -> None:
    """The flag's rule hides the word "Bearer" itself, and what is after it is then known by nothing."""
    from agent_team_backend import mobile_words

    assert mobile_words.mask(f"call --token Bearer {VALUE}/{VALUE}") == f"call --token {MASK} {MASK}"


@pytest.mark.parametrize("said", ["the access-token is old", "curl -k https://example.com/x", "tool -k short run", "http://localhost:3000/a@b",
                                  "ssh://git@example.com/x", "見http://127.0.0.1:8080，寄給a@example.com"])
def test_what_gives_no_value_stays(said: str) -> None:
    from agent_team_backend import mobile_words

    assert mobile_words.mask(said) == said


@pytest.mark.parametrize("before", ["2024,", "7，", "12345密"])
def test_a_password_that_begins_as_a_port_does_is_masked(before: str) -> None:
    from agent_team_backend import mobile_words

    assert mobile_words.mask(f"clone https://me:{before}{VALUE}@git.example.com/x") == f"clone https://me:{MASK}@git.example.com/x"


@pytest.mark.parametrize("host", ["localhost:5432", "127.0.0.1:8080", "db.example.com:5432"])
@pytest.mark.parametrize("after", [",", "，有問題寄信到"])
def test_a_hosts_port_stays(host: str, after: str) -> None:
    from agent_team_backend import mobile_words

    said = f"open http://{host}{after}me@example.com"
    assert mobile_words.mask(said) == said


@pytest.mark.parametrize("said", ["tool --access-key {}", "tool --private-key {}", "tool --pwd {}", "curl https://me:{};x@example.com/",
                                  '["--token", "{}"]', 'tool --token "two {}"', "curl https://me:\n{}@example.com/", "https://example.com/#key={}",
                                  "https://first.last:2024,{}@example.com/"])
def test_known_limits_these_still_show_the_value(said: str) -> None:
    """Not hidden, as in 0.2.59: here so that a change to it is seen."""
    from agent_team_backend import mobile_words

    assert VALUE in mobile_words.mask(said.format(VALUE))


@pytest.mark.parametrize(("said", "seen"), [("tool --token $TOKEN", "tool --token {}"), ("tool --token abc;./next", "tool --token {}"),
                                            ("tool --token $(cat file)", "tool --token {} file)"), ("the --token flag is new", "the --token {} is new")])
def test_known_limits_these_hide_a_word_that_is_no_key(said: str, seen: str) -> None:
    from agent_team_backend import mobile_words

    assert mobile_words.mask(said) == seen.format(MASK)


async def test_only_the_beginning_of_a_very_long_prompt_is_read(carded, phone_key, monkeypatch) -> None:
    from agent_team_backend import mobile_words

    read: list[int] = []
    mask = mobile_words.mobile_mask.mask_secrets
    monkeypatch.setattr(mobile_words.mobile_mask, "mask_secrets", lambda text: (read.append(len(text)), mask(text))[1])
    asked = await _open(carded, dict(QUESTION, prompt="Go on?\n" + "some words " * 5_000, options=["token-" * 10_000, "Other"]))
    assert read and max(read) <= mobile_words._BODY_READ_MAX + 1
    # A row is cut to less, and less of it is read.
    assert len({n for n in read if n > mobile_words._READ_MAX + 1}) == 1
    assert asked["title"] == "Go on?" and asked["body"].startswith("some words") and asked["body"].endswith("\u2026")


def _long(most: int) -> tuple[str, str]:
    """A text cut right behind a value, and what a phone sees of it: what is before
    the value is masked as one, what is after it is not read."""
    return (("ab-" * most)[:most - 100] + f" deploy --api-key {VALUE} " + "t" * 200,
            f"{MASK} deploy --api-key {MASK}\u2026")


async def test_a_prompt_cut_behind_a_masked_word_still_says_it_goes_on(carded, phone_key, monkeypatch) -> None:
    from agent_team_backend import mobile_words

    (row, seen), (body, _) = _long(mobile_words._READ_MAX), _long(mobile_words._BODY_READ_MAX)
    asked = await _open(carded, dict(QUESTION, prompt="Go on?\n" + body, options=[row, "Other"]))
    assert asked["title"] == "Go on?" and asked["body"] == seen and asked["options"][0]["label"] == f"1. {seen}"
    _card_with(monkeypatch, title=row, subject=body, notes=[row], reason=row)
    card = (await _open(carded, _permission(*UPLOAD)))["card"]
    assert [card["title"], card["subject"], *card["notes"], card["reason"]] == [seen] * 4


async def test_a_reply_cut_behind_a_masked_word_still_says_it_goes_on(link, phone_key) -> None:
    from agent_team_backend import server_link

    text, seen = _long(server_link.MOBILE_REPLY_MAX)
    assert await _reply(link, phone_key, text) == seen


@pytest.mark.parametrize("after", ["words", "spaces"])
@pytest.mark.parametrize("unit", ["ab-", "pwd-"])
async def test_time_the_worst_prompt_takes_under_two_seconds(carded, phone_key, monkeypatch, unit: str, after: str) -> None:
    """Every field as full as it is read, by the clock: on a busy computer this one may fail alone."""
    import time

    from agent_team_backend import mobile_words
    from agent_team_backend.channels import prompt_action

    word = (unit * 256)[:256] + " "
    row, body = ((word * 70)[:most] if after == "words" else word.ljust(most)
                 for most in (mobile_words._READ_MAX, mobile_words._BODY_READ_MAX))
    fields = ("title", "reason", "destination", "allow_label", "reject_label")
    monkeypatch.setattr(prompt_action, "describe", lambda *args, **kwargs: {
        **dict.fromkeys(fields, row), "subject": body, "notes": [row] * 10, "warning": {"tone": "danger", "text": row},
        "more_options": [{"option": 2, "label": row, "permanent": True}] * 10})
    asked = dict(_permission(*UPLOAD), display="Go on?\n" + body[7:], options=["Yes", *[f"Always {row}"] * 8, "No"])
    started, cpu = time.perf_counter(), time.process_time()
    published = await _open(carded, asked)
    took, cpu = time.perf_counter() - started, time.process_time() - cpu
    print(f"{unit} {after}: {took:.3f} s, cpu {cpu:.3f} s")
    assert published["card"]["subject"] and len(published["options"]) > 2
    assert took < 2


async def test_an_addresss_port_stays(carded, phone_key) -> None:
    said = "開http://localhost:3000，有問題寄信到me@example.com"
    asked = await _open(carded, dict(QUESTION, prompt=f"{said}\n{said}"))
    assert (asked["title"], asked["body"]) == (said, said)
    to = "curl http://localhost:3000?to=me@example.com"
    published = await _open(carded, _permission(to))
    assert published["card"]["subject"] == to and to in published["body"]


async def test_an_answer_binds_the_card(carded, phone_key) -> None:
    link = carded
    published = await _open(link, _permission(*UPLOAD))
    without_card = {k: v for k, v in published.items() if k not in ("card", "moreOptions")}
    # A phone that signed the prompt without its card is refused.
    frame = _answer_v2(phone_key, link, published["promptId"], "option", ["y"],
                       digest=mobile_pairing.prompt_digest(without_card))
    await link._on_mobile_prompt_answer(frame)
    assert _answer_results(link)[-1] == {"promptId": published["promptId"], "state": "rejected", "reason": "changed"}
    await link._on_mobile_prompt_answer(_answer_v2(phone_key, link, published["promptId"], "option", ["y"]))
    assert _answer_results(link)[-1] == {"promptId": published["promptId"], "state": "delivered"}


async def test_a_resent_prompt_keeps_its_card_and_digest(carded, phone_key) -> None:
    link = carded
    await _open(link, _permission(*UPLOAD))
    link._mobile_prompts_sent.clear()  # what a new connection does
    await link._sync_mobile_prompts()
    first, again = _published(link)
    assert first == again and mobile_pairing.prompt_digest(first) == mobile_pairing.prompt_digest(again)


async def test_a_prompt_that_cannot_be_allowed_has_no_card(carded, phone_key, monkeypatch) -> None:
    link = carded
    from types import SimpleNamespace

    from agent_team_backend.channels import relay

    monkeypatch.setattr(relay, "screen_approval", lambda *a, **k: SimpleNamespace(action="deny"))
    published = await _open(link, _permission(*UPLOAD))
    assert [o["id"] for o in published["options"]] == ["n"]
    assert "card" not in published
    agent_messaging.set_busy("p1", False, "running", "")


async def test_a_card_sends_at_most_ten_notes(carded, phone_key, monkeypatch) -> None:
    link = carded
    from agent_team_backend.channels import prompt_action

    describe = prompt_action.describe

    def many_notes(*args, **kwargs):
        return dict(describe(*args, **kwargs), notes=[f"note {n}" for n in range(11)])

    monkeypatch.setattr(prompt_action, "describe", many_notes)
    published = await _open(link, _permission(*UPLOAD))
    assert published["card"]["notes"] == [f"note {n}" for n in range(server_link.MOBILE_CARD_NOTES_MAX)]
    prompt = next(iter(link._mobile_prompts.values()))
    assert mobile_pairing.prompt_digest(published) == mobile_pairing.prompt_digest(prompt.payload)
    assert "10:" + "".join(mobile_pairing.enc(f"note {n}") for n in range(10)) in \
        mobile_pairing.card_digest_suffix(published)


async def test_a_warning_of_an_unknown_tone_is_not_sent(carded, phone_key, monkeypatch) -> None:
    from agent_team_backend.channels import prompt_action

    describe = prompt_action.describe

    def toned(tone, text):
        def fake(*args, **kwargs):
            return dict(describe(*args, **kwargs), warning={"key": "x", "tone": tone, "text": text})
        return fake

    monkeypatch.setattr(prompt_action, "describe", toned("loud", "Careful"))
    assert "warning" not in (await _open(carded, _permission(*UPLOAD)))["card"]
    monkeypatch.setattr(prompt_action, "describe", toned("danger", ""))
    assert "warning" not in (await _open(carded, dict(_permission(*UPLOAD), prompt="x")))["card"]
    monkeypatch.setattr(prompt_action, "describe", toned("warn", "Careful"))
    card = (await _open(carded, dict(_permission(*UPLOAD), prompt="y")))["card"]
    assert card["warning"] == {"tone": "warn", "text": "Careful"}


# ── keys known only by their shape ───────────────────────────────────────
# Each made up at run time from a prefix and a tail; none is a credential.
_TAIL = "a1B2c3D4" * 3
_PREFIXES = ["sk-" + "ant-", "sk-", "gh" + "p_", "gh" + "o_", "gh" + "u_", "gh" + "s_", "gh" + "r_",
             "github" + "_pat_", "xo" + "xb-", "xo" + "xp-", "xo" + "xa-", "xo" + "xr-", "xo" + "xs-",
             "gl" + "pat-", "nv" + "m_"]
SHAPED = [p + _TAIL for p in _PREFIXES] + ["AK" + "IA" + "ABCDEFGH23456789", "AI" + "za" + ("x1Y2" * 9)[:35]]


def _raw(token: str) -> str:
    """What must never reach a phone: the key's first characters past its prefix."""
    return token[:-len(_TAIL) + 6] if token.endswith(_TAIL) else token[:10]


def _card_with(monkeypatch, **fields) -> None:
    from agent_team_backend.channels import prompt_action

    describe = prompt_action.describe
    monkeypatch.setattr(prompt_action, "describe", lambda *a, **k: dict(describe(*a, **k), **fields))


@pytest.mark.parametrize("token", SHAPED)
async def test_a_shaped_key_is_masked_in_the_cards_title_subject_and_notes(carded, phone_key, monkeypatch,
                                                                          token) -> None:
    _card_with(monkeypatch, title=f"Upload with {token}?", subject=f"curl -H 'X: {token}' https://x.test",
               notes=[f"uses {token}"], reason=f"because {token}")
    published = await _open(carded, _permission(*UPLOAD))
    assert _raw(token) not in repr(published)
    card = published["card"]
    assert all(MASK in card[k] for k in ("title", "subject", "reason")) and MASK in card["notes"][0]


@pytest.mark.parametrize(("field", "limit"), [("title", 200), ("subject", 4000)])
async def test_a_key_across_the_cut_is_masked_before_the_cut(carded, phone_key, monkeypatch, field, limit) -> None:
    for n, token in enumerate(SHAPED):
        # The key starts a few characters before the limit and text follows
        # it, so the field is cut: cut first, its prefix and a piece of its
        # tail would go out.
        _card_with(monkeypatch, **{field: ("word " * limit)[:limit - 8] + " " + token + " " + "z" * 20})
        published = await _open(carded, dict(_permission(*UPLOAD), prompt=f"p{n}"))
        sent = published["card"][field]
        assert len(sent) <= limit and token[:4] not in sent, (token[:6], sent[-12:])
        assert sent.endswith("…") and f" {MASK}" in sent


async def test_the_digest_is_of_the_masked_card(carded, phone_key, monkeypatch) -> None:
    token = SHAPED[0]
    _card_with(monkeypatch, title=f"Upload with {token}?")
    published = await _open(carded, _permission(*UPLOAD))
    assert published["card"]["title"] == f"Upload with {MASK}?"
    prompt = next(iter(carded._mobile_prompts.values()))
    assert mobile_pairing.prompt_digest(published) == mobile_pairing.prompt_digest(prompt.payload)
    suffix = mobile_pairing.card_digest_suffix(prompt.payload)
    assert mobile_pairing.enc(f"Upload with {MASK}?") in suffix and _raw(token) not in suffix
