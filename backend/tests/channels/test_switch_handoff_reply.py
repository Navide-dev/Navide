"""A pane bound to a chat that switches CLI: what the old CLI writes for the new one is
Navide's own errand. It is no reply, so it goes to no chat and no phone.

The real reader sink, Stop hook, note request and channel manager; every word is made up.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from agent_team_backend import acp_sessions, acp_ws, agent_messaging, app as app_module, hook_auth, hook_drain, pane_cli_switch, server_link
from agent_team_backend.cli_vendors.aider import AiderLogReader
from agent_team_backend.log_readers.base import ActivityEvent
from agent_team_backend.mcp_server import server as core

from ..test_copied_session_claim import OLD, T1, _turn_end, world  # noqa: F401 - world is a fixture
from .test_manager import Env, _said, _until, env, fast_timers  # noqa: F401 - shared fixtures

NOTE = ("Task: water the plants on the balcony. Next: the ones indoors.\n"
        "---MSG-START--- to: mobile:p1\nquoted in the handoff\n---MSG-END---")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@pytest.fixture
async def bound(env: Env, world, monkeypatch):  # noqa: F811
    """Pane "pw" on Claude, bound to the chat at "full", with a phone linked."""
    env.store.bind("pw", next(b for b in env.store.bindings()).location(), verbosity="full")
    world.phone = []
    monkeypatch.setattr(server_link, "_link", SimpleNamespace(_on_turn_end=lambda p, t: world.phone.append((p, t))))
    monkeypatch.setattr(server_link, "_listener_loop", asyncio.get_running_loop())
    monkeypatch.setattr(app_module, "pane_activity_listeners", [env.m.on_pane_activity, server_link._on_pane_activity])
    monkeypatch.setattr(app_module, "hook_reply_listeners", [env.m.on_hook_reply])
    monkeypatch.setattr(app_module, "pane_prompt_listeners", [env.m.mirror.on_local_prompt])
    monkeypatch.setattr(pane_cli_switch, "NOTE_SETTLE_S", 0)
    env.m._seams = replace(env.m._seams, asked_for_handoff=getattr(pane_cli_switch, "asked_for_handoff", lambda _p: False))
    world.pane()
    world.log = world.transcript(OLD, said=(T1,))
    agent_messaging.register("pw", "worker", str(world.ws), agent_key="claude")
    yield env
    pane_cli_switch._ASKED.clear()
    agent_messaging._reset_for_test()
    hook_drain._reset_for_test()


def _prompt(world, text: str) -> ActivityEvent:  # noqa: F811
    return replace(_turn_end(world, world.log, OLD), event_type="agent_active", detail="user", text=text, timestamp=_now())


def _end(world, text: str) -> ActivityEvent:  # noqa: F811
    return replace(_turn_end(world, world.log, OLD), text=text, timestamp=_now())


def _hook(world, kind: str, **body) -> None:  # noqa: F811
    client = TestClient(app_module.app, base_url="http://127.0.0.1")
    resp = client.post("/hooks/claude", json={
        "session_id": OLD, "cwd": str(world.ws), "transcript_path": str(world.log), **body,
    }, headers={hook_auth.HEADER: hook_auth.token(), "X-Agent-Team-Event": kind})
    assert resp.status_code == 200


def _ends(world) -> list[bool]:  # noqa: F811
    """What the window was told of each turn end: whether it is the handoff."""
    return [bool(e["payload"].get("handoff")) for e in world.events
            if e["type"] == "agent.activity" and e["payload"]["event_type"] == "turn_complete"]


def _stop(world) -> None:  # noqa: F811
    _hook(world, "stop", last_assistant_message=NOTE)


async def _asked(world, monkeypatch, turn, sent: str = "", pane_id: str = "pw", agent_key: str = "claude") -> tuple[str, str]:  # noqa: F811
    """request_note, with ``turn(prompt)`` as what the old CLI does while it is waited for;
    ``sent``: the request does not get to it, and how."""
    async def status(*_a, **_k):
        return {"ok": True, "result": {"status": "running" if sent == "busy" else "idle"}}

    async def send_and_wait(_to, text, _ctx, **_k):
        if sent == "raised":
            raise RuntimeError("no window")
        if sent == "refused":
            return {"ok": False, "error": "no such pane"}
        if sent == "failed":
            return {"ok": True, "source": "not_delivered", "delivery_status": "failed", "msg_key": "k"}
        await turn(f"[Navide MSG] from: Navide\n{text}")
        last = app_module.pane_activity("pw") or {}
        return {"ok": True, "source": "turn_complete", "last_activity": {"text": last.get("text", "")}}

    monkeypatch.setattr(core, "_ui_request", status)
    monkeypatch.setattr(core, "cli_send_and_wait", send_and_wait)
    pane = SimpleNamespace(pane_id=pane_id, workspace_path=str(world.ws), agent_key=agent_key, name="worker")
    return await pane_cli_switch.request_note(pane, "Codex", asyncio.Event())


@pytest.mark.parametrize("first", ["the log", "the hook"])
async def test_the_handoff_the_old_cli_writes_reaches_no_chat_and_no_phone(bound: Env, world, monkeypatch, first) -> None:  # noqa: F811
    async def turn(prompt: str) -> None:
        if first == "the hook":
            await asyncio.to_thread(_stop, world)
        await app_module._on_log_activity(_prompt(world, prompt))
        await app_module._on_log_activity(_end(world, NOTE))
        if first == "the log":
            await asyncio.to_thread(_stop, world)

    assert await _asked(world, monkeypatch, turn) == (NOTE.strip(), "")  # the switch still gets it
    await asyncio.sleep(0.1)
    assert not _said(bound, "water the plants") and world.phone == []
    assert _ends(world) == [True, True]  # the window, too, is told what it is: no sound, no notification
    assert "water the plants" not in bound.m._last_turn_text.get("pw", "")  # nor does /status show it

    # The switch did not happen: what the pane says next is told as ever.
    await app_module._on_log_activity(_prompt(world, "and the ones in the kitchen?"))
    await app_module._on_log_activity(_end(world, "watered in the kitchen too"))
    await _until(lambda: _said(bound, "watered in the kitchen too"))
    assert _ends(world)[2:] == [False]


async def test_a_message_sent_from_the_chat_meanwhile_is_answered_with_its_own_reply(bound: Env, world, monkeypatch) -> None:  # noqa: F811
    async def turn(prompt: str) -> None:
        await app_module._on_log_activity(_prompt(world, prompt))
        await bound.inbound("is it raining?")
        bound.fake.verdicts["k1"] = {"status": "delivered"}
        await _until(lambda: (p := bound.m._pending.get("pw")) is not None and p.armed_at is not None)
        await asyncio.sleep(0.02)
        await asyncio.to_thread(_stop, world)
        await app_module._on_log_activity(_end(world, NOTE))

    await _asked(world, monkeypatch, turn)
    await asyncio.sleep(0.05)
    assert not _said(bound, "water the plants")
    await app_module._on_log_activity(_prompt(world, "[Navide MSG] from: telegram:alice\nis it raining?"))
    await app_module._on_log_activity(_end(world, "it is dry"))
    await _until(lambda: _said(bound, "it is dry"))
    assert "alice" in next(t for t in bound.tg.texts() if "it is dry" in t)


async def test_the_end_of_an_earlier_turn_read_late_is_still_told(bound: Env, world, monkeypatch) -> None:  # noqa: F811
    async def turn(prompt: str) -> None:
        await app_module._on_log_activity(earlier)  # the reader was behind
        await app_module._on_log_activity(_prompt(world, prompt))
        await app_module._on_log_activity(_end(world, NOTE))

    earlier = _end(world, "all of them are potted")
    await asyncio.sleep(0.02)
    await _asked(world, monkeypatch, turn)
    await _until(lambda: _said(bound, "all of them are potted"))
    await asyncio.sleep(0.1)
    assert not _said(bound, "water the plants")


async def test_a_request_recorded_twice_is_still_the_same_turn(bound: Env, world, monkeypatch) -> None:  # noqa: F811
    """A CLI may write one prompt in two kinds of records; another prompt ends the wait as ever."""
    async def turn(prompt: str) -> None:
        await app_module._on_log_activity(_prompt(world, prompt))
        await app_module._on_log_activity(replace(_prompt(world, prompt), dedup_key="again"))
        await app_module._on_log_activity(_end(world, NOTE))

    await _asked(world, monkeypatch, turn)
    await asyncio.sleep(0.1)
    assert not _said(bound, "water the plants") and world.phone == []
    await app_module._on_log_activity(_prompt(world, "how are the roses?"))
    await app_module._on_log_activity(_end(world, "the roses are fine"))
    await _until(lambda: _said(bound, "the roses are fine"))


async def test_a_cli_whose_records_hold_no_prompt_keeps_its_handoff_too(bound: Env, world, monkeypatch) -> None:  # noqa: F811
    async def turn(_prompt_text: str) -> None:
        await app_module._on_log_activity(_end(world, NOTE))

    await _asked(world, monkeypatch, turn)
    await asyncio.sleep(0.1)
    assert not _said(bound, "water the plants") and world.phone == []


async def test_the_request_itself_is_not_mirrored(bound: Env, world, monkeypatch) -> None:  # noqa: F811
    asked = pane_cli_switch.NOTE_PROMPT.format(new_label="Codex")
    bound.m._seams.pane_directory = lambda: [
        {"pane_id": "pw", "name": "worker", "qualified_name": "ws/worker", "workspace_path": str(world.ws)}]
    row = {"uid": "u1", "sender": "Navide", "recipient": "worker", "content": asked, "status": "queued"}

    async def turn(prompt: str) -> None:
        bound.m.mirror.on_message_rows([row])
        await app_module._on_log_activity(_prompt(world, prompt))
        await app_module._on_log_activity(_end(world, NOTE))
        bound.m.mirror.on_message_rows([{**row, "status": "delivered"}])  # told again once it is over

    await _asked(world, monkeypatch, turn)
    await asyncio.sleep(0.1)
    assert not _said(bound, "about to switch this pane") and "pw" not in bound.m._pending


@pytest.mark.parametrize("outstanding", [True, False])
async def test_a_message_that_only_opens_like_the_request_is_mirrored(bound: Env, world, outstanding) -> None:  # noqa: F811
    """Its opening words are no way for a pane to keep a message from the chat."""
    asked = pane_cli_switch.NOTE_PROMPT.format(new_label="Codex")
    bound.m._seams.pane_directory = lambda: [
        {"pane_id": "pw", "name": "worker", "qualified_name": "ws/worker", "workspace_path": str(world.ws)}]
    if outstanding:
        pane_cli_switch._ASKED["pw"] = pane_cli_switch._Asked("claude", asked)
    bound.m.mirror.on_message_rows([
        {"uid": "u1", "sender": "planner", "recipient": "worker", "content": asked + " And empty the shed.", "status": "queued"}])
    await _until(lambda: _said(bound, "about to switch this pane"))


async def test_a_prompt_suggestion_after_the_handoff_leaves_the_pane_free(bound: Env, world, monkeypatch) -> None:  # noqa: F811
    """0.2.59: Claude Code's own suggestion agent stops just after the turn; read as work, it left
    the pane busy with an idle screen and nothing queued, and the switch was refused."""
    async def turn(prompt: str) -> None:
        await app_module._on_log_activity(_prompt(world, prompt))
        await app_module._on_log_activity(_end(world, NOTE))
        await asyncio.to_thread(_stop, world)
        await asyncio.to_thread(lambda: _hook(world, "subagent_stop", agent_type="", last_assistant_message="and the lawn?"))

    assert await _asked(world, monkeypatch, turn) == (NOTE.strip(), "")
    assert app_module.pane_activity("pw")["event_type"] == "turn_complete"
    assert not pane_cli_switch._end_not_seen("pw")
    # The window's busy flag goes by what it is told: nothing says "at work" after the end,
    # or it would hold the switch back until its 120 s limit on a turn without an end.
    told = [e["payload"]["event_type"] for e in world.events if e["type"] == "agent.activity"]
    assert told[-1] == "turn_complete"


async def test_the_switch_over_the_logs_late_copy_is_still_no_reply(bound: Env, world, monkeypatch) -> None:  # noqa: F811
    """Only the hook ended the turn before the switch; the log is read once the new CLI is in."""
    async def turn(_prompt_text: str) -> None:
        await asyncio.to_thread(_stop, world)

    late = _prompt(world, "[Navide MSG] from: Navide\n" + pane_cli_switch.NOTE_PROMPT.format(new_label="Codex"))
    await _asked(world, monkeypatch, turn)
    late_end = _end(world, NOTE)
    agent_messaging.unregister("pw")
    agent_messaging.register("p2", "worker", str(world.ws), agent_key="codex")
    assert agent_messaging.add_aliases("p2", ["pw"], str(world.ws)) == ["pw"]
    bound.store.bind("p2", next(b for b in bound.store.bindings()).location(), verbosity="full")
    await app_module._on_log_activity(late)
    await app_module._on_log_activity(late_end)
    await asyncio.sleep(0.1)
    assert not _said(bound, "water the plants") and world.phone == []


async def test_a_handoff_cut_short_holds_nothing_back_afterwards(bound: Env, world, monkeypatch) -> None:  # noqa: F811
    async def turn(prompt: str) -> None:
        await app_module._on_log_activity(_prompt(world, prompt))  # stopped by the user: no turn end

    await _asked(world, monkeypatch, turn)
    await app_module._on_log_activity(_prompt(world, "never mind, how are the roses?"))
    assert not pane_cli_switch.asked_for_handoff("pw")
    await app_module._on_log_activity(_end(world, "the roses are fine"))
    await _until(lambda: _said(bound, "the roses are fine"))


def _acp(world, monkeypatch, pane_id: str = "pw", conversation: str = "s1"):  # noqa: F811
    """``say(prompt, reply)``: one turn of an ACP pane, through the real service."""
    async def send_nothing(*_a) -> None: ...

    async def answer(_conversation: str, _prompt_text: str) -> str:
        session.turn_text.append(session.reply)
        return "end_turn"

    service = acp_sessions.AcpSessionService(emit=send_nothing, on_activity=acp_ws._on_activity)
    monkeypatch.setattr(service, "_note_descendants", send_nothing)
    session = acp_sessions.AcpSession(
        id=conversation, pane_id=pane_id, agent_key="claude", cwd=str(world.ws), argv=[],
        proc=SimpleNamespace(returncode=None), client=SimpleNamespace(prompt=answer), acp_session_id=conversation)

    async def say(prompt: str, reply: str) -> None:
        session.reply = reply
        await service._run_turn(session, prompt)

    return say


async def test_an_acp_panes_handoff_is_no_reply_either(bound: Env, world, monkeypatch) -> None:  # noqa: F811
    say = _acp(world, monkeypatch)

    async def turn(prompt: str) -> None:
        await say(prompt, NOTE)

    assert await _asked(world, monkeypatch, turn) == (NOTE.strip(), "")
    await asyncio.sleep(0.1)
    assert _ends(world) == [True]
    assert not _said(bound, "water the plants") and world.phone == []


@pytest.mark.parametrize("arrived", ["ended without words", "refused", "failed", "raised"])
async def test_an_acp_pane_that_wrote_no_handoff_is_heard_again(bound: Env, world, monkeypatch, arrived) -> None:  # noqa: F811
    say = _acp(world, monkeypatch)

    async def turn(prompt: str) -> None:
        if arrived == "ended without words":
            await say(prompt, "")

    if arrived == "ended without words":
        await _asked(world, monkeypatch, turn)
    else:
        await _asked(world, monkeypatch, turn, sent=arrived)
    await say("how are the roses?", "the roses are fine")
    await _until(lambda: _said(bound, "the roses are fine"))


@pytest.mark.parametrize("arrived", ["refused", "failed", "raised"])
async def test_a_request_that_did_not_arrive_leaves_a_cli_without_prompts_heard(bound: Env, world, monkeypatch, arrived) -> None:  # noqa: F811
    async def turn(_prompt_text: str) -> None: ...

    await _asked(world, monkeypatch, turn, sent=arrived)
    await app_module._on_log_activity(_end(world, "the roses are fine"))
    await _until(lambda: _said(bound, "the roses are fine"))


@pytest.mark.parametrize("records", ["acp", "a log without prompts"])
@pytest.mark.parametrize("way", ["switched", "put back"])
async def test_the_first_reply_after_switching_there_and_back_is_heard(bound: Env, world, monkeypatch, records, way) -> None:  # noqa: F811
    """The first handoff never ended: the old CLI was closed while it wrote."""
    async def never_ends(_prompt_text: str) -> None: ...

    async def moved(old: str, new: str, key: str) -> None:
        agent_messaging.unregister(old)
        agent_messaging.register(new, "worker", str(world.ws), agent_key=key)
        assert old in agent_messaging.add_aliases(new, [old], str(world.ws))
        bound.store.bind(new, next(b for b in bound.store.bindings()).location(), verbosity="full")

    await _asked(world, monkeypatch, never_ends)
    await moved("pw", "p2", "codex")
    if way == "switched":
        await _asked(world, monkeypatch, never_ends, pane_id="p2", agent_key="codex", sent="busy")
    await moved("p2", "p3", "claude")
    if way == "put back":
        await pane_cli_switch.came_back("p2", "p3", str(world.ws), "claude")
    if records == "acp":
        await _acp(world, monkeypatch, "p3", "s3")("how are the roses?", "the roses are fine")
    else:
        await app_module._on_log_activity(_end(world, "the roses are fine"))
    await _until(lambda: _said(bound, "the roses are fine"))


async def test_the_handoff_aider_writes_is_known_by_its_whole_prompt(bound: Env, world, monkeypatch) -> None:  # noqa: F811
    async def says(prompt: str, reply: str) -> None:
        with history.open("a", encoding="utf-8") as fh:
            fh.write("\n#### " + "  \n#### ".join(prompt.splitlines()) + "  \n" + reply
                     + "\n\n> Tokens: 1k sent, 20 received.  \n")
        for event in AiderLogReader().parse_activity(history, seen):
            await app_module._on_log_activity(replace(event, session_id=OLD, file_path=str(world.log)))

    history, seen = world.ws / "history.md", set()
    history.write_text("# aider chat started at 2026-12-29 10:00:00\n", encoding="utf-8")
    await _asked(world, monkeypatch, lambda prompt: says(prompt, "Task: water the plants."), agent_key="aider")
    await asyncio.sleep(0.1)
    assert not _said(bound, "water the plants")
    await says("how are the roses?", "the roses are fine")
    await _until(lambda: _said(bound, "the roses are fine"))


@pytest.mark.parametrize("asked_by", ["the chat", "the keyboard"])
@pytest.mark.parametrize("first", ["the log", "the hook"])
async def test_an_ordinary_reply_still_reaches_the_chat_and_the_phone_once(bound: Env, world, first, asked_by) -> None:  # noqa: F811
    """The same words, not asked for by a switch."""
    if asked_by == "the chat":
        await bound.inbound("what is left to do?")
        bound.fake.verdicts["k1"] = {"status": "delivered"}
        await _until(lambda: (p := bound.m._pending.get("pw")) is not None and p.armed_at is not None)
        await asyncio.sleep(0.02)
    said = "[Navide MSG] from: telegram:alice\nwhat is left to do?" if asked_by == "the chat" else "what is left to do?"
    prompt, end = _prompt(world, said), _end(world, NOTE)  # written before the hook, whenever read
    await asyncio.sleep(0.02)
    if first == "the hook":
        await asyncio.to_thread(_stop, world)
    await app_module._on_log_activity(prompt)
    await app_module._on_log_activity(end)
    if first == "the log":
        await asyncio.to_thread(_stop, world)
    await _until(lambda: _said(bound, "water the plants"))
    await asyncio.sleep(0.1)
    assert sum("water the plants" in t for t in bound.tg.texts()) == 1
    assert world.phone == [("pw", NOTE)]
    assert _ends(world) == [False, False]
