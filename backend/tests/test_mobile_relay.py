"""A paired phone sending text to a pane and answering a pane's prompt: the
signature checks, pane resolution, delivery verdicts, prompt publishing and
answering, and the v2 approval signature.

Phone keys are generated per test; nothing here is a real credential.
"""

from __future__ import annotations

import base64
import os
import time
from types import SimpleNamespace
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from agent_team_backend import agent_messaging, app, device_signing, mobile_pairing, server_link
from agent_team_backend.channels import relay

DEVICE = "dev-mine"
PHONE = "ph-1"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    mobile_pairing._reset_for_test()
    agent_messaging._reset_for_test()
    # Navide Guard is covered by its own tests; here every approval may pass.
    monkeypatch.setattr(
        relay, "screen_approval", lambda *a, **k: SimpleNamespace(action="allow")
    )
    yield
    mobile_pairing._reset_for_test()
    agent_messaging._reset_for_test()


@pytest.fixture
def phone_key() -> Ed25519PrivateKey:
    key = Ed25519PrivateKey.generate()
    raw = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    mobile_pairing.add_trusted(PHONE, "Pixel", mobile_pairing.b64url(raw))
    return key


class FakeSeams:
    def __init__(self) -> None:
        self.delivered: list[tuple[str, str, str, str]] = []
        self.interrupted: list[str] = []
        self.answered: list[tuple[str, dict, dict]] = []
        self.verdicts: list[dict[str, Any]] = [{"status": "delivered"}]
        self.info: dict[str, dict[str, Any]] = {}
        self.answer_result: dict[str, Any] = {"ok": True}

    async def deliver(self, pane_id, text, from_display, msg_key=""):
        self.delivered.append((pane_id, text, from_display, msg_key))
        return {"ok": True, "msg_key": msg_key, "pane_id": pane_id}

    async def interrupt(self, pane_id):
        self.interrupted.append(pane_id)
        return {"ok": True, "sent": True}

    async def await_verdict(self, msg_key, timeout):
        return self.verdicts.pop(0) if len(self.verdicts) > 1 else self.verdicts[0]

    async def awaiting_info(self, pane_id):
        return self.info.get(pane_id, {})

    async def answer(self, pane_id, payload, expected=None):
        self.answered.append((pane_id, payload, expected))
        return self.answer_result

    def ui_settings(self):
        return {"agentTeam.language": "en-US"}


@pytest.fixture
def link(monkeypatch):
    link = server_link.ServerLink(connect=lambda url: None, config_loader=lambda: None)
    link._device_id = DEVICE
    link._ws = object()
    link._authenticated = True
    link.sent = []  # type: ignore[attr-defined]
    link.replies = {}  # type: ignore[attr-defined]

    async def fake_carry(msg_type: str, payload: dict) -> dict:
        link.sent.append((msg_type, payload))  # type: ignore[attr-defined]
        return link.replies.get(msg_type, {"ok": True, "payload": {}})  # type: ignore[attr-defined]

    async def fake_broadcast(event: dict, **_kwargs) -> None:
        pass

    monkeypatch.setattr(link, "_carry", fake_carry)
    monkeypatch.setattr(app, "broadcast", fake_broadcast)
    link._mobile_seams = FakeSeams()
    return link


def _dispatch(key: Ed25519PrivateKey, **overrides: Any) -> dict[str, Any]:
    frame = {
        "msgKey": "m-1",
        "phoneId": PHONE,
        "deviceId": DEVICE,
        "workspace": "alpha",
        "paneName": "worker",
        "text": "run the tests",
        "mode": "queue",
        "sentAt": int(time.time() * 1000),
    }
    frame.update(overrides)
    message = mobile_pairing.dispatch_message(
        frame["msgKey"], frame["phoneId"], frame["deviceId"], frame["workspace"],
        frame["paneName"], frame["mode"], frame["sentAt"], frame["text"],
    )
    frame.setdefault("sig", mobile_pairing.b64url(key.sign(message)))
    return frame


def _results(link) -> list[dict]:
    return [p for t, p in link.sent if t == "mobile.dispatch.result"]


# ---- dispatch -------------------------------------------------------------------


async def test_a_signed_dispatch_is_delivered_to_the_named_pane(link, phone_key) -> None:
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    await link._on_mobile_dispatch(_dispatch(phone_key))
    assert link._mobile_seams.delivered == [("p1", "run the tests", "mobile:Pixel", "mobile:m-1")]
    assert link._mobile_seams.interrupted == []
    assert _results(link) == [{"msgKey": "m-1", "state": "delivered"}]


async def test_a_queued_dispatch_reports_queued_then_its_outcome(link, phone_key) -> None:
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    link._mobile_seams.verdicts = [{"status": "queued"}, {"status": "delivered"}]
    await link._on_mobile_dispatch(_dispatch(phone_key))
    assert [r["state"] for r in _results(link)] == ["queued", "delivered"]


async def test_interrupt_mode_interrupts_first(link, phone_key) -> None:
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    await link._on_mobile_dispatch(_dispatch(phone_key, mode="interrupt"))
    assert link._mobile_seams.interrupted == ["p1"]
    assert len(link._mobile_seams.delivered) == 1


async def test_a_bad_signature_is_rejected(link, phone_key) -> None:
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    other = Ed25519PrivateKey.generate()
    frame = _dispatch(other)
    await link._on_mobile_dispatch(frame)
    # Changing the text after signing breaks the signature too.
    tampered = dict(_dispatch(phone_key, msgKey="m-2"), text="rm -rf /")
    await link._on_mobile_dispatch(tampered)
    # An unknown phone, and a frame for another device.
    await link._on_mobile_dispatch(_dispatch(phone_key, msgKey="m-3", phoneId="ph-unknown"))
    await link._on_mobile_dispatch(_dispatch(phone_key, msgKey="m-4", deviceId="dev-other"))
    assert [(r["state"], r["reason"]) for r in _results(link)] == [("rejected", "bad_signature")] * 4
    assert link._mobile_seams.delivered == []


async def test_a_stale_dispatch_is_rejected(link, phone_key) -> None:
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    old = int(time.time() * 1000) - mobile_pairing.MAX_SKEW_MS - 1000
    await link._on_mobile_dispatch(_dispatch(phone_key, sentAt=old))
    assert _results(link) == [{"msgKey": "m-1", "state": "rejected", "reason": "stale"}]


async def test_a_replayed_dispatch_is_rejected(link, phone_key) -> None:
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    frame = _dispatch(phone_key)
    await link._on_mobile_dispatch(frame)
    await link._on_mobile_dispatch(frame)
    assert [r["state"] for r in _results(link)] == ["delivered", "rejected"]
    assert _results(link)[1]["reason"] == "replay"
    assert len(link._mobile_seams.delivered) == 1


async def test_too_much_text_is_rejected(link, phone_key) -> None:
    text = "x" * (mobile_pairing.MAX_DISPATCH_TEXT + 1)
    await link._on_mobile_dispatch(_dispatch(phone_key, text=text))
    assert _results(link) == [{"msgKey": "m-1", "state": "rejected", "reason": "bad_request"}]


async def test_an_unknown_pane_is_not_found(link, phone_key) -> None:
    agent_messaging.register("p1", "other", "/ws/alpha", agent_key="claude")
    await link._on_mobile_dispatch(_dispatch(phone_key))
    assert _results(link) == [{"msgKey": "m-1", "state": "failed", "reason": "not_found"}]


async def test_two_workspaces_with_the_same_word_are_ambiguous(link, phone_key) -> None:
    agent_messaging.register("p1", "worker", "/a/alpha", agent_key="claude")
    agent_messaging.register("p2", "worker", "/b/alpha", agent_key="claude")
    await link._on_mobile_dispatch(_dispatch(phone_key))
    assert _results(link) == [{"msgKey": "m-1", "state": "failed", "reason": "ambiguous"}]
    assert link._mobile_seams.delivered == []


# ---- prompts --------------------------------------------------------------------


QUESTION = {
    "kind": "question",
    "prompt": "Which test suite?\nPick one.",
    "options": ["Unit", "Integration", "Type something"],
    "answerable": True,
    "agent": "claude",
}


def _awaiting(pane_id: str = "p1") -> None:
    agent_messaging.register(pane_id, "worker", "/ws/alpha", agent_key="claude")
    agent_messaging.set_busy(pane_id, False, "awaiting", "question")


def _published(link) -> list[dict]:
    return [p for t, p in link.sent if t == "mobile.prompt.publish"]


async def test_an_awaiting_prompt_is_published_once_and_cleared(link, phone_key) -> None:
    _awaiting()
    link._mobile_seams.info["p1"] = QUESTION
    await link._sync_mobile_prompts()
    await link._sync_mobile_prompts()
    [published] = _published(link)
    assert published["workspace"] == "alpha" and published["paneName"] == "worker"
    assert published["kind"] == "question"
    assert (published["title"], published["body"]) == ("Which test suite?", "Pick one.")
    assert [o["id"] for o in published["options"]] == ["1", "2"]
    assert published["allowText"] is True
    assert len(published["promptId"]) >= 20
    agent_messaging.set_busy("p1", False, "running", "")
    await link._sync_mobile_prompts()
    assert link.sent[-1] == ("mobile.prompt.clear", {"promptId": published["promptId"]})


async def test_open_prompts_are_published_again_after_a_reconnect(link, phone_key) -> None:
    _awaiting()
    link._mobile_seams.info["p1"] = QUESTION
    await link._sync_mobile_prompts()
    link._mobile_prompts_sent.clear()  # what a new connection does
    await link._sync_mobile_prompts()
    first, again = _published(link)
    assert first == again


async def test_nothing_is_published_without_a_trusted_phone(link) -> None:
    _awaiting()
    link._mobile_seams.info["p1"] = QUESTION
    await link._sync_mobile_prompts()
    assert _published(link) == []


def _answer(key: Ed25519PrivateKey, prompt_id: str, option_id: str = "", text: str = "",
            **overrides: Any) -> dict[str, Any]:
    frame: dict[str, Any] = {
        "promptId": prompt_id, "phoneId": PHONE, "deviceId": DEVICE,
        "sentAt": int(time.time() * 1000),
    }
    if option_id:
        frame["optionId"] = option_id
    if text:
        frame["text"] = text
    frame.update(overrides)
    message = mobile_pairing.answer_message(
        prompt_id, frame["phoneId"], frame["deviceId"], option_id, frame["sentAt"], text
    )
    frame.setdefault("sig", mobile_pairing.b64url(key.sign(message)))
    return frame


async def _open_prompt(link) -> str:
    _awaiting()
    link._mobile_seams.info["p1"] = QUESTION
    await link._sync_mobile_prompts()
    return _published(link)[0]["promptId"]


def _answer_results(link) -> list[dict]:
    return [p for t, p in link.sent if t == "mobile.prompt.answer.result"]


async def test_an_answer_presses_the_option_on_the_same_prompt(link, phone_key) -> None:
    prompt_id = await _open_prompt(link)
    await link._on_mobile_prompt_answer(_answer(phone_key, prompt_id, "2"))
    assert _answer_results(link) == [{"promptId": prompt_id, "state": "delivered"}]
    [(pane_id, payload, expected)] = link._mobile_seams.answered
    assert pane_id == "p1"
    assert payload == {"kind": "question", "option": 2}
    assert expected == {"prompt": QUESTION["prompt"], "options": QUESTION["options"]}
    assert link._mobile_prompts == {}


async def test_free_text_goes_to_the_free_text_row(link, phone_key) -> None:
    prompt_id = await _open_prompt(link)
    await link._on_mobile_prompt_answer(_answer(phone_key, prompt_id, text="e2e only"))
    assert link._mobile_seams.answered[0][1] == {"kind": "question", "option": 3, "text": "e2e only"}


async def test_an_answer_to_a_prompt_that_changed_is_gone(link, phone_key) -> None:
    prompt_id = await _open_prompt(link)
    link._mobile_seams.info["p1"] = dict(QUESTION, prompt="Something else?")
    await link._on_mobile_prompt_answer(_answer(phone_key, prompt_id, "1"))
    assert _answer_results(link) == [{"promptId": prompt_id, "state": "gone"}]
    assert link._mobile_seams.answered == []


async def test_an_answer_to_an_unknown_prompt_is_gone(link, phone_key) -> None:
    await link._on_mobile_prompt_answer(_answer(phone_key, "no-such-prompt", "1"))
    assert _answer_results(link) == [{"promptId": "no-such-prompt", "state": "gone"}]


async def test_answers_with_bad_signatures_or_replays_are_rejected(link, phone_key) -> None:
    prompt_id = await _open_prompt(link)
    link._mobile_seams.answer_result = {"ok": False, "error": "not sent"}
    frame = _answer(phone_key, prompt_id, "1")
    await link._on_mobile_prompt_answer(dict(frame, optionId="2"))  # not what was signed
    await link._on_mobile_prompt_answer(frame)  # signed; the press fails
    await link._on_mobile_prompt_answer(frame)  # the same signed answer again
    assert [r["state"] for r in _answer_results(link)] == ["rejected", "rejected", "rejected"]
    assert len(link._mobile_seams.answered) == 1


async def test_an_option_that_was_not_offered_is_rejected(link, phone_key) -> None:
    prompt_id = await _open_prompt(link)
    await link._on_mobile_prompt_answer(_answer(phone_key, prompt_id, "9"))
    assert _answer_results(link) == [{"promptId": prompt_id, "state": "rejected"}]


# ---- approval signature v2 ------------------------------------------------------


async def test_a_v2_request_gets_a_v2_signature(link, monkeypatch) -> None:
    offer = mobile_pairing.create_offer()
    phone_raw = os.urandom(32)
    phone = mobile_pairing.b64url(phone_raw)
    expires = int(time.time() * 1000) + 60_000
    await link._on_mobile_pair_request({
        "requestId": "req-1", "codeHash": offer.code_hash, "phoneKey": phone,
        "phoneNonce": "nonce", "deviceName": "Pixel", "phoneId": "ph-9", "expiresAt": expires,
        "proof": mobile_pairing.code_proof(offer.code, phone, "nonce"),
    })
    link.replies["mobile.pair.approve"] = {"ok": True, "payload": {"phoneId": "ph-9"}}
    reply = await link.approve_mobile_pair("req-1")
    assert reply == {"ok": True, "payload": {"phoneId": "ph-9"}}
    msg_type, sent = link.sent[-1]
    assert msg_type == "mobile.pair.approve"
    assert sent["signatureVersion"] == 2 and sent["expiresAt"] == expires
    public = Ed25519PublicKey.from_public_bytes(base64.b64decode(device_signing.public_key()))
    public.verify(
        mobile_pairing.from_b64url(sent["signature"]),
        f"navide/mobile-approval/v2\n{DEVICE}\nph-9\n{phone}\nnonce\n{expires}".encode(),
    )


async def test_an_expired_v2_request_is_not_approved(link) -> None:
    offer = mobile_pairing.create_offer()
    phone = mobile_pairing.b64url(os.urandom(32))
    await link._on_mobile_pair_request({
        "requestId": "req-1", "codeHash": offer.code_hash, "phoneKey": phone,
        "phoneNonce": "nonce", "phoneId": "ph-9", "expiresAt": int(time.time() * 1000) - 1,
        "proof": mobile_pairing.code_proof(offer.code, phone, "nonce"),
    })
    reply = await link.approve_mobile_pair("req-1")
    assert reply["ok"] is False
    assert not [t for t, _ in link.sent if t == "mobile.pair.approve"]
