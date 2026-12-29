"""WorkspaceMemory: what this machine remembers about each folder."""

from __future__ import annotations

import ast
import inspect
import os
import sqlite3
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from agent_team_backend import app, workspace_memory
from agent_team_backend.db import Database, WorkspaceDatabases
from agent_team_backend.recent_workspaces import _KV_KEY as RECENT_KV_KEY, RecentWorkspacesStore
from agent_team_backend.workspace_memory import WorkspaceMemory, key_for

NOTHING = {"started_at": None, "trusted_at": None, "trusted_by": None}


@pytest.fixture
def db(tmp_path: Path) -> Database:
    return Database(tmp_path / "store" / "navide.db")


@pytest.fixture
def memory(db: Database) -> WorkspaceMemory:
    return WorkspaceMemory(db)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    now = [1_000]
    monkeypatch.setattr(workspace_memory.time, "time", lambda: now[0])
    return now


def _folder(tmp_path: Path, name: str) -> str:
    path = tmp_path / name
    path.mkdir(parents=True)
    return str(path)


def test_an_unknown_folder_has_no_facts(memory: WorkspaceMemory, tmp_path: Path) -> None:
    assert memory.get(_folder(tmp_path, "a")) == NOTHING


def test_started_and_trusted_are_separate_facts(memory: WorkspaceMemory, tmp_path: Path, clock: list[int]) -> None:
    a, b = _folder(tmp_path, "a"), _folder(tmp_path, "b")
    memory.mark_started(a)
    memory.mark_trusted(b, "user")
    assert memory.get(a) == {**NOTHING, "started_at": 1_000}
    assert memory.get(b) == {**NOTHING, "trusted_at": 1_000, "trusted_by": "user"}


def test_the_first_time_is_kept(memory: WorkspaceMemory, tmp_path: Path, clock: list[int]) -> None:
    a = _folder(tmp_path, "a")
    memory.mark_started(a)
    memory.mark_trusted(a, "navide")
    clock[0] = 2_000
    memory.mark_started(a)
    memory.mark_trusted(a, "navide")
    assert memory.get(a) == {"started_at": 1_000, "trusted_at": 1_000, "trusted_by": "navide"}


@pytest.mark.parametrize("before", ["navide", "earlier"])
def test_the_users_own_answer_replaces_how_it_was_trusted_and_stays(
    memory: WorkspaceMemory, tmp_path: Path, before: workspace_memory.TrustedBy
) -> None:
    a = _folder(tmp_path, "a")
    memory.mark_trusted(a, before)
    memory.mark_trusted(a, "user")
    memory.mark_trusted(a, "navide")
    assert memory.get(a)["trusted_by"] == "user"


def test_an_unknown_way_of_trusting_is_an_error(memory: WorkspaceMemory, tmp_path: Path) -> None:
    a = _folder(tmp_path, "a")
    with pytest.raises(ValueError):
        memory.mark_trusted(a, "agent")  # type: ignore[arg-type]
    assert memory.get(a) == NOTHING


def test_only_the_exact_folder_counts(memory: WorkspaceMemory, tmp_path: Path) -> None:
    inside = _folder(tmp_path, "a/b/c")
    memory.mark_trusted(str(tmp_path / "a" / "b"), "user")
    assert memory.get(str(tmp_path / "a")) == NOTHING
    assert memory.get(inside) == NOTHING


def test_a_symlink_and_its_target_are_one_folder(memory: WorkspaceMemory, tmp_path: Path) -> None:
    a, b = _folder(tmp_path, "a"), _folder(tmp_path, "b")
    link = tmp_path / "link"
    try:
        link.symlink_to(a, target_is_directory=True)
    except OSError:
        pytest.skip("this account may not create symlinks")
    memory.mark_trusted(str(link), "user")
    assert memory.get(a)["trusted_by"] == "user"
    # The link now leads somewhere else: that folder was never trusted.
    link.unlink()
    link.symlink_to(b, target_is_directory=True)
    assert memory.get(str(link)) == NOTHING


def test_spellings_of_one_path_are_one_folder(memory: WorkspaceMemory, tmp_path: Path) -> None:
    a = _folder(tmp_path, "a")
    memory.mark_started(a + os.sep)
    assert memory.get(os.path.join(a, "..", "a"))["started_at"] is not None


@pytest.mark.parametrize("path", ["", "relative/folder", "user@host:/srv/app"])
def test_what_is_not_a_local_absolute_path_is_never_recorded(
    memory: WorkspaceMemory, db: Database, path: str
) -> None:
    assert key_for(path) == ""
    memory.mark_started(path)
    memory.mark_trusted(path, "user")
    assert memory.get(path) == NOTHING
    assert db.kv_get(workspace_memory._KV_KEY) is None


def test_seed_records_the_folders_in_use_once(memory: WorkspaceMemory, tmp_path: Path, clock: list[int]) -> None:
    a, b = _folder(tmp_path, "a"), _folder(tmp_path, "b")
    gone = str(tmp_path / "not-mounted")
    assert memory.seed(lambda: [a, gone, ""]) is True
    assert memory.get(a) == {"started_at": 1_000, "trusted_at": 1_000, "trusted_by": "earlier"}
    assert memory.get(gone)["trusted_by"] == "earlier"

    def unread() -> list[str]:
        raise AssertionError("the list is not read again")

    assert memory.seed(unread) is False
    assert memory.get(b) == NOTHING


def test_seed_with_nothing_in_use_still_counts_as_done(memory: WorkspaceMemory, tmp_path: Path) -> None:
    a = _folder(tmp_path, "a")
    assert memory.seed(lambda: []) is True
    assert memory.seed(lambda: [a]) is False
    assert memory.get(a) == NOTHING


def test_a_list_that_cannot_be_read_leaves_seeding_for_the_next_start(
    memory: WorkspaceMemory, tmp_path: Path
) -> None:
    def broken() -> list[str]:
        raise OSError("unreadable")

    with pytest.raises(OSError):
        memory.seed(broken)
    assert memory.seed(lambda: [_folder(tmp_path, "a")]) is True


@pytest.mark.parametrize("raw", ["{not json", "[]", '"x"', '{"version":1}', '{"version":1,"folders":[]}'])
def test_a_damaged_record_knows_nothing_and_is_not_seeded_again(
    memory: WorkspaceMemory, db: Database, tmp_path: Path, raw: str
) -> None:
    a = _folder(tmp_path, "a")
    memory.seed(lambda: [a])
    with db.transaction() as cur:
        cur.execute("UPDATE kv SET value = ? WHERE key = ?", (raw, workspace_memory._KV_KEY))
    memory = WorkspaceMemory(db)
    assert memory.get(a) == NOTHING
    assert memory.seed(lambda: [a]) is False
    assert memory.get(a) == NOTHING
    memory.mark_trusted(a, "user")
    assert memory.get(a)["trusted_by"] == "user"


@pytest.mark.parametrize(
    "entry",
    [{"trusted_at": 1}, {"trusted_by": "user"}, {"trusted_at": "1", "trusted_by": "user"},
     {"trusted_at": True, "trusted_by": "user"}, {"trusted_at": 1, "trusted_by": "agent"},
     {"trusted_at": 1, "trusted_by": ["user"]}, "text"],
)
def test_a_damaged_entry_is_not_trusted_until_it_is_trusted_again(
    memory: WorkspaceMemory, db: Database, tmp_path: Path, entry: object
) -> None:
    a = _folder(tmp_path, "a")
    db.kv_set(workspace_memory._KV_KEY, {"version": 1, "folders": {key_for(a): entry}}, now=1)
    assert memory.get(a) == NOTHING
    memory.mark_trusted(a, "navide")
    assert memory.get(a)["trusted_by"] == "navide"


def test_the_record_survives_a_restart(tmp_path: Path) -> None:
    a = _folder(tmp_path, "a")
    first = Database(tmp_path / "navide.db")
    WorkspaceMemory(first).mark_trusted(a, "user")
    first.close()
    assert WorkspaceMemory(Database(tmp_path / "navide.db")).get(a)["trusted_by"] == "user"


def test_marks_made_at_the_same_time_are_all_kept(memory: WorkspaceMemory, tmp_path: Path) -> None:
    folders = [_folder(tmp_path, f"f{i}") for i in range(20)]
    threads = [threading.Thread(target=memory.mark_started, args=(f,)) for f in folders]
    threads += [threading.Thread(target=memory.mark_trusted, args=(f, "user")) for f in folders]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert all(None not in memory.get(f).values() for f in folders)


def test_the_app_seeds_from_the_recent_list(monkeypatch: pytest.MonkeyPatch, memory: WorkspaceMemory,
                                            tmp_path: Path) -> None:
    a = _folder(tmp_path, "a")

    class Recent:
        def list(self) -> list[dict[str, str]]:
            return [{"path": a}]

    monkeypatch.setattr(app, "workspace_memory", memory)
    monkeypatch.setattr(app, "recent_workspaces_store", Recent())
    app._seed_workspace_memory()
    assert memory.get(a)["trusted_by"] == "earlier"


def test_a_lowered_limit_on_the_recent_list_records_no_fewer_folders(
    monkeypatch: pytest.MonkeyPatch, memory: WorkspaceMemory, db: Database, tmp_path: Path
) -> None:
    """The stored list is recorded whole; the limit trims it only when a folder
    is opened, which is after startup."""
    recent = RecentWorkspacesStore(path=tmp_path / "recent-workspaces.json", db=db)
    folders = [_folder(tmp_path, f"f{i}") for i in range(5)]
    for folder in folders:
        recent.touch(folder)
    doc = db.kv_get(RECENT_KV_KEY)
    db.kv_set(RECENT_KV_KEY, {**doc, "limit": 2}, now=1)
    monkeypatch.setattr(app, "workspace_memory", memory)
    monkeypatch.setattr(app, "recent_workspaces_store", recent)
    app._seed_workspace_memory()
    recent.touch(_folder(tmp_path, "new"))
    assert len(recent.list()) == 2
    assert [memory.get(f)["trusted_by"] for f in folders] == ["earlier"] * 5


def test_the_app_seeds_before_startup_goes_on() -> None:
    """Awaited, off the loop, inside the startup handler: a client connects only
    once that handler has returned."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(app._start_log_watcher)))
    awaited = [ast.unparse(node.value) for node in sorted(
        (n for n in ast.walk(tree) if isinstance(n, ast.Await)), key=lambda n: n.lineno)]
    assert "asyncio.to_thread(_seed_workspace_memory)" in awaited
    # What a start asks about is known before any project is opened.
    assert awaited[:2] == ["asyncio.to_thread(_seed_workspace_memory)", "asyncio.to_thread(folder_start.active)"]


def test_the_record_is_read_at_launch(memory: WorkspaceMemory, db: Database, tmp_path: Path,
                                      monkeypatch: pytest.MonkeyPatch) -> None:
    a = _folder(tmp_path, "a")
    memory.seed(lambda: [a])
    launched = WorkspaceMemory(db, lambda: True)
    launched.seed(lambda: [])
    monkeypatch.setattr(db, "kv_get", _busy)
    assert launched.is_used(a) and not launched.is_used(str(tmp_path))


def _busy(*_a: object, **_k: object) -> None:
    raise OSError("database is locked")


@pytest.mark.parametrize("next_write", ["change", "retry", "quit"])
def test_a_no_that_could_not_be_stored_is_stored_as_soon_as_it_can_be(
    db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog, next_write: str
) -> None:
    monkeypatch.setattr(workspace_memory, "_RETRY_S", (0.05, 0.1) if next_write == "retry" else (60.0, 60.0))
    memory = WorkspaceMemory(db)
    a, b = _folder(tmp_path, "a"), _folder(tmp_path, "b")
    memory.agree(a, "pane", "x")
    with monkeypatch.context() as busy:
        busy.setattr(db, "kv_set", _busy)
        memory.disagree(a, "pane")
        assert memory.agreed(a, "pane") == "" and "could not be stored" in caplog.text
        assert WorkspaceMemory(db).agreed(a, "pane") == "x"
    if next_write == "change":
        memory.mark_trusted(b, "user")
    elif next_write == "quit":
        memory.flush()
    until = time.monotonic() + 5
    while memory._pending and time.monotonic() < until:
        time.sleep(0.02)
    assert WorkspaceMemory(db).agreed(a, "pane") == ""
    memory.flush()


@pytest.mark.parametrize("answers, last", [(("no", "yes"), "new"), (("yes", "no"), "")])
def test_the_last_of_several_answers_is_what_gets_stored(
    memory: WorkspaceMemory, db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answers, last: str
) -> None:
    a = _folder(tmp_path, "a")
    memory.agree(a, "pane", "x")
    with monkeypatch.context() as busy:
        busy.setattr(db, "kv_set", _busy)
        for answer in answers * 50:
            memory.agree(a, "pane", "new") if answer == "yes" else memory.disagree(a, "pane")
        assert len(memory._pending) == 2  # the last of each, however many there were
    memory.flush()
    assert WorkspaceMemory(db).agreed(a, "pane") == last


def test_what_another_navide_wrote_stays(db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    a, b, c, d = (_folder(tmp_path, n) for n in "abcd")
    here, there = WorkspaceMemory(db), WorkspaceMemory(Database(db.path))
    here.agree(a, "pane", "x")
    here.mark_started(d)
    assert there.agreed(a, "pane") == "x"
    there.disagree(a, "pane")
    there.mark_started(b)
    there.forget(d)
    with monkeypatch.context() as busy:  # also what is stored only later
        busy.setattr(db, "kv_set", _busy)
        here.mark_started(c)
    here.flush()
    for found in (here, WorkspaceMemory(db)):
        assert found.agreed(a, "pane") == "" and not found.is_used(d)
        assert found.is_used(b) and found.is_used(c)
    there._db.close()


@pytest.mark.parametrize("in_record", [True, False])
def test_a_no_ends_a_yes_another_navide_wrote(db: Database, tmp_path: Path, in_record: bool) -> None:
    a, b = _folder(tmp_path, "a"), _folder(tmp_path, "b")
    here, there = WorkspaceMemory(db), WorkspaceMemory(Database(db.path))
    here.mark_started(b)
    if in_record:
        here.agree(a, "pane", "x")
        here.disagree(a, "pane")
    there.agree(a, "pane", "x")
    there.mark_started(b)
    assert here.agreed(a, "pane") == ""  # not seen here
    here.disagree(a, "pane")
    assert WorkspaceMemory(db).agreed(a, "pane") == ""
    there.mark_started(a)
    here.forget(a)
    assert not WorkspaceMemory(db).is_used(a)
    there._db.close()


def test_a_no_that_changes_nothing_is_not_stored(
    memory: WorkspaceMemory, db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a = _folder(tmp_path, "a")
    memory.agree(a, "pane", "x")
    memory.disagree(a, "pane")
    with monkeypatch.context() as watched:
        watched.setattr(db, "kv_set", lambda *_a, **_k: pytest.fail("stored again"))
        memory.disagree(a, "pane")
        memory.forget(_folder(tmp_path, "b"))
    assert memory._pending == [] and memory._retry is None
    # Nor does it make a damaged record a sound one.
    db.kv_set(workspace_memory._KV_KEY, [], now=1)
    launched = WorkspaceMemory(db)
    launched.disagree(a, "pane")
    assert launched.is_used(a) and db.kv_get(workspace_memory._KV_KEY) == []


def test_the_last_try_before_quitting_does_not_keep_navide_from_it(
    memory: WorkspaceMemory, db: Database, tmp_path: Path
) -> None:
    a = _folder(tmp_path, "a")
    memory.agree(a, "pane", "x")
    other = sqlite3.connect(db.path, isolation_level=None)
    other.execute("BEGIN EXCLUSIVE")
    try:
        started = time.monotonic()
        memory.disagree(a, "pane")
        memory.flush()
        assert time.monotonic() - started < 3 and memory._retry is None
    finally:
        other.execute("ROLLBACK")
        other.close()
    assert db._conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    memory.flush()
    assert WorkspaceMemory(db).agreed(a, "pane") == ""


def test_storing_is_tried_again_ever_more_rarely_and_one_try_at_a_time(
    memory: WorkspaceMemory, db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    waits: list[float] = []

    class Timer:
        def __init__(self, after: float, again) -> None:
            waits.append(after)

        def start(self) -> None: ...
        def cancel(self) -> None: ...

    monkeypatch.setattr(workspace_memory.threading, "Timer", Timer)
    store = db.kv_set
    monkeypatch.setattr(db, "kv_set", _busy)
    for i in range(5):
        memory.mark_started(_folder(tmp_path, f"f{i}"))
    assert waits == [5.0]
    for _ in range(9):
        memory._again()
    assert waits == [5.0, 10.0, 20.0, 40.0, 80.0, 160.0, 300.0, 300.0, 300.0, 300.0]
    # Stored: nothing is waited for any more, and the next failure starts anew.
    monkeypatch.setattr(db, "kv_set", store)
    memory._again()
    assert memory._retry is None and len(waits) == 10
    monkeypatch.setattr(db, "kv_set", _busy)
    memory.mark_started(_folder(tmp_path, "later"))
    assert waits[10:] == [5.0]


def test_answers_before_the_record_was_read_count_and_join_it(
    memory: WorkspaceMemory, db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b, used = _folder(tmp_path, "a"), _folder(tmp_path, "b"), _folder(tmp_path, "used")
    memory.seed(lambda: [used])
    memory.agree(a, "pane", "x")
    launched = WorkspaceMemory(db, lambda: True)
    with monkeypatch.context() as busy:
        busy.setattr(db, "kv_get", _busy)
        launched.disagree(a, "pane")
        launched.agree(b, "pane", "y")
        assert launched.agreed(b, "pane") == "y" and not launched.is_used(b)
        assert launched.mark_started(b) and launched.is_used(b) and launched.is_recorded(b)
        assert not launched.is_used(used)
    # Readable again, those not stored yet.
    monkeypatch.setattr(workspace_memory, "_FAILED_S", 0)
    assert launched.is_used(used) and launched.is_used(b) and launched.agreed(a, "pane") == ""
    launched.flush()
    for found in (launched, WorkspaceMemory(db)):
        assert found.agreed(a, "pane") == "" and found.is_used(b) and found.is_used(used)


@pytest.mark.parametrize("next_write", ["no", "retry", "quit"])
def test_the_folders_in_use_that_could_not_be_stored_are_stored_later(
    memory: WorkspaceMemory, db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, next_write: str
) -> None:
    old, new = _folder(tmp_path, "old"), _folder(tmp_path, "new")
    listed = [old]
    monkeypatch.setattr(workspace_memory, "_RETRY_S", (0.05, 0.05) if next_write == "retry" else (60, 60))
    monkeypatch.setattr(memory, "_retry_in", workspace_memory._RETRY_S[0])
    with monkeypatch.context() as busy:
        busy.setattr(db, "kv_set", _busy)
        memory.seed(lambda: listed)
        busy.setattr(db, "kv_get", _busy)  # nor can it be read
        assert memory.is_used(old) and not memory.is_used(new)  # at once
        listed.append(new)  # opened after the launch
        memory.agree(new, "pane", "x")
        if next_write != "no":
            memory.disagree(new, "pane")
    assert db.kv_updated_at(workspace_memory._KV_KEY) is None or next_write == "retry"
    if next_write == "no":
        memory.disagree(new, "pane")
    elif next_write == "quit":
        memory.flush()
    until = time.monotonic() + 10
    while memory._retry is not None and time.monotonic() < until:
        time.sleep(0.01)
    launched = WorkspaceMemory(db)
    assert not launched.seed(lambda: listed)
    for found in (memory, launched):
        assert found.is_used(old) and not found.is_used(new) and found.agreed(new, "pane") == ""


def test_a_record_begun_by_another_navide_is_not_added_to(
    memory: WorkspaceMemory, db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b = _folder(tmp_path, "a"), _folder(tmp_path, "b")
    with monkeypatch.context() as busy:
        busy.setattr(db, "kv_set", _busy)
        memory.seed(lambda: [a])
    there = WorkspaceMemory(Database(db.path))
    there.seed(lambda: [b])
    memory.flush()
    for found in (memory, WorkspaceMemory(db)):
        assert found.is_used(b) and not found.is_used(a)
    there._db.close()


def test_a_no_in_a_new_folder_adds_no_entry(
    memory: WorkspaceMemory, db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, used = _folder(tmp_path, "a"), _folder(tmp_path, "used")
    memory.disagree(a, "pane")
    # The record is there from then on, so that the folder is not seeded later.
    assert db.kv_get(workspace_memory._KV_KEY)["folders"] == {}
    assert not WorkspaceMemory(db).seed(lambda: [a])
    memory.mark_started(used)
    launched = WorkspaceMemory(db)
    with monkeypatch.context() as busy:
        busy.setattr(db, "kv_get", _busy)
        launched.disagree(a, "pane")
        assert not launched.is_used(a)  # but it counts while the record is not read
    launched.flush()
    memory.disagree(a, "review")
    assert list(db.kv_get(workspace_memory._KV_KEY)["folders"]) == [used]


def test_once_stored_with_another_change_the_next_failure_waits_anew(
    memory: WorkspaceMemory, db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    waits: list[float] = []
    cancelled: list[float] = []

    class Timer:
        def __init__(self, after: float, again) -> None:
            self.after = after
            waits.append(after)

        def start(self) -> None: ...

        def cancel(self) -> None:
            cancelled.append(self.after)

    monkeypatch.setattr(workspace_memory.threading, "Timer", Timer)
    with monkeypatch.context() as busy:
        busy.setattr(db, "kv_set", _busy)
        memory.mark_started(_folder(tmp_path, "a"))
        memory._again()
    assert waits == [5.0, 10.0]
    memory.mark_started(_folder(tmp_path, "b"))
    assert cancelled == [10.0]
    monkeypatch.setattr(db, "kv_set", _busy)
    memory.mark_started(_folder(tmp_path, "c"))
    assert waits == [5.0, 10.0, 5.0]


def test_what_was_said_before_the_record_was_read_ends_with_it(
    memory: WorkspaceMemory, db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a = _folder(tmp_path, "a")
    with monkeypatch.context() as busy:
        busy.setattr(db, "kv_get", _busy)
        memory.mark_started(a)
        assert memory.is_recorded(a)
    memory.flush()
    memory.forget(a)
    assert not memory.is_recorded(a) and not memory.is_used(a)


def test_the_app_stores_what_is_left_between_closing_the_projects_and_its_own() -> None:
    lines = [line.split("#")[0].strip() for line in inspect.getsource(app).splitlines()]
    closed, stored = lines.index("workspace_databases.close_all()"), lines.index("workspace_memory.flush()")
    assert closed < stored < lines.index("database.close()")


def test_a_project_opened_is_known(tmp_path: Path) -> None:
    databases = WorkspaceDatabases()
    assert databases.peek(_folder(tmp_path, "a")) is None and not databases.any_opened
    try:
        databases.get(str(tmp_path / "a"))
        assert databases.any_opened
    finally:
        databases.close_all()


def test_the_app_tells_the_record_when_a_project_was_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    for opened in (False, True):
        monkeypatch.setattr(app.workspace_databases, "any_opened", opened)
        assert app.workspace_memory._project_opened() is opened


@pytest.mark.skipif(sys.platform != "win32", reason="Windows folds case in a path")
def test_case_is_one_folder_on_windows(memory: WorkspaceMemory, tmp_path: Path) -> None:
    a = _folder(tmp_path, "CaseFolder")
    memory.mark_started(a.lower())
    assert memory.get(a)["started_at"] is not None
