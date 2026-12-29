"""A chat message that reaches a pane waiting on a permission prompt is kept, not
refused: it goes in once the prompt clears, once, and is dropped (and the chat told)
after HELD_TTL_S. /status is answered by the Host meanwhile and never reaches the pane.
Nothing here can allow a prompt from the chat."""

from __future__ import annotations

import asyncio
import dataclasses
import secrets
import time
from typing import Any

import pytest

from agent_team_backend.channels import held
from agent_team_backend.channels import manager as mgr_mod
from agent_team_backend.channels import redact
from agent_team_backend.channels.base import InboundMessage

from .test_manager import (  # noqa: F401 — fixtures and helpers shared with the manager suite
    Env, _awaiting, _relay_id, _until, _until_relay_prompt, clocked, env, fast_timers,
)

ASK = "回報現況"


def _texts_into_pane(env: Env) -> list[str]:
    return [text for _pane, text, _who in env.fake.delivered]


def _idle(env: Env) -> None:
    env.fake.states["pane-1"] = {"exists": True, "busy": False, "display_status": "idle"}


async def _held_one(env: Env) -> None:
    await _awaiting(env)
    await _until_relay_prompt(env)
    await env.inbound(ASK)


async def test_a_message_while_awaiting_is_kept_not_refused(env: Env) -> None:
    await _held_one(env)
    kept = [t for t in env.tg.texts() if t.startswith("📥")]
    assert len(kept) == 1
    assert "第 1 則" in kept[0] and "/status" in kept[0]
    assert "Allow Bash(npm run build)?" in kept[0]  # the prompt is still quoted
    assert not any(t.startswith("⚠️ 分格正在等確認") for t in env.tg.texts())
    assert ASK not in _texts_into_pane(env)


async def test_the_kept_message_carries_deny_but_never_a_new_allow(env: Env) -> None:
    await _awaiting(env)
    await _until_relay_prompt(env)
    rid = _relay_id(env)
    await env.inbound(ASK)
    kept = next(t for t in env.tg.texts() if t.startswith("📥"))
    buttons = env.tg.buttons[kept]
    # The relay's own buttons as they were (deny only where Guard says so), plus a withdraw.
    assert ("拒絕", f"nv1:{rid}:n") in buttons
    assert buttons[-1][1] == mgr_mod.CANCEL_CALLBACK
    assert all(cb.startswith(f"nv1:{rid}:") or cb == mgr_mod.CANCEL_CALLBACK for _label, cb in buttons)


async def test_it_goes_in_once_after_the_prompt_clears(env: Env) -> None:
    await _held_one(env)
    _idle(env)
    await _until(lambda: ASK in _texts_into_pane(env))
    await _until(lambda: any(t.startswith("↪") and ASK in t for t in env.tg.texts()))
    await env.m.wait_idle()
    for _ in range(20):  # several more watch ticks: nothing goes in a second time
        await _until(lambda: True)
    assert _texts_into_pane(env).count(ASK) == 1
    assert env.m._prompt_held.get("pane-1") in (None, [])


async def test_several_go_in_in_order(env: Env) -> None:
    await _held_one(env)
    await env.inbound("second")
    assert any("第 2 則" in t for t in env.tg.texts())
    _idle(env)
    await _until(lambda: "second" in _texts_into_pane(env))
    sent = _texts_into_pane(env)
    assert sent.index(ASK) < sent.index("second")


@pytest.mark.parametrize("probe", [0.02, 5.0])
async def test_a_new_message_as_the_prompt_clears_goes_in_behind_at_once(
    env: Env, monkeypatch: pytest.MonkeyPatch, probe: float) -> None:
    """The next look at the prompt may be seconds away: the new message neither overtakes what
    waits nor waits for that look."""
    monkeypatch.setattr(mgr_mod, "AWAITING_PROBE_EVERY_S", probe)
    env.fake.kind = "permission"
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "awaiting"}
    await env.inbound(ASK)
    await env.inbound("second")
    assert _texts_into_pane(env) == []
    _idle(env)
    before = len(env.tg.texts())
    await env.inbound("third")  # returns once the chat's queue has run
    assert _texts_into_pane(env) == [ASK, "second", "third"]
    said = [t for t in env.tg.texts()[before:] if t.startswith(("📥", "↪"))]
    assert len(said) == 2 and all(t.startswith("↪") and "third" not in t for t in said)
    assert not env.m._going_in and not env.m._prompt_held.get("pane-1")


async def test_what_expired_does_not_go_in_with_a_new_message(clocked) -> None:
    env, clock = clocked
    env.fake.kind = "permission"
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "awaiting"}
    await env.inbound(ASK)
    clock.t += held.HELD_TTL_S + 1
    _idle(env)
    await env.inbound("later")
    assert _texts_into_pane(env) == ["later"]
    assert sum(t.startswith("⌛") and ASK in t for t in env.tg.texts()) == 1


@pytest.mark.parametrize("answer", ["2", "button"])
@pytest.mark.parametrize("kind", ["question", "permission"])
async def test_a_choice_made_in_the_chat_never_waits_behind_a_text_it_kept(env: Env, kind: str, answer: str) -> None:
    """A menu about a plan: the text waits and the chat is told why, the choice is pressed
    at once, and what waited goes in after it, in order."""
    env.fake.kind, env.fake.options = kind, ["Pro", "Max"]
    await _awaiting(env)
    await _until_relay_prompt(env)
    if kind == "permission":
        await env.inbound(ASK)
        await env.inbound("second")
        assert ASK not in _texts_into_pane(env)
        assert any(t.startswith("📥") and "分格正在等確認" in t for t in env.tg.texts())
    if answer == "button":
        await env.m.handle_inbound(InboundMessage(
            platform="telegram", account="default", chat_id="-100", thread_id="50", sender_id="7", sender_name="alice",
            text="", message_id="cb:1", is_direct=False, ts=time.time(), callback_data=f"nv1:{_relay_id(env)}:2"))
        await env.m.wait_idle()
    else:
        await env.inbound(answer)
    assert env.fake.answers == [("pane-1", {"kind": "question", "option": 2})]
    assert answer not in _texts_into_pane(env)
    if kind == "permission":
        _idle(env)
        await _until(lambda: "second" in _texts_into_pane(env))
        sent = _texts_into_pane(env)
        assert sent.index(ASK) < sent.index("second") and sent.count(ASK) == sent.count("second") == 1


async def test_past_its_ttl_it_is_dropped_and_the_chat_told(clocked) -> None:
    env, clock = clocked
    # No run here: with the clock frozen its awaiting probe would never come round again.
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "awaiting"}
    await env.inbound(ASK)
    assert any(t.startswith("📥") for t in env.tg.texts())
    clock.t += held.HELD_TTL_S + 1
    await _until(lambda: any(t.startswith("⌛") and ASK in t for t in env.tg.texts()))
    _idle(env)
    await env.inbound("later")  # a fresh message still goes straight in
    await _until(lambda: "later" in _texts_into_pane(env))
    assert ASK not in _texts_into_pane(env)


async def test_a_bare_yes_with_no_live_prompt_is_not_kept(env: Env) -> None:
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "awaiting"}
    await env.inbound("yes")
    assert any(t.startswith("⚠️ 分格正在等確認") for t in env.tg.texts())
    assert not env.m._prompt_held.get("pane-1")
    _idle(env)
    await env.inbound("next")
    await _until(lambda: "next" in _texts_into_pane(env))
    assert "yes" not in _texts_into_pane(env)


async def test_cancel_withdraws_what_was_kept(env: Env) -> None:
    await _held_one(env)
    await env.inbound("/cancel")
    assert mgr_mod.MSG_CANCELLED.format(n=1) in env.tg.texts()
    _idle(env)
    await env.inbound("after")
    await _until(lambda: "after" in _texts_into_pane(env))
    assert ASK not in _texts_into_pane(env)


async def test_the_keep_has_no_cap(env: Env) -> None:
    await _held_one(env)
    more = [f"more {n}" for n in range(21)]  # past the old cap of 20
    for text in more:
        await env.inbound(text)
    assert not any("沒有收下" in t for t in env.tg.texts())
    _idle(env)
    await _until(lambda: more[-1] in _texts_into_pane(env), timeout=60.0)
    into = _texts_into_pane(env)
    assert [t for t in into if t == ASK or t.startswith("more ")] == [ASK, *more]


async def test_a_pane_gone_while_awaiting_tells_the_chat(env: Env) -> None:
    await _held_one(env)
    env.fake.gone.add("pane-1")
    await _until(lambda: any(t.startswith("⚠️ 分格已不在線上") and ASK in t for t in env.tg.texts()))
    assert ASK not in _texts_into_pane(env)


async def test_status_while_awaiting_is_answered_by_the_host(env: Env) -> None:
    await _held_one(env)
    await env.inbound("/status")
    status = next(t for t in reversed(env.tg.texts()) if t.startswith("📋"))
    assert "⏸ 等確認 0 分鐘" in status
    assert "📥 待補送 1 則" in status
    assert "/status" not in _texts_into_pane(env)


async def test_status_shows_the_last_output(env: Env) -> None:
    await env.inbound("go")
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: mgr_mod.MSG_WORKING in env.tg.texts())
    env.turn_complete("pane-1", "Build finished: 3 warnings")
    await _until(lambda: any("Build finished" in t for t in env.tg.texts()))
    await env.inbound("/status")
    status = next(t for t in reversed(env.tg.texts()) if t.startswith("📋"))
    assert "最後輸出：Build finished: 3 warnings" in status
    assert "/status" not in _texts_into_pane(env)


async def test_status_text_follows_the_navide_language(env: Env) -> None:
    env.fake.settings = {"agent-team:language": "en-US"}
    await _held_one(env)
    await env.inbound("/status")
    status = next(t for t in reversed(env.tg.texts()) if t.startswith("📋"))
    assert "📥 1 message(s) to send after it" in status


async def test_status_never_shows_a_piece_of_a_secret_cut_at_the_limit(env: Env, monkeypatch) -> None:
    monkeypatch.setattr(redact._filter, "_secrets", set())
    # Built at run time, never a real credential. Only uppercase letters the
    # status never holds in a row, so a 6-character piece in it can only be a leak.
    secret = "".join(secrets.choice("JKQVWXZ") for _ in range(32))
    redact.add_secret(secret)
    # Raw, the secret straddles the status cut: a cut before redaction would leave its head.
    head = "w" * (mgr_mod.STATUS_LAST_CHARS - 15)
    await env.inbound("go")
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: mgr_mod.MSG_WORKING in env.tg.texts())
    env.turn_complete("pane-1", f"{head}{secret} done")
    await _until(lambda: any(head in t for t in env.tg.texts()))
    await env.inbound("/status")
    status = next(t for t in reversed(env.tg.texts()) if t.startswith("📋"))
    assert "最後輸出：" in status
    assert not any(secret[i:i + 6] in status for i in range(len(secret) - 5))


def _revoked(env: Env) -> bool:
    return any(t.startswith("⚠️ 這個聊天室已不再連接") and ASK in t for t in env.tg.texts())


async def test_unbinding_while_kept_drops_it(env: Env) -> None:
    await _held_one(env)
    await env.m.unbind("pane-1")
    _idle(env)
    await _until(lambda: _revoked(env))
    for _ in range(20):
        await _until(lambda: True)
    await env.m.wait_idle()
    assert ASK not in _texts_into_pane(env)


async def test_rebinding_while_kept_drops_it(env: Env) -> None:
    await _held_one(env)
    await env.m.rebind("pane-1", "pane-9")
    _idle(env)
    await _until(lambda: _revoked(env))
    await env.m.wait_idle()
    assert ASK not in _texts_into_pane(env)


async def test_a_sender_taken_off_the_allowlist_while_kept_is_not_sent_for(env: Env) -> None:
    await _held_one(env)
    env.store.remove_allow("telegram", "7")
    _idle(env)
    await _until(lambda: _revoked(env))
    await env.m.wait_idle()
    assert ASK not in _texts_into_pane(env)


async def _not_sent_after_clear(env: Env) -> None:
    _idle(env)
    await _until(lambda: not env.m._prompt_held.get("pane-1"))
    for _ in range(20):  # several more watch ticks
        await _until(lambda: True)
    await env.m.wait_idle()
    assert ASK not in _texts_into_pane(env)


async def test_channels_turned_off_while_kept_is_not_sent(env: Env) -> None:
    await _held_one(env)
    await env.m.set_global_enabled(False)
    await _not_sent_after_clear(env)


async def test_the_bot_removed_while_kept_is_not_sent(env: Env) -> None:
    await _held_one(env)
    await env.m.remove("telegram", "default")
    await _not_sent_after_clear(env)


async def test_the_bot_turned_off_while_kept_is_not_sent(env: Env) -> None:
    # Its binding stays; only the bot stops.
    await _held_one(env)
    await env.m.set_enabled("telegram", False)
    await _not_sent_after_clear(env)


@pytest.mark.parametrize("paused_at", ["reading the language", "telling what expired"])
async def test_a_new_message_during_a_look_at_what_waits_sends_nothing_twice(clocked, paused_at: str) -> None:
    env, clock = clocked
    env.fake.kind = "permission"
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "awaiting"}
    await env.inbound("old")
    clock.t += held.HELD_TTL_S - 10
    await env.inbound("waiting")
    paused, go_on = asyncio.Event(), asyncio.Event()
    lang, tell = env.m._lang, env.m._tell_held

    async def pause() -> None:
        if asyncio.current_task().get_coro().__name__ == "_watch_held" and not paused.is_set():  # type: ignore[union-attr]
            paused.set()
            await go_on.wait()

    async def slow_lang() -> str:
        if paused_at == "reading the language":
            await pause()
        return await lang()

    async def slow_tell(*a: Any, **kw: Any) -> None:
        if paused_at == "telling what expired":
            await pause()
        await tell(*a, **kw)

    env.m._lang, env.m._tell_held = slow_lang, slow_tell  # type: ignore[method-assign]
    clock.t += 11  # "old" is past its time, "waiting" is not
    await asyncio.wait_for(paused.wait(), 3)
    _idle(env)
    await env.inbound("new")
    assert _texts_into_pane(env) == ["waiting", "new"]
    go_on.set()
    await _until(lambda: "pane-1" not in env.m._held_watching)
    await env.m.wait_idle()
    assert _texts_into_pane(env) == ["waiting", "new"]
    assert sum(t.startswith("⌛") and "old" in t for t in env.tg.texts()) == 1


async def test_what_comes_while_the_chat_is_told_the_last_expired_is_still_watched(clocked) -> None:
    env, clock = clocked
    env.fake.kind = "permission"
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "awaiting"}
    await env.inbound("old")
    tell = env.m._tell_held

    async def and_another_comes(*a: Any, **kw: Any) -> None:
        env.m._tell_held = tell  # type: ignore[method-assign]
        await env.inbound("next")
        await tell(*a, **kw)

    env.m._tell_held = and_another_comes  # type: ignore[method-assign]
    clock.t += held.HELD_TTL_S + 1
    await _until(lambda: any(t.startswith("⌛") for t in env.tg.texts()))
    _idle(env)
    await _until(lambda: _texts_into_pane(env) == ["next"])


@pytest.mark.parametrize("revoked", ["unbound", "sender", "bot", ""])
async def test_what_went_behind_is_checked_again_when_its_turn_comes(
    env: Env, monkeypatch: pytest.MonkeyPatch, revoked: str) -> None:
    monkeypatch.setattr(mgr_mod, "AWAITING_PROBE_EVERY_S", 5.0)
    env.fake.kind = "permission"
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "awaiting"}
    await env.inbound(ASK)
    seams, reached, go_on = env.m._seams, asyncio.Event(), asyncio.Event()

    async def slow(*a: Any, **kw: Any) -> dict[str, Any]:
        reached.set()
        await go_on.wait()
        return await seams.deliver(*a, **kw)

    env.m._seams = dataclasses.replace(seams, deliver=slow)
    _idle(env)
    await env.inbound("new", wait=False)
    await asyncio.wait_for(reached.wait(), 3)
    assert len(env.m._going_in["pane-1"]) == 2  # ASK on its way in, "new" behind it
    if revoked == "unbound":
        env.store.unbind("pane-1")
    elif revoked == "sender":
        env.store.remove_allow("telegram", "7")
    elif revoked == "bot":
        monkeypatch.setattr(env.m, "_bot_on", lambda _msg: False)
    go_on.set()
    await env.m.wait_idle()
    assert _texts_into_pane(env) == ([ASK] if revoked else [ASK, "new"])
    assert any("不再連接" in t and "new" in t for t in env.tg.texts()) == bool(revoked)
