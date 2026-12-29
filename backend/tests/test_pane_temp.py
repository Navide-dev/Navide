"""pane_temp — which temporary folders may be deleted, and that nothing else is.

Everything lives under tmp_path: the temp root, the transcripts, the projects
and what a link points at. The real ``/tmp/claude-<uid>`` is never listed.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import stat
import subprocess
import threading
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app, osplat, pane_temp, storage_service
from agent_team_backend.db import DB_FILENAME, Database
from agent_team_backend.projects import PROJECT_DIR_NAME, _KV_KEY as PROJECT_KEY
from agent_team_backend.recent_workspaces import _KV_KEY as RECENT_KEY
from agent_team_backend.spawn_history import _KV_KEY as HISTORY_KEY

pytestmark = pytest.mark.skipif(
    not osplat.paths.enforces_posix_modes(), reason="Claude Code keeps these folders on POSIX systems only"
)

REAL_PROBE = pane_temp._probe
SESSION = "11111111-1111-4111-8111-111111111111"
OTHER_SESSION = "22222222-2222-4222-8222-222222222222"
DIGITS = "123456789012"
OTHER_DIGITS = "210987654321"


class World:
    """A temp root, one project and the panes it has on record."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = tmp_path / "temp" / f"claude-{os.getuid()}"
        self.root.mkdir(parents=True)
        self.outside = tmp_path / "outside"
        self.outside.mkdir()
        self.projects = tmp_path / "claude-projects"
        self.projects.mkdir()
        self.app_data = tmp_path / "app-data"
        self.app_data.mkdir()
        self.workspace = tmp_path / "my-website"
        (self.workspace / PROJECT_DIR_NAME).mkdir(parents=True)
        self.entries: list[dict[str, Any]] = []
        self.records: list[dict[str, Any]] = []
        self.bindings: dict[str, set[str]] = {}
        self.open_panes: set[str] = set()
        self.running_panes: dict[str, list[int]] = {}
        self.agent_keys: dict[str, str] = {}  # of the open panes; "claude" unless named
        self.used: pane_temp._InUse | None = pane_temp._InUse()
        self.db = Database(self.app_data / "index.db")
        Database(self.app_data / DB_FILENAME).kv_set(
            RECENT_KEY, {"recent": [{"path": str(self.workspace)}]}, now=1
        )
        monkeypatch.setattr(pane_temp, "temp_root", lambda: self.root)
        monkeypatch.setattr(pane_temp, "_transcript_roots", lambda: [self.projects])
        monkeypatch.setattr(pane_temp, "_probe", lambda root, folder=None: self.used)
        monkeypatch.setattr(pane_temp, "_probe_commands", lambda root: self.used and replace(self.used, claude={}))
        monkeypatch.setattr(pane_temp, "_has_lsof", lambda: True)
        monkeypatch.setattr(pane_temp, "_trees", {})
        monkeypatch.setattr(pane_temp, "_moved_to", {})
        # A lock that once had someone waiting belongs to that test's event loop.
        monkeypatch.setattr(pane_temp, "_busy", asyncio.Lock())
        monkeypatch.setattr(pane_temp, "_deletion", None)
        monkeypatch.setattr(storage_service, "app_data_root", lambda: self.app_data)
        monkeypatch.setattr(app, "database", self.db)
        monkeypatch.setattr(app, "pane_account_history", SimpleNamespace(session_bindings=lambda: self.bindings))
        monkeypatch.setattr(app, "get_terminals", lambda: SimpleNamespace(
            memory_pid_groups=lambda: {p: (p, pids) for p, pids in self.running_panes.items()}))
        monkeypatch.setattr(agent_messaging, "list_panes", lambda workspace_path=None: [
            SimpleNamespace(pane_id=p, agent_key=self.agent_keys.get(p, "claude")) for p in self.open_panes])

    def folder(self, digits: str = DIGITS, size: int = 100) -> Path:
        scratch = self.root / "s" / digits / "scratchpad"
        scratch.mkdir(parents=True)
        (scratch / "notes.txt").write_bytes(b"x" * size)
        return scratch.parent

    def transcript(self, session: str, *digits: str) -> Path:
        project = self.projects / pane_temp.encode_claude_cwd(str(self.workspace))
        project.mkdir(exist_ok=True)
        path = project / f"{session}.jsonl"
        with open(path, "a", encoding="utf-8") as fp:
            for d in digits:
                fp.write(json.dumps(environment_record(d)) + "\n")
        return path

    def pane(self, pane_id: str, session: str, *, closed: bool = True, name: str = "Redesign", at: str = "") -> None:
        entry = {"paneId": pane_id, "sessionId": session, "customName": name,
                 "spawnedAt": "2026-01-01T00:00:00Z"}
        if closed:
            entry["removedAt"] = at or datetime.now(timezone.utc).isoformat()
        self.entries.append(entry)
        self.save()

    def save(self) -> None:
        db = Database(self.workspace / PROJECT_DIR_NAME / DB_FILENAME)
        db.kv_set(HISTORY_KEY, {"version": 1, "entries": self.entries}, now=1)
        db.kv_set(PROJECT_KEY, {"panes": self.records}, now=1)

    def closed_pane(self, pane_id: str = "pane-1") -> Path:
        """One pane the user closed, with a folder that may be deleted."""
        folder = self.folder()
        self.transcript(SESSION, DIGITS)
        self.pane(pane_id, SESSION)
        return folder

    async def rows(self) -> list[dict[str, Any]]:
        report = await pane_temp.scan([])
        rows = [r for p in report["projects"] for r in p["rows"]]
        return rows + ([report["unassigned"]] if report["unassigned"] else [])

    async def row(self, row_id: str = "paneTemp:pane-1") -> dict[str, Any]:
        return next(r for r in await self.rows() if r["id"] == row_id)

    async def clean(self, *row_ids: str) -> list[dict[str, Any]]:
        return (await pane_temp.clean(list(row_ids or ["paneTemp:pane-1"]), []))["results"]


def environment_record(digits: str) -> dict[str, Any]:
    value = f"/private/tmp/claude-{os.getuid()}/s/{digits}/scratchpad"
    return {"type": "attachment", "attachment": {"type": "environment", "snapshot": {"scratchpadDirectory": value}}}


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return World(tmp_path, monkeypatch)


def git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", *args],
        cwd=cwd, check=True, capture_output=True,
    )


# ── the report ──────────────────────────────────────────────────────────────


async def test_a_closed_pane_is_named_measured_and_can_be_selected(world: World) -> None:
    world.closed_pane()

    report = await pane_temp.scan([])

    [project] = report["projects"]
    assert project["name"] == "my-website"
    [row] = project["rows"]
    assert (row["name"], row["status"], row["cleanable"]) == ("Redesign", "closed", True)
    assert (row["bytes"], row["fileCount"], report["totalBytes"]) == (100, 1, 100)
    assert abs(row["lastUsedAt"] / 1000 - time.time()) < 60
    assert report["pending"] is False


async def test_one_pane_with_several_folders_is_one_row(world: World) -> None:
    world.closed_pane()
    world.folder(OTHER_DIGITS, 50)
    world.transcript(SESSION, OTHER_DIGITS)
    by_session = world.root / "-any-project" / SESSION / "tasks"
    by_session.mkdir(parents=True)
    (by_session / "a.output").write_bytes(b"x" * 7)

    row = await world.row()

    assert (row["bytes"], row["folderCount"], row["status"]) == (157, 3, "closed")


async def test_only_the_field_itself_names_a_folder(world: World) -> None:
    """A conversation can quote the field, or carry a value of another shape."""
    world.folder()
    path = world.transcript(SESSION)
    world.pane("pane-1", SESSION)
    good = environment_record(DIGITS)
    elsewhere = environment_record(DIGITS)
    elsewhere["attachment"]["snapshot"]["scratchpadDirectory"] = f"/private/tmp/claude-{os.getuid()}/s/../{DIGITS}"
    foreign = environment_record(DIGITS)
    foreign["attachment"]["snapshot"]["scratchpadDirectory"] = f"/private/tmp/claude-0/s/{DIGITS}/scratchpad"
    path.write_text("\n".join(json.dumps(r) for r in (
        {"type": "user", "message": {"content": json.dumps(good)}},
        {"type": "user", "attachment": good["attachment"]},
        {"type": "attachment", "scratchpadDirectory": good["attachment"]["snapshot"]["scratchpadDirectory"]},
        elsewhere, foreign,
    )) + "\n", encoding="utf-8")

    [row] = await world.rows()

    assert (row["kind"], row["status"], row["cleanable"]) == ("other", "unknown", False)


async def test_a_transcript_is_read_on_from_where_it_was_left(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.closed_pane()
    path = world.transcript(SESSION)
    half = json.dumps(environment_record(OTHER_DIGITS))
    with open(path, "a", encoding="utf-8") as fp:
        fp.write(half[:40])  # still being written
    read = path.stat().st_size - 40
    await world.rows()
    offsets: list[int] = []
    real = pane_temp._read_new_lines
    monkeypatch.setattr(pane_temp, "_read_new_lines", lambda p, offset, uid, pace: (
        offsets.append(offset) or real(p, offset, uid, pace)))
    world.folder(OTHER_DIGITS)
    with open(path, "a", encoding="utf-8") as fp:
        fp.write(half[40:] + "\n")

    assert (await world.row())["folderCount"] == 2
    assert offsets == [read]
    await world.rows()
    assert offsets == [read]  # nothing new, nothing read


async def test_a_folder_no_pane_claims_is_listed_apart(world: World) -> None:
    world.folder()
    world.transcript(SESSION, DIGITS)  # a session of this project, but of no pane
    world.folder(OTHER_DIGITS)  # named by nothing

    report = await pane_temp.scan([])

    [project] = report["projects"]
    assert [(r["kind"], r["status"], r["cleanable"]) for r in project["rows"]] == [("other", "unknown", False)]
    assert (report["unassigned"]["status"], report["unassigned"]["cleanable"]) == ("unknown", False)


async def test_two_projects_with_one_encoded_name_are_not_guessed_between(world: World, tmp_path: Path) -> None:
    twin = tmp_path / "my_website"
    (twin / PROJECT_DIR_NAME).mkdir(parents=True)
    world.folder()
    world.transcript(SESSION, DIGITS)

    report = await pane_temp.scan([str(twin)])

    assert report["projects"] == []
    assert report["unassigned"]["bytes"] == 100


# ── what keeps a row from being selected, and refused when asked anyway ─────


async def refused(world: World, folder: Path, state: str) -> None:
    row = await world.row()
    assert (row["status"], row["cleanable"]) == (state, False)
    await not_deleted(world, folder, state)


async def not_deleted(world: World, folder: Path, state: str) -> None:
    [result] = await world.clean()
    assert (result["ok"], result["error"], result["freedBytes"]) == (False, state, 0)
    assert (folder / "scratchpad" / "notes.txt").exists()


async def test_an_open_pane(world: World) -> None:
    folder = world.closed_pane()
    world.open_panes = {"pane-1"}  # started or not: list_panes holds both
    await refused(world, folder, "inUse")


async def test_a_pane_whose_terminal_still_runs(world: World) -> None:
    folder = world.closed_pane()
    world.running_panes = {"pane-1": [7]}
    await refused(world, folder, "inUse")


async def test_a_running_pane_that_said_it_moved_to_this_session(world: World) -> None:
    """The other pane still held the session then, so no binding names this one."""
    folder = world.closed_pane()
    world.running_panes = {"pane-9": [7]}
    world.bindings = {OTHER_SESSION: {"pane-9"}}
    pane_temp.note_session("pane-9", SESSION)
    await refused(world, folder, "inUse")


async def test_a_command_run_in_the_pane_does_not_replace_the_session_it_moved_to(world: World) -> None:
    folder = world.closed_pane()
    world.running_panes = {"pane-9": [7]}
    world.bindings = {OTHER_SESSION: {"pane-9"}}
    pane_temp.note_session("pane-9", SESSION)
    pane_temp.note_session("pane-9", OTHER_SESSION)  # claude -p --resume
    await refused(world, folder, "inUse")


async def test_a_session_a_pane_moved_to_is_free_once_that_pane_is_gone(world: World) -> None:
    folder = world.closed_pane()
    pane_temp.note_session("pane-9", SESSION)
    assert (await world.row())["status"] == "closed"
    assert pane_temp._moved_to == {}
    assert (await world.clean())[0]["ok"]
    assert not folder.exists()


async def test_a_pane_saved_in_a_project_that_is_not_open(world: World) -> None:
    """It is on no screen, but opening the project brings it back."""
    folder = world.folder()
    world.transcript(SESSION, DIGITS)
    world.records = [{"pane_id": "pane-1", "session_id": SESSION, "spawn_status": "spawned"}]
    world.save()
    await refused(world, folder, "inUse")


async def test_a_session_another_pane_has_open_again(world: World) -> None:
    folder = world.closed_pane("pane-0")
    world.pane("pane-1", SESSION, closed=False)
    await refused(world, folder, "inUse")


async def test_a_folder_two_sessions_name_waits_for_both(world: World) -> None:
    folder = world.closed_pane()
    world.transcript(OTHER_SESSION, DIGITS)  # a session no pane is known for
    [row] = await world.rows()
    assert (row["kind"], row["cleanable"]) == ("other", False)
    assert (await world.clean())[0]["ok"] is False
    assert folder.exists()


async def test_a_pane_bound_to_the_session_without_a_record(world: World) -> None:
    folder = world.closed_pane()
    world.bindings = {SESSION: {"pane-of-an-unknown-project"}}
    await refused(world, folder, "unknown")


@pytest.mark.parametrize("used", [
    pane_temp._InUse(folders={f"s/{DIGITS}"}),
    pane_temp._InUse(sessions={SESSION}),
], ids=["a file in it", "its session"])
async def test_a_process_that_uses_it(world: World, used: pane_temp._InUse) -> None:
    folder = world.closed_pane()
    world.used = used
    await refused(world, folder, "inUse")


async def test_a_probe_that_gave_no_answer(world: World) -> None:
    folder = world.closed_pane()
    world.used = None
    await refused(world, folder, "unknown")


async def test_transcripts_not_read_to_the_end(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = world.closed_pane()
    await world.rows()
    world.transcript(OTHER_SESSION, DIGITS)
    monkeypatch.setattr(pane_temp, "INDEX_SECONDS", -1.0)
    assert (await pane_temp.scan([]))["pending"] is True
    await refused(world, folder, "unknown")


async def test_a_size_that_did_not_finish(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    world.closed_pane()
    monkeypatch.setattr(pane_temp, "WALK_SECONDS", -1.0)
    row = await world.row()
    assert (row["status"], row["complete"], row["cleanable"]) == ("unknown", False, False)


async def test_a_folder_that_cannot_be_read_to_the_end(world: World) -> None:
    folder = world.closed_pane()
    closed = folder / "scratchpad" / "closed"
    closed.mkdir()
    closed.chmod(0)
    try:
        await refused(world, folder, "unknown")
    finally:
        closed.chmod(0o700)


async def in_project(world: World, extra: Path) -> dict[str, Any]:
    report = await pane_temp.scan([str(extra)])
    return next(r for p in report["projects"] for r in p["rows"] if r["id"] == "paneTemp:pane-1")


def break_records(workspace: Path) -> None:
    (workspace / PROJECT_DIR_NAME).mkdir(parents=True)
    (workspace / PROJECT_DIR_NAME / DB_FILENAME).write_text("not a database")


async def test_an_unreadable_project_does_not_hold_back_another(world: World, tmp_path: Path) -> None:
    world.closed_pane()
    break_records(tmp_path / "broken")
    assert (await in_project(world, tmp_path / "broken"))["status"] == "closed"


async def test_a_session_an_unreadable_project_may_have(world: World, tmp_path: Path) -> None:
    """The transcript lies under a folder of the project that cannot be read."""
    folder = world.closed_pane()
    broken = tmp_path / "broken"
    break_records(broken)
    transcript = world.transcript(SESSION)
    moved = world.projects / pane_temp.encode_claude_cwd(str(broken / "sub"))
    moved.mkdir()
    transcript.rename(moved / transcript.name)

    row = await in_project(world, broken)
    assert (row["status"], row["cleanable"]) == ("unknown", False)
    [result] = (await pane_temp.clean(["paneTemp:pane-1"], [str(broken)]))["results"]
    assert (result["ok"], result["error"]) == (False, "unknown")
    assert folder.exists()


async def test_a_session_without_a_transcript_while_a_project_is_unreadable(world: World, tmp_path: Path) -> None:
    by_session = world.root / "-any-project" / SESSION / "tasks"
    by_session.mkdir(parents=True)
    (by_session / "a.output").write_bytes(b"x")
    world.pane("pane-1", SESSION)
    assert (await world.row())["status"] == "closed"
    break_records(tmp_path / "broken")
    assert (await in_project(world, tmp_path / "broken"))["status"] == "unknown"


async def test_an_unreadable_list_of_projects_holds_back_everything(world: World) -> None:
    folder = world.closed_pane()
    Database(world.app_data / DB_FILENAME).kv_set(RECENT_KEY, {"recent": "?"}, now=2)
    [result] = (await pane_temp.clean(["paneTemp:pane-1"], [str(world.workspace)]))["results"]
    assert result["ok"] is False
    assert folder.exists()


async def gone_project(world: World, tmp_path: Path, gone: Path) -> None:
    """The project of a session is not at its place; only the binding is left.
    Deleted, moved and renamed look the same, so none of them is "closed"."""
    folder = world.folder()
    project = world.projects / pane_temp.encode_claude_cwd(str(gone))
    project.mkdir()
    (project / f"{SESSION}.jsonl").write_text(json.dumps(environment_record(DIGITS)) + "\n")
    world.bindings = {SESSION: {"pane-1"}}
    world.folder(OTHER_DIGITS)
    world.transcript(OTHER_SESSION, OTHER_DIGITS)
    world.pane("pane-2", OTHER_SESSION)

    report = await pane_temp.scan([str(gone)])

    shown = {(p["path"], p["missing"]): [(r["id"], r["status"], r["cleanable"]) for r in p["rows"]] for p in report["projects"]}
    assert shown == {
        (str(world.workspace), False): [("paneTemp:pane-2", "closed", True)],
        (str(gone), True): [(f"other:{gone}", "unknown", False)],
    }
    assert report["unassigned"] is None
    [result] = (await pane_temp.clean(["paneTemp:pane-1"], [str(gone)]))["results"]
    assert (result["ok"], folder.exists()) == (False, True)


async def test_a_deleted_project(world: World, tmp_path: Path) -> None:
    await gone_project(world, tmp_path, tmp_path / "old-checkout")


async def test_a_renamed_project(world: World, tmp_path: Path) -> None:
    (tmp_path / "new-name" / PROJECT_DIR_NAME).mkdir(parents=True)
    await gone_project(world, tmp_path, tmp_path / "old-name")


async def test_a_project_on_a_disk_that_is_not_connected(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(storage_service, "MOUNT_HOST_DIRS", (str(world.outside),))
    await gone_project(world, tmp_path, world.outside / "disk" / "shop")


async def test_a_session_that_went_on_after_its_pane_closed(world: World) -> None:
    folder = world.folder()
    world.transcript(SESSION, DIGITS)
    world.pane("pane-1", SESSION, at="2026-01-02T00:00:00Z")
    long_ago = datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()
    for path in (folder / "scratchpad" / "notes.txt", folder / "scratchpad", folder):
        os.utime(path, (long_ago, long_ago))
    await refused(world, folder, "unknown")  # the transcript is newer
    os.utime(world.transcript(SESSION), (long_ago, long_ago))
    assert (await world.row())["status"] == "closed"
    (folder / "scratchpad" / "notes.txt").write_text("more")
    await refused(world, folder, "unknown")  # the folder is newer


async def test_a_pane_closed_at_an_unknown_time(world: World) -> None:
    folder = world.closed_pane()
    del world.entries[0]["removedAt"]
    world.entries[0]["removedTimeUnknown"] = True
    world.save()
    await refused(world, folder, "unknown")


async def test_one_of_two_panes_closed_at_an_unknown_time(world: World) -> None:
    folder = world.closed_pane()
    del world.entries[0]["removedAt"]
    world.entries[0]["removedTimeUnknown"] = True
    world.pane("pane-0", SESSION)
    await refused(world, folder, "unknown")


async def test_claude_code_running_outside_navide_in_the_project(world: World) -> None:
    """``claude --continue`` names neither the session nor the folder."""
    folder = world.closed_pane()
    for cwd in (str(world.workspace), str(world.workspace / "src"), None):
        world.used = pane_temp._InUse(claude={42: cwd})
        await not_deleted(world, folder, "unknown")


async def test_claude_code_running_in_another_project(world: World) -> None:
    folder = world.closed_pane()
    world.used = pane_temp._InUse(claude={42: str(world.outside)})
    assert (await world.clean())[0]["ok"] is True
    assert not folder.exists()


async def test_claude_code_of_another_pane_in_the_project(world: World) -> None:
    folder = world.closed_pane()
    world.used = pane_temp._InUse(claude={42: str(world.workspace)})
    world.running_panes = {"pane-of-another-session": [42]}
    world.open_panes = {"pane-of-another-session"}
    world.bindings = {OTHER_SESSION: {"pane-of-another-session"}}
    assert (await world.clean())[0]["ok"] is True
    assert not folder.exists()


@pytest.mark.parametrize("agent_key", ["terminal", "codex"])
async def test_claude_code_started_by_hand_in_another_pane(world: World, agent_key: str) -> None:
    """Navide runs the pane, but does not know which session was picked up in it."""
    folder = world.closed_pane()
    world.used = pane_temp._InUse(claude={42: str(world.workspace)})
    world.running_panes = {"pane-9": [41, 42]}
    world.open_panes = {"pane-9"}
    world.agent_keys = {"pane-9": agent_key}
    world.bindings = {OTHER_SESSION: {"pane-9"}}
    await not_deleted(world, folder, "unknown")


async def test_a_claude_code_pane_whose_session_is_not_known_yet(world: World) -> None:
    folder = world.closed_pane()
    world.used = pane_temp._InUse(claude={42: str(world.workspace)})
    world.running_panes = {"pane-9": [42]}
    world.open_panes = {"pane-9"}
    await not_deleted(world, folder, "unknown")


@pytest.mark.parametrize("args,opened,cwd", [
    (f"claude --resume {SESSION}", "", ""),
    ("claude", "/scratchpad/notes.txt", ""),
    ("claude", "", "/scratchpad"),
], ids=["resumed by its id", "a file of it open", "working in it"])
async def test_a_session_running_in_a_project_that_cannot_be_read(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, args: str, opened: str, cwd: str
) -> None:
    """Closed here, then picked up in a pane of another project: that project's
    records cannot be read and the new pane was never bound to the session."""
    folder = world.closed_pane()
    elsewhere = tmp_path / "broken"
    break_records(elsewhere)
    world.running_panes = {"pane-9": [42]}
    world.open_panes = {"pane-9"}
    me, uid = os.getpid(), os.getuid()
    files = f"p{me}\nfcwd\nn/\np42\nfcwd\nn{f'{folder}{cwd}' if cwd else elsewhere}\n"
    if opened:
        files += f"f3\nn{folder}{opened}\n"
    commands = f"{me} {uid} python\n42 {uid} {args}\n"
    monkeypatch.setattr(pane_temp, "_probe", REAL_PROBE)
    monkeypatch.setattr(pane_temp, "_run_probe", lambda argv: files if argv[0] == "lsof" else commands)
    [result] = (await pane_temp.clean(["paneTemp:pane-1"], [str(elsewhere)]))["results"]
    assert (result["ok"], result["error"]) == (False, "inUse")
    assert folder.exists()


def test_a_working_folder_spelled_with_other_accents() -> None:
    """macOS can name one folder with "\u00e9" or with "e" and an accent."""
    row = pane_temp._Row("paneTemp:pane-1", "/work/caf\u00e9", "", sessions={SESSION})
    known = pane_temp._Known(Path("/x"), [row], pane_temp._Index(), pane_temp._Records(), True)
    used = pane_temp._InUse(claude={42: "/work/cafe\u0301/src"})
    assert pane_temp._claude_outside(row, known, pane_temp._Live(), used) is True


async def test_uncommitted_work(world: World) -> None:
    folder = world.closed_pane()
    repo = folder / "scratchpad" / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "new.txt").write_text("not committed")
    await refused(world, folder, "uncommitted")


async def test_commits_and_stashes_no_remote_has(world: World) -> None:
    folder = world.closed_pane()
    repo = folder / "scratchpad" / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "commit", "-q", "--allow-empty", "-m", "only here")
    await refused(world, folder, "unpushed")


async def test_a_clone_with_nothing_of_its_own_can_go(world: World) -> None:
    folder = world.closed_pane()
    origin = world.outside / "origin"
    origin.mkdir()
    git(origin, "init", "-q")
    git(origin, "commit", "-q", "--allow-empty", "-m", "first")
    git(folder, "clone", "-q", str(origin), str(folder / "scratchpad" / "clone"))
    assert (await world.row())["status"] == "closed"
    (folder / "scratchpad" / "clone" / "a").write_text("a")
    git(folder / "scratchpad" / "clone", "add", "a")
    git(folder / "scratchpad" / "clone", "stash", "-q")
    assert (await world.row())["status"] == "unpushed"


async def test_a_repository_with_a_checkout_elsewhere(world: World) -> None:
    folder = world.closed_pane()
    origin = world.outside / "origin"
    origin.mkdir()
    git(origin, "init", "-q")
    git(origin, "commit", "-q", "--allow-empty", "-m", "first")
    clone = folder / "scratchpad" / "clone"
    git(folder, "clone", "-q", str(origin), str(clone))
    git(clone, "worktree", "add", "-q", "--detach", str(world.outside / "checkout"))
    await refused(world, folder, "unknown")


async def test_a_checkout_elsewhere_named_by_a_relative_path(world: World) -> None:
    folder = world.folder()
    git_dir = folder / "scratchpad" / "clone" / ".git"
    entry = git_dir / "worktrees" / "checkout"
    entry.mkdir(parents=True)
    checkout = world.outside / "checkout"
    checkout.mkdir()
    (entry / "gitdir").write_text(os.path.relpath(checkout / ".git", entry) + "\n")
    assert pane_temp._worktrees_elsewhere(git_dir, folder) is True
    inside = folder / "scratchpad" / "checkout"
    inside.mkdir()
    (entry / "gitdir").write_text(os.path.relpath(inside / ".git", entry) + "\n")
    assert pane_temp._worktrees_elsewhere(git_dir, folder) is False


def test_a_checkout_that_is_not_there(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    disks = world.outside / "disks"
    disks.mkdir()
    monkeypatch.setattr(storage_service, "MOUNT_HOST_DIRS", (str(disks),))
    folder = world.folder()
    entry = folder / ".git" / "worktrees" / "checkout"
    entry.mkdir(parents=True)
    (entry / "gitdir").write_text(f"{disks}/not-connected/checkout/.git\n")
    assert pane_temp._worktrees_elsewhere(folder / ".git", folder) is True
    (entry / "gitdir").write_text(f"{world.outside}/deleted/.git\n")
    assert pane_temp._worktrees_elsewhere(folder / ".git", folder) is False


@pytest.mark.parametrize("detached", [False, True])
async def test_a_checkout_of_a_repository_elsewhere(world: World, detached: bool) -> None:
    """Its branches live in the main repository; commits on no branch do not."""
    folder = world.closed_pane()
    origin = world.outside / "origin"
    origin.mkdir()
    git(origin, "init", "-q")
    git(origin, "commit", "-q", "--allow-empty", "-m", "first")
    checkout = folder / "scratchpad" / "checkout"
    git(origin, "worktree", "add", "-q", *(["--detach"] if detached else ["-b", "topic"]), str(checkout))
    assert (await world.row())["status"] == "closed"
    git(checkout, "commit", "-q", "--allow-empty", "-m", "second")
    assert (await world.row())["status"] == ("unpushed" if detached else "closed")


async def test_a_bare_repository(world: World) -> None:
    folder = world.closed_pane()
    git(folder, "init", "-q", "--bare", str(folder / "scratchpad" / "origin.git"))
    await refused(world, folder, "unpushed")


async def test_another_version_control(world: World) -> None:
    folder = world.closed_pane()
    (folder / "scratchpad" / "repo" / ".hg").mkdir(parents=True)
    await refused(world, folder, "unknown")


async def test_a_broken_repository(world: World) -> None:
    folder = world.closed_pane()
    (folder / "scratchpad" / "repo" / ".git").mkdir(parents=True)
    await refused(world, folder, "unknown")


async def test_a_broken_repository_inside_another(world: World) -> None:
    """Git then answers for the one around it, which is clean."""
    folder = world.closed_pane()
    origin = world.outside / "origin"
    origin.mkdir()
    git(origin, "init", "-q")
    (origin / ".gitignore").write_text("inner/\n")
    git(origin, "add", ".gitignore")
    git(origin, "commit", "-q", "-m", "first")
    clone = folder / "scratchpad" / "clone"
    git(folder, "clone", "-q", str(origin), str(clone))
    (clone / "inner" / ".git").mkdir(parents=True)
    await refused(world, folder, "unknown")


async def test_a_git_that_does_not_answer(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = world.closed_pane()
    repo = folder / "scratchpad" / "repo"
    repo.mkdir()
    git(repo, "init", "-q")

    async def timed_out(*args: Any, **kwargs: Any) -> tuple[int, bytes, bytes, bool]:
        return 128, b"", b"git timed out", False

    monkeypatch.setattr(pane_temp.host_shell, "run_allowlisted_capped", timed_out)
    await refused(world, folder, "unknown")


# ── deleting ────────────────────────────────────────────────────────────────


async def test_the_selected_row_goes_and_nothing_else(world: World) -> None:
    folder = world.closed_pane()
    neighbour = world.folder(OTHER_DIGITS)
    world.transcript(OTHER_SESSION, OTHER_DIGITS)
    world.pane("pane-2", OTHER_SESSION)  # the same name, another pane

    [result] = await world.clean("paneTemp:pane-1")

    assert result == {"itemId": "paneTemp:pane-1", "ok": True, "freedBytes": 100, "removedCount": 1, "error": None}
    assert not folder.exists()
    assert neighbour.exists()
    assert [r["id"] for r in await world.rows()] == ["paneTemp:pane-2"]


async def test_links_are_removed_and_what_they_point_at_stays(world: World) -> None:
    folder = world.closed_pane()
    settings = world.outside / "settings"
    settings.mkdir()
    (settings / "config.json").write_text("{}")
    (folder / "scratchpad" / "linked").symlink_to(settings, target_is_directory=True)
    (folder / "scratchpad" / "file").symlink_to(settings / "config.json")

    assert (await world.clean())[0]["ok"] is True

    assert not folder.exists()
    assert (settings / "config.json").read_text() == "{}"


async def test_a_folder_that_is_itself_a_link_is_not_listed(world: World) -> None:
    (world.root / "s").mkdir()
    (world.outside / "keep.txt").write_text("keep")
    (world.root / "s" / DIGITS).symlink_to(world.outside, target_is_directory=True)
    world.transcript(SESSION, DIGITS)
    world.pane("pane-1", SESSION)
    assert await world.rows() == []
    assert (await world.clean())[0]["ok"] is False
    assert (world.outside / "keep.txt").exists()


async def test_read_only_folders_go_whole(world: World) -> None:
    folder = world.closed_pane()
    cache = folder / "scratchpad" / "pkg" / "mod"
    cache.mkdir(parents=True)
    (cache / "a.go").write_text("a")
    cache.chmod(0o555)
    cache.parent.chmod(0o500)
    assert (await world.row())["status"] == "closed"
    assert (await world.clean())[0]["ok"] is True
    assert not folder.exists()


async def test_read_only_folders_behind_a_link_keep_their_mode(world: World) -> None:
    folder = world.closed_pane()
    settings = world.outside / "settings"
    settings.mkdir(mode=0o555)
    (folder / "scratchpad" / "linked").symlink_to(settings, target_is_directory=True)
    assert (await world.clean())[0]["ok"] is True
    assert settings.stat().st_mode & 0o777 == 0o555


async def test_what_cannot_be_deleted_is_found_before(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = world.closed_pane()
    (folder / "scratchpad" / "locked.txt").write_text("locked")
    size = len("locked")
    monkeypatch.setattr(pane_temp, "_is_locked", lambda st, is_dir: not is_dir and st.st_size == size)
    await refused(world, folder, "unknown")
    assert (folder / "scratchpad" / "locked.txt").exists()


@pytest.mark.skipif(not hasattr(os, "chflags"), reason="needs file flags")
def test_a_file_flag_and_another_owner_lock(tmp_path: Path) -> None:
    path = tmp_path / "a"
    path.write_text("a")
    assert pane_temp._is_locked(os.lstat(path), False) is False
    os.chflags(path, stat.UF_IMMUTABLE)
    try:
        assert pane_temp._is_locked(os.lstat(path), False) is True
    finally:
        os.chflags(path, 0)
    assert pane_temp._is_locked(os.lstat("/"), True) is True


def listed(world: World) -> pane_temp._Folder:
    [folder] = pane_temp._list_folders(world.root)[0]
    return folder


def test_a_folder_swapped_for_a_link_after_the_check(world: World) -> None:
    folder = world.folder()
    checked = listed(world)
    folder.rename(world.outside / "moved")
    folder.symlink_to(world.outside, target_is_directory=True)
    with pytest.raises(pane_temp.RefusedError):
        pane_temp._delete_folder(world.root, checked)
    assert (world.outside / "moved" / "scratchpad" / "notes.txt").exists()


def test_a_parent_swapped_for_a_link_after_the_check(world: World) -> None:
    world.folder()
    checked = listed(world)
    (world.root / "s").rename(world.outside / "s")
    (world.root / "s").symlink_to(world.outside / "s", target_is_directory=True)
    with pytest.raises(OSError):
        pane_temp._delete_folder(world.root, checked)
    assert (world.outside / "s" / DIGITS / "scratchpad" / "notes.txt").exists()


def test_a_folder_made_again_under_the_same_name(world: World) -> None:
    folder = world.folder()
    checked = listed(world)
    folder.rename(world.outside / "old")
    folder.mkdir()
    (folder / "new.txt").write_text("new")
    with pytest.raises(pane_temp.RefusedError):
        pane_temp._delete_folder(world.root, checked)
    assert (folder / "new.txt").exists()


@pytest.mark.parametrize("name", ["..", ".", "scratchpad", "12345678901", "1234567890123"])
def test_a_name_of_another_shape_is_refused(world: World, name: str) -> None:
    (world.outside / "keep.txt").write_text("keep")
    folder = world.folder()
    st = os.lstat(folder)
    with pytest.raises(pane_temp.RefusedError):
        pane_temp._delete_folder(world.root, pane_temp._Folder("s", name, (st.st_dev, st.st_ino), None))
    assert folder.exists()


def test_a_real_folder_with_a_name_of_another_shape_is_refused(world: World) -> None:
    folder = world.folder("1234567890123")
    with pytest.raises(pane_temp.RefusedError):
        pane_temp._delete_folder(world.root, listed(world))
    assert folder.exists()


def test_another_root_is_refused(world: World) -> None:
    keep = world.outside / "s" / DIGITS
    keep.mkdir(parents=True)
    st = os.lstat(keep)
    with pytest.raises(pane_temp.RefusedError):
        pane_temp._delete_folder(world.outside, pane_temp._Folder("s", DIGITS, (st.st_dev, st.st_ino), None))
    assert keep.exists()


async def test_a_pane_opened_again_during_the_checks(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = world.closed_pane()
    assert (await world.row())["cleanable"] is True

    def reopened(root: Path, folder: Any = None) -> pane_temp._InUse:
        if folder:  # the look right before the deletion
            world.open_panes = {"pane-1"}
        return pane_temp._InUse()

    monkeypatch.setattr(pane_temp, "_probe", reopened)
    [result] = await world.clean()
    assert (result["ok"], result["error"]) == (False, "inUse")
    assert folder.exists()


async def test_a_session_opened_in_a_new_pane_during_the_checks(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = world.closed_pane()

    def reopened(root: Path, folder: Any = None) -> pane_temp._InUse:
        if folder:
            world.pane("pane-9", SESSION, closed=False)
        return pane_temp._InUse()

    monkeypatch.setattr(pane_temp, "_probe", reopened)
    [result] = await world.clean()
    assert (result["ok"], result["error"]) == (False, "inUse")
    assert folder.exists()


async def test_a_session_opened_again_after_the_first_folder_went(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.closed_pane()
    world.folder(OTHER_DIGITS)
    world.transcript(SESSION, OTHER_DIGITS)
    real = pane_temp._delete_folder

    def delete_and_reopen(root: Path, folder: pane_temp._Folder) -> None:
        real(root, folder)
        world.pane("pane-9", SESSION, closed=False)
        world.open_panes = {"pane-9"}

    monkeypatch.setattr(pane_temp, "_delete_folder", delete_and_reopen)
    [result] = await world.clean()
    assert (result["ok"], result["freedBytes"], result["removedCount"]) == (False, 100, 1)
    assert len(list((world.root / "s").iterdir())) == 1


async def test_another_session_names_the_folder_during_the_checks(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = world.closed_pane()

    def named_again(root: Path, folder: Any = None) -> pane_temp._InUse:
        if folder:
            world.transcript(OTHER_SESSION, DIGITS)
        return pane_temp._InUse()

    monkeypatch.setattr(pane_temp, "_probe", named_again)
    assert (await world.clean())[0]["ok"] is False
    assert folder.exists()


async def test_a_window_closed_half_way_through_a_cleanup(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """The backend cancels what a closed window asked for. The folder being
    deleted goes whole, the next pane keeps its own, and the sizes are right."""
    first = world.closed_pane()
    second = world.folder(OTHER_DIGITS, size=250)
    world.transcript(OTHER_SESSION, OTHER_DIGITS)
    world.pane("pane-2", OTHER_SESSION)
    started, go_on = threading.Event(), threading.Event()
    real = pane_temp._delete_folder

    def slow(root: Path, folder: pane_temp._Folder) -> None:
        started.set()
        assert go_on.wait(10)
        real(root, folder)

    monkeypatch.setattr(pane_temp, "_delete_folder", slow)
    task = asyncio.create_task(pane_temp.clean(["paneTemp:pane-1", "paneTemp:pane-2"], []))
    assert await asyncio.to_thread(started.wait, 10)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    report = asyncio.create_task(world.rows())  # waits for that folder too
    await asyncio.sleep(0.2)
    assert not report.done()
    go_on.set()
    [row] = await report
    assert not first.exists()
    assert (second / "scratchpad" / "notes.txt").stat().st_size == 250
    assert (row["id"], row["bytes"], row["status"]) == ("paneTemp:pane-2", 250, "closed")


@pytest.mark.parametrize("first_is", ["checking", "deleting", "deleting for a closed window"])
async def test_a_second_cleanup_waits_for_the_first(
    world: World, monkeypatch: pytest.MonkeyPatch, first_is: str
) -> None:
    """The window gives up waiting, or closes, while the first still works."""
    window_closed = first_is == "deleting for a closed window"
    first = world.closed_pane()
    second = world.folder(OTHER_DIGITS)
    world.transcript(OTHER_SESSION, OTHER_DIGITS)
    world.pane("pane-2", OTHER_SESSION)
    started, go_on = threading.Event(), threading.Event()
    steps: list[str] = []
    real = pane_temp._delete_folder

    def slow(root: Path, folder: pane_temp._Folder) -> None:
        steps.append(f"start {folder.name}")
        if folder.name == DIGITS and first_is != "checking":
            started.set()
            assert go_on.wait(10)
        real(root, folder)
        steps.append(f"end {folder.name}")

    def probe(root: Path, folder: Any = None) -> pane_temp._InUse:
        if folder is None:
            steps.append("cleanup")
            if first_is == "checking" and len(steps) == 1:
                started.set()
                assert go_on.wait(10)
        return pane_temp._InUse()

    monkeypatch.setattr(pane_temp, "_delete_folder", slow)
    monkeypatch.setattr(pane_temp, "_probe", probe)
    one = asyncio.create_task(world.clean("paneTemp:pane-1"))
    assert await asyncio.to_thread(started.wait, 10)
    if window_closed:
        one.cancel()
        with pytest.raises(asyncio.CancelledError):
            await one
    two = asyncio.create_task(world.clean("paneTemp:pane-2"))
    await asyncio.sleep(0.2)
    assert steps == (["cleanup"] if first_is == "checking" else ["cleanup", f"start {DIGITS}"])
    go_on.set()
    [result] = await two
    assert result["ok"]
    assert steps == ["cleanup", f"start {DIGITS}", f"end {DIGITS}", "cleanup",
                     f"start {OTHER_DIGITS}", f"end {OTHER_DIGITS}"]
    assert not first.exists() and not second.exists()
    if not window_closed:
        assert (await one)[0]["ok"]


async def test_a_folder_navide_quit_in_the_middle_of_deleting(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """What is left shows with its own size after the next start."""
    folder = world.closed_pane()
    (folder / "scratchpad" / "more.txt").write_bytes(b"x" * 900)
    assert (await world.row())["bytes"] == 1000
    (folder / "scratchpad" / "more.txt").unlink()
    monkeypatch.setattr(pane_temp, "_trees", {})
    assert (await world.row())["bytes"] == 100


def two_folders(world: World, monkeypatch: pytest.MonkeyPatch, change: Any) -> None:
    """A closed pane with two folders; ``change`` gets the one that is left
    once the first is deleted."""
    world.folder(OTHER_DIGITS)
    world.transcript(SESSION, OTHER_DIGITS)
    real = pane_temp._delete_folder

    def delete_then_change(root: Path, folder: pane_temp._Folder) -> None:
        real(root, folder)
        left = list((world.root / "s").iterdir())
        if left:
            change(left[0])

    monkeypatch.setattr(pane_temp, "_delete_folder", delete_then_change)


async def test_work_saved_in_the_next_folder_while_the_first_goes(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.closed_pane()
    two_folders(world, monkeypatch, lambda left: (left / "scratchpad" / "clone" / "new.py").write_text("new"))
    origin = world.outside / "origin"
    origin.mkdir()
    git(origin, "init", "-q")
    git(origin, "commit", "-q", "--allow-empty", "-m", "first")
    for folder in list((world.root / "s").iterdir()):
        git(folder, "clone", "-q", str(origin), str(folder / "scratchpad" / "clone"))
    [result] = await world.clean()
    assert (result["ok"], result["error"]) == (False, "uncommitted")
    [left] = (world.root / "s").iterdir()
    assert (left / "scratchpad" / "clone" / "new.py").exists()


async def test_a_file_written_in_the_next_folder_long_after_the_pane_closed(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.folder()
    two_folders(world, monkeypatch, lambda left: (left / "scratchpad" / "late.txt").write_text("late"))
    path = world.transcript(SESSION, DIGITS)
    world.pane("pane-1", SESSION, at="2026-01-02T00:00:00Z")
    long_ago = datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()
    for each in [path, *(world.root / "s").rglob("*")]:
        os.utime(each, (long_ago, long_ago))
    [result] = await world.clean()
    assert (result["ok"], result["error"]) == (False, "unknown")
    [left] = (world.root / "s").iterdir()
    assert (left / "scratchpad" / "late.txt").exists()


async def test_claude_code_started_outside_while_the_records_are_read(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = world.closed_pane()
    real = pane_temp._load
    loads: list[int] = []

    async def load_and_start(root: Path, workspace_paths: list[str]) -> pane_temp._Known:
        known = await real(root, workspace_paths)
        loads.append(1)
        if len(loads) == 2:  # the one right before the deletion
            world.used = pane_temp._InUse(claude={42: str(world.workspace)})
        return known

    monkeypatch.setattr(pane_temp, "_load", load_and_start)
    [result] = await world.clean()
    assert (result["ok"], result["error"]) == (False, "unknown")
    assert folder.exists()


async def test_a_deletion_that_stops_half_way_says_what_it_freed(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = world.closed_pane()
    (folder / "scratchpad" / "more.txt").write_bytes(b"x" * 11)

    def half(root: Path, checked: pane_temp._Folder) -> None:
        (folder / "scratchpad" / "more.txt").unlink()
        raise PermissionError("no")

    monkeypatch.setattr(pane_temp, "_delete_folder", half)
    [result] = await world.clean()
    assert (result["error"], result["freedBytes"], result["removedCount"]) == ("failed", 11, 1)


@pytest.mark.parametrize("row_id", ["other:", "paneTemp:nobody", "rotatedLogs", "s/123456789012"])
async def test_only_a_pane_row_can_be_named(world: World, row_id: str) -> None:
    folder = world.closed_pane()
    world.folder(OTHER_DIGITS)
    [result] = await world.clean(row_id)
    assert result["ok"] is False
    assert folder.exists() and (world.root / "s" / OTHER_DIGITS).exists()


async def test_a_refused_row_does_not_stop_the_next(world: World) -> None:
    folder = world.closed_pane()
    results = await world.clean("paneTemp:nobody", "paneTemp:pane-1")
    assert [r["ok"] for r in results] == [False, True]
    assert not folder.exists()


# ── the listing of what runs ────────────────────────────────────────────────


def probe_with(monkeypatch: pytest.MonkeyPatch, files: str, commands: str) -> pane_temp._InUse | None:
    def run(argv: list[str]) -> str:
        if argv[0] == "lsof":
            return files
        if "uid=" not in argv[-1]:
            return commands
        rows = (line.split(" ", 1) for line in commands.splitlines())
        return "".join(f"{pid} {os.getuid()} {args}\n" for pid, args in rows)

    monkeypatch.setattr(pane_temp, "_run_probe", run)
    return pane_temp._probe(Path("/private/tmp/claude-7"))


def test_open_files_and_command_lines_name_folders(monkeypatch: pytest.MonkeyPatch) -> None:
    me = os.getpid()
    used = probe_with(
        monkeypatch,
        f"p{me}\nfcwd\nn/\np9\nfcwd\nn/private/tmp/claude-7/s/{DIGITS}\nf3\nn/private/tmp/claude-77/s/999999999999/x\n"
        "p12\nfcwd\nn/work/shop\nftxt\nn/bin/x\n",
        f"{me} python\n12 claude --continue\n13 /home/me/bin/claude\n14 vim claude.md\n10 python /tmp/claude-7/s/{OTHER_DIGITS}/scratchpad/watch.py\n11 claude --resume {SESSION}\n",
    )
    assert used == pane_temp._InUse(
        folders={f"s/{DIGITS}", f"s/{OTHER_DIGITS}"}, sessions={SESSION},
        claude={11: None, 12: "/work/shop", 13: None},
    )


@pytest.mark.parametrize("command", [
    "/Users/me/Library/Application Support/tools/claude --continue",
    "/Users/me/Library/Application Support/tools/claude",
    "node --max-old-space-size=8192 /opt/homebrew/bin/claude --continue",
    "node /opt/lib/node_modules/@anthropic-ai/claude-code/cli.js --continue",
    "/opt/lib/node_modules/@anthropic-ai/claude-code/bin/claude.exe -c",
    "/Users/me/.local/share/claude/versions/2.1.0 --continue",
])
def test_every_way_claude_code_is_started(monkeypatch: pytest.MonkeyPatch, command: str) -> None:
    me = os.getpid()
    used = probe_with(monkeypatch, f"p{me}\nfcwd\nn/\np12\nfcwd\nn/work/shop\n", f"{me} python\n12 {command}\n")
    assert used is not None and used.claude == {12: "/work/shop"}


@pytest.mark.parametrize("cwd", ["/work/\\xe6\\x88\\x91", "/work/^A"])
def test_a_working_folder_that_was_not_spelled_out(monkeypatch: pytest.MonkeyPatch, cwd: str) -> None:
    me = os.getpid()
    used = probe_with(monkeypatch, f"p{me}\nfcwd\nn/\np12\nfcwd\nn{cwd}\n", f"{me} python\n12 claude -c\n")
    assert used is not None and used.claude == {12: None}


def test_the_listing_is_asked_for_in_utf8(monkeypatch: pytest.MonkeyPatch) -> None:
    """An app started from the Dock has no locale, and lsof then escapes names."""
    asked: list[dict[str, str]] = []

    def run(argv: list[str], **kwargs: Any) -> Any:
        asked.append(kwargs.get("env") or {})
        return SimpleNamespace(stdout="/work/我的網站".encode(), stderr=b"", returncode=0)

    monkeypatch.delenv("LANG", raising=False)
    monkeypatch.setattr(pane_temp.subprocess, "run", run)
    assert pane_temp._run_probe(["lsof"]) == "/work/我的網站"
    assert asked[0].get("LC_ALL", "").endswith("UTF-8")
    assert asked[0].get("PATH") == os.environ["PATH"]


@pytest.mark.parametrize("program,code,said,fine", [
    ("lsof", 0, b"", True), ("lsof", 1, b"", True), ("lsof", 1, b"lsof: failed", False), ("lsof", 2, b"", False),
    ("ps", 0, b"", True), ("ps", 1, b"", False),
])
def test_nothing_found_is_told_from_a_failure(
    monkeypatch: pytest.MonkeyPatch, program: str, code: int, said: bytes, fine: bool
) -> None:
    monkeypatch.setattr(pane_temp.subprocess, "run", lambda argv, **kwargs: SimpleNamespace(
        stdout=b"p1\n", stderr=said, returncode=code))
    if fine:
        assert pane_temp._run_probe([program]) == "p1\n"
    else:
        with pytest.raises(subprocess.SubprocessError):
            pane_temp._run_probe([program])


@pytest.mark.skipif(shutil.which("lsof") is None, reason="needs lsof")
def test_lsof_names_what_is_open_in_one_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The real lsof, asked about this process and one folder of the test."""
    root = tmp_path.resolve() / "claude-7"
    for digits in (DIGITS, OTHER_DIGITS):
        (root / "s" / digits).mkdir(parents=True)
        (root / "s" / digits / "log.txt").write_text("x")
    real = pane_temp._run_probe
    commands = f"{os.getpid()} {os.getuid()} python\n"  # the real list of processes is not read
    monkeypatch.setattr(pane_temp, "_run_probe", lambda argv: real(argv) if argv[0] == "lsof" else commands)
    folder = next(f for f in pane_temp._list_folders(root)[0] if f.name == DIGITS)
    assert pane_temp._probe(root, folder) == pane_temp._InUse()
    children = [
        subprocess.Popen(["tail", "-f", str(root / "s" / digits / "log.txt")], stdout=subprocess.DEVNULL)
        for digits in (DIGITS, OTHER_DIGITS)
    ]
    try:
        used = None
        for _ in range(50):
            used = pane_temp._probe(root, folder)
            if used is None or used.folders:
                break
            time.sleep(0.1)
        assert used == pane_temp._InUse(folders={f"s/{DIGITS}"})
    finally:
        for child in children:
            child.kill()
            child.wait()


@pytest.mark.skipif(shutil.which("lsof") is None, reason="needs lsof")
@pytest.mark.parametrize("listed_as_claude", [False, True])
def test_lsof_names_a_file_that_was_last_read_by_another_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, listed_as_claude: bool
) -> None:
    """The system keeps one name of an open file, the one looked up last. With
    ``-p`` naming the process as well, the folder still has to be found."""
    root = tmp_path.resolve() / "claude-7"
    inside = root / "s" / DIGITS / "log.txt"
    inside.parent.mkdir(parents=True)
    inside.write_text("x")
    outside = tmp_path / "cache.txt"
    os.link(inside, outside)
    folder = pane_temp._list_folders(root)[0][0]
    child = subprocess.Popen(["tail", "-f", str(inside)], stdout=subprocess.DEVNULL)
    real = pane_temp._run_probe
    commands = f"{os.getpid()} {os.getuid()} python\n"  # the real list of processes is not read
    if listed_as_claude:
        commands += f"{child.pid} {os.getuid()} claude\n"

    def run(argv: list[str]) -> str:
        if argv[0] != "lsof":
            return commands
        outside.read_text()
        return real(argv)

    monkeypatch.setattr(pane_temp, "_run_probe", run)
    try:
        used = None
        for _ in range(50):
            used = pane_temp._probe(root, folder)
            if used is None or used.folders:
                break
            time.sleep(0.1)
        assert used is not None and used.folders == {f"s/{DIGITS}"}
    finally:
        child.kill()
        child.wait()


def test_a_list_asks_only_for_command_lines(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []

    def run(argv: list[str]) -> str:
        asked.append(argv[0])
        return f"{os.getpid()} {os.getuid()} python\n12 {os.getuid()} claude --resume {SESSION}\n"

    monkeypatch.setattr(pane_temp, "_run_probe", run)
    assert pane_temp._probe_commands(Path("/private/tmp/claude-7")) == pane_temp._InUse(sessions={SESSION})
    assert asked == ["ps"]


async def test_one_look_at_everything_and_one_at_each_folder(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    world.closed_pane()
    world.folder(OTHER_DIGITS)
    world.transcript(SESSION, OTHER_DIGITS)
    looked: list[str | None] = []

    def probe(root: Path, folder: Any = None) -> pane_temp._InUse:
        looked.append(folder and folder.name)
        return pane_temp._InUse()

    monkeypatch.setattr(pane_temp, "_probe", probe)
    await world.rows()
    assert looked == []
    results = await world.clean("paneTemp:pane-1", "paneTemp:nobody")
    assert [r["ok"] for r in results] == [True, False]
    assert looked[0] is None and sorted(looked[1:]) == sorted([DIGITS, OTHER_DIGITS])


async def test_a_look_at_one_folder_that_gave_no_answer(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = world.closed_pane()
    monkeypatch.setattr(pane_temp, "_probe", lambda root, folder=None: None if folder else pane_temp._InUse())
    await not_deleted(world, folder, "unknown")


async def test_what_only_the_look_at_one_folder_finds(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """The list of every open file has one name per file, which can be another link of it."""
    folder = world.closed_pane()
    used = pane_temp._InUse(folders={f"s/{DIGITS}"})
    monkeypatch.setattr(pane_temp, "_probe", lambda root, folder=None: used if folder else pane_temp._InUse())
    await not_deleted(world, folder, "inUse")


async def test_a_look_at_one_folder_that_took_too_long(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = world.closed_pane()
    me = os.getpid()

    def run(argv: list[str]) -> str:
        if "+D" in argv:
            raise subprocess.TimeoutExpired("lsof", 30)
        return f"p{me}\nfcwd\nn/\n" if argv[0] == "lsof" else f"{me} {os.getuid()} python\n"

    monkeypatch.setattr(pane_temp, "_probe", REAL_PROBE)
    monkeypatch.setattr(pane_temp, "_run_probe", run)
    await not_deleted(world, folder, "unknown")


async def test_panes_the_time_did_not_reach(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    first = world.closed_pane()
    second = world.folder(OTHER_DIGITS)
    world.transcript(OTHER_SESSION, OTHER_DIGITS)
    world.pane("pane-2", OTHER_SESSION)
    late = [0.0]
    real = pane_temp._delete_folder

    def slow(root: Path, folder: pane_temp._Folder) -> None:
        real(root, folder)
        late[0] = pane_temp.CLEAN_SECONDS

    monkeypatch.setattr(pane_temp, "_delete_folder", slow)
    monkeypatch.setattr(pane_temp, "time", SimpleNamespace(
        time=time.time, sleep=time.sleep, monotonic=lambda: time.monotonic() + late[0]))
    results = await world.clean("paneTemp:pane-1", "paneTemp:pane-2")
    assert [(r["ok"], r["error"]) for r in results] == [(True, None), (False, "outOfTime")]
    assert not first.exists()
    assert second.exists()


async def test_a_computer_without_lsof(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    world.closed_pane()
    assert (await pane_temp.scan([]))["unsupported"] is False
    monkeypatch.setattr(pane_temp, "_has_lsof", lambda: False)
    report = await pane_temp.scan([])
    assert report["unsupported"] is True
    assert [r["status"] for p in report["projects"] for r in p["rows"]] == ["unknown"]


async def test_a_platform_without_these_folders(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(os, "getuid")
    report = await pane_temp.scan([])
    assert (report["unsupported"], report["projects"], report["unassigned"]) == (True, [], None)
    [result] = (await pane_temp.clean(["paneTemp:pane-1"], []))["results"]
    assert (result["ok"], result["error"]) == (False, "unknown")


def test_claude_code_of_another_user_is_left_out(monkeypatch: pytest.MonkeyPatch) -> None:
    """lsof lists only this user's processes, so its folder is never known."""
    me, uid = os.getpid(), os.getuid()
    rows = [(me, uid, "python"), (12, uid + 1, "claude --continue"), (13, uid, "claude --continue")]

    def run(argv: list[str]) -> str:
        if argv[0] == "lsof":
            return f"p{me}\nfcwd\nn/\np13\nfcwd\nn/work/shop\n"
        with_uid = "uid=" in argv[-1]
        return "".join(f"{pid} {owner} {args}\n" if with_uid else f"{pid} {args}\n" for pid, owner, args in rows)

    monkeypatch.setattr(pane_temp, "_run_probe", run)
    used = pane_temp._probe(Path("/private/tmp/claude-7"))
    assert used is not None and used.claude == {13: "/work/shop"}


def test_a_listing_without_this_backend_is_no_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    me = os.getpid()
    assert probe_with(monkeypatch, "p1\nn/\n", f"{me} python\n") is None
    assert probe_with(monkeypatch, f"p{me}\nn/\n", "1 launchd\n") is None


@pytest.mark.parametrize("error", [
    subprocess.TimeoutExpired("lsof", 1), subprocess.CalledProcessError(1, "lsof"), FileNotFoundError("lsof"),
])
def test_a_listing_that_failed_is_no_answer(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    def fail(argv: list[str]) -> str:
        raise error

    monkeypatch.setattr(pane_temp, "_run_probe", fail)
    assert pane_temp._probe(Path("/private/tmp/claude-7")) is None


# ── the places it looks in ──────────────────────────────────────────────────


def test_the_temp_root_is_a_real_folder_of_this_user(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the resolving is replaced, so the real one is never looked at."""
    monkeypatch.setattr(pane_temp.Path, "resolve", lambda self, strict=False: tmp_path)
    root = tmp_path / f"claude-{os.getuid()}"
    assert pane_temp.temp_root() is None
    (tmp_path / "elsewhere").mkdir()
    root.symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    assert pane_temp.temp_root() is None
    root.unlink()
    root.mkdir()
    assert pane_temp.temp_root() == root
    uid = os.getuid()
    monkeypatch.setattr(os, "getuid", lambda: uid + 1)
    root.rename(tmp_path / f"claude-{uid + 1}")
    assert pane_temp.temp_root() is None


def test_an_isolated_backend_never_looks_at_the_real_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []

    def resolve(self: Path, strict: bool = False) -> Path:
        asked.append(str(self))
        return tmp_path / "none"

    monkeypatch.setattr(pane_temp.Path, "home", lambda: tmp_path / "home")
    monkeypatch.setattr(pane_temp.Path, "resolve", resolve)
    monkeypatch.setenv("AGENT_TEAM_ISOLATED_HOME", "1")
    assert pane_temp.temp_root() is None
    monkeypatch.delenv("AGENT_TEAM_ISOLATED_HOME")
    assert pane_temp.temp_root() is None
    assert asked == [str(tmp_path / "home" / "tmp"), "/tmp"]


def test_every_account_folder_is_read_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    shared = home / ".claude" / "projects"
    shared.mkdir(parents=True)
    slots = tmp_path / "profiles" / "claude"
    (slots / "linked" / "config-dir").mkdir(parents=True)
    (slots / "linked" / "config-dir" / "projects").symlink_to(shared, target_is_directory=True)
    own = slots / "own" / "config-dir" / "projects"
    own.mkdir(parents=True)
    monkeypatch.setattr(pane_temp.Path, "home", lambda: home)
    monkeypatch.setattr(pane_temp, "claude_projects_root", lambda: shared)
    monkeypatch.setattr(storage_service, "profiles_root", lambda: tmp_path / "profiles")
    assert pane_temp._transcript_roots() == [shared.resolve(), own.resolve()]
    (slots / "away" / "config-dir").mkdir(parents=True)
    (slots / "away" / "config-dir" / "projects").symlink_to(tmp_path / "not-there")
    assert pane_temp._transcript_roots() is None


async def test_an_account_folder_that_cannot_be_told(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = world.closed_pane()
    await world.rows()
    monkeypatch.setattr(pane_temp, "_transcript_roots", lambda: None)
    await refused(world, folder, "unknown")


# ── the handlers ────────────────────────────────────────────────────────────


async def test_the_two_requests_answer(world: World) -> None:
    folder = world.closed_pane()
    sent: list[dict[str, Any]] = []

    async def send_json(payload: dict[str, Any]) -> None:
        sent.append(payload)

    session = app.Session(SimpleNamespace(send_json=send_json))  # type: ignore[arg-type]
    from agent_team_backend import ws_handlers

    await ws_handlers.storage_pane_temp(session, "1", "storage.paneTemp", {})
    assert sent[0]["ok"] and sent[0]["payload"]["totalBytes"] == 100
    session.navide_window = True
    await ws_handlers.storage_pane_temp_cleanup(
        session, "2", "storage.paneTempCleanup", {"itemIds": ["paneTemp:pane-1", 7]}
    )
    assert sent[1]["payload"]["totalFreedBytes"] == 100
    assert not folder.exists()


async def test_only_a_navide_window_may_clean(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = world.closed_pane()
    cleaned: list[Any] = []
    clean = pane_temp.clean

    async def spy(*args: Any) -> Any:
        cleaned.append(args)
        return await clean(*args)

    monkeypatch.setattr(pane_temp, "clean", spy)
    sent: list[dict[str, Any]] = []

    async def send_json(payload: dict[str, Any]) -> None:
        sent.append(payload)

    session = app.Session(SimpleNamespace(send_json=send_json))  # type: ignore[arg-type]
    # Announced as a window, but never proved it.
    session.ui_bus_ready = True
    await app.handle_message(
        session, {"id": "1", "type": "storage.paneTempCleanup", "payload": {"itemIds": ["paneTemp:pane-1"]}}
    )
    assert sent[0]["ok"] is False and sent[0]["error"]["code"] == "UNAUTHORIZED"
    assert cleaned == []
    assert (folder / "scratchpad" / "notes.txt").read_bytes() == b"x" * 100
