"""pane_commands: which panes' own commands were set on this machine."""

from __future__ import annotations

import asyncio
import shutil
import sqlite3
import threading
import time
from pathlib import Path

import pytest

from agent_team_backend import app, folder_start, pane_commands, ws_handlers
from agent_team_backend.db import Database, WorkspaceDatabases
from agent_team_backend.pane_commands import PaneCommands
from agent_team_backend.projects import ProjectStore
from agent_team_backend.workspace_memory import WorkspaceMemory

MINE = "claude --add-dir ../docs"
OTHER = "sh -c ./setup"
ID = "0f0e0d0c-1111-4222-8333-444455556666"


@pytest.fixture
def db(tmp_path: Path) -> Database:
    return Database(tmp_path / "store" / "navide.db")


@pytest.fixture
def memory(db: Database, monkeypatch: pytest.MonkeyPatch) -> WorkspaceMemory:
    found = WorkspaceMemory(db)
    monkeypatch.setattr(app, "workspace_memory", found)
    return found


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> ProjectStore:
    found = ProjectStore(WorkspaceDatabases())
    monkeypatch.setattr(app, "project_store", found)
    return found


@pytest.fixture
def known(db: Database, memory: WorkspaceMemory, store: ProjectStore, monkeypatch: pytest.MonkeyPatch) -> PaneCommands:
    folder_start._reset_for_test()
    found = PaneCommands(db)
    monkeypatch.setattr(app, "pane_commands", found)
    monkeypatch.setattr(pane_commands, "_WAIT_S", 0.3)
    return found


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    path = tmp_path / "project"
    path.mkdir()
    return path


class _Window:
    navide_window = ui_bus_ready = True
    window_id = "w"
    dead = False

    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send_json(self, message: dict) -> None:
        self.sent.append(message)


async def _call(handler, payload: dict, window: _Window | None = None) -> dict:
    window = window or _Window()
    await handler(window, "m", "x", payload)
    return [m for m in window.sent if m.get("id") == "m"][-1]


async def _spawn(folder: Path, pane: str, command: str, window: _Window | None = None, **more) -> None:
    answer = await _call(ws_handlers.manual_pane_spawn, {
        "workspace_path": str(folder), "pane_id": pane, "agent": "claude", "command": command, **more}, window)
    assert answer["ok"]


async def _check(folder: Path, **commands: str) -> dict:
    answer = await _call(ws_handlers.pane_commands_check, {
        "workspace_path": str(folder), "items": [{"pane_id": p, "command": c} for p, c in commands.items()]})
    return answer["payload"]


async def _knows(folder: Path, pane: str, command: str) -> bool:
    answer = await _check(folder, **{pane: command})
    assert answer["status"] == "ok"
    return answer["known"][pane]


# --- what adds to it ----------------------------------------------------------


async def test_a_command_the_window_wrote_down_is_known(known, folder) -> None:
    await _spawn(folder, "a", MINE, command_trusted=True)
    assert await _check(folder, a=MINE, b=MINE, c="") == {
        "status": "ok", "folder_used": False, "known": {"a": True, "b": False, "c": False}, "rejected": {}}
    assert not await _knows(folder, "a", OTHER)


@pytest.mark.parametrize("flag", [{}, {"command_trusted": False}, {"command_trusted": "true"}, {"command_trusted": 1}])
async def test_without_the_flag_nothing_is_added(known, folder, flag) -> None:
    await _spawn(folder, "a", MINE, **flag)
    assert not await _knows(folder, "a", MINE)


async def test_only_a_main_window_adds(known, folder) -> None:
    window = _Window()
    window.ui_bus_ready = False
    await _spawn(folder, "a", MINE, window, command_trusted=True)
    answer = await _call(ws_handlers.pane_commands_confirm, {
        "workspace_path": str(folder), "pane_id": "a", "command": MINE}, window)
    assert answer["payload"] == {"ok": False}
    assert not await _knows(folder, "a", MINE)


async def test_a_yes_makes_it_known(known, folder) -> None:
    await _spawn(folder, "a", OTHER)
    answer = await _call(ws_handlers.pane_commands_confirm, {
        "workspace_path": str(folder), "pane_id": "a", "command": OTHER})
    assert answer["payload"] == {"ok": True}
    assert await _knows(folder, "a", OTHER) and not await _knows(folder, "a", MINE)


# --- a pane under a new id ------------------------------------------------------


async def test_a_held_pane_is_known_under_its_new_id(known, folder) -> None:
    await _spawn(folder, "a", MINE, command_trusted=True)
    await _spawn(folder, "b", MINE, previous_pane_id="a", command_trusted=False)
    assert await _knows(folder, "b", MINE) and await _knows(folder, "a", MINE)


async def test_a_command_not_known_stays_so_however_often_it_is_held(known, folder) -> None:
    await _spawn(folder, "a", OTHER)
    for old, new in ("ab", "bc", "cd"):
        await _spawn(folder, new, OTHER, previous_pane_id=old, command_trusted=False)
    assert not await _knows(folder, "d", OTHER)
    await _spawn(folder, "e", OTHER, previous_pane_id="d", command_trusted=True)
    assert not await _knows(folder, "e", OTHER)  # said to be trusted, but its source never was known


@pytest.mark.parametrize("sent", [MINE, f"claude --resume {ID}"])
async def test_a_known_command_still_runs_after_three_resumes(known, folder, sent) -> None:
    """A window resumes with the command it kept, or with the resume itself."""
    await _spawn(folder, "a", MINE, command_trusted=True)
    for old, new in ("ab", "bc", "cd"):
        await _spawn(folder, new, sent, previous_pane_id=old, command_trusted=False)
    assert await _knows(folder, "d", MINE)
    assert await _knows(folder, "d", sent) is (sent == MINE)
    await _spawn(folder, "e", MINE, previous_pane_id="d")  # started anew after that
    assert await _knows(folder, "e", MINE)


async def test_a_copy_of_a_record_is_as_known_as_its_source(known, folder) -> None:
    await _spawn(folder, "a", MINE, command_trusted=True)
    await _spawn(folder, "x", OTHER)
    for n in range(2):
        await _spawn(folder, f"a{n}", MINE, command_from="a")
        await _spawn(folder, f"x{n}", OTHER, command_from="x", command_trusted=True)
        assert await _knows(folder, f"a{n}", MINE) and not await _knows(folder, f"x{n}", OTHER)


async def test_a_command_tidied_on_the_way_back_is_still_known(known, folder) -> None:
    await _spawn(folder, "a", f"claude --session-id {ID} --add-dir x", command_trusted=True)
    await _spawn(folder, "b", "claude --add-dir x", previous_pane_id="a")
    await _spawn(folder, "c", "opencode --auto run", command_trusted=True)
    await _spawn(folder, "d", "opencode run", previous_pane_id="c")
    assert await _knows(folder, "b", "claude --add-dir x") and await _knows(folder, "d", "opencode run")
    assert await _knows(folder, "a", "claude --add-dir x")


@pytest.mark.parametrize("a, b", [
    ("claude --session-id x;sh -c y", "claude"), ("kilo --auto", "kilo"), ("claude --auto", "claude"),
    (f"claude --session-id {ID};sh", "claude"), ("sh opencode --auto", "sh opencode"),
])
def test_only_what_the_window_drops_is_dropped(a, b) -> None:
    assert pane_commands.tidy(a) != pane_commands.tidy(b)


async def test_a_changed_command_is_known_only_when_said_to_be_trusted_and_its_source_was(known, folder) -> None:
    await _spawn(folder, "a", MINE, command_trusted=True)
    await _spawn(folder, "b", OTHER, previous_pane_id="a")
    assert not await _knows(folder, "b", OTHER)
    await _spawn(folder, "c", OTHER, previous_pane_id="a", command_trusted=True)
    assert await _knows(folder, "c", OTHER) and not await _knows(folder, "c", MINE)


# --- another folder, another start ------------------------------------------------


async def test_another_folder_in_the_same_place_is_another_one(known, folder, tmp_path) -> None:
    await _spawn(folder, "a", MINE, command_trusted=True)
    app.project_store._databases.close_all()
    folder.rename(tmp_path / "moved")
    folder.mkdir()
    assert not await _knows(folder, "a", MINE)


async def test_it_is_kept_over_a_relaunch_and_holds_no_command(known, folder, db) -> None:
    await _spawn(folder, "a", MINE, command_trusted=True)
    app.pane_commands = PaneCommands(db)
    assert await _knows(folder, "a", MINE)
    assert "add-dir" not in str(db.kv_get("pane_commands"))


async def test_what_could_not_be_written_down_goes_with_the_next_write(known, folder, db, monkeypatch) -> None:
    write = db.kv_set
    monkeypatch.setattr(db, "kv_set", lambda *_a, **_k: (_ for _ in ()).throw(OSError("full")))
    await _spawn(folder, "a", MINE, command_trusted=True)  # the pane is recorded either way
    assert await _knows(folder, "a", MINE)
    monkeypatch.setattr(db, "kv_set", write)
    await _check(folder, a=MINE)
    app.pane_commands = PaneCommands(db)
    assert await _knows(folder, "a", MINE)


# --- folders in use before --------------------------------------------------------


def _before(store: ProjectStore, folder: Path, **commands: str) -> None:
    for pane, command in commands.items():
        store.record_manual_pane_spawn(str(folder), pane_id=pane, agent="claude", command=command)


async def test_what_was_there_before_is_known_and_read_once(known, memory, store, folder, tmp_path) -> None:
    new = tmp_path / "new"
    new.mkdir()
    _before(store, folder, a=MINE)
    _before(store, new, a=OTHER)
    memory.mark_trusted(str(folder), "earlier")
    known.freeze(memory)
    memory.mark_trusted(str(new), "earlier")
    known.freeze(memory)  # not added to later
    await known.read_all()
    assert await _knows(folder, "a", MINE) and not await _knows(new, "a", OTHER)
    _before(store, folder, later=OTHER)
    await known.read_all()
    assert not await _knows(folder, "later", OTHER)


async def test_a_check_reads_the_folder_first_when_that_was_not_done(known, memory, store, folder) -> None:
    _before(store, folder, a=MINE)
    memory.mark_trusted(str(folder), "earlier")
    known.freeze(memory)
    answer = await _check(folder, a=MINE)
    assert answer == {"status": "ok", "folder_used": True, "known": {"a": True}, "rejected": {}}


async def test_a_first_pass_that_failed_or_was_cut_short_is_done_again(
    known, memory, store, folder, tmp_path, db, monkeypatch,
) -> None:
    second = tmp_path / "second"
    second.mkdir()
    for path in (folder, second):
        _before(store, path, a=MINE)
        memory.mark_trusted(str(path), "earlier")
    known.freeze(memory)
    read = pane_commands._in_records

    def broken(path):
        if path.endswith("second"):
            raise OSError("locked")
        return read(path)

    monkeypatch.setattr(pane_commands, "_in_records", broken)
    await known.read_all()
    assert await _knows(folder, "a", MINE)
    assert (await _check(second, a=MINE)) == {"status": "unavailable", "folder_used": False, "known": {"a": False}, "rejected": {}}
    monkeypatch.setattr(pane_commands, "_in_records", read)
    app.pane_commands = PaneCommands(db)  # the next launch
    app.pane_commands.freeze(memory)
    await app.pane_commands.read_all()
    assert await _knows(second, "a", MINE) and await _knows(folder, "a", MINE)


async def test_a_first_pass_that_takes_long_is_not_waited_for_without_end(known, memory, store, folder, monkeypatch) -> None:
    _before(store, folder, a=MINE)
    memory.mark_trusted(str(folder), "earlier")
    known.freeze(memory)
    read, go = pane_commands._in_records, threading.Event()
    monkeypatch.setattr(pane_commands, "_in_records", lambda path: go.wait(20) and read(path))
    began = time.monotonic()
    assert (await _check(folder, a=MINE))["status"] == "unavailable"
    assert time.monotonic() - began < 2
    go.set()
    await known.read_all()
    assert await _knows(folder, "a", MINE)


async def test_a_pane_renamed_before_the_first_pass_is_known_after_it(known, memory, store, folder) -> None:
    _before(store, folder, a=MINE, b=MINE)
    memory.mark_trusted(str(folder), "earlier")
    known.freeze(memory)
    await _spawn(folder, "a2", MINE, previous_pane_id="a", command_trusted=False)
    await _spawn(folder, "b2", OTHER, previous_pane_id="b", command_trusted=False)
    await known.read_all()
    assert await _knows(folder, "a2", MINE)
    assert not await _knows(folder, "b2", OTHER)  # nor does the first pass take what came after it


def _panel(folder: Path, pane: str, command: str) -> None:
    ws_handlers._record_dock_spawn({"pane_id": pane}, {
        "workspace_path": str(folder), "surface": "editor", "window_kind": "editor", "cli_command": command}, "claude")


@pytest.mark.parametrize("relaunch", [False, True])
@pytest.mark.parametrize("way", ["slow", "fails", "no answer", "another window", "panel", "same id"])
async def test_what_is_written_before_the_first_pass_is_not_from_before(
    known, memory, store, folder, db, monkeypatch, way, relaunch,
) -> None:
    _before(store, folder, a=MINE)
    memory.mark_trusted(str(folder), "earlier")
    known.freeze(memory)
    new = "a" if way == "same id" else "new"
    with monkeypatch.context() as m:
        go = threading.Event()
        read = pane_commands._in_records
        m.setattr(pane_commands, "_in_records", lambda path: go.wait(20) and read(path))
        window = _Window()
        if way == "fails":
            async def broken(*_args):
                raise OSError("locked")

            m.setattr(known, "_read", broken)
        elif way == "no answer":
            async def nowhere(*_args):
                return "", 0

            m.setattr(known, "_where", nowhere)
        elif way == "another window":
            window.ui_bus_ready = False
        if way == "panel":
            await asyncio.to_thread(_panel, folder, new, OTHER)
        else:
            await _spawn(folder, new, OTHER, window)
        assert next(p for p in store.peek(str(folder)).panes if p.pane_id == new).command == OTHER
        go.set()
        if known._reading:
            await asyncio.wait(set(known._reading.values()), timeout=10)
    if relaunch:
        app.pane_commands = PaneCommands(db)
        app.pane_commands.freeze(memory)
    await app.pane_commands.read_all()
    assert not await _knows(folder, new, OTHER)
    assert await _knows(folder, "a", MINE) is (way != "same id")
    assert app.pane_commands._new == {}


async def test_a_yes_before_the_first_pass_is_not_replaced_by_it(known, memory, store, folder, monkeypatch) -> None:
    _before(store, folder, a=MINE)
    memory.mark_trusted(str(folder), "earlier")
    known.freeze(memory)
    with monkeypatch.context() as m:
        m.setattr(pane_commands, "_in_records", lambda path: 1 / 0)
        await known.confirm(str(folder), "a", OTHER)
    await known.read_all()
    assert await _knows(folder, "a", OTHER) and not await _knows(folder, "a", MINE)


async def test_another_spelling_of_a_folder_still_to_be_read_is_the_same_one(known, memory, folder) -> None:
    memory.mark_trusted(str(folder), "earlier")
    known.freeze(memory)
    known.writing(str(folder).upper(), "a")
    known.writing(str(folder) + "-2", "b")
    assert list(known._new.values()) == [["a"]]


async def test_a_path_that_is_not_whole_is_the_folder_it_is_written_to(known, memory, store, folder, monkeypatch) -> None:
    _before(store, folder, a=MINE)
    memory.mark_trusted(str(folder), "earlier")
    known.freeze(memory)
    monkeypatch.chdir(folder.parent)
    await _spawn(Path(folder.name), "new", OTHER)
    assert {p.pane_id for p in store.peek(str(folder)).panes} == {"a", "new"}
    await known.read_all()
    assert await _knows(folder, "a", MINE) and not await _knows(folder, "new", OTHER)


@pytest.mark.parametrize("missed", ["the new pane", "the end of the first pass"])
@pytest.mark.parametrize("then", ["check", "quit"])
async def test_what_could_not_be_written_down_is_before_the_next_launch(
    known, memory, store, folder, db, monkeypatch, missed, then,
) -> None:
    _before(store, folder, a=MINE)
    memory.mark_trusted(str(folder), "earlier")
    known.freeze(memory)
    with monkeypatch.context() as m:
        if missed == "the new pane":
            m.setattr(pane_commands, "_in_records", lambda path: 1 / 0)  # it stays to be read
        with m.context() as busy:
            busy.setattr(db, "kv_set", lambda *_a, **_k: 1 / 0)
            if missed == "the new pane":
                await _spawn(folder, "new", OTHER)
            else:
                await known.read_all()
        if then == "check":
            await _check(folder, a=MINE)
        else:
            known.flush()
    if missed != "the new pane":
        _before(store, folder, new=OTHER)  # written with nothing left to note
    app.pane_commands = PaneCommands(db)  # the next launch
    app.pane_commands.freeze(memory)
    await app.pane_commands.read_all()
    assert await _knows(folder, "a", MINE) and not await _knows(folder, "new", OTHER)


async def test_the_event_loop_does_not_wait_for_a_busy_database(known, memory, folder, db) -> None:
    memory.mark_trusted(str(folder), "earlier")
    known.freeze(memory)
    await known.read_all()
    app.pane_commands = PaneCommands(db)  # the next launch
    app.pane_commands.freeze(memory)
    longest = 0.0

    async def ticks() -> None:
        nonlocal longest
        while True:
            began = time.monotonic()
            await asyncio.sleep(0.01)
            longest = max(longest, time.monotonic() - began)

    other = sqlite3.connect(db.path, isolation_level=None)
    other.execute("BEGIN EXCLUSIVE")
    ticking = asyncio.ensure_future(ticks())
    try:
        began = time.monotonic()
        yes = asyncio.ensure_future(app.pane_commands.confirm(str(folder), "a", MINE))
        await asyncio.sleep(0.1)
        await asyncio.gather(yes, _check(folder, a=MINE))
        assert longest < 0.3 and time.monotonic() - began < 4
    finally:
        ticking.cancel()
        other.execute("ROLLBACK")
        other.close()
    assert await _knows(folder, "a", MINE)


async def test_a_folder_on_a_disk_that_is_not_connected_is_read_once_it_is(
    known, memory, store, tmp_path, db, monkeypatch,
) -> None:
    monkeypatch.setattr(folder_start, "_disk", lambda path: "disk" if f"{tmp_path.resolve()}/disk" in path else "")
    folder = tmp_path / "disk" / "project"
    folder.mkdir(parents=True)
    _before(store, folder, a=MINE)
    memory.mark_trusted(str(folder), "earlier")
    app.project_store._databases.close_all()
    (tmp_path / "disk").rename(tmp_path / "away")
    known.freeze(memory)
    await known.read_all()
    app.pane_commands = PaneCommands(db)  # a launch later, still away
    await app.pane_commands.read_all()
    (tmp_path / "away").rename(tmp_path / "disk")
    assert await _knows(folder, "a", MINE)


async def test_a_folder_gone_from_this_machines_disk_is_done_with(known, memory, store, folder, tmp_path) -> None:
    """What is put there later is not what was in use."""
    _before(store, folder, a=MINE)
    memory.mark_trusted(str(folder), "earlier")
    known.freeze(memory)
    app.project_store._databases.close_all()
    folder.rename(tmp_path / "moved-before-it-was-read")
    await known.read_all()
    (tmp_path / "moved-before-it-was-read").rename(folder)
    assert not await _knows(folder, "a", MINE)


async def test_a_folder_moved_or_renamed_stays_known(known, memory, store, folder, tmp_path) -> None:
    _before(store, folder, a=MINE)
    memory.mark_trusted(str(folder), "earlier")
    known.freeze(memory)
    await known.read_all()
    app.project_store._databases.close_all()
    there = tmp_path / "other" / "renamed"
    there.parent.mkdir()
    folder.rename(there)
    assert await _knows(there, "a", MINE)
    folder.mkdir()
    assert not await _knows(folder, "a", MINE)


async def test_a_record_that_comes_with_a_folder_later_is_not_known(known, memory, store, folder, tmp_path) -> None:
    _before(store, folder, a=MINE)
    memory.mark_trusted(str(folder), "earlier")
    known.freeze(memory)
    await known.read_all()
    app.project_store._databases.close_all()
    copy = tmp_path / "given"
    shutil.copytree(folder, copy)
    assert not await _knows(copy, "a", MINE)


async def test_a_folder_that_does_not_answer_is_said_to_be_unavailable(known, folder, monkeypatch) -> None:
    go = threading.Event()
    monkeypatch.setattr(folder_start, "_LOOK_S", 0.1)
    monkeypatch.setattr(pane_commands, "_place", lambda _p: go.wait(20) and ("", 0))
    try:
        assert (await _check(folder, a=MINE))["status"] == "unavailable"
    finally:
        go.set()


async def test_many_panes_are_answered_from_one_read(known, folder, db, monkeypatch) -> None:
    panes = {f"p{n}": f"{MINE} {n}" for n in range(200)}
    for pane, command in panes.items():
        await known.confirm(str(folder), pane, command)
    app.pane_commands = PaneCommands(db)
    reads, read = [], db.kv_get
    monkeypatch.setattr(db, "kv_get", lambda key: reads.append(key) or read(key))
    began = time.monotonic()
    answer = await _check(folder, **panes)
    assert all(answer["known"].values()) and len(answer["known"]) == 200
    assert reads.count("pane_commands") == 1 and time.monotonic() - began < 1


@pytest.mark.parametrize("commands", [(MINE, OTHER), (OTHER, MINE), (MINE, None), (MINE, OTHER, MINE)])
async def test_a_pane_named_twice_with_two_commands_is_not_known(known, folder, commands) -> None:
    await _spawn(folder, "a", MINE, command_trusted=True)
    for asked, answer in ((commands, False), ((MINE, MINE), True)):
        items = [{"pane_id": "a", "command": c} for c in asked]
        got = await _call(ws_handlers.pane_commands_check, {"workspace_path": str(folder), "items": items})
        assert got["payload"]["known"] == {"a": answer}


async def test_only_so_many_panes_are_kept_and_the_first_go_first(known, folder, monkeypatch) -> None:
    monkeypatch.setattr(pane_commands, "_PANES_MAX", 3)
    for pane in "abcd":
        await known.confirm(str(folder), pane, MINE)
    assert (await _check(folder, a=MINE, b=MINE, c=MINE, d=MINE))["known"] == {
        "a": False, "b": True, "c": True, "d": True}


async def test_a_wrong_entry_is_told_apart_and_leaves_the_others_alone(known, folder) -> None:
    await _spawn(folder, "a", MINE, command_trusted=True)
    items = [None, 1, {}, {"pane_id": 3, "command": "x"}, {"pane_id": "b"}, {"pane_id": "c", "command": ["x"]},
             {"pane_id": "a", "command": MINE}]
    answer = await _call(ws_handlers.pane_commands_check, {"workspace_path": str(folder), "items": items})
    assert answer["payload"] == {
        "status": "ok", "folder_used": False, "known": {"a": True, "b": False, "c": False},
        "rejected": {"b": "bad-command", "c": "bad-command"}}


@pytest.mark.parametrize("payload", [
    {"items": []}, {"workspace_path": "/x"}, {"workspace_path": "/x", "items": None}, {"workspace_path": 1, "items": []},
])
async def test_an_ask_of_the_wrong_shape_is_a_bad_request(known, payload) -> None:
    answer = await _call(ws_handlers.pane_commands_check, payload)
    assert not answer["ok"] and answer["error"]["code"] == "BAD_REQUEST"


@pytest.mark.parametrize("fails", ["check", "confirm"])
async def test_a_fault_of_our_own_may_be_asked_again(known, folder, monkeypatch, fails) -> None:
    async def broken(*_args):
        return {}["gone"]

    monkeypatch.setattr(known, fails, broken)
    window = _Window()
    await app.handle_message(window, {"id": "m", "type": f"pane_commands.{fails}", "payload": {
        "workspace_path": str(folder), "items": [], "pane_id": "a", "command": MINE}})
    (answer,) = window.sent
    assert not answer["ok"] and answer["error"]["code"] == "INTERNAL_ERROR"


@pytest.mark.parametrize("fails", ["before_spawn", "spawned"])
async def test_a_pane_opens_when_its_command_cannot_be_written_down(known, folder, monkeypatch, fails) -> None:
    async def broken(*_args, **_kw):
        return {}["gone"]

    with monkeypatch.context() as m:
        m.setattr(known, fails, broken)
        await _spawn(folder, "a", MINE, command_trusted=True)
    assert not await _knows(folder, "a", MINE)


async def test_an_older_window_and_a_folder_that_is_not_there(known, folder) -> None:
    await _spawn(folder, "a", MINE)  # no new field at all
    assert not await _knows(folder, "a", MINE)
    assert (await _check(Path("/nowhere/at/all"), a=MINE))["status"] == "unavailable"
