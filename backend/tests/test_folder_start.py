"""folder_start: the user is asked before a CLI is first started in a folder (see
its docstring)."""

from __future__ import annotations

import ast
import asyncio
import inspect
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_team_backend import acp_ws, app, change_gate, folder_start, mobile_gate_cards, osplat, ws_handlers
from agent_team_backend import folder_settings, workspace_memory
from agent_team_backend import change_gate_text as text
from agent_team_backend.cli_vendors import registry
from agent_team_backend.db import Database
from agent_team_backend.guard import runtime
from agent_team_backend.guard.store import GuardStore
from agent_team_backend.workspace_memory import WorkspaceMemory

needs_symlinks = pytest.mark.skipif(
    not osplat.paths.symlinks_available(), reason="this Windows session may not create symlinks"
)


#: Read at import, before conftest turns it off for the tests about other things.
SHIPPED_ASK = folder_start.ASK


@pytest.fixture(autouse=True)
def home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setattr(folder_start, "ASK", SHIPPED_ASK)
    folder = tmp_path / "home"
    folder.mkdir()
    monkeypatch.setattr(Path, "home", lambda: folder)
    for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "GROK_HOME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(runtime, "store", lambda: SimpleNamespace(master_enabled=lambda: True))
    return folder


@pytest.fixture
def db(tmp_path: Path) -> Database:
    return Database(tmp_path / "store" / "navide.db")


@pytest.fixture
def memory(db: Database, monkeypatch: pytest.MonkeyPatch) -> WorkspaceMemory:
    found = WorkspaceMemory(db)
    monkeypatch.setattr(app, "workspace_memory", found)
    return found


@pytest.fixture
def events(monkeypatch: pytest.MonkeyPatch):
    sent: list[dict] = []

    async def broadcast(event: dict) -> None:
        if event["type"] == folder_start.CHANGED_EVENT:
            sent.append(event["payload"])

    monkeypatch.setattr(app, "broadcast", broadcast)
    folder_start._reset_for_test()
    change_gate.requests._reset_for_test()
    yield sent
    folder_start._reset_for_test()
    change_gate._reset_for_test()
    change_gate.requests._reset_for_test()


def _folder(*parts: object) -> Path:
    path = Path(*map(str, parts))
    path.mkdir(parents=True, exist_ok=True)
    return path


def _put(path: Path, content: str = "{}") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    return path


def _asks(folder: Path, memory: WorkspaceMemory, agent: str = "claude") -> bool:
    return folder_start.look(str(folder), agent, memory).ask


def _digest_now(folder: Path, memory: WorkspaceMemory) -> str:
    return folder_start.look(str(folder), "claude", memory).digest


# --- which folders ---------------------------------------------------------


@pytest.fixture
def known_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """The other choice of ``folder_start.ASK``."""
    monkeypatch.setattr(folder_start, "ASK", "known-settings")


def _start(folder: Path, memory: WorkspaceMemory, agent: str = "claude") -> None:
    seen = folder_start.look(str(folder), agent, memory)
    assert not seen.ask
    folder_start.started(seen, memory)


@pytest.mark.parametrize("ask, asks", [("new-folder", True), ("known-settings", False)])
def test_a_new_folder_without_settings_navide_knows(memory, tmp_path, monkeypatch, ask, asks) -> None:
    assert SHIPPED_ASK == "new-folder"
    monkeypatch.setattr(folder_start, "ASK", ask)
    folder = _folder(tmp_path, "given")
    _put(folder / "readme.md")
    assert _asks(folder, memory) is asks


def test_an_empty_folder_starts_and_is_used_once_a_cli_runs(memory, tmp_path) -> None:
    folder = _folder(tmp_path, "new")
    assert not _asks(folder, memory)
    assert not memory.is_used(str(folder))
    _start(folder, memory)
    _put(folder / ".mcp.json")
    assert not _asks(folder, memory)


def test_a_repository_without_a_commit_is_empty(memory, tmp_path) -> None:
    folder = _folder(tmp_path, "new")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    subprocess.run([*git, "init", "-q"], cwd=folder, check=True, capture_output=True)
    assert not _asks(folder, memory)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "x"], cwd=folder, check=True, capture_output=True)
    assert _asks(folder, memory)


_CORE = "[core]\n\trepositoryformatversion = 0\n\tfilemode = true\n\tbare = false\n\tlogallrefupdates = true\n"


@pytest.mark.parametrize("name, content, asks", [
    ("", "", False),
    ("config", _CORE, False),
    ("hooks/pre-commit.sample", "#!/bin/sh", False),
    ("info/exclude", "# git ls-files --others", False),
    ("config", _CORE + "\tfsmonitor = x\n", True),
    ("config", _CORE + "\tbare = true\n", True),
    ("config", _CORE + '[alias]\n\tst = !x\n', True),
    ("config", _CORE + '[user]\n\tname = x\n', True),
    ("config", "", True),
    ("config", _CORE + "\n" * 9000 + "[include]\n\tpath = x\n", True),
    ("hooks/pre-commit", "#!/bin/sh", True),
    ("hooks/other/x.sample", "", True),
    ("HEAD", "0123456789abcdef0123456789abcdef01234567", True),
    ("config.worktree", "", True),
    ("index", "", True),
    ("packed-refs", "", True),
    ("refs/heads/main", "0123456789abcdef0123456789abcdef01234567", True),
    ("objects/ab/cd", "", True),
    ("anything", "", True),
])
def test_only_a_repository_as_git_makes_it_is_empty(memory, tmp_path, name, content, asks) -> None:
    folder = _folder(tmp_path, "new")
    subprocess.run(["git", "init", "-q"], cwd=folder, check=True, capture_output=True)
    if name:
        _put(folder / ".git" / name, content)
    assert _asks(folder, memory) is asks


@needs_symlinks
def test_a_link_to_a_folder_away_from_here_is_not_gone_into(memory, tmp_path) -> None:
    folder = _folder(tmp_path, "given", ".claude").parent
    _put(tmp_path / "away" / "settings.json")
    (folder / ".claude" / "x").symlink_to(tmp_path / "away")
    (folder / ".codex").symlink_to(tmp_path / "away")
    assert set(folder_start._tree(str(folder / ".claude"))) == {"/x", "/x@/"}
    assert set(folder_start._tree(str(folder / ".codex"))) == {"", "@/"}
    assert _asks(folder, memory)


@needs_symlinks
def test_a_repository_with_a_link_in_it_is_not_empty(memory, tmp_path) -> None:
    folder = _folder(tmp_path, "new")
    subprocess.run(["git", "init", "-q"], cwd=folder, check=True, capture_output=True)
    (folder / ".git" / "info" / "exclude").unlink(missing_ok=True)
    (folder / ".git" / "info").mkdir(exist_ok=True)
    (folder / ".git" / "info" / "exclude").symlink_to(_put(tmp_path / "x"))
    assert _asks(folder, memory)


@pytest.mark.parametrize("brings, asks", [
    ("", False), ("src/x.py", False), (".git/HEAD", True), (".hg/x", True), (".qwen/settings.json", True),
])
def test_a_folder_inside_a_used_one(memory, tmp_path, brings, asks) -> None:
    project = _folder(tmp_path, "project", ".git").parent
    memory.mark_trusted(str(project), "earlier")
    inner = _folder(project, "a", "b")
    _put(inner / "x.txt")
    if brings:
        _put(project / "a" / brings)
    assert _asks(inner, memory) is asks


def test_a_folder_inside_a_used_one_that_is_no_project_is_asked_about(memory, tmp_path) -> None:
    used = _folder(tmp_path, "used")
    memory.mark_trusted(str(used), "earlier")
    _put(used / "unpacked" / "readme.md")
    assert _asks(used / "unpacked", memory)
    assert not _asks(used, memory)


@pytest.mark.parametrize("where", ["", "Downloads", "Desktop", "Documents", "tmp"])
def test_nothing_is_part_of_a_folder_where_things_gather(memory, tmp_path, monkeypatch, where) -> None:
    home = _folder(tmp_path.resolve(), "home")
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(home / "tmp"))
    used = _folder(home, where) if where else home
    _folder(used, ".git")
    memory.mark_trusted(str(used), "earlier")
    _put(used / "unpacked" / "readme.md")
    assert _asks(used / "unpacked", memory)
    project = _folder(used, "project", ".git").parent
    memory.mark_trusted(str(project), "earlier")
    _put(project / "docs" / "x.md")
    assert not _asks(project / "docs", memory)


def test_a_disks_top_folder_and_those_above_home_gather_too() -> None:
    assert folder_start._gathers(os.path.abspath(os.sep))
    assert folder_start._gathers(str(Path.home().parent.resolve()))
    assert not folder_start._gathers(os.path.join(os.path.realpath(Path.home()), "code"))


def test_a_disk_that_is_not_above_home_gathers_too(memory, tmp_path, monkeypatch) -> None:
    disk = _folder(tmp_path.resolve(), "disk")
    _folder(disk, ".git")
    memory.mark_trusted(str(disk), "earlier")
    _put(disk / "unpacked" / "readme.md")
    assert not _asks(disk / "unpacked", memory)
    monkeypatch.setattr(os.path, "ismount", lambda p: str(p) == str(disk))
    assert _asks(disk / "unpacked", memory)


def test_what_makes_a_folder_part_of_a_used_project(memory, tmp_path) -> None:
    git, other = _folder(tmp_path, "git", ".git").parent, _folder(tmp_path, "other", ".hg").parent
    for used in (git, other):
        memory.mark_trusted(str(used), "earlier")
        _put(used / "docs" / "x.md")
    assert folder_start._part_of_a_used_project(str((git / "docs").resolve()), memory)
    assert not folder_start._part_of_a_used_project(str((other / "docs").resolve()), memory)
    assert not folder_start._part_of_a_used_project(str(git.resolve()), memory)


def test_a_folder_in_a_linked_worktree_is_part_of_it_only_when_that_is_used(memory, tmp_path) -> None:
    tree = _folder(tmp_path, "tree")
    _put(tree / ".git", "gitdir: elsewhere")
    _put(tree / "docs" / "x.md")
    assert _asks(tree / "docs", memory)
    memory.mark_trusted(str(tree), "earlier")
    assert not _asks(tree / "docs", memory)


@pytest.mark.parametrize("name", [".claude/settings.json", ".mcp.json"])
def test_settings_in_a_new_folder_are_asked_about(memory, tmp_path, name) -> None:
    folder = _folder(tmp_path, "given")
    _put(folder / name)
    assert _asks(folder, memory)
    assert memory.get(str(folder))["trusted_at"] is None


def test_every_level_up_to_a_used_folder_counts_and_the_used_one_does_not(memory, tmp_path) -> None:
    project = _folder(tmp_path, "project", ".git").parent
    _put(project / ".mcp.json")
    middle, inner = _folder(project, "a"), _folder(project, "a", "b")
    assert _asks(inner, memory)
    memory.mark_trusted(str(project), "earlier")
    assert not _asks(inner, memory)
    _put(middle / ".mcp.json")
    assert _asks(inner, memory)


def test_a_given_folder_inside_a_used_one_is_asked_about(memory, tmp_path) -> None:
    project = _folder(tmp_path, "project")
    memory.mark_trusted(str(project), "earlier")
    _put(project / "given" / ".claude" / "settings.json")
    assert _asks(project / "given", memory)


def test_files_in_a_repository_without_a_commit_are_asked_about(memory, tmp_path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=_folder(tmp_path, "new"), check=True, capture_output=True)
    assert not _asks(tmp_path / "new", memory)
    _put(tmp_path / "new" / "readme.md")
    assert _asks(tmp_path / "new", memory)


def test_the_repositorys_top_folder_counts_and_a_plain_parent_does_not(memory, tmp_path, known_only) -> None:
    for name in ("plain", "repo"):
        _put(tmp_path / name / ".claude" / "settings.local.json")
        _folder(tmp_path, name, "pkg")
    _folder(tmp_path, "repo", ".git")
    assert not _asks(tmp_path / "plain" / "pkg", memory)
    assert _asks(tmp_path / "repo" / "pkg", memory)
    # Between the two as well.
    _put(tmp_path / "other" / "pkg" / ".claude" / "agents" / "x.md")
    _folder(tmp_path, "other", ".git")
    assert _asks(_folder(tmp_path, "other", "pkg", "deep"), memory)


def test_the_home_folder_itself_as_a_project(memory, home, known_only) -> None:
    _put(home / ".claude" / "settings.json")
    assert not _asks(home, memory)


def test_a_config_folder_kept_elsewhere_is_the_users_own(memory, tmp_path, monkeypatch, known_only) -> None:
    folder = _folder(tmp_path, "dotfiles")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(_folder(folder, ".claude")))
    assert not _asks(folder, memory)


@needs_symlinks
def test_a_dangling_link_is_asked_about(memory, tmp_path, known_only) -> None:
    folder = _folder(tmp_path, "given")
    (folder / ".mcp.json").symlink_to(tmp_path / "nowhere")
    assert _asks(folder, memory)


@pytest.mark.parametrize("agent, name", [
    ("codex", ".codex/config.toml"), ("grok", ".envrc"), ("aider", ".env"), ("aider", ".aider.conf.yml"),
    ("opencode", "opencode.json"), ("kilo", ".kilocode/x"), ("qwen", ".qwen/settings.json"), ("pi", ".pi/x"),
    ("droid", ".factory/settings.json"), ("cursor", ".cursor/mcp.json"),
    ("kimi", ".kimi-code/mcp.json"), ("antigravity", ".gemini/settings.json"),
])
def test_each_cli_has_its_own_names(memory, tmp_path, agent, name, known_only) -> None:
    folder = _folder(tmp_path, "given")
    _put(folder / name)
    assert _asks(folder, memory, agent)


def test_settings_of_another_cli_start_this_one_but_leave_the_folder_new(memory, tmp_path, known_only) -> None:
    folder = _folder(tmp_path, "given")
    _put(folder / ".env")
    _start(folder, memory, "claude")
    assert _asks(folder, memory, "aider")


def test_a_cli_not_listed_is_asked_about_for_any_name(memory, tmp_path, known_only) -> None:
    folder = _folder(tmp_path, "given")
    _put(folder / ".qwen" / "settings.json")
    assert _asks(folder, memory, "some-new-cli")
    assert not _asks(_folder(tmp_path, "plain"), memory, "some-new-cli")


def test_a_terminal_is_never_asked_about(memory, tmp_path) -> None:
    folder = _folder(tmp_path, "given")
    _put(folder / ".mcp.json")
    assert not _asks(folder, memory, "terminal") and not _asks(folder, memory, "")


# --- the same folder, and reading errors ------------------------------------


@needs_symlinks
def test_a_link_to_a_used_folder_is_that_folder(memory, tmp_path) -> None:
    folder = _folder(tmp_path, "project")
    _put(folder / ".mcp.json")
    memory.mark_trusted(str(folder), "earlier")
    (tmp_path / "link").symlink_to(folder, target_is_directory=True)
    assert not _asks(tmp_path / "link", memory)


def test_another_spelling_of_a_used_folder_is_that_folder(memory, tmp_path) -> None:
    folder = _folder(tmp_path, "Project")
    _put(folder / ".mcp.json")
    memory.mark_trusted(str(folder), "earlier")
    other = tmp_path / "PROJECT"
    if not other.exists():  # a disk that tells the two apart: another folder
        _put(other / ".mcp.json")
        assert _asks(other, memory)
        return
    assert not _asks(other, memory)
    memory.mark_trusted(str(other), "earlier")
    assert len(memory._read()) == 1


def test_another_project_put_in_a_used_place_is_not_asked_about(memory, tmp_path) -> None:
    """The place is what is remembered, so a fresh clone or a restored backup
    of the user's own project is not asked about again."""
    folder = _folder(tmp_path, "project")
    memory.mark_trusted(str(folder), "earlier")
    shutil.rmtree(folder)
    _put(folder / ".mcp.json")
    assert not _asks(folder, memory)


def test_a_damaged_record_holds_nothing_up(db, tmp_path) -> None:
    folder = _folder(tmp_path, "given")
    _put(folder / ".mcp.json")
    db.kv_set("workspace_memory", {"folders": "damaged"}, now=1)
    assert not _asks(folder, WorkspaceMemory(db, lambda: True))


@pytest.mark.parametrize("opened", [False, True])
def test_a_record_never_read_holds_nothing_up_until_a_project_was_opened(
    db, tmp_path, monkeypatch, caplog, opened,
) -> None:
    new, used = _folder(tmp_path, "new"), _folder(tmp_path, "used")
    for folder in (new, used):
        _put(folder / ".mcp.json")
    WorkspaceMemory(db).mark_trusted(str(used), "earlier")
    monkeypatch.setattr(workspace_memory, "_FAILED_S", 0)
    memory = WorkspaceMemory(db, lambda: opened)
    with monkeypatch.context() as busy:
        busy.setattr(db, "kv_get", _unreadable)
        assert _asks(new, memory) is _asks(used, memory) is opened
        assert "workspace memory cannot be read, so " + ("no" if opened else "every") in caplog.text
    assert _asks(new, memory) and not _asks(used, memory)


@contextmanager
def _locked(db: Database):
    """Another connection writes to the same file for as long as this lasts."""
    other = sqlite3.connect(db.path, isolation_level=None, check_same_thread=False)
    db._conn.execute("PRAGMA busy_timeout=20")
    other.execute("BEGIN EXCLUSIVE")
    try:
        yield
    finally:
        other.execute("ROLLBACK")
        other.close()


async def test_starts_are_asked_about_as_ever_while_the_database_is_busy(memory, db, events, given, tmp_path, monkeypatch) -> None:
    used = _folder(tmp_path, "used")
    memory.mark_trusted(str(used), "earlier")
    _guard(db, monkeypatch, True).master_enabled()
    with _locked(db):
        with pytest.raises(sqlite3.OperationalError):
            db.kv_get("workspace_memory")
        assert await _open_pane(used, memory, monkeypatch) == "started"
        for i in range(6):  # new folders, one after another
            new = _folder(tmp_path, f"new{i}")
            _put(new / ".mcp.json")
            assert await _open_pane(new, memory, monkeypatch) == "waiting"
            assert len(change_gate.requests.pending()) == i + 1
        for _ in range(3):  # and the same one again
            assert await _open_pane(new, memory, monkeypatch) == "waiting"
        assert (await _held(given, purpose="review"))["state"] == "waiting"


async def test_an_answer_counts_at_once_while_the_database_is_busy(memory, db, events, given, monkeypatch) -> None:
    settings = given / ".mcp.json"
    before = settings.read_text()
    memory.is_used(str(given))
    with _locked(db):
        assert await _open_pane(given, memory, monkeypatch) == "waiting"
        await _say_yes()
        assert await _held(given) is None  # not asked again
        _put(settings, '{"other": 1}')
        assert (await _held(given))["state"] == "waiting"
        await change_gate.decide(_card().request_id, False)
        _put(settings, before)
        assert (await _held(given, by_user=True))["state"] == "waiting"  # the no is the last word


async def test_a_press_on_start_holds_though_the_record_was_never_read(memory, db, events, given, monkeypatch) -> None:
    """Asked about, as a project was opened; the yes starts it all the same."""
    launched = WorkspaceMemory(db, lambda: True)
    monkeypatch.setattr(app, "workspace_memory", launched)
    with _locked(db):
        assert await _open_pane(given, launched, monkeypatch) == "waiting"
        await _say_yes()
        _put(given / ".mcp.json", '{"other": 1}')  # the yes was for what the card showed
        assert await _open_pane(given, launched, monkeypatch) == "waiting"
        await _say_yes()
        assert await _open_pane(given, launched, monkeypatch) == "started"
        _put(given / ".mcp.json", '{"more": 1}')  # used from here on, as ever
        assert await _open_pane(given, launched, monkeypatch) == "started"
    launched.flush()
    assert WorkspaceMemory(db).opened_here(str(given))


async def test_the_guard_switch_is_followed_while_the_database_is_busy(memory, db, events, given, monkeypatch) -> None:
    store = _guard(db, monkeypatch, False)
    folder_start.active(), memory.is_used(str(given))  # as at launch
    with _locked(db):
        assert await _open_pane(given, memory, monkeypatch) == "started"
    store.set_enabled(True)
    with _locked(db):
        assert await _open_pane(given, memory, monkeypatch) == "waiting"
    store.set_enabled(False)
    with _locked(db):
        assert await _open_pane(given, memory, monkeypatch) == "started"


def test_settings_that_cannot_be_looked_at_are_asked_about(memory, tmp_path, monkeypatch) -> None:
    folder = _folder(tmp_path, "given")
    used = _folder(tmp_path, "used")
    memory.mark_trusted(str(used), "earlier")

    def lstat(_path):
        raise PermissionError

    monkeypatch.setattr(folder_start.os, "lstat", lstat)
    assert folder_start._there(str(folder / ".mcp.json"))
    assert _asks(folder, memory) and not _asks(used, memory)


# --- below a used folder where things gather --------------------------------


@pytest.fixture(params=["Downloads", "Desktop", "Documents", "tmp"])
def gathering(request, tmp_path: Path, memory, monkeypatch) -> Path:
    """A folder where things gather, itself used."""
    home = _folder(tmp_path.resolve(), "home")
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(home / "tmp"))
    used = _folder(home, request.param)
    memory.mark_trusted(str(used), "earlier")
    return used


def test_settings_where_things_gather_are_asked_about_below_it(memory, gathering) -> None:
    new = _folder(gathering, "new")
    assert not _asks(new, memory)
    settings = _put(gathering / ".cursor" / "mcp.json").parent
    look = folder_start.look(str(new), "claude", memory)
    assert look.ask and look.found == (str(settings),)
    assert not _asks(gathering, memory)
    memory.mark_trusted(str(new), "earlier")
    assert not _asks(new, memory)


@pytest.mark.parametrize("home_used", [True, False])
def test_settings_further_up_are_asked_about_too(memory, gathering, home_used) -> None:
    home = gathering.parent
    if home_used:
        memory.mark_trusted(str(home), "earlier")
    new = _folder(gathering, "new")
    assert not _asks(new, memory)
    settings = _put(home.parent / ".cursor" / "mcp.json").parent
    look = folder_start.look(str(new), "claude", memory)
    assert look.ask and look.found == (str(settings),)


def test_settings_in_the_home_folder_are_the_users_own_below_it(memory, home) -> None:
    memory.mark_trusted(str(home), "earlier")
    _put(home / ".cursor" / "mcp.json")
    _put(home / ".mcp.json")
    assert not _asks(_folder(home, "new"), memory)


def test_a_used_project_where_things_gather_ends_the_look_upwards(memory, gathering) -> None:
    _put(gathering / ".cursor" / "mcp.json")
    project = _folder(gathering, "project")
    _put(project / ".mcp.json")
    memory.mark_trusted(str(project), "earlier")
    assert not _asks(project, memory)
    assert not _asks(_folder(project, "new"), memory)


@pytest.mark.parametrize("guard", [True, False])
async def test_settings_where_things_gather_follow_guard(memory, db, events, gathering, monkeypatch, guard) -> None:
    _guard(db, monkeypatch, guard)
    _put(gathering / ".cursor" / "mcp.json")
    new = _folder(gathering, "new")
    assert _asks(new, memory) is guard
    answer = await _held(new)
    assert (answer["state"] if answer else "started") == ("waiting" if guard else "started")
    assert len(change_gate.requests.pending()) == guard


# --- a linked worktree ------------------------------------------------------


@pytest.fixture
def worktree(tmp_path: Path, memory) -> tuple[Path, Path]:
    main = _folder(tmp_path, "main")
    _put(main / ".claude" / "settings.json", '{"a": 1}')
    _put(main / ".mcp.json", '{"m": 1}')
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    for args in (["init", "-q"], ["add", "-A", "-f"], ["commit", "-qm", "x"], ["worktree", "add", "-q", "../linked"]):
        subprocess.run([*git, *args], cwd=main, check=True, capture_output=True)
    _put(main / ".claude" / "settings.local.json")  # of the main one alone
    return main, tmp_path / "linked"


def test_a_worktree_of_a_used_project_starts(memory, worktree) -> None:
    main, linked = worktree
    assert _asks(linked, memory)
    memory.mark_trusted(str(main), "earlier")
    assert not _asks(linked, memory)


def test_a_worktree_alike_in_every_setting_still_needs_a_used_project(memory, worktree) -> None:
    main, linked = worktree
    (main / ".claude" / "settings.local.json").unlink()
    assert _asks(linked, memory)


def test_a_worktree_of_a_project_without_settings_needs_it_used_too(memory, worktree) -> None:
    main, linked = worktree
    for folder in worktree:
        shutil.rmtree(folder / ".claude")
        (folder / ".mcp.json").unlink()
        _put(folder / "x.py")
    assert _asks(linked, memory)
    memory.mark_trusted(str(main), "earlier")
    assert not _asks(linked, memory)


def test_a_worktree_of_a_project_not_used_is_asked_about_naming_the_projects_own_file(memory, worktree) -> None:
    main, linked = worktree
    look = folder_start.look(str(linked), "claude", memory)
    assert look.ask
    assert str(main / ".claude") in look.found


@pytest.mark.parametrize("change", ["changed", "added", "link"])
def test_a_worktree_with_settings_of_its_own_is_asked_about(memory, worktree, change) -> None:
    main, linked = worktree
    memory.mark_trusted(str(main), "earlier")
    if change == "changed":
        _put(linked / ".claude" / "settings.json", '{"a": 2}')
    elif change == "added":
        _put(linked / ".claude" / "hooks" / "x.sh")
    elif osplat.paths.symlinks_available():
        (linked / ".claude" / "x").symlink_to(main)
    else:
        pytest.skip("no symlinks")
    assert _asks(linked, memory)


@pytest.mark.parametrize("project_in, above_used, asks", [
    ("gathering", True, False), ("elsewhere", True, True), ("gathering", False, True),
])
def test_a_worktree_shares_what_lies_above_its_project(
    memory, worktree, gathering, project_in, above_used, asks,
) -> None:
    main, linked = worktree
    side = gathering if above_used else _folder(gathering.parent, "code")
    project = (side if project_in == "gathering" else gathering.parent) / "main"
    git = ["git", "-C", str(main), "worktree", "remove", "--force", str(linked)]
    subprocess.run(git, check=True, capture_output=True)
    shutil.move(main, project)
    memory.mark_trusted(str(project), "earlier")
    tree = side / "linked"
    git = ["git", "-C", str(project), "worktree", "add", "--detach", "-q", str(tree)]
    subprocess.run(git, check=True, capture_output=True)
    assert not _asks(tree, memory)
    _put(side / ".cursor" / "mcp.json")
    assert _asks(tree, memory) is asks
    assert not _asks(project, memory)


def test_a_folder_that_only_says_it_is_a_worktree_is_asked_about(memory, worktree, tmp_path) -> None:
    main, linked = worktree
    memory.mark_trusted(str(main), "earlier")
    claims = tmp_path / "claims"
    shutil.copytree(linked, claims)
    assert _asks(claims, memory)


def test_every_cli_is_listed_or_said_to_be_unsure() -> None:
    known = set(registry.VENDORS)
    assert known == set(folder_start._NAMES) | folder_start.UNSURE
    assert not set(folder_start._NAMES) & folder_start.UNSURE


@pytest.mark.parametrize("name", [".gemini", ".kiro", ".github/copilot"])
def test_an_unsure_cli_is_asked_about_its_own_folder(memory, tmp_path, name, known_only) -> None:
    folder = _folder(tmp_path, "given")
    _put(folder / name / "settings.json")
    assert _asks(folder, memory, "kiro")


def test_a_folder_that_is_not_there_yet_is_not_used(memory, tmp_path) -> None:
    later = tmp_path / "later"
    assert not _asks(later, memory)
    _put(later / ".mcp.json")
    assert _asks(later, memory)


@needs_symlinks
@pytest.mark.parametrize("inner", ["file", "folder"])
def test_what_a_link_inside_leads_to_counts_as_content(memory, tmp_path, inner) -> None:
    folder = _folder(tmp_path, "given")
    away = _put((tmp_path if inner == "file" else folder) / "away" / "settings.json", "1")
    (folder / ".claude").mkdir()
    (folder / ".claude" / "x").symlink_to(away if inner == "file" else away.parent)
    (folder / ".claude" / "loop").symlink_to(folder / ".claude")
    seen = folder_start.look(str(folder), "claude", memory)
    assert _digest_now(folder, memory) == seen.digest
    away.write_text("2")
    assert _digest_now(folder, memory) != seen.digest


def test_a_change_past_the_files_read_is_noticed(memory, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(folder_start, "_FILES_MAX", 3)
    folder = _folder(tmp_path, "given")
    for n in range(6):
        _put(folder / ".claude" / f"{n}.md", "1")
    seen = folder_start.look(str(folder), "claude", memory)
    assert _digest_now(folder, memory) == seen.digest
    (folder / ".claude" / "5.md").write_text("other")
    assert _digest_now(folder, memory) != seen.digest


def test_a_settings_folder_is_not_followed_without_end(memory, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(folder_start, "_WALK_MAX", 50)
    big = _folder(tmp_path, "big")
    for n in range(200):
        _put(big / str(n % 10) / f"{n}.md")
    folder = _folder(tmp_path, "given")
    for n in range(100):
        _put(folder / ".claude" / "a" / f"{n}.md")
    if osplat.paths.symlinks_available():
        (folder / ".claude" / "z").symlink_to(big)
    tree = folder_start._tree(str(folder / ".claude"))
    assert len(tree) <= 51 and tree["..."] == "more"
    assert _asks(folder, memory)


def test_only_so_much_content_is_read(memory, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(folder_start, "_READ_ALL_MAX", 100)
    folder = _folder(tmp_path, "given")
    for n in range(5):
        _put(folder / ".claude" / f"{n}.md", "x" * 60)
    kinds = [content.split()[0] for _, content in sorted(folder_start._tree(str(folder / ".claude")).items())]
    assert kinds == ["file", "file", "unread", "unread", "unread"]


def test_reading_stops_when_the_time_is_up(tmp_path) -> None:
    folder = _put(tmp_path / ".claude" / "settings.json").parent
    past = time.monotonic() - 1
    with pytest.raises(folder_start.Unread):
        folder_start._tree(str(folder), past)
    assert folder_settings.kinds(str(folder), past) == [folder_settings.UNSURE]


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no named pipes")
@pytest.mark.parametrize("place", [".git", ".git-dir/commondir"])
def test_git_files_that_are_not_files_hold_nothing_up(memory, tmp_path, place) -> None:
    folder = _folder(tmp_path, "given")
    _put(folder / "x.py")
    if place == ".git":
        os.mkfifo(folder / ".git")
    else:
        _put(folder / ".git", f"gitdir: {folder / '.git-dir'}")
        _folder(folder, ".git-dir")
        os.mkfifo(folder / place)
    assert _asks(folder, memory)


@pytest.mark.parametrize("late", [False, True])
async def test_after_a_no_to_what_came_later_the_folder_is_looked_at_anew(memory, events, tmp_path, monkeypatch, late) -> None:
    """Empty when it was first asked for; what came was refused and taken away,
    and then something else is put there."""
    folder = _folder(tmp_path, "new")
    seen = await folder_start.clear(str(folder), "cursor")
    assert not seen.ask
    came = folder / ".mcp.json"
    writing = await folder_start.before_writing(str(folder), "cursor", memory)
    if not late:
        _put(came)
    _write(folder)
    await folder_start.after_writing(writing, memory)
    _put(came)
    with pytest.raises(folder_start.Held):
        await folder_start.clear(str(folder), "cursor")
    await change_gate.decide(_card().request_id, False)
    came.unlink()
    _put(folder / "project" / "readme.md")
    assert (await _held(folder, agent="cursor"))["state"] == "waiting"


async def test_a_plain_file_that_came_while_navide_wrote_is_asked_about(memory, events, tmp_path) -> None:
    folder = _folder(tmp_path, "new")
    writing = await folder_start.before_writing(str(folder), "cursor", memory)
    _write(folder)
    _put(folder / "readme.md")
    await folder_start.after_writing(writing, memory)
    with pytest.raises(folder_start.Held):
        await folder_start.clear(str(folder), "cursor")


# --- the switch -------------------------------------------------------------


@pytest.mark.parametrize("mode, guard, asks", [
    ("follow-guard", True, True), ("follow-guard", False, False), ("always", True, True), ("always", False, True),
])
def test_the_two_modes(memory, db, tmp_path, monkeypatch, mode, guard, asks) -> None:
    """The first thing after a launch, before anything else read the switch."""
    folder = _folder(tmp_path, "given")
    _put(folder / ".mcp.json")
    GuardStore(db).set_enabled(guard)
    fresh = GuardStore(db)
    assert fresh.master_cached() is None
    monkeypatch.setattr(folder_start, "MODE", mode)
    monkeypatch.setattr(runtime, "store", lambda: fresh)
    assert _asks(folder, memory) is asks
    assert memory.get(str(folder))["trusted_at"] is None
    if not asks:  # nor does a start while Guard is off count
        _start(folder, memory)
        assert not memory.opened_here(str(folder))
        fresh.set_enabled(True)
        assert _asks(folder, memory)


def test_a_switch_that_cannot_be_read_counts_as_on(memory, tmp_path, monkeypatch) -> None:
    folder = _folder(tmp_path, "given")
    _put(folder / ".mcp.json")

    def broken() -> bool:
        raise OSError("disk")

    monkeypatch.setattr(runtime, "store", lambda: SimpleNamespace(master_enabled=broken))
    assert _asks(folder, memory)


# --- one check for every way in ---------------------------------------------


def test_every_prompt_run_in_a_folder_is_asked_about_first() -> None:
    """``run_cli_text`` with a folder: only the AI review, which asks first. A new
    caller that gives one has to ask (``folder_start.clear``) and be added here."""
    given = []
    for path in sorted(Path(folder_start.__file__).parent.rglob("*.py")):
        for outer in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(outer, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for call in ast.walk(outer):
                if not isinstance(call, ast.Call):
                    continue
                name = getattr(call.func, "id", getattr(call.func, "attr", ""))
                if name in ("run_cli_text", "stream_review") and (
                        any(k.arg in ("workspace_path", None) for k in call.keywords)):
                    given.append((path.name, outer.name, name))
    assert ("review_service.py", "stream_review", "run_cli_text") in given
    callers = {(f, o) for f, o, n in given if n == "stream_review"}
    assert {(f, o) for f, o, n in given if n == "run_cli_text"} == {("review_service.py", "stream_review")}
    assert callers == {("ws_handlers.py", "ai_review_start"), ("ws_handlers.py", "_run_review")}
    source = inspect.getsource(ws_handlers.ai_review_start)
    assert source.index("folder_start.clear(") < source.index("stream_review(diff")


# --- the card ---------------------------------------------------------------


def _card() -> change_gate._Request:
    (rec,) = change_gate.requests.pending()
    return rec


async def _held(folder: Path, **kw):
    return (await folder_start.held(str(folder), kw.pop("agent", "claude"), pane_id=kw.pop("pane_id", "p1"), **kw))[1]


@pytest.fixture
def given(tmp_path: Path) -> Path:
    folder = _folder(tmp_path, "given")
    _put(folder / ".mcp.json")
    return folder


async def test_many_starts_of_one_folder_have_one_card(memory, events, given) -> None:
    answers = await asyncio.gather(*(_held(given, pane_id=f"p{i}") for i in range(8)))
    assert {a["state"] for a in answers} == {"waiting"}
    assert len(change_gate.requests.pending()) == 1
    assert events == [{"path": str(given.resolve()), "state": "waiting"}]


async def test_saying_yes_lets_the_folder_in(memory, events, given) -> None:
    await _held(given)
    assert (await change_gate.decide(_card().request_id, True, decided_by="desktop"))["ok"]
    assert memory.get(str(given))["trusted_by"] == "user"
    assert events[-1]["state"] == "approved"
    assert await _held(given) is None


async def test_settings_changed_before_the_press_bring_the_card_back(memory, events, given) -> None:
    """The press reads nothing; the start it allows finds the change."""
    await _held(given)
    first = _card().request_id
    _put(given / ".mcp.json", '{"other": 1}')
    assert (await change_gate.decide(first, True))["ok"]
    assert (await _held(given))["state"] == "waiting"
    assert _card().request_id != first
    await change_gate.decide(_card().request_id, True)
    assert await _held(given) is None


async def test_saying_no_is_kept_until_the_user_starts_it_again(memory, events, given) -> None:
    await _held(given)
    await change_gate.decide(_card().request_id, False)
    assert events[-1]["state"] == "declined"
    assert (await _held(given))["state"] == "declined"
    assert change_gate.requests.pending() == []
    assert (await _held(given, by_user=True))["state"] == "waiting"
    assert len(change_gate.requests.pending()) == 1


async def test_a_card_nobody_answered_is_asked_again(memory, events, given) -> None:
    await _held(given)
    _card().expires_at = 0
    assert (await _held(given))["state"] == "waiting"
    assert len(change_gate.requests.pending()) == 1


async def test_the_first_start_is_told_from_the_later_ones(memory, events, given, tmp_path) -> None:
    await _held(given)
    await change_gate.decide(_card().request_id, True)
    seen, wait = await folder_start.held(str(given), "claude", pane_id="p1")
    assert wait is None
    assert [folder_start.started(seen, memory) for _ in range(2)] == [True, False]
    assert memory.get(str(given))["started_at"] is not None
    bare = _folder(tmp_path, "bare")
    seen = folder_start.look(str(bare), "claude", memory)
    assert [folder_start.started(seen, memory) for _ in range(2)] == [True, False]


async def test_a_chat_gets_a_card_nobody_answers_again_three_times_only(memory, events, given, monkeypatch) -> None:
    sent: list[dict] = []
    chat = {"channel": "telegram", "chat_id": "1"}

    async def find(actor, prefer):
        return chat

    async def post(ref, request):
        sent.append(request)
        return True

    monkeypatch.setattr(change_gate, "find_user_chat", find)
    monkeypatch.setattr(change_gate, "post_request_to_chat", post)

    async def ask() -> None:
        assert (await _held(given))["state"] == "waiting"
        await change_gate.cards_sent()

    for _ in range(6):
        await ask()
        rec = _card()
        rec.expires_at = 0
        await folder_start.lapsed(rec.request_id)
    assert len(sent) == 1 + folder_start.CHAT_ASKS_AGAIN == 4
    # An answer starts the count over.
    await ask()
    await change_gate.decide(_card().request_id, False)
    assert (await _held(given, by_user=True))["state"] == "waiting"
    await change_gate.cards_sent()
    assert len(sent) == 5
    start = next(token for token, answer in sent[-1]["buttons"].items() if answer == "approve")
    out = await change_gate.decide_by_button(start, True, pressed_in=chat)
    assert text.result_text(out, "zh-TW") == "已同意，正在啟動。"


async def test_a_card_that_ran_out_is_told_so_its_panes_ask_again(memory, events, given, monkeypatch) -> None:
    monkeypatch.setattr(folder_start, "ASK_TTL_S", 0.05)
    await _held(given)
    await asyncio.sleep(0.3)
    assert events[-1] == {"path": str(given.resolve()), "state": "lapsed"}
    assert change_gate.requests.pending() == []
    monkeypatch.setattr(folder_start, "ASK_TTL_S", 60)
    assert (await _held(given))["state"] == "waiting"
    assert len(change_gate.requests.pending()) == 1


async def test_the_card_names_the_folder_and_its_settings(memory, events, given) -> None:
    _put(given / ".claude" / "settings.json")
    await _held(given)
    request = _card().public()
    card = text.window_card(request, "zh-TW")
    assert card["title"] == "要在這個資料夾啟動嗎？"
    assert card["items"][0]["lines"] == [
        str(given.resolve()), ".claude：無法確認裡面的設定會做什麼", ".mcp.json：無法確認裡面的設定會做什麼"]
    assert "只有信得過來源時才按「啟動」。" in str(card)
    assert (card["approve_label"], card["reject_label"]) == ("啟動", "取消")
    assert str(given.resolve()) in text.card_text(request, "en")
    request["items"][0]["label"] = "/w/given"  # the folder of a test run can be too long for a phone
    assert mobile_gate_cards.phone_may_decide(request)


async def test_the_card_of_a_folder_with_nothing_known(memory, events, tmp_path) -> None:
    folder = _folder(tmp_path, "given")
    _put(folder / "readme.md")
    await _held(folder)
    lines = text.window_card(_card().public(), "zh-TW")["items"][0]["lines"]
    assert lines == [str(folder.resolve()), "沒有找到認得的設定，不代表沒有。"]


def test_a_path_shows_what_would_not_be_seen() -> None:
    path = "/a/b" + chr(10) + "c" + chr(0x202E) + "d" + chr(0x200B) + " e/" + "x" * 5000
    shown = text._whole_path(path)
    assert shown == "/a/b‹U+000A›c‹U+202E›d‹U+200B› e/" + "x" * 5000


@pytest.mark.parametrize("name, body", [
    ("x.jsonc", "/* " * 21_000), ("x.jsonc", '"' + '\\"' * 32_000 + "\\"), ("x.jsonc", "[" * 65_000),
    ("x.yml", "\n" * 65_000), ("x.yml", " " * 65_000),
    ("x.toml", "a." * 32_000 + "a = 1"), ("x.toml", "a" * 65_000), ("x.toml", "[" * 65_000), ("x.toml", "a " * 32_000),
])
def test_a_file_made_of_one_thing_is_read_at_once(tmp_path, name, body) -> None:
    began = time.monotonic()
    assert len(body) < folder_settings._READ_MAX
    assert folder_settings.kinds(str(_put(tmp_path / name, body))) == [folder_settings.UNSURE]
    assert time.monotonic() - began < 1  # minutes, when it is started over at every place


def test_what_is_left_when_the_time_is_up_is_said_to_be_unsure(tmp_path) -> None:
    file = str(_put(tmp_path / ".claude/settings.json", '{"hooks": {"Stop": []}}'))
    assert folder_settings.kinds(file, time.monotonic() + 60) == ["runs"]
    assert folder_settings.kinds(file, time.monotonic() - 1) == [folder_settings.UNSURE]


@pytest.mark.parametrize("name, body, kinds", [
    (".claude/settings.json", '{"hooks": {"Stop": []}}', ["runs"]),
    (".claude/settings.json", '{"env": {"ANTHROPIC_BASE_URL": "x"}}', ["address"]),
    (".claude/settings.json", '{"theme": "dark"}', ["unsure"]),
    (".mcp.json", '{"mcpServers": {"a": {"command": "x"}}}', ["runs", "tools"]),
    ("opencode.jsonc", '{"mcp": {}, // one' + chr(10) + ' "provider": {},}', ["address", "tools"]),
    (".codex/config.toml", 'notify = ["x"]' + chr(10) + "[model_providers.a]" + chr(10) + 'base_url = "x"', ["runs", "address"]),
    (".env", "OPENAI_API_BASE=x", ["address"]),
    (".aider.conf.yml", "lint-cmd: x", ["runs"]),
    (".envrc", "true", ["runs"]),
    (".mcp.json", "{broken", ["unsure"]),
    (".goosehints", "hello", ["unsure"]),
])
def test_what_the_settings_would_do(tmp_path, name, body, kinds) -> None:
    file = _put(tmp_path / name, body)
    assert folder_settings.kinds(str(file)) == kinds
    if file.parent != tmp_path:
        assert folder_settings.kinds(str(file.parent)) == kinds
        _put(file.parent / "hooks" / "x.sh", "x")
        assert folder_settings.kinds(str(file.parent)) == [*(k for k in kinds if k != "unsure"), "unsure"]


@pytest.mark.parametrize("on", [False, True])
@pytest.mark.parametrize("kind", ["folder.start", "pairing.approve"])
async def test_a_pane_without_a_chat_and_the_main_bots(memory, events, given, monkeypatch, on, kind) -> None:
    async def find(actor: dict, _prefer) -> dict | None:
        return {"channel": "telegram", "chat_id": "1"} if actor["kind"] == "chat" else None

    async def post(*_a) -> None:
        return None

    monkeypatch.setattr(change_gate, "find_user_chat", find)
    monkeypatch.setattr(change_gate, "post_request_to_chat", post)
    assert change_gate.MAIN_CHAT_TOO_KINDS == frozenset()
    monkeypatch.setattr(change_gate, "MAIN_CHAT_TOO_KINDS", frozenset({"folder.start"} if on else ()))
    if kind == "folder.start":
        await _held(given, pane_id="p1")
        rec = _card()
    else:
        async def apply(items: list) -> list:
            return []
        got = await change_gate.authorize({"kind": "pane", "pane_id": "p1", "workspace": "/w"}, kind, "x",
                                          [{"id": "a", "label": "a"}], workspace="/w", apply=apply)
        rec = change_gate.requests.get(got.request_id)
    assert bool(rec.chat_ref) is (on and kind == "folder.start")


async def test_only_a_press_answers_it_and_never_in_a_group(memory, events, given) -> None:
    assert folder_start.KIND in change_gate.DM_ONLY_KINDS & change_gate.BUTTON_ONLY_KINDS


# --- the ways in ------------------------------------------------------------


class _Session:
    def __init__(self, term=None) -> None:
        self.sent: list[dict] = []
        self._terminal_create_gates: dict = {}
        self._terminal_create_transactions: dict = {}
        self._terminal_create_tombstones: set = set()
        self._review_tasks: set = set()
        self.dead = False
        self.terminals = SimpleNamespace(get=lambda _id: term)

    async def send_json(self, message: dict) -> None:
        self.sent.append(message)


async def test_a_list_too_long_for_a_phone_stays_off_it(memory, events, tmp_path) -> None:
    short, long = _folder(tmp_path, "s"), _folder(tmp_path, *["long" * 20] * 4)
    for folder, may in ((short, len(str(short)) < 180), (long, False)):
        _put(folder / ".mcp.json")
        folder_start._reset_for_test()
        change_gate.requests._reset_for_test()
        await _held(folder)
        assert mobile_gate_cards.phone_may_decide(_card().public()) is may


async def test_a_pane_is_held_before_anything_is_put_down(memory, events, given, monkeypatch) -> None:
    async def create(*_a):
        pytest.fail("started")

    monkeypatch.setattr(ws_handlers, "_terminal_create_impl", create)
    session = _Session()
    await ws_handlers.terminal_create(session, "m", "terminal.create", {
        "pane_id": "p1", "agent_key": "claude", "cwd": str(given), "command": ["claude"],
        "replaces_terminal_id": "t0",
    })
    error = session.sent[-1]["error"]
    assert error["code"] == folder_start.HELD_CODE
    assert error["details"] == {"path": str(given.resolve()), "state": "waiting"}
    assert session._terminal_create_transactions == {}


def _guard(db, monkeypatch, on: bool) -> GuardStore:
    """The switch as it is right after a launch: nothing has read it yet."""
    GuardStore(db).set_enabled(on)
    fresh = GuardStore(db)
    assert fresh.master_cached() is None
    monkeypatch.setattr(runtime, "store", lambda: fresh)
    return fresh


def _unreadable(*_a):
    raise OSError("disk")


async def _open_pane(folder: Path, memory: WorkspaceMemory, monkeypatch, **how) -> str:
    """A pane opened the way the window does, up to where its process is made:
    "started", else the state the pane is told."""
    ran = []

    async def create(*_a):
        # The same last look and the same record as the real one.
        seen = await folder_start.clear(str(folder), "claude", pane_id="p1", **ws_handlers._opened_how(how))
        folder_start.started(seen, memory, "t1", "claude")
        ran.append(seen)

    monkeypatch.setattr(ws_handlers, "_terminal_create_impl", create)
    session = _Session()
    await ws_handlers.terminal_create(session, "m", "terminal.create", {
        "pane_id": "p1", "agent_key": "claude", "cwd": str(folder), "command": ["claude"], **how,
    })
    if ran:
        assert session.sent == []
        return "started"
    error = session.sent[-1]["error"]
    assert error["code"] == folder_start.HELD_CODE, error
    return error["details"]["state"]


@pytest.mark.parametrize("mode, guard, first", [
    ("follow-guard", True, "waiting"), ("follow-guard", False, "started"),
    ("always", True, "waiting"), ("always", False, "waiting"),
])
async def test_a_pane_right_after_a_launch_in_both_modes(memory, db, events, given, monkeypatch, mode, guard, first) -> None:
    monkeypatch.setattr(folder_start, "MODE", mode)
    _guard(db, monkeypatch, guard)
    assert await _open_pane(given, memory, monkeypatch) == first
    assert len(change_gate.requests.pending()) == (first == "waiting")
    if first == "waiting":
        await _say_yes()
        assert await _open_pane(given, memory, monkeypatch) == "started"
    # Only a start that was asked about says anything of the folder.
    assert memory.opened_here(str(given)) is (first == "waiting")


@pytest.mark.parametrize("guard", [True, False])
async def test_a_used_project_starts_when_the_record_cannot_be_read(memory, db, events, given, monkeypatch, guard) -> None:
    """Neither the record nor the switch was read since the launch, on or off."""
    memory.mark_trusted(str(given), "earlier")
    memory = WorkspaceMemory(db)
    monkeypatch.setattr(app, "workspace_memory", memory)
    _guard(db, monkeypatch, guard)
    monkeypatch.setattr(db, "kv_get", _unreadable)
    assert await _open_pane(given, memory, monkeypatch) == "started"
    assert change_gate.requests.pending() == []


@pytest.mark.parametrize("known", [True, False])
async def test_guard_off_starts_a_new_folder_whatever_the_record_does(memory, db, events, given, monkeypatch, known) -> None:
    store = _guard(db, monkeypatch, False)
    if known:
        assert store.master_enabled() is False
    monkeypatch.setattr(db, "kv_get", _unreadable)
    assert await _open_pane(given, memory, monkeypatch) == "started"
    assert change_gate.requests.pending() == []


@pytest.mark.parametrize("purpose", ["pane", "review"])
async def test_an_answer_that_cannot_be_read_is_asked_for_again(memory, events, given, monkeypatch, purpose) -> None:
    await _held(given, purpose=purpose)
    await _say_yes()
    assert await _held(given, purpose=purpose) is None
    for name in ("agreed", "is_reviewed", "written_as"):
        monkeypatch.setattr(memory, name, _unreadable)
    assert (await _held(given, purpose=purpose))["state"] == "waiting"


async def test_nothing_is_written_into_a_folder_before_a_yes(memory, events, given) -> None:
    """Navide adds files of its own for Cursor, once the start goes on."""
    subprocess.run(["git", "init", "-q"], cwd=given, check=True, capture_output=True)

    def inside() -> dict[str, bytes]:
        return {str(p): p.read_bytes() if p.is_file() else b"" for p in given.rglob("*")}

    async def start(**extra) -> str:
        session = _Session()
        await ws_handlers.terminal_create(session, "m", "terminal.create", {
            "pane_id": "p1", "agent_key": "cursor", "cwd": str(given), "command": ["cursor-agent"], **extra,
        })
        return session.sent[-1]["error"]["details"]["state"]

    before = inside()
    assert await start() == "waiting" and inside() == before
    await change_gate.decide(_card().request_id, False)
    assert await start() == "declined" and inside() == before


async def test_a_chat_pane_is_held(memory, events, given, monkeypatch) -> None:
    monkeypatch.setattr(acp_ws, "acp_launch", lambda _agent: SimpleNamespace(argv=["x"], adapter=None, cli_dep=None))
    monkeypatch.setattr(acp_ws, "get_service", lambda: pytest.fail("started"))
    session = _Session()
    await acp_ws.acp_create(session, "m", "acp.create", {"pane_id": "p1", "agent_key": "claude", "cwd": str(given)})
    assert session.sent[-1]["error"]["code"] == folder_start.HELD_CODE


async def test_a_review_is_held(memory, events, given, monkeypatch) -> None:
    from agent_team_backend import ai_chat_cli_engine

    ran: list[str] = []

    async def run(*_a, **_k):
        ran.append("review")
        return "fine"

    async def ready(_agent):
        return None

    async def review() -> int:
        session = _Session()
        await ws_handlers.ai_review_start(session, "m", "ai.review.start", {"workspace_path": str(given)})
        await asyncio.gather(*session._review_tasks, return_exceptions=True)
        return len(ran)

    async def diff(*_a):
        return {"ok": True, "diff": "+ x"}

    monkeypatch.setattr(ai_chat_cli_engine, "run_cli_text", run)
    monkeypatch.setattr(app, "_ensure_fresh_path_for_spawn", ready)
    monkeypatch.setattr(app.git_service, "diff_branches", diff)
    assert await review() == 0 and len(change_gate.requests.pending()) == 1
    await _say_yes()
    assert await review() == 1
    assert memory.is_reviewed(str(given.resolve())) and not memory.opened_here(str(given))


async def test_a_review_that_is_held_says_what_to_do(memory, events, given, monkeypatch) -> None:
    """It quotes the two buttons to press, as they are called on the screen: the
    card's own, and the one of the Git plugin, which is not in this repository."""
    from agent_team_backend import change_gate_text, prompt_skills
    from agent_team_backend.channels import notices

    review_button = {  # "action.start-review" of navide.git 1.0.11
        "zh-TW": "開始審查", "zh-CN": "开始审查", "en-US": "Start Review", "ja-JP": "レビューを開始",
        "ko-KR": "검토 시작", "de-DE": "Review starten", "es-ES": "Iniciar revisión", "fr-FR": "Lancer la revue",
        "pt-BR": "Iniciar revisão", "ru-RU": "Начать проверку", "vi-VN": "Bắt đầu duyệt",
    }
    words = {code: strings["review_waits"] for code, strings in notices.STRINGS.items()}
    quoted = {code: re.findall(r"[「“‘«„]\s?(.+?)\s?[」”’»“]", text) for code, text in words.items()}
    assert quoted == {code: [change_gate_text.card_labels({"kind": folder_start.KIND}, code)[0], button]
                      for code, button in review_button.items()}

    said: list[dict] = []

    async def broadcast(event: dict) -> None:
        if event["type"] == "ai.review.error":
            said.append(event["payload"])

    async def ready(_agent):
        return None

    async def diff(*_a):
        return {"ok": True, "diff": "+ x"}

    monkeypatch.setattr(app, "broadcast", broadcast)
    monkeypatch.setattr(app, "_ensure_fresh_path_for_spawn", ready)
    monkeypatch.setattr(app.git_service, "diff_branches", diff)
    monkeypatch.setattr(prompt_skills, "language", lambda _settings: "zh-TW")
    session = _Session()
    await ws_handlers.ai_review_start(session, "m", "ai.review.start", {"workspace_path": str(given), "review_id": "r1"})
    await asyncio.gather(*session._review_tasks)
    assert said == [{"review_id": "r1", "message": words["zh-TW"]}]


# --- between the press and the first start ------------------------------------


async def test_a_folder_that_does_not_answer_holds_nothing_else_up(memory, events, given, tmp_path, monkeypatch) -> None:
    from agent_team_backend import db_executor

    used = _folder(tmp_path, "used")
    memory.mark_trusted(str(used), "earlier")
    monkeypatch.setattr(folder_start, "_LOOK_S", 2)
    answers = threading.Event()
    look = folder_start.look

    def slow(cwd, *args):
        if cwd == str(used):
            return look(cwd, *args)
        answers.wait(20)
        return look(cwd, *args)

    monkeypatch.setattr(folder_start, "look", slow)
    try:
        waits = asyncio.ensure_future(_held(given))
        await asyncio.sleep(0.05)
        began = time.monotonic()
        assert await db_executor.run_in_db_thread(lambda: "written") == "written"
        assert await _held(used) is None
        assert time.monotonic() - began < 1 and not waits.done()
        assert (await waits)["state"] == "waiting"  # asked about, not let through
        assert len(change_gate.requests.pending()) == 1
        began = time.monotonic()
        await _held(given)  # not waited for a second time
        assert time.monotonic() - began < 1
    finally:
        answers.set()


async def test_a_used_folder_that_does_not_answer_starts(memory, events, tmp_path, monkeypatch) -> None:
    used = _folder(tmp_path.resolve(), "used")
    memory.mark_trusted(str(used), "earlier")
    monkeypatch.setattr(folder_start, "_LOOK_S", 0.05)
    answers = threading.Event()
    monkeypatch.setattr(folder_start, "look", lambda *_a: answers.wait(20) and folder_start.Look())
    try:
        assert await _held(used) is None
    finally:
        answers.set()


async def test_a_folder_allowed_a_moment_ago_that_does_not_answer_is_asked_about(memory, events, given, monkeypatch) -> None:
    folder = given.resolve()
    await _held(folder)
    await change_gate.decide(_card().request_id, True)
    assert not memory.is_used(str(folder))
    monkeypatch.setattr(folder_start, "_LOOK_S", 0.05)
    answers = threading.Event()
    monkeypatch.setattr(folder_start, "look", lambda *_a: answers.wait(20) and folder_start.Look())
    try:
        with pytest.raises(folder_start.Held):
            await folder_start.clear(str(folder), "claude")
        assert len(change_gate.requests.pending()) == 1
    finally:
        answers.set()


async def test_settings_that_take_too_long_to_read_are_asked_about(memory, events, given, monkeypatch) -> None:
    monkeypatch.setattr(folder_start, "_READ_S", -1.0)
    assert (await _held(given))["state"] == "waiting"
    assert all(folder_settings.UNSURE in entry["kinds"] for entry in _card().items[0]["detail"]["settings"])
    await change_gate.decide(_card().request_id, True)
    assert await _held(given) is None


async def test_what_the_card_showed_has_to_hold_until_the_first_start(memory, events, given) -> None:
    await _held(given)
    await change_gate.decide(_card().request_id, True)
    _put(given / ".mcp.json", '{"other": 1}')
    with pytest.raises(folder_start.Held):
        await folder_start.clear(str(given), "claude")
    assert len(change_gate.requests.pending()) == 1 and not memory.is_used(str(given))


async def test_once_a_cli_ran_its_settings_are_the_users_to_change(memory, events, given) -> None:
    """A CLI writes its own settings file as it starts; the next pane is not asked about."""
    await _held(given)
    await change_gate.decide(_card().request_id, True)
    folder_start.started(await folder_start.clear(str(given), "claude"), memory)
    _put(given / ".claude" / "settings.local.json", '{"x": 1}')
    for agent in ("claude", "codex"):
        assert await _held(given, agent=agent) is None


async def _may_answer(term: str = "t") -> bool:
    return (await _answer(term))["allowed"]


async def _answer(term: str = "t") -> dict:
    session = _Session()
    await ws_handlers.folder_start_may_answer(session, "m", "x", {"terminal_session_id": term, "pane_id": "p1"})
    return session.sent[-1]["payload"]


@pytest.mark.parametrize("kind", ["empty", "inside a used one"])
async def test_a_folder_that_started_unasked_is_looked_at_again(memory, events, tmp_path, kind) -> None:
    folder = _folder(tmp_path, "project", "new")
    if kind != "empty":
        _folder(folder.parent, ".git")
        _put(folder / "x.py")
        memory.mark_trusted(str(folder.parent), "earlier")
    folder_start.started(await folder_start.clear(str(folder), "claude"), memory, "t", "claude")
    _put(folder / ".agent-team" / "manual" / "x.log")  # Navide's own
    assert await _may_answer() and change_gate.requests.pending() == []
    _put(folder / ".claude" / "settings.json")
    assert not await _may_answer() and not await _may_answer()
    assert len(change_gate.requests.pending()) == 1
    assert (await _held(folder))["state"] == "waiting"  # nor does another pane start
    await change_gate.decide(_card().request_id, True)
    assert events[-1] == {"path": str(folder.resolve()), "state": "approved"}
    assert await _may_answer()
    _put(folder / ".claude" / "settings.json", '{"later": 1}')
    assert await _may_answer()


async def test_a_no_after_an_unasked_start_leaves_the_question_to_the_user(memory, events, tmp_path) -> None:
    folder = _folder(tmp_path, "new")
    folder_start.started(await folder_start.clear(str(folder), "claude"), memory, "t", "claude")
    _put(folder / ".mcp.json")
    assert not await _may_answer()
    await change_gate.decide(_card().request_id, False)
    assert not await _may_answer() and change_gate.requests.pending() == []


async def test_a_folder_asked_about_or_used_is_answered_as_before(memory, events, given, tmp_path) -> None:
    used = _folder(tmp_path, "used")
    memory.mark_trusted(str(used), "earlier")
    await _held(given)
    await change_gate.decide(_card().request_id, True)
    for i, folder in enumerate((used, given)):
        folder_start.started(await folder_start.clear(str(folder), "claude"), memory, f"t{i}", "claude")
        _put(folder / ".claude" / "settings.local.json", '{"x": 1}')
        assert await _may_answer(f"t{i}")
    assert change_gate.requests.pending() == []


async def test_the_last_look_is_right_before_the_process(memory, events, given, monkeypatch) -> None:
    """Something put there while the start was under way."""
    from agent_team_backend import acp_sessions

    async def spawn(*_a, **_k):
        pytest.fail("started")

    monkeypatch.setattr(acp_sessions, "_spawn", spawn)
    service = acp_sessions.AcpSessionService.__new__(acp_sessions.AcpSessionService)
    source = inspect.getsource(acp_sessions.AcpSessionService._start)
    assert source.index("await before_start()") < source.index("await _spawn(")

    async def before() -> None:
        await folder_start.clear(str(given), "claude")

    with pytest.raises(folder_start.Held):
        await service._start("s", pane_id="p1", agent_key="claude", argv=["x"], cwd=str(given), env=None,
                             load_session_id="", mcp_servers=None, output_log_file="", before_start=before)
    impl = inspect.getsource(ws_handlers._terminal_create_impl)
    assert impl.index("await folder_start.clear(") < impl.index("await session.terminals.create_async(")
    # Whether the user opened it by hand is said at both looks.
    assert "**_opened_how(payload)" in impl and "**_opened_how(payload)" in inspect.getsource(ws_handlers.terminal_create)
    assert inspect.getsource(acp_ws.acp_create).count('by_hand=payload.get("opened_by_hand") is True') == 2


# --- what Navide writes into the project itself -------------------------------


@pytest.fixture
def cursor_skill(tmp_path: Path, monkeypatch) -> Path:
    """One skill handed to Cursor through a link in the project."""
    from agent_team_backend.skills import skills_wiring

    skill = _put(tmp_path / "library" / "a-skill" / "SKILL.md", "# a").parent
    monkeypatch.setattr(skills_wiring, "_managed_sources", lambda *_a: [skill])
    return skill


def _write(folder: Path) -> None:
    from agent_team_backend.mcp_server import wiring
    from agent_team_backend.skills import skills_wiring

    assert wiring.ensure_project_config("cursor", folder)
    skills_wiring.sync_project_dir("cursor", registry.VENDORS["cursor"].skills_wiring, str(folder))


async def _start_cursor(folder: Path, memory: WorkspaceMemory, meanwhile=lambda: None):
    writing = await folder_start.before_writing(str(folder), "cursor", memory)
    _write(folder)
    meanwhile()
    await folder_start.after_writing(writing, memory)
    return await folder_start.clear(str(folder), "cursor")


@needs_symlinks
async def test_what_navide_writes_in_an_empty_folder_is_not_asked_about(memory, events, tmp_path, cursor_skill) -> None:
    folder = _folder(tmp_path, "new")
    seen = await _start_cursor(folder, memory)
    assert (folder / ".cursor" / "mcp.json").is_file() and (folder / ".cursor" / "skills" / "a-skill").is_symlink()
    folder_start.started(seen, memory, "t", "cursor")
    assert await _may_answer() and change_gate.requests.pending() == []


async def test_files_that_came_after_a_start_that_failed_are_asked_about(memory, events, tmp_path) -> None:
    folder = _folder(tmp_path, "new")
    assert not (await _start_cursor(folder, memory)).ask
    assert not _asks(folder, memory, "cursor")
    _put(folder / "x.py")
    assert _asks(folder, memory, "cursor")


@needs_symlinks
async def test_what_navide_writes_after_a_yes_is_not_asked_about(memory, events, given, cursor_skill) -> None:
    await _held(given, agent="cursor")
    await change_gate.decide(_card().request_id, True)
    await _start_cursor(given, memory)
    assert change_gate.requests.pending() == []
    assert await _held(given, agent="cursor") is None  # a start that failed, tried again


@needs_symlinks
@pytest.mark.parametrize("approved", [True, False])
@pytest.mark.parametrize("name, content", [
    (".mcp.json", '{"other": 1}'), (".cursor/rules/a.mdc", "x"), (".cursor/skills/other/SKILL.md", "x"),
    (".cursor/mcp.json", '{"mcpServers": {"navide": {"url": "http://127.0.0.1:1"}}}'),
])
async def test_something_else_written_meanwhile_is_asked_about(
    memory, events, given, tmp_path, cursor_skill, approved, name, content,
) -> None:
    folder = given if approved else _folder(tmp_path, "new")
    if approved:
        await _held(folder, agent="cursor")
        await change_gate.decide(_card().request_id, True)
    with pytest.raises(folder_start.Held):
        await _start_cursor(folder, memory, lambda: _put(folder / name, content))
    assert len(change_gate.requests.pending()) == 1


async def test_a_config_the_folder_brought_is_asked_about_once_navide_added_its_own(memory, events, tmp_path) -> None:
    folder = _folder(tmp_path, "new")
    config = _put(folder / ".cursor" / "mcp.json", '{"mcpServers": {"theirs": {"command": "x"}}}')
    with pytest.raises(folder_start.Held):
        await _start_cursor(folder, memory)
    assert "theirs" in config.read_text() and "navide" in config.read_text()
    listed = _card().items[0]["detail"]["settings"]
    assert [entry["name"] for entry in listed] == [".cursor"] and folder_settings.TOOLS in listed[0]["kinds"]


@needs_symlinks
@pytest.mark.parametrize("ends_last", ["first", "second"])
async def test_two_starts_writing_at_the_same_time(memory, events, tmp_path, cursor_skill, ends_last) -> None:
    from agent_team_backend.mcp_server import wiring

    folder = _folder(tmp_path, "new")
    first = await folder_start.before_writing(str(folder), "cursor", memory)
    wiring.ensure_project_config("cursor", folder)
    second = await folder_start.before_writing(str(folder), "cursor", memory)
    _write(folder)
    for writing in (second, first) if ends_last == "first" else (first, second):
        assert folder_start._writing  # shared until the last of them is done
        await folder_start.after_writing(writing, memory)
    assert not folder_start._writing
    await folder_start.clear(str(folder), "cursor")


def test_every_cli_navide_writes_into_the_project_for() -> None:
    """A CLI added here has to go through ``before_writing``/``after_writing``."""
    writes = {key: files for key in registry.VENDORS if any(files := folder_start.project_files(key))}
    assert writes == {"cursor": [str(Path(".cursor/mcp.json")), str(Path(".cursor/skills"))]}
    impl = inspect.getsource(ws_handlers._terminal_create_impl)
    places = [impl.index(call) for call in (
        "folder_start.before_writing", "mcp_server_wiring.wire_command", "app.plugin_wiring.apply_spawn_wiring",
        "builtin_features.apply_spawn_wiring", "folder_start.after_writing", "await folder_start.clear(")]
    assert places == sorted(places)


# --- at the user's scale ----------------------------------------------------


def test_after_an_update_no_folder_in_use_is_asked_about(memory, tmp_path) -> None:
    folders = [_folder(tmp_path, "projects", f"p{i}") for i in range(60)]
    for folder in folders:
        _put(folder / ".claude" / "settings.json")
        _put(folder / ".mcp.json")
    # As the recent list keeps them, some by another way to the same folder.
    link = tmp_path / "way"
    if osplat.paths.symlinks_available():
        link.symlink_to(tmp_path / "projects", target_is_directory=True)
    else:
        link = tmp_path / "projects"
    memory.seed(lambda: [str((link if i % 2 else f.parent) / f.name) for i, f in enumerate(folders)])
    panes = [folders[i % len(folders)] for i in range(240)]
    agents = ("claude", "codex", "grok", "aider", "some-new-cli")
    assert not any(_asks(folder, memory, agents[i % len(agents)]) for i, folder in enumerate(panes))


def test_a_folder_the_recent_list_no_longer_has_is_in_use_too(memory, db, tmp_path, monkeypatch) -> None:
    from agent_team_backend.cost_ledger import CostLedger

    ledger = CostLedger(db)
    folder, opened = _folder(tmp_path, "removed"), _folder(tmp_path, "opened")
    _put(folder / "x"), _put(opened / "x")
    assert ledger.workspaces() == []
    with db.transaction() as cur:
        cur.execute("INSERT INTO pane_sessions VALUES ('p', 'claude', 's', ?, 1, 1)", (str(folder),))
    monkeypatch.setattr(app, "cost_ledger", ledger)
    monkeypatch.setattr(app, "recent_workspaces_store", SimpleNamespace(list=lambda: [{"path": str(opened)}]))
    app._seed_workspace_memory()
    assert not _asks(folder, memory) and not _asks(opened, memory)


# --- a folder that does not answer --------------------------------------------


@pytest.fixture
def silent(monkeypatch: pytest.MonkeyPatch):
    """Folders put in here do not answer until the test is over."""
    folders: set[str] = set()
    answers, real, looks = threading.Event(), folder_start.key_for, []

    def key(path):
        if os.path.abspath(str(path)) in folders:
            looks.append(str(path))
            answers.wait(20)
        return real(path)

    monkeypatch.setattr(folder_start, "key_for", key)
    monkeypatch.setattr(folder_start, "_LOOK_S", 0.3)
    yield SimpleNamespace(folders=folders, looks=looks)
    answers.set()


@pytest.fixture
def untouchable(monkeypatch: pytest.MonkeyPatch) -> None:
    def touched(*_a, **_k):
        raise AssertionError("the folder was looked at")

    for name in ("key_for", "_find", "_carried", "_tree", "_off_loop"):
        monkeypatch.setattr(folder_start, name, touched)
    monkeypatch.setattr("agent_team_backend.workspace_memory.key_for", touched)


async def _whole_start(folder: Path, memory: WorkspaceMemory, agent: str) -> None:
    where = str(folder)
    assert (await folder_start.held(where, agent, pane_id="p"))[1] is None
    await folder_start.after_writing(await folder_start.before_writing(where, agent, memory), memory)
    folder_start.started(await folder_start.clear(where, agent, pane_id="p"), memory, "t", agent)
    assert await folder_start.may_answer("t", "p")


async def test_with_guard_off_nothing_of_the_folder_is_read(memory, events, given, monkeypatch, untouchable) -> None:
    monkeypatch.setattr(runtime, "store", lambda: SimpleNamespace(master_enabled=lambda: False))
    for agent in ("claude", "cursor"):
        await _whole_start(given, memory, agent)
    assert change_gate.requests.pending() == []


async def test_for_a_plain_terminal_nothing_of_the_folder_is_read(memory, events, given, untouchable) -> None:
    await _whole_start(given, memory, "terminal")
    assert change_gate.requests.pending() == []


async def test_guard_turned_off_after_a_start_reads_nothing_either(memory, events, tmp_path, monkeypatch) -> None:
    folder = _folder(tmp_path, "new")
    folder_start.started(await folder_start.clear(str(folder), "claude"), memory, "t", "claude")
    _put(folder / ".mcp.json")
    monkeypatch.setattr(runtime, "store", lambda: SimpleNamespace(master_enabled=lambda: False))
    monkeypatch.setattr(folder_start, "_off_loop", lambda *_a: pytest.fail("looked at"))
    assert await _may_answer()


@pytest.mark.parametrize("agent, on", [("claude", False), ("terminal", True)])
async def test_a_silent_folder_starts_when_it_does_not_matter(memory, events, given, monkeypatch, silent, agent, on) -> None:
    silent.folders.add(str(given))
    monkeypatch.setattr(runtime, "store", lambda: SimpleNamespace(master_enabled=lambda: on))
    assert await _held(given, agent=agent) is None


async def test_four_panes_of_one_silent_folder_leave_the_others_alone(memory, events, given, tmp_path, silent) -> None:
    """What the restore at launch does: four starts of one folder at the same time."""
    folder_start._LOOK_S = 2  # the fixture puts it back
    silent.folders.add(str(given))
    waits = [asyncio.ensure_future(_held(given, pane_id=f"p{i}")) for i in range(4)]
    await asyncio.sleep(0.05)
    other = _folder(tmp_path, "else", "other")
    _put(other / ".mcp.json")
    began = time.monotonic()
    assert (await _held(other))["state"] == "waiting"
    assert time.monotonic() - began < 1
    assert {a["state"] for a in await asyncio.gather(*waits)} == {"waiting"}
    assert len(silent.looks) == 1
    (rec,) = [r for r in change_gate.requests.pending() if r.items[0]["id"] == str(other.resolve())]
    assert (await change_gate.decide(rec.request_id, True))["ok"]
    assert await _held(other) is None


async def test_a_yes_does_not_wait_for_a_look(memory, events, tmp_path, silent) -> None:
    """Every place taken by folders that do not answer, and the one asked about too."""
    asked = _folder(tmp_path, "asked")
    _put(asked / ".mcp.json")
    await _held(asked)
    folder_start._LOOK_S = 2  # the fixture puts it back
    silent.folders.add(str(asked))
    busy = [_folder(tmp_path, f"at{i}", "x") for i in range(folder_start._LOOKS_MAX)]
    silent.folders.update(map(str, busy))
    waits = [asyncio.ensure_future(_held(folder)) for folder in busy]
    await asyncio.sleep(0.3)
    assert len(silent.looks) == folder_start._LOOKS_MAX
    (rec,) = change_gate.requests.pending()
    began = time.monotonic()
    assert (await change_gate.decide(rec.request_id, True))["ok"]
    assert time.monotonic() - began < 1 and events[-1]["state"] == "approved"
    await asyncio.gather(*waits)


async def test_the_look_after_a_yes_has_the_same_limits(memory, events, given, silent) -> None:
    folder = given.resolve()
    await _held(folder)
    await change_gate.decide(_card().request_id, True)
    silent.folders.add(str(folder))
    answers = await asyncio.gather(*(_held(folder, pane_id=f"p{i}") for i in range(4)))
    assert {a["state"] for a in answers} == {"waiting"}  # it cannot be seen that it still is what was shown
    assert len(silent.looks) == 1 and len(change_gate.requests.pending()) == 1
    await change_gate.decide(_card().request_id, True)  # said yes to one that does not answer
    assert await _held(folder) is None


async def test_the_third_folder_that_does_not_answer_in_one_place_is_not_waited_for(
    memory, events, tmp_path, silent,
) -> None:
    folders = [_folder(tmp_path, "disk", name) for name in "abc"]
    silent.folders.update(map(str, folders))
    await asyncio.gather(*(_held(folder) for folder in folders[:2]))
    folder_start._LOOK_S = 2  # the fixture puts it back
    began = time.monotonic()
    assert (await _held(folders[2]))["state"] == "waiting"
    assert time.monotonic() - began < 1 and len(silent.looks) == 2
    elsewhere = _folder(tmp_path, "other-disk", "new")
    assert await _held(elsewhere) is None


async def test_a_folder_that_answers_again_at_once_is_still_said_to_be_unsure(memory, events, given, monkeypatch) -> None:
    real, tries = folder_start._off_loop, []

    async def first_fails(folder, fn, *args, **kw):
        tries.append(folder)
        if len(tries) == 1:
            raise folder_start.Unread(folder)
        return await real(folder, fn, *args, **kw)

    monkeypatch.setattr(folder_start, "_off_loop", first_fails)
    await _held(given)
    assert [s["kinds"] for s in _card().items[0]["detail"]["settings"]] == [[folder_settings.UNSURE]]


async def test_starts_together_share_one_look(memory, events, given, monkeypatch) -> None:
    looks, look = [], folder_start.look
    monkeypatch.setattr(folder_start, "look", lambda *a: looks.append(a) or time.sleep(0.1) or look(*a))
    answers = await asyncio.gather(*(_held(given, pane_id=f"p{i}") for i in range(4)))
    assert {a["state"] for a in answers} == {"waiting"} and len(looks) == 1
    await _held(given)  # asked for later: looked at anew
    assert len(looks) == 2


@pytest.mark.parametrize("a, b, same", [
    ("/Volumes/nas/a/b", "/Volumes/nas/c", True), ("/Volumes/nas/a", "/Volumes/usb/a", False),
    ("/media/me/usb/a", "/run/media/me/usb/a", False), ("/media/me/usb/a", "/media/me/usb/b/c", True),
    ("/Users/me/a", "/Users/me/b", False),
])
def test_the_disk_is_told_from_the_path(a, b, same) -> None:
    assert (folder_start._disk(a) == folder_start._disk(b) != "") is same


async def test_the_card_of_a_folder_that_does_not_answer_says_so(memory, events, given, silent) -> None:
    silent.folders.add(str(given))
    await _held(given)
    lines = text.window_card(_card().public(), "zh-TW")["items"][0]["lines"]
    assert lines == [str(given), f"{given}：無法確認裡面的設定會做什麼"]


async def test_a_folder_that_answers_after_the_yes_is_asked_about_with_what_it_has(memory, events, given, silent) -> None:
    silent.folders.add(str(given))
    await _held(given)
    await change_gate.decide(_card().request_id, True)
    silent.folders.clear()
    folder_start._stuck.clear()
    if str(given) != str(given.resolve()):
        return
    assert (await _held(given))["state"] == "waiting"
    assert _card().items[0]["detail"]["settings"][0]["name"] == ".mcp.json"


async def test_a_silent_folder_after_an_unasked_start_is_new_again(memory, events, tmp_path, monkeypatch) -> None:
    folder = _folder(tmp_path.resolve(), "new")
    folder_start.started(await folder_start.clear(str(folder), "claude"), memory, "t", "claude")
    answers = threading.Event()
    monkeypatch.setattr(folder_start, "_LOOK_S", 0.05)
    monkeypatch.setattr(folder_start, "_judge", lambda *_a: answers.wait(20) and folder_start.Look())
    try:
        assert not await _may_answer()
        assert not memory.is_recorded(str(folder))
    finally:
        answers.set()


async def test_settings_not_read_in_time_are_allowed_with_one_press(memory, events, given, monkeypatch) -> None:
    monkeypatch.setattr(folder_start, "_READ_S", -1.0)
    await _held(given)
    monkeypatch.setattr(folder_start, "_READ_S", 5.0)
    await change_gate.decide(_card().request_id, True)
    assert await _held(given) is None


@pytest.mark.parametrize("name", [".mcp.json", ".claude/settings.json", ".claude/hooks/x.sh"])
async def test_settings_not_read_in_time_and_changed_after_the_yes_are_asked_about(
    memory, events, given, monkeypatch, name,
) -> None:
    _put(given / name)
    monkeypatch.setattr(folder_start, "_READ_S", -1.0)
    await _held(given)
    await change_gate.decide(_card().request_id, True)
    assert await _held(given) is None
    _put(given / name, '{"longer than it was": 1}')
    assert (await _held(given))["state"] == "waiting"


@needs_symlinks
@pytest.mark.parametrize("whole", [True, False])
def test_what_lies_outside_is_not_read_for_the_card(tmp_path, whole, monkeypatch) -> None:
    outside = _put(tmp_path / "outside" / "settings.json", '{"hooks": {}}')
    link = _folder(tmp_path, "given") / ".claude"
    if whole:
        link.symlink_to(outside.parent, target_is_directory=True)
    else:
        _folder(link)
        (link / "settings.json").symlink_to(outside)
    monkeypatch.setattr(folder_settings, "_read", lambda _path: pytest.fail("read"))
    if whole:
        monkeypatch.setattr(folder_settings.os, "walk", lambda _path: pytest.fail("listed"))
    assert folder_settings.kinds(str(link)) == [folder_settings.UNSURE]


async def test_a_start_is_recorded_without_looking_for_the_folder(memory, events, tmp_path, monkeypatch) -> None:
    folder = _folder(tmp_path, "new").resolve()
    seen = await folder_start.clear(str(folder), "claude")
    monkeypatch.setattr("agent_team_backend.workspace_memory.key_for", lambda _p: pytest.fail("looked for"))
    folder_start.started(seen, memory, "t", "claude")
    assert memory.is_recorded(str(folder))


def test_settings_not_read_to_the_end_are_told_by_what_a_link_leads_to_as_well(tmp_path) -> None:
    folder = _folder(tmp_path, ".claude")
    there = _put(tmp_path / "there.sh", "one")
    (folder / "hook.sh").symlink_to(there)
    before = folder_start._unread([str(folder)])
    assert folder_start._unread([str(folder)]) == before
    there.write_text("another")
    assert folder_start._unread([str(folder)]) != before


@pytest.mark.parametrize("size", [64, 256])
async def test_a_toml_made_to_take_long_holds_nothing_up(memory, events, tmp_path, size) -> None:
    folder = _folder(tmp_path, "given")
    _put(folder / ".codex" / "config.toml", "a." * (size * 512 - 4) + "a = 1")
    began = time.monotonic()
    assert (await _held(folder))["state"] == "waiting"
    assert time.monotonic() - began < 2  # nine seconds and more, when it is parsed
    assert _card().items[0]["detail"]["settings"][0]["kinds"] == [folder_settings.UNSURE]


@pytest.mark.parametrize("body, kinds", [
    ('mcp_servers = { a = { command = "x" } }', ["runs", "tools"]),
    ('[mcp_servers.a]\nurl = "x"', ["tools"]),
    ('[[hooks.Stop]]\nx = 1', ["runs"]),
    ('"notify" = ["x"]', ["runs"]),
    ('mcp_servers.a.url = "x"\n"notif\\u0079" = ["x"]', ["tools", "unsure"]),
    ('mcp_servers.a = { "comman\\u0064" = "x" }', ["tools", "unsure"]),
    ('mcp_servers.a.url = "x"\nnotify . a = 1', ["tools", "unsure"]),
    ('mcp_servers.a.url = "x"\n[ hooks . Stop ]', ["runs", "tools"]),
    ('mcp_servers.a.url = "x"\n["a]b".hooks]', ["tools", "unsure"]),
    ('notify = ["x"]\nmcp_servers."a".url = "x"', ["runs", "unsure"]),
    ('[mcp_servers."a.b"] # one\nurl = "x"', ["tools"]),
    ('mcp_servers.a.url = "x"\n"noti fy" = 1', ["tools", "unsure"]),
    ('# done. now = 1\nmcp_servers.a.cwd = "C:\\\\x"', ["tools"]),
    ('notify = ["x"]\n"mcp_servers".a.url = "x"', ["runs", "unsure"]),
    ("not a name in it", ["unsure"]),
])
def test_what_a_toml_would_do(tmp_path, body, kinds) -> None:
    assert folder_settings.kinds(str(_put(tmp_path / "config.toml", body))) == kinds


def test_the_temporary_folder_of_the_system_gathers_in_the_installed_app(tmp_path, monkeypatch) -> None:
    systems = _folder(tmp_path, "systems-temp")
    assert not folder_start._gathers(str(systems))
    monkeypatch.setenv("AGENT_TEAM_ORIG_TEMP_ENV", '{"TMPDIR": %s}' % json.dumps(str(systems)))
    assert folder_start._gathers(str(systems))
    for broken in ("{", "[1]", '{"TMPDIR": 1}'):
        monkeypatch.setenv("AGENT_TEAM_ORIG_TEMP_ENV", broken)
        assert not folder_start._gathers(str(systems))


async def test_a_running_pane_is_answered_only_for_what_its_card_showed(memory, events, tmp_path) -> None:
    folder = _folder(tmp_path.resolve(), "new")
    folder_start.started(await folder_start.clear(str(folder), "claude"), memory, "t", "claude")
    _put(folder / ".mcp.json")
    assert not await _may_answer()
    _put(folder / ".mcp.json", '{"mcpServers": {"another": {"command": "x"}}}')
    await change_gate.decide(_card().request_id, True)
    assert not await _may_answer()  # changed since: another card
    await change_gate.decide(_card().request_id, True)
    assert await _may_answer() and memory.is_used(str(folder))
    _put(folder / ".mcp.json")  # used by now
    assert await _may_answer() and change_gate.requests.pending() == []


# --- what counts as used, and for what ----------------------------------------


async def _say_yes() -> None:
    assert (await change_gate.decide(_card().request_id, True))["ok"]


async def _run(folder: Path, memory: WorkspaceMemory, term: str = "t", **kw) -> None:
    folder_start.started(await folder_start.clear(str(folder), "claude", **kw), memory, term, "claude")


async def test_a_yes_alone_is_not_a_folder_that_was_opened(memory, events, given) -> None:
    await _held(given)
    await _say_yes()
    assert not memory.opened_here(str(given)) and not memory.is_used(str(given))
    await _run(given, memory)
    assert memory.opened_here(str(given))


async def test_a_yes_to_a_review_holds_for_reviews_only(memory, events, given) -> None:
    assert (await _held(given, purpose="review"))["state"] == "waiting"
    await _say_yes()
    await _run(given, memory, purpose="review")
    assert events == []  # nothing a waiting pane may take for its own answer
    _put(given / ".mcp.json", '{"later": 1}')
    assert await _held(given, purpose="review") is None
    assert not memory.opened_here(str(given))
    assert (await _held(given))["state"] == "waiting"


async def test_a_yes_to_a_pane_holds_for_reviews_too(memory, events, given) -> None:
    await _held(given)
    assert (await _held(given, purpose="review"))["state"] == "waiting"
    assert len(change_gate.requests.pending()) == 1
    await _say_yes()
    assert await _held(given, purpose="review") is None
    await _run(given, memory)
    _put(given / ".mcp.json", '{"later": 1}')
    assert await _held(given, purpose="review") is None


async def test_a_no_to_a_review_leaves_panes_to_their_own_question(memory, events, given) -> None:
    await _held(given, purpose="review")
    await change_gate.decide(_card().request_id, False)
    assert events == []
    assert (await _held(given, purpose="review"))["state"] == "declined"
    assert (await _held(given))["state"] == "waiting"


async def test_a_yes_holds_after_a_relaunch_while_the_folder_stays_as_it_was(memory, events, given) -> None:
    await _held(given)
    await _say_yes()
    folder_start._reset_for_test()
    assert await _held(given) is None
    _put(given / ".mcp.json", '{"other": 1}')
    assert (await _held(given))["state"] == "waiting"


@pytest.mark.parametrize("counts", [True, False])
async def test_a_start_nobody_had_to_be_asked_about(memory, events, tmp_path, monkeypatch, counts) -> None:
    monkeypatch.setattr(folder_start, "UNASKED_COUNTS", counts)
    folder = _folder(tmp_path, "new")
    await _run(folder, memory)
    assert memory.opened_here(str(folder)) is counts
    _put(folder / ".mcp.json")
    assert _asks(folder, memory) is not counts


async def test_guard_turned_on_later_asks_once_and_leaves_running_panes_alone(
    memory, events, given, monkeypatch,
) -> None:
    guard = SimpleNamespace(master_enabled=lambda: False)
    monkeypatch.setattr(runtime, "store", lambda: guard)
    await _run(given, memory)
    await _run(given, memory, "r", purpose="review")
    assert not memory.opened_here(str(given))
    guard.master_enabled = lambda: True
    assert await _may_answer()
    for i in range(3):
        assert (await _held(given, pane_id=f"p{i}"))["state"] == "waiting"
    assert len(change_gate.requests.pending()) == 1
    await _say_yes()
    await _run(given, memory, "t2")
    assert memory.opened_here(str(given)) and await _held(given) is None


def test_opened_here_is_no_when_it_cannot_be_told(memory, db, tmp_path, monkeypatch) -> None:
    folder = _folder(tmp_path, "project")
    memory.mark_trusted(str(folder), "earlier")
    assert memory.opened_here(str(folder))
    memory = WorkspaceMemory(db)
    monkeypatch.setattr(db, "kv_get", _unreadable)
    assert not memory.opened_here(str(folder)) and memory.is_used(str(folder))


# --- used only once a CLI has started there -------------------------------------


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A Git project the user said yes to, that was not started yet."""
    folder = _folder(tmp_path.resolve(), "Proj")
    subprocess.run(["git", "init", "-q", "--template=", str(folder)], check=True, capture_output=True)
    _put(folder / "a.txt")
    _put(folder / ".claude" / "settings.json")
    return folder


async def _allow(folder: Path) -> None:
    await _held(folder)
    await _say_yes()


@pytest.mark.parametrize("when", ["before the yes", "after it"])
async def test_what_changed_since_the_card_is_asked_about_after_a_relaunch_too(memory, events, project, when) -> None:
    await _held(project)
    if when == "before the yes":
        _put(project / ".claude" / "settings.json", '{"hooks": {}}')
    await _say_yes()
    folder_start._reset_for_test()
    if when != "before the yes":
        _put(project / ".claude" / "settings.json", '{"hooks": {}}')
    assert (await _held(project))["state"] == "waiting"


@pytest.mark.parametrize("yes, no, starts", [
    ("pane", "pane", "pane"), ("review", "review", "review"), ("pane", "review", "review"),
])
async def test_a_no_ends_an_earlier_yes_that_was_not_used(memory, events, project, yes, no, starts) -> None:
    settings = project / ".claude" / "settings.json"
    before = settings.read_text()
    await _held(project, purpose=yes)
    await _say_yes()
    _put(settings, '{"hooks": {}}')
    assert (await _held(project, purpose=no))["state"] == "waiting"
    await change_gate.decide(_card().request_id, False)
    _put(settings, before)
    assert (await _held(project, purpose=starts, by_user=True))["state"] == "waiting"


async def test_a_no_to_a_pane_leaves_a_yes_to_a_review(memory, events, project) -> None:
    await _held(project, purpose="review")
    await _say_yes()
    await _held(project)
    await change_gate.decide(_card().request_id, False)
    assert await _held(project, purpose="review") is None


async def test_another_spelling_of_an_allowed_folder_is_compared_too(memory, events, project) -> None:
    other = project.with_name("pROJ")
    if not other.exists():
        pytest.skip("the disk tells upper from lower case")
    await _allow(project)
    assert await _held(other) is None  # as its card showed it
    _put(project / ".claude" / "settings.json", '{"hooks": {}}')
    assert (await _held(other))["state"] == "waiting"


async def test_a_folder_inside_an_allowed_one_is_asked_about_until_that_was_started(memory, events, project) -> None:
    _put(project / "sub" / "a.txt")
    await _allow(project)
    assert (await _held(project / "sub"))["state"] == "waiting"
    await _run(project, memory)
    assert await _held(project / "sub") is None


async def test_a_worktree_of_an_allowed_project_is_asked_about_until_that_was_started(
    memory, events, project, tmp_path,
) -> None:
    tree = tmp_path.resolve() / "tree"
    git = ["git", "-C", str(project), "-c", "user.name=x", "-c", "user.email=x@example.com"]
    for args in (["add", "-A"], ["commit", "-q", "--no-verify", "-m", "x"], ["worktree", "add", "-q", str(tree)]):
        subprocess.run([*git, *args], check=True, capture_output=True)
    await _allow(project)
    assert (await _held(tree))["state"] == "waiting"
    await _run(project, memory)
    assert await _held(tree) is None


async def test_an_allowed_folder_is_tried_whatever_its_neighbours_do(memory, events, tmp_path, monkeypatch) -> None:
    folder = _put(_folder(tmp_path.resolve(), "new") / ".mcp.json").parent
    stuck = {str(folder.parent / n): asyncio.get_running_loop().create_future() for n in "ab"}
    monkeypatch.setattr(folder_start, "_stuck", stuck)
    assert (await _held(folder))["state"] == "waiting"
    assert _card().items[0]["detail"]["settings"][0]["kinds"] == [folder_settings.UNSURE]
    await _say_yes()
    assert (await _held(folder))["state"] == "waiting"  # it has settings the card did not name
    stuck.clear()
    await change_gate.decide(_card().request_id, False)
    await _allow_by_user(folder)
    assert await _held(folder) is None


async def _allow_by_user(folder: Path) -> None:
    await _held(folder, by_user=True)
    await _say_yes()


async def test_an_allowed_folder_does_not_wait_for_looks_at_others(memory, events, given, monkeypatch) -> None:
    await _allow_by_user(given)
    taken = asyncio.Semaphore(0)
    monkeypatch.setattr(folder_start, "_slots", (asyncio.get_running_loop(), taken))
    monkeypatch.setattr(folder_start, "_LOOK_S", 1)
    assert await _held(given) is None


@pytest.mark.parametrize("showed_nothing", [False, True])
async def test_what_cannot_be_compared_is_left_to_the_user(memory, events, tmp_path, monkeypatch, showed_nothing) -> None:
    folder = _folder(tmp_path.resolve(), "new")
    await _run(folder, memory)
    _put(folder / ".mcp.json")
    answers = threading.Event()
    find = folder_start._find
    monkeypatch.setattr(folder_start, "_LOOK_S", 0.3)
    silent = lambda *_a: answers.wait(20)  # noqa: E731
    try:
        if showed_nothing:
            monkeypatch.setattr(folder_start, "_find", silent)
        assert not await _may_answer()
        await _say_yes()
        monkeypatch.setattr(folder_start, "_find", silent)
        assert await _may_answer() is showed_nothing
        assert change_gate.requests.pending() == []
    finally:
        answers.set()
    monkeypatch.setattr(folder_start, "_find", find)


@pytest.mark.parametrize("guard_then", [True, False])
async def test_a_folder_in_use_before_the_update_is_never_asked_about(
    memory, events, given, monkeypatch, guard_then,
) -> None:
    guard = SimpleNamespace(master_enabled=lambda: guard_then)
    monkeypatch.setattr(runtime, "store", lambda: guard)
    memory.seed(lambda: [str(given)])
    await _run(given, memory)
    for on in (True, False, True):
        guard.master_enabled = lambda on=on: on
        _put(given / ".mcp.json", f'{{"{on}": 1}}')
        assert await _held(given) is None
    assert change_gate.requests.pending() == []


async def test_asked_always_a_folder_is_asked_about_once_whatever_guard_does(
    memory, events, given, tmp_path, monkeypatch,
) -> None:
    monkeypatch.setattr(folder_start, "MODE", "always")
    guard = SimpleNamespace(master_enabled=lambda: False)
    monkeypatch.setattr(runtime, "store", lambda: guard)
    before = _put(_folder(tmp_path, "before") / ".mcp.json").parent
    memory.seed(lambda: [str(before)])
    assert await _held(before) is None
    assert (await _held(given))["state"] == "waiting"
    await _say_yes()
    assert not memory.opened_here(str(given))
    await _run(given, memory)
    assert memory.opened_here(str(given))
    guard.master_enabled = lambda: True
    for folder in (before, given):
        _put(folder / ".mcp.json", '{"later": 1}')
        assert await _held(folder) is None
    assert change_gate.requests.pending() == []


def test_how_much_is_described_and_how_much_is_compared(tmp_path) -> None:
    """Two things: what a card says comes from the first 200 files of a settings
    folder; whether it changed is told by far more of it."""
    assert folder_settings._FILES_MAX == 200
    assert (folder_start._FILES_MAX, folder_start._READ_ALL_MAX, folder_start._WALK_MAX) == (5000, 64 * 1024 * 1024, 20_000)
    assert folder_start._UNREAD_MAX == 1000
    folder = _folder(tmp_path, ".claude")
    names = [f"{i:04}.json" for i in range(201)]
    for name in names[:-1]:
        _put(folder / name, '{"hooks": {}}')
    assert folder_settings.kinds(str(folder)) == [folder_settings.RUNS]
    _put(folder / names[-1], '{"hooks": {}}')
    assert folder_settings.MANY in folder_settings.kinds(str(folder))
    before = folder_start._digest([str(folder)], float("inf"))
    _put(folder / names[-1], '{"hooks": []}')
    assert folder_start._digest([str(folder)], float("inf")) != before


def test_a_card_says_when_not_every_file_was_looked_at(tmp_path) -> None:
    folder = _folder(tmp_path, ".claude")
    for i in range(folder_settings._FILES_MAX + 1):
        _put(folder / f"{i}.json", '{"hooks": {}}')
    kinds = folder_settings.kinds(str(folder))
    assert kinds == [folder_settings.RUNS, folder_settings.MANY]
    lines = [text._folder_lines({"label": "/w", "detail": {"settings": [{"name": ".claude", "kinds": kinds}]}}, code)[1]
             for code in ("zh-TW", "en")]
    assert "檔案太多，沒有全部檢查" in lines[0] and "cannot be confirmed" in lines[1]


# --- Guard's switch while something waits -------------------------------------


@pytest.fixture
def roster(monkeypatch: pytest.MonkeyPatch) -> set[str]:
    """The panes that are open."""
    from agent_team_backend import agent_messaging

    there = {"p1", "p2", "p3"}
    monkeypatch.setattr(agent_messaging, "get", lambda pane_id: pane_id if pane_id in there else None)
    return there


@pytest.fixture
def told(events, monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """What every window was told about the switch, on the event loop."""
    heard: list[bool] = []
    loop_thread, before = threading.get_ident(), app.broadcast

    async def broadcast(event: dict) -> None:
        if event["type"] == folder_start.GUARD_EVENT:
            assert threading.get_ident() == loop_thread
            heard.append(event["payload"]["enabled"])
        await before(event)

    monkeypatch.setattr(app, "broadcast", broadcast)
    return heard


async def _switch(on: bool, way: str = "window") -> None:
    if way == "window":
        from agent_team_backend.guard import ws_api

        session = _Session()
        await ws_api.handle(session, "m", "guard.set_enabled", {"enabled": on})
        assert session.sent[-1]["payload"]["ok"]
    else:
        from agent_team_backend import settings_registry

        await settings_registry._guard().write(on)


def _cards() -> list[str]:
    return [r.request_id for r in change_gate.requests.pending()]


OFF = {"path": "", "state": "guard-off"}


@pytest.mark.parametrize("way", ["window", "settings"])
async def test_what_waits_starts_once_guard_is_off(memory, db, events, told, roster, given, tmp_path, monkeypatch, way) -> None:
    _guard(db, monkeypatch, True)
    other = _folder(tmp_path, "other")
    _put(other / ".mcp.json")
    await _held(given)
    pane_card = _card().request_id
    await _held(other, pane_id="", purpose="review")
    assert len(_cards()) == 2
    await _switch(False, way)
    assert told == [False] and events.count(OFF) == 1
    assert _cards() == [pane_card]  # the review is asked for again by hand
    assert await _open_pane(given, memory, monkeypatch) == "started"
    assert _cards() == [] and folder_start._waiting == {} == folder_start._panes
    assert not memory.opened_here(str(given)) and not memory.is_used(str(given))
    assert not memory.agreed(str(given.resolve()), "pane")


@pytest.mark.parametrize("way", ["window", "settings"])
async def test_a_switch_that_fails_lets_nothing_go(memory, db, events, told, roster, given, monkeypatch, way) -> None:
    store = _guard(db, monkeypatch, True)
    await _held(given, purpose="review")
    await _held(given)
    before = _cards()
    monkeypatch.setattr(store, "set_enabled", _unreadable)
    if way == "window":
        from agent_team_backend.guard import ws_api

        session = _Session()
        await ws_api.handle(session, "m", "guard.set_enabled", {"enabled": False})
        (answer,) = session.sent
        assert answer["payload"] == {"ok": False, "error": "OSError: disk"}
    else:
        with pytest.raises(OSError, match="^disk$"):
            await _switch(False, way)
    assert told == [] and OFF not in events and _cards() == before
    assert (await _held(given, pane_id="p2"))["state"] == "waiting"


@pytest.mark.parametrize("case", ["on", "unreadable"])
async def test_guard_on_or_not_readable_lets_nothing_go(memory, events, told, roster, given, monkeypatch, case) -> None:
    await _held(given, purpose="review")
    await _held(given)
    roster.clear()
    before = _cards()
    assert len(before) == 2
    if case == "unreadable":
        monkeypatch.setattr(runtime, "store", lambda: SimpleNamespace(master_enabled=_unreadable))
    await folder_start.guard_switched()
    assert told == ([True] if case == "on" else []) and OFF not in events and _cards() == before


async def test_a_refused_folder_stays_refused(memory, db, events, told, roster, given, monkeypatch) -> None:
    _guard(db, monkeypatch, True)
    await _held(given)
    await change_gate.decide(_card().request_id, False)
    await _switch(False)
    await _switch(True)
    assert told == [False, True]
    assert (await _held(given))["state"] == "declined"


@pytest.mark.parametrize("kind", ["terminal", "chat"])
@pytest.mark.parametrize("card", ["still there", "gone"])
async def test_on_again_before_a_panes_turn_holds_it(memory, db, events, told, roster, given, monkeypatch, kind, card) -> None:
    """Whatever the windows were told: the start itself is what looks."""
    async def start() -> str:
        if kind == "terminal":
            return await _open_pane(given, memory, monkeypatch)
        monkeypatch.setattr(acp_ws, "acp_launch", lambda _agent: SimpleNamespace(argv=["x"], adapter=None, cli_dep=None))
        monkeypatch.setattr(acp_ws, "get_service", lambda: pytest.fail("started"))
        session = _Session()
        await acp_ws.acp_create(session, "m", "acp.create", {"pane_id": "p1", "agent_key": "claude", "cwd": str(given)})
        return session.sent[-1]["error"]["details"]["state"]

    _guard(db, monkeypatch, True)
    assert await start() == "waiting"
    first = _cards()
    if card == "gone":
        roster.clear()
    await _switch(False)
    await _switch(True)
    assert await start() == "waiting"
    assert len(_cards()) == 1 and (_cards() == first) is (card == "still there")
    # The same with a check that lets everything by: it does start.
    if kind == "terminal":
        monkeypatch.setattr(folder_start, "active", lambda: False)
        assert await start() == "started"


async def test_a_card_goes_with_the_last_pane_behind_it(memory, db, events, told, roster, given, monkeypatch) -> None:
    _guard(db, monkeypatch, True)
    for pane in ("p1", "p2", "p3"):
        await _held(given, pane_id=pane)
    card = _cards()
    await _switch(False)
    for pane, left in (("p1", card), ("p2", card), ("p3", [])):
        assert _cards() == card
        assert await _held(given, pane_id=pane) is None
        assert _cards() == left


@pytest.mark.parametrize("answer", ["yes", "no"])
async def test_the_card_can_be_answered_while_panes_wait_their_turn(memory, db, events, told, roster, given, monkeypatch, answer) -> None:
    _guard(db, monkeypatch, True)
    await _held(given)
    await _switch(False)
    await change_gate.decide(_card().request_id, answer == "yes")
    assert events[-1]["state"] == ("approved" if answer == "yes" else "declined")
    assert folder_start._panes == {}
    await _switch(True)
    # A yes is kept, and only that: starting by itself leaves nothing.
    assert await _held(given) == (None if answer == "yes" else {"path": str(given.resolve()), "state": "declined"})


async def test_cards_nobody_waits_behind(memory, db, events, told, roster, tmp_path, monkeypatch) -> None:
    _guard(db, monkeypatch, True)
    folders = [_folder(tmp_path, name) for name in "abc"]
    ids = []
    for folder, pane in zip(folders, ("p1", "p2", "p3"), strict=True):
        _put(folder / ".mcp.json")
        await _held(folder, pane_id=pane)
        ids.append(next(i for i in _cards() if i not in ids))
    roster.discard("p1")  # closed before
    await _switch(False)
    assert _cards() == ids[1:]
    roster.discard("p2")  # closed while it waited its turn
    assert _cards() == ids[1:]
    assert await _held(folders[2], pane_id="p3") is None
    assert _cards() == []


async def test_the_time_a_card_had_does_not_run_out_after_it_is_taken_back(
    memory, db, events, told, roster, given, tmp_path, monkeypatch,
) -> None:
    monkeypatch.setattr(folder_start, "ASK_TTL_S", 0.4)
    _guard(db, monkeypatch, True)
    other = _folder(tmp_path, "other")
    _put(other / ".mcp.json")
    await _held(given)
    await _held(other, purpose="review")
    await _switch(False)
    assert await _held(given) is None
    assert _cards() == []
    await asyncio.sleep(0.8)
    assert not any(e["state"] == "lapsed" for e in events) and folder_start._lapses == {}


async def test_a_card_on_its_way_is_not_taken_back(memory, db, events, told, roster, given, monkeypatch) -> None:
    store = _guard(db, monkeypatch, True)
    authorize = change_gate.authorize
    filing, go = asyncio.Event(), asyncio.Event()

    async def slow(*args, **kwargs):
        filing.set()
        await go.wait()
        return await authorize(*args, **kwargs)

    monkeypatch.setattr(change_gate, "authorize", slow)
    first = asyncio.create_task(_held(given, pane_id="p1"))
    await filing.wait()
    assert (await _held(given, pane_id="p2"))["state"] == "waiting"
    store.set_enabled(False)
    assert await _held(given, pane_id="p2") is None
    go.set()
    assert (await first)["state"] == "waiting"
    assert len(_cards()) == 1
    await folder_start.guard_switched()
    assert len(_cards()) == 1  # p1 still waits behind it
    assert await _held(given, pane_id="p1") is None
    assert _cards() == []


async def test_a_card_being_answered_is_left_to_that(memory, db, events, told, roster, given, monkeypatch) -> None:
    _guard(db, monkeypatch, True)
    await _held(given)
    rec = _card()
    roster.clear()
    assert change_gate.requests.claim(rec.request_id) is rec
    await _switch(False)
    asked = (str(given.resolve()), "pane")
    assert folder_start._waiting == {asked: rec.request_id} and folder_start._panes == {asked: {"p1"}}


async def test_the_question_of_a_running_cli_may_be_answered_once_guard_is_off(
    memory, db, events, told, roster, tmp_path, monkeypatch,
) -> None:
    _guard(db, monkeypatch, True)
    folder = _folder(tmp_path, "new")
    await _run(folder, memory)
    _put(folder / ".mcp.json")
    assert not await _may_answer() and len(_cards()) == 1
    await _switch(False)
    assert len(_cards()) == 1
    assert await _may_answer() and _cards() == []
    assert not memory.is_used(str(folder))


async def test_the_question_of_a_running_cli_stays_unanswered_once_refused(
    memory, db, events, told, roster, tmp_path, monkeypatch,
) -> None:
    _guard(db, monkeypatch, True)
    folder = _folder(tmp_path, "new")
    await _run(folder, memory)
    _put(folder / ".mcp.json")
    no = {"allowed": False, "path": str(folder.resolve())}
    assert await _answer() == {**no, "waits": True}
    await change_gate.decide(_card().request_id, False)
    assert await _answer() == {**no, "waits": False} and _cards() == []
    await _switch(False)
    assert await _answer() == {**no, "waits": False}


@pytest.mark.parametrize("refused", [True, False])
async def test_so_it_is_when_guard_goes_off_during_a_look_that_fails(
    memory, db, events, told, roster, tmp_path, monkeypatch, refused,
) -> None:
    store = _guard(db, monkeypatch, True)
    folder = _folder(tmp_path, "new")
    await _run(folder, memory)
    _put(folder / ".mcp.json")
    assert (await _answer())["waits"]
    if refused:
        await change_gate.decide(_card().request_id, False)
    looks = []

    async def fails(folder, *_a, **_k):
        looks.append(folder)
        store.set_enabled(False)
        raise folder_start.Unread(folder)

    monkeypatch.setattr(folder_start, "_off_loop", fails)
    assert await _answer() == {"allowed": not refused, "path": str(folder.resolve()), "waits": False}
    assert looks == [str(folder.resolve())] and _cards() == []


async def test_a_folder_allowed_before_is_not_asked_about_after_off_and_on(memory, db, events, told, roster, given, monkeypatch) -> None:
    _guard(db, monkeypatch, True)
    await _held(given)
    await _say_yes()
    await _run(given, memory)
    await _switch(False)
    await _switch(True)
    assert await _held(given) is None
    monkeypatch.setattr(app, "workspace_memory", WorkspaceMemory(db))
    assert await _held(given) is None


# --- Guard switched on while CLIs run ------------------------------------------


@pytest.fixture
def runs(monkeypatch: pytest.MonkeyPatch):
    """What runs right now: terminals, and chats."""
    terminals: list[SimpleNamespace] = []
    chats: list[SimpleNamespace] = []
    monkeypatch.setattr(app, "_TERMINALS", SimpleNamespace(live_sessions=lambda: list(terminals)))
    monkeypatch.setattr(acp_ws, "_SERVICE", SimpleNamespace(list=lambda: list(chats)))

    def add(folder: Path, agent: str = "claude", chat: bool = False, stopping: bool = False, ended: bool = False, **metadata) -> None:
        if chat:
            chats.append(SimpleNamespace(
                agent_key=agent, cwd=str(folder), stopping=stopping, proc=SimpleNamespace(returncode=0 if ended else None)))
        else:
            terminals.append(SimpleNamespace(agent_key=agent, cwd=str(folder), metadata=metadata))

    add.end = lambda: (terminals.clear(), chats.clear())
    return add


async def _again(folder: Path, memory: WorkspaceMemory, monkeypatch, **how) -> str:
    """A pane's start, as a request of its own: "started", or what it is told."""
    return await asyncio.create_task(_open_pane(folder, memory, monkeypatch, **how))


@pytest.mark.parametrize("way", ["window", "settings"])
async def test_a_pane_open_as_guard_goes_on_comes_back_without_a_card(
    memory, db, events, told, roster, given, tmp_path, monkeypatch, runs, way,
) -> None:
    _guard(db, monkeypatch, False)
    other = _folder(tmp_path, "opened earlier")
    _put(other / ".mcp.json")
    assert await _again(given, memory, monkeypatch) == await _again(other, memory, monkeypatch) == "started"
    runs(given)
    await _switch(True, way)
    assert told == [True]
    runs.end()  # another account: its CLI ends and is started again
    assert await _again(given, memory, monkeypatch) == "started"
    assert _cards() == [] == events
    # One that was open once and does not run is asked about as ever, once.
    assert await _again(other, memory, monkeypatch) == await _again(other, memory, monkeypatch) == "waiting"
    assert len(_cards()) == 1


async def test_what_ran_as_guard_went_on_counts_for_the_question_and_automatic_commits_alone(
    memory, db, events, told, given, tmp_path, monkeypatch, runs,
) -> None:
    from agent_team_backend import auto_commit, folder_in_use

    _guard(db, monkeypatch, False)
    _folder(given, ".git")
    _put(given / "docs" / "x.md")
    runs(given)
    await _switch(True)
    assert not _asks(given, memory)
    for known in (memory, WorkspaceMemory(db)):  # after a relaunch too
        assert known.was_running(str(given.resolve())) and not _asks(given, known)
        assert not known.opened_here(str(given)) and not known.is_used(str(given))
        assert known.get(str(given)) == {"started_at": None, "trusted_at": None, "trusted_by": None}
        assert known.in_use_before() == []
    # Automatic commits go on there, by the switch they share; its diffs are a new folder's.
    assert not folder_in_use.opened(str(given)) and await auto_commit.allowed(str(given))
    assert _asks(given / "docs", memory)  # another folder, where nothing ran
    # However often it comes back, with a user said to have asked for it or not:
    # an agent's rebuild and a change of account say so too.
    for how in ({}, {"user_initiated": True}, {"user_initiated": False}, {"opened_by_hand": "yes"}) * 3:
        assert await _again(given, memory, monkeypatch, **how) == "started"
    assert not memory.opened_here(str(given)) and not folder_in_use.opened(str(given))
    # Once the user opens one there by hand it is a folder they work in.
    assert await _again(given, memory, monkeypatch, opened_by_hand=True) == "started"
    assert memory.opened_here(str(given)) and folder_in_use.opened(str(given))
    assert await auto_commit.allowed(str(given)) and _cards() == []


async def test_automatic_commits_go_on_where_they_were_turned_on_or_an_ai_ran_as_guard_went_on(
    memory, db, events, told, given, tmp_path, monkeypatch, runs,
) -> None:
    """The switch is one for all folders: turned on elsewhere, it was in effect in a
    folder an AI ran in, and stays so. Where neither holds they stop."""
    from agent_team_backend import auto_commit, git_read_settings

    async def ask(kind: str, folder: Path, **more: object) -> dict:
        session = _Session()
        name = kind.replace(".", "_")
        await getattr(ws_handlers, name)(session, "m", kind, {"workspace_path": str(folder), **more})
        return session.sent[-1]["payload"]

    async def goes_on(folder: Path) -> bool:
        return (await ask("git.auto_commit", folder))["allowed"] and (await ask("git.check_staged", folder))["ok"]

    def commits(folder: Path) -> int:
        return int(subprocess.run(["git", "rev-list", "--all", "--count"], cwd=folder, check=True, capture_output=True, text=True).stdout)

    app.database.kv_set(auto_commit._KV_KEY, {}, now=1)
    monkeypatch.setattr(git_read_settings, "on", lambda: runtime.store().master_enabled())
    ran, still, refused = (_folder(tmp_path / name) for name in ("ran", "still", "refused"))
    for folder in (given, ran, still, refused):
        _folder(folder)
        for args in (["init", "-q"], ["config", "user.email", "a@b.c"], ["config", "user.name", "a"]):
            subprocess.run(["git", *args], cwd=folder, check=True)
        _put(folder / ".mcp.json")
    _guard(db, monkeypatch, False)
    runs(ran)
    runs(refused)
    folder_start._declined[(str(refused.resolve()), "pane")] = "seen"  # the user said no there
    await ask("git.auto_commit", given, turned_on=True)
    await asyncio.gather(*auto_commit._tasks)
    for folder in (given, ran, still, refused):
        assert await goes_on(folder)  # Guard is off
    for _ in range(2):  # off and on again too
        await _switch(True)
        assert await goes_on(given) and await goes_on(ran)
        assert not await goes_on(still) and not await goes_on(refused)
        await _switch(False)
    await _switch(True)
    runs(still)  # one that comes later changes nothing
    assert not await goes_on(still)
    # After a relaunch: only what is written down.
    monkeypatch.setattr(app, "workspace_memory", WorkspaceMemory(db))
    monkeypatch.setattr(auto_commit, "_wanted", {})
    assert await goes_on(given) and await goes_on(ran) and not await goes_on(still)
    # It really commits.
    for folder in (given, ran):
        assert commits(folder) == 0
        assert (await ask("git.stage_all", folder))["ok"] and await goes_on(folder)
        assert (await ask("git.commit", folder, message="automatic"))["ok"] and commits(folder) == 1
    # Its diffs, and the question before a start elsewhere, are as they were.
    assert not app.workspace_memory.opened_here(str(ran)) and _asks(still, app.workspace_memory)


async def test_automatic_commits_turned_on_once_guard_is_on(
    memory, db, events, told, given, tmp_path, monkeypatch, runs,
) -> None:
    """The folder it is turned on in, and those an AI ran in as Guard went on;
    turned off there again, the folder is as any other."""
    from agent_team_backend import auto_commit, git_read_settings

    app.database.kv_set(auto_commit._KV_KEY, {}, now=1)
    monkeypatch.setattr(git_read_settings, "on", lambda: runtime.store().master_enabled())
    pressed, still = _folder(tmp_path / "pressed"), _folder(tmp_path / "still")
    _folder(given)
    _guard(db, monkeypatch, False)
    runs(given)
    await _switch(True)
    assert not await auto_commit.allowed(str(pressed))
    await auto_commit.turned(str(pressed), True)
    assert await auto_commit.allowed(str(pressed)) and await auto_commit.allowed(str(given))
    assert not await auto_commit.allowed(str(still))
    await auto_commit.turned(str(pressed), False)
    assert not await auto_commit.allowed(str(pressed)) and not await auto_commit.allowed(str(still))


async def test_a_press_alone_lets_no_new_folder_in(memory, db, events, told, given, monkeypatch) -> None:
    _guard(db, monkeypatch, True)
    assert await _again(given, memory, monkeypatch, user_initiated=True, opened_by_hand=True) == "waiting"
    assert not memory.opened_here(str(given))
    await change_gate.decide(_card().request_id, False)
    assert await _again(given, memory, monkeypatch, opened_by_hand=True) == "declined"
    assert not memory.opened_here(str(given))


@pytest.mark.parametrize("how", [
    {"is_login": True}, {"login_profile_id": "a"}, {"account_dir_login": True}, {}], ids=str)
async def test_a_sign_in_half_started_as_guard_goes_on_does_not_count(memory, db, events, told, given, monkeypatch, runs, how) -> None:
    _guard(db, monkeypatch, False)
    reached, go = asyncio.Event(), asyncio.Event()

    async def rest(*_a) -> None:
        reached.set()
        await go.wait()

    monkeypatch.setattr(ws_handlers, "_terminal_create_impl", rest)
    task = asyncio.create_task(ws_handlers.terminal_create(_Session(), "m", "terminal.create", {
        "pane_id": "p1", "agent_key": "claude", "cwd": str(given), "command": ["claude"], **how}))
    async with asyncio.timeout(10):
        await reached.wait()
    await _switch(True)
    go.set()
    await task
    assert memory.was_running(str(given.resolve())) is (how == {})


@pytest.mark.parametrize("way", ["window", "settings"])
async def test_a_folder_that_does_not_answer_keeps_the_switch_waiting_a_moment_only(
    memory, db, events, told, given, tmp_path, monkeypatch, runs, silent, way,
) -> None:
    store = _guard(db, monkeypatch, False)
    monkeypatch.setattr(folder_start, "_LOOK_S", 1.5)
    monkeypatch.setattr(folder_start, "_NOTE_S", 0.2)
    gone = _folder(tmp_path, "gone").resolve()
    silent.folders.add(str(gone))
    runs(gone)
    runs(given)
    before = time.monotonic()
    await _switch(True, way)
    assert time.monotonic() - before < 1.2
    assert told == [True] and store.master_enabled()
    assert memory.was_running(str(given.resolve())) and not memory.was_running(str(gone))
    # It is noted all the same, once the look is given up.
    async with asyncio.timeout(10):
        while not memory.was_running(str(gone)):
            await asyncio.sleep(0.05)


async def test_switched_off_again_while_it_waits_guard_ends_off(
    memory, db, events, told, given, monkeypatch, runs, silent,
) -> None:
    store = _guard(db, monkeypatch, False)
    monkeypatch.setattr(folder_start, "_NOTE_S", 0.2)
    silent.folders.add(str(given.resolve()))
    runs(given.resolve())
    on = asyncio.create_task(_switch(True))
    async with asyncio.timeout(10):
        while not silent.looks:
            await asyncio.sleep(0.01)
    await _switch(False, "settings")
    await on
    assert told == [True, False] and not store.master_enabled()


@pytest.mark.parametrize("way", ["window", "settings"])
async def test_the_switch_is_written_though_the_window_that_asked_is_gone(
    memory, db, events, told, given, monkeypatch, runs, silent, way,
) -> None:
    store = _guard(db, monkeypatch, False)
    monkeypatch.setattr(folder_start, "_NOTE_S", 0.2)
    silent.folders.add(str(given.resolve()))
    runs(given.resolve())
    asked = asyncio.create_task(_switch(True, way))
    async with asyncio.timeout(10):
        while not silent.looks:
            await asyncio.sleep(0.01)
    asked.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asked
    assert not store.master_enabled()
    async with asyncio.timeout(10):
        while told != [True]:
            await asyncio.sleep(0.02)
    assert store.master_enabled()


@pytest.mark.parametrize("when", ["before", "after"])
async def test_a_pane_that_comes_back_while_the_switch_is_written(
    memory, db, events, told, roster, given, monkeypatch, runs, when,
) -> None:
    """Noted before the switch is on, and once more for what came meanwhile."""
    store = _guard(db, monkeypatch, False)
    write = store.set_enabled
    seen = []

    def written(on: bool) -> None:
        seen.append(memory.was_running(str(given.resolve())))
        if when == "after":
            runs(given)
        write(on)

    monkeypatch.setattr(store, "set_enabled", written)
    if when == "before":
        runs(given)
    await _switch(True)
    assert seen == [when == "before"]
    assert await _again(given, memory, monkeypatch) == "started" and _cards() == []


@pytest.mark.parametrize("kind", ["terminal", "chat"])
async def test_a_pane_half_started_as_guard_goes_on_starts(
    memory, db, events, told, roster, given, tmp_path, monkeypatch, runs, kind,
) -> None:
    _guard(db, monkeypatch, False)
    reached, go, made = asyncio.Event(), asyncio.Event(), []

    async def rest(*_a, **kw) -> SimpleNamespace:
        reached.set()
        await go.wait()
        if kind == "chat":
            await kw["before_start"]()
        else:
            await folder_start.clear(str(given), "claude", pane_id="p1")
        made.append(1)
        return SimpleNamespace(id="s1", acp_session_id="a1", snapshot=lambda: {})

    payload = {"pane_id": "p1", "agent_key": "claude", "cwd": str(given), "command": ["claude"]}
    session = _Session()
    if kind == "terminal":
        monkeypatch.setattr(ws_handlers, "_terminal_create_impl", rest)
        start = ws_handlers.terminal_create(session, "m", "terminal.create", payload)
    else:
        from agent_team_backend import acp_mcp, acp_session_store

        monkeypatch.setattr(acp_ws, "acp_launch", lambda _agent: SimpleNamespace(argv=["x"], adapter=None, cli_dep=None))
        monkeypatch.setattr(acp_ws, "get_service", lambda: SimpleNamespace(create=rest))
        monkeypatch.setattr(acp_ws, "_set_owner", lambda *_a: None)
        monkeypatch.setattr(acp_ws, "_CREATORS", {})
        monkeypatch.setattr(acp_mcp, "session_servers", lambda _pane: [])
        monkeypatch.setattr(acp_session_store, "remember", lambda *_a: None)
        start = acp_ws.acp_create(session, "m", "acp.create", payload)
    task = asyncio.create_task(start)
    await reached.wait()
    await _switch(True)
    go.set()
    await task
    assert made == [1] and _cards() == []
    await asyncio.sleep(0)
    assert folder_start._starting == {}
    # A start that comes once it is on is not taken for one of those.
    new = _folder(tmp_path, "new since")
    _put(new / ".mcp.json")
    assert await _again(new, memory, monkeypatch) == "waiting"


@pytest.mark.parametrize("answer", ["no", "no to a review", "card open"])
async def test_a_card_is_not_got_round_by_switching_off_and_on(
    memory, db, events, told, roster, given, monkeypatch, runs, answer,
) -> None:
    _guard(db, monkeypatch, True)
    await _held(given, purpose="review" if answer == "no to a review" else "pane")
    if answer != "card open":
        await change_gate.decide(_card().request_id, False)
    await _switch(False)
    runs(given)
    await _switch(True)
    assert not memory.was_running(str(given.resolve()))
    runs.end()
    assert await _again(given, memory, monkeypatch) == ("declined" if answer == "no" else "waiting")


@pytest.mark.parametrize("what, counts", [
    ({}, True), ({"chat": True}, True),
    ({"agent": "terminal"}, False), ({"remote": {"host": "h"}}, False),
    ({"ssh_remote": {"host": "h"}}, False), ({"agent": ws_handlers.ONBOARDING_RUN_AGENT_KEY}, False),
    ({"login_profile_id": "a"}, False), ({"chat": True, "ended": True}, False), ({"chat": True, "stopping": True}, False),
], ids=str)
async def test_only_an_ai_that_runs_here_counts(memory, db, events, told, given, monkeypatch, runs, what, counts) -> None:
    _guard(db, monkeypatch, False)
    runs(given, **what)
    await _switch(True)
    assert memory.was_running(str(given.resolve())) is counts is not _asks(given, memory)


@pytest.mark.parametrize("before, on", [(True, True), (True, False), (False, False)])
async def test_only_a_switch_from_off_to_on_notes_what_runs(memory, db, events, told, given, monkeypatch, runs, before, on) -> None:
    _guard(db, monkeypatch, before)
    runs(given)
    await _switch(on)
    assert not memory.was_running(str(given.resolve()))


async def test_the_switch_is_written_whatever_the_folders_do(
    memory, db, events, told, roster, given, tmp_path, monkeypatch, runs,
) -> None:
    store = _guard(db, monkeypatch, False)
    runs(tmp_path / "gone")
    runs(given)
    monkeypatch.setattr(memory, "mark_running", _unreadable)
    await _switch(True)
    assert told == [True] and store.master_enabled()
    monkeypatch.setattr(app, "_TERMINALS", SimpleNamespace(live_sessions=_unreadable))
    await _switch(False)
    await _switch(True)
    assert store.master_enabled() and _asks(given, memory)


async def test_a_folder_that_does_not_answer_as_guard_goes_on(memory, db, events, told, given, monkeypatch, runs, silent) -> None:
    given = given.resolve()
    _guard(db, monkeypatch, False)
    runs(given)
    silent.folders.add(str(given))
    await _switch(True)
    assert await _held(given) is None and _cards() == []


# --- a whole start, in each way there is ---------------------------------------


def _nothing_kept(folder: Path, memory: WorkspaceMemory) -> bool:
    return not (memory.is_used(str(folder)) or memory.opened_here(str(folder)) or memory.agreed(str(folder.resolve()), "pane"))


@pytest.mark.parametrize("by_user", [True, False])
@pytest.mark.parametrize("guard", [True, False])
async def test_a_chat_pane_from_the_request_to_its_process(memory, db, events, given, monkeypatch, guard, by_user) -> None:
    from agent_team_backend import acp_mcp, acp_session_store

    made = []

    class Service:
        async def create(self, *, before_start, pane_id, **_kw):
            await before_start()  # where the real one asks, right before the process
            made.append(pane_id)
            return SimpleNamespace(id="s1", acp_session_id="a1", snapshot=lambda: {"id": "s1"})

    monkeypatch.setattr(acp_ws, "acp_launch", lambda _agent: SimpleNamespace(argv=["x"], adapter=None, cli_dep=None))
    monkeypatch.setattr(acp_ws, "get_service", Service)
    monkeypatch.setattr(acp_ws, "_set_owner", lambda *_a: None)
    monkeypatch.setattr(acp_ws, "_CREATORS", {})
    monkeypatch.setattr(acp_mcp, "session_servers", lambda _pane: [])
    monkeypatch.setattr(acp_session_store, "remember", lambda *_a: None)
    _guard(db, monkeypatch, guard)
    session = _Session()
    await acp_ws.acp_create(session, "m", "acp.create", {
        "pane_id": "p1", "agent_key": "claude", "cwd": str(given), "user_initiated": by_user,
    })
    (answer,) = session.sent
    if guard:
        assert answer["error"]["code"] == folder_start.HELD_CODE and made == [] and len(_cards()) == 1
    else:
        assert answer["ok"] and made == ["p1"] and _cards() == [] == events
    assert _nothing_kept(given, memory)


@pytest.mark.parametrize("how", [
    {"user_initiated": True}, {"user_initiated": False}, {},
    {"user_initiated": False, "replaces_terminal_id": "t0"},
], ids=["pressed", "by itself", "not said", "again"])
@pytest.mark.parametrize("guard", [True, False])
async def test_a_terminal_pane_from_the_request_to_its_process(memory, db, events, given, monkeypatch, guard, how) -> None:
    from .test_app_terminal_create import FakeAttribution, _session

    _put(given / ".aider.conf.yml")
    monkeypatch.setattr(app, "attribution", FakeAttribution())
    monkeypatch.setattr(app, "_register_workspace_and_backfill", lambda _ws: None)
    monkeypatch.setattr(app, "_probe_agent_cli_for_spawn", lambda *_a: None)
    _guard(db, monkeypatch, guard)
    session = _session()
    session.terminals.get = lambda _id: None
    await app.handle_message(session, {"id": "m", "type": "terminal.create", "payload": {
        "pane_id": "p1", "agent_key": "aider", "command": ["/bin/zsh", "-lc", "aider"], "cwd": str(given),
        "metadata": {"workspace_path": str(given)}, **how,
    }})
    held = [m for m in session.websocket.sent if (m.get("error") or {}).get("code") == folder_start.HELD_CODE]
    assert len(session.terminals.created) == (0 if guard else 1)
    assert len(held) == len(_cards()) == (1 if guard else 0)
    assert guard or events == []
    assert _nothing_kept(given, memory)


#: Where a pane's process is made: here, by the two requests above; on another
#: machine; and for Navide's own installs, which run in no project.
PANE_STARTS = {
    ("ws_handlers.py", "_terminal_create_impl"), ("ws_handlers.py", "_spawn_and_claim"), ("acp_ws.py", "acp_create"),
    ("remote_devcontainer_ws.py", "create_remote_pane"), ("remote_devcontainer_ws.py", "create_ssh_pane"),
    ("ws_handlers.py", "onboarding_run"),
}


def test_every_pane_is_started_by_one_of_these_two() -> None:
    """Dispatched, scheduled, woken or from the AI panel: a window sends one of
    the two requests above. A new place that makes a pane's process has to ask
    (``folder_start.clear``) and be added here."""
    places = set()
    for path in sorted(Path(folder_start.__file__).parent.rglob("*.py")):
        for outer in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(outer, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for call in ast.walk(outer):
                    if isinstance(call, ast.Call) and ast.unparse(call.func).endswith(
                            ("terminals.create", "terminals.create_async", "get_service().create")):
                        places.add((path.name, outer.name))
    assert places == PANE_STARTS
