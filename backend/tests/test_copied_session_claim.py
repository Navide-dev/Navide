"""A Claude pane whose conversation was copied to another login catches up with the copy.

Claude Code goes on under a new session id after "Copy to … and continue". The
copy's transcript names the session it came from (``forkedFrom.sessionId``); the
pane is marked with the session it left. Every transcript here is made up.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agent_team_backend import app as app_module
from agent_team_backend import hook_auth, newer_sessions
from agent_team_backend.cli_vendors import claude as claude_vendor
from agent_team_backend.log_readers.attribution import Attribution
from agent_team_backend.log_readers.base import ActivityEvent, TokenUsage
from agent_team_backend.projects import PaneRecord, ProjectStore

OLD, NEW, NEWER = "old-session", "new-sid", "newer-sid"
HOUR = 3600.0
T1, T2, T3 = "2026-01-02T03:00:01.000Z", "2026-01-02T03:00:02.000Z", "2026-01-02T03:00:03.000Z"
SHIPPED = getattr(app_module, "_SEND_LATE_REPLIES", None)  # as it is without these tests
LATER, LATEST = "2099-01-01T00:00:00.000Z", "2099-01-02T00:00:00.000Z"  # after any mark these tests set


class FakeWebSocket:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)


async def _rpc(msg_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    ws = FakeWebSocket()
    await app_module.handle_message(app_module.Session(ws), {"id": "m", "type": msg_type, "payload": payload})  # type: ignore[arg-type]
    return ws.sent[0]["payload"]


@pytest.fixture()
def world(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """One workspace, pane "pw" running on OLD, the real attribution and store."""
    root = tmp_path / "claude-home" / "projects"
    root.mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(root.parent))
    ws = tmp_path / "ws"
    ws.mkdir()
    events: list[dict] = []

    async def broadcast(event, **_kw):
        events.append(event)

    attribution = Attribution(list(app_module.attribution._readers.values()),
                              workspaces_path=tmp_path / "workspace-associations.json")
    monkeypatch.setattr(app_module, "broadcast", broadcast)
    monkeypatch.setattr(app_module, "attribution", attribution)
    monkeypatch.setattr(app_module, "project_store", ProjectStore())
    monkeypatch.setattr(app_module.spawn_history_store, "patch_entry", lambda *a, **k: None)
    monkeypatch.setattr(app_module, "track_live_session", lambda **_k: None)
    monkeypatch.setattr(app_module, "_moving", asyncio.Lock(), raising=False)  # one per test loop
    monkeypatch.setattr(app_module, "_copy_refusals", {})
    monkeypatch.setattr(app_module, "_unowned_turn_ends", {})
    monkeypatch.setattr(app_module, "_copy_made_at", {}, raising=False)
    monkeypatch.setattr(app_module, "_copy_known_at", {}, raising=False)
    monkeypatch.setattr(app_module, "_live_words", {}, raising=False)
    monkeypatch.setattr(app_module, "_prompted_at", {}, raising=False)
    monkeypatch.setattr(app_module, "_hook_waits", {}, raising=False)
    for table in ("_pane_tracked_since", "_last_hook_turn_end", "_last_log_turn_start"):
        monkeypatch.setattr(app_module, table, {})
    # Most tests here are of late replies being sent; those of the switch being off set it so.
    monkeypatch.setattr(app_module, "_SEND_LATE_REPLIES", True, raising=False)
    app_module._pane_activity.clear()

    def transcript(sid: str, *, origin: Any = None, cwd: str = "", age: float = 0.0,
                   folder: Path | None = None, headers_only: bool = False, pad: int = 0, said: tuple[str, ...] = ()) -> Path:
        """The shape sampled on 2026-12-25: two header lines, then every record names its origin.
        A copy says something after the mark unless ``said`` tells otherwise."""
        cwd = cwd or str(ws)
        d = folder or root / claude_vendor.encode_claude_cwd(cwd)
        d.mkdir(parents=True, exist_ok=True)
        lines: list[dict] = [
            {"type": "header-one", "via": "x", "sessionId": sid},
            {"type": "header-two", "provider": "x", "sessionId": sid},
        ]
        lines += [{"type": "filler", "sessionId": sid, "cwd": cwd}] * pad
        if not headers_only:
            record = {"type": "user", "sessionId": sid, "cwd": cwd, "message": {"role": "user", "content": "water the plants"}}
            if origin is not None:
                record["forkedFrom"] = origin if not isinstance(origin, str) else {"sessionId": origin, "messageUuid": "m-1"}
            lines += [{**record, "timestamp": at} for at in said or ((LATER,) if origin is not None else ())] or [record, record]
        f = d / f"{sid}.jsonl"
        f.write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
        if age:
            os.utime(f, (time.time() - age, time.time() - age))
        return f

    def pane(pane_id: str = "pw", sid: str = OLD, path: Path = ws, running: bool = True) -> None:
        project = app_module.project_store.load_or_create(str(path))
        project.panes.append(PaneRecord(pane_id=pane_id, agent="claude", session_id=sid, spawn_status="spawned"))
        app_module.project_store.save(project)
        if running:
            attribution.register_pane(pane_id, vendor="claude", cwd=str(path), workspace_path=str(path),
                                      explicit_session_id=sid)

    def record(pane_id: str = "pw", path: Path = ws) -> PaneRecord:
        return next(p for p in app_module.project_store.peek(str(path)).panes if p.pane_id == pane_id)

    def mark(pane_id: str = "pw", path: Path = ws, sid: str = OLD, now: bool = False) -> bool:
        # now: with the time, to the millisecond, as the window always sends it.
        at = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z") if now else ""
        return app_module.project_store.set_pane_copied_from(str(path), pane_id=pane_id, session_id=sid, at=at)

    yield SimpleNamespace(ws=ws, root=root, events=events, attribution=attribution, transcript=transcript,
                          pane=pane, record=record, mark=mark, tmp=tmp_path)
    app_module._pane_activity.clear()


def _turn_end(w, path: Path, sid: str) -> ActivityEvent:
    return ActivityEvent(vendor="claude", event_type="turn_complete", cwd=str(w.ws), session_id=sid,
                         file_path=str(path), dedup_key=f"{sid}-1", text="the plants are watered")


async def _settled() -> None:
    """No turn end waits for its Stop hook any more."""
    while getattr(app_module, "_hook_waits", {}):
        await asyncio.sleep(0.01)


async def _claim(**asked: Any) -> str:
    return (await app_module._claim_copied_session("claude", **asked))[0]


async def _reopen(w, pane_id: str = "pw", sid: str = OLD, **more: Any) -> dict[str, Any]:
    return await _rpc("agent.session_exists", {"agent": "claude", "workspace_path": str(w.ws),
                                                "session_id": sid, "pane_id": pane_id, **more})


def _detected(w) -> list[tuple[str, str]]:
    return [(e["payload"]["pane_id"], e["payload"]["session_id"]) for e in w.events if e["type"] == "session.detected"]


def _activity_panes(w) -> list[str]:
    return [e["payload"]["pane_id"] for e in w.events if e["type"] == "agent.activity"]


# ── 1–14: when the copy is claimed ──────────────────────────────────────────

@pytest.mark.asyncio
async def test_1_the_copy_is_claimed_before_its_own_turn_end_is_delivered(world) -> None:
    world.pane()
    assert world.mark()
    copy = world.transcript(NEW, origin=OLD)
    await app_module._on_log_activity(_turn_end(world, copy, NEW))
    assert _activity_panes(world) == ["pw"]  # this very turn, not only the next
    assert _detected(world) == [("pw", NEW)]
    assert world.record().session_id == NEW and world.record().copied_from == ""
    assert world.attribution.pane_for_session(NEW)[0] == "pw"


@pytest.mark.asyncio
async def test_2_and_5_two_copies_of_one_session_are_both_refused_and_the_pane_is_told(world, caplog) -> None:
    world.pane()
    world.mark()
    first = world.transcript(NEW, origin=OLD, said=(LATER,))
    second = world.transcript(NEWER, origin=OLD, said=(LATER,))
    with caplog.at_level("INFO"):
        for _ in range(3):
            await app_module._on_log_activity(_turn_end(world, first, NEW))
            await app_module._on_log_activity(_turn_end(world, second, NEWER))
    assert _detected(world) == [] and world.record().copied_from == OLD
    said = [r.getMessage() for r in caplog.records if "copied session not claimed" in r.getMessage()]
    assert len(said) == 1 and "2 copies" in said[0]  # once, not per event
    assert not any("plants" in r.getMessage() for r in caplog.records)
    # Reopening it goes to the old one, and the answer says that something is newer.
    world.transcript(OLD)
    answer = await _reopen(world)
    assert (answer["exists"], answer["session_id"], answer["newer"]) == (True, OLD, True)


@pytest.mark.asyncio
async def test_3_a_copy_older_than_the_mark_is_not_a_candidate(world) -> None:
    world.pane()
    world.transcript(NEWER, origin=OLD, age=HOUR)
    world.mark()
    world.transcript(NEW, origin=OLD)
    assert await _claim(origin=OLD, workspace_path=str(world.ws)) == NEW


@pytest.mark.asyncio
async def test_4_a_session_that_names_no_origin_is_not_claimed(world) -> None:
    world.pane()
    world.mark()
    own = world.transcript(NEW)  # a `claude -p` run from the pane's shell
    assert await _claim(path=str(own)) == ""
    assert world.record().session_id == OLD


@pytest.mark.asyncio
async def test_6_subagent_transcripts_are_no_candidates(world) -> None:
    world.pane()
    world.mark()
    d = world.root / claude_vendor.encode_claude_cwd(str(world.ws))
    world.transcript("agent-1", origin=OLD)
    world.transcript("nested", origin=OLD, folder=d / OLD / "subagents")
    assert await _claim(origin=OLD, workspace_path=str(world.ws)) == ""
    world.transcript(NEW, origin=OLD)
    assert await _claim(origin=OLD, workspace_path=str(world.ws)) == NEW


@pytest.mark.asyncio
async def test_7_without_a_mark_nothing_is_claimed_or_read(world, monkeypatch) -> None:
    world.pane()
    copy = world.transcript(NEW, origin=OLD)
    read: list[Path] = []
    monkeypatch.setattr(claude_vendor.ClaudeLogReader, "forked_from", lambda _s, p: read.append(p) or OLD)
    assert await _claim(path=str(copy)) == ""
    assert read == []


@pytest.mark.asyncio
async def test_8_a_copy_another_pane_holds_is_left_to_it(world) -> None:
    world.pane()
    world.mark()
    copy = world.transcript(NEW, origin=OLD)
    world.pane("other", NEW)
    assert await _claim(path=str(copy)) == ""
    assert world.attribution.pane_for_session(NEW)[0] == "other"
    assert world.record().copied_from == OLD


@pytest.mark.asyncio
async def test_9_a_neighbour_sharing_the_folder_name_is_not_mixed_in(world) -> None:
    mine, theirs = world.tmp / "甲乙", world.tmp / "丙丁"
    mine.mkdir(), theirs.mkdir()
    assert claude_vendor.encode_claude_cwd(str(mine)) == claude_vendor.encode_claude_cwd(str(theirs))
    world.pane(path=mine)
    world.mark(path=mine)
    copy = world.transcript(NEW, origin=OLD, cwd=str(theirs))
    assert await _claim(path=str(copy)) == ""
    assert world.record(path=mine).session_id == OLD


@pytest.mark.asyncio
async def test_10_a_mark_sent_again_keeps_its_time_and_still_finds_the_copy(world) -> None:
    world.pane()
    where = {"workspace_path": str(world.ws), "pane_id": "pw"}
    assert await _rpc("pane.session_copied", {**where, "session_id": OLD}) == {"ok": True}
    # Not the session the pane is on, or none: refused, the mark stands.
    for sid in (NEW, ""):
        assert await _rpc("pane.session_copied", {**where, "session_id": sid}) == {"ok": False}
    assert world.record().copied_from == OLD
    project = app_module.project_store.load_or_create(str(world.ws))
    project.panes[0].copied_at = "2026-01-01T00:00:00Z"
    app_module.project_store.save(project)
    # Sent again before the pane is reclaimed: the copy made since is found, not passed over.
    world.transcript(NEW, origin=OLD, said=(T1, T2))
    assert world.mark() and world.record().copied_at == "2026-01-01T00:00:00Z"
    assert (await _reopen(world))["session_id"] == NEW


@pytest.mark.asyncio
async def test_copied_once_more_after_going_on_in_the_old_one_the_later_copy_is_followed(world) -> None:
    """To B and copied, nothing said there; back, on in the old one; to B again, copied again."""
    world.pane()
    world.transcript(OLD, said=(T1,))
    where = {"workspace_path": str(world.ws), "pane_id": "pw", "session_id": OLD}
    assert await _rpc("pane.session_copied", {**where, "copied_at": T1}) == {"ok": True}
    world.transcript(NEW, origin=OLD, said=(T1,))
    world.transcript(OLD, said=(T1, T2))
    assert await _rpc("pane.session_copied", {**where, "copied_at": T3}) == {"ok": True}
    assert world.record().copied_at == T3
    # Neither the save before a reclaim nor an older one moves it back.
    for again in ({}, {"copied_at": T1}):
        assert await _rpc("pane.session_copied", {**where, **again}) == {"ok": True}
        assert world.record().copied_at == T3
    copy = world.transcript(NEWER, origin=OLD, said=(T1, T2, LATER))
    await app_module._on_log_activity(_turn_end(world, copy, NEWER))
    assert world.record().session_id == NEWER


@pytest.mark.asyncio
async def test_a_notice_before_the_copy_says_anything_does_not_put_off_the_next_look(world) -> None:
    world.pane()
    world.transcript(OLD, said=(T1,))
    world.mark()
    copy = world.transcript(NEW, origin=OLD, said=(T1,))
    assert await _claim(path=str(copy)) == ""  # the CLI's idle notice: no time with it
    world.transcript(NEW, origin=OLD, said=(T1, LATER))
    await app_module._on_log_activity(_turn_end(world, copy, NEW))
    assert _activity_panes(world) == ["pw"] and world.record().session_id == NEW


@pytest.mark.asyncio
async def test_11_the_mark_survives_a_restart_and_a_copy_that_shows_up_late(world, monkeypatch) -> None:
    world.pane()
    world.mark()
    monkeypatch.setattr(app_module, "project_store", ProjectStore())  # the app started again
    app_module.project_store.peek(str(world.ws))  # what the window's restore asks first
    asked = {"origin": OLD, "workspace_path": str(world.ws)}
    assert await _claim(**asked) == ""
    # Just created: header lines only. Not remembered as "names no origin".
    copy = world.transcript(NEW, headers_only=True)
    assert await _claim(path=str(copy)) == ""
    # 25 minutes on, the first records land: the next event picks it up.
    project = app_module.project_store.load_or_create(str(world.ws))
    project.panes[0].copied_at = "2026-01-01T00:00:00Z"
    app_module.project_store.save(project)
    with copy.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "user", "sessionId": NEW, "cwd": str(world.ws), "timestamp": LATER,
                             "forkedFrom": {"sessionId": OLD, "messageUuid": "m-1"}}) + "\n")
    await app_module._on_log_activity(_turn_end(world, copy, NEW))
    assert world.record().session_id == NEW and _activity_panes(world) == ["pw"]


@pytest.mark.asyncio
async def test_12_a_pane_with_no_mark_is_answered_as_before(world) -> None:
    world.pane()
    world.transcript(OLD)
    ask = {"agent": "claude", "workspace_path": str(world.ws), "session_id": OLD}
    assert (await _rpc("agent.session_exists", {**ask, "pane_id": "pw"}))["exists"] is True
    # And a marked one too, when the question does not come from the pane itself
    # (the user opening the old conversation from history).
    world.mark()
    assert (await _rpc("agent.session_exists", ask))["exists"] is True
    # Naming the copy is an ordinary question whoever asks.
    world.transcript(NEW, origin=OLD)
    assert (await _rpc("agent.session_exists", {**ask, "session_id": NEW, "pane_id": "pw"}))["exists"] is True


@pytest.mark.parametrize("origin", [[], {}, 7, {"sessionId": 5}, {"sessionId": ""}, {"sessionId": [OLD]}, {"messageUuid": OLD}])
@pytest.mark.asyncio
async def test_13_an_origin_of_another_shape_is_no_origin(world, origin) -> None:
    world.pane()
    world.mark()
    copy = world.transcript(NEW, origin=origin)
    assert await _claim(path=str(copy)) == ""


@pytest.mark.asyncio
async def test_13_unreadable_garbled_or_late_origins_never_raise(world, monkeypatch) -> None:
    world.pane()
    world.mark()
    late = world.transcript(NEW, origin=OLD, pad=claude_vendor.SESSION_CWD_SCAN_LINES)
    garbled = world.transcript(NEWER)
    garbled.write_text("not json\n[1]\n\"forkedFrom\"\nnull\n", encoding="utf-8")
    for path in (late, garbled, world.root / "gone.jsonl"):
        assert await _claim(path=str(path)) == ""

    # A look-up that fails must not cost the event that asked.
    def broken(_ws):
        raise RuntimeError("disk")

    late.unlink()
    copy = world.transcript(NEW, origin=OLD)
    monkeypatch.setattr(app_module.project_store, "peek", broken)
    assert await _claim(path=str(copy)) == ""


@pytest.mark.asyncio
async def test_14_a_pane_that_has_no_session_yet_does_not_take_the_copy(world) -> None:
    world.pane()
    world.attribution.register_pane("fresh", vendor="claude", cwd=str(world.ws), workspace_path=str(world.ws))
    world.mark()
    copy = world.transcript(NEW, origin=OLD)
    await app_module._on_log_activity(_turn_end(world, copy, NEW))
    assert world.attribution.pane_for_session(NEW)[0] == "pw" and _activity_panes(world) == ["pw"]


@pytest.mark.asyncio
async def test_a_copy_written_before_the_mark_is_claimed_when_the_mark_arrives(world) -> None:
    world.pane()
    copy = world.transcript(NEW, origin=OLD)
    await app_module._on_log_activity(_turn_end(world, copy, NEW))
    assert world.record().session_id == OLD and _detected(world) == []  # no mark yet: passed over
    # The mark alone does it, without another event from the copy.
    assert await _rpc("pane.session_copied", {"workspace_path": str(world.ws), "pane_id": "pw", "session_id": OLD}) == {"ok": True}
    assert _detected(world) == [("pw", NEW)] and world.record().session_id == NEW


@pytest.mark.asyncio
async def test_a_pane_that_moved_on_by_itself_is_left_alone(world, caplog) -> None:
    world.pane()
    world.mark()
    # Its own /compact: the existing claim put it on another session already.
    app_module.project_store.record_detected_session(str(world.ws), pane_id="pw", session_id="compacted-sid")
    copy = world.transcript(NEW, origin=OLD)
    with caplog.at_level("INFO"):
        assert await _claim(path=str(copy)) == ""
        assert await _claim(origin=OLD, workspace_path=str(world.ws)) == ""
    assert not any("copied session not claimed" in r.getMessage() for r in caplog.records)
    assert world.record().session_id == "compacted-sid" and world.record().copied_from == ""
    assert _detected(world) == []


# ── copied more than once (simulated: made-up transcripts, no real accounts) ──

async def _copy_again(w, sid: str, *, names: str, pane_id: str = "pw") -> str:
    """The pane's conversation is copied away from the session it is on now."""
    left = w.record(pane_id).session_id
    # The next switch comes well after the last copy was written.
    f = w.root / claude_vendor.encode_claude_cwd(str(w.ws)) / f"{left}.jsonl"
    f.write_text(f.read_text(encoding="utf-8").replace(LATER, T3), encoding="utf-8")
    os.utime(f, (time.time() - HOUR, time.time() - HOUR))
    assert w.mark(pane_id, sid=left)
    copy = w.transcript(sid, origin=names)
    await app_module._on_log_activity(_turn_end(w, copy, sid))
    return w.record(pane_id).session_id


@pytest.mark.parametrize("names", ["the one before", "the first"])
@pytest.mark.asyncio
async def test_two_and_three_switches_in_a_row_are_followed_whichever_session_a_copy_names(world, names) -> None:
    world.pane()
    world.transcript(OLD)
    on = OLD
    for sid in ("account-b", "account-c", "account-a-again"):  # three accounts in turn
        on = await _copy_again(world, sid, names=OLD if names == "the first" else on)
        assert on == sid
    assert _activity_panes(world) == ["pw"] * 3
    assert [sid for _pane, sid in _detected(world)] == ["account-b", "account-c", "account-a-again"]


@pytest.mark.asyncio
async def test_a_copy_naming_the_session_itself_wins_over_one_naming_an_earlier_one(world) -> None:
    world.pane(sid=NEW)
    world.transcript(NEW, origin=OLD, age=HOUR, said=(T1,))
    world.mark(sid=NEW)
    world.transcript("a-fork-of-the-first", origin=OLD)
    world.transcript(NEWER, origin=NEW)
    assert await _claim(origin=NEW, workspace_path=str(world.ws)) == NEWER


@pytest.mark.asyncio
async def test_two_copied_panes_of_one_family_are_not_told_apart_by_the_first_session(world, caplog) -> None:
    for pane_id, sid in (("pw", NEW), ("sibling", NEWER)):
        world.pane(pane_id, sid)
        world.transcript(sid, origin=OLD, age=HOUR, said=(T1,))
        world.mark(pane_id, sid=sid)
    copy = world.transcript("whose", origin=OLD)
    with caplog.at_level("INFO"):
        assert await _claim(path=str(copy)) == ""
    assert any("another copied pane could own its copy" in r.getMessage() for r in caplog.records)
    # One that names its own session is told apart.
    world.transcript("mine", origin=NEW)
    assert await _claim(origin=NEW, workspace_path=str(world.ws)) == "mine"
    assert world.record().session_id == "mine" and world.record("sibling").session_id == NEWER


@pytest.mark.asyncio
async def test_the_session_just_left_is_never_its_own_copy(world) -> None:
    world.pane(sid=NEW)
    left = world.transcript(NEW, origin=OLD)  # written seconds before the next copy
    world.mark(sid=NEW)
    assert await _claim(path=str(left)) == ""
    assert await _claim(origin=NEW, workspace_path=str(world.ws)) == ""
    assert world.record().copied_from == NEW


# ── when it is not certain, nothing moves and the answer says so ────────────

@pytest.mark.asyncio
async def test_a_copy_that_says_nothing_newer_is_not_followed_until_it_does(world) -> None:
    world.pane()
    world.transcript(OLD, said=(T1, T2))
    world.mark()
    copy = world.transcript(NEW, origin=OLD, said=(T1, T2))
    answer = await _reopen(world)
    assert (answer["exists"], answer["session_id"], answer["newer"]) == (True, OLD, False)
    world.transcript(NEW, origin=OLD, said=(T1, T2, LATER))
    await app_module._on_log_activity(_turn_end(world, copy, NEW))
    assert world.record().session_id == NEW and _activity_panes(world) == ["pw"]


@pytest.mark.asyncio
async def test_switched_twice_with_nothing_said_in_between_only_the_used_copy_counts(world) -> None:
    world.pane()
    world.transcript(OLD, said=(T1, T2))
    world.mark()
    world.transcript(NEW, origin=OLD, said=(T1, T2))  # the second account: nothing said there
    world.mark()  # the third
    copy = world.transcript(NEWER, origin=OLD, said=(T1, T2, LATER))
    await app_module._on_log_activity(_turn_end(world, copy, NEWER))
    assert world.record().session_id == NEWER


@pytest.mark.asyncio
async def test_when_both_went_on_after_the_copy_neither_is_picked(world, caplog) -> None:
    world.pane()
    world.mark()
    world.transcript(OLD, said=(T1, T2, LATER))
    copy = world.transcript(NEW, origin=OLD, said=(T1, T2, LATEST))
    with caplog.at_level("INFO"):
        await app_module._on_log_activity(_turn_end(world, copy, NEW))
        answer = await _reopen(world)
    assert (answer["exists"], answer["session_id"], answer["newer"]) == (True, OLD, True)
    assert world.record().session_id == OLD and _detected(world) == []
    said = [r.getMessage() for r in caplog.records if "copied session not claimed" in r.getMessage()]
    assert len(said) == 1 and "both the session and its copy went on" in said[0]


@pytest.mark.asyncio
async def test_without_a_mark_a_newer_fork_is_never_followed_under_a_running_cli(world, monkeypatch) -> None:
    """Not running, the only one is: test_newer_sessions.py."""
    world.pane()
    monkeypatch.setattr(app_module, "_pane_running", lambda pane_id: pane_id == "pw")
    world.transcript(OLD, said=(T1, T2))
    world.transcript(NEW, origin=OLD, said=(T1, T2, LATER))
    answer = await _reopen(world)
    assert (answer["exists"], answer["session_id"], answer["newer"]) == (True, OLD, True)
    assert world.record().session_id == OLD and _detected(world) == []


@pytest.mark.asyncio
async def test_a_mark_of_a_closed_or_another_pane_is_not_the_asking_pane_s(world) -> None:
    world.pane("marked", running=False)
    world.mark("marked")
    world.pane()
    world.transcript(OLD, said=(T1, T2))
    world.transcript(NEW, origin=OLD, said=(T1, T2, LATER))
    answer = await _reopen(world)
    assert (answer["session_id"], answer["newer"]) == (OLD, True)
    assert world.record("marked").session_id == OLD and _detected(world) == []
    project = app_module.project_store.load_or_create(str(world.ws))
    project.panes[0].spawn_status = "removed"
    app_module.project_store.save(project)
    assert not any(app_module.project_store.copied_sessions.values())
    assert (await _reopen(world))["exists"] is True


def test_a_transcript_that_is_gone_has_no_last_message(tmp_path: Path) -> None:
    assert newer_sessions.last_message_at(tmp_path / "gone.jsonl") == ""


# ── reclaimed, the account switched meanwhile, woken by a schedule or a message ──

@pytest.mark.parametrize("certain", [True, False])
@pytest.mark.asyncio
async def test_a_woken_pane_copied_as_it_starts_is_followed_or_told(world, certain) -> None:
    world.pane(running=False)  # reclaimed; no mark: nothing was copied when the account changed
    world.transcript(OLD, said=(T1, T2))
    # Woken: a new pane takes the record over and resumes the old session...
    copied_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    mark = {"workspace_path": str(world.ws), "pane_id": "woken", "session_id": OLD, "copied_at": copied_at}
    assert await _rpc("pane.session_copied", mark) == {"ok": False}  # its record is not written yet
    app_module.project_store.record_manual_pane_spawn(
        str(world.ws), pane_id="woken", previous_pane_id="pw", agent="claude", session_id=OLD)
    world.attribution.register_pane("woken", vendor="claude", cwd=str(world.ws), workspace_path=str(world.ws),
                                    explicit_session_id=OLD)
    # ...and the CLI goes on in a copy.
    copy = world.transcript(NEW, origin=OLD, said=(T1, T2))
    assert await _rpc("pane.session_copied", mark) == {"ok": True}
    assert world.record("woken").copied_at == copied_at and world.record("woken").session_id == OLD
    if not certain:
        world.transcript(NEWER, origin=OLD, said=(T1, T2, LATER))
    # The schedule's message, then the reply.
    world.transcript(NEW, origin=OLD, said=(T1, T2, LATER))
    prompt = replace(_turn_end(world, copy, NEW), event_type="agent_active", detail="user", dedup_key="p",
                     text="time to water the plants", timestamp=LATER)
    await app_module._on_log_activity(prompt)
    await app_module._on_log_activity(replace(_turn_end(world, copy, NEW), timestamp=LATEST))
    told = [(e["payload"]["pane_id"], e["payload"]["text"]) for e in world.events if e["type"] == "agent.activity"]
    if certain:
        assert world.record("woken").session_id == NEW and _detected(world) == [("woken", NEW)]
        assert told == [("woken", "time to water the plants"), ("woken", "the plants are watered")]
    else:
        assert world.record("woken").session_id == OLD and _detected(world) == []
        answer = await _reopen(world, "woken")
        assert (answer["exists"], answer["session_id"], answer["newer"]) == (True, OLD, True)


# ── how often it looks ──────────────────────────────────────────────────────

def _count_looks(monkeypatch) -> list[str]:
    looks: list[str] = []
    real = claude_vendor.ClaudeLogReader.session_files_for_workspace
    monkeypatch.setattr(claude_vendor.ClaudeLogReader, "session_files_for_workspace",
                        lambda self, ws: looks.append(ws) or real(self, ws))
    return looks


@pytest.mark.asyncio
async def test_a_refused_copy_is_looked_for_again_only_after_a_while_but_at_once_when_reopened(world, monkeypatch) -> None:
    world.pane()
    world.mark()
    first = world.transcript(NEW, origin=OLD)
    second = world.transcript(NEWER, origin=OLD)
    looks = _count_looks(monkeypatch)
    for _ in range(5):
        await _claim(path=str(first), at=LATER)
    assert len(looks) == 1
    second.unlink()
    assert await _claim(path=str(first), at=LATER) == ""  # not yet
    assert (await _reopen(world))["session_id"] == NEW
    assert len(looks) == 2


@pytest.mark.asyncio
async def test_records_from_before_the_copy_are_not_looked_at(world, monkeypatch) -> None:
    world.pane()
    world.mark()
    copy = world.transcript(NEW, origin=OLD)
    looks = _count_looks(monkeypatch)
    assert await _claim(path=str(copy), at=T1) == "" and looks == []
    assert await _claim(path=str(copy), at=LATER) == NEW


# ── a turn that ended before the pane was known ─────────────────────────────

@pytest.mark.asyncio
async def test_the_end_of_a_turn_nobody_held_is_told_once_the_pane_is_known(world) -> None:
    world.pane()
    world.mark()
    copy = world.transcript(NEW, origin=OLD)
    other = world.transcript(NEWER, origin=OLD)
    await app_module._on_log_activity(_turn_end(world, copy, NEW))
    assert _activity_panes(world) == [""]  # two copies: whose it is is not known
    app_module._record_pane_activity("pw", "agent_active", "")
    other.unlink()
    assert (await _reopen(world))["session_id"] == NEW
    told = [e["payload"] for e in world.events if e["type"] == "agent.activity"][-1]
    assert (told["event_type"], told["pane_id"], told["session_id"]) == ("turn_complete", "pw", NEW)
    assert told["text"] == ""  # only that it is over: the reply is not sent out late
    assert "msg_text" not in told
    assert app_module._pane_activity["pw"]["event_type"] == "turn_complete"


@pytest.mark.asyncio
async def test_what_a_turn_nobody_held_wrote_to_another_pane_is_handed_on(world) -> None:
    world.pane()
    world.mark()
    copy = world.transcript(NEW, origin=OLD)
    other = world.transcript(NEWER, origin=OLD)
    reply = "---MSG-START--- to: boss\nall done\n---MSG-END---"
    await app_module._on_log_activity(replace(_turn_end(world, copy, NEW), text=reply, timestamp=LATER))
    other.unlink()
    assert (await _reopen(world))["session_id"] == NEW
    told = [e["payload"] for e in world.events if e["type"] == "agent.activity"][-1]
    assert (told["pane_id"], told["text"], told["msg_text"], told["timestamp"]) == ("pw", "", reply, LATER)


@pytest.mark.asyncio
async def test_what_such_a_turn_wrote_before_its_last_words_is_handed_on_too(world) -> None:
    world.pane()
    world.mark()
    copy = world.transcript(NEW, origin=OLD)
    other = world.transcript(NEWER, origin=OLD)
    earlier = [{"text": "---MSG-START--- to: boss\nhalf way\n---MSG-END---", "timestamp": LATER}]
    await app_module._on_log_activity(replace(_turn_end(world, copy, NEW), turn_msg_items=earlier, timestamp=LATEST))
    other.unlink()
    assert (await _reopen(world))["session_id"] == NEW
    told = [e["payload"] for e in world.events if e["type"] == "agent.activity"][-1]
    assert (told["pane_id"], told["text"], told["msg_text"], told["msg_items"]) == ("pw", "", "", earlier)


@pytest.mark.parametrize("claimed", ["by its first new record", "before it is read"])
@pytest.mark.asyncio
async def test_what_the_copy_starts_with_is_not_sent_again(world, monkeypatch, claimed) -> None:
    turns: list[Any] = []
    monkeypatch.setattr(app_module.tokens_store, "record_turn", lambda *a: turns.append(a))
    world.pane()
    world.mark()
    copy = world.transcript(NEW, origin=OLD)
    old_reply = "---MSG-START--- to: boss\nsaid before the switch\n---MSG-END---"
    if claimed == "before it is read":
        assert (await _reopen(world))["session_id"] == NEW
    end = _turn_end(world, copy, NEW)
    for at in (T1, T2):
        await app_module._on_log_activity(replace(end, text=old_reply, timestamp=at, dedup_key=at))
    counted = len(turns)
    await app_module._on_log_activity(replace(end, event_type="agent_active", text="go on", timestamp=LATER, dedup_key="3"))
    await app_module._on_log_activity(replace(end, text=_REPLY, timestamp=LATEST, dedup_key="4"))
    told = [e["payload"] for e in world.events if e["type"] == "agent.activity" and e["payload"]["pane_id"]]
    assert [(e["pane_id"], e["event_type"], e["text"]) for e in told] == [
        ("pw", "agent_active", "go on"), ("pw", "turn_complete", _REPLY)]
    assert not any("msg_text" in e for e in told)
    assert len(turns) == counted + 1 and (claimed != "before it is read" or counted == 0)


@pytest.mark.parametrize("claimed", ["by its first new record", "before it is read"])
@pytest.mark.asyncio
async def test_with_late_replies_off_a_copy_that_does_not_keep_its_times_sends_nothing_old(world, monkeypatch, claimed) -> None:
    monkeypatch.setattr(app_module, "_SEND_LATE_REPLIES", False)
    monkeypatch.setattr(app_module, "_HOOK_NEAR_S", 0.0, raising=False)
    world.pane()
    world.mark(now=True)
    await asyncio.sleep(0.02)
    # Old words, stamped anew as the copy was made.
    copied = datetime.now(timezone.utc).isoformat()
    copy = world.transcript(NEW, origin=OLD, said=(copied,))
    if claimed == "before it is read":
        assert (await _reopen(world))["session_id"] == NEW
    end = _turn_end(world, copy, NEW)
    old_reply = "---MSG-START--- to: boss\nsaid before the switch\n---MSG-END---"
    asked: list[Any] = []
    monkeypatch.setattr(app_module, "pane_prompt_listeners", [lambda *a: asked.append(a)])
    await app_module._on_log_activity(replace(end, event_type="agent_active", detail="user", text="an old question", timestamp=copied, dedup_key="0"))
    assert asked == []
    await app_module._on_log_activity(replace(end, text=old_reply, timestamp=copied))
    await _settled()
    told = [e["payload"] for e in world.events if e["type"] == "agent.activity" and e["payload"]["pane_id"]]
    assert told and not any(e["text"] or "msg_text" in e for e in told)
    assert (told[-1]["event_type"], told[-1]["held_back_text"]) == ("turn_complete", old_reply)
    assert app_module._pane_activity["pw"]["text"] == ""
    # What is said from then on goes out as ever.
    await app_module._on_log_activity(replace(end, text=_REPLY, timestamp=LATEST, dedup_key="2"))
    last = [e["payload"] for e in world.events if e["type"] == "agent.activity"][-1]
    assert last["text"] == _REPLY and "held_back_text" not in last


@pytest.mark.asyncio
async def test_with_late_replies_off_a_turn_nobody_held_is_only_told_to_be_over(world, monkeypatch) -> None:
    monkeypatch.setattr(app_module, "_SEND_LATE_REPLIES", False)
    monkeypatch.setattr(app_module, "_HOOK_NEAR_S", 0.0, raising=False)
    world.pane()
    world.mark()
    now = datetime.now(timezone.utc).isoformat()
    copy = world.transcript(NEW, origin=OLD)
    other = world.transcript(NEWER, origin=OLD)
    reply = "---MSG-START--- to: boss\nall done\n---MSG-END---"
    await app_module._on_log_activity(replace(_turn_end(world, copy, NEW), text=reply, timestamp=now))
    other.unlink()
    assert (await _reopen(world))["session_id"] == NEW
    await _settled()
    told = [e["payload"] for e in world.events if e["type"] == "agent.activity"][-1]
    assert (told["pane_id"], told["event_type"], told["text"], told["held_back_text"]) == ("pw", "turn_complete", "", reply)
    assert "msg_text" not in told
    status = app_module._pane_activity["pw"]
    assert (status["event_type"], status["text"], status["turn_msgs"]) == ("turn_complete", "", "")


_REPLY = "---MSG-START--- to: boss\nall done\n---MSG-END---"


async def _told_of_a_turn_in_two_messages(world, monkeypatch, read: str, last: str = _REPLY) -> tuple[dict[str, Any], Any]:
    """What the windows hear of a copy's turn that wrote to another pane before its last
    words and in them, read ``read`` its pane was known; and that turn's end."""
    monkeypatch.setattr(app_module, "_SEND_LATE_REPLIES", False)
    world.pane()
    world.mark()
    now = datetime.now(timezone.utc).isoformat()
    copy = world.transcript(NEW, origin=OLD, said=(now,))
    early = "---MSG-START--- to: boss\nhalf way\n---MSG-END---"
    end = replace(_turn_end(world, copy, NEW), text=last, timestamp=now,
                  turn_msgs=early, turn_msg_items=[{"text": early, "timestamp": now}])
    if read == "after":
        assert (await _reopen(world))["session_id"] == NEW
        await app_module._on_log_activity(end)
    else:
        other = world.transcript(NEWER, origin=OLD, said=(now,))
        await app_module._on_log_activity(end)
        other.unlink()
        assert (await _reopen(world))["session_id"] == NEW
    await _settled()
    told = [e["payload"] for e in world.events if e["type"] == "agent.activity"][-1]
    assert (told["pane_id"], told["event_type"]) == ("pw", "turn_complete")
    return told, end


@pytest.mark.parametrize("last", [_REPLY, ""], ids=["words", "none"])
@pytest.mark.parametrize("read", ["before", "after"])
@pytest.mark.asyncio
async def test_with_late_replies_off_what_a_turn_wrote_before_its_last_words_is_held_back_too(world, monkeypatch, read, last) -> None:
    """No hook told of the turn: nothing of it is sent, all of it is marked, last words or none."""
    monkeypatch.setattr(app_module, "_HOOK_NEAR_S", 0.0)
    told, end = await _told_of_a_turn_in_two_messages(world, monkeypatch, read, last)
    assert (told["text"], told["held_back_text"], told["held_back_items"]) == ("", last, end.turn_msg_items)
    assert not {"msg_text", "msg_items", "turn_msg_items"} & told.keys()


@pytest.mark.parametrize("read", ["before", "after"])
@pytest.mark.asyncio
async def test_with_late_replies_off_a_turn_its_hook_told_of_is_sent_whole(world, monkeypatch, read) -> None:
    app_module._note_live_words(NEW, _REPLY)
    told, end = await _told_of_a_turn_in_two_messages(world, monkeypatch, read)
    words, items = ("msg_text", "msg_items") if read == "before" else ("text", "turn_msg_items")
    assert (told[words], told[items]) == (_REPLY, end.turn_msg_items)
    assert not {"held_back_text", "held_back_items"} & told.keys()


@pytest.mark.parametrize("carried", [True, False], ids=["carried", "dropped"])
@pytest.mark.parametrize("read", ["before", "after"])
@pytest.mark.asyncio
async def test_with_late_replies_off_the_messages_of_a_first_half_go_out_with_the_words(world, monkeypatch, read, carried) -> None:
    """A turn end in two lines; the reader may drop what the first one had before the second."""
    monkeypatch.setattr(app_module, "_SEND_LATE_REPLIES", False)
    world.pane()
    world.mark()
    now = datetime.now(timezone.utc).isoformat()
    copy = world.transcript(NEW, origin=OLD, said=(now,))
    if read == "after":
        assert (await _reopen(world))["session_id"] == NEW
    else:
        other = world.transcript(NEWER, origin=OLD, said=(now,))
    early = "---MSG-START--- to: boss\nhalf way\n---MSG-END---"
    first = replace(_turn_end(world, copy, NEW), text="", timestamp=now, turn_msgs=early,
                    turn_msg_items=[{"text": early, "timestamp": now}])
    app_module._note_live_words(NEW, _REPLY)
    await app_module._on_log_activity(first)
    await app_module._on_log_activity(replace(first, text=_REPLY, dedup_key="words", **({} if carried else {"turn_msgs": "", "turn_msg_items": []})))
    if read == "before":
        other.unlink()
        assert (await _reopen(world))["session_id"] == NEW
    await _settled()
    ends = [e["payload"] for e in world.events if e["type"] == "agent.activity" and e["payload"]["event_type"] == "turn_complete"]
    [told] = [e for e in ends if e["pane_id"]]
    # The windows note whom the last one is for before it is anybody's.
    assert all(e["turn_msg_items"] == first.turn_msg_items for e in ends if not e["pane_id"])
    words, items = ("msg_text", "msg_items") if read == "before" else ("text", "turn_msg_items")
    assert (told[words], told[items]) == (_REPLY, first.turn_msg_items)
    assert not {"held_back_text", "held_back_items"} & told.keys()


async def _ended_unowned(w, at: str) -> None:
    """A turn of the copy ended while it was not known whose the copy is; now it can be."""
    copy = w.transcript(NEW, origin=OLD, said=(at,))
    other = w.transcript(NEWER, origin=OLD)
    await app_module._on_log_activity(replace(_turn_end(w, copy, NEW), text=_REPLY, timestamp=at))
    other.unlink()


@pytest.mark.asyncio
async def test_with_late_replies_off_a_pane_about_to_be_reopened_hears_at_once_what_was_not_sent(world, monkeypatch) -> None:
    monkeypatch.setattr(app_module, "_SEND_LATE_REPLIES", False)
    monkeypatch.setattr(app_module, "_HOOK_NEAR_S", 0.3)
    world.pane()
    world.mark()
    await _ended_unowned(world, datetime.now(timezone.utc).isoformat())
    assert (await _reopen(world))["session_id"] == NEW
    # The window has its answer now, and stops the pane next.
    told = [e["payload"] for e in world.events if e["type"] == "agent.activity"][-1]
    assert (told["pane_id"], told.get("held_back_text")) == ("pw", _REPLY)
    await _settled()


@pytest.mark.asyncio
async def test_with_late_replies_off_a_pane_replaced_meanwhile_is_told_under_its_id_now(world, monkeypatch) -> None:
    monkeypatch.setattr(app_module, "_SEND_LATE_REPLIES", False)
    monkeypatch.setattr(app_module, "_HOOK_NEAR_S", 0.3)
    world.pane()
    world.mark()
    await _ended_unowned(world, datetime.now(timezone.utc).isoformat())
    assert await _claim(origin=OLD, workspace_path=str(world.ws)) == NEW
    monkeypatch.setattr(app_module, "_current_pane_id", lambda pane_id: "pw-2" if pane_id == "pw" else pane_id)
    await _settled()
    told = [e["payload"] for e in world.events if e["type"] == "agent.activity"][-1]
    assert (told["pane_id"], told.get("held_back_text")) == ("pw-2", _REPLY)


@pytest.mark.parametrize("copied, said_after_start, sent", [(True, False, False), (True, True, True), (False, False, True)])
@pytest.mark.asyncio
async def test_with_late_replies_off_what_a_copy_said_before_a_restart_is_not_sent_when_read_again(
        world, monkeypatch, copied, said_after_start, sent) -> None:
    monkeypatch.setattr(app_module, "_SEND_LATE_REPLIES", False)
    monkeypatch.setattr(app_module, "_HOOK_NEAR_S", 0.0)
    # Nothing in memory: the record alone says the pane is on this conversation.
    started = time.time() - 60
    monkeypatch.setattr(app_module, "PROCESS_START_S", started, raising=False)
    at = datetime.fromtimestamp(started + (30 if said_after_start else -30), timezone.utc).isoformat()
    world.pane(sid=NEW)
    path = world.transcript(NEW, origin=OLD if copied else None, said=(at,))
    await app_module._on_log_activity(replace(_turn_end(world, path, NEW), text=_REPLY, timestamp=at))
    await _settled()
    told = [e["payload"] for e in world.events if e["type"] == "agent.activity"][-1]
    assert (told["pane_id"], told["text"], told.get("held_back_text")) == ("pw", _REPLY if sent else "", None if sent else _REPLY)


@pytest.mark.asyncio
async def test_as_shipped_what_was_said_before_the_pane_was_known_is_not_sent(world, monkeypatch) -> None:
    assert SHIPPED is False
    monkeypatch.setattr(app_module, "_SEND_LATE_REPLIES", SHIPPED)
    monkeypatch.setattr(app_module, "_HOOK_NEAR_S", 0.0)
    world.pane()
    world.mark()
    now = datetime.now(timezone.utc).isoformat()
    copy = world.transcript(NEW, origin=OLD, said=(now,))
    assert (await _reopen(world))["session_id"] == NEW
    await app_module._on_log_activity(replace(_turn_end(world, copy, NEW), text=_REPLY, timestamp=now))
    await _settled()
    told = [e["payload"] for e in world.events if e["type"] == "agent.activity"][-1]
    assert (told["event_type"], told["text"], told["held_back_text"]) == ("turn_complete", "", _REPLY)
    assert "msg_text" not in told


@pytest.mark.parametrize("after", [60.0, 0.0])
@pytest.mark.asyncio
async def test_with_late_replies_off_words_held_back_say_when_their_turn_began_if_that_is_sure(world, monkeypatch, after) -> None:
    monkeypatch.setattr(app_module, "_SEND_LATE_REPLIES", False)
    monkeypatch.setattr(app_module, "_HOOK_NEAR_S", 0.0)
    # The copy was made two minutes ago; a prompt stamped as it was made may be an older one.
    made = app_module.time.time() - 120
    monkeypatch.setitem(app_module._copy_made_at, NEW, datetime.fromtimestamp(made, timezone.utc).isoformat())
    monkeypatch.setitem(app_module._copy_known_at, NEW, made + 100)
    asked = datetime.fromtimestamp(made + after + 1, timezone.utc).isoformat()
    ended = datetime.fromtimestamp(made + after + 2, timezone.utc).isoformat()
    world.pane()
    path = world.transcript(NEW, said=(asked,))
    world.attribution.register_pane("pw", vendor="claude", cwd=str(world.ws), workspace_path=str(world.ws),
                                    explicit_session_id=NEW)
    end = _turn_end(world, path, NEW)
    await app_module._on_log_activity(replace(end, event_type="agent_active", detail="user", text="go on", timestamp=asked, dedup_key="0"))
    await app_module._on_log_activity(replace(end, text="---MSG-START--- to: boss\nall done\n---MSG-END---", timestamp=ended))
    await _settled()
    told = [e["payload"] for e in world.events if e["type"] == "agent.activity"][-1]
    assert told["pane_id"] == "pw" and told["held_back_text"]
    assert told.get("held_back_since") == (round(app_module.parse_event_time(asked) * 1000) if after else None)


@pytest.mark.parametrize("typed_by", ["navide", "the user"])
@pytest.mark.asyncio
async def test_with_late_replies_off_only_the_window_hears_of_a_first_prompt_navide_typed(world, monkeypatch, typed_by) -> None:
    monkeypatch.setattr(app_module, "_SEND_LATE_REPLIES", False)
    asked: list[Any] = []
    monkeypatch.setattr(app_module, "pane_prompt_listeners", [lambda *a: asked.append(a)])
    world.pane()
    world.mark(now=True)
    await asyncio.sleep(0.02)
    now = datetime.now(timezone.utc).isoformat()
    copy = world.transcript(NEW, origin=OLD, said=(now,))
    text = "[Navide MSG] from: boss\nwater them" if typed_by == "navide" else "water them"
    await app_module._on_log_activity(replace(
        _turn_end(world, copy, NEW), event_type="agent_active", detail="user", text=text, timestamp=now))
    told = [e["payload"] for e in world.events if e["type"] == "agent.activity"][-1]
    assert (told["pane_id"], told["text"]) == ("pw", "") and asked == []
    assert told.get("held_back_prompt") == (text if typed_by == "navide" else None)


@pytest.mark.parametrize("way", ["the CLI said it went on in it", "the user chose it", "it was the only newer one"])
@pytest.mark.asyncio
async def test_with_late_replies_off_old_words_are_held_back_however_the_pane_got_there(world, monkeypatch, way) -> None:
    from agent_team_backend import guard_hooks

    monkeypatch.setattr(app_module, "_SEND_LATE_REPLIES", False)
    monkeypatch.setattr(app_module, "_HOOK_NEAR_S", 0.0, raising=False)
    monkeypatch.setattr(app_module, "_following", asyncio.Lock())  # one per test loop
    by_hook = way.startswith("the CLI")
    world.pane(running=by_hook)
    world.transcript(OLD, said=(T1, T2))
    path = world.transcript(NEW, origin=OLD if way.startswith("it was") else None, said=(T1, T2, T3))
    if by_hook:
        term = SimpleNamespace(pane_id="pw", closed=False, started_monotonic=time.monotonic() - 60,
                               metadata={"guard_pane_token": "tok", "workspace_path": str(world.ws)})
        monkeypatch.setattr(app_module, "_PTY_OWNERS", {"t": SimpleNamespace(terminals={"t": term})})

        def start() -> None:
            TestClient(app_module.app, base_url="http://127.0.0.1").post("/hooks/claude", json={
                "session_id": NEW, "cwd": str(world.ws), "transcript_path": str(path),
                "hook_event_name": "SessionStart", "source": "resume",
            }, headers={hook_auth.HEADER: hook_auth.token(), "X-Agent-Team-Event": "session_start",
                        guard_hooks.PANE_TOKEN_HEADER: "tok"})
        await asyncio.to_thread(start)
    else:
        if way == "the user chose it":
            project = app_module.project_store.load_or_create(str(world.ws))
            project.panes[0].moved_from, project.panes[0].chosen_session = OLD, NEW
            app_module.project_store.save(project)
        assert (await _reopen(world))["session_id"] == NEW
        world.attribution.register_pane("pw", vendor="claude", cwd=str(world.ws), workspace_path=str(world.ws),
                                        explicit_session_id=NEW)
    assert _detected(world) == [("pw", NEW)]
    await app_module._on_log_activity(replace(_turn_end(world, path, NEW), text=_REPLY, timestamp=T3))
    await _settled()
    told = [e["payload"] for e in world.events if e["type"] == "agent.activity"]
    assert [e["pane_id"] for e in told] == ["pw"]
    assert (told[0]["text"], told[0].get("held_back_text")) == ("", _REPLY) and "msg_text" not in told[0]


@pytest.mark.asyncio
async def test_an_end_followed_by_more_work_is_not_told(world) -> None:
    world.pane()
    world.mark()
    copy = world.transcript(NEW, origin=OLD)
    other = world.transcript(NEWER, origin=OLD)
    await app_module._on_log_activity(_turn_end(world, copy, NEW))
    await app_module._on_log_activity(replace(_turn_end(world, copy, NEW), event_type="agent_active", dedup_key="2"))
    other.unlink()
    assert (await _reopen(world))["session_id"] == NEW
    assert "pw" not in _activity_panes(world)


# ── reopening ───────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_16_a_pane_that_is_not_running_is_moved_to_its_copy_before_it_opens(world) -> None:
    world.pane(running=False)
    world.mark()
    world.transcript(NEW, origin=OLD)
    answer = await _reopen(world)
    assert (answer["exists"], answer["session_id"], answer["newer"]) == (True, NEW, False)
    assert _detected(world) == [("pw", NEW)] and world.record().session_id == NEW


@pytest.mark.asyncio
async def test_a_closed_pane_claims_nothing(world) -> None:
    world.pane(running=False)
    world.mark()
    project = app_module.project_store.load_or_create(str(world.ws))
    project.panes[0].spawn_status = "removed"
    app_module.project_store.save(project)
    copy = world.transcript(NEW, origin=OLD)
    assert await _claim(path=str(copy)) == ""


def test_the_record_is_unchanged_for_panes_that_were_never_copied(world) -> None:
    world.pane()
    saved = app_module.project_store.peek(str(world.ws)).to_dict()["panes"][0]
    assert "copied_from" not in saved and "copied_at" not in saved
    world.mark()
    project = app_module.project_store.load_or_create(str(world.ws))
    assert project.to_dict()["panes"][0]["copied_from"] == OLD
    project.panes[0].session_id = NEW  # moved on, whoever moved it
    assert "copied_from" not in project.to_dict()["panes"][0]


# ── the hook ────────────────────────────────────────────────────────────────

def test_a_hook_of_the_copy_reaches_its_pane(world, monkeypatch) -> None:
    client = TestClient(app_module.app, base_url="http://127.0.0.1")
    client.headers[hook_auth.HEADER] = hook_auth.token()
    seen: list[tuple] = []
    monkeypatch.setattr(app_module, "hook_reply_listeners", [lambda p, t, e: seen.append((p, t))])
    world.pane()
    world.mark()
    copy = world.transcript(NEW, origin=OLD)
    resp = client.post("/hooks/claude", headers={"X-Agent-Team-Event": "stop"},
                       json={"session_id": NEW, "cwd": str(world.ws), "transcript_path": str(copy),
                             "last_assistant_message": "the plants are watered"})
    assert resp.status_code == 200
    assert seen == [("pw", "the plants are watered")]
    assert world.record().session_id == NEW


def _stop(w, path: Path, event: str = "stop", **said: Any) -> dict[str, Any]:
    client = TestClient(app_module.app, base_url="http://127.0.0.1")
    client.headers[hook_auth.HEADER] = hook_auth.token()
    w.events.clear()
    resp = client.post("/hooks/claude", headers={"X-Agent-Team-Event": event},
                       json={"session_id": OLD, "cwd": str(w.ws), "transcript_path": str(path), **said})
    assert resp.status_code == 200
    return next(e["payload"] for e in w.events if e["type"] == "agent.activity")


def test_a_stop_hook_hands_on_a_message_to_another_pane_and_nothing_else(world) -> None:
    world.pane()
    path = world.transcript(OLD)
    keys = {"vendor", "event_type", "workspace_path", "pane_id", "stage_id", "session_id", "cwd", "timestamp",
            "detail", "notification_type", "tool_key", "pending_subagents"}
    plain = _stop(world, path, last_assistant_message="the plants are watered")
    # Exactly what a turn end carried before; the backlog is there only with a terminal.
    assert set(plain) - {"output_backlog_bytes"} == keys
    assert (plain["pane_id"], plain["event_type"], plain["detail"]) == ("pw", "turn_complete", "hook:stop")
    assert _stop(world, path, last_assistant_message=_REPLY)["msg_text"] == _REPLY
    # A build whose hook does not say: known to be unknown. A turn the API ended is no such case.
    assert _stop(world, path)["msg_text"] is None
    assert "msg_text" not in _stop(world, path, event="stop_failure")


@pytest.mark.parametrize("read, said, kept", [
    ("the end", _REPLY, _REPLY),
    ("the prompt and the end", _REPLY, _REPLY),
    ("the end", "something else", ""),
    ("the end, stamped before a prompt already read", _REPLY, ""),
])
@pytest.mark.asyncio
async def test_the_first_turn_known_of_a_pane_keeps_the_words_the_log_brought(world, read, said, kept) -> None:
    """A pane just opened, restarted or woken: a short turn is read whole before its hook comes."""
    world.pane()
    path = world.transcript(OLD)
    end = _turn_end(world, path, OLD)
    asked, ended, later = (datetime.fromtimestamp(time.time() - ago, timezone.utc).isoformat() for ago in (3, 2, 1))
    prompt = replace(end, event_type="agent_active", detail="user", text="water them", dedup_key="0")
    if read != "the end":
        await app_module._on_log_activity(replace(prompt, timestamp=asked if read.startswith("the prompt") else later))
    await app_module._on_log_activity(replace(end, text=_REPLY, timestamp=ended))
    _stop(world, path, last_assistant_message=said)
    status = app_module._pane_activity["pw"]
    assert (status["source"], status["text"], status["log_ended"]) == ("hook", kept, bool(kept))


@pytest.mark.asyncio
async def test_a_message_the_log_already_brought_is_not_handed_on_again(world) -> None:
    world.pane()
    path = world.transcript(OLD)
    await app_module._on_log_activity(replace(_turn_end(world, path, OLD), text=_REPLY, timestamp=""))
    assert "msg_text" not in _stop(world, path, last_assistant_message=_REPLY)


@pytest.mark.parametrize("last", ["the plants are watered", _REPLY])
@pytest.mark.asyncio
async def test_a_stop_hook_hands_on_what_the_turn_wrote_before_its_last_words(world, last) -> None:
    """With the time and words the log reader gives them, so the window knows them again;
    not at all once the log has ended that turn."""
    world.pane()
    path = world.transcript(OLD)
    early = "---MSG-START--- to: boss\nhalf way\n---MSG-END---"
    now = datetime.now(timezone.utc).isoformat()
    with path.open("a", encoding="utf-8") as f:
        for reason, text in (("tool_use", early), ("end_turn", last)):
            f.write(json.dumps({"type": "assistant", "sessionId": OLD, "cwd": str(world.ws), "timestamp": now, "message": {
                "role": "assistant", "stop_reason": reason, "content": [{"type": "text", "text": text}]}}) + "\n")
    told = _stop(world, path, last_assistant_message=last)
    assert told["msg_text"] == (_REPLY if last == _REPLY else "")
    end = next(e for e in claude_vendor.ClaudeLogReader().parse_activity(path, set()) if e.event_type == "turn_complete")
    assert told["msg_items"] == end.turn_msg_items == [{"text": early, "timestamp": now}]
    # The turn before, which the log has got to, ended in the same words.
    app_module.forget_pane_activity("pw")
    app_module._record_pane_activity("pw", "turn_complete", last, source="log", event_wall=time.time() - 60)
    assert _stop(world, path, last_assistant_message=last)["msg_items"] == end.turn_msg_items
    app_module.forget_pane_activity("pw")
    await app_module._on_log_activity(replace(end, timestamp=LATER))
    later = _stop(world, path, last_assistant_message=last)
    assert "msg_text" not in later and "msg_items" not in later


def _token_stop(w, monkeypatch, path: Path, *, token: str = "tok", mid_turn: float | None = None,
                text: str = "the plants are watered", listeners: tuple = ()) -> list[tuple]:
    """A turn end of NEW told by a hook carrying a spawn token; "tok" is pane "pw"'s, up for
    a minute. ``mid_turn``: how long ago a turn of the pane's own session was at work."""
    from agent_team_backend import guard_hooks

    seen: list[tuple] = []
    monkeypatch.setattr(app_module, "hook_reply_listeners", [lambda p, t, e: seen.append((p, t)), *listeners])
    term = SimpleNamespace(pane_id="pw", closed=False, started_monotonic=time.monotonic() - 60,
                           metadata={"guard_pane_token": "tok", "workspace_path": str(w.ws)})
    monkeypatch.setattr(app_module, "_PTY_OWNERS", {"t": SimpleNamespace(terminals={"t": term})})
    if mid_turn is not None:
        app_module._record_pane_activity("pw", "agent_active", "", source="log", event_wall=time.time() - mid_turn)
    client = TestClient(app_module.app, base_url="http://127.0.0.1")
    resp = client.post("/hooks/claude", json={
        "session_id": NEW, "cwd": str(w.ws), "transcript_path": str(path), "last_assistant_message": text,
    }, headers={hook_auth.HEADER: hook_auth.token(), "X-Agent-Team-Event": "stop", guard_hooks.PANE_TOKEN_HEADER: token})
    assert resp.status_code == 200
    return seen


# None: it said nothing yet. 90 s ago: the turn the account ran out in, in the process before this one.
@pytest.mark.parametrize("mid_turn", [None, 90.0])
def test_a_copy_nobody_announced_reaches_its_pane_with_its_first_turn_end(world, monkeypatch, mid_turn) -> None:
    world.pane()
    world.transcript(OLD, said=(T1,))
    copy = world.transcript(NEW, origin=OLD, said=(T1, T2))
    assert _token_stop(world, monkeypatch, copy, mid_turn=mid_turn) == [("pw", "the plants are watered")]
    assert world.record().session_id == NEW and _detected(world) == [("pw", NEW)]
    told = [e["payload"] for e in world.events if e["type"] == "agent.activity"]
    assert [(e["pane_id"], e["event_type"]) for e in told] == [("pw", "turn_complete")]
    assert app_module._pane_activity["pw"]["event_type"] == "turn_complete"


async def _guessed_for_other(w, copy: Path, sid: str = "", named: str = "Water the plants", heard: bool = True) -> None:
    """The log reader saw the copy first and gave it to "other", the one pane without a
    session, whose window took it: recorded it, and named the pane after its words."""
    store = app_module.project_store
    w.pane("other", sid=sid, running=False)
    w.attribution.register_pane("other", vendor="claude", cwd=str(w.ws), workspace_path=str(w.ws), defer_baseline=True)
    w.attribution._panes["other"].baseline_pending = False  # it was there before the copy
    if heard:
        w.attribution.note_hook_session("other", "its-first-id")
    await app_module._on_log_activity(_turn_end(w, copy, NEW))
    assert _activity_panes(w) == ["other"]
    store.record_manual_pane_session(str(w.ws), pane_id="other", session_id=NEW)
    store.set_pane_auto_name(str(w.ws), pane_id="other", auto_name=named)
    w.events.clear()


@pytest.fixture()
def branched(world, monkeypatch) -> Path:
    monkeypatch.setattr(app_module, "_guesses_noted", set(), raising=False)
    monkeypatch.setattr(app_module, "_guess_notes", asyncio.Lock(), raising=False)
    world.pane()
    world.transcript(OLD, said=(T1,))
    return world.transcript(NEW, origin=OLD, said=(T1, T2))


def test_a_branch_guessed_for_another_pane_goes_to_the_pane_it_was_branched_in(world, monkeypatch, branched) -> None:
    asyncio.run(_guessed_for_other(world, branched))
    assert _token_stop(world, monkeypatch, branched) == [("pw", "the plants are watered")]
    assert world.attribution.pane_for_session(NEW)[0] == "pw"
    assert world.record().session_id == NEW and world.record("other").session_id == ""
    told = [(e["type"], e["payload"]["pane_id"]) for e in world.events if e["type"].startswith("session.")]
    assert told == [("session.released", "other"), ("session.detected", "pw")]


@pytest.mark.parametrize("saved", ["", "saved-sid"])
def test_a_pane_whose_window_was_loaded_anew_gets_back_what_it_was_on(world, monkeypatch, branched, saved) -> None:
    """The window that took the session is gone, and with it what it remembered."""
    store, ws = app_module.project_store, str(world.ws)
    asyncio.run(_guessed_for_other(world, branched, sid=saved))
    # The loaded window's pane has a new id, on the same record and the same CLI.
    store.record_manual_pane_spawn(ws, pane_id="other-2", previous_pane_id="other", agent="claude", session_id=NEW)
    monkeypatch.setattr(app_module, "_current_pane_id", lambda p: "other-2" if p == "other" else p)
    _token_stop(world, monkeypatch, branched)

    record = world.record("other-2")
    assert (record.session_id, record.auto_name) == (saved, "")
    now = {"session_id": saved, "auto_name": "", "auto_name_source": "", "own": False, "renamed": True}
    told = {"pane_id": "other-2", "session_id": NEW, "workspace_path": ws, "now": now}
    assert [e["payload"] for e in world.events if e["type"] == "session.released"] == [told]

    # No window was there: it is told when it asks, also by a backend started anew.
    monkeypatch.setattr(app_module, "project_store", ProjectStore())
    asked = {"workspace_path": ws}
    assert asyncio.run(_rpc("pane.released_sessions", asked)) == {"released": [told]}
    # Found on its own meanwhile: that one is said, not the one before.
    app_module.project_store.record_detected_session(ws, pane_id="other-2", session_id="own-sid")
    again = asyncio.run(_rpc("pane.released_sessions", asked))["released"]
    assert again[0]["now"] == {**now, "session_id": "own-sid", "own": True}
    # Put back in the window, which may still say an id from before: over, and nothing
    # of it is left in the record.
    asyncio.run(_rpc("pane.session_given_back", {**asked, "pane_id": "other", "session_id": NEW}))
    assert asyncio.run(_rpc("pane.released_sessions", asked)) == {"released": []}
    raw = app_module.project_store.peek(ws).to_dict()["panes"]
    assert not any("session_before" in p for p in raw)


def test_a_pane_that_went_on_in_its_own_session_first_gets_its_name_back(world, monkeypatch, branched) -> None:
    asyncio.run(_guessed_for_other(world, branched))
    app_module.project_store.record_detected_session(str(world.ws), pane_id="other", session_id="own-sid")
    _token_stop(world, monkeypatch, branched)
    assert (world.record("other").session_id, world.record("other").auto_name) == ("own-sid", "")
    told = next(e["payload"] for e in world.events if e["type"] == "session.released")
    assert told["now"] == {"session_id": "own-sid", "auto_name": "", "auto_name_source": "", "own": True, "renamed": True}


def test_a_pane_that_was_not_renamed_is_not_said_to_have_been(world, monkeypatch, branched) -> None:
    asyncio.run(_guessed_for_other(world, branched, named=""))
    _token_stop(world, monkeypatch, branched)
    told = next(e["payload"] for e in world.events if e["type"] == "session.released")
    assert told["now"]["renamed"] is False


def _started_anew(w, monkeypatch) -> None:
    """The whole app was closed and opened again: only what is on disk is left."""
    monkeypatch.setattr(app_module, "project_store", ProjectStore())
    monkeypatch.setattr(app_module, "attribution", Attribution(
        list(app_module.attribution._readers.values()), workspaces_path=w.tmp / "associations-anew.json"))
    monkeypatch.setattr(app_module, "_guesses_noted", set())
    monkeypatch.setattr(app_module, "_register_workspace_and_backfill", lambda _ws: None)
    monkeypatch.setattr(app_module, "_following", asyncio.Lock())
    monkeypatch.setattr(app_module, "_guess_notes", asyncio.Lock())
    w.events.clear()


def _panes_loaded(w) -> dict[str, tuple[str, str]]:
    answer = asyncio.run(_rpc("project.peek", {"workspace_path": str(w.ws)}))
    return {p["pane_id"]: (p["session_id"], p["auto_name"]) for p in answer["project"]["panes"]}


@pytest.mark.parametrize("saved", ["", "saved-sid"])
def test_a_branch_guessed_for_another_pane_is_given_back_when_all_was_closed_first(world, monkeypatch, branched, saved) -> None:
    asyncio.run(_guessed_for_other(world, branched, sid=saved))
    _started_anew(world, monkeypatch)
    # Before any pane is opened, and what the window is given says so already.
    assert _panes_loaded(world) == {"pw": (OLD, ""), "other": (saved, "")}
    released = asyncio.run(_rpc("pane.released_sessions", {"workspace_path": str(world.ws)}))["released"]
    assert [(r["pane_id"], r["session_id"], r["now"]["renamed"]) for r in released] == [("other", NEW, True)]
    # The pane it was branched in goes on in it as it is opened: it is certain.
    assert asyncio.run(app_module._follow_only_newer(str(world.ws), "pw", OLD)) == NEW
    assert world.record().session_id == NEW and world.record("other").session_id == saved


@pytest.mark.parametrize("why", ["cleared", "proven", "of a closed pane", "still running", "its hooks never came", "its own"])
def test_a_guess_is_kept_unless_both_signs_say_it_is_another_panes(world, monkeypatch, branched, why) -> None:
    ws = str(world.ws)
    if why == "cleared":  # a conversation /clear began names no other
        branched = world.transcript(NEW, said=(T2,))
    if why == "its own":  # what it was on before went on in it as well
        world.transcript(OLD, origin="saved-sid", said=(T1,))
        branched = world.transcript(NEW, origin="saved-sid", said=(T1, T2))
    asyncio.run(_guessed_for_other(
        world, branched, sid="saved-sid" if why == "its own" else "", heard=why != "its hooks never came"))
    store = app_module.project_store
    if why == "proven":
        store.settle_session_before(ws, pane_ids={"other"}, session_id=NEW, released=False)
    if why == "of a closed pane":
        project = store.peek(ws)
        next(p for p in project.panes if p.pane_id == "pw").spawn_status = "removed"
        store.save(project)
    if why == "still running":  # only the window was loaded anew
        monkeypatch.setattr(app_module, "_register_workspace_and_backfill", lambda _ws: None)
    else:
        _started_anew(world, monkeypatch)
    assert _panes_loaded(world)["other"] == (NEW, "Water the plants")
    assert world.events == []


def test_a_starting_clis_hook_is_heard_and_leaves_its_pane_open_to_a_guess(world, monkeypatch, branched) -> None:
    from agent_team_backend import guard_hooks

    world.pane("other", sid="", running=False)
    world.attribution.register_pane("other", vendor="claude", cwd=str(world.ws), workspace_path=str(world.ws), defer_baseline=True)
    world.attribution._panes["other"].baseline_pending = False
    assert not world.attribution.heard_from("other")
    term = SimpleNamespace(pane_id="other", closed=False, started_monotonic=time.monotonic(),
                           metadata={"guard_pane_token": "other-tok", "workspace_path": str(world.ws)})
    monkeypatch.setattr(app_module, "_PTY_OWNERS", {"t": SimpleNamespace(terminals={"t": term})})
    TestClient(app_module.app, base_url="http://127.0.0.1").post("/hooks/claude", json={
        "session_id": "its-first-id", "cwd": str(world.ws), "hook_event_name": "SessionStart", "source": "startup",
    }, headers={hook_auth.HEADER: hook_auth.token(), "X-Agent-Team-Event": "session_start", guard_hooks.PANE_TOKEN_HEADER: "other-tok"})
    asyncio.run(app_module._on_log_activity(_turn_end(world, branched, NEW)))
    kept = world.record("other").session_before
    assert (kept["taken"], kept["heard"]) == (NEW, True)


@pytest.mark.parametrize("sink", ["activity", "tokens"])
def test_a_session_taken_while_the_guess_was_written_is_told_to_the_pane_that_took_it(world, monkeypatch, branched, sink) -> None:
    store = app_module.project_store
    note = store.note_session_before

    def late(ws: str, **kw: Any) -> None:
        assert world.attribution.claim_session_for_pane(vendor="claude", pane_id="pw", session_id=NEW)
        note(ws, **kw)

    monkeypatch.setattr(store, "note_session_before", late)
    _open_to_a_guess(world)
    if sink == "activity":
        asyncio.run(app_module._on_log_activity(_turn_end(world, branched, NEW)))
        told = _activity_panes(world)
    else:
        counted: list[str] = []
        monkeypatch.setattr(app_module.tokens_store, "record", lambda *_a, **k: counted.append(k["pane_id"]) or True)
        monkeypatch.setattr(app_module.cost_ledger, "record", lambda _u, _ws, pane_id, _p: counted.append(pane_id))
        monkeypatch.setattr(app_module, "track_live_session", lambda **k: counted.append(k["pane_id"]))
        monkeypatch.setattr(app_module, "_schedule_tokens_broadcast", lambda _ws: None)
        asyncio.run(app_module._on_log_token_usage(TokenUsage(
            vendor="claude", input_tokens=1, output_tokens=1, cwd=str(world.ws), session_id=NEW,
            file_path=str(branched), dedup_key="u-1", timestamp=T2)))
        told = counted
    assert told and set(told) == {"pw"}
    assert world.record("other").session_before == {}


def _open_to_a_guess(w) -> None:
    w.pane("other", sid="", running=False)
    w.attribution.register_pane("other", vendor="claude", cwd=str(w.ws), workspace_path=str(w.ws), defer_baseline=True)
    w.attribution._panes["other"].baseline_pending = False


def test_the_old_words_a_branch_starts_with_are_told_to_the_pane_it_was_branched_in(world, monkeypatch, branched) -> None:
    """``/branch`` of a conversation from before this start, as shipped: the first record
    of the copy is older than this process, so where the copy came from is read."""
    monkeypatch.setattr(app_module, "_SEND_LATE_REPLIES", SHIPPED)
    _open_to_a_guess(world)
    reader = next(r for r in app_module._readers if r.vendor == "claude")
    forked_from = reader.forked_from
    took: list[Any] = []

    def late(path: Path) -> str:  # the hook of the pane it was branched in comes as that is read
        if not took:
            took.append(world.attribution.claim_session_for_pane(vendor="claude", pane_id="pw", session_id=NEW))
        return forked_from(path)

    monkeypatch.setattr(reader, "forked_from", late)
    webhooks: list[str] = []
    monkeypatch.setattr(app_module, "_note_webhook_session", lambda pane_id, *_a: webhooks.append(pane_id))
    asyncio.run(app_module._on_log_activity(
        replace(_turn_end(world, branched, NEW), event_type="agent_active", detail="assistant", timestamp=T1)))
    assert took[0].released_pane == "other"
    assert _activity_panes(world) == ["pw"] and webhooks == ["pw"]


def test_the_live_tally_is_noted_before_the_cost_is_written(world, monkeypatch, branched) -> None:
    """A pane that takes the session while that is written takes it off the guessed one's
    tally: put there afterwards, it would stay."""
    _open_to_a_guess(world)
    tally: list[str] = []
    at_write: list[list[str]] = []
    monkeypatch.setattr(app_module.tokens_store, "record", lambda *_a, **_k: True)
    monkeypatch.setattr(app_module.cost_ledger, "record", lambda *_a: at_write.append(list(tally)))
    monkeypatch.setattr(app_module, "track_live_session", lambda **k: tally.append(k["pane_id"]))
    monkeypatch.setattr(app_module, "_schedule_tokens_broadcast", lambda _ws: None)
    asyncio.run(app_module._on_log_token_usage(TokenUsage(
        vendor="claude", input_tokens=1, output_tokens=1, cwd=str(world.ws), session_id=NEW,
        file_path=str(branched), dedup_key="u-1", timestamp=T2)))
    assert at_write == [["other"]] and tally == ["other"]


def test_the_cost_is_written_though_the_live_tally_could_not_be(world, monkeypatch, branched) -> None:
    import sqlite3

    def broken(**_k: Any) -> None:
        raise sqlite3.OperationalError("database is locked")

    _open_to_a_guess(world)
    written: list[str] = []
    monkeypatch.setattr(app_module.tokens_store, "record", lambda *_a, **_k: True)
    monkeypatch.setattr(app_module.cost_ledger, "record", lambda _u, _ws, pane_id, _p: written.append(pane_id))
    monkeypatch.setattr(app_module, "track_live_session", broken)
    monkeypatch.setattr(app_module, "_schedule_tokens_broadcast", lambda _ws: None)
    asyncio.run(app_module._on_log_token_usage(TokenUsage(
        vendor="claude", input_tokens=1, output_tokens=1, cwd=str(world.ws), session_id=NEW,
        file_path=str(branched), dedup_key="u-1", timestamp=T2)))
    assert written == ["other"]


def test_what_was_kept_goes_too_when_the_panes_hook_came_while_it_was_written(world, monkeypatch, branched) -> None:
    store = app_module.project_store
    note = store.note_session_before

    def late(ws: str, **kw: Any) -> None:
        assert world.attribution.note_hook_session("other", NEW)
        store.settle_session_before(ws, pane_ids={"other"}, session_id=NEW, released=False)  # nothing there yet
        note(ws, **kw)

    monkeypatch.setattr(store, "note_session_before", late)
    asyncio.run(_guessed_for_other(world, branched))
    assert world.record("other").session_before == {}


def test_both_windows_are_told_though_the_record_could_not_be_written(world, monkeypatch, branched) -> None:
    import sqlite3

    asyncio.run(_guessed_for_other(world, branched))

    def broken(*_a: Any, **_k: Any) -> None:
        raise sqlite3.OperationalError("database is locked")

    for name in ("release_guessed_session", "release_pane_session"):  # the latter: its name before
        monkeypatch.setattr(ProjectStore, name, broken, raising=False)
    assert _token_stop(world, monkeypatch, branched) == [("pw", "the plants are watered")]
    told = [(e["type"], e["payload"]["pane_id"]) for e in world.events if e["type"].startswith("session.")]
    assert told == [("session.released", "other"), ("session.detected", "pw")]


def test_what_was_kept_is_dropped_once_the_panes_own_hook_names_the_session(world, monkeypatch, branched) -> None:
    asyncio.run(_guessed_for_other(world, branched, sid="saved-sid"))
    assert world.record("other").session_before["session_id"] == "saved-sid"
    term = SimpleNamespace(pane_id="other", closed=False, started_monotonic=time.monotonic() - 60,
                           metadata={"guard_pane_token": "other-tok", "workspace_path": str(world.ws)})
    from agent_team_backend import guard_hooks

    monkeypatch.setattr(app_module, "_PTY_OWNERS", {"t": SimpleNamespace(terminals={"t": term})})
    TestClient(app_module.app, base_url="http://127.0.0.1").post("/hooks/claude", json={
        "session_id": NEW, "cwd": str(world.ws),
    }, headers={hook_auth.HEADER: hook_auth.token(), "X-Agent-Team-Event": "stop", guard_hooks.PANE_TOKEN_HEADER: "other-tok"})
    assert world.record("other").session_before == {} and world.record("other").session_id == NEW
    # So the copy is that pane's, and a hook of the other pane takes nothing.
    _token_stop(world, monkeypatch, branched)
    assert world.attribution.pane_for_session(NEW)[0] == "other" and world.record("other").session_id == NEW


def test_a_copy_of_a_copy_that_said_nothing_reaches_its_pane(world, monkeypatch) -> None:
    world.pane()
    world.transcript(OLD, said=(T1,))
    world.transcript(NEWER, origin=OLD, said=(T1,))
    copy = world.transcript(NEW, origin=NEWER, said=(T1, T2))
    assert _token_stop(world, monkeypatch, copy) == [("pw", "the plants are watered")]
    assert world.record().session_id == NEW


@pytest.mark.asyncio
async def test_what_a_copy_wrote_before_its_last_words_is_handed_on_once_at_its_stop(world, monkeypatch) -> None:
    """The log read it while no pane held the copy; the Stop hook that tells whose it
    is finds the same words in the transcript, and does not hand them on again."""
    world.pane()
    world.transcript(OLD, said=(T1,))
    now = datetime.now(timezone.utc).isoformat()
    copy = world.transcript(NEW, origin=OLD, said=(T1, now))
    early = "---MSG-START--- to: boss\nhalf way\n---MSG-END---"
    with copy.open("a", encoding="utf-8") as f:
        for reason, text in (("tool_use", early), ("end_turn", "the plants are watered")):
            f.write(json.dumps({"type": "assistant", "sessionId": NEW, "cwd": str(world.ws), "timestamp": now, "message": {
                "role": "assistant", "stop_reason": reason, "content": [{"type": "text", "text": text}]}}) + "\n")
    end = next(e for e in claude_vendor.ClaudeLogReader().parse_activity(copy, set()) if e.event_type == "turn_complete")
    await app_module._on_log_activity(end)
    await asyncio.to_thread(_token_stop, world, monkeypatch, copy)
    told = [e["payload"] for e in world.events if e["type"] == "agent.activity" and "msg_items" in e["payload"]]
    assert [(t["pane_id"], t["msg_text"], t["msg_items"]) for t in told] == [("pw", "", [{"text": early, "timestamp": now}])]


@pytest.mark.parametrize("case", ["no origin", "came from another", "not its token", "started by the agent"])
def test_a_turn_end_that_is_not_the_pane_s_own_cli_is_not_claimed(world, monkeypatch, case) -> None:
    world.pane()
    world.transcript(OLD, said=(T1,))
    path = world.transcript(NEW, origin={"no origin": None, "came from another": "somebody-else"}.get(case, OLD), said=(T1, T2))
    # A `claude -p` with a fork of the pane's session, run inside a turn of the pane.
    assert _token_stop(world, monkeypatch, path, token="other" if case == "not its token" else "tok",
                       mid_turn=5.0 if case == "started by the agent" else None) == []
    assert world.record().session_id == OLD and _detected(world) == []


def test_a_conversation_another_pane_holds_is_not_taken_by_token(world, monkeypatch) -> None:
    world.pane()
    world.pane("p2", NEW)
    path = world.transcript(NEW, origin=OLD, said=(T1, T2))
    assert _token_stop(world, monkeypatch, path) == [("p2", "the plants are watered")]
    assert (world.record().session_id, world.record("p2").session_id) == (OLD, NEW)
