"""What a file holds, shown in a folder that is new and in one that is not."""
from __future__ import annotations

import asyncio
import shlex
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import app, folder_in_use, git_service
from agent_team_backend.channels import notices
from agent_team_backend.db_executor import run_in_db_thread
from agent_team_backend.guard import runtime as guard_runtime

from .test_git_read_settings import LFS, Bench, bench, git, install, posix_only, pytestmark, use, with_inner  # noqa: F401

#: Each way to see what a file holds; not one of them says who asked.
SHOWN = {
    "one file": lambda repo: git_service.diff_file(repo, "a.txt"),
    "one file, staged": lambda repo: git_service.diff_file(repo, "a.txt", staged=True),
    "one file, new": lambda repo: git_service.diff_file(repo, "new.txt"),
    "one file, one commit": lambda repo: git_service.diff_file(repo, "a.txt", commit=_head(repo)),
    "one file of a commit": lambda repo: git_service.commit_file_diff(repo, _head(repo), "a.txt"),
    "line by line": lambda repo: git_service.blame_file(repo, "a.txt"),
    "line by line, changes": lambda repo: git_service.diff_blame(repo, "a.txt"),
    "two branches": lambda repo: git_service.compare_branches(repo, "main", "other"),
}
SETTINGS = {
    "filter": ("filter.probe.clean",),
    "text": ("diff.probe.textconv",),
    "command": ("diff.probe.command",),
    "external": ("diff.external",),
    "monitor": ("core.fsmonitor",),
}


def _head(repo: str) -> str:
    return git(Path(repo), "rev-parse", "HEAD").strip()


@pytest.fixture
def new(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> set[str]:  # noqa: F811
    """Guard is on and no folder was opened; add one to have it opened."""
    folders: set[str] = set()
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: True)
    monkeypatch.setattr(git_service, "_opened", lambda folder: folder in folders)
    monkeypatch.setattr(git_service, "_shown_plain", {})
    return folders


def _changed(bench: Bench) -> None:  # noqa: F811
    (bench.repo / "a.txt").write_text("staged\n", encoding="utf-8")
    git(bench.repo, "add", "a.txt")
    (bench.repo / "a.txt").write_text("working\n", encoding="utf-8")
    (bench.repo / "new.txt").write_text("new\n", encoding="utf-8")


def _set(bench: Bench, kind: str) -> None:  # noqa: F811
    program = bench.program()
    for key in SETTINGS[kind]:
        git(bench.repo, "config", key, program)
    bench.touch()
    bench.ran()


@pytest.mark.parametrize("kind", SETTINGS)
@pytest.mark.parametrize("name", SHOWN)
def test_in_a_new_folder_a_file_is_shown_as_it_is(bench: Bench, new: set[str], name: str, kind: str) -> None:  # noqa: F811
    _changed(bench)
    plain = asyncio.run(SHOWN[name](str(bench.repo)))
    _set(bench, kind)
    assert asyncio.run(SHOWN[name](str(bench.repo))) == plain and plain["ok"]
    assert bench.ran() == []


@pytest.mark.parametrize("kind", ["filter", "text", "command", "external"])
@pytest.mark.parametrize("state", ["opened", "part of one opened", "guard off"])
def test_elsewhere_it_is_shown_the_projects_way(
    bench: Bench, new: set[str], monkeypatch: pytest.MonkeyPatch, state: str, kind: str  # noqa: F811
) -> None:
    folder = bench.repo
    if state == "guard off":
        monkeypatch.setattr(guard_runtime, "master_cached", lambda: False)
    else:
        new.add(str(bench.repo.resolve()))
    if state == "part of one opened":
        folder = bench.repo / "part"
        folder.mkdir()
        (folder / "a.txt").write_text("one\n", encoding="utf-8")
        git(bench.repo, "add", "part")
        (folder / "a.txt").write_text("two\n", encoding="utf-8")
    else:
        (folder / "a.txt").write_text("working\n", encoding="utf-8")
    _set(bench, kind)
    bench.touch(folder / "a.txt")
    asyncio.run(git_service.diff_file(str(folder), "a.txt"))
    assert bench.ran()


def test_a_repository_cannot_pass_for_another(bench: Bench, new: set[str], tmp_path: Path) -> None:  # noqa: F811
    (tmp_path / "known").mkdir()
    new.add(str((tmp_path / "known").resolve()))
    git(bench.repo, "config", "core.worktree", str(tmp_path / "known"))
    assert not asyncio.run(git_service._in_use(str(bench.repo)))


def test_when_it_cannot_be_told_the_folder_is_new(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture  # noqa: F811
) -> None:
    def broken(folder: str) -> bool:
        raise OSError(folder)

    monkeypatch.setattr(guard_runtime, "master_cached", lambda: True)
    monkeypatch.setattr(git_service, "_opened", broken)
    (bench.repo / "a.txt").write_text("working\n", encoding="utf-8")
    _set(bench, "filter")
    assert asyncio.run(git_service.diff_file(str(bench.repo), "a.txt"))["ok"] and bench.ran() == []
    assert "OSError" in caplog.text and str(bench.repo) not in caplog.text


@pytest.mark.parametrize("how", ["one file of a commit", "one file, one commit"])
def test_a_commit_of_an_inner_repository_is_shown_by_its_name(
    bench: Bench, new: set[str], how: str  # noqa: F811
) -> None:
    """Not what changed inside it, for which its own settings would count."""
    inner = with_inner(bench)
    (inner / ".gitattributes").write_text("*.txt diff=probe\n", encoding="utf-8")
    (inner / "a.txt").write_text("changed inside\n", encoding="utf-8")
    git(inner, "add", ".")
    git(inner, "commit", "-q", "-m", "inside")
    git(inner, "config", "diff.probe.textconv", bench.program())
    git(bench.repo, "config", "diff.submodule", "diff")
    git(bench.repo, "commit", "-q", "-a", "-m", "moved on")
    repo, head = str(bench.repo), _head(str(bench.repo))
    bench.ran()
    shown = asyncio.run(git_service.commit_file_diff(repo, head, "inner") if how == "one file of a commit"
                        else git_service.diff_file(repo, "inner", commit=head))
    assert "Subproject commit" in str(shown) and bench.ran() == []


def test_a_disk_that_does_not_answer_holds_nothing_up(
    bench: Bench, new: set[str], monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """The file is shown as in a new folder until the folder has answered."""
    repo, back = str(bench.repo), threading.Event()
    monkeypatch.setattr(folder_in_use, "WAIT_S", 0.3)
    monkeypatch.setattr(git_service, "_opened", lambda _folder: back.wait(20))
    (bench.repo / "a.txt").write_text("working\n", encoding="utf-8")
    _set(bench, "filter")
    bench.touch()

    async def look() -> None:
        showing = asyncio.ensure_future(git_service.diff_file(repo, "a.txt"))
        await asyncio.sleep(0.1)
        # The database is written meanwhile.
        assert await asyncio.wait_for(run_in_db_thread(lambda: 1), 0.1) == 1
        assert "+working" in (await showing)["diff"] and bench.ran() == []
        back.set()
        until = time.monotonic() + 5
        while folder_in_use._asked and time.monotonic() < until:
            await asyncio.sleep(0.01)
        await git_service.diff_file(repo, "a.txt")
        assert bench.ran()

    try:
        asyncio.run(look())
    finally:
        back.set()


# --- staging from what was shown ----------------------------------------------


def _converted(bench: Bench) -> str:  # noqa: F811
    """a.txt goes through a filter that turns "two" into "2"; what is shown of its change."""
    git(bench.repo, "config", "filter.probe.clean", "sed s/two/2/")
    (bench.repo / "a.txt").write_text("two\n", encoding="utf-8")
    git(bench.repo, "commit", "-q", "-a", "-m", "converted")
    (bench.repo / "a.txt").write_text("two\nmore\n", encoding="utf-8")
    return asyncio.run(git_service.diff_file(str(bench.repo), "a.txt"))["diff"]


class FakeWebSocket:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)


async def _apply(bench: Bench, patch: str, **how: bool) -> dict[str, Any]:  # noqa: F811
    session = app.Session(FakeWebSocket())  # type: ignore[arg-type]
    payload = {"workspace_path": str(bench.repo), "patch": patch, **how}
    await app.handle_message(session, {"id": "m1", "type": "git.apply_patch", "payload": payload})
    return session.websocket.sent[0]["payload"]  # type: ignore[attr-defined]


@pytest.mark.parametrize(("how", "said"), [
    ({"cached": True, "reverse": False}, "hunk_filtered"),
    ({"cached": False, "reverse": True}, "hunk_discard_filtered"),
])
@pytest.mark.parametrize("users", ["none", "another"])
def test_a_part_of_a_converted_file_is_not_taken_from_a_plain_view(
    bench: Bench, new: set[str], how: dict[str, bool], said: str, users: str  # noqa: F811
) -> None:
    if users == "another":
        bench.user("filter.probe.clean", "cat")
    shown = _converted(bench)
    assert "+two" in shown  # as it is on the disk
    before = git(bench.repo, "show", ":a.txt")
    answer = asyncio.run(_apply(bench, shown, **how))
    assert not answer["ok"]
    assert answer["error"] in {strings[said] for strings in notices.STRINGS.values()}
    assert git(bench.repo, "show", ":a.txt") == before
    assert (bench.repo / "a.txt").read_text(encoding="utf-8") == "two\nmore\n"


@pytest.mark.parametrize("cached", [True, False])
def test_nor_when_only_a_part_of_the_repository_was_opened(
    bench: Bench, new: set[str], cached: bool  # noqa: F811
) -> None:
    part = bench.repo / "part"
    part.mkdir()
    (bench.repo / ".gitattributes").write_text("part/a.txt filter=probe\n", encoding="utf-8")
    git(bench.repo, "config", "filter.probe.clean", "sed s/two/2/")
    (part / "a.txt").write_text("two\n", encoding="utf-8")
    git(bench.repo, "add", ".")
    git(bench.repo, "commit", "-q", "-m", "converted")
    (part / "a.txt").write_text("two\nmore\n", encoding="utf-8")
    shown = asyncio.run(git_service.diff_file(str(part), "a.txt"))["diff"]
    assert "+two" in shown
    answer = asyncio.run(git_service.apply_patch(str(part), shown, reverse=not cached, cached=cached))
    assert answer.get("reason") == "filtered"


def test_the_whole_file_is_staged_as_git_would(bench: Bench, new: set[str]) -> None:  # noqa: F811
    _converted(bench)
    for _ in range(2):  # however often it was looked at
        asyncio.run(git_service.diff_file(str(bench.repo), "a.txt"))
    assert asyncio.run(git_service.stage_files(str(bench.repo), ["a.txt"]))["ok"]
    assert git(bench.repo, "show", ":a.txt") == "2\nmore\n"


def test_the_whole_file_is_discarded_as_git_would(bench: Bench, new: set[str]) -> None:  # noqa: F811
    _converted(bench)
    git(bench.repo, "config", "filter.probe.smudge", "sed s/2/two/")
    assert asyncio.run(git_service.discard_changes(str(bench.repo), ["a.txt"]))["ok"]
    assert (bench.repo / "a.txt").read_text(encoding="utf-8") == "two\n"


def test_looking_at_it_does_not_count_it_as_unchanged(bench: Bench, new: set[str]) -> None:  # noqa: F811
    """On the disk it is what is stored, but Git would store something else."""
    (bench.repo / "a.txt").write_text("two\n", encoding="utf-8")
    git(bench.repo, "commit", "-q", "--allow-empty", "-a", "-m", "stored as it is")
    git(bench.repo, "config", "filter.probe.clean", "sed s/two/2/")
    bench.touch()
    assert asyncio.run(git_service.diff_file(str(bench.repo), "a.txt"))["diff"] == ""
    assert asyncio.run(git_service.stage_files(str(bench.repo), ["a.txt"]))["ok"]
    assert git(bench.repo, "show", ":a.txt") == "2\n"


def test_a_part_of_any_other_file_is_staged(bench: Bench, new: set[str]) -> None:  # noqa: F811
    _converted(bench)
    (bench.repo / "b.md").write_text("one\n", encoding="utf-8")
    git(bench.repo, "add", "b.md")
    (bench.repo / "b.md").write_text("one\nmore\n", encoding="utf-8")
    shown = asyncio.run(git_service.diff_file(str(bench.repo), "b.md"))["diff"]
    assert asyncio.run(_apply(bench, shown, cached=True, reverse=False)) == {"ok": True}
    assert git(bench.repo, "show", ":b.md") == "one\nmore\n"


@pytest.mark.parametrize("how", [{"cached": True, "reverse": False}, {"cached": False, "reverse": True}])
@pytest.mark.parametrize("value", ["error", "error-all"])
@pytest.mark.parametrize("set_by", ["project", "user"])
@pytest.mark.parametrize("opened", [False, True])
def test_a_part_with_spaces_at_the_end_of_a_line_is_taken(
    bench: Bench, new: set[str], how: dict[str, bool], value: str, set_by: str, opened: bool  # noqa: F811
) -> None:
    if opened:
        new.add(str(bench.repo.resolve()))
    if set_by == "project":
        git(bench.repo, "config", "apply.whitespace", value)
    else:
        bench.user("apply.whitespace", value)
    (bench.repo / "b.md").write_text("one\n", encoding="utf-8")
    git(bench.repo, "add", "b.md")
    (bench.repo / "b.md").write_text("one\nmore  \n", encoding="utf-8")
    shown = asyncio.run(git_service.diff_file(str(bench.repo), "b.md"))["diff"]
    assert asyncio.run(_apply(bench, shown, **how)) == {"ok": True}
    assert git(bench.repo, "show", ":b.md") == ("one\nmore  \n" if how["cached"] else "one\n")
    assert (bench.repo / "b.md").read_text(encoding="utf-8") == ("one\nmore  \n" if how["cached"] else "one\n")


@pytest.mark.parametrize("setting", [("diff.noprefix", "true"), ("color.ui", "always"), ("apply.whitespace", "bogus")])
def test_a_part_git_cannot_read_is_refused_in_its_words(
    bench: Bench, new: set[str], setting: tuple[str, str]  # noqa: F811
) -> None:
    """As in a folder in use: nothing converts the file, so nothing says so."""
    git(bench.repo, "config", *setting)
    (bench.repo / "b.md").write_text("one\n", encoding="utf-8")
    git(bench.repo, "add", "b.md")
    (bench.repo / "b.md").write_text("one\nmore\n", encoding="utf-8")
    shown = asyncio.run(git_service.diff_file(str(bench.repo), "b.md"))["diff"]
    here = asyncio.run(_apply(bench, shown, cached=True, reverse=False))
    new.add(str(bench.repo.resolve()))
    assert here == asyncio.run(_apply(bench, shown, cached=True, reverse=False))
    assert not here["ok"] and here["error"]
    assert git(bench.repo, "show", ":b.md") == "one\n"


def test_a_part_is_unstaged_whatever_the_file_goes_through(bench: Bench, new: set[str]) -> None:  # noqa: F811
    _converted(bench)
    git(bench.repo, "add", "a.txt")
    shown = asyncio.run(git_service.diff_file(str(bench.repo), "a.txt", staged=True))["diff"]
    assert asyncio.run(_apply(bench, shown, cached=True, reverse=True)) == {"ok": True}
    assert git(bench.repo, "show", ":a.txt") == "2\n"


@pytest.mark.parametrize("state", ["opened", "guard off"])
def test_elsewhere_a_part_of_a_converted_file_is_staged(
    bench: Bench, new: set[str], monkeypatch: pytest.MonkeyPatch, state: str  # noqa: F811
) -> None:
    if state == "opened":
        new.add(str(bench.repo.resolve()))
    else:
        monkeypatch.setattr(guard_runtime, "master_cached", lambda: False)
    shown = _converted(bench)
    assert asyncio.run(_apply(bench, shown, cached=True, reverse=False)) == {"ok": True}
    assert git(bench.repo, "show", ":a.txt") == "2\nmore\n"


# --- a diff still on the screen when the folder is no longer new --------------


def _no_longer_new(bench: Bench, new: set[str], monkeypatch: pytest.MonkeyPatch, state: str) -> None:  # noqa: F811
    if state == "opened":
        new.add(str(bench.repo.resolve()))
    else:
        monkeypatch.setattr(guard_runtime, "master_cached", lambda: False)


@pytest.mark.parametrize("how", [{"cached": True, "reverse": False}, {"cached": False, "reverse": True}])
@pytest.mark.parametrize("state", ["opened", "guard off"])
def test_a_part_of_a_plain_view_is_not_taken_afterwards_either(
    bench: Bench, new: set[str], monkeypatch: pytest.MonkeyPatch, state: str, how: dict[str, bool]  # noqa: F811
) -> None:
    shown = _converted(bench)
    assert "+two" in shown
    _no_longer_new(bench, new, monkeypatch, state)
    before = git(bench.repo, "show", ":a.txt")
    answer = asyncio.run(git_service.apply_patch(str(bench.repo), shown, **how))
    assert answer.get("reason") == "filtered"
    assert git(bench.repo, "show", ":a.txt") == before
    assert (bench.repo / "a.txt").read_text(encoding="utf-8") == "two\nmore\n"
    # Opened again, it is what Git would stage.
    shown = asyncio.run(git_service.diff_file(str(bench.repo), "a.txt"))["diff"]
    assert "+two" not in shown
    assert asyncio.run(git_service.apply_patch(str(bench.repo), shown, **how)) == {"ok": True}


@pytest.mark.parametrize("state", ["opened", "guard off"])
def test_a_file_its_filter_leaves_as_it_is_is_taken_once_shown_again(
    bench: Bench, new: set[str], monkeypatch: pytest.MonkeyPatch, state: str  # noqa: F811
) -> None:
    """Both views are the same to the letter, so only the second can tell."""
    git(bench.repo, "config", "filter.probe.clean", "cat")
    (bench.repo / "a.txt").write_text("two\nmore\n", encoding="utf-8")
    plain = asyncio.run(git_service.diff_file(str(bench.repo), "a.txt"))["diff"]
    _no_longer_new(bench, new, monkeypatch, state)
    assert asyncio.run(git_service.apply_patch(str(bench.repo), plain)).get("reason") == "filtered"
    assert asyncio.run(git_service.diff_file(str(bench.repo), "a.txt"))["diff"] == plain
    assert asyncio.run(git_service.apply_patch(str(bench.repo), plain)) == {"ok": True}


def test_a_new_file_shown_plain_is_not_taken_afterwards(bench: Bench, new: set[str]) -> None:  # noqa: F811
    git(bench.repo, "config", "filter.probe.clean", "sed s/two/2/")
    (bench.repo / "new.txt").write_text("two\n", encoding="utf-8")
    shown = asyncio.run(git_service.diff_file(str(bench.repo), "new.txt"))["diff"]
    assert "+two" in shown
    new.add(str(bench.repo.resolve()))
    assert asyncio.run(git_service.apply_patch(str(bench.repo), shown)).get("reason") == "filtered"


def test_what_needs_no_filter_is_taken_afterwards(bench: Bench, new: set[str]) -> None:  # noqa: F811
    _converted(bench)
    (bench.repo / "b.md").write_text("one\n", encoding="utf-8")
    git(bench.repo, "add", "a.txt", "b.md")
    (bench.repo / "b.md").write_text("one\nmore\n", encoding="utf-8")
    other = asyncio.run(git_service.diff_file(str(bench.repo), "b.md"))["diff"]
    staged = asyncio.run(git_service.diff_file(str(bench.repo), "a.txt", staged=True))["diff"]
    new.add(str(bench.repo.resolve()))
    assert asyncio.run(git_service.apply_patch(str(bench.repo), other)) == {"ok": True}
    assert asyncio.run(git_service.apply_patch(str(bench.repo), staged, reverse=True)) == {"ok": True}


def test_with_guard_off_all_along_nothing_is_kept_or_asked(
    bench: Bench, new: set[str], monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: False)
    shown = _converted(bench)
    run, ran = git_service._run, []

    async def noted(args: list[str], cwd: str, env: Any = None) -> Any:
        ran.append(args[-3:])
        return await run(args, cwd, env=env)

    monkeypatch.setattr(git_service, "_run", noted)
    assert asyncio.run(git_service.diff_file(str(bench.repo), "a.txt"))["diff"] == shown
    assert ran == [["--error-unmatch", "--", "a.txt"], ["diff", "--", "a.txt"]]
    assert git_service._shown_plain == {}
    assert asyncio.run(git_service.apply_patch(str(bench.repo), shown)) == {"ok": True}
    assert len(ran) == 2


def test_guard_going_off_while_a_file_is_shown(
    bench: Bench, new: set[str], monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    show = git_service._show

    async def then_off(*args: Any) -> Any:
        answer = await show(*args)
        monkeypatch.setattr(guard_runtime, "master_cached", lambda: False)
        return answer

    monkeypatch.setattr(git_service, "_show", then_off)
    shown = _converted(bench)
    assert "+two" in shown
    assert asyncio.run(git_service.apply_patch(str(bench.repo), shown)).get("reason") == "filtered"


def test_only_so_many_diffs_are_kept(bench: Bench, new: set[str], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(git_service, "_SHOWN_PLAIN_KEPT", 1)
    first = _converted(bench)
    (bench.repo / "a.txt").write_text("two\nand more\n", encoding="utf-8")
    second = asyncio.run(git_service.diff_file(str(bench.repo), "a.txt"))["diff"]
    assert list(git_service._shown_plain[str(bench.repo)]) == [git_service._begins(second)] != [git_service._begins(first)]


@posix_only
@pytest.mark.parametrize("set_up_by", ["project", "user"])
@pytest.mark.parametrize("opened", [False, True])
def test_a_part_of_a_file_in_git_lfs(
    bench: Bench, new: set[str], monkeypatch: pytest.MonkeyPatch, set_up_by: str, opened: bool  # noqa: F811
) -> None:
    """Set up as `git lfs install` does it, a new folder makes no difference."""
    if opened:
        new.add(str(bench.repo.resolve()))
    install(bench, monkeypatch, "git-lfs")
    (bench.tmp / "bin" / "git-lfs").write_text(
        f"#!/bin/sh\necho git-lfs >> {shlex.quote(str(bench.ran_file))}\n"
        'if [ "$1" = clean ]; then sed s/two/2/; else sed s/2/two/; fi\n', encoding="utf-8")
    use(bench, "git-lfs", LFS if set_up_by == "project" else {})
    if set_up_by == "user":
        for variable, value in LFS.items():
            bench.user(f"filter.lfs.{variable}", value)
    (bench.repo / "a.txt").write_text("two\n", encoding="utf-8")
    git(bench.repo, "commit", "-q", "-a", "-m", "in lfs")
    (bench.repo / "a.txt").write_text("two\nmore\n", encoding="utf-8")
    bench.touch()
    bench.ran()
    shown = asyncio.run(git_service.diff_file(str(bench.repo), "a.txt"))["diff"]
    assert " 2\n+more" in shown and bench.ran()
    assert asyncio.run(_apply(bench, shown, cached=False, reverse=True)) == {"ok": True}
    assert (bench.repo / "a.txt").read_text(encoding="utf-8") == "two\n"
    assert asyncio.run(_apply(bench, shown, cached=True, reverse=False)) == {"ok": True}
    assert git(bench.repo, "show", ":a.txt") == "2\nmore\n"


@pytest.mark.parametrize("guard", [True, False])
@pytest.mark.parametrize("opened", [True, False])
def test_a_whole_file_goes_through_the_projects_filter(
    bench: Bench, new: set[str], monkeypatch: pytest.MonkeyPatch, guard: bool, opened: bool  # noqa: F811
) -> None:
    """The user starts these, and without the filter the wrong contents would be kept."""
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: guard)
    if opened:
        new.add(str(bench.repo.resolve()))
    git(bench.repo, "config", "filter.probe.clean", bench.program("clean"))
    git(bench.repo, "config", "filter.probe.smudge", bench.program("smudge"))
    (bench.repo / "a.txt").write_text("more\n", encoding="utf-8")
    bench.touch()
    asyncio.run(git_service.stage_files(str(bench.repo), ["a.txt"]))
    assert "clean" in bench.ran()
    (bench.repo / "a.txt").write_text("and more\n", encoding="utf-8")
    asyncio.run(git_service.discard_changes(str(bench.repo), ["a.txt"]))
    assert "smudge" in bench.ran()
