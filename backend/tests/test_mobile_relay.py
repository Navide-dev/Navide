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

import asyncio

from agent_team_backend import agent_messaging, app, device_signing, mobile_pairing, server_link
from agent_team_backend.channels import relay
from agent_team_backend.mcp_server import server as mcp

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
    assert _answer_results(link) == [{"promptId": prompt_id, "state": "rejected", "reason": "bad_request"}]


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


# ---- strict, canonical signatures and replay keys ---------------------------------


async def test_a_padded_or_non_canonical_signature_is_rejected(link, phone_key) -> None:
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    padded = _dispatch(phone_key, msgKey="m-1")
    padded["sig"] += "=="
    good = _dispatch(phone_key, msgKey="m-2")
    # 86 characters carry 516 bits for 512: the last one's low bits are spare,
    # so a different last character can decode to the same 64 bytes.
    last = good["sig"][-1]
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    twin = alphabet[alphabet.index(last) ^ 1]
    assert mobile_pairing.from_b64url(good["sig"][:-1] + twin) == mobile_pairing.from_b64url(good["sig"])
    spelled = dict(good, sig=good["sig"][:-1] + twin)
    await link._on_mobile_dispatch(padded)
    await link._on_mobile_dispatch(spelled)
    assert [(r["state"], r["reason"]) for r in _results(link)] == [("rejected", "bad_signature")] * 2
    await link._on_mobile_dispatch(good)
    assert _results(link)[-1]["state"] == "delivered"


async def test_the_same_msg_key_from_another_phone_is_not_a_replay(link, phone_key) -> None:
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    other = Ed25519PrivateKey.generate()
    raw = other.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    mobile_pairing.add_trusted("ph-2", "iPad", mobile_pairing.b64url(raw))
    await link._on_mobile_dispatch(_dispatch(phone_key))
    await link._on_mobile_dispatch(_dispatch(other, phoneId="ph-2"))
    assert [r["state"] for r in _results(link)] == ["delivered", "delivered"]


# ---- dispatch behind an open prompt ------------------------------------------------


async def test_a_bare_answer_while_a_prompt_is_open_is_refused(link, phone_key) -> None:
    await _open_prompt(link)
    await link._on_mobile_dispatch(_dispatch(phone_key, text="2"))
    assert _results(link)[-1] == {"msgKey": "m-1", "state": "rejected", "reason": "prompt_open"}
    assert link._mobile_seams.delivered == []


async def test_other_text_waits_until_the_prompt_clears(link, phone_key, monkeypatch) -> None:
    monkeypatch.setattr(server_link, "MOBILE_HELD_POLL_S", 0.01)
    await _open_prompt(link)
    task = asyncio.create_task(
        link._on_mobile_dispatch(_dispatch(phone_key, text="also add a test", mode="interrupt"))
    )
    await asyncio.sleep(0.05)
    assert [r["state"] for r in _results(link)] == ["queued"]
    assert link._mobile_seams.delivered == [] and link._mobile_seams.interrupted == []
    agent_messaging.set_busy("p1", True, "running", "")
    await task
    assert [r["state"] for r in _results(link)] == ["queued", "delivered"]
    assert link._mobile_seams.interrupted == ["p1"]


# ---- v2 answers ---------------------------------------------------------------------


def _answer_v2(key: Ed25519PrivateKey, link, prompt_id: str, choice: str, option_ids=(),
               text: str = "", keys=(), digest: str | None = None) -> dict[str, Any]:
    prompt = next(p for p in link._mobile_prompts.values() if p.prompt_id == prompt_id)
    digest = mobile_pairing.prompt_digest(prompt.payload) if digest is None else digest
    frame: dict[str, Any] = {
        "promptId": prompt_id, "phoneId": PHONE, "deviceId": DEVICE, "choice": choice,
        "optionIds": list(option_ids), "sentAt": int(time.time() * 1000),
    }
    if text:
        frame["text"] = text
    if keys:
        frame["keys"] = list(keys)
    payload_text = text if choice in ("text", "options") else " ".join(keys) if choice == "keys" else ""
    message = mobile_pairing.answer_message_v2(
        prompt_id, PHONE, DEVICE, choice, list(option_ids), frame["sentAt"], payload_text, digest
    )
    frame["sig"] = mobile_pairing.b64url(key.sign(message))
    return frame


MULTI = {
    "kind": "question",
    "prompt": "Which checks?",
    "options": ["[ ] Lint", "[✔] Tests", "[ ] Docs", "Type something"],
    "answerable": True,
    "agent": "claude",
}


async def _open(link, info: dict[str, Any], agent_key: str = "claude") -> dict:
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key=agent_key)
    agent_messaging.set_busy("p1", False, "awaiting", "question")
    link._mobile_seams.info["p1"] = info
    await link._sync_mobile_prompts()
    return _published(link)[-1]


async def test_a_multi_select_prompt_is_published_with_its_boxes(link, phone_key) -> None:
    published = await _open(link, MULTI)
    assert published["multiSelect"] is True and published["allowKeys"] is False
    assert published["options"] == [
        {"id": "1", "label": "Lint"}, {"id": "2", "label": "Tests"}, {"id": "3", "label": "Docs"}
    ]
    await link._on_mobile_prompt_answer(
        _answer_v2(phone_key, link, published["promptId"], "options", ["3", "1"])
    )
    assert _answer_results(link) == [{"promptId": published["promptId"], "state": "delivered"}]
    assert link._mobile_seams.answered[0][1] == {"kind": "multi", "options": [1, 3]}


async def test_a_v1_answer_cannot_answer_a_multi_select_prompt(link, phone_key) -> None:
    published = await _open(link, MULTI)
    await link._on_mobile_prompt_answer(_answer(phone_key, published["promptId"], "1"))
    assert _answer_results(link)[-1]["state"] == "rejected"
    assert link._mobile_seams.answered == []


async def test_v2_option_and_text_answers(link, phone_key) -> None:
    published = await _open(link, QUESTION)
    await link._on_mobile_prompt_answer(_answer_v2(phone_key, link, published["promptId"], "option", ["2"]))
    assert link._mobile_seams.answered[-1][1] == {"kind": "question", "option": 2}
    published = await _open(link, dict(QUESTION, prompt="Another?"))
    await link._on_mobile_prompt_answer(
        _answer_v2(phone_key, link, published["promptId"], "text", text="only e2e")
    )
    assert link._mobile_seams.answered[-1][1] == {"kind": "question", "option": 3, "text": "only e2e"}
    assert [r["state"] for r in _answer_results(link)] == ["delivered", "delivered"]


async def test_an_answer_signed_over_another_prompt_is_refused(link, phone_key) -> None:
    published = await _open(link, QUESTION)
    stale = mobile_pairing.sha256hex("what the phone showed before")
    frame = _answer_v2(phone_key, link, published["promptId"], "option", ["1"], digest=stale)
    await link._on_mobile_prompt_answer(frame)
    await link._on_mobile_prompt_answer(dict(frame, promptDigest=stale))
    assert [(r["state"], r.get("reason")) for r in _answer_results(link)] == [
        ("rejected", "bad_signature"), ("rejected", "changed"),
    ]
    assert link._mobile_seams.answered == []


class FakeTerminals:
    def __init__(self) -> None:
        self.written: list[tuple[str, str]] = []

    def live_session_ids_for_pane(self, pane_id):
        return ["t1"] if pane_id == "p1" else []

    def write(self, session_id, data):
        self.written.append((session_id, data))
        return 0


@pytest.fixture
def terminals(monkeypatch) -> FakeTerminals:
    fake = FakeTerminals()
    monkeypatch.setattr(app, "get_terminals", lambda: fake)
    monkeypatch.setattr(server_link, "MOBILE_KEY_GAP_S", 0)
    return fake


UNMAPPED = {
    "kind": "permission",
    "prompt": "Run the migration?",
    "options": ["Yes, run it", "No"],
    "answerable": False,
    "agent": "gemini",
}


async def test_a_prompt_without_a_key_mapping_takes_raw_keys(link, phone_key, terminals) -> None:
    published = await _open(link, UNMAPPED, agent_key="gemini")
    assert published["allowKeys"] is True and published["multiSelect"] is False
    assert [o["label"] for o in published["options"]] == ["Yes, run it", "No"]
    await link._on_mobile_prompt_answer(
        _answer_v2(phone_key, link, published["promptId"], "keys", keys=["Down", "Enter"])
    )
    assert _answer_results(link) == [{"promptId": published["promptId"], "state": "delivered"}]
    assert terminals.written == [("t1", "\x1b[B"), ("t1", "\r")]


async def test_keys_go_through_even_where_a_permanent_allow_line_shows(link, phone_key, terminals) -> None:
    # The phone is the user's own: only their Guard may stop an answer.
    published = await _open(
        link, dict(UNMAPPED, options=["Allow once", "Allow always", "Deny"]), agent_key="gemini"
    )
    await link._on_mobile_prompt_answer(
        _answer_v2(phone_key, link, published["promptId"], "keys", keys=["Down", "Enter"])
    )
    assert _answer_results(link) == [{"promptId": published["promptId"], "state": "delivered"}]
    assert terminals.written == [("t1", "\x1b[B"), ("t1", "\r")]


async def test_bad_keys_are_refused(link, phone_key, terminals) -> None:
    published = await _open(link, UNMAPPED, agent_key="gemini")
    for keys in (["Ctrl-C"], ["ab"], ["\x03"], ["Enter"] * 33):
        await link._on_mobile_prompt_answer(
            _answer_v2(phone_key, link, published["promptId"], "keys", keys=keys)
        )
    assert {r["state"] for r in _answer_results(link)} == {"rejected"}
    assert terminals.written == []


# ---- replies to the phone -----------------------------------------------------------


def _replies(link) -> list[dict]:
    return [p for t, p in link.sent if t == "mobile.reply.publish"]


async def test_a_panes_msg_block_to_the_phone_goes_back_to_that_phone(link, phone_key) -> None:
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    await link._on_mobile_dispatch(_dispatch(phone_key))
    sender = link._mobile_seams.delivered[0][2]
    assert sender == "mobile:Pixel"
    turn = (
        f"---MSG-START--- to: {sender}\nAll tests pass.\n---MSG-END---\n"
        "---MSG-START--- to: telegram:alice\nnot for the phone\n---MSG-END---"
    )
    link._on_turn_end("p1", turn + "\n\n" + turn)
    await asyncio.sleep(0)
    await asyncio.gather(*list(link._tasks))
    [reply] = _replies(link)
    assert reply["phoneId"] == PHONE and reply["inReplyTo"] == "m-1"
    assert (reply["workspace"], reply["paneName"], reply["text"]) == ("alpha", "worker", "All tests pass.")
    assert reply["replyId"] and isinstance(reply["at"], int)


async def test_a_long_reply_is_cut_with_an_ellipsis(link, phone_key) -> None:
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    await link._on_mobile_dispatch(_dispatch(phone_key))
    await link.publish_mobile_reply("p1", "mobile:Pixel", "字" * 40_000)
    text = _replies(link)[0]["text"]
    assert text.endswith("…") and len(text.encode("utf-8")) <= server_link.MOBILE_REPLY_MAX


async def test_a_reply_to_an_unknown_phone_is_dropped(link) -> None:
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    reply = await link.publish_mobile_reply("p1", "mobile:Nobody", "hi")
    assert reply["ok"] is False and _replies(link) == []


async def test_cli_send_to_a_phone_sender_publishes_the_reply(link, phone_key, monkeypatch) -> None:
    monkeypatch.setattr(server_link, "_link", link)
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    await link._on_mobile_dispatch(_dispatch(phone_key))
    caller = mcp._Caller(kind="pane", pane_id="p1")
    sent = await mcp._send(caller, "mobile:Pixel", "done")
    assert sent == {"ok": True, "target": "mobile:Pixel", "sent_to_phone": True}
    assert _replies(link)[0]["text"] == "done"
    monkeypatch.setattr(server_link, "_link", None)
    assert (await mcp._send(caller, "mobile:Pixel", "done"))["error_code"] == "no-link"


# ---- publish limits -----------------------------------------------------------------


async def test_a_prompt_is_trimmed_to_the_publish_limits(link, phone_key) -> None:
    info = dict(
        QUESTION,
        prompt="T " * 150 + "\n" + "B " * 2500,
        options=[f"Option {i} " + "x" * 300 for i in range(1, 13)],
    )
    published = await _open(link, info)
    assert len(published["title"]) == server_link.MOBILE_TITLE_MAX and published["title"].endswith("…")
    assert len(published["body"]) == server_link.MOBILE_BODY_MAX
    assert len(published["options"]) <= server_link.MOBILE_OPTIONS_MAX
    assert all(len(o["label"]) <= server_link.MOBILE_LABEL_MAX for o in published["options"])


async def test_a_prompt_refused_as_needing_redaction_is_not_offered_again(link, phone_key) -> None:
    link.replies["mobile.prompt.publish"] = {
        "ok": False, "error": {"code": "BAD_REQUEST", "message": "no", "details": {"reason": "needs_redaction"}},
    }
    await _open(link, QUESTION)
    await link._sync_mobile_prompts()
    link._mobile_prompts_sent.clear()
    await link._sync_mobile_prompts()
    assert len(_published(link)) == 1


async def test_no_more_than_the_open_prompt_cap_is_published(link, phone_key, monkeypatch) -> None:
    monkeypatch.setattr(server_link, "MOBILE_OPEN_PROMPTS_MAX", 2)
    for i in range(3):
        agent_messaging.register(f"p{i}", f"w{i}", "/ws/alpha", agent_key="claude")
        agent_messaging.set_busy(f"p{i}", False, "awaiting", "question")
        link._mobile_seams.info[f"p{i}"] = QUESTION
    await link._sync_mobile_prompts()
    assert len(_published(link)) == 2


async def test_secrets_are_masked_before_publishing_and_the_digest(link, phone_key) -> None:
    commit = "".join(f"{b:02x}" for b in os.urandom(20))  # 40 hex: letters and digits
    key = "sk-" + "a1B2" * 8  # made up here, not a credential
    info = dict(QUESTION, prompt=f"Push {commit}?\nUse {key} for the call.")
    published = await _open(link, info)
    assert commit not in published["title"] + published["body"]
    assert key not in published["body"]
    assert published["title"] == "Push ••••?" and published["body"] == "Use •••• for the call."
    prompt = next(iter(link._mobile_prompts.values()))
    assert mobile_pairing.prompt_digest(published) == mobile_pairing.prompt_digest(prompt.payload)
    assert mobile_pairing.prompt_digest(published) == mobile_pairing.sha256hex(
        "Push ••••?\nUse •••• for the call.\n"
        + "\n".join(f"{o['id']}\t{o['label']}" for o in published["options"])
        + "\n010"
    )


async def test_a_too_long_refusal_is_not_retried(link, phone_key) -> None:
    link.replies["mobile.prompt.publish"] = {
        "ok": False,
        "error": {"code": "BAD_REQUEST", "message": "no", "details": {"reason": "too_long", "field": "body"}},
    }
    await _open(link, QUESTION)
    link._mobile_prompts_sent.clear()
    await link._sync_mobile_prompts()
    assert len(_published(link)) == 1


# ---- multi-select free text -------------------------------------------------------


MULTI_FREE = {
    "kind": "question",
    "prompt": "Which checks?",
    "options": ["[ ] Lint", "[ ] Tests", "[ ] Type something"],
    "answerable": True,
    "agent": "claude",
}


async def test_a_multi_select_free_text_row_is_the_text_field(link, phone_key) -> None:
    published = await _open(link, MULTI_FREE)
    assert published["multiSelect"] is True and published["allowText"] is True
    assert [o["id"] for o in published["options"]] == ["1", "2"]
    await link._on_mobile_prompt_answer(
        _answer_v2(phone_key, link, published["promptId"], "options", ["2"], text="docs too")
    )
    assert link._mobile_seams.answered[-1][1] == {"kind": "multi", "options": [2, 3], "text": "docs too"}
    published = await _open(link, dict(MULTI_FREE, prompt="Again?"))
    await link._on_mobile_prompt_answer(
        _answer_v2(phone_key, link, published["promptId"], "options", [], text="only this")
    )
    assert link._mobile_seams.answered[-1][1] == {"kind": "multi", "options": [3], "text": "only this"}
    assert [r["state"] for r in _answer_results(link)] == ["delivered", "delivered"]


async def test_an_empty_multi_select_answer_is_refused(link, phone_key) -> None:
    published = await _open(link, MULTI_FREE)
    await link._on_mobile_prompt_answer(_answer_v2(phone_key, link, published["promptId"], "options", []))
    # The free-text row is not a checkbox: its id is not accepted as one.
    await link._on_mobile_prompt_answer(_answer_v2(phone_key, link, published["promptId"], "options", ["3"]))
    assert [r["state"] for r in _answer_results(link)] == ["rejected", "rejected"]
    assert link._mobile_seams.answered == []


async def test_text_is_refused_where_a_multi_select_has_no_text_row(link, phone_key) -> None:
    published = await _open(link, MULTI)
    assert published["allowText"] is False
    await link._on_mobile_prompt_answer(
        _answer_v2(phone_key, link, published["promptId"], "options", ["1"], text="extra")
    )
    assert _answer_results(link)[-1]["state"] == "rejected"


# ---- the sender list survives a restart ----------------------------------------------


def _fresh_link(monkeypatch) -> Any:
    fresh = server_link.ServerLink(connect=lambda url: None, config_loader=lambda: None)
    fresh._device_id = DEVICE
    fresh._ws = object()
    fresh._authenticated = True
    fresh.sent = []  # type: ignore[attr-defined]

    async def fake_carry(msg_type: str, payload: dict) -> dict:
        fresh.sent.append((msg_type, payload))  # type: ignore[attr-defined]
        return {"ok": True, "payload": {}}

    monkeypatch.setattr(fresh, "_carry", fake_carry)
    return fresh


async def test_a_reply_after_a_restart_still_finds_its_phone(link, phone_key, monkeypatch) -> None:
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    await link._on_mobile_dispatch(_dispatch(phone_key))
    stored = mobile_pairing.load_senders()
    assert stored == {"mobile:Pixel": {"phoneId": PHONE, "lastMsgKeys": {"p1": "m-1"}}}
    raw = mobile_pairing.senders_path().read_text()
    assert "publicKey" not in raw and "token" not in raw
    restarted = _fresh_link(monkeypatch)
    await restarted.publish_mobile_reply("p1", "mobile:Pixel", "done")
    [(msg_type, reply)] = restarted.sent
    assert msg_type == "mobile.reply.publish"
    assert (reply["phoneId"], reply["inReplyTo"]) == (PHONE, "m-1")


async def test_removing_a_phone_drops_its_senders(link, phone_key, monkeypatch) -> None:
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    await link._on_mobile_dispatch(_dispatch(phone_key))
    await link.revoke_mobile_device(PHONE)
    assert mobile_pairing.load_senders() == {}
    reply = await link.publish_mobile_reply("p1", "mobile:Pixel", "done")
    assert reply["ok"] is False and _replies(link) == []
    restarted = _fresh_link(monkeypatch)
    assert (await restarted.publish_mobile_reply("p1", "mobile:Pixel", "done"))["ok"] is False


def test_the_sender_list_is_capped(monkeypatch) -> None:
    monkeypatch.setattr(mobile_pairing, "SENDERS_MAX", 3)
    mobile_pairing.add_trusted(PHONE, "Pixel", mobile_pairing.b64url(os.urandom(32)))
    senders = {f"mobile:p{i}": {"phoneId": PHONE, "lastMsgKeys": {}} for i in range(5)}
    mobile_pairing.save_senders(senders)
    assert list(mobile_pairing.load_senders()) == ["mobile:p2", "mobile:p3", "mobile:p4"]


# ---- sender names never collide; replies only where the phone wrote ------------------


async def test_phones_with_the_same_name_get_distinct_senders(link) -> None:
    ids = ["phone-aaaaaa1", "phone-aaaaaa2", "phone-aaaaaa3"]
    for phone_id in ids:
        mobile_pairing.add_trusted(phone_id, "Pixel", mobile_pairing.b64url(os.urandom(32)))
    names = [await link._mobile_sender(phone_id, "Pixel") for phone_id in ids]
    assert names == ["mobile:Pixel", "mobile:Pixel-phone-", "mobile:Pixel-phone-aaaaaa3"]
    stored = mobile_pairing.load_senders()
    assert {name: stored[name]["phoneId"] for name in names} == dict(zip(names, ids))
    # Asking again changes nothing: no phone takes another's name.
    assert [await link._mobile_sender(phone_id, "Pixel") for phone_id in ids] == names


async def test_a_reply_goes_only_to_a_phone_that_wrote_to_that_pane(link, phone_key) -> None:
    agent_messaging.register("p1", "worker", "/ws/alpha", agent_key="claude")
    agent_messaging.register("p2", "other", "/ws/alpha", agent_key="claude")
    await link._on_mobile_dispatch(_dispatch(phone_key))
    reply = await link.publish_mobile_reply("p2", "mobile:Pixel", "not asked")
    assert reply["ok"] is False and _replies(link) == []


# ---- raw keys: Guard, one submit key last, prompt checked per key -----------------


UNMAPPED_QUESTION = dict(UNMAPPED, prompt="Pick a branch", options=["main", "dev"])


async def test_keys_need_the_guard_even_on_a_question(link, phone_key, terminals, monkeypatch) -> None:
    monkeypatch.setattr(relay, "screen_approval", lambda *a, **k: SimpleNamespace(action="deny"))
    published = await _open(link, UNMAPPED_QUESTION, agent_key="gemini")
    assert published["kind"] == "question"
    await link._on_mobile_prompt_answer(
        _answer_v2(phone_key, link, published["promptId"], "keys", keys=["Down", "Enter"])
    )
    assert _answer_results(link)[-1] == {
        "promptId": published["promptId"], "state": "rejected", "reason": "needs_computer"
    }
    assert terminals.written == []
    # A lone Escape is a refusal, which needs no leave.
    await link._on_mobile_prompt_answer(
        _answer_v2(phone_key, link, published["promptId"], "keys", keys=["Escape"])
    )
    assert _answer_results(link)[-1]["state"] == "delivered"
    assert terminals.written == [("t1", "\x1b")]


async def test_any_valid_key_sequence_goes_through(link, phone_key, terminals) -> None:
    published = await _open(link, UNMAPPED_QUESTION, agent_key="gemini")
    await link._on_mobile_prompt_answer(
        _answer_v2(phone_key, link, published["promptId"], "keys", keys=["Enter", "y", "Down", "Enter"])
    )
    assert _answer_results(link)[-1]["state"] == "delivered"
    assert [data for _, data in terminals.written] == ["\r", "y", "\x1b[B", "\r"]


async def test_keys_stop_when_the_prompt_changes(link, phone_key, terminals) -> None:
    published = await _open(link, UNMAPPED_QUESTION, agent_key="gemini")
    original_write = terminals.write

    def write_then_change(session_id, data):
        link._mobile_seams.info["p1"] = dict(UNMAPPED_QUESTION, prompt="Delete the branch?")
        return original_write(session_id, data)

    terminals.write = write_then_change  # type: ignore[method-assign]
    await link._on_mobile_prompt_answer(
        _answer_v2(phone_key, link, published["promptId"], "keys", keys=["Down", "Down", "Enter"])
    )
    assert _answer_results(link)[-1] == {
        "promptId": published["promptId"], "state": "rejected", "reason": "changed"
    }
    assert terminals.written == [("t1", "\x1b[B")]


async def test_with_guard_off_keys_are_not_screened(link, phone_key, terminals, monkeypatch) -> None:
    from agent_team_backend.guard import engine

    monkeypatch.setattr(relay, "screen_approval", lambda *a, **k: SimpleNamespace(action="deny"))
    monkeypatch.setattr(engine, "switched_off", lambda: True)
    published = await _open(link, UNMAPPED, agent_key="gemini")
    await link._on_mobile_prompt_answer(
        _answer_v2(phone_key, link, published["promptId"], "keys", keys=["Enter"])
    )
    assert _answer_results(link)[-1]["state"] == "delivered"


def _fake(n: int, alphabet: str = "aB3dE5gH7j") -> str:
    """A made-up run of ``n`` characters (letters and digits both)."""
    return "".join(alphabet[i % len(alphabet)] for i in range(n))


def test_every_detector_pattern_is_masked_until_none_matches() -> None:
    # Built at run time; none of these is a credential.
    samples = [
        "-----BEGIN " + "RSA PRIVATE KEY-----\n" + _fake(64) + "\n-----END RSA PRIVATE KEY-----",
        "-----BEGIN " + "PRIVATE KEY-----\n" + _fake(30),
        "sk-" + "ant-" + _fake(24),
        "gh" + "p_" + _fake(24),
        "github" + "_pat_" + _fake(24),
        "gl" + "pat-" + _fake(20),
        "xo" + "xb-" + _fake(12),
        "AK" + "IA" + "ABCDEFGH23456789",
        "AI" + "za" + _fake(35),
        "ey" + "J" + _fake(10) + "." + _fake(10) + "." + _fake(10),
        "nv" + "m_" + _fake(24),
        "bearer " + _fake(16),
        "API_" + "KEY=" + '"' + _fake(12) + '"',
        "db_pass" + "word: " + _fake(8),
        _fake(44),
    ]
    assert len(samples) >= len(server_link.MOBILE_SECRET_PATTERNS)
    for pattern in server_link.MOBILE_SECRET_PATTERNS:
        assert any(pattern.search(f"before {s} after") for s in samples), pattern.pattern
    for sample in samples:
        text = f"before {sample} after"
        masked = server_link._mask_secrets(text)
        assert masked != text and server_link.MOBILE_MASK in masked
        for pattern in server_link.MOBILE_SECRET_PATTERNS:
            assert pattern.sub("", masked) == masked, (sample[:12], pattern.pattern)
    assert server_link._mask_secrets("token: " + _fake(8)) == "token: ••••"
