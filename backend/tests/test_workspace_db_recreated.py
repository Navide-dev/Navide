"""A workspace whose .agent-team folder is deleted and recreated keeps writing.

The shared WorkspaceDatabases registry used to hand out the cached
connection to the deleted navide.db forever: every write then failed with
"attempt to write a readonly database" (swallowed by the stores) until the
backend restarted.
"""

from __future__ import annotations

import logging
import sqlite3
import sys

import pytest

from agent_team_backend.db import WorkspaceDatabases
from agent_team_backend.history_store import HistoryStore
from agent_team_backend.preview_log import PreviewLog
from agent_team_backend.projects import PROJECT_DIR_NAME

# Windows refuses to move or delete a folder while navide.db inside it is
# open, so a connection left on a removed folder cannot arise there.
_moves_open_db = pytest.mark.skipif(
    sys.platform == "win32",
    reason="Windows cannot move a folder while a database in it is open",
)


def _recreate_data_dir(ws) -> None:
    """Move the workspace's .agent-team folder away, then recreate it empty.

    Moving it (rather than deleting) unlinks navide.db from its path the same
    way a deleted worktree does, and shows the old file is left untouched.
    """
    data_dir = ws / PROJECT_DIR_NAME
    data_dir.rename(ws / "moved-away")
    data_dir.mkdir()


@_moves_open_db
def test_history_store_writes_after_data_dir_recreated(tmp_path):
    databases = WorkspaceDatabases()
    store = HistoryStore(databases)
    store.record(str(tmp_path), run_dir="runs/r1", type="log", summary="before")

    _recreate_data_dir(tmp_path)
    store.record(str(tmp_path), run_dir="runs/r1", type="log", summary="after")

    cold = HistoryStore(WorkspaceDatabases())
    assert [e["summary"] for e in cold.tail(str(tmp_path), "runs/r1")] == ["after"]
    # The moved-away database is untouched: nothing was deleted.
    old = sqlite3.connect(tmp_path / "moved-away" / "navide.db")
    rows = old.execute("SELECT run_dir FROM history_events").fetchall()
    assert [r[0] for r in rows] == ["runs/r1"]
    old.close()


@_moves_open_db
def test_preview_log_writes_after_data_dir_recreated(tmp_path):
    databases = WorkspaceDatabases()
    log = PreviewLog(databases)
    log.append(str(tmp_path), change="modified", rel_path="a.ts", source="user")

    _recreate_data_dir(tmp_path)
    assert log.append(str(tmp_path), change="modified", rel_path="b.ts", source="user")

    rows = PreviewLog(WorkspaceDatabases()).tail(str(tmp_path))
    assert [r["rel_path"] for r in rows] == ["b.ts"]


@_moves_open_db
def test_peek_does_not_plant_a_db_after_data_dir_deleted(tmp_path):
    databases = WorkspaceDatabases()
    databases.get(str(tmp_path))

    _recreate_data_dir(tmp_path)

    assert databases.peek(str(tmp_path)) is None
    assert not (tmp_path / PROJECT_DIR_NAME / "navide.db").exists()


def test_unchanged_file_keeps_the_same_connection(tmp_path):
    databases = WorkspaceDatabases()
    db = databases.get(str(tmp_path))
    conn = db._conn
    assert databases.get(str(tmp_path)) is db
    assert databases.peek(str(tmp_path)) is db
    assert db._conn is conn


@_moves_open_db
def test_removed_workspace_is_never_recreated(tmp_path, caplog):
    ws = tmp_path / "wt"
    ws.mkdir()
    databases = WorkspaceDatabases()
    store = HistoryStore(databases)
    store.record(str(ws), type="log", summary="before")

    ws.rename(tmp_path / "wt-moved-away")  # like `git worktree remove`
    with caplog.at_level(logging.WARNING, logger="agent_team_backend.db"):
        assert databases.get(str(ws)) is None
        store.record(str(ws), type="log", summary="after")
        assert databases.peek(str(ws)) is None

    assert not ws.exists()
    gone = [r for r in caplog.records if "gone from disk" in r.getMessage()]
    assert len(gone) == 1


@_moves_open_db
def test_workspace_removed_mid_get_is_never_recreated(tmp_path, monkeypatch):
    """The folder vanishing between get()'s isdir check and the reopen."""
    ws = tmp_path / "wt"
    ws.mkdir()
    databases = WorkspaceDatabases()
    db = databases.get(str(ws))
    conn = db._conn

    ws.rename(tmp_path / "wt-moved-away")
    monkeypatch.setattr(WorkspaceDatabases, "_canonical", staticmethod(lambda p: p))

    assert databases.get(str(ws)) is None
    assert not ws.exists()
    assert db._conn is conn
