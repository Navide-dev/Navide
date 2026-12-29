"""Conversations a pane could be on instead of its own: what is newer, what the
user can switch to, and the user's answer. Every transcript here is made up."""

from __future__ import annotations

import asyncio
import json
import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import app as app_module
from agent_team_backend import newer_sessions
from agent_team_backend.projects import ProjectStore

from .test_copied_session_claim import NEW, NEWER, OLD, _detected, _reopen, _rpc, _turn_end, world  # noqa: F401 - fixture

T1, T2, T3, T4 = (f"2026-03-0{d}T10:00:00.000Z" for d in range(1, 5))


async def _list(w) -> list[dict[str, Any]]:
    return (await _rpc("workspace.newer_sessions", {"workspace_path": str(w.ws)}))["panes"]


async def _others(w, pane_id: str = "pw") -> dict[str, Any]:
    return await _rpc("pane.other_sessions", {"workspace_path": str(w.ws), "pane_id": pane_id})


async def _text(w, sid: str, pane_id: str = "pw") -> str:
    return (await _rpc("pane.session_last_text", {"workspace_path": str(w.ws), "pane_id": pane_id, "session_id": sid}))["text"]


async def _choose(w, sid: str, *over: str, pane_id: str = "pw") -> dict[str, Any]:
    return await _rpc("pane.choose_session", {
        "workspace_path": str(w.ws), "pane_id": pane_id, "session_id": sid, "over": list(over)})


def _reply(path: Path, at: str, *blocks: dict[str, Any], kind: str = "assistant") -> None:
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": kind, "timestamp": at, "message": {"content": list(blocks)}}) + "\n")


async def _ends_a_turn(w, path: Path) -> None:
    await app_module._on_log_activity(_turn_end(w, path, path.stem))
    await asyncio.gather(*app_module._announcing)


def _ids(rows: list[dict[str, Any]]) -> list[str]:
    return [n["session_id"] for n in rows]


def _runs(monkeypatch, *pane_ids: str) -> SimpleNamespace:
    terms = {f"t{i}": SimpleNamespace(closed=False, pane_id=pane_id) for i, pane_id in enumerate(pane_ids or ("pw",))}
    monkeypatch.setattr(app_module, "_PTY_OWNERS", {tid: SimpleNamespace(terminals=terms) for tid in terms})
    return terms["t0"]


# ── what is newer ───────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_one_answer_covers_every_pane_and_reads_each_origin_once(world, monkeypatch) -> None:
    world.pane(running=False)
    world.pane("p2", "second-one", running=False)
    world.pane("p3", "third-one", running=False)
    world.transcript(OLD, said=(T1,))
    world.transcript(NEW, origin=OLD, said=(T1, T2))
    world.transcript("second-one", said=(T1,))
    world.transcript("second-copy", origin="second-one", said=(T1, T3))
    world.transcript("third-one", said=(T4,))
    reader = next(r for r in app_module._readers if r.vendor == "claude")
    asked: list[str] = []
    real = reader.forked_from
    monkeypatch.setattr(reader, "forked_from", lambda f: asked.append(Path(f).stem) or real(f))

    entries = await _list(world)

    assert {e["pane_id"]: _ids(e["newer"]) for e in entries} == {"pw": [NEW], "p2": ["second-copy"]}
    assert entries[0]["current"] == {"session_id": OLD, "last_at": T1}
    assert entries[0]["newer"] == [{"session_id": NEW, "last_at": T2, "current_went_on": False}]
    assert sorted(asked) == sorted({*asked}) and len(asked) == 5
    assert world.events == [] and world.record().session_id == OLD


@pytest.mark.asyncio
async def test_a_branch_of_a_branch_is_found_and_the_latest_comes_first(world) -> None:
    world.pane(running=False)
    world.transcript(OLD, said=(T1,))
    world.transcript(NEW, origin=OLD, said=(T1, T2))
    world.transcript(NEWER, origin=NEW, said=(T1, T2, T3))
    assert _ids((await _list(world))[0]["newer"]) == [NEWER, NEW]


@pytest.mark.asyncio
async def test_when_the_old_one_went_on_too_the_entry_says_so(world) -> None:
    world.pane(running=False)
    world.transcript(OLD, said=(T1, T2))
    world.transcript(NEW, origin=OLD, said=(T1, T3))
    entry = (await _list(world))[0]
    assert _ids(entry["newer"]) == [NEW] and entry["newer"][0]["current_went_on"] is True


@pytest.mark.asyncio
async def test_one_split_off_and_left_before_the_current_one_went_on_is_only_in_the_list_to_switch_to(world) -> None:
    """Split off, written to for a while, then the first one went on for longer."""
    world.pane()
    world.transcript(OLD, said=(T1, T4))
    path = world.transcript(NEW, origin=OLD, said=(T1, T2))
    assert await _list(world) == []
    assert (await _reopen(world))["newer"] is False
    await _ends_a_turn(world, path)
    assert [e for e in world.events if e["type"] == "session.newer_found"] == []
    others = await _others(world)
    assert others["current"] == {"session_id": OLD, "last_at": T4}
    assert others["others"] == [{"session_id": NEW, "last_at": T2, "current_went_on": True}]
    assert world.record().session_id == OLD


@pytest.mark.asyncio
async def test_held_by_another_open_pane_or_without_anything_new_is_not_listed(world) -> None:
    world.pane(running=False)
    world.pane("p2", NEW, running=False)
    world.transcript(OLD, said=(T1,))
    world.transcript(NEW, origin=OLD, said=(T1, T2))
    world.transcript(NEWER, origin=OLD, said=(T1,))
    assert await _list(world) == [] and (await _others(world))["others"] == []
    # Closed, that pane no longer keeps it.
    project = app_module.project_store.load_or_create(str(world.ws))
    next(p for p in project.panes if p.pane_id == "p2").spawn_status = "removed"
    app_module.project_store.save(project)
    assert _ids((await _list(world))[0]["newer"]) == [NEW]
    project.panes[0].spawn_status = "removed"
    app_module.project_store.save(project)
    assert await _list(world) == []


@pytest.mark.asyncio
async def test_a_transcript_that_cannot_be_read_is_left_out_and_the_rest_is_found(world) -> None:
    world.pane(running=False)
    world.transcript(OLD, said=(T1,))
    world.transcript(NEW, origin=OLD, said=(T1, T2))
    broken = world.transcript(NEWER, origin=OLD, said=(T1, T3))
    lineage, _panes = app_module._lineage(str(world.ws))
    broken.unlink()  # gone between the listing and the read
    assert lineage.newer("pw", OLD) == [NEW]
    assert _ids(lineage.report(OLD, lineage.others("pw", OLD))[1]) == [NEW]


@pytest.mark.asyncio
async def test_a_pane_nothing_came_from_costs_no_reading(world, monkeypatch) -> None:
    world.pane(running=False)
    world.transcript(OLD, said=(T1,))
    world.transcript(NEW, said=(T2,))
    read: list[Path] = []
    monkeypatch.setattr(newer_sessions, "last_message_at", lambda f: read.append(f) or "")
    assert await _list(world) == [] and read == []


@pytest.mark.asyncio
async def test_a_look_that_fails_is_not_an_answer(world, monkeypatch) -> None:
    world.pane(running=False)
    world.transcript(OLD, said=(T1,))

    def broken(_ws: str) -> None:
        raise OSError("made up")

    monkeypatch.setattr(app_module, "_lineage", broken)
    answer = await _reopen(world)
    assert (answer["exists"], answer["session_id"], answer["newer"]) == (True, OLD, None)


@pytest.mark.asyncio
async def test_one_that_cannot_be_read_may_be_the_newer_one(world, monkeypatch) -> None:
    world.pane(running=False)
    world.transcript(OLD, said=(T1,))
    locked = world.transcript(NEW)
    assert (await _reopen(world))["newer"] is False
    assert (await _rpc("workspace.newer_sessions", {"workspace_path": str(world.ws)}))["unreadable"] is False
    access = app_module.os.access
    monkeypatch.setattr(app_module.os, "access", lambda p, *a, **k: Path(p) != locked and access(p, *a, **k))
    assert (await _reopen(world))["newer"] is None
    asked = {"workspace_path": str(world.ws)}
    assert await _rpc("workspace.newer_sessions", asked) == {"panes": [], "unreadable": True}
    world.transcript(NEWER, origin=OLD, said=(T1, T2))
    assert (await _reopen(world))["newer"] is True


@pytest.mark.asyncio
async def test_two_panes_marked_on_one_session_are_both_told_of_its_copy(world) -> None:
    for pane_id in ("pw", "p2"):
        world.pane(pane_id, running=False)
        world.mark(pane_id)
    world.transcript(OLD, said=(T1,))
    world.transcript(NEW, origin=OLD)
    for pane_id in ("pw", "p2"):
        answer = await _reopen(world, pane_id)
        assert (answer["session_id"], answer["newer"]) == (OLD, True)
    assert _detected(world) == []


@pytest.mark.asyncio
async def test_turn_ends_of_conversations_nobody_holds_do_not_pile_up(world, monkeypatch) -> None:
    monkeypatch.setattr(app_module, "_UNOWNED_TURN_ENDS_MAX", 2)
    world.pane()
    world.mark()
    sids = [f"{i}" * 8 + "-0000-4000-8000-000000000000" for i in (1, 2, 3)]
    for sid in sids:
        await _ends_a_turn(world, world.transcript(sid, said=(T1,)))
    assert list(app_module._unowned_turn_ends) == sids[1:]


# ── every conversation to switch to, and how each ends ──────────────────────

@pytest.mark.asyncio
async def test_the_list_has_older_ones_those_passed_over_and_the_one_left(world) -> None:
    world.pane(running=False)
    world.transcript(OLD, said=(T1,))
    world.transcript(NEW, origin=OLD, said=(T1, T2))
    world.transcript(NEWER, origin=NEW, said=(T1, T2, T3))
    await _choose(world, OLD, NEW, NEWER)  # stay
    assert await _list(world) == [] and _ids((await _others(world))["others"]) == [NEWER, NEW]
    await _choose(world, NEWER)
    assert _ids((await _others(world))["others"]) == [OLD]  # NEW says nothing NEWER does not
    assert await _others(world, "gone") == {}


@pytest.mark.asyncio
async def test_the_last_words_are_short_only_of_this_pane_s_conversations_and_never_logged(world, caplog) -> None:
    caplog.set_level("DEBUG")
    world.pane(running=False)
    world.pane("p2", "second-one", running=False)
    world.transcript(OLD, said=(T1,))
    copy = world.transcript(NEW, origin=OLD, said=(T1,))
    _reply(copy, T2, {"type": "text", "text": "The fern \u8568 is\n watered. " + "x" * 80})
    _reply(copy, T3, {"type": "tool_use", "name": "Read", "input": {}})
    _reply(copy, T4, {"type": "tool_result", "content": "a pot"}, kind="user")
    _reply(world.transcript("second-one", said=(T1,)), T2, {"type": "text", "text": "Another fern."})

    text = await _text(world, NEW)
    assert text.startswith("The fern \u8568 is watered. x") and len(text) == 40
    assert await _text(world, OLD) == ""  # nothing said by Claude there
    assert await _text(world, "second-one") == "" and await _text(world, NEW, "gone") == ""
    assert await _text(world, "second-one", "p2") == "Another fern."
    assert "fern" not in json.dumps([await _list(world), await _others(world)]) and "fern" not in caplog.text


@pytest.mark.asyncio
async def test_the_last_words_are_found_without_comparing_what_the_conversations_say(world, monkeypatch) -> None:
    world.pane(running=False)
    for sid, origin, at in ((OLD, None, T1), (NEW, OLD, T2), (NEWER, NEW, T3)):
        _reply(world.transcript(sid, origin=origin, said=(T1,)), at, {"type": "text", "text": f"Fern {at[8:10]}"})
    with monkeypatch.context() as patched:
        patched.setattr(newer_sessions, "_says", lambda *_a: pytest.fail("a whole transcript was read"))
        patched.setattr(newer_sessions, "last_message_at", lambda *_a: pytest.fail("a transcript was dated"))
        assert [await _text(world, s) for s in (OLD, NEW, NEWER)] == ["Fern 01", "Fern 02", "Fern 03"]
    # Those passed over, and the one left, can still be asked for.
    await _choose(world, OLD, NEW, NEWER)
    assert await _text(world, NEW) == "Fern 02"
    await _choose(world, NEWER)
    assert await _text(world, OLD) == "Fern 01"


# ── the user's answer ───────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_staying_is_remembered_for_that_pair_and_only_for_it(world) -> None:
    world.pane(running=False)
    world.transcript(OLD, said=(T1,))
    world.transcript(NEW, origin=OLD, said=(T1, T2))
    assert await _choose(world, OLD, NEW) == {"ok": True, "reason": "", "restart_needed": False}
    assert await _list(world) == [] and world.record().session_id == OLD
    # Nor when it is reopened, however much the other one says.
    world.transcript(NEW, origin=OLD, said=(T1, T2, T3))
    assert await _list(world) == [] and (await _reopen(world))["newer"] is False
    # Another conversation is another question, and only about that one.
    world.transcript(NEWER, origin=OLD, said=(T1, T4))
    assert _ids((await _list(world))[0]["newer"]) == [NEWER]


@pytest.mark.asyncio
async def test_going_on_in_the_newer_one_can_be_taken_back(world) -> None:
    world.pane(running=False)
    world.transcript(OLD, said=(T1,))
    world.transcript(NEW, origin=OLD, said=(T1, T2))
    assert await _choose(world, NEW) == {"ok": True, "reason": "", "restart_needed": False}
    assert (world.record().session_id, world.record().moved_from) == (NEW, OLD)
    assert _detected(world) == [("pw", NEW)] and await _list(world) == []

    assert (await _choose(world, OLD))["ok"] is True
    assert (world.record().session_id, world.record().moved_from) == (OLD, NEW)
    assert await _list(world) == []  # not asked again about the one just left


@pytest.mark.asyncio
async def test_a_choice_for_a_running_pane_waits_for_it_to_be_opened_again(world, monkeypatch) -> None:
    world.pane()
    world.transcript(OLD, said=(T1,))
    world.transcript(NEW, origin=OLD, said=(T1, T2))
    term = _runs(monkeypatch)
    assert await _choose(world, NEW) == {"ok": True, "reason": "", "restart_needed": True}
    assert world.record().session_id == OLD and world.events == []
    # Neither offered again nor moved under its CLI while it waits.
    assert await _list(world) == [] and (await _reopen(world))["session_id"] == OLD
    # The app is closed and started again: the choice is still there, and taken.
    monkeypatch.setattr(app_module, "project_store", ProjectStore())
    saved = app_module.project_store.peek(str(world.ws)).to_dict()["panes"][0]
    assert (saved["session_id"], saved["chosen_session"]) == (OLD, NEW)
    term.closed = True
    answer = await _reopen(world)
    assert (answer["exists"], answer["session_id"], answer["newer"]) == (True, NEW, False)
    assert world.record().session_id == NEW and _detected(world) == [("pw", NEW)]
    assert "chosen_session" not in app_module.project_store.peek(str(world.ws)).to_dict()["panes"][0]


@pytest.mark.asyncio
async def test_a_waiting_choice_is_dropped_by_staying_and_not_taken_from_another_pane(world, monkeypatch) -> None:
    world.pane()
    world.transcript(OLD, said=(T1,))
    world.transcript(NEW, origin=OLD, said=(T1, T2))
    term = _runs(monkeypatch)
    await _choose(world, NEW)
    world.pane("p2", NEW, running=False)
    term.closed = True
    assert (await _reopen(world))["session_id"] == OLD
    assert (await _choose(world, OLD))["ok"] is True
    assert world.record().chosen_session == "" and _detected(world) == []


@pytest.mark.asyncio
async def test_two_running_panes_cannot_both_choose_the_same_one(world, monkeypatch) -> None:
    world.pane()
    world.pane("p2", NEWER)
    world.transcript(OLD, said=(T1,))
    world.transcript(NEWER, origin=OLD, said=(T1, T2))
    world.transcript(NEW, origin=OLD, said=(T1, T3))
    _runs(monkeypatch, "pw", "p2")
    assert (await _choose(world, NEW))["restart_needed"] is True
    assert (await _choose(world, NEW, pane_id="p2"))["reason"] == "held-elsewhere"
    assert NEW not in _ids((await _others(world, "p2"))["others"])
    # Given up by the first, it can be had by the second.
    await _choose(world, OLD)
    assert (await _choose(world, NEW, pane_id="p2"))["ok"] is True


@pytest.mark.asyncio
async def test_a_choice_that_cannot_be_kept_changes_nothing(world) -> None:
    world.pane(running=False)
    world.pane("p2", NEW, running=False)
    world.transcript(OLD, said=(T1,))
    world.transcript(NEW, origin=OLD, said=(T1, T2))
    before = replace(world.record())
    assert (await _choose(world, NEW))["reason"] == "held-elsewhere"
    assert (await _choose(world, "never-written"))["reason"] == "no-session"
    assert (await _choose(world, OLD, pane_id="gone"))["reason"] == "missing-pane"
    assert world.record() == before


# ── /branch and what nobody announced ───────────────────────────────────────

@pytest.mark.asyncio
async def test_a_branch_ending_a_turn_is_announced_and_moves_nothing(world, monkeypatch) -> None:
    world.pane()
    world.transcript(OLD, said=(T1,))
    path = world.transcript(NEW, origin=OLD, said=(T1, T2))
    await _ends_a_turn(world, path)
    found = [e["payload"] for e in world.events if e["type"] == "session.newer_found"]
    assert [(e["pane_id"], e["current"]["session_id"], _ids(e["newer"])) for e in found] == [("pw", OLD, [NEW])]
    assert world.record().session_id == OLD
    # Asked again while its CLI runs, it is said again and still not followed.
    _runs(monkeypatch)
    answer = await _reopen(world)
    assert (answer["session_id"], answer["newer"]) == (OLD, True)

    world.events.clear()
    assert (await _choose(world, OLD, NEW))["ok"] is True
    await _ends_a_turn(world, path)
    assert [e for e in world.events if e["type"] == "session.newer_found"] == []


@pytest.mark.asyncio
async def test_the_events_of_other_panes_do_not_wait_for_that_look(world, monkeypatch) -> None:
    world.pane()
    world.transcript(OLD, said=(T1,))
    path = world.transcript(NEW, origin=OLD, said=(T1, T2))
    done = threading.Event()
    monkeypatch.setattr(app_module, "_newer_sessions", lambda _ws: done.wait(20) and [])
    try:
        await asyncio.wait_for(app_module._on_log_activity(_turn_end(world, path, NEW)), 5)
        assert len(app_module._announcing) == 1
    finally:
        done.set()
    await asyncio.gather(*app_module._announcing)


@pytest.mark.asyncio
async def test_a_conversation_that_came_from_nowhere_is_not_announced(world) -> None:
    world.pane()
    world.transcript(OLD, said=(T1,))
    path = world.transcript(NEW, said=(T2,))
    await _ends_a_turn(world, path)
    assert [e for e in world.events if e["type"] == "session.newer_found"] == []


def test_the_record_carries_the_fields_only_when_set(world) -> None:
    world.pane(running=False)
    store = app_module.project_store
    saved = store.peek(str(world.ws)).to_dict()["panes"][0]
    assert not {"kept_over", "moved_from", "chosen_session"} & set(saved)
    assert store.choose_pane_session(str(world.ws), pane_id="pw", session_id=NEW, over=[]) is True
    assert world.record().kept_over == {NEW: [OLD]} and world.record().moved_from == OLD


def test_nothing_is_said_of_a_file_that_is_gone(tmp_path: Path) -> None:
    assert newer_sessions.last_text(tmp_path / "gone.jsonl") == ""


# ── the only newer one is gone on in by itself, once the pane is opened again ──

@pytest.mark.asyncio
async def test_the_only_newer_one_is_gone_on_in_and_can_be_left_again(world) -> None:
    world.pane(running=False)
    old = world.transcript(OLD, said=(T1, T2))
    world.transcript(NEW, origin=OLD, said=(T1, T2, T3))
    answer = await _reopen(world)
    assert (answer["exists"], answer["session_id"], answer["newer"]) == (True, NEW, False)
    assert (world.record().session_id, world.record().moved_from) == (NEW, OLD)
    assert _detected(world) == [("pw", NEW)] and await _list(world) == []
    # The one it was on is still there, listed, and can be had back for good.
    assert old.exists() and _ids((await _others(world))["others"]) == [OLD]
    assert (await _choose(world, OLD))["ok"] is True
    answer = await _reopen(world)
    assert (answer["session_id"], answer["newer"]) == (OLD, False)


@pytest.mark.parametrize("origin", [OLD, NEW])
@pytest.mark.asyncio
async def test_of_several_the_last_one_that_has_all_the_others_say_is_gone_on_in(world, origin) -> None:
    """Copied at one switch after another, with a version that did not follow."""
    world.pane(running=False)
    world.transcript(OLD, said=(T1,))
    world.transcript(NEW, origin=OLD, said=(T1, T2))
    world.transcript(NEWER, origin=origin, said=(T1, T2, T3))
    answer = await _reopen(world)
    assert (answer["session_id"], answer["newer"]) == (NEWER, False)
    assert world.record().session_id == NEWER and _detected(world) == [("pw", NEWER)]


@pytest.mark.asyncio
@pytest.mark.parametrize("running", [False, True])
async def test_a_pane_asked_for_as_it_is_stays_and_is_told_of_the_newer_one(world, monkeypatch, running) -> None:
    world.pane(running=running)
    if running:
        _runs(monkeypatch)
    world.transcript(OLD, said=(T1, T2))
    world.transcript(NEW, origin=OLD, said=(T1, T2, T3))
    answer = await _reopen(world, stay=True)
    assert (answer["exists"], answer["session_id"], answer["newer"], answer["follows"]) == (True, OLD, True, False)
    assert (world.record().session_id, world.record().moved_from, _detected(world)) == (OLD, "", [])


@pytest.mark.asyncio
async def test_a_running_pane_is_told_it_goes_on_there_once_stopped_and_then_does(world, monkeypatch) -> None:
    world.pane()
    term = _runs(monkeypatch)
    world.transcript(OLD, said=(T1, T2))
    world.transcript(NEW, origin=OLD, said=(T1, T2, T3))
    answer = await _reopen(world)
    assert (answer["session_id"], answer["newer"], answer["follows"]) == (OLD, True, True)
    assert [e["follows"] for e in await _list(world)] == [True]
    # Only told: nothing is moved, or kept for its next start, under a running CLI.
    assert (world.record().session_id, world.record().next_session, _detected(world)) == (OLD, "", [])
    term.closed = True
    answer = await _reopen(world)
    assert (answer["exists"], answer["session_id"], answer["newer"], answer["follows"]) == (True, NEW, False, False)
    assert (world.record().session_id, world.record().moved_from) == (NEW, OLD)


@pytest.mark.asyncio
async def test_what_changed_before_the_cli_stopped_is_looked_at_again(world, monkeypatch) -> None:
    world.pane()
    term = _runs(monkeypatch)
    world.transcript(OLD, said=(T1,))
    world.transcript(NEW, origin=OLD, said=(T1, T2))
    assert (await _reopen(world))["follows"] is True
    world.transcript(OLD, said=(T1, T3))  # its last words, as it was being stopped
    world.transcript(NEW, origin=OLD, said=(T1, T4))
    term.closed = True
    answer = await _reopen(world)
    assert (answer["session_id"], answer["newer"], answer["follows"]) == (OLD, True, False)
    assert world.record().session_id == OLD


@pytest.mark.parametrize("case", ["both went on", "two newer", "no origin", "one cannot be read", "own says nothing"])
@pytest.mark.parametrize("running", [False, True])
@pytest.mark.asyncio
async def test_anything_less_certain_is_left_to_the_user(world, monkeypatch, case, running) -> None:
    world.pane(running=False)
    if running:
        _runs(monkeypatch)
    world.transcript(OLD, said=(T1, T2), headers_only=case == "own says nothing")
    world.transcript(NEW, origin=None if case == "no origin" else OLD,
                     said=(T1, T3) if case == "both went on" else (T1, T2, T3))
    if case == "two newer":
        world.transcript(NEWER, origin=OLD, said=(T1, T2, T4))
    if case == "one cannot be read":
        locked, access = world.transcript(NEWER), app_module.os.access
        monkeypatch.setattr(app_module.os, "access", lambda p, *a, **k: Path(p) != locked and access(p, *a, **k))
    answer = await _reopen(world)
    # Without an origin it cannot be known to belong here at all.
    assert (answer["session_id"], answer["newer"], answer["follows"]) == (OLD, case != "no origin", False)
    assert not any(e["follows"] for e in await _list(world))
    assert world.record().session_id == OLD and world.record().next_session == "" and _detected(world) == []


@pytest.mark.parametrize("case", ["it took too long", "it was opened meanwhile"])
@pytest.mark.asyncio
async def test_a_pane_its_window_opened_meanwhile_is_not_moved_nor_at_its_next_start(world, monkeypatch, case) -> None:
    world.pane(running=False)
    world.transcript(OLD, said=(T1,))
    world.transcript(NEW, origin=OLD, said=(T1, T2))
    look = app_module._lineage
    if case == "it took too long":
        monkeypatch.setattr(app_module, "_FOLLOW_WITHIN_S", 0.0)
    else:
        monkeypatch.setattr(app_module, "_lineage", lambda ws: (_runs(monkeypatch), look(ws))[1])
    answer = await _reopen(world)
    assert (answer["session_id"], answer["newer"]) == (OLD, True)
    assert (world.record().session_id, world.record().next_session, _detected(world)) == (OLD, "", [])
    # The user goes on in the old one: at its next start both have something new.
    world.transcript(OLD, said=(T1, T3))
    world.transcript(NEW, origin=OLD, said=(T1, T4))
    monkeypatch.setattr(app_module, "_lineage", look)
    monkeypatch.setattr(app_module, "_PTY_OWNERS", {})
    monkeypatch.setattr(app_module, "_FOLLOW_WITHIN_S", 60.0)
    answer = await _reopen(world)
    assert (answer["session_id"], answer["newer"]) == (OLD, True)


@pytest.mark.asyncio
async def test_a_pane_recorded_on_the_old_one_after_it_was_moved_is_not_moved_again_unasked(world) -> None:
    """The window gave up waiting just before the answer, and opened the old one."""
    world.pane(running=False)
    world.transcript(OLD, said=(T1,))
    world.transcript(NEW, origin=OLD, said=(T1, T2))
    assert (await _reopen(world))["session_id"] == NEW
    app_module.project_store.record_detected_session(str(world.ws), pane_id="pw", session_id=OLD)
    assert world.record().next_session == ""
    world.transcript(OLD, said=(T1, T3))
    world.transcript(NEW, origin=OLD, said=(T1, T4))
    answer = await _reopen(world)
    assert (answer["session_id"], answer["newer"]) == (OLD, True)
    assert [_ids(e["newer"]) for e in await _list(world)] == [[NEW]]


@pytest.mark.asyncio
async def test_the_conversation_of_a_pane_since_closed_is_only_offered(world) -> None:
    world.pane(running=False)
    world.pane("closed", NEW, running=False)
    project = app_module.project_store.load_or_create(str(world.ws))
    next(p for p in project.panes if p.pane_id == "closed").spawn_status = "removed"
    app_module.project_store.save(project)
    world.transcript(OLD, said=(T1,))
    world.transcript(NEW, origin=OLD, said=(T1, T2))
    answer = await _reopen(world)
    assert (answer["session_id"], answer["newer"]) == (OLD, True)
    assert (await _choose(world, NEW))["ok"] is True  # the user still can


@pytest.mark.parametrize("closed, origin", [(True, NEW), (True, OLD), (False, OLD)])
@pytest.mark.asyncio
async def test_what_went_on_from_another_panes_conversation_is_only_offered(world, closed, origin) -> None:
    """That pane branched off this one; its own was copied and its record did not follow.
    A copy of a copy may name the first conversation."""
    world.pane(running=False)
    world.pane("other", NEW, running=False)
    if closed:
        project = app_module.project_store.load_or_create(str(world.ws))
        next(p for p in project.panes if p.pane_id == "other").spawn_status = "removed"
        app_module.project_store.save(project)
    world.transcript(OLD, said=(T1,))
    world.transcript(NEW, origin=OLD, said=(T1, T2))
    world.transcript(NEWER, origin=origin, said=(T1, T2, T3))
    answer = await _reopen(world)
    assert (answer["session_id"], answer["newer"]) == (OLD, True)
    assert world.record().session_id == OLD and _detected(world) == []


@pytest.mark.asyncio
async def test_of_two_panes_on_one_conversation_neither_takes_it(world, monkeypatch) -> None:
    monkeypatch.setattr(app_module, "_following", asyncio.Lock())  # one per test loop
    world.pane(running=False)
    world.pane("p2", OLD, running=False)
    world.transcript(OLD, said=(T1,))
    world.transcript(NEW, origin=OLD, said=(T1, T2))
    for answer in await asyncio.gather(_reopen(world), _reopen(world, "p2")):
        assert (answer["session_id"], answer["newer"]) == (OLD, True)
    assert [e["follows"] for e in await _list(world)] == [False, False]
    assert _detected(world) == []


@pytest.mark.asyncio
async def test_two_panes_of_one_family_asking_at_once_do_not_both_take_it(world, monkeypatch) -> None:
    monkeypatch.setattr(app_module, "_following", asyncio.Lock())  # one per test loop
    world.pane(running=False)
    world.pane("p2", "sibling", running=False)
    world.transcript(OLD, said=(T1,))
    world.transcript("sibling", origin=OLD, said=(T1,))
    world.transcript(NEW, origin=OLD, said=(T1, T2))
    await asyncio.gather(_reopen(world), _reopen(world, "p2", "sibling"))
    assert [world.record(p).session_id for p in ("pw", "p2")].count(NEW) == 1
    assert [world.record(p).next_session for p in ("pw", "p2")] == ["", ""]


@pytest.mark.parametrize("last", ["the one copied", "the one that follows", "the one that follows, after a pick"])
@pytest.mark.asyncio
async def test_what_went_to_another_pane_while_it_was_looked_for_is_left_to_it(world, monkeypatch, last) -> None:
    """Both look before either moves: "p2" branched off and has said nothing of its own."""
    monkeypatch.setattr(app_module, "_following", asyncio.Lock())  # one per test loop
    world.pane(running=False)
    world.pane("p2", "sibling", running=False)
    world.transcript(OLD, said=(T1,))
    world.transcript("sibling", origin=OLD, said=(T1,))
    if last != "the one that follows, after a pick":
        assert world.mark()
    world.transcript(NEW, origin=OLD, said=(T1, T2))
    asks = {"p2": lambda: _reopen(world, "p2", "sibling"), "pw": lambda: _reopen(world)}
    winner, loser = ("p2", "pw") if last == "the one copied" else ("pw", "p2")
    late = asks[loser]
    if last == "the one that follows, after a pick":
        asks["pw"] = lambda: _choose(world, NEW)
    to_thread, between = asyncio.to_thread, [asks[winner]]

    async def looked(fn: Any, *args: Any, **kwargs: Any) -> Any:
        found = await to_thread(fn, *args, **kwargs)
        # The late one's own look: that of a pane that follows is the first with the lock held.
        if between and (getattr(fn, "__name__", "") == "look" if loser == "pw" else app_module._following.locked()):
            await between.pop()()
        return found

    monkeypatch.setattr(asyncio, "to_thread", looked)
    answer = await late()
    assert not between
    own = OLD if loser == "pw" else "sibling"
    assert (world.record(winner).session_id, world.record(loser).session_id) == (NEW, own)
    assert answer["session_id"] == own and _detected(world) == [(winner, NEW)]


@pytest.mark.parametrize("running", [False, True])
@pytest.mark.asyncio
async def test_another_panes_copy_is_not_said_to_be_gone_on_in(world, monkeypatch, running) -> None:
    world.pane(running=False)
    world.pane("other", NEW, running=False)
    if running:
        _runs(monkeypatch)
    world.transcript(OLD, said=(T1,))
    world.transcript(NEW, origin=OLD, said=(T1, T2))
    world.transcript(NEWER, origin=OLD, said=(T1, T2, T3))
    answer = await _reopen(world)
    assert (answer["session_id"], answer["newer"], answer["follows"]) == (OLD, True, False)
    assert not any(e["follows"] for e in await _list(world) if e["pane_id"] == "pw")
    assert world.record().session_id == OLD


@pytest.mark.asyncio
async def test_a_look_that_breaks_there_still_opens_the_pane(world, monkeypatch) -> None:
    world.pane(running=False)
    world.transcript(OLD, said=(T1,))
    world.transcript(NEW, origin=OLD, said=(T1, T2))

    def broken(*_a: Any, **_k: Any) -> bool:
        raise OSError("made up")

    monkeypatch.setattr(app_module.project_store, "choose_pane_session", broken)
    answer = await _reopen(world)
    assert (answer["exists"], answer["session_id"], answer["newer"]) == (True, OLD, True)
