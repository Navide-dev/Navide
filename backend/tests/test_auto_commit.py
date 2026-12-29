"""In which folders the Git panel's automatic commits run."""
from __future__ import annotations

import asyncio
import logging
import subprocess
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import app, auto_commit, folder_in_use, frozen_env
from agent_team_backend.db_executor import run_in_db_thread
from agent_team_backend.guard import runtime as guard_runtime
from agent_team_backend.osplat import paths


class FakeWebSocket:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)


async def call(msg_type: str, **payload: Any) -> dict[str, Any]:
    session = app.Session(FakeWebSocket())  # type: ignore[arg-type]
    await app.handle_message(session, {"id": "m1", "type": msg_type, "payload": payload})
    return session.websocket.sent[-1]["payload"]  # type: ignore[attr-defined]


def git(folder: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=folder, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> set[str]:
    """Guard is on; the folders an AI was started in."""
    folders: set[str] = set()
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: True)
    monkeypatch.setattr(auto_commit, "_opened", lambda folder: folder in folders)
    monkeypatch.setattr(folder_in_use, "_came_late", {})
    app.database.kv_set(auto_commit._KV_KEY, {}, now=1)
    return folders


@pytest.fixture
def told(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    events: list[str] = []

    async def broadcast(event: dict[str, Any], *args: Any, **named: Any) -> None:
        events.append(event["type"])

    monkeypatch.setattr(app, "broadcast", broadcast)
    return events


def a_repository(folder: Path) -> str:
    folder.mkdir(parents=True)
    git(folder, "init", "-q", "-b", "main")
    (folder / "a.txt").write_text("one\n", encoding="utf-8")
    git(folder, "add", ".")
    return str(folder.resolve())


@pytest.mark.asyncio
async def test_a_new_folder_waits_until_an_ai_was_started_there(tmp_path: Path, opened: set[str]) -> None:
    repo = a_repository(tmp_path / "repo")
    assert await call("git.auto_commit", workspace_path=repo) == {"allowed": False}
    assert (await call("git.check_staged", workspace_path=repo))["ok"] is False
    opened.add(repo)
    assert await call("git.auto_commit", workspace_path=repo) == {"allowed": True}
    assert (await call("git.check_staged", workspace_path=repo))["ok"] is True


@pytest.mark.asyncio
async def test_turned_on_there_it_runs_there_and_nowhere_else(tmp_path: Path, opened: set[str]) -> None:
    here, other = a_repository(tmp_path / "here"), a_repository(tmp_path / "other")
    assert await call("git.auto_commit", workspace_path=here, turned_on=True) == {"allowed": True}
    assert (await call("git.check_staged", workspace_path=here))["ok"] is True
    assert await call("git.auto_commit", workspace_path=other) == {"allowed": False}
    # Off again, the folder is as new as before.
    assert await call("git.auto_commit", workspace_path=here, turned_on=False) == {"allowed": False}


@pytest.mark.asyncio
async def test_turned_off_in_a_folder_in_use_it_stays_one_in_use(tmp_path: Path, opened: set[str]) -> None:
    repo = a_repository(tmp_path / "repo")
    opened.add(repo)
    assert await call("git.auto_commit", workspace_path=repo, turned_on=True) == {"allowed": True}
    assert await call("git.auto_commit", workspace_path=repo, turned_on=False) == {"allowed": True}


@pytest.mark.asyncio
async def test_turning_it_on_does_not_count_as_opening_the_folder(tmp_path: Path, opened: set[str]) -> None:
    repo = a_repository(tmp_path / "repo")
    before = app.database.kv_get("workspace_memory")
    await call("git.auto_commit", workspace_path=repo, turned_on=True)
    assert app.database.kv_get("workspace_memory") == before and repo not in opened


@pytest.mark.asyncio
@pytest.mark.parametrize(("known", "runs"), [
    ("in use before the update", True), ("an AI started", True), ("the user said yes, nothing started", False),
    ("reviewed only", False), ("nothing", False),
])
async def test_by_what_is_kept_about_the_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, known: str, runs: bool
) -> None:
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: True)
    app.database.kv_set(auto_commit._KV_KEY, {}, now=1)
    repo = a_repository(tmp_path / "repo")
    memory = app.workspace_memory
    if known == "in use before the update":
        memory.mark_trusted(repo, "earlier")
    elif known == "an AI started":
        memory.mark_started(repo, real=True)
    elif known == "the user said yes, nothing started":
        memory.agree(repo, "pane", "x")
    elif known == "reviewed only":
        memory.mark_reviewed(repo)
    assert await call("git.auto_commit", workspace_path=repo) == {"allowed": runs}
    assert (await call("git.check_staged", workspace_path=repo))["ok"] is runs


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["nothing known", "turned off there"])
async def test_with_guard_off_it_runs_everywhere(
    tmp_path: Path, opened: set[str], monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    repo = a_repository(tmp_path / "repo")
    if state == "turned off there":
        await call("git.auto_commit", workspace_path=repo, turned_on=False)
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: False)
    assert await call("git.auto_commit", workspace_path=repo) == {"allowed": True}
    assert await call("git.check_staged", workspace_path=repo) == {"ok": True, "error_count": 0, "summary": ""}


@pytest.mark.asyncio
async def test_a_folder_inside_a_project_goes_with_it(tmp_path: Path, opened: set[str]) -> None:
    project = a_repository(tmp_path / "project")
    (tmp_path / "project" / "part").mkdir()
    another = a_repository(tmp_path / "project" / "another")
    opened.add(project)
    assert await auto_commit.allowed(str(Path(project) / "part"))
    # A repository of its own inside it is not that project.
    assert not await auto_commit.allowed(another)
    # But the panel can show it in the window of the folder that was opened.
    assert (await call("git.check_staged", workspace_path=another, opened_in=project))["ok"] is True
    assert (await call("git.check_staged", workspace_path=project, opened_in=another))["ok"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("which", ["the home folder", "the downloads"])
@pytest.mark.parametrize("by", ["an AI started", "turned on there"])
async def test_what_lies_in_the_home_folder_is_no_part_of_it(
    tmp_path: Path, opened: set[str], monkeypatch: pytest.MonkeyPatch, which: str, by: str
) -> None:
    home = tmp_path / "home"
    gathering = home if which == "the home folder" else home / "Downloads"
    around = a_repository(gathering)
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(paths, "gathering_dirs", lambda: [home / "Downloads"])
    monkeypatch.setattr(frozen_env, "users_temp_dirs", lambda: [])
    inside = gathering / "new"
    inside.mkdir()
    if by == "an AI started":
        opened.add(around)
    else:
        await call("git.auto_commit", workspace_path=around, turned_on=True)
    # In the folder itself they run as before.
    assert await call("git.auto_commit", workspace_path=around) == {"allowed": True}
    assert (await call("git.check_staged", workspace_path=around))["ok"] is True
    assert await call("git.auto_commit", workspace_path=str(inside)) == {"allowed": False}
    assert (await call("git.check_staged", workspace_path=str(inside)))["ok"] is False
    assert await call("git.auto_commit", workspace_path=str(inside), turned_on=True) == {"allowed": True}
    assert await call("git.auto_commit", workspace_path=str(inside), turned_on=False) == {"allowed": False}
    opened.add(str(inside))
    assert await call("git.auto_commit", workspace_path=str(inside)) == {"allowed": True}
    opened.discard(str(inside))
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: False)
    assert await call("git.auto_commit", workspace_path=str(inside)) == {"allowed": True}


@pytest.mark.asyncio
@pytest.mark.parametrize("claimed", ["another", "the one above"])
async def test_a_repository_cannot_pass_for_another(tmp_path: Path, opened: set[str], claimed: str) -> None:
    known = a_repository(tmp_path / "known")
    opened.add(known)
    new = a_repository(tmp_path / ("known/new" if claimed == "the one above" else "new"))
    git(Path(new), "config", "core.worktree", known)
    assert await call("git.auto_commit", workspace_path=new) == {"allowed": False}


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["plain", "head is a link", "the rest is elsewhere"])
async def test_a_repository_without_a_git_folder_is_one_of_its_own(
    tmp_path: Path, opened: set[str], kind: str
) -> None:
    known = a_repository(tmp_path / "known")
    opened.add(known)
    git(Path(known), "init", "-q", "--bare", "-b", "main", "bare")
    bare = Path(known) / "bare"
    if kind == "head is a link":
        (bare / "HEAD").unlink()
        try:
            (bare / "HEAD").symlink_to("refs/heads/main")
        except OSError:
            pytest.skip("no links here")
    elif kind == "the rest is elsewhere":
        rest = tmp_path / "rest"
        rest.mkdir()
        for name in ("objects", "refs", "config"):
            (bare / name).rename(rest / name)
        (bare / "commondir").write_text(f"{rest}\n", encoding="utf-8")
    # Git, too, takes it for one.
    assert Path(git(bare, "rev-parse", "--absolute-git-dir").strip()).resolve() == bare.resolve()
    assert not await auto_commit.allowed(str(bare))


@pytest.mark.asyncio
async def test_when_it_cannot_be_told_it_does_not_run(
    tmp_path: Path, opened: set[str], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    repo = a_repository(tmp_path / "repo")
    opened.add(repo)

    def broken(folder: str) -> bool:
        raise OSError(folder)

    monkeypatch.setattr(auto_commit, "_opened", broken)
    with caplog.at_level(logging.INFO):
        assert await call("git.auto_commit", workspace_path=repo) == {"allowed": False}
    assert "could not be looked up: OSError" in caplog.text and repo not in caplog.text
    assert await call("git.auto_commit", workspace_path=str(tmp_path / "gone")) == {"allowed": False}


class Disk:
    """One that does not answer until ``back`` is set."""

    def __init__(self) -> None:
        self.back = threading.Event()
        self.waiting = 0

    def realpath(self, path: str) -> str:
        self.waiting += 1
        assert self.back.wait(20)
        return str(Path(path).resolve())

    async def answers(self) -> None:
        """Back, and what was asked meanwhile is answered."""
        self.back.set()
        for _ in range(500):
            if not folder_in_use._asked and not folder_in_use._told:
                return
            await asyncio.sleep(0.01)
        raise AssertionError("the folder did not answer")

    async def comes_back(self, told: list[str]) -> None:
        self.back.set()
        for _ in range(500):
            if auto_commit.CHANGED_EVENT in told:
                return
            await asyncio.sleep(0.01)
        raise AssertionError("the windows were not told")


@pytest.fixture
def disk(monkeypatch: pytest.MonkeyPatch) -> Iterator[Disk]:
    gone = Disk()
    monkeypatch.setattr(folder_in_use, "WAIT_S", 0.2)
    monkeypatch.setattr(auto_commit, "key_for", gone.realpath)
    monkeypatch.setattr(folder_in_use, "repository_of", gone.realpath)
    yield gone
    gone.back.set()


@pytest.mark.asyncio
async def test_a_disk_that_does_not_answer_holds_nothing_up(
    tmp_path: Path, opened: set[str], told: list[str], disk: Disk
) -> None:
    repo = a_repository(tmp_path / "repo")
    opened.add(repo)
    asked = [asyncio.ensure_future(auto_commit.allowed(repo)) for _ in range(20)]
    await asyncio.sleep(0.05)
    # The database is written meanwhile.
    assert await asyncio.wait_for(run_in_db_thread(lambda: 1), 0.1) == 1
    since = time.monotonic()
    assert not any(await asyncio.gather(*asked)) and time.monotonic() - since < 2
    assert (await call("git.check_staged", workspace_path=repo))["ok"] is False
    assert disk.waiting == 1  # one thread, however often it is asked
    assert told == []
    await disk.comes_back(told)
    assert await call("git.auto_commit", workspace_path=repo) == {"allowed": True}


@pytest.mark.asyncio
async def test_what_was_turned_on_before_is_on_again_afterwards(
    tmp_path: Path, opened: set[str], told: list[str], disk: Disk
) -> None:
    repo = a_repository(tmp_path / "repo")
    disk.back.set()
    assert await call("git.auto_commit", workspace_path=repo, turned_on=True) == {"allowed": True}
    kept = app.database.kv_get(auto_commit._KV_KEY)
    disk.back.clear()
    assert await call("git.auto_commit", workspace_path=repo) == {"allowed": False}
    assert app.database.kv_get(auto_commit._KV_KEY) == kept  # nothing is written down as off
    await disk.comes_back(told)
    assert await call("git.auto_commit", workspace_path=repo) == {"allowed": True}
    assert app.database.kv_get(auto_commit._KV_KEY) == kept


@pytest.mark.asyncio
@pytest.mark.parametrize("last", [True, False])
async def test_what_was_turned_on_meanwhile_is_kept(
    tmp_path: Path, opened: set[str], told: list[str], disk: Disk, last: bool
) -> None:
    repo = a_repository(tmp_path / "repo")
    await call("git.auto_commit", workspace_path=repo, turned_on=not last)
    assert await call("git.auto_commit", workspace_path=repo, turned_on=last) == {"allowed": False}
    await disk.answers()
    assert await call("git.auto_commit", workspace_path=repo) == {"allowed": last}


@pytest.mark.asyncio
@pytest.mark.parametrize("panels", [1, 2, 3])
async def test_a_disk_that_stays_slow_is_told_of_once(
    tmp_path: Path, opened: set[str], monkeypatch: pytest.MonkeyPatch, panels: int
) -> None:
    """Every panel of a folder that is told of asks again, as the windows do."""
    repos = [a_repository(tmp_path / name) for name in ("one", "two")]
    opened.update(repos)
    looks: list[str] = []

    def slowly(path: str) -> str:
        looks.append(path)
        time.sleep(0.15)
        return str(Path(path).resolve())

    monkeypatch.setattr(folder_in_use, "WAIT_S", 0.05)
    monkeypatch.setattr(folder_in_use, "repository_of", slowly)
    events: list[str] = []
    shown: dict[str, list[bool]] = {repo: [] for repo in repos}
    asking: list[asyncio.Future[None]] = []

    async def ask(repo: str) -> None:
        shown[repo].append((await call("git.auto_commit", workspace_path=repo))["allowed"])

    async def broadcast(event: dict[str, Any], *args: Any, **named: Any) -> None:
        if event["type"] == auto_commit.CHANGED_EVENT:
            events.append(event["payload"]["folder"])
            asking.extend(asyncio.ensure_future(ask(event["payload"]["folder"])) for _ in range(panels))

    monkeypatch.setattr(app, "broadcast", broadcast)
    await asyncio.gather(*(ask(repo) for repo in repos for _ in range(panels)))
    await asyncio.sleep(1.5)  # ten times as long as the disk takes
    assert sorted(events) == sorted(repos) and len(looks) == 2
    for repo in repos:
        assert shown[repo] == [False] * panels + [True] * panels


@pytest.mark.asyncio
async def test_a_folder_that_turns_out_to_be_new_is_not_told_of(
    tmp_path: Path, opened: set[str], told: list[str], disk: Disk
) -> None:
    repo = a_repository(tmp_path / "repo")
    assert await call("git.auto_commit", workspace_path=repo) == {"allowed": False}
    await disk.answers()
    await asyncio.sleep(0.05)
    assert told == [] and not folder_in_use._came_late


@pytest.mark.asyncio
async def test_what_came_late_does_not_outlive_turning_it_off(
    tmp_path: Path, opened: set[str], told: list[str], disk: Disk
) -> None:
    repo = a_repository(tmp_path / "repo")
    assert await call("git.auto_commit", workspace_path=repo, turned_on=True) == {"allowed": False}
    assert await call("git.auto_commit", workspace_path=repo, turned_on=False) == {"allowed": False}
    await disk.answers()
    assert await call("git.auto_commit", workspace_path=repo) == {"allowed": False}


@pytest.mark.asyncio
async def test_with_guard_off_nobody_waits_for_the_disk(
    tmp_path: Path, opened: set[str], monkeypatch: pytest.MonkeyPatch, told: list[str], disk: Disk
) -> None:
    repo = a_repository(tmp_path / "repo")
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: False)
    monkeypatch.setattr(folder_in_use, "WAIT_S", 5)
    since = time.monotonic()
    assert await call("git.auto_commit", workspace_path=repo, turned_on=True) == {"allowed": True}
    assert (await call("git.check_staged", workspace_path=repo))["ok"] is True
    assert time.monotonic() - since < 2
    # It is kept all the same, for when Guard is on.
    disk.back.set()
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: True)
    assert await call("git.auto_commit", workspace_path=repo) == {"allowed": True}


@pytest.mark.asyncio
async def test_the_log_says_why_and_nothing_of_the_folder(
    tmp_path: Path, opened: set[str], caplog: pytest.LogCaptureFixture
) -> None:
    repo = a_repository(tmp_path / "a-name-of-its-own")
    with caplog.at_level(logging.INFO):
        await call("git.check_staged", workspace_path=repo)
    said = [r.getMessage() for r in caplog.records if "automatic commit" in r.getMessage()]
    assert len(said) == 1 and "no AI was started" in said[0] and "a-name-of-its-own" not in caplog.text


@pytest.mark.asyncio
async def test_a_request_without_a_folder_is_refused(opened: set[str]) -> None:
    session = app.Session(FakeWebSocket())  # type: ignore[arg-type]
    await app.handle_message(session, {"id": "m1", "type": "git.auto_commit", "payload": {"turned_on": True}})
    assert session.websocket.sent[-1]["ok"] is False  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_the_windows_ask_again_when_guard_is_switched(told: list[str], opened: set[str]) -> None:
    from agent_team_backend import settings_registry

    await call("guard.set_enabled", enabled=True)
    assert told.count(auto_commit.CHANGED_EVENT) == 1
    await settings_registry._guard().write(True)
    assert told.count(auto_commit.CHANGED_EVENT) == 2
