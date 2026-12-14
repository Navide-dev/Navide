"""Phase C: Navide Guard vetoes chat approvals of dangerous prompts, and an
answer only applies to the prompt it was requested for."""

from __future__ import annotations

import time

import pytest

from agent_team_backend.channels import manager as mgr_mod
from agent_team_backend.channels import notices
from agent_team_backend.channels.base import InboundMessage, Location
from agent_team_backend.db import Database
from agent_team_backend.guard import runtime
from agent_team_backend.guard.store import GuardStore

from .test_manager import _MIDS, Env, _awaiting, _relay_id, _relay_posted, _until, env, fast_timers  # noqa: F401

CRITICAL = "Bash command\n\n  rm -rf ~\n  Clean up\n\nDo you want to proceed?"
HIGH = "Bash command\n\n  git push origin feature\n\nDo you want to proceed?"
NORMAL = "Bash command\n\n  npm test\n\nDo you want to proceed?"


@pytest.fixture(autouse=True)
def guard_store(tmp_path):
    store = GuardStore(Database(tmp_path / "guard.db"))
    runtime.set_store_for_test(store)
    yield store
    runtime.set_store_for_test(None)


async def _request(env: Env, prompt: str, *, kind: str = "permission", options=None) -> str:
    env.fake.prompt = prompt
    env.fake.kind = kind
    env.fake.options = options or []
    await _awaiting(env)
    await _until(lambda: env.m.relay._by_id)
    rid = _relay_id(env)
    # The relay registers the id before the prompt is sent: wait for the prompt
    # itself to reach the chat, and its message id, before anyone reads or answers it.
    await _until(lambda: any(rid in t for t in env.tg.texts()) and _relay_posted(env))
    return rid


async def _press(env: Env, data: str) -> None:
    await env.m.handle_inbound(InboundMessage(
        platform="telegram", account="default", chat_id="-100", thread_id="50", sender_id="7",
        sender_name="alice", text="", message_id=f"cb:{next(_MIDS)}", is_direct=False,
        ts=time.time(), callback_data=data))
    await env.m.wait_idle()


@pytest.mark.parametrize("prompt", [CRITICAL, HIGH])
async def test_remote_allow_of_dangerous_prompt_is_refused(env: Env, guard_store, prompt) -> None:
    rid = await _request(env, prompt)
    await env.inbound(f"yes {rid}")
    assert env.fake.answers == []
    assert env.tg.texts()[-1] == notices.text("zh-TW", "relay_sent_to_window") == "↪ 已送到 Navide 視窗確認"
    (entry,) = guard_store.audit_list()
    assert entry["source"] == "relay" and entry["action"] == "deny" and entry["pane_id"] == "pane-1"


async def test_chat_approval_is_refused_while_guard_is_on(env: Env, guard_store) -> None:
    rid = await _request(env, CRITICAL)
    await env.inbound(f"yes {rid}")
    assert env.fake.answers == []
    assert env.tg.texts()[-1] == notices.text("zh-TW", "relay_sent_to_window")


async def test_remote_deny_always_goes_through(env: Env) -> None:
    rid = await _request(env, CRITICAL)
    await env.inbound(f"no {rid}")
    assert env.fake.answers == [("pane-1", {"kind": "permission", "choice": "deny"})]


async def test_remote_allow_of_normal_prompt_goes_through(env: Env) -> None:
    rid = await _request(env, NORMAL)
    await env.inbound(f"yes {rid}")
    assert env.fake.answers == [("pane-1", {"kind": "permission", "choice": "allow"})]


async def test_question_menu_on_dangerous_prompt(env: Env) -> None:
    rid = await _request(env, CRITICAL, kind="question", options=["Run it", "No, cancel"])
    await _press(env, f"nv1:{rid}:1")
    assert env.fake.answers == [] and env.tg.texts()[-1] == notices.text("zh-TW", "relay_sent_to_window")
    rid = await _request_again(env)
    await _press(env, f"nv1:{rid}:2")
    assert env.fake.answers == [("pane-1", {"kind": "question", "option": 2})]


async def _request_again(env: Env) -> str:
    """A fresh request for the same, still-open prompt (the first was consumed)."""
    req = env.m.relay.create("pane-1", env.fake.kind, env.fake.options,
                             Location("telegram", "default", "-100", "50"), prompt=env.fake.prompt)
    return req.id


async def test_answer_is_void_when_the_prompt_changed(env: Env, monkeypatch) -> None:
    rid = await _request(env, NORMAL)

    # The run watch's probe relays the changed prompt on its own; on a loaded
    # runner that lands before or after the answer. Hold it so the answer meets
    # the changed screen through the prompt binding alone.
    async def hold(*_a) -> None:
        return None

    monkeypatch.setattr(env.m, "_check_awaiting", hold)
    # The void answer spawns a follow-up that re-posts the prompt and retires the
    # pane's requests, the second one below included. Hold it too.
    monkeypatch.setattr(env.m, "_follow_up", hold)
    env.fake.prompt = "Bash command\n\n  npm run deploy\n\nDo you want to proceed?"
    await env.inbound(f"yes {rid}")
    assert env.fake.answers == []
    assert mgr_mod.MSG_RELAY_PROMPT_CHANGED in env.tg.texts()
    # A deny is bound the same way: it must not land on a different prompt.
    rid = await _request_again(env)
    env.fake.prompt = NORMAL
    await env.inbound(f"no {rid}")
    assert env.fake.answers == [] and env.tg.texts().count(mgr_mod.MSG_RELAY_PROMPT_CHANGED) == 2


async def test_unknown_prompt_cannot_be_approved_remotely(env: Env) -> None:
    """The probe gave no prompt text, so the guard cannot screen it: allow is
    refused (relay fails closed), deny still goes through."""
    rid = await _request(env, "")
    await env.inbound(f"yes {rid}")
    assert env.fake.answers == [] and env.tg.texts()[-1] == notices.text("zh-TW", "relay_sent_to_window")
    rid = await _request_again(env)
    await env.inbound(f"no {rid}")
    assert env.fake.answers == [("pane-1", {"kind": "permission", "choice": "deny"})]


async def test_guard_error_fails_closed_for_relay(env: Env, monkeypatch) -> None:
    from agent_team_backend.guard import engine

    def boom(*a, **k):
        raise RuntimeError("kaput")

    monkeypatch.setattr(engine, "classify", boom)
    rid = await _request(env, NORMAL)
    await env.inbound(f"yes {rid}")
    assert env.fake.answers == [] and env.tg.texts()[-1] == notices.text("zh-TW", "relay_sent_to_window")


@pytest.mark.parametrize("prompt", [CRITICAL, HIGH, ""])
async def test_prompt_guard_would_veto_offers_a_private_chat_not_allow(env: Env, guard_store, prompt) -> None:
    """An 允許 button the guard is bound to refuse looks like a dead button: in a
    group the prompt offers to confirm it in a private chat instead, beside 拒絕.
    Screening it for the buttons is not an approval attempt, so nothing is audited."""
    rid = await _request(env, prompt)
    (text,) = [t for t in env.tg.texts() if rid in t]
    assert env.tg.buttons[text] == [("到私訊確認", f"nv1:{rid}:y"), ("拒絕", f"nv1:{rid}:n")]
    assert f"回覆 yes {rid} / no {rid}（yes 會送到你的私訊確認）" in text
    assert guard_store.audit_list() == []


async def test_prompt_guard_allows_keeps_both_buttons(env: Env) -> None:
    rid = await _request(env, NORMAL)
    (text,) = [t for t in env.tg.texts() if rid in t]
    assert env.tg.buttons[text] == [("允許", f"nv1:{rid}:y"), ("拒絕", f"nv1:{rid}:n")]
    assert f"回覆 yes {rid} / no {rid}" in text


_COMPUTER_WORDS = ("電腦", "电脑", "computer", "Computer", "コンピューター", "컴퓨터", "ordenador", "ordinateur",
                   "computador", "компьютер", "máy tính")


@pytest.mark.parametrize("key", ["relay_needs_local", "relay_plugin_no_allow", "awaiting_local"])
@pytest.mark.parametrize("lang", sorted(mgr_mod.notices.STRINGS))
def test_a_chat_that_cannot_answer_says_why_not_go_to_the_computer(lang, key) -> None:
    said = mgr_mod.notices.text(lang, key)
    assert said != key
    assert not any(word in said for word in _COMPUTER_WORDS)
