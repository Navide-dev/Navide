"""Permission card B on the phone, computer side: the ``card`` and
``moreOptions`` of a prompt frame, the confirm card's wording, and the digest
suffixes of protocol.md ("card/v1", "confirm-wording/v1"). The vectors are the
ones the Android tests (PermissionCardTest) check, byte for byte.

Secrets here are made up at run time; nothing is a credential.
"""

from __future__ import annotations

import pytest

from agent_team_backend import agent_messaging, mobile_pairing
from agent_team_backend.mobile_mask import MASK

from .test_mobile_relay import (  # noqa: F401 - link, phone_key and _clean are fixtures
    QUESTION, _answer_results, _answer_v2, _clean, _open, _published, link, phone_key,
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


async def test_without_the_relays_flag_a_prompt_is_as_before(link, phone_key) -> None:
    published = await _open(link, _permission(*UPLOAD))
    assert "card" not in published and "moreOptions" not in published
    flags = "".join("1" if published[k] else "0" for k in ("multiSelect", "allowText", "allowKeys"))
    options = "\n".join(f"{o['id']}\t{o['label']}" for o in published["options"])
    assert mobile_pairing.prompt_digest(published) == mobile_pairing.sha256hex(
        f"{published['title']}\n{published['body']}\n{options}\n{flags}")


async def test_a_carded_prompt_is_built_again_for_a_relay_without_the_flag(carded, phone_key) -> None:
    first = await _open(carded, _permission(*UPLOAD))
    assert "card" in first
    carded._prompt_card = False  # the next connection's relay is older
    carded._mobile_prompts_sent.clear()
    await carded._sync_mobile_prompts()
    again = _published(carded)[-1]
    assert "card" not in again and again["promptId"] != first["promptId"]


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


async def test_an_answer_binds_the_card(carded, phone_key) -> None:
    link = carded
    published = await _open(link, _permission(*UPLOAD))
    without_card = {k: v for k, v in published.items() if k not in ("card", "moreOptions")}
    # A phone that signed the prompt without its card is refused.
    frame = _answer_v2(phone_key, link, published["promptId"], "option", ["y"],
                       digest=mobile_pairing.prompt_digest(without_card))
    await link._on_mobile_prompt_answer(dict(frame, promptDigest=mobile_pairing.prompt_digest(without_card)))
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
    from agent_team_backend import server_link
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
        _card_with(monkeypatch, **{field: "x" * (limit - 8) + " " + token + " " + "z" * 20})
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
