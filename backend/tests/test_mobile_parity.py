"""A phone answer is a Telegram private-chat answer: the same prompt answered
both ways makes the same window call (answer payload, "don't ask again"
included, and the screen it must still show) or the same refusal, with Guard
on, off, or blocking by a rule of the user's own.

Phone keys are generated per test; nothing here is a real credential.
"""

from __future__ import annotations

import time
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from agent_team_backend import agent_messaging, mobile_pairing, server_link
from agent_team_backend.channels import manager as mgr_mod

from .channels.test_manager import Env, _until, env, fast_timers  # noqa: F401
from .channels.test_relay_dm_approval import _dm_press, _dm_request, dm, guard_store  # noqa: F401
from .channels.test_relay_guard import CRITICAL, NORMAL

DEVICE = "dev-mine"
PHONE = "ph-1"
CLAUDE_MENU = ["Yes", "Yes, and don't ask again this session", "No, and tell Claude what to do differently (esc)"]


@pytest.fixture(autouse=True)
def _no_startup_grace(monkeypatch) -> None:
    # As backend/tests/channels/conftest.py does for the suites it covers.
    monkeypatch.setattr(mgr_mod, "STARTUP_GRACE_S", 0.0)


@pytest.fixture(autouse=True)
def _clean():
    mobile_pairing._reset_for_test()
    agent_messaging._reset_for_test()
    yield
    mobile_pairing._reset_for_test()
    agent_messaging._reset_for_test()


def _phone_link(seams: Any) -> Any:
    link = server_link.ServerLink(connect=lambda url: None, config_loader=lambda: None)
    link._device_id = DEVICE
    link._ws = object()
    link._authenticated = True
    link.results = []  # type: ignore[attr-defined]

    async def fake_carry(msg_type: str, payload: dict) -> dict:
        if msg_type == "mobile.prompt.answer.result":
            link.results.append(payload)  # type: ignore[attr-defined]
        return {"ok": True, "payload": {}}

    link._carry = fake_carry  # type: ignore[method-assign]
    link._mobile_seams = seams
    return link


async def _phone_answer(env: Env, option_id: str) -> dict[str, Any]:
    key = Ed25519PrivateKey.generate()
    raw = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    mobile_pairing.add_trusted(PHONE, "Pixel", mobile_pairing.b64url(raw))
    seams = env.m._seams
    link = _phone_link(seams)
    entry = agent_messaging.register("pane-1", "worker", "/ws/alpha", agent_key="claude")
    info = await seams.awaiting_info("pane-1")
    prompt = server_link._build_mobile_prompt(entry, info, seams)
    assert prompt is not None
    link._mobile_prompts["pane-1"] = prompt
    sent_at = int(time.time() * 1000)
    digest = mobile_pairing.prompt_digest(prompt.payload)
    message = mobile_pairing.answer_message_v2(
        prompt.prompt_id, PHONE, DEVICE, "option", [option_id], sent_at, "", digest
    )
    await link._on_mobile_prompt_answer({
        "promptId": prompt.prompt_id, "phoneId": PHONE, "deviceId": DEVICE, "choice": "option",
        "optionIds": [option_id], "sentAt": sent_at, "sig": mobile_pairing.b64url(key.sign(message)),
    })
    return {"options": [o["id"] for o in prompt.payload["options"]], "result": link.results[-1]}


def _set_guard(store: Any, guard: str) -> None:
    if guard in ("block", "block-off"):
        store.rules_add("deny", "npm test", level="high")
    if guard == "block-off":
        store.set_enabled(False)


CASES = [
    # (prompt, options, press, guard, the window is called)
    (NORMAL, CLAUDE_MENU, "2", "on", True),        # a "don't ask again" row
    (NORMAL, CLAUDE_MENU, "y", "on", True),
    (NORMAL, CLAUDE_MENU, "n", "on", True),
    (CRITICAL, CLAUDE_MENU, "2", "on", True),      # a private chat allows every level
    (NORMAL, CLAUDE_MENU, "2", "block", False),    # the user's own block rule
    (NORMAL, CLAUDE_MENU, "y", "block", False),
    (NORMAL, CLAUDE_MENU, "n", "block", True),     # refusing is never blocked
    (NORMAL, CLAUDE_MENU, "2", "block-off", True),  # Guard off: everything goes through
    (NORMAL, CLAUDE_MENU, "y", "block-off", True),
]


@pytest.mark.parametrize(("prompt", "options", "press", "guard", "pressed"), CASES)
async def test_a_phone_answer_is_a_private_chat_answer(dm: Env, guard_store, prompt, options, press,
                                                        guard, pressed) -> None:
    _set_guard(guard_store, guard)
    rid = await _dm_request(dm, prompt, options=options, agent="claude")
    await _dm_press(dm, f"nv1:{rid}:{press}")
    by_chat = (list(dm.fake.answers), list(dm.fake.expected))
    dm.fake.answers.clear()
    dm.fake.expected.clear()

    by_phone = await _phone_answer(dm, press)

    assert (list(dm.fake.answers), list(dm.fake.expected)) == by_chat
    if pressed:
        assert by_chat[0], "the chat pressed it"
        assert press in by_phone["options"]  # the phone was offered the row the chat was
        assert by_phone["result"]["state"] == "delivered"
    else:
        assert by_chat == ([], [])
        assert by_phone["result"] == {"promptId": by_phone["result"]["promptId"], "state": "rejected",
                                      "reason": "needs_computer"}


async def test_the_phone_is_offered_the_rows_the_chat_is(dm: Env) -> None:
    rid = await _dm_request(dm, NORMAL, options=CLAUDE_MENU, agent="claude")
    chat = [(label, data.rsplit(":", 1)[1]) for label, data in dm.tg.buttons[
        next(t for t in dm.tg.texts() if rid in t)]]
    seams = dm.m._seams
    entry = agent_messaging.register("pane-1", "worker", "/ws/alpha", agent_key="claude")
    prompt = server_link._build_mobile_prompt(entry, await seams.awaiting_info("pane-1"), seams, cards=True)
    # The chat's card shows its own two labels and 更多選項 (card B); the phone
    # gets the same labels in its card and the same rows behind moreOptions.
    card = prompt.payload["card"]
    assert chat[:2] == [(card["allowLabel"], "y"), (card["rejectLabel"], "n")] and chat[2][1] == "more"
    more = [o["id"] for o in prompt.payload.get("moreOptions", [])]
    assert [o["id"] for o in prompt.payload["options"]] == ["y", *more, "n"]
