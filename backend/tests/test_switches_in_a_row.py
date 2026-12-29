"""Several account switches in a row, on made-up transcripts and accounts: whichever way
each one takes the conversation along, the pane reopens on what was said last.

``carried``: Navide appends an owner row and the session id stays.
``copied``: the CLI's own dialog, answered with a copy under a new session id."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import app as app_module
from agent_team_backend import claude_session_owner as owner

from .test_claude_session_owner import _account, _id, _last_owner, _owner_row
from .test_copied_session_claim import (  # noqa: F401 - fixture
    LATER, OLD, T1, T2, _copy_again, _detected, _reopen, _rpc, _turn_end, world,
)

FIRST_COPY, SECOND_COPY = "the-first-copy", "the-second-copy"


def _append(path: Path, row: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")


def _say(path: Path, at: str) -> None:
    _append(path, {"type": "user", "sessionId": path.stem, "timestamp": at,
                   "message": {"role": "user", "content": "water the plants"}})


def _carry(w, path: Path) -> None:
    """A switch to another personal account: the same conversation goes on there."""
    target = _account(_id())
    assert owner.adopt_for_resume(f"claude --resume {path.stem}", projects_root=w.root, identity=target) == path.stem
    assert _last_owner(path) == target["accountUuid"]


async def _asked(w, sid: str) -> tuple[str, bool | None]:
    answer = await _reopen(w, sid=sid)
    assert answer["exists"] is True
    return answer["session_id"], answer["newer"]


def _rows(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


async def _turn(w, path: Path, words: str, at: str) -> None:
    """One turn in the conversation the pane's CLI is on; its end and its text reach the pane."""
    _append(path, {"type": "assistant", "sessionId": path.stem, "cwd": str(w.ws), "timestamp": at,
                   "message": {"role": "assistant", "content": [{"type": "text", "text": words}]}})
    await app_module._on_log_activity(replace(_turn_end(w, path, path.stem), dedup_key=words, text=words))
    ended = app_module._pane_activity["pw"]
    assert (ended["event_type"], ended["text"]) == ("turn_complete", words)
    assert w.record().session_id == path.stem


@pytest.mark.parametrize("ways", [
    ("carried", "carried", "carried"),
    ("copied", "copied", "copied"),
    ("carried", "copied", "carried"),
    ("copied", "carried", "copied"),
])
@pytest.mark.asyncio
async def test_to_b_to_c_and_back_to_a_each_goes_on_after_the_last_turn(world, ways) -> None:
    a, b, c = (_account(_id()) for _ in range(3))
    world.pane()
    path = world.transcript(OLD, said=(T1,))
    _append(path, _owner_row(a, OLD))
    await _turn(world, path, "said on a", "2026-02-01T02:00:00.000Z")
    said = ["said on a"]
    for day, way, target, words in zip((2, 3, 4), ways, (b, c, a), ("said on b", "said on c", "said on a again")):
        left = path.stem
        assert await _asked(world, left) == (left, False)
        # The old CLI is stopped and one resuming that conversation takes its place.
        world.attribution.unregister_pane("pw")
        world.attribution.register_pane("pw", vendor="claude", cwd=str(world.ws), workspace_path=str(world.ws),
                                        explicit_session_id=left)
        if way == "carried":
            # Back on a too, whose own row is further up: the last one is what counts.
            assert owner.adopt_for_resume(f"claude --resume {left}", projects_root=world.root, identity=target) == left
        else:
            assert await _rpc("pane.session_copied", {
                "workspace_path": str(world.ws), "pane_id": "pw", "session_id": left,
                "copied_at": f"2026-02-0{day}T01:00:00.000Z"}) == {"ok": True}
            path = path.with_name(f"the-copy-of-day-{day}.jsonl")
            for row in _rows(path.with_name(f"{left}.jsonl")):
                _append(path, {**row, "sessionId": path.stem, **(
                    {"forkedFrom": {"sessionId": left, "messageUuid": "m-1"}} if row["type"] in ("user", "assistant") else {})})
            _append(path, _owner_row(target, path.stem))
        assert _last_owner(path) == target["accountUuid"]
        await _turn(world, path, words, f"2026-02-0{day}T02:00:00.000Z")
        said.append(words)
        assert [r["message"]["content"][0]["text"] for r in _rows(path) if r["type"] == "assistant"] == said
    assert [r["accountUuid"] for r in _rows(path) if r["type"] == "session-owner"] == [x["accountUuid"] for x in (a, b, c, a)]
    assert await _asked(world, path.stem) == (path.stem, False)
    assert len(_detected(world)) == ways.count("copied")


@pytest.mark.parametrize("turn_end_seen", [True, False])
@pytest.mark.asyncio
async def test_a_last_turn_said_in_the_copy_is_what_the_next_switch_reopens(world, turn_end_seen) -> None:
    world.pane()
    world.transcript(OLD, said=(T1,))
    assert world.mark()
    copy = world.transcript(FIRST_COPY, origin=OLD, said=(T1, LATER))
    _append(copy, _owner_row(_account(_id()), FIRST_COPY))
    if turn_end_seen:
        await app_module._on_log_activity(_turn_end(world, copy, FIRST_COPY))
    # The window still names the old one when it was not told in time.
    assert await _asked(world, FIRST_COPY if turn_end_seen else OLD) == (FIRST_COPY, False)
    assert world.record().session_id == FIRST_COPY and _detected(world) == [("pw", FIRST_COPY)]
    _carry(world, copy)
    assert await _asked(world, FIRST_COPY) == (FIRST_COPY, False)


@pytest.mark.parametrize("ways", [
    ("carried", "copied", "carried", "copied"),
    ("copied", "carried", "copied", "carried"),
])
@pytest.mark.asyncio
async def test_carried_and_copied_in_turn_the_pane_stays_on_the_latest(world, ways) -> None:
    world.pane()
    path = world.transcript(OLD, said=(T1,))
    _append(path, _owner_row(_account(_id()), OLD))
    copies = [FIRST_COPY, SECOND_COPY]
    for way in ways:
        left = path.stem
        assert await _asked(world, left) == (left, False)
        if way == "carried":
            _carry(world, path)
            _say(path, LATER)
        else:
            # Into a team organization it is never carried: the dialog makes a copy.
            team = _account(_id(), "claude_team")
            assert owner.adopt_for_resume(f"claude --resume {left}", projects_root=world.root, identity=team) == ""
            assert await _copy_again(world, copies[0], names=left) == copies[0]
            path = path.with_name(f"{copies.pop(0)}.jsonl")
            _append(path, _owner_row(team, path.stem))
        assert world.record().session_id == path.stem
    assert await _asked(world, SECOND_COPY) == (SECOND_COPY, False)
    assert _detected(world) == [("pw", FIRST_COPY), ("pw", SECOND_COPY)]


@pytest.mark.parametrize("then", ["carried", "copied"])
@pytest.mark.parametrize("first", ["carried", "copied"])
@pytest.mark.asyncio
async def test_switched_again_before_anything_was_said_nothing_is_lost(world, first, then) -> None:
    world.pane()
    path = world.transcript(OLD, said=(T1, T2))
    _append(path, _owner_row(_account(_id()), OLD))
    if first == "carried":
        _carry(world, path)
    else:
        world.mark()
        world.transcript(FIRST_COPY, origin=OLD, said=(T1, T2))
    # Still all there is to go on in, and no reason to hold the switch.
    assert await _asked(world, OLD) == (OLD, False)
    if then == "carried":
        _carry(world, path)
        _say(path, LATER)
        assert await _asked(world, OLD) == (OLD, False)
        assert world.record().session_id == OLD and _detected(world) == []
    else:
        world.mark()
        copy = world.transcript(SECOND_COPY, origin=OLD, said=(T1, T2, LATER))
        assert await _asked(world, OLD) == (SECOND_COPY, False)
        await app_module._on_log_activity(_turn_end(world, copy, SECOND_COPY))
        assert world.record().session_id == SECOND_COPY and _detected(world) == [("pw", SECOND_COPY)]
