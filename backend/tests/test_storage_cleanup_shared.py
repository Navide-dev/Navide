"""Storage cleanup for projects that write logs into one folder, or that an
older Navide wrote to again: a log one of them still names is kept."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import app, osplat, storage_service
from agent_team_backend.spawn_history import manual_log_file_name

OURS, THEIRS, NOBODYS = "aaaaaaaa-1", "bbbbbbbb-1", "cccccccc-1"
DAY = time.strftime("%Y%m%d", time.gmtime())

needs_symlinks = pytest.mark.skipif(not osplat.paths.symlinks_available(),
                                    reason="this process cannot create symbolic links")


@pytest.fixture(autouse=True)
def roots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Nothing outside tmp_path is scanned."""
    for name in ("app_data_root", "profiles_root", "codex_panes_root", "shim_panes_root"):
        root = tmp_path / name
        root.mkdir()
        monkeypatch.setattr(storage_service, name, lambda root=root: root)
    monkeypatch.setattr(storage_service, "updater_cache_paths", list)
    yield
    app.workspace_databases.close_all()


def _project(tmp_path: Path, name: str, *panes: str) -> Path:
    ws = tmp_path / name
    ws.mkdir()
    app.project_store.load_or_create(str(ws))
    app.spawn_history_store.merge(str(ws), [_entry(ws, pane) for pane in panes])
    return ws


def _entry(ws: Path, pane: str) -> dict[str, Any]:
    return {"paneId": pane, "agentKey": "claude", "workspacePath": str(ws)}


def _age(path: Path) -> Path:
    """Past the time a file just written to is taken to be in use."""
    os.utime(path, (time.time() - 3600,) * 2)
    return path


def _log(ws: Path, pane: str) -> Path:
    path = ws / ".agent-team" / "manual" / DAY / manual_log_file_name("claude", pane)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("output", encoding="utf-8")
    return _age(path)


def _run(ws: Path) -> Path:
    """A pipeline run under way in ``ws``."""
    project = app.project_store.start_pipeline(str(ws), task_description=ws.name, total_stages=1, stage_blueprint=[
        {"stage_id": "s", "title": "S", "slots": [{"label": "a", "agent": "claude", "role": ""}]}])
    return Path(app.project_store.append_event(str(ws), {"event": "x"}, project.log_file_name))


def _clean(*folders: Path) -> None:
    storage_service.cleanup(["manualLogsOrphan", "manualLogsStale", "pipelineLogs"], [str(f) for f in folders], 1)


def _link(at: Path, to: Path) -> None:
    to.mkdir(parents=True, exist_ok=True)
    at.parent.mkdir(parents=True, exist_ok=True)
    at.symlink_to(to, target_is_directory=True)


@needs_symlinks
@pytest.mark.parametrize("newest_first", [False, True])
@pytest.mark.parametrize("linked", ["manual", f"manual/{DAY}"])
def test_logs_written_into_another_projects_folder_are_kept(tmp_path: Path, linked: str, newest_first: bool) -> None:
    owner, other = _project(tmp_path, "owner", OURS), _project(tmp_path, "other", THEIRS)
    _link(other / ".agent-team" / linked, owner / ".agent-team" / linked)
    logs = [_log(owner, OURS), _log(other, THEIRS)]
    _clean(*([other, owner] if newest_first else [owner, other]))
    assert all(log.exists() for log in logs)


@needs_symlinks
def test_a_folder_inside_another_projects_log_folder_is_shared_too(tmp_path: Path) -> None:
    owner, other = _project(tmp_path, "owner", OURS), _project(tmp_path, "other", THEIRS)
    day = owner / ".agent-team" / "manual" / DAY
    _link(other / ".agent-team" / "manual", day)
    log = _age(_log(other, THEIRS).rename(day / manual_log_file_name("claude", THEIRS)))
    _clean(owner, other)
    assert log.exists()


@needs_symlinks
def test_a_run_under_way_in_another_projects_folder_is_kept(tmp_path: Path) -> None:
    owner, other = _project(tmp_path, "owner"), _project(tmp_path, "other")
    _link(other / ".agent-team" / "runs", owner / ".agent-team" / "runs")
    logs = [_run(owner), _run(other)]
    assert logs[0].parent.name != logs[1].parent.name
    _clean(owner, other)
    assert all(log.exists() for log in logs)


@needs_symlinks
@pytest.mark.parametrize("extra", ["nothing", "loop"])
@pytest.mark.parametrize("kind", ["manual", "runs"])
def test_a_link_that_cannot_be_followed_hides_no_shared_one(tmp_path: Path, kind: str, extra: str) -> None:
    owner, other = _project(tmp_path, "owner", OURS), _project(tmp_path, "other", THEIRS)
    log = _log(other, THEIRS) if kind == "manual" else _run(other)
    theirs = owner / ".agent-team" / kind / log.parent.name
    theirs.parent.mkdir(exist_ok=True)
    log.parent.rename(theirs)
    _link(log.parent, theirs)
    if extra == "loop":
        (other / ".agent-team" / kind / "loop").symlink_to("loop")
    _clean(owner, other)
    assert log.exists()


@needs_symlinks
@pytest.mark.parametrize("to", ["gone/navide.db", "navide.db"])
def test_a_database_link_leading_nowhere_is_no_empty_history(tmp_path: Path, to: str) -> None:
    ws = _project(tmp_path, "project", OURS)
    logs = [_log(ws, OURS), _run(ws)]
    app.workspace_databases.close_all()
    database = ws / ".agent-team" / "navide.db"
    database.rename(tmp_path / "navide.db")
    database.symlink_to(to)
    _clean(ws)
    assert [log.exists() for log in logs] == [True, True]


def test_a_project_listed_in_two_spellings_is_cleaned_as_before(tmp_path: Path) -> None:
    ws = _project(tmp_path, "Project", OURS)
    if not (tmp_path / "project").exists():
        pytest.skip("this disk tells the two spellings apart")
    kept, gone = _log(ws, OURS), _log(ws, NOBODYS)
    _clean(ws, tmp_path / "project")
    assert kept.exists() and not gone.exists()


def test_what_an_older_version_recorded_again_is_waited_for(tmp_path: Path) -> None:
    """It writes its own JSON file, folded in when the project is next opened."""
    ws = _project(tmp_path, "project", OURS)
    (ws / ".agent-team" / "spawn-history.json").write_text(
        json.dumps({"version": 1, "entries": [_entry(ws, THEIRS)]}), encoding="utf-8")
    theirs, nobodys = _log(ws, THEIRS), _log(ws, NOBODYS)
    _clean(ws)
    assert theirs.exists()
    # Opened: everything is known again.
    app.spawn_history_store.read_page(str(ws))
    _clean(ws)
    assert theirs.exists() and not nobodys.exists()


def test_a_run_an_older_version_is_doing_is_kept(tmp_path: Path) -> None:
    ws = _project(tmp_path, "project")
    log = ws / ".agent-team" / "runs" / "theirs" / "pipeline.log"
    log.parent.mkdir(parents=True)
    log.write_text("x", encoding="utf-8")
    (ws / ".agent-team" / "project.json").write_text(
        json.dumps({"workspace_path": str(ws), "log_file_name": "runs/theirs/pipeline.log"}), encoding="utf-8")
    _clean(ws)
    assert log.exists()


@needs_symlinks
def test_projects_sharing_nothing_are_cleaned_as_before(tmp_path: Path) -> None:
    owner, other = _project(tmp_path, "owner", OURS), _project(tmp_path, "other", THEIRS)
    _link(other / ".agent-team" / "manual", owner / ".agent-team" / "manual")
    alone = _project(tmp_path, "alone", OURS)
    kept, gone = _log(alone, OURS), _log(alone, NOBODYS)
    finished = alone / ".agent-team" / "runs" / "finished" / "pipeline.log"
    finished.parent.mkdir(parents=True)
    finished.write_text("x", encoding="utf-8")
    _clean(owner, other, alone)
    assert kept.exists() and not gone.exists() and not finished.exists()


@needs_symlinks
def test_projects_sharing_all_their_records_are_cleaned_as_before(tmp_path: Path) -> None:
    owner = _project(tmp_path, "owner", OURS)
    other = tmp_path / "other"
    other.mkdir()
    _link(other / ".agent-team", owner / ".agent-team")
    app.spawn_history_store.merge(str(other), [_entry(other, THEIRS)])
    kept, gone = [_log(owner, OURS), _log(other, THEIRS)], _log(owner, NOBODYS)
    _clean(owner, other)
    assert all(log.exists() for log in kept) and not gone.exists()


# ── pane homes: judged by the records of every known project ────────────────


def _homes(tmp_path: Path, pane: str) -> list[Path]:
    homes = [tmp_path / "codex_panes_root" / pane, tmp_path / "shim_panes_root" / "kimi" / pane]
    for home in homes:
        home.mkdir(parents=True)
        os.utime(home, (time.time() - 3 * 86400,) * 2)
    return homes


def _clean_homes(tmp_path: Path, *folders: Path) -> None:
    (tmp_path / "app_data_root" / storage_service.RECENT_FILE).write_text(
        json.dumps({"recent": [{"path": str(f)} for f in folders]}), encoding="utf-8")
    storage_service.cleanup(["codexPanesStale", "shimPanesStale"], [], 1)


def _left(homes: list[Path]) -> list[bool]:
    return [home.exists() for home in homes]


@pytest.mark.parametrize("name", ["project.json", "spawn-history.json"])
def test_a_home_only_an_older_version_recorded_is_kept_and_others_go(tmp_path: Path, name: str) -> None:
    ws = _project(tmp_path, "project", OURS)
    older = {"panes": [{"pane_id": THEIRS}]} if name == "project.json" else {"entries": [_entry(ws, THEIRS)]}
    (ws / ".agent-team" / name).write_text(json.dumps(older), encoding="utf-8")
    ours, theirs, nobodys = _homes(tmp_path, OURS), _homes(tmp_path, THEIRS), _homes(tmp_path, NOBODYS)
    _clean_homes(tmp_path, ws)
    assert _left(ours) == _left(theirs) == [True, True] and _left(nobodys) == [False, False]


@needs_symlinks
@pytest.mark.parametrize("linked", [".agent-team", ".agent-team/navide.db"])
def test_no_home_goes_while_a_projects_records_are_elsewhere(tmp_path: Path, linked: str) -> None:
    ws = tmp_path / "project"
    (ws / linked).parent.mkdir(parents=True)
    (ws / linked).symlink_to(tmp_path / "gone" / Path(linked).name)
    homes = _homes(tmp_path, THEIRS)
    _clean_homes(tmp_path, ws)
    assert _left(homes) == [True, True]


@needs_symlinks
@pytest.mark.parametrize("linked", [".agent-team", ".agent-team/navide.db"])
def test_homes_can_go_again_once_the_link_target_is_back(tmp_path: Path, linked: str) -> None:
    ws = _project(tmp_path, "project", OURS)
    app.workspace_databases.close_all()
    target, away = tmp_path / "disk", tmp_path / "unplugged"
    (ws / linked).rename(away)
    (ws / linked).symlink_to(target, target_is_directory=linked == ".agent-team")
    ours, nobodys = _homes(tmp_path, OURS), _homes(tmp_path, NOBODYS)

    def told() -> list[str]:
        said = "The link target is missing, so these items are kept for now. Reconnect it, then scan again."
        return [e["path"] for e in storage_service.collect_usage([])["errors"] if e["message"] == said]

    _clean_homes(tmp_path, ws)
    assert _left(ours) == _left(nobodys) == [True, True]
    assert told() == [str(Path(os.path.realpath(ws)) / linked)]
    away.rename(target)
    assert told() == []
    _clean_homes(tmp_path, ws)
    assert _left(ours) == [True, True] and _left(nobodys) == [False, False]


@pytest.mark.parametrize("name", ["project.json", "spawn-history.json"])
def test_no_home_goes_while_what_an_older_version_wrote_cannot_be_read(tmp_path: Path, name: str) -> None:
    ws = _project(tmp_path, "project", OURS)
    (ws / ".agent-team" / name).write_text("{", encoding="utf-8")
    homes = _homes(tmp_path, THEIRS)
    _clean_homes(tmp_path, ws)
    assert _left(homes) == [True, True]


def test_a_deleted_project_still_listed_holds_no_home_back(tmp_path: Path) -> None:
    ws = _project(tmp_path, "project", OURS)
    ours, nobodys = _homes(tmp_path, OURS), _homes(tmp_path, NOBODYS)
    _clean_homes(tmp_path, ws, tmp_path / "deleted")
    assert _left(ours) == [True, True] and _left(nobodys) == [False, False]


def test_the_folders_of_panes_on_an_api_key_are_not_taken_for_one_pane(tmp_path: Path) -> None:
    ws = _project(tmp_path, "project", OURS)
    keyed = tmp_path / "shim_panes_root" / "api-key" / "pi"
    (keyed / OURS).mkdir(parents=True)
    os.utime(keyed, (time.time() - 3 * 86400,) * 2)
    nobodys = _homes(tmp_path, NOBODYS)
    _clean_homes(tmp_path, ws)
    assert (keyed / OURS).exists() and _left(nobodys) == [False, False]
