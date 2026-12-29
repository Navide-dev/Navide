"""The phones' end-to-end encryption wired into the server link: the hello
flag and key publication, a phone's key registration and pin, sealed prompts
and replies, opened dispatches and answers, and nothing sent or taken unsealed:
not for a phone that never registered, nor on a server that cannot carry it
(plan 0-2-59_56ea32).

Every key is generated per test; nothing here is a real credential.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from agent_team_backend import (
    agent_messaging,
    app,
    mobile_e2e,
    mobile_e2e_state,
    mobile_mask,
    mobile_pairing,
    server_link,
    share_links,
)

from .test_mobile_relay import (  # noqa: F401 - fixtures
    DEVICE,
    PHONE,
    QUESTION,
    _answer_results,
    _awaiting,
    _clean,
    _plain_answer,
    _plain_answer_v2,
    _plain_dispatch,
    _results,
    link,
)
from .test_mobile_relay import _published_frames as _published
from .test_mobile_relay import _reply_frames as _replies


@pytest.fixture(autouse=True)
def _answered():
    mobile_e2e_state._reset_for_test()
    yield
    mobile_e2e_state._reset_for_test()


@pytest.fixture
def phone_key() -> Ed25519PrivateKey:
    """The signing key of a paired phone that has not registered an end-to-end key."""
    key = Ed25519PrivateKey.generate()
    mobile_pairing.add_trusted(PHONE, "Pixel", mobile_pairing.b64url(key.public_key().public_bytes_raw()))
    return key


class Phone:
    """A phone with an E2E key, registering it the way the relay forwards it."""

    def __init__(self, sign_key: Ed25519PrivateKey, phone_id: str = PHONE) -> None:
        self.sign_key = sign_key
        self.phone_id = phone_id
        self.enc = X25519PrivateKey.generate()
        self.enc_raw = self.enc.private_bytes_raw()
        self.enc_pub = mobile_e2e.x25519_public(self.enc_raw)

    def registration(self, at: int = 1_766_300_000_000, enc_key: str | None = None) -> dict[str, Any]:
        enc = enc_key or mobile_e2e.b64url(self.enc_pub)
        message = mobile_e2e.phone_enc_key_message(DEVICE, self.phone_id, enc, at)
        return {"phoneId": self.phone_id, "e2e": 1, "encKey": enc, "encKeyAt": at,
                "encKeySig": mobile_e2e.b64url(self.sign_key.sign(message))}

    def open(self, kind: str, frame: dict[str, Any], e2e: dict[str, Any]) -> mobile_e2e.Opened:
        id_field = {"prompt": "promptId", "reply": "replyId"}[kind]
        extra = frame["kind"] if kind == "prompt" else frame["inReplyTo"]
        header = mobile_e2e.Header(kind, DEVICE, self.phone_id, frame[id_field], frame["workspace"],
                                   frame["paneName"], frame["at"], extra)
        desktop = mobile_e2e.strict_b64url(mobile_pairing.b64url(mobile_pairing.desktop_key_raw()))
        return mobile_e2e.open_sealed(header, e2e, {mobile_e2e.kid(self.enc_pub): self.enc_raw}, desktop)

    def seal(self, kind: str, header: mobile_e2e.Header, inner: dict[str, Any]) -> mobile_e2e.Sealed:
        desktop_key = mobile_e2e.strict_b64url(mobile_e2e_state.desktop_publication(DEVICE)["encKey"])
        return mobile_e2e.seal(header, json.dumps(inner), desktop_key, self.sign_key.sign)


@pytest.fixture(autouse=True)
def _e2e_server(request):
    """A server whose auth.hello reply said mobileE2e: 1, unless a test
    takes it away."""
    if "link" in request.fixturenames:
        request.getfixturevalue("link")._server_mobile_e2e = True


@pytest.fixture
def phone(link, phone_key) -> Phone:
    return Phone(phone_key)


async def _register(link, phone: Phone) -> None:
    await link._on_mobile_phone_enc_key(phone.registration())


def _sealed_dispatch(phone: Phone, msg_key: str = "m-1", text: str = "run the tests",
                     sent_at: int | None = None) -> dict[str, Any]:
    sent_at = int(time.time() * 1000) if sent_at is None else sent_at
    frame = {"msgKey": msg_key, "phoneId": PHONE, "deviceId": DEVICE, "workspace": "alpha",
             "paneName": "worker", "mode": "queue", "sentAt": sent_at}
    header = mobile_e2e.Header("dispatch", DEVICE, PHONE, msg_key, "alpha", "worker", sent_at, "queue")
    sealed = phone.seal("dispatch", header, {"text": text})
    return dict(frame, e2e=sealed.e2e, sig=sealed.sig)


# ---- hello and the computer's key ------------------------------------------------


async def test_the_hello_says_the_computer_does_e2e(link, monkeypatch) -> None:
    seen: dict[str, Any] = {}

    async def fake_request(msg_type, payload):
        seen[msg_type] = payload
        return {"ok": True}

    monkeypatch.setattr(link, "_request", fake_request)
    await link._hello(server_link.ServerLinkConfig(url="ws://x", token="t"))
    assert seen["auth.hello"]["mobileE2e"] == 1


async def test_the_computers_key_is_published_signed(link) -> None:
    await link._publish_desktop_enc_key()
    [(verb, payload)] = link.sent
    assert verb == "mobile.desktop.encKey.publish"
    desktop = mobile_e2e.strict_b64url(mobile_pairing.b64url(mobile_pairing.desktop_key_raw()))
    assert mobile_e2e.check_desktop_enc_key(DEVICE, desktop, payload, None) == "ok"
    assert link._mobile_e2e_server is True


async def test_publishing_again_keeps_the_same_time(link) -> None:
    first = mobile_e2e_state.desktop_publication(DEVICE)
    again = mobile_e2e_state.desktop_publication(DEVICE)
    assert (first["encKey"], first["encKeyAt"]) == (again["encKey"], again["encKeyAt"])


async def test_an_old_server_without_the_verb_is_noted_quietly(link, caplog) -> None:
    link.replies["mobile.desktop.encKey.publish"] = {
        "ok": False, "error": {"code": "UNKNOWN_TYPE", "message": "no such type"}}
    await link._publish_desktop_enc_key()
    await link._publish_desktop_enc_key()
    assert link._mobile_e2e_server is False
    assert not [r for r in caplog.records if r.levelname in ("WARNING", "ERROR")]
    # Nothing is retried on its own: only the two calls made above went out.
    assert [v for v, _ in link.sent].count("mobile.desktop.encKey.publish") == 2


# ---- a phone's key -----------------------------------------------------------------


async def test_a_phone_key_is_pinned_once_it_checks_out(link, phone) -> None:
    await _register(link, phone)
    entry = mobile_pairing.trusted_phone(PHONE)
    assert entry["e2ePinned"] is True and entry["encKey"] == mobile_e2e.b64url(phone.enc_pub)


async def test_a_pinned_key_is_kept_when_a_registration_is_stripped_or_forged(link, phone) -> None:
    await _register(link, phone)
    other = Phone(Ed25519PrivateKey.generate())
    await link._on_mobile_phone_enc_key({"phoneId": PHONE})  # e2e fields stripped
    await link._on_mobile_phone_enc_key(other.registration(at=1_766_300_000_001))  # not the phone's key
    entry = mobile_pairing.trusted_phone(PHONE)
    assert entry["e2ePinned"] is True and entry["encKey"] == mobile_e2e.b64url(phone.enc_pub)


async def test_a_listed_phone_key_is_recorded(link, phone) -> None:
    link.replies["mobile.devices.list"] = {"ok": True, "payload": {"devices": [phone.registration()]}}
    await link.list_mobile_devices()
    assert mobile_pairing.trusted_phone(PHONE)["e2ePinned"] is True


# ---- prompts ---------------------------------------------------------------------


async def _open_prompt(link) -> dict[str, Any]:
    _awaiting()
    link._mobile_seams.info["p1"] = QUESTION
    await link._sync_mobile_prompts()
    return _published(link)[-1]


async def test_without_a_registered_phone_no_prompt_is_sent(link, phone_key) -> None:
    await _sync_withheld(link)


async def test_a_registered_phone_gets_its_own_sealed_copy(link, phone) -> None:
    await _register(link, phone)
    published = await _open_prompt(link)
    assert set(published) == {"promptId", "workspace", "paneName", "kind", "at", "e2e"}
    opened = phone.open("prompt", published, published["e2e"][PHONE])
    assert opened.reason == "ok" and opened.inner["title"] == "Which test suite?"


async def test_an_old_phone_beside_a_registered_one_gets_nothing(link, phone) -> None:
    await _register(link, phone)
    old = Ed25519PrivateKey.generate().public_key().public_bytes_raw()
    mobile_pairing.add_trusted("ph-old", "Old", mobile_pairing.b64url(old))
    published = await _open_prompt(link)
    assert set(published) == {"promptId", "workspace", "paneName", "kind", "at", "e2e"}
    assert set(published["e2e"]) == {PHONE}


async def test_a_prompt_that_never_went_out_does_once_the_phone_registers(link, phone) -> None:
    await _sync_withheld(link)
    link._roster_dirty.clear()
    await _register(link, phone)
    assert link._roster_dirty.is_set()  # the next pass does not wait for the sweep
    await link._sync_mobile_prompts()
    await link._sync_mobile_prompts()
    [published] = _published(link)
    assert phone.open("prompt", published, published["e2e"][PHONE]).inner["title"] == "Which test suite?"


async def test_a_prompt_already_sent_is_sealed_again_for_a_phone_that_registers_later(link, phone) -> None:
    await _register(link, phone)
    first = await _open_prompt(link)
    other = Phone(Ed25519PrivateKey.generate(), "ph-2")
    mobile_pairing.add_trusted("ph-2", "Tab", mobile_pairing.b64url(other.sign_key.public_key().public_bytes_raw()))
    await link._on_mobile_phone_enc_key(other.registration())
    again = _published(link)[-1]
    assert again["promptId"] == first["promptId"] and set(again["e2e"]) == {PHONE, "ph-2"}


async def test_a_key_that_came_before_the_phone_was_saved_is_read_again(link) -> None:
    sign_key = Ed25519PrivateKey.generate()
    paired = Phone(sign_key, "ph-9")
    link._mobile_settings_running = True  # its loop has its own tests
    offer = mobile_pairing.create_offer()
    public = mobile_pairing.b64url(sign_key.public_key().public_bytes_raw())
    await link._on_mobile_pair_request({
        "requestId": "req-1", "codeHash": offer.code_hash, "phoneKey": public, "phoneNonce": "nonce",
        "deviceName": "Pixel", "phoneId": "ph-9", "expiresAt": int(time.time() * 1000) + 60_000,
        "proof": mobile_pairing.code_proof(offer.code, public, "nonce"),
    })
    await link._on_mobile_phone_enc_key(paired.registration())  # not a trusted phone yet: not taken
    link.replies["mobile.pair.approve"] = {"ok": True, "payload": {"phoneId": "ph-9"}}
    link.replies["mobile.devices.list"] = {"ok": True, "payload": {"devices": [paired.registration()]}}
    assert (await link.approve_mobile_pair("req-1"))["ok"] is True
    await _until(lambda: mobile_e2e_state.is_pinned(mobile_pairing.trusted_phone("ph-9")))
    await link.stop()


def _lists(link) -> int:
    return len([1 for t, _ in link.sent if t == "mobile.devices.list"])


async def _until(predicate) -> None:
    async with asyncio.timeout(5):
        while not predicate():
            await asyncio.sleep(0.005)


async def test_a_missing_key_is_asked_for_again_until_it_comes(link, phone, monkeypatch) -> None:
    assert server_link.MOBILE_KEY_RETRY_S == (10.0, 30.0, 300.0)
    monkeypatch.setattr(server_link, "MOBILE_KEY_RETRY_S", (0.01, 0.01, 0.01))
    task = asyncio.create_task(link._fetch_missing_phone_keys())
    await _until(lambda: _lists(link) >= 5)  # past the last wait, which repeats
    link.replies["mobile.devices.list"] = {"ok": True, "payload": {"devices": [phone.registration()]}}
    await asyncio.wait_for(task, 5)
    assert mobile_e2e_state.is_pinned(mobile_pairing.trusted_phone(PHONE))
    assert link._phone_keys_fetching is False


async def test_a_new_connection_asks_for_a_missing_key_at_once(link, phone) -> None:
    task = asyncio.create_task(link._fetch_missing_phone_keys())
    await _until(lambda: _lists(link) == 1)  # now waiting 10 seconds
    link.replies["mobile.devices.list"] = {"ok": True, "payload": {"devices": [phone.registration()]}}
    await link._fetch_missing_phone_keys()
    await _until(lambda: _lists(link) == 2)
    await _until(lambda: mobile_e2e_state.is_pinned(mobile_pairing.trusted_phone(PHONE)))
    task.cancel()


async def test_no_key_is_asked_for_when_none_is_missing_or_the_server_has_none(link, phone) -> None:
    link._server_mobile_e2e = False
    await link._fetch_missing_phone_keys()
    link._server_mobile_e2e = True
    await _register(link, phone)
    await link._fetch_missing_phone_keys()
    assert _lists(link) == 0


# ---- replies -----------------------------------------------------------------------


async def test_a_reply_to_a_registered_phone_is_sealed(link, phone) -> None:
    await _register(link, phone)
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    await link._on_mobile_dispatch(_sealed_dispatch(phone))
    await link.publish_mobile_reply("p1", "mobile:Pixel", "All tests pass.")
    [reply] = _replies(link)
    assert "text" not in reply
    opened = phone.open("reply", reply, reply["e2e"])
    assert opened.reason == "ok" and opened.inner == {"text": "All tests pass."}


SECRET = "Ab3x" + "Y7qLm2Zp9Wd4"  # made up here, not a credential
SHARED = f"{share_links.SHARE_BASE}/s/{'L' * 22}#k={'q' * 43}"
SAID = f"deploy --token {SECRET} then {SHARED}"


@pytest.fixture(params=[True, False], ids=["guard on", "guard off"])
def switch(request, monkeypatch) -> bool:
    from agent_team_backend.channels import secret_values

    monkeypatch.setattr(secret_values, "on", lambda: request.param)
    return request.param


def _hidden(text: str) -> bool:
    return SECRET not in text and "q" * 8 not in text and "L" * 22 not in text


async def test_a_reply_is_masked_by_guards_switch(link, phone, switch) -> None:
    await _register(link, phone)
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    await link._on_mobile_dispatch(_sealed_dispatch(phone))
    await link.publish_mobile_reply("p1", "mobile:Pixel", SAID)
    [reply] = _replies(link)
    text = phone.open("reply", reply, reply["e2e"]).inner["text"]
    assert _hidden(text) if switch else text == SAID


async def test_a_long_reply_is_cut_and_says_it_goes_on_while_guard_is_off(link, phone, monkeypatch) -> None:
    from agent_team_backend.channels import secret_values

    monkeypatch.setattr(secret_values, "on", lambda: False)
    await _register(link, phone)
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    await link._on_mobile_dispatch(_sealed_dispatch(phone))
    said = f"{SAID} " + "a" * server_link.MOBILE_REPLY_MAX
    await link.publish_mobile_reply("p1", "mobile:Pixel", said)
    [reply] = _replies(link)
    assert phone.open("reply", reply, reply["e2e"]).inner["text"] == mobile_mask.cut_utf8(said, server_link.MOBILE_REPLY_MAX)


async def test_a_prompt_and_its_card_are_masked_by_guards_switch(link, phone, switch) -> None:
    from .test_mobile_prompt_card import _permission

    await _register(link, phone)
    _awaiting()
    link._mobile_seams.info["p1"] = _permission(SAID)
    await link._sync_mobile_prompts()
    published = _published(link)[-1]
    inner = phone.open("prompt", published, published["e2e"][PHONE]).inner
    if switch:
        assert "card" in inner and _hidden(repr(inner))
    else:
        assert SAID in inner["body"] and inner["card"]["subject"] == SAID


async def test_a_reply_to_a_phone_without_a_key_is_not_sent(link, phone) -> None:
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    await link._on_mobile_dispatch(_sealed_dispatch(phone))  # sealed, from a phone that registered nothing
    reply = await link.publish_mobile_reply("p1", "mobile:Pixel", "All tests pass.")
    assert reply["error"]["code"] == "MOBILE_E2E_UNAVAILABLE" and _replies(link) == []


# ---- a reply that cannot be sealed --------------------------------------------------


async def _turn_ends(link, text: str, to: str = "mobile:Pixel") -> None:
    link._on_turn_end("p1", f"---MSG-START--- to: {to}\n{text}\n---MSG-END---")
    await asyncio.gather(*list(link._tasks))


async def _wrote(link, phone, msg_key: str = "m-1") -> None:
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    await link._on_mobile_dispatch(_sealed_dispatch(phone, msg_key=msg_key))


@pytest.mark.parametrize("why", ["server", "no-key", "seal"])
async def test_a_reply_that_cannot_be_sealed_is_not_sent_and_nothing_is_written_into_the_pane(
    link, phone, monkeypatch, why,
) -> None:
    """Text written into a pane costs its CLI a turn, which the user did not ask for."""
    if why != "no-key":
        await _register(link, phone)
    for msg_key in ("m-1", "m-2"):  # each message of the phone's
        await _wrote(link, phone, msg_key)
    link._server_mobile_e2e = why != "server"
    if why == "seal":
        def broken(*_args: Any) -> None:
            raise ValueError("no")

        monkeypatch.setattr(mobile_e2e, "seal", broken)
    events: list[dict[str, Any]] = []

    async def broadcast(event, **_kwargs):
        events.append(event)

    monkeypatch.setattr(app, "broadcast", broadcast)
    await _turn_ends(link, "All tests pass.")
    await _turn_ends(link, "Still all of them.")

    assert [e["type"] for e in events if e["type"].startswith("agent_msg.")] == []
    assert _replies(link) == [] and "tests pass" not in json.dumps(link.sent)


async def test_a_turns_reply_goes_out_sealed(link, phone) -> None:
    await _register(link, phone)
    await _wrote(link, phone)
    await _turn_ends(link, "All tests pass.")
    [reply] = _replies(link)
    assert "text" not in reply and "tests pass" not in json.dumps(link.sent)
    assert phone.open("reply", reply, reply["e2e"]).inner == {"text": "All tests pass."}


# ---- dispatches ------------------------------------------------------------------


async def test_a_sealed_dispatch_is_opened_and_delivered(link, phone) -> None:
    await _register(link, phone)
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    await link._on_mobile_dispatch(_sealed_dispatch(phone))
    assert link._mobile_seams.delivered == [("p1", "run the tests", "mobile:Pixel", "mobile:m-1")]
    assert _results(link)[-1] == {"msgKey": "m-1", "state": "delivered"}


async def test_a_resend_with_the_same_msg_key_runs_once(link, phone) -> None:
    await _register(link, phone)
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    now = int(time.time() * 1000)
    for i in range(3):
        await link._on_mobile_dispatch(_sealed_dispatch(phone, sent_at=now - 3000 + i * 1000))
    assert len(link._mobile_seams.delivered) == 1
    assert [r.get("reason") for r in _results(link) if r["state"] == "rejected"] == ["replay", "replay"]


async def test_a_pinned_phones_plaintext_dispatch_is_a_downgrade(link, phone, phone_key) -> None:
    await _register(link, phone)
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    await link._on_mobile_dispatch(_plain_dispatch(phone_key))
    assert link._mobile_seams.delivered == []
    assert _results(link) == [{"msgKey": "m-1", "state": "rejected", "reason": "plaintext_downgrade"}]


async def test_a_sealed_dispatch_to_an_unknown_key_is_dropped_silently(link, phone) -> None:
    await _register(link, phone)
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    frame = _sealed_dispatch(phone)
    frame["e2e"] = dict(frame["e2e"], kid="AAAAAAAAAAA")
    await link._on_mobile_dispatch(frame)
    assert _results(link) == [] and link._mobile_seams.delivered == []


async def test_a_sealed_frame_failing_its_signature_is_dropped_silently(link, phone) -> None:
    await _register(link, phone)
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    frame = _sealed_dispatch(phone)
    frame["sig"] = mobile_e2e.b64url(bytes(64))
    await link._on_mobile_dispatch(frame)
    assert _results(link) == [] and link._mobile_seams.delivered == []
    published = await _open_prompt(link)
    answer = _sealed_answer(phone, published, {"choice": "option", "optionIds": ["2"],
                                               "promptDigest": _digest(link, published["promptId"])})
    answer["sig"] = mobile_e2e.b64url(bytes(64))
    await link._on_mobile_prompt_answer(answer)
    assert _answer_results(link) == [] and link._mobile_seams.answered == []


async def test_a_plaintext_dispatch_is_refused_without_a_key_too(link, phone_key) -> None:
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    await link._on_mobile_dispatch(_plain_dispatch(phone_key))
    assert _results(link) == [{"msgKey": "m-1", "state": "rejected", "reason": "e2e_required"}]
    assert link._mobile_seams.delivered == []


async def test_a_plaintext_answer_is_refused_in_both_formats(link, phone, phone_key) -> None:
    await _sync_withheld(link)
    prompt_id = next(iter(link._mobile_prompts.values())).prompt_id
    for frame in (_plain_answer(phone_key, prompt_id, "1"), _plain_answer_v2(phone_key, link, prompt_id, "1")):
        await link._on_mobile_prompt_answer(frame)
    await _register(link, phone)
    for frame in (_plain_answer(phone_key, prompt_id, "1"), _plain_answer_v2(phone_key, link, prompt_id, "1")):
        await link._on_mobile_prompt_answer(frame)
    assert [r["reason"] for r in _answer_results(link)] == ["e2e_required"] * 2 + ["plaintext_downgrade"] * 2
    assert link._mobile_seams.answered == []


# ---- answers ---------------------------------------------------------------------


def _sealed_answer(phone: Phone, published: dict[str, Any], inner: dict[str, Any],
                   sent_at: int | None = None) -> dict[str, Any]:
    sent_at = int(time.time() * 1000) if sent_at is None else sent_at
    header = mobile_e2e.Header("answer", DEVICE, PHONE, published["promptId"], published["workspace"],
                               published["paneName"], sent_at, "")
    sealed = phone.seal("answer", header, inner)
    return {"promptId": published["promptId"], "phoneId": PHONE, "deviceId": DEVICE, "sentAt": sent_at,
            "e2e": sealed.e2e, "sig": sealed.sig}


def _digest(link, prompt_id: str) -> str:
    prompt = next(p for p in link._mobile_prompts.values() if p.prompt_id == prompt_id)
    return mobile_pairing.prompt_digest(prompt.payload)


async def test_a_sealed_answer_presses_the_option(link, phone) -> None:
    await _register(link, phone)
    published = await _open_prompt(link)
    digest = _digest(link, published["promptId"])
    await link._on_mobile_prompt_answer(
        _sealed_answer(phone, published, {"choice": "option", "optionIds": ["2"], "promptDigest": digest}))
    assert _answer_results(link) == [{"promptId": published["promptId"], "state": "delivered"}]
    assert link._mobile_seams.answered[0][1] == {"kind": "question", "option": 2}


async def test_only_the_first_valid_answer_is_taken(link, phone) -> None:
    await _register(link, phone)
    published = await _open_prompt(link)
    digest = _digest(link, published["promptId"])
    link._mobile_seams.answer_result = {"ok": False, "error_code": "other"}
    first = _sealed_answer(phone, published, {"choice": "option", "optionIds": ["1"], "promptDigest": digest})
    second = _sealed_answer(phone, published, {"choice": "option", "optionIds": ["2"], "promptDigest": digest})
    await link._on_mobile_prompt_answer(first)
    await link._on_mobile_prompt_answer(second)
    assert [r["state"] for r in _answer_results(link)] == ["rejected", "gone"]
    assert len(link._mobile_seams.answered) == 1


async def test_a_sealed_answer_over_another_prompt_is_changed(link, phone) -> None:
    await _register(link, phone)
    published = await _open_prompt(link)
    await link._on_mobile_prompt_answer(
        _sealed_answer(phone, published, {"choice": "option", "optionIds": ["2"], "promptDigest": "0" * 64}))
    assert _answer_results(link) == [{"promptId": published["promptId"], "state": "rejected", "reason": "changed"}]
    # A refused answer does not use the prompt up.
    digest = _digest(link, published["promptId"])
    await link._on_mobile_prompt_answer(
        _sealed_answer(phone, published, {"choice": "option", "optionIds": ["2"], "promptDigest": digest}))
    assert _answer_results(link)[-1]["state"] == "delivered"


async def test_a_sealed_answer_carrying_plaintext_fields_is_a_downgrade(link, phone) -> None:
    await _register(link, phone)
    published = await _open_prompt(link)
    frame = _sealed_answer(phone, published, {"choice": "option", "optionIds": ["2"], "promptDigest": "x"})
    frame["promptDigest"] = "x"
    await link._on_mobile_prompt_answer(frame)
    assert _answer_results(link)[-1]["reason"] == "plaintext_downgrade"



async def test_removing_a_phone_publishes_open_prompts_without_it(link, phone) -> None:
    await _register(link, phone)
    other = Phone(Ed25519PrivateKey.generate(), "ph-2")
    mobile_pairing.add_trusted("ph-2", "Tab", mobile_pairing.b64url(other.sign_key.public_key().public_bytes_raw()))
    await link._on_mobile_phone_enc_key(other.registration())
    published = await _open_prompt(link)
    assert set(published["e2e"]) == {PHONE, "ph-2"}
    await link._forget_mobile_phone("ph-2")
    assert set(_published(link)[-1]["e2e"]) == {PHONE}


async def test_every_content_field_of_a_prompt_is_sealed(link, phone) -> None:
    await _register(link, phone)
    await _open_prompt(link)
    prompt = next(iter(link._mobile_prompts.values()))
    prompt.payload["card"] = {"title": "Delete the branch?", "destructive": True}
    prompt.payload["moreOptions"] = [{"id": "9", "label": "Always"}]
    await link._republish_mobile_prompts()
    published = _published(link)[-1]
    assert set(published) == {"promptId", "workspace", "paneName", "kind", "at", "e2e"}
    inner = phone.open("prompt", published, published["e2e"][PHONE]).inner
    assert inner["card"]["title"] == "Delete the branch?" and inner["moreOptions"][0]["label"] == "Always"


# ---- the server's mobileE2e flag -------------------------------------------------


async def test_the_flag_comes_from_the_hello_reply(link, monkeypatch) -> None:
    from agent_team_backend import device_identity

    monkeypatch.setattr(device_identity, "claim_node_id", lambda *a, **k: None)

    async def adopt(config, member):
        return None

    monkeypatch.setattr(link, "_adopt_member", adopt)
    config = server_link.ServerLinkConfig(url="ws://x", token="t")
    for payload, want in (({"memberId": "m"}, False), ({"memberId": "m", "mobileE2e": 1}, True),
                          ({"memberId": "m", "mobileE2e": True}, False)):
        await link._finish_authenticate(config, {"ok": True, "payload": payload})
        assert link._server_mobile_e2e is want, payload


async def test_without_the_flag_no_prompt_is_sent(link, phone_key) -> None:
    link._server_mobile_e2e = False
    await _sync_withheld(link)
    assert "mobile.desktop.encKey.publish" not in [v for v, _ in link.sent]


async def test_a_pinned_phone_gets_nothing_once_the_flag_is_gone(link, phone) -> None:
    await _register(link, phone)
    link._server_mobile_e2e = False
    _awaiting()
    link._mobile_seams.info["p1"] = QUESTION
    await link._sync_mobile_prompts()
    assert "mobile.prompt.publish" not in [v for v, _ in link.sent]


async def test_beside_a_phone_never_encrypted_no_prompt_is_sent_without_the_flag(link, phone) -> None:
    await _register(link, phone)
    other = Ed25519PrivateKey.generate()
    mobile_pairing.add_trusted("ph-2", "Tab", mobile_pairing.b64url(other.public_key().public_bytes_raw()))
    link._server_mobile_e2e = False
    await _sync_withheld(link)


async def test_a_reply_to_a_pinned_phone_is_refused_once_the_flag_is_gone(link, phone) -> None:
    await _register(link, phone)
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    await link._on_mobile_dispatch(_sealed_dispatch(phone))
    link._server_mobile_e2e = False
    reply = await link.publish_mobile_reply("p1", "mobile:Pixel", "All tests pass.")
    assert reply["error"]["code"] == "MOBILE_E2E_UNAVAILABLE"
    assert _replies(link) == []


# ---- the clock and replay list of the sealed path ----------------------------------


def test_check_fresh_clock_and_its_own_replay_list(monkeypatch) -> None:
    now = 1_800_000_000_000
    monkeypatch.setattr(mobile_pairing.time, "time", lambda: now / 1000)
    minute = 60_000
    assert mobile_pairing.check_fresh(now + 11 * minute, "k-11") == "bad_signature"
    assert mobile_pairing.check_fresh(now + 6 * minute, "k-6") == "stale"
    assert mobile_pairing.check_fresh(now + 4 * minute, "k-4") == ""
    assert mobile_pairing.check_fresh(now + 4 * minute, "k-4") == "replay"
    # Kept from max(now, at): still there 13 minutes later (at + 10 minutes not yet passed).
    monkeypatch.setattr(mobile_pairing.time, "time", lambda: (now + 13 * minute) / 1000)
    assert mobile_pairing.check_fresh(now + 13 * minute, "k-later") == ""  # prunes the list
    assert "k-4" in mobile_pairing._seen_e2e
    # The sealed path's list is not the plaintext path's.
    assert "k-4" not in mobile_pairing._seen


async def test_a_failed_seal_never_falls_back_to_plaintext(link, phone, monkeypatch) -> None:
    await _register(link, phone)

    def broken_seal(*_a, **_k):
        raise ValueError("seal")

    monkeypatch.setattr(server_link.mobile_e2e, "seal", broken_seal)
    _awaiting()
    link._mobile_seams.info["p1"] = QUESTION
    await link._sync_mobile_prompts()
    assert "mobile.prompt.publish" not in [v for v, _ in link.sent]


async def test_an_unreadable_trusted_list_sends_and_takes_nothing(link, phone, phone_key, monkeypatch) -> None:
    await _register(link, phone)
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    await link._on_mobile_dispatch(_sealed_dispatch(phone, msg_key="m-0"))
    published = await _open_prompt(link)
    sent = len(link.sent)
    path = mobile_pairing.trusted_path()
    on_disk = path.read_bytes()
    real_read = mobile_pairing.secret_files.read_private

    def unreadable(p, *a, **k):
        if p == path:
            raise PermissionError("denied")
        return real_read(p, *a, **k)

    monkeypatch.setattr(mobile_pairing.secret_files, "read_private", unreadable)
    # Sends: no prompt (neither plaintext nor sealed), no reply.
    await link._sync_mobile_prompts()
    assert link._mobile_prompt_frame(next(iter(link._mobile_prompts.values()))) is None
    reply = await link.publish_mobile_reply("p1", "mobile:Pixel", "All tests pass.")
    assert reply["ok"] is False and reply["error"]["code"] == "MOBILE_E2E_UNAVAILABLE"
    # Receives: a dispatch, plaintext or sealed, and an answer are dropped.
    await link._on_mobile_dispatch(_plain_dispatch(phone_key, msgKey="m-2"))
    await link._on_mobile_dispatch(_sealed_dispatch(phone, msg_key="m-3"))
    await link._on_mobile_prompt_answer(
        _sealed_answer(phone, published, {"choice": "option", "optionIds": ["2"],
                                          "promptDigest": _digest(link, published["promptId"])}))
    assert [r["msgKey"] for r in _results(link)] == ["m-0"]
    assert _answer_results(link) == [] and link._mobile_seams.answered == []
    assert link.sent[sent:] == []
    # A key registration writes nothing: the pin on disk stays.
    other = Phone(phone.sign_key)
    await link._on_mobile_phone_enc_key(other.registration(at=1_766_300_000_001))
    assert path.read_bytes() == on_disk
    # Not remembered: once it reads again, the phone is back as it was.
    monkeypatch.setattr(mobile_pairing.secret_files, "read_private", real_read)
    assert mobile_e2e_state.is_pinned(mobile_pairing.trusted_phone(PHONE, True))



async def test_a_rebuilt_key_is_published_again_and_nothing_goes_plain(link, phone) -> None:
    from agent_team_backend import device_crypto

    await link._publish_desktop_enc_key()
    await _register(link, phone)
    first = [p for t, p in link.sent if t == "mobile.desktop.encKey.publish"][-1]
    device_crypto.keys_path().write_bytes(b"not a key")  # made up here, not a credential
    published = await _open_prompt(link)
    again = [p for t, p in link.sent if t == "mobile.desktop.encKey.publish"][-1]
    assert again["encKey"] != first["encKey"] and again["encKeyAt"] > first["encKeyAt"]
    assert set(published) == {"promptId", "workspace", "paneName", "kind", "at", "e2e"}
    assert phone.open("prompt", published, published["e2e"][PHONE]).reason == "ok"


# ---- review of 030b50459 --------------------------------------------------------


async def _sync_withheld(link) -> None:
    _awaiting()
    link._mobile_seams.info["p1"] = QUESTION
    await link._sync_mobile_prompts()
    assert _published(link) == []


def _break_stored_key(phone_id: str = PHONE) -> None:
    with mobile_pairing.trusted_lock():
        phones = mobile_pairing.load_trusted()
        next(p for p in phones if p["phoneId"] == phone_id)["encKey"] = "not-a-key"
        mobile_pairing.save_trusted(phones)


async def test_a_pinned_phone_with_an_unusable_stored_key_never_gets_plaintext(link, phone) -> None:
    await _register(link, phone)
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    await link._on_mobile_dispatch(_sealed_dispatch(phone))
    _break_stored_key()
    await _sync_withheld(link)
    reply = await link.publish_mobile_reply("p1", "mobile:Pixel", "All tests pass.")
    assert reply["ok"] is False and reply["error"]["code"] == "MOBILE_E2E_UNAVAILABLE"
    assert _replies(link) == []


async def test_beside_an_old_phone_the_unusable_pinned_one_is_left_out(link, phone) -> None:
    second = Phone(Ed25519PrivateKey.generate(), "ph-2")
    mobile_pairing.add_trusted("ph-2", "Second", mobile_pairing.b64url(second.sign_key.public_key().public_bytes_raw()))
    await _register(link, phone)
    await _register(link, second)
    old = Ed25519PrivateKey.generate().public_key().public_bytes_raw()
    mobile_pairing.add_trusted("ph-old", "Old", mobile_pairing.b64url(old))
    _break_stored_key()
    published = await _open_prompt(link)
    assert set(published["e2e"]) == {"ph-2"} and "plain" not in published and "plainFor" not in published


async def test_with_no_copy_sealed_no_prompt_is_sent(link, phone) -> None:
    await _register(link, phone)
    old = Ed25519PrivateKey.generate().public_key().public_bytes_raw()
    mobile_pairing.add_trusted("ph-old", "Old", mobile_pairing.b64url(old))
    _break_stored_key()
    await _sync_withheld(link)


async def test_a_connect_and_a_pass_publish_the_key_once(link) -> None:
    link._server_mobile_e2e, link._mobile_e2e_server = True, None
    link._enc_key_publishing = True  # as set on connect, before its task runs
    _awaiting()
    link._mobile_seams.info["p1"] = QUESTION
    await link._sync_mobile_prompts()
    assert [t for t, _ in link.sent if t == "mobile.desktop.encKey.publish"] == []
    await link._publish_desktop_enc_key()
    assert link._enc_key_publishing is False
    await link._sync_mobile_prompts()
    assert len([t for t, _ in link.sent if t == "mobile.desktop.encKey.publish"]) == 1


async def test_without_the_flag_a_phone_key_is_not_taken(link, phone) -> None:
    link._server_mobile_e2e = False
    await _register(link, phone)
    assert not mobile_e2e_state.is_pinned(mobile_pairing.trusted_phone(PHONE))
    await link._record_listed_phone_keys({"ok": True, "payload": {"devices": [phone.registration()]}})
    assert not mobile_e2e_state.is_pinned(mobile_pairing.trusted_phone(PHONE))


async def test_a_sealed_answer_to_a_gone_prompt_is_checked_first(link, phone) -> None:
    await _register(link, phone)
    # Never published: dropped without a word.
    unknown = {"promptId": "pr-unknown", "workspace": "alpha", "paneName": "worker"}
    await link._on_mobile_prompt_answer(_sealed_answer(phone, unknown, {"choice": "option", "optionIds": ["1"]}))
    assert _answer_results(link) == []
    # Published, then gone: a forged answer is dropped, a genuine one told "gone".
    published = await _open_prompt(link)
    await link._clear_mobile_prompt("p1")
    forged = _sealed_answer(phone, published, {"choice": "option", "optionIds": ["1"]})
    forged["sig"] = mobile_e2e.b64url(bytes(64))
    await link._on_mobile_prompt_answer(forged)
    assert _answer_results(link) == []
    await link._on_mobile_prompt_answer(_sealed_answer(phone, published, {"choice": "option", "optionIds": ["1"]}))
    assert _answer_results(link) == [{"promptId": published["promptId"], "state": "gone"}]


async def test_a_failed_key_publish_is_tried_again_on_the_next_pass(link) -> None:
    link._mobile_e2e_server = None
    link.replies["mobile.desktop.encKey.publish"] = {"ok": False, "error": {"code": "BUSY"}}
    await link._publish_desktop_enc_key()
    del link.replies["mobile.desktop.encKey.publish"]
    _awaiting()
    link._mobile_seams.info["p1"] = QUESTION
    await link._sync_mobile_prompts()
    sends = [p for t, p in link.sent if t == "mobile.desktop.encKey.publish"]
    assert len(sends) == 2 and link._published_enc_key == sends[-1]["encKey"]
    await link._sync_mobile_prompts()
    assert len([1 for t, _ in link.sent if t == "mobile.desktop.encKey.publish"]) == 2


async def test_stopping_clears_the_publish_flag(link) -> None:
    link._enc_key_publishing = True  # a publish cancelled before it could clear it
    await link.stop()
    assert link._enc_key_publishing is False
