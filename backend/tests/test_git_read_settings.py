"""The settings Navide's own reads of a repository use."""
from __future__ import annotations

import asyncio
import os
import shlex
import shutil
import subprocess
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import arena, git_read_settings, git_service, osplat
from agent_team_backend.db import Database
from agent_team_backend.guard import runtime as guard_runtime
from agent_team_backend.guard.store import GuardStore

pytestmark = pytest.mark.skipif(
    osplat.paths.resolve_program("git") is None,
    reason="git is not resolvable through osplat.paths on this host",
)


def git(cwd: Path, *args: str, text: str | None = None) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True, encoding="utf-8", input=text
    ).stdout


def a_repository(path: Path) -> Path:
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.name", "Test")
    git(path, "config", "user.email", "test@example.invalid")
    (path / ".gitattributes").write_text("*.txt filter=probe diff=probe\n", encoding="utf-8")
    (path / "a.txt").write_text("one\n", encoding="utf-8")
    git(path, "add", ".")
    git(path, "commit", "-q", "-m", "first")
    git(path, "switch", "-q", "-c", "other")
    (path / "a.txt").write_text("two\n", encoding="utf-8")
    git(path, "commit", "-q", "-a", "-m", "second")
    return path


class Bench:
    def __init__(self, tmp_path: Path) -> None:
        self.tmp = tmp_path
        self.repo = a_repository(tmp_path / "project")
        self.ran_file = tmp_path / "ran"
        self.clock = 1_000_000

    def program(self, name: str = "probe", folder: Path | None = None) -> str:
        """A command that notes its name and passes on what it is given."""
        script = (folder or self.tmp) / name
        script.write_text(
            f"#!/bin/sh\necho {name} >> {shlex.quote(self.ran_file.as_posix())}\n"
            'if [ -f "$1" ]; then cat "$1"; else cat; fi\n',
            encoding="utf-8",
        )
        script.chmod(0o755)
        return shlex.quote(script.as_posix())

    def a_connection(self) -> str:
        """An upload-pack that notes that it was started and gives nothing."""
        script = self.tmp / "connection"
        script.write_text(
            f"#!/bin/sh\necho connection >> {shlex.quote(self.ran_file.as_posix())}\nexit 1\n", encoding="utf-8")
        script.chmod(0o755)
        return shlex.quote(script.as_posix())

    def ran(self) -> list[str]:
        """The programs that ran since the last time."""
        lines = self.ran_file.read_text(encoding="utf-8").split() if self.ran_file.exists() else []
        self.ran_file.unlink(missing_ok=True)
        return lines

    def touch(self, *files: Path) -> None:
        """New times, so that git has to look into the files again."""
        self.clock += 60
        for file in files or (self.repo / "a.txt",):
            os.utime(file, (self.clock, self.clock))

    def user(self, key: str, value: str) -> None:
        git(self.tmp, "config", "--global", key, value)


@pytest.fixture
def bench(tmp_path: Path, monkeypatch) -> Iterator[Bench]:
    for name in list(os.environ):
        if name.startswith("GIT_"):
            monkeypatch.delenv(name)
    (tmp_path / "user.gitconfig").write_text("", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "user.gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setattr(git_service, "_BY_ITSELF_SECONDS", 600.0)
    monkeypatch.setattr(git_service, "_HIDDEN_SECONDS", 600.0)
    # A busy machine must not decide what these see.
    monkeypatch.setattr(git_read_settings, "LOOK_THROUGH_SECONDS", 600.0)
    # A folder the user works in; for one that is new see test_git_viewing.
    monkeypatch.setattr(git_service, "_opened", lambda _folder: True)
    made = Bench(tmp_path)
    yield made
    # With core.fsmonitor=true Git starts a monitor that outlives the test.
    if (made.repo / ".git" / "fsmonitor--daemon").exists():
        subprocess.run(["git", "fsmonitor--daemon", "stop"], cwd=made.repo, check=False, capture_output=True)


READS = {
    "status": lambda repo: git_service.get_status(repo),
    "status with ignored files": lambda repo: git_service.get_status(repo, include_ignored=True),
    "list of panes": lambda repo: git_service.pane_git_snapshot(repo),
    "review, not committed": lambda repo: git_service.diff_branches(repo, "", ""),
    "review, two branches": lambda repo: git_service.diff_branches(repo, "main", "other"),
    "chat, not staged": lambda repo: git_service.diff_all(repo),
    "chat, staged": lambda repo: git_service.diff_all(repo, staged=True),
    "history": lambda repo: git_service.get_log(repo),
    "history, one line of it": lambda repo: git_service.get_first_parent_log(
        repo, "other", datetime(2000, 1, 1, tzinfo=timezone.utc)),
    "history, one file": lambda repo: git_service.file_log(repo, "a.txt"),
    "history, one commit": lambda repo: git_service.show_commit(repo, git(Path(repo), "rev-parse", "HEAD").strip()),
    "stashes": lambda repo: git_service.stash_list(repo),
}


def read(name: str, repo: Path) -> Any:
    return asyncio.run(READS[name](str(repo)))


def modified(repo: Path) -> list[str]:
    status = read("status", repo)
    assert status.get("is_git_repo"), status
    return sorted(entry["path"] for entry in status["unstaged"])


#: The setting, and the plain git command that shows that it does run.
PROGRAMS = {
    "monitor": ({"core.fsmonitor": "{p}"}, ["status"]),
    "filter, clean": ({"filter.probe.clean": "{p}"}, ["status"]),
    "filter, needed": ({"filter.probe.clean": "{p}", "filter.probe.required": "true"}, ["status"]),
    "filter, process": ({"filter.probe.process": "{p}"}, ["status"]),
    "diff, for every file": ({"diff.external": "{p}"}, ["diff", "main"]),
    "diff, for a kind of file": ({"diff.probe.command": "{p}"}, ["diff", "main"]),
    "diff, as text": ({"diff.probe.textconv": "{p}"}, ["diff", "main"]),
}


@pytest.mark.parametrize("name", READS)
@pytest.mark.parametrize("kind", PROGRAMS)
def test_a_read_with_the_projects_setting(bench: Bench, kind: str, name: str) -> None:
    settings, shows_it = PROGRAMS[kind]
    program = bench.program()
    (bench.repo / "a.txt").write_text("new\n", encoding="utf-8")
    for key, value in settings.items():
        git(bench.repo, "config", key, value.format(p=program))
    bench.touch()
    subprocess.run(["git", *shows_it], cwd=bench.repo, capture_output=True)
    assert "probe" in bench.ran()  # it is a setting git acts on

    bench.touch()
    got = read(name, bench.repo)
    assert bench.ran() == []
    if name == "status":
        assert [e["path"] for e in got["unstaged"]] == ["a.txt"]
    elif name == "list of panes":
        assert got["dirty"] == 1
    elif name.startswith(("review", "chat, not")):
        assert got["ok"] and "+new" in got["diff"] or "+two" in got["diff"]
    elif name == "history":
        assert [c["message"] for c in got] == ["second", "first"]


@pytest.mark.parametrize("where", ["worktree", "included file"])
def test_the_settings_a_project_brings_in_another_way(bench: Bench, where: str) -> None:
    program = bench.program()
    if where == "worktree":
        git(bench.repo, "config", "extensions.worktreeConfig", "true")
        git(bench.repo, "config", "--worktree", "filter.probe.clean", program)
    else:
        extra = bench.repo / "extra.gitconfig"
        git(bench.repo, "config", "--file", str(extra), "filter.probe.clean", program)
        git(bench.repo, "config", "include.path", "../extra.gitconfig")
    bench.touch()
    git(bench.repo, "status")
    assert bench.ran()
    bench.touch()
    assert modified(bench.repo) == []
    assert bench.ran() == []


@pytest.mark.parametrize("driver", ["x=y", "x=y.clean", "a.b", "UPPER", "=", "ünï", "q'u", "a:b", ""])
def test_whatever_the_filter_is_called(bench: Bench, driver: str) -> None:
    program = bench.program()
    git(bench.repo, "config", f"filter.{driver}.clean", program)
    git(bench.repo, "config", f"filter.{driver}.required", "true")
    (bench.repo / ".gitattributes").write_text(f"*.txt filter={driver}\n", encoding="utf-8")
    bench.touch()
    git(bench.repo, "status")
    assert bench.ran()
    for name in READS:
        bench.touch()
        read(name, bench.repo)
        assert bench.ran() == [], name
    bench.touch()
    assert modified(bench.repo) == [".gitattributes"]


@pytest.mark.parametrize("setting", ["log.showSignature", "gpg program only"])
def test_history_with_signatures(bench: Bench, setting: str) -> None:
    git(bench.repo, "config", "gpg.program", bench.program())
    if setting == "log.showSignature":
        git(bench.repo, "config", "log.showSignature", "true")
    else:
        bench.user("log.showSignature", "true")
    raw = git(bench.repo, "cat-file", "commit", "HEAD")
    head, _, message = raw.partition("\n\n")
    signed = f"{head}\ngpgsig -----BEGIN PGP SIGNATURE-----\n \n made up\n -----END PGP SIGNATURE-----\n\n{message}"
    sha = git(bench.repo, "hash-object", "-t", "commit", "-w", "--stdin", text=signed).strip()
    git(bench.repo, "update-ref", "HEAD", sha)
    asyncio.run(git_service.get_recent_commit_messages(str(bench.repo)))
    asyncio.run(git_service.commit_file_diff(str(bench.repo), "HEAD", "a.txt"))
    assert bench.ran() == []
    git(bench.repo, "update-ref", "--create-reflog", "refs/stash", sha)
    git(bench.repo, "log")
    assert bench.ran()
    assert [c["message"] for c in read("history", bench.repo)] == ["second", "first"]
    for name in READS:
        if name.startswith(("history", "stashes")):
            read(name, bench.repo)
            assert bench.ran() == [], name


def a_hook(bench: Bench, name: str) -> None:
    hook = bench.repo / ".git" / "hooks" / name
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\nexec {bench.program(name)} < /dev/null\n", encoding="utf-8")
    hook.chmod(0o755)


def test_a_read_with_a_hook(bench: Bench) -> None:
    a_hook(bench, "post-index-change")
    bench.touch()
    git(bench.repo, "diff")
    assert bench.ran()
    for name in READS:
        bench.touch()
        read(name, bench.repo)
        assert bench.ran() == [], name


@pytest.mark.parametrize("variable", ["command", "event", "enabled"])
def test_a_hook_named_in_the_settings_is_off(bench: Bench, variable: str) -> None:
    """Asked of the options, as only the newest Git has such hooks."""
    git(bench.repo, "config", "--global", "hook.x.command", "true")
    git(bench.repo, "config", "--global", "hook.y.command", "true")
    git(bench.repo, "config", f"hook.x.{variable}", "true")
    args, _ = asyncio.run(git_read_settings.for_reading(["git", "status"], str(bench.repo), git_service._run))
    assert "hook.x.enabled=false" in args and not any(arg.startswith("hook.y.") for arg in args)


# ── the user's own settings ──────────────────────────────────────────────────

@pytest.mark.parametrize("project_too", [False, True], ids=["only the user's", "the project names another"])
def test_the_users_own_programs_still_run(bench: Bench, project_too: bool) -> None:
    mine = bench.program("mine")
    theirs = bench.program("theirs")
    (bench.repo / "a.txt").write_text("new\n", encoding="utf-8")
    for key, name in {
        "filter.probe.clean": "status", "diff.probe.textconv": "chat, not staged", "diff.external": "chat, not staged",
        "core.fsmonitor": "status",
    }.items():
        bench.user(key, mine)
        if project_too:
            git(bench.repo, "config", key, theirs)
        bench.touch()
        read(name, bench.repo)
        ran = bench.ran()
        assert "mine" in ran and "theirs" not in ran, key
        git(bench.tmp, "config", "--global", "--unset", key)
        if project_too:
            git(bench.repo, "config", "--unset", key)


@pytest.mark.parametrize("value", ["true", "false"])
def test_gits_own_monitor_is_left_as_the_project_has_it(bench: Bench, value: str) -> None:
    git(bench.repo, "config", "core.fsmonitor", value)
    args, _ = asyncio.run(git_read_settings.for_reading(["git", "status"], str(bench.repo), git_service._run))
    assert f"core.fsmonitor={value}" in args


def test_the_users_filter_where_the_project_adds_a_kind_the_user_has_not(bench: Bench) -> None:
    bench.user("filter.probe.clean", bench.program("mine"))
    bench.user("filter.probe.required", "true")
    git(bench.repo, "config", "filter.probe.process", bench.program("theirs"))
    bench.touch()
    status = read("status", bench.repo)
    assert status["is_git_repo"] and status["unstaged"] == []
    assert "theirs" not in bench.ran()


def test_what_the_user_starts_works_as_in_a_terminal(bench: Bench) -> None:
    git(bench.repo, "config", "filter.probe.clean", bench.program())
    (bench.repo / "a.txt").write_text("new\n", encoding="utf-8")
    assert asyncio.run(git_service.stage_files(str(bench.repo), ["a.txt"]))["ok"]
    assert bench.ran()
    for name in ("pre-commit", "commit-msg", "post-commit", "pre-push"):
        a_hook(bench, name)
    assert asyncio.run(git_service.commit(str(bench.repo), "third"))["ok"]
    assert [name for name in bench.ran() if name != "probe"] == ["pre-commit", "commit-msg", "post-commit"]
    git(bench.tmp, "init", "-q", "--bare", "remote.git")
    git(bench.repo, "remote", "add", "origin", str(bench.tmp / "remote.git"))
    pushed = asyncio.run(git_service.push_set_upstream(str(bench.repo), "other", "origin"))
    assert pushed["ok"], pushed
    assert "pre-push" in bench.ran()


def test_settings_in_the_users_environment_are_kept(bench: Bench, monkeypatch) -> None:
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "filter.probe.clean")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", bench.program("mine"))
    git(bench.repo, "config", "filter.probe.clean", bench.program("theirs"))
    bench.touch()
    modified(bench.repo)
    assert bench.ran() == ["mine"]


# ── Guard's switch ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("by", ["Guard", "its own switch"])
def test_with_guard_off_a_read_is_the_plain_command(bench: Bench, monkeypatch, by: str) -> None:
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: by != "Guard")
    monkeypatch.setattr(guard_runtime, "switched_off", lambda name: name == "git" and by != "Guard")
    (bench.repo / "a.txt").write_text("new\n", encoding="utf-8")
    for settings, _ in PROGRAMS.values():
        for key, value in settings.items():
            git(bench.repo, "config", key, value.format(p=bench.program()))
        bench.touch()
        read("status", bench.repo), read("chat, not staged", bench.repo)
        assert "probe" in bench.ran(), settings
        for key in settings:
            git(bench.repo, "config", "--unset", key)
    a_hook(bench, "post-index-change")
    bench.touch()
    git(bench.repo, "add", "a.txt")
    bench.ran()
    bench.touch()
    read("chat, not staged", bench.repo)
    assert bench.ran() == ["post-index-change"]
    plain = ["git", "--no-optional-locks", "status", "--porcelain"]
    assert asyncio.run(git_read_settings.for_reading(plain, str(bench.repo), git_service._run)) == (plain, dict(os.environ))


@pytest.mark.parametrize("state", [None, True])
def test_a_switch_that_is_on_or_not_read_yet_counts_as_on(monkeypatch, state) -> None:
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: state)
    assert git_read_settings.on()


@pytest.mark.parametrize("master", [True, False, None])
@pytest.mark.parametrize("own", [True, False, None])
@pytest.mark.parametrize("a_review", [True, False])
def test_the_two_switches_together(tmp_path: Path, monkeypatch, master: bool | None, own: bool | None, a_review: bool) -> None:
    """None: not read yet, which counts as on. Guard off is off for a review too."""
    store = GuardStore(Database(tmp_path / "navide.db"))
    store.set_enabled(master is True)
    store.set_switch("git", own is True)
    store._invalidate(**({"_enabled_cache": None} if master is None else {}),
                      **({"_switch_git_cache": None} if own is None else {}))
    monkeypatch.setattr(guard_runtime, "_store", store)
    monkeypatch.setattr(guard_runtime, "master_cached", store.master_cached)
    with git_read_settings.for_a_review(a_review):
        assert git_read_settings.on() is (master is not False and (a_review or own is not False))


# ── two tools that write their filter into the project ───────────────────────

LFS = {"clean": "git-lfs clean -- %f", "smudge": "git-lfs smudge -- %f", "required": "true"}
CRYPT = {"clean": '"git-crypt" clean', "smudge": '"git-crypt" smudge', "required": "true"}


def install(bench: Bench, monkeypatch, tool: str, folder: Path | None = None) -> None:
    folder = folder or bench.tmp / "bin"
    folder.mkdir(exist_ok=True)
    bench.program(tool, folder)
    monkeypatch.setenv("PATH", str(folder) + os.pathsep + os.environ["PATH"])


def use(bench: Bench, tool: str, settings: dict[str, str]) -> None:
    name = {"git-lfs": "lfs"}.get(tool, tool)
    for variable, value in settings.items():
        git(bench.repo, "config", f"filter.{name}.{variable}", value)
    (bench.repo / ".git" / "info" / "attributes").write_text(f"*.txt filter={name}\n", encoding="utf-8")


posix_only = pytest.mark.skipif(os.name == "nt", reason="the stand-in for the tool is a shell script")


@posix_only
@pytest.mark.parametrize(("tool", "settings"), [("git-lfs", LFS), ("git-crypt", CRYPT)])
def test_a_known_tool_set_up_in_the_project_still_runs(bench: Bench, monkeypatch, tool: str, settings) -> None:
    install(bench, monkeypatch, tool)
    use(bench, tool, settings)
    bench.touch()
    assert modified(bench.repo) == []
    assert bench.ran() == [tool]


@posix_only
@pytest.mark.parametrize("tool", ["git-lfs", "git-crypt"])
@pytest.mark.parametrize("change", [
    "{} ", " {}", "{} x", "{};{p}", "{p};{}", "{} | {p}", "$({p});{}", "./{}", "/usr/bin/env {}", "{}\n{p}", "X=1 {}",
])
def test_a_known_tool_in_another_wording(bench: Bench, monkeypatch, tool: str, change: str) -> None:
    install(bench, monkeypatch, tool)
    program = bench.program()
    whole = {"git-lfs": LFS, "git-crypt": CRYPT}[tool]
    use(bench, tool, {"clean": change.replace("{p}", program).replace("{}", whole["clean"])})
    bench.touch()
    modified(bench.repo)
    assert bench.ran() == []


@posix_only
@pytest.mark.parametrize(("tool", "settings"), [("git-lfs", LFS), ("git-crypt", CRYPT)])
@pytest.mark.parametrize("where", ["", "tools", ".git"])
def test_a_known_tool_found_in_another_place(
    bench: Bench, monkeypatch, tool: str, settings, where: str
) -> None:
    install(bench, monkeypatch, tool, bench.repo / where)
    use(bench, tool, settings)
    bench.touch()
    modified(bench.repo)
    assert bench.ran() == []


@posix_only
@pytest.mark.parametrize("set_up_by", ["project", "user"])
def test_git_lfs_with_an_extension(bench: Bench, monkeypatch, set_up_by: str) -> None:
    """Git LFS starts such an extension itself. This holds only that git-lfs is
    not started then; the real tool is not part of this test."""
    install(bench, monkeypatch, "git-lfs")
    use(bench, "git-lfs", LFS if set_up_by == "project" else {})
    if set_up_by == "user":
        for variable, value in LFS.items():
            bench.user(f"filter.lfs.{variable}", value)
    bench.touch()
    modified(bench.repo)
    assert bench.ran() == ["git-lfs"]
    git(bench.repo, "config", "lfs.extension.more.clean", bench.program())
    bench.touch()
    modified(bench.repo)
    assert bench.ran() == []


# ── repositories inside the repository ───────────────────────────────────────

def not_looked(repo: Path) -> list[str]:
    return read("status", repo).get("not_looked", [])


def with_inner(bench: Bench, registered: bool = True, outer: Path | None = None) -> Path:
    outer = outer or bench.repo
    inner = outer / "inner"
    if registered:
        source = a_repository(bench.tmp / f"source-{outer.name}")
        git(outer, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(source), "inner")
        git(inner, "config", "user.name", "Test")
        git(inner, "config", "user.email", "test@example.invalid")
    else:
        a_repository(inner)
        git(outer, "add", "inner")
    git(outer, "commit", "-q", "-m", "inner")
    return inner


@pytest.mark.parametrize("registered", [True, False])
def test_changes_in_an_ordinary_inner_repository_are_shown(bench: Bench, registered: bool) -> None:
    inner = with_inner(bench, registered)
    assert modified(bench.repo) == []
    (inner / "a.txt").write_text("changed inside\n", encoding="utf-8")
    assert modified(bench.repo) == ["inner"]
    assert read("list of panes", bench.repo)["dirty"] == 1
    assert "-dirty" in read("chat, not staged", bench.repo)["diff"]


@pytest.mark.parametrize("registered", [True, False])
@pytest.mark.parametrize("how", ["filter", "included", "monitor", "textconv"])
def test_an_inner_repository_with_its_own_settings(bench: Bench, registered: bool, how: str) -> None:
    inner = with_inner(bench, registered)
    program = bench.program()
    if how == "filter":
        git(inner, "config", "filter.probe.clean", program)
    elif how == "included":
        extra = bench.tmp / "extra.gitconfig"
        git(inner, "config", "--file", str(extra), "filter.probe.clean", program)
        git(inner, "config", "include.path", str(extra))
    elif how == "monitor":
        git(inner, "config", "core.fsmonitor", program)
    else:
        git(inner, "config", "diff.probe.textconv", program)
        git(bench.repo, "config", "diff.submodule", "diff")
        (inner / "a.txt").write_text("three\n", encoding="utf-8")
        git(inner, "commit", "-q", "-a", "-m", "third")
        bench.ran()
    bench.touch(inner / "a.txt")
    subprocess.run(["git", "diff" if how == "textconv" else "status"], cwd=bench.repo, capture_output=True)
    assert bench.ran()
    for name in READS:
        bench.touch(inner / "a.txt")
        read(name, bench.repo)
        assert bench.ran() == [], name


def test_an_inner_repository_with_a_hook(bench: Bench) -> None:
    """Whether or not this version of Git runs it there."""
    inner = with_inner(bench, registered=False)
    hook = inner / ".git" / "hooks" / "post-index-change"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\nexec {bench.program()} < /dev/null\n", encoding="utf-8")
    hook.chmod(0o755)
    for name in READS:
        bench.touch(inner / "a.txt")
        read(name, bench.repo)
        assert bench.ran() == [], name


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no such file on this system")
def test_an_inner_git_file_that_is_no_file(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / ".git")
    assert git_read_settings._git_dir_of(tmp_path) is None


def test_what_is_shown_beside_such_an_inner_repository(bench: Bench) -> None:
    inner = with_inner(bench)
    other = a_repository(bench.repo / "second")
    git(bench.repo, "add", "second")
    git(bench.repo, "commit", "-q", "-m", "second")
    (inner / "a.txt").write_text("changed inside\n", encoding="utf-8")
    (other / "a.txt").write_text("changed inside\n", encoding="utf-8")
    assert modified(bench.repo) == ["inner", "second"] and not_looked(bench.repo) == []
    git(inner, "config", "filter.probe.clean", bench.program())
    # Only that one, which .gitmodules has a name for.
    assert modified(bench.repo) == ["second"] and not_looked(bench.repo) == ["inner"]
    git(inner, "config", "--unset", "filter.probe.clean")
    git(other, "config", "filter.probe.clean", bench.program())
    # This one has none, so Git cannot be told about it alone: none is looked into.
    assert modified(bench.repo) == [] and not_looked(bench.repo) == ["inner", "second"]
    git(other, "-c", "filter.probe.clean=cat", "commit", "-q", "-a", "-m", "third")
    assert modified(bench.repo) == ["second"]  # another version of it is still shown


@pytest.mark.parametrize(("folder", "taken_for"), [("elsewhere ", "elsewhere"), ("else\rwhere", "else\nwhere")])
def test_an_inner_repository_in_an_oddly_named_folder(bench: Bench, folder: str, taken_for: str) -> None:
    """The .git file is read as Git reads it."""
    inner = with_inner(bench, registered=False)
    shutil.copytree(inner / ".git", bench.tmp / taken_for)
    (inner / ".git").rename(bench.tmp / folder)
    (inner / ".git").write_bytes(f"gitdir: {bench.tmp}/{folder}\n".encode())
    git(inner, "config", "filter.x.clean", bench.program())
    (inner / ".gitattributes").write_text("*.txt filter=x\n", encoding="utf-8")
    os.utime(inner / "a.txt", (1, 1))
    git(bench.repo, "status")
    assert bench.ran()
    for name in ("status", "review, not committed", "chat, not staged", "list of panes"):
        os.utime(inner / "a.txt", (2, 2))
        read(name, bench.repo)
        assert bench.ran() == [], name


def test_an_inner_repository_that_works_in_another_folder(bench: Bench) -> None:
    inner = with_inner(bench, registered=False)
    away = bench.tmp / "away"
    away.mkdir()
    deep = with_inner(bench, registered=False, outer=inner)
    (inner / "a.txt").rename(away / "a.txt")
    deep.rename(away / "inner")
    deep = away / "inner"
    git(deep, "config", "filter.x.clean", bench.program())
    (deep / ".gitattributes").write_text("*.txt filter=x\n", encoding="utf-8")
    git(inner, "config", "core.worktree", str(away))
    os.utime(deep / "a.txt", (1, 1))
    git(bench.repo, "status")
    assert bench.ran()
    for name in ("status", "review, not committed", "chat, not staged", "list of panes"):
        os.utime(deep / "a.txt", (2, 2))
        read(name, bench.repo)
        assert bench.ran() == [], name


def test_a_folder_with_an_empty_git_directory(bench: Bench) -> None:
    """Git passes it by and takes the repository further up."""
    inner = with_inner(bench, registered=False)
    git(inner, "config", "filter.x.clean", bench.program())
    (inner / ".gitattributes").write_text("*.txt filter=x\n", encoding="utf-8")
    here = bench.repo / "here"
    (here / ".git").mkdir(parents=True)
    os.utime(inner / "a.txt", (1, 1))
    git(here, "status")
    assert bench.ran()
    for name in ("status", "review, not committed", "chat, not staged", "list of panes"):
        os.utime(inner / "a.txt", (2, 2))
        read(name, here)
        assert bench.ran() == [], name


def test_an_inner_repository_further_in(bench: Bench) -> None:
    inner = with_inner(bench)
    deepest = with_inner(bench, outer=inner)
    git(bench.repo, "commit", "-q", "-a", "-m", "both")
    assert modified(bench.repo) == []
    git(deepest, "config", "filter.probe.clean", bench.program())
    bench.touch(deepest / "a.txt")
    git(bench.repo, "status")
    assert bench.ran()
    bench.touch(deepest / "a.txt")
    modified(bench.repo)
    assert bench.ran() == []


def test_the_number_of_inner_repositories_does_not_matter(bench: Bench) -> None:
    """Hundreds of plain ones: each is looked into, and staging is as ever."""
    links = [f"many/{n:03}" for n in range(230)]
    first = a_repository(bench.repo / links[0])
    head = git(first, "rev-parse", "HEAD").strip()
    for link in links[1:]:
        shutil.copytree(first, bench.repo / link)
    git(bench.repo, "update-index", "--add", "--index-info", text="".join(f"160000 {head} 0\t{link}\n" for link in links))
    (bench.repo / ".gitmodules").write_text(
        "".join(f'[submodule "{link}"]\n\tpath = {link}\n' for link in links), encoding="utf-8")
    (bench.repo / links[7] / "a.txt").write_text("changed inside\n", encoding="utf-8")
    assert modified(bench.repo) == [links[7]] and not_looked(bench.repo) == []
    git(bench.repo / links[9], "config", "filter.probe.clean", bench.program())
    assert not_looked(bench.repo) == [links[9]]
    assert asyncio.run(git_service.stage_all(str(bench.repo)))["ok"]


def with_several(bench: Bench, links: list[str]) -> None:
    for link in links:
        a_repository(bench.repo / link)
    git(bench.repo, "add", *links)
    (bench.repo / ".gitmodules").write_text(
        "".join(f'[submodule "{link}"]\n\tpath = {link}\n' for link in links), encoding="utf-8")
    git(bench.repo, "add", ".gitmodules")
    git(bench.repo, "commit", "-q", "-m", "several")


def slow_to_tell(monkeypatch, folder: Path, seconds: float) -> None:
    looking = git_read_settings._own_settings

    async def slowly(git_dir: Path, *rest):
        if git_dir.is_relative_to(folder):
            await asyncio.sleep(seconds)
        return await looking(git_dir, *rest)

    monkeypatch.setattr(git_read_settings, "_own_settings", slowly)


def test_those_not_reached_in_time_are_not_looked_into(bench: Bench, monkeypatch) -> None:
    links = ["m1", "m2", "m3", "m4"]
    with_several(bench, links)
    for link in links:
        (bench.repo / link / "a.txt").write_text("new\n", encoding="utf-8")
    git(bench.repo / "m3", "config", "filter.probe.clean", bench.program())
    # One at a time: the second takes too long, and those after it are not reached.
    slow_to_tell(monkeypatch, bench.repo.resolve() / "m2", 3)
    monkeypatch.setattr(git_read_settings, "_LOOKED_AT_ONCE", 1)
    monkeypatch.setattr(git_read_settings, "LOOK_THROUGH_SECONDS", 2.0)
    (bench.repo / "b.txt").write_text("changed outside\n", encoding="utf-8")
    bench.ran()
    status = asyncio.run(git_service.get_status(str(bench.repo)))
    assert status["not_looked"] == ["m3", "m4"] and not bench.ran()
    assert modified(bench.repo) == ["m1", "m2"]
    assert "b.txt" in str(status)
    assert asyncio.run(git_service.stage_all(str(bench.repo)))["ok"] and not bench.ran()
    assert git(bench.repo, "diff", "--cached", "--name-only").split() == ["b.txt"]

    # With Guard off nothing is checked, nor timed.
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: False)
    monkeypatch.setattr(git_read_settings, "_look_through", None)
    status = asyncio.run(git_service.get_status(str(bench.repo)))
    assert "not_looked" not in status and bench.ran()


@pytest.mark.parametrize("note", ["", '[custom "a b\\"c"]\n\tnote = "x"\n[core]\n\tabbrev = 9 ; mine\n'])
def test_each_read_goes_on_where_the_last_one_ended(bench: Bench, monkeypatch, note: str) -> None:
    links = [f"m{number}" for number in range(6)]
    with_several(bench, links)
    if note:
        monkeypatch.setitem(git_read_settings._STARTS_NOTHING, "custom", frozenset({"note"}))
        for number, link in enumerate(links):
            with open(bench.repo / link / ".git" / "config", "a", encoding="utf-8") as config:
                config.write(note + f"# {number}\n")
    running = git_service._run

    async def slowly(args, *rest, **named):
        if "ls-files" in args or "--file" in args and ".gitmodules" not in str(args):
            await asyncio.sleep(0.6)
        return await running(args, *rest, **named)

    monkeypatch.setattr(git_service, "_run", slowly)
    monkeypatch.setattr(git_read_settings, "_LOOKED_AT_ONCE", 1)
    monkeypatch.setattr(git_read_settings, "LOOK_THROUGH_SECONDS", 1.0)
    left = [len(not_looked(bench.repo)) for _ in range(8)]
    assert left[0] > 0 and left[-1] == 0 and left == sorted(left, reverse=True), left


def test_one_project_does_not_wait_for_another(bench: Bench, monkeypatch) -> None:
    with_several(bench, [f"m{number}" for number in range(6)])
    other = a_repository(bench.tmp / "elsewhere")
    (other / "a.txt").write_text("changed\n", encoding="utf-8")
    slow_to_tell(monkeypatch, bench.repo.resolve(), 20)

    async def both() -> None:
        long_one = asyncio.create_task(git_service.get_status(str(bench.repo)))
        await asyncio.sleep(1)
        status = await git_service.get_status(str(other))
        added = await git_service.stage_all(str(other))
        assert [one["path"] for one in status["unstaged"]] == ["a.txt"] and added["ok"]
        assert not long_one.done()
        long_one.cancel()
        await asyncio.gather(long_one, return_exceptions=True)

    asyncio.run(both())


def test_one_not_reached_in_time_is_looked_into_the_next_time(bench: Bench, monkeypatch) -> None:
    inner = with_inner(bench)
    (inner / "a.txt").write_text("changed inside\n", encoding="utf-8")
    monkeypatch.setattr(git_read_settings, "LOOK_THROUGH_SECONDS", -1.0)
    assert modified(bench.repo) == [] and not_looked(bench.repo) == ["inner"]
    monkeypatch.setattr(git_read_settings, "LOOK_THROUGH_SECONDS", 600.0)
    assert modified(bench.repo) == ["inner"] and not_looked(bench.repo) == []


def test_every_read_of_the_folder_names_what_it_did_not_look_into(bench: Bench) -> None:
    inner = with_inner(bench)
    (inner / "a.txt").write_text("changed inside\n", encoding="utf-8")
    for name in ("status", "review, not committed", "chat, not staged"):
        assert "not_looked" not in read(name, bench.repo), name
    assert "notLooked" not in read("list of panes", bench.repo)
    git(inner, "config", "filter.probe.clean", bench.program())
    for name in ("status", "review, not committed", "chat, not staged"):
        assert read(name, bench.repo)["not_looked"] == ["inner"], name
    panes = read("list of panes", bench.repo)
    assert (panes["dirty"], panes["notLooked"]) == (0, ["inner"])
    git(bench.repo, "branch", "before", "HEAD~1")
    # Two commits, or what is staged, have nothing in the folder to miss.
    staged = asyncio.run(git_service.diff_all(str(bench.repo), True))
    between = asyncio.run(git_service.diff_branches(str(bench.repo), "before", "HEAD"))
    assert staged["ok"] and between["ok"] and "not_looked" not in staged and "not_looked" not in between


def test_one_that_is_never_to_be_shown_stays_hidden(bench: Bench) -> None:
    inner = with_inner(bench)
    git(inner, "config", "filter.probe.clean", bench.program())
    git(inner, "commit", "-q", "--allow-empty", "-m", "third")
    assert modified(bench.repo) == ["inner"]
    git(bench.repo, "config", "submodule.inner.ignore", "all")
    assert modified(bench.repo) == []


def test_with_guard_off_every_inner_repository_is_looked_into(bench: Bench, monkeypatch) -> None:
    inner = with_inner(bench)
    git(inner, "config", "filter.probe.clean", bench.program())
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: False)
    (inner / "a.txt").write_text("changed inside\n", encoding="utf-8")
    assert modified(bench.repo) == ["inner"] and not_looked(bench.repo) == []


@pytest.mark.parametrize("change", ["two names", "no name", "linked file", "includes", "path given", "odd name", "in conflict"])
def test_an_inner_repository_git_cannot_be_told_about_alone(bench: Bench, change: str) -> None:
    inner = with_inner(bench)
    second = a_repository(bench.repo / "second")
    git(bench.repo, "add", "second")
    git(bench.repo, "commit", "-q", "-m", "second")
    modules = bench.repo / ".gitmodules"
    if change == "two names":
        git(bench.repo, "config", "--file", ".gitmodules", "submodule.other.path", "inner")
    elif change == "no name":
        modules.unlink()
    elif change == "linked file":
        modules.rename(bench.tmp / "modules")
        modules.symlink_to(bench.tmp / "modules")
    elif change == "includes":
        modules.write_text(f"[include]\n\tpath = {bench.tmp}/modules\n", encoding="utf-8")
        (bench.tmp / "modules").write_text('[submodule "inner"]\n\tpath = inner\n', encoding="utf-8")
    elif change == "path given":
        git(bench.repo, "config", "submodule.other.path", "inner")
    elif change == "in conflict":
        name = git(bench.repo, "rev-parse", ":.gitmodules").strip()
        git(bench.repo, "update-index", "--force-remove", ".gitmodules")
        git(bench.repo, "update-index", "--index-info", text="".join(f"100644 {name} {n}\t.gitmodules\n" for n in (1, 2, 3)))
    else:
        modules.write_text('[submodule "../inner"]\n\tpath = inner\n', encoding="utf-8")
    git(inner, "config", "filter.x.clean", bench.program())
    (inner / ".gitattributes").write_text("*.txt filter=x\n", encoding="utf-8")
    (second / "a.txt").write_text("changed inside\n", encoding="utf-8")
    bench.touch(inner / "a.txt")
    git(bench.repo, "status")
    assert bench.ran()
    for name in ("status", "review, not committed", "chat, not staged", "list of panes"):
        bench.touch(inner / "a.txt")
        read(name, bench.repo)
        assert bench.ran() == [], name
    assert "second" not in modified(bench.repo) and not_looked(bench.repo) == ["inner", "second"]


@pytest.mark.parametrize("name", ["status", "review, not committed", "chat, not staged", "list of panes"])
def test_only_one_that_was_left_out_along_with_another_has_changes(bench: Bench, name: str) -> None:
    """No place may take that for nothing changed: it is named, too."""
    first, second = a_repository(bench.repo / "first"), a_repository(bench.repo / "second")
    git(bench.repo, "add", "first", "second")
    git(bench.repo, "commit", "-q", "-m", "both, without .gitmodules")
    git(second, "config", "filter.probe.clean", bench.program())
    assert read(name, bench.repo)["notLooked" if name == "list of panes" else "not_looked"] == ["first", "second"]
    (first / "a.txt").write_text("changed inside\n", encoding="utf-8")
    answer = read(name, bench.repo)
    left_out = answer["notLooked" if name == "list of panes" else "not_looked"]
    assert left_out == ["first", "second"]
    if "diff" in answer:
        from agent_team_backend.channels import notices

        assert answer["diff"] == "" and "first" in notices.nothing_to_show("en-US", [], left_out)
    elif name == "status":
        assert answer["unstaged"] == []


@posix_only
@pytest.mark.parametrize("how", ["as installed", "added to", "in the project", "not installed", "outer differs"])
def test_git_lfs_in_an_inner_repository(bench: Bench, monkeypatch, how: str) -> None:
    """Looked into only with the very lines Git LFS writes, and the program the user installed."""
    inner = with_inner(bench)
    if how != "not installed":
        install(bench, monkeypatch, "git-lfs", inner if how == "in the project" else None)
    for variable, value in LFS.items():
        git(inner, "config", f"filter.lfs.{variable}", value + " --x" if (how, variable) == ("added to", "clean") else value)
    if how == "outer differs":
        git(bench.repo, "config", "filter.lfs.clean", bench.program("theirs"))
    (inner / ".gitattributes").write_text("*.txt filter=lfs\n", encoding="utf-8")
    looked = how == "as installed"
    for name in ("status", "review, not committed", "chat, not staged", "list of panes"):
        bench.touch(inner / "a.txt")
        read(name, bench.repo)
        assert bench.ran() == (["git-lfs"] if looked else []), name
    (inner / "a.txt").write_text("changed inside\n", encoding="utf-8")
    assert modified(bench.repo) == (["inner"] if looked else [])
    assert not_looked(bench.repo) == ([] if looked else ["inner"])


@pytest.mark.parametrize(("text", "plain"), [
    ('[core]\n\tworktree = ../../../inner\n[remote "origin"]\n\turl = x\n[branch "filter-diff"]\n\tmerge = y\n', True),
    ('[core] worktree = ../../../other\n', False),
    ('[core]\n\tworktree = "../../../other"\n', False),
    ('[core]\n\tworktree\n', False),
    ('[extensions]\n\tworktreeConfig = false\n', True),
    ('[core]\n\tx = y\rworktree = z\n', False),
    ('[core]\n\tworktree = ../../../inner\r\r\n', True),  # Git takes no notice of them either
    ('[core]\n\tworktree = ../../../inner\u00a0\n', False),
    ('[core]\n\tworktree = ../../../inner\x0b\n', False),
    ('[core]\n\tworktree =\u2003../../../inner\n', False),
    ('[user]\n\tname = Ünï 名\n', True),
    ('[user]\n\tname = "A # B" ; note\n', True),
    ('[lfs]\n\trepositoryformatversion = 0\n[lfs "https://example.invalid"]\n\taccess = basic\n', True),
    ('[submodule "a \\"b\\""]\n\tactive = true\n\turl = x\n', True),
    ('[submodule "a"]\n\tupdate = !x\n', False),
    ('[filter "x"]\n\tclean = x\n', False),
    ('[Filter.x]\n\tclean = x\n', False),
    ('[core] [FILTER "x"] clean = x\n', False),
    ('[diff "x"]\n\ttextconv = x\n', False),
    ('[diff "x"]\n\txfuncname = x\n', True),
    ('[diff]\n\texternal = x\n', False),
    ('[core]\n\tsshCommand = x\n', False),
    ('[credential]\n\thelper = x\n', False),
    ('[alias]\n\tst = status\n', False),
    ('[remote "x"]\n\tuploadpack = x\n', False),
    ('[unheard]\n\tof = x\n', False),
    ('[core]\n\tunheardOf = x\n', False),
    ('[include]\n\tpath = x\n', False),
    ('[includeIf "gitdir:/"]\n\tpath = x\n', False),
    ('[lfs "extension.x"]\n\tclean = x\n', False),
    ('[hook "x"]\n\tcommand = x\n', False),
    ('[core\n', False),
])
def test_the_settings_of_an_inner_repository(tmp_path: Path, text: str, plain: bool) -> None:
    git_dir, folder = tmp_path / "top/.git/modules/inner", tmp_path / "top/inner"
    git_dir.mkdir(parents=True), folder.mkdir()
    (git_dir / "config").write_bytes(text.encode())
    entries = asyncio.run(git_read_settings._own_settings(git_dir, git_service._run, str(tmp_path), git_read_settings.reading_env()))
    assert (entries is not None and all(git_read_settings._starts_nothing(e, git_dir, folder, by_hand=False) for e in entries)) is plain


def test_simple_settings_are_read_as_git_reads_them(bench: Bench) -> None:
    text = (bench.repo / ".git" / "config").read_text(encoding="utf-8") + (
        '[remote "a.b C"]\n\turl = one two \n\tFetch = +x:y\n[Core]\n\tbare = false\n')
    (bench.tmp / "settings").write_text(text, encoding="utf-8")
    out = subprocess.run(["git", "config", "--file", str(bench.tmp / "settings"), "--list", "-z"], capture_output=True, text=True, check=True).stdout
    simple = git_read_settings._simple_settings(text)
    assert simple == [git_read_settings._entry("local", item) for item in out.split("\0")[:-1]]


def test_the_settings_that_may_start_a_program(bench: Bench) -> None:
    theirs = bench.program("theirs")
    for key, value in {
        "log.date": "iso", "format.pretty": "oneline", "grep.patternType": "perl", "pack.threads": "4",
        "advice.anyHint": "false", "pretty.mine": "%h", "color.diff.meta": "blue", "core.packedGitLimit": "1m",
        "unheard.yes": "true", "pager.log": "false", "filter.probe.required": "true", "core.fsmonitor": "true",
    }.items():
        git(bench.repo, "config", key, value)
    assert set(programs(bench.repo)) == {"filter.probe.required", "core.fsmonitor"} and programs(bench.repo)["filter.probe.required"] == "true"
    asked = {
        "filter.probe.clean": theirs, "merge.probe.driver": theirs, "diff.probe.textconv": theirs, "diff.external": theirs,
        "core.sshCommand": theirs, "core.hooksPath": theirs, "core.fsmonitor": theirs, "gpg.program": theirs, "unheard.of": "x", "alias.st": "true",
    }
    for key, value in asked.items():
        git(bench.repo, "config", key, value)
    assert programs(bench.repo) == {**{key.lower(): None for key in asked}, "filter.probe.required": "false"}
    bench.user("merge.probe.driver", "mine")
    assert programs(bench.repo)["merge.probe.driver"] == "mine"


@posix_only
@pytest.mark.parametrize("where", ["elsewhere", "in the project", "in the one around"])
def test_the_program_of_a_known_tool_is_the_users(bench: Bench, monkeypatch, where: str) -> None:
    inner = with_inner(bench)
    for variable, value in LFS.items():
        git(inner, "config", f"filter.lfs.{variable}", value)
    install(bench, monkeypatch, "git-lfs", {"in the project": inner / "bin", "in the one around": bench.repo / "bin"}.get(where))
    found = programs(inner)
    if where == "elsewhere":
        assert found["filter.lfs.clean"].endswith("/git-lfs clean -- %f") and found["filter.lfs.required"] == "true"
    else:
        assert found == {"filter.lfs.clean": None, "filter.lfs.smudge": None, "filter.lfs.required": "false"}


def programs(repo: Path) -> dict[str, str | None]:
    return asyncio.run(git_read_settings.project_programs(str(repo), git_service._run))


def test_git_for_windows_brings_programs_along() -> None:
    from agent_team_backend.osplat import _darwin, _linux, _windows

    assert _darwin.paths.git_program_dirs("/g") == _linux.paths.git_program_dirs("/g") == ["/g"]
    assert _windows.paths.git_program_dirs("/g") == ["/g", os.path.join("/g", "..", "..", "bin")]


def test_names_are_shown_as_one_line_and_a_few() -> None:
    assert git_read_settings.names_shown(["a\n\x1b[31mb\u202ec", "d"]) == "a??[31mb?c, d"
    assert git_read_settings.names_shown("abcdefg") == "a, b, c, d, e (+2)"
    secret = "ghp_" + "a1B2" * 9
    assert secret not in git_read_settings.names_shown([secret])


# ── what the user starts, beside an inner repository like that ───────────────

def _dirty(bench: Bench, inner: Path) -> None:
    (inner / "a.txt").write_text("new\n", encoding="utf-8")


def _commit_inside(inner: Path) -> None:
    git(inner, "-c", "filter.probe.clean=cat", "commit", "-q", "--allow-empty", "-a", "-m", "third")


def _new_version(bench: Bench, inner: Path) -> None:
    _dirty(bench, inner)
    _commit_inside(inner)


def _new_version_and_dirty(bench: Bench, inner: Path) -> None:
    _new_version(bench, inner)
    (inner / "a.txt").write_text("own\n", encoding="utf-8")


def _deleted(bench: Bench, inner: Path) -> None:
    shutil.rmtree(inner)


def _emptied(bench: Bench, inner: Path) -> None:
    shutil.rmtree(inner)
    inner.mkdir()


def _just_added(bench: Bench, inner: Path) -> None:
    new = a_repository(bench.repo / "new")
    git(new, "config", "filter.probe.clean", bench.program())
    _dirty(bench, new), _dirty(bench, inner)


def _ignored(how: str) -> Any:
    def change(bench: Bench, inner: Path) -> None:
        git(bench.repo, "config", "submodule.inner.ignore", how)
        _dirty(bench, inner)
    return change


def _ignored_with_a_new_version(bench: Bench, inner: Path) -> None:
    git(bench.repo, "config", "--file", ".gitmodules", "submodule.inner.ignore", "all")
    _new_version(bench, inner)


def _in_conflict(bench: Bench, inner: Path) -> None:
    _dirty(bench, inner)
    version = git(inner, "rev-parse", "HEAD").strip()
    git(bench.repo, "update-index", "--force-remove", "inner")
    git(bench.repo, "update-index", "--index-info", text="".join(f"160000 {version} {n}\tinner\n" for n in (1, 2, 3)))


def _no_commit(bench: Bench, inner: Path) -> None:
    git(inner, "checkout", "-q", "--orphan", "fresh")


def _no_commit_and_empty(bench: Bench, inner: Path) -> None:
    _no_commit(bench, inner)
    git(inner, "rm", "-q", "-r", "-f", ".")


def _no_commit_and_a_new_file(bench: Bench, inner: Path) -> None:
    _no_commit_and_empty(bench, inner)
    (inner / "a.txt").write_text("new\n", encoding="utf-8")


def _both(first: Any, then: Any) -> Any:
    def change(bench: Bench, inner: Path) -> None:
        first(bench, inner)
        then(bench, inner)
    return change


def _no_version_told(bench: Bench, inner: Path) -> None:
    _dirty(bench, inner)
    (inner_git_dir(inner) / "HEAD").write_text("nothing\n", encoding="utf-8")


def _no_name(bench: Bench, inner: Path) -> None:
    git(bench.repo, "rm", "-q", "--cached", ".gitmodules")
    (bench.repo / ".gitmodules").unlink()
    _dirty(bench, inner)


def _further_in(bench: Bench, inner: Path) -> None:
    git(inner, "config", "--unset", "filter.probe.clean")
    deepest = with_inner(bench, outer=inner)
    git(bench.repo, "commit", "-q", "-a", "-m", "both")
    git(deepest, "config", "filter.probe.clean", bench.program())
    _dirty(bench, deepest)


def _some_staged(bench: Bench, inner: Path) -> None:
    (bench.repo / "staged.txt").write_text("s\n", encoding="utf-8")
    git(bench.repo, "add", "staged.txt")
    _dirty(bench, inner)


def _unreadable(bench: Bench, inner: Path) -> None:
    _dirty(bench, inner)
    with (inner_git_dir(inner) / "config").open("a", encoding="utf-8") as file:
        file.write("[x")


def inner_git_dir(inner: Path) -> Path:
    found = git_read_settings._git_dir_of(inner)
    assert found
    return found


SCENES: dict[str, Any] = {
    "changed inside": _dirty, "new version": _new_version, "new version, changed inside": _new_version_and_dirty,
    "deleted": _deleted, "emptied": _emptied, "another just added": _just_added,
    "ignored": _ignored("all"), "ignored when changed": _ignored("dirty"), "never ignored": _ignored("none"),
    "ignored, new version": _ignored_with_a_new_version, "in conflict": _in_conflict, "no commit": _no_commit,
    "no commit, empty": _no_commit_and_empty, "no commit, a new file": _no_commit_and_a_new_file,
    "no commit, in conflict": _both(_in_conflict, _no_commit),
    "empty, in conflict": _both(_in_conflict, _no_commit_and_empty), "no version told": _no_version_told,
    "no name": _no_name, "further in": _further_in, "some staged": _some_staged, "unreadable": _unreadable,
}
STARTED = {
    "all": lambda repo: git_service.stage_all(repo),
    "one file": lambda repo: git_service.stage_files(repo, ["b.txt"]),
    "only it": lambda repo: git_service.stage_files(repo, ["inner"]),
    "it and a file": lambda repo: git_service.stage_files(repo, ["b.txt", "inner"]),
    "commit all": lambda repo: git_service.commit(repo, "all", all=True),
    "commit": lambda repo: git_service.commit(repo, "staged"),
}


def _outcome(repo: Path, start: Any) -> tuple[Any, ...]:
    """Do it, note what came of it, and put everything back."""
    index = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-path", "index").strip())
    before, head = index.read_bytes(), git(repo, "rev-parse", "HEAD").strip()
    result = asyncio.run(start(str(repo)))
    result.pop("hash", None)
    outcome = (result, git(repo, "ls-files", "--stage"), git(repo, "rev-parse", "HEAD^{tree}"))
    git(repo, "update-ref", "HEAD", head)
    index.write_bytes(before)
    return outcome


@pytest.mark.parametrize("linked", [False, True])
@pytest.mark.parametrize("scene", SCENES)
def test_staging_and_committing_come_to_the_same(bench: Bench, monkeypatch, scene: str, linked: bool) -> None:
    inner = with_inner(bench)
    if linked:
        git(bench.repo, "worktree", "add", "-q", "--detach", str(bench.tmp / "linked"))
        bench.repo = bench.tmp / "linked"
        git(bench.repo, "-c", "protocol.file.allow=always", "submodule", "update", "-q", "--init")
        inner = bench.repo / "inner"
        git(inner, "config", "user.name", "Test"), git(inner, "config", "user.email", "test@example.invalid")
    git(inner, "config", "filter.probe.clean", bench.program())
    SCENES[scene](bench, inner)
    (bench.repo / "b.txt").write_text("b\n", encoding="utf-8")
    for name, start in STARTED.items():
        for file in bench.repo.glob("**/a.txt"):
            bench.touch(file)
        bench.ran()
        ours = _outcome(bench.repo, start)
        assert bench.ran() == [], name
        with monkeypatch.context() as guard_off:
            guard_off.setattr(guard_runtime, "master_cached", lambda: False)
            theirs = _outcome(bench.repo, start)
        if name == "commit" and not ours[0]["ok"]:
            # Nothing staged: all the same but what Git says of the inner one.
            assert "commit" in ours[0]["error"] and not theirs[0]["ok"]
            ours, theirs = ours[1:], theirs[1:]
        assert ours == theirs, name


@pytest.mark.parametrize("refuses", [True, False])
def test_one_without_a_commit_is_added_as_the_git_in_use_does(bench: Bench, monkeypatch, refuses: bool) -> None:
    inner = with_inner(bench)
    git(inner, "config", "filter.probe.clean", bench.program())
    _no_commit(bench, inner)
    (bench.repo / "b.txt").write_text("b\n", encoding="utf-8")
    recorded = git(bench.repo, "ls-files", "--stage", "inner")
    bench.touch(inner / "a.txt")
    bench.ran()

    async def answer(_run: Any) -> bool:
        return refuses

    monkeypatch.setattr(git_read_settings, "_refuses_one_without_a_commit", answer)
    result = asyncio.run(git_service.stage_all(str(bench.repo)))
    assert result["ok"] is not refuses and ("'inner' does not have a commit" in result.get("error", "")) is refuses
    assert ("b.txt" in git(bench.repo, "diff", "--cached", "--name-only")) is not refuses
    assert git(bench.repo, "ls-files", "--stage", "inner") == recorded and bench.ran() == []


def test_asking_git_uses_nobodys_settings_and_leaves_nothing(bench: Bench, monkeypatch) -> None:
    made = bench.tmp / "made"
    made.mkdir()
    monkeypatch.setattr("tempfile.tempdir", str(made))
    program = bench.program()
    (bench.tmp / "attributes").write_text("* filter=probe\n", encoding="utf-8")
    for key, value in (("core.attributesFile", str(bench.tmp / "attributes")), ("filter.probe.clean", program),
                       ("core.fsmonitor", program)):
        bench.user(key, value)
    asked = []

    async def run(args: list[str], cwd: str, env: Any = None) -> Any:
        asked.append(cwd)
        return await git_service._run(args, cwd, env=env)

    answer = asyncio.run(git_read_settings._refuses_one_without_a_commit(run))
    assert len(asked) == 3 and all(Path(cwd).parent == made for cwd in asked)
    assert bench.ran() == [] and list(made.iterdir()) == []
    (bench.tmp / "attributes").unlink()
    git(bench.tmp, "config", "--global", "--unset", "core.fsmonitor")
    # Just what this Git does with the same thing in a project.
    inner = with_inner(bench)
    _no_commit(bench, inner)
    done = subprocess.run(["git", "add", "-A"], cwd=bench.repo, capture_output=True, check=False)
    assert (done.returncode != 0) is answer


def test_a_git_that_cannot_be_asked_counts_as_one_that_refuses(tmp_path: Path, monkeypatch) -> None:
    for fails_at in (1, 2, 3):
        asked = []

        async def run(args: list[str], cwd: str, env: Any = None) -> Any:
            asked.append(args)
            return (1 if len(asked) == fails_at else 0), "", ""

        assert asyncio.run(git_read_settings._refuses_one_without_a_commit(run)) is True and len(asked) == fails_at
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path / "not there"))
    assert asyncio.run(git_read_settings._refuses_one_without_a_commit(run)) is True


def test_staging_would_have_looked_into_it(bench: Bench, monkeypatch) -> None:
    inner = with_inner(bench)
    git(inner, "config", "filter.probe.clean", bench.program())
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: False)
    for start in (STARTED["all"], STARTED["only it"], STARTED["commit"]):
        bench.touch(inner / "a.txt")
        _outcome(bench.repo, start)
        assert bench.ran()


@pytest.mark.parametrize("how", ["monitor", "hooks folder", "hook"])
def test_what_a_read_answers_is_not_answered_for_the_user(bench: Bench, monkeypatch, how: str) -> None:
    """A read tells Git to do without these; what the user starts does not."""
    inner = with_inner(bench)
    hook = bench.program("post-index-change", inner_git_dir(inner) / "hooks" if how == "hook" else bench.tmp)
    if how == "monitor":
        git(inner, "config", "core.fsmonitor", hook)
    elif how == "hooks folder":
        git(inner, "config", "core.hooksPath", str(bench.tmp))
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: False)
    for name in ("all", "only it", "commit"):
        bench.touch(inner / "a.txt")
        bench.ran()
        _outcome(bench.repo, STARTED[name])
        assert bench.ran(), name
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: True)
    for name in ("all", "only it", "commit"):
        bench.touch(inner / "a.txt")
        bench.ran()
        _outcome(bench.repo, STARTED[name])
        assert bench.ran() == [], name
    assert not_looked(bench.repo) == []
    bench.touch(inner / "a.txt")
    read("status", bench.repo)
    assert bench.ran() == []


@pytest.mark.parametrize("name", ["post-index-change", "post-index-change.exe"])
def test_a_hook_by_either_name(bench: Bench, name: str) -> None:
    inner = with_inner(bench)
    (inner_git_dir(inner) / "hooks" / name).write_text("", encoding="utf-8")
    args, refused = asyncio.run(git_read_settings.for_adding(["git", "add", "-A"], str(bench.repo), git_service._run))
    assert not refused and any("exclude" in arg for arg in args)


#: What Navide does by itself around a commit.
AROUND_A_COMMIT = {
    "checks": lambda repo: git_service.check_staged(repo),
    "what it says": lambda repo: git_service.get_commit_context(repo),
    "how others read": lambda repo: git_service.get_recent_commit_messages(repo),
}
#: What the user opens to look at.
OPENED = {
    "one file": lambda repo: git_service.diff_file(repo, "a.txt"),
    "one file, staged": lambda repo: git_service.diff_file(repo, "a.txt", staged=True),
    "one file, new": lambda repo: git_service.diff_file(repo, "new.txt"),
    "one file of a commit": lambda repo: git_service.commit_file_diff(repo, "HEAD", "a.txt"),
    "line by line": lambda repo: git_service.blame_file(repo, "a.txt"),
    "line by line, changes": lambda repo: git_service.diff_blame(repo, "a.txt"),
    "two branches": lambda repo: git_service.compare_branches(repo, "main", "other"),
    "conflicts": lambda repo: git_service.list_conflicts(repo),
    "why ignored": lambda repo: git_service.check_ignore(repo, "a.txt"),
}


def _all_changed(bench: Bench) -> None:
    (bench.repo / "a.txt").write_text("staged\n", encoding="utf-8")
    git(bench.repo, "add", "a.txt")
    (bench.repo / "a.txt").write_text("working\n", encoding="utf-8")
    (bench.repo / "new.txt").write_text("new\n", encoding="utf-8")


@pytest.mark.parametrize("staged", [True, False])
@pytest.mark.parametrize("kind", PROGRAMS)
def test_around_a_commit_with_the_projects_setting(bench: Bench, monkeypatch, kind: str, staged: bool) -> None:
    _all_changed(bench)
    if not staged:
        git(bench.repo, "reset", "-q")
    for key, value in PROGRAMS[kind][0].items():
        git(bench.repo, "config", key, value.format(p=bench.program()))
    answers = {}
    for name, ask in AROUND_A_COMMIT.items():
        bench.touch()
        bench.ran()
        answers[name] = asyncio.run(ask(str(bench.repo)))
        assert bench.ran() == [], name
    changes = answers["what it says"]["changes"]
    assert [c["path"] for c in changes] == ["a.txt"] if staged else ["a.txt", "new.txt"]
    assert ("+staged" if staged else "+working") in changes[0]["diff"]
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: False)
    bench.touch()
    asyncio.run(git_service.get_commit_context(str(bench.repo)))
    if not (staged and "filter" in kind):  # what is staged went through it already
        assert bench.ran()


def test_around_a_commit_with_an_inner_repository(bench: Bench) -> None:
    inner = with_inner(bench)
    git(inner, "config", "filter.probe.clean", bench.program())
    (bench.repo / "a.txt").write_text("new\n", encoding="utf-8")
    bench.touch(inner / "a.txt")
    context = asyncio.run(git_service.get_commit_context(str(bench.repo)))
    assert [c["path"] for c in context["changes"]] == ["a.txt"]
    assert bench.ran() == []


@pytest.mark.parametrize("name", OPENED)
def test_what_is_opened_starts_no_monitor(bench: Bench, monkeypatch, name: str) -> None:
    _all_changed(bench)
    git(bench.repo, "config", "core.fsmonitor", bench.program())
    bench.touch()
    bench.ran()
    got = asyncio.run(OPENED[name](str(bench.repo)))
    assert bench.ran() == []
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: False)
    bench.touch()
    before = asyncio.run(OPENED[name](str(bench.repo)))
    if name not in ("one file of a commit", "two branches"):
        assert bench.ran()
    assert got == before


#: Each read that compares the files with what is stored.
COMPARED = {
    **READS, **AROUND_A_COMMIT,
    "what it says, shortened": lambda repo: git_service._commit_diff_summary(repo, [], False),
    "arena, before it starts": lambda repo: arena._git(
        ["status", "--porcelain", "--untracked-files=no"], repo, read=True),
    "arena, the changes": lambda repo: arena._git(
        ["-c", "core.quotepath=off", "diff", "--numstat", "-z", "HEAD"], repo, read=True),
}


@pytest.mark.parametrize("users", [{}, {"clean": "cat"}, {"smudge": "cat"}], ids=["none", "clean", "smudge"])
@pytest.mark.parametrize("name", COMPARED)
def test_a_read_leaves_what_is_staged_next_alone(bench: Bench, name: str, users: dict[str, str]) -> None:
    """On the disk the file is what is stored, but Git would store something
    else. *users* is what the user has set for a filter of the same name."""
    for variable, value in users.items():
        bench.user(f"filter.probe.{variable}", value)
    (bench.repo / "a.txt").write_text("two\n", encoding="utf-8")
    git(bench.repo, "commit", "-q", "--allow-empty", "-a", "-m", "stored as it is")
    git(bench.repo, "config", "filter.probe.clean", "sed s/two/2/")
    bench.touch()
    asyncio.run(COMPARED[name](str(bench.repo)))
    git(bench.repo, "add", "a.txt")
    assert git(bench.repo, "show", ":a.txt") == "2\n"


#: The same list as in test_review_git: what a reviewer looks at.
LOOKS = ("status", "status --porcelain", "status --ignore-submodules=none", "diff", "diff HEAD", "diff --stat",
         "diff --cached", "diff --word-diff", "diff --no-index a.txt .gitattributes", "blame a.txt", "ls-files -m",
         "ls-files --eol", "grep two", "log -p -1", "show", "stash list", "worktree list", "describe --always")


@pytest.mark.parametrize("users", ["none", "another"])
@pytest.mark.parametrize("look", LOOKS)
def test_nor_does_any_other_look(bench: Bench, look: str, users: str) -> None:
    if users == "another":
        bench.user("filter.probe.clean", "cat")
    (bench.repo / "a.txt").write_text("two\n", encoding="utf-8")
    git(bench.repo, "commit", "-q", "--allow-empty", "-a", "-m", "stored as it is")
    git(bench.repo, "config", "filter.probe.clean", "sed s/two/2/")
    bench.touch()
    asyncio.run(git_service._read(["git", *look.split()], str(bench.repo)))
    git(bench.repo, "add", "a.txt")
    assert git(bench.repo, "show", ":a.txt") == "2\n"


@posix_only
@pytest.mark.parametrize("kind", ["no filter", "the user's", "the same as the user's", "Git LFS"])
def test_a_file_with_only_a_new_time_is_no_change(bench: Bench, monkeypatch, kind: str) -> None:
    """Where the filter that runs is the one Git itself would run, nothing is different."""
    if "user's" in kind:
        bench.user("filter.probe.clean", "cat")
    if kind == "the same as the user's":
        git(bench.repo, "config", "filter.probe.clean", "cat")
    if kind == "Git LFS":
        install(bench, monkeypatch, "git-lfs")
        use(bench, "git-lfs", LFS)
    bench.touch()
    listed = asyncio.run(arena._git(["diff", "--name-status", "HEAD"], str(bench.repo), read=True))
    assert listed[:2] == (0, "")


def test_staging_a_part_keeps_the_projects_conversion(bench: Bench) -> None:
    """What the file view shows is what a part is staged from."""
    git(bench.repo, "config", "filter.probe.clean", "sed s/two/2/")
    (bench.repo / "a.txt").write_text("two\n", encoding="utf-8")
    git(bench.repo, "commit", "-q", "-a", "-m", "converted")
    (bench.repo / "a.txt").write_text("two\nmore\n", encoding="utf-8")
    shown = asyncio.run(git_service.diff_file(str(bench.repo), "a.txt"))["diff"]
    assert asyncio.run(git_service.apply_patch(str(bench.repo), shown))["ok"]
    assert git(bench.repo, "show", ":a.txt") == "2\nmore\n"


def test_the_changes_of_one_inner_repository(bench: Bench, monkeypatch) -> None:
    inner = with_inner(bench)
    _dirty(bench, inner)
    shown = asyncio.run(git_service.diff_file(str(bench.repo), "inner"))
    assert "-dirty" in shown["diff"] and "not_looked" not in shown
    git(inner, "config", "filter.probe.clean", bench.program())
    bench.touch(inner / "a.txt")
    assert asyncio.run(git_service.diff_file(str(bench.repo), "inner")) == {"ok": True, "diff": "", "not_looked": ["inner"]}
    assert bench.ran() == []
    _commit_inside(inner)
    assert "Subproject commit" in asyncio.run(git_service.diff_file(str(bench.repo), "inner"))["diff"]
    # Another file is shown with the project's own settings, as before.
    git(bench.repo, "config", "diff.probe.textconv", bench.program("outer"))
    (bench.repo / "a.txt").write_text("new\n", encoding="utf-8")
    assert "+new" in asyncio.run(git_service.diff_file(str(bench.repo), "a.txt"))["diff"] and bench.ran()
    git(bench.repo, "add", "inner")
    bench.touch(inner / "a.txt")
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: False)
    asyncio.run(git_service.diff_file(str(bench.repo), "inner"))
    assert bench.ran()


# ── what the released Git plugin is told ─────────────────────────────────────
# It knows nothing of `not_looked` and `left_out`, so the answers it does show
# have to say it.

def answered(monkeypatch, kind: str, repo: Path, plugin: bool = True, **payload: Any) -> dict[str, Any]:
    """The whole answer to a request of the Git plugin, or of a window."""
    from agent_team_backend import app, prompt_skills

    sent: list[dict[str, Any]] = []

    class Socket:
        async def send_json(self, message: dict[str, Any]) -> None:
            sent.append(message)

    async def ask() -> None:
        session = app.Session(Socket())  # type: ignore[arg-type]
        session.host_authenticated = plugin
        await app.handle_message(session, {"id": "1", "type": kind, "payload": {"workspace_path": str(repo), **payload}})

    monkeypatch.setattr(app, "_git_watcher", None)
    monkeypatch.setattr(prompt_skills, "language", lambda _settings: "en-US")
    asyncio.run(ask())
    return sent[-1]


def note(*names: str) -> str:
    from agent_team_backend.channels import notices

    return notices.text("en-US", "inner_not_looked", names=", ".join(names))


def test_the_plugin_lists_one_that_was_not_looked_into(bench: Bench, monkeypatch) -> None:
    inner = with_inner(bench)
    _dirty(bench, inner)
    row = {"path": "inner", "status": "M"}
    ordinary = answered(monkeypatch, "git.status", bench.repo)["payload"]
    assert ordinary["unstaged"] == [row] and "not_looked" not in ordinary
    git(inner, "config", "filter.probe.clean", bench.program())
    bench.touch(inner / "a.txt")
    assert answered(monkeypatch, "git.status", bench.repo)["payload"]["unstaged"] == [row]
    assert bench.ran() == []
    # Nothing else that asks gets the row.
    assert modified(bench.repo) == []
    _commit_inside(inner)
    assert modified(bench.repo) == ["inner"]
    assert answered(monkeypatch, "git.status", bench.repo)["payload"]["unstaged"] == [row]


def test_the_plugin_lists_no_ordinary_one(bench: Bench, monkeypatch) -> None:
    with_inner(bench)
    assert answered(monkeypatch, "git.status", bench.repo)["payload"]["unstaged"] == []


def test_the_plugin_is_given_the_path_as_it_is(bench: Bench, monkeypatch) -> None:
    name = "long-" * 18
    git(a_repository(bench.repo / name), "config", "filter.probe.clean", bench.program())
    git(bench.repo, "add", name)
    git(bench.repo, "commit", "-q", "-m", "inner")
    _dirty(bench, bench.repo / name)
    got = answered(monkeypatch, "git.status", bench.repo)["payload"]
    assert got["not_looked"] != [name]
    assert [entry["path"] for entry in got["unstaged"]] == [name]


@pytest.mark.parametrize("how", ["all", "dirty", "in .gitmodules", "for all of them", "not there"])
def test_the_plugin_lists_none_that_is_not_to_be_shown(bench: Bench, monkeypatch, how: str) -> None:
    inner = with_inner(bench)
    git(inner, "config", "filter.probe.clean", bench.program())
    if how == "in .gitmodules":
        git(bench.repo, "config", "--file", ".gitmodules", "submodule.inner.ignore", "all")
        git(bench.repo, "commit", "-q", "-a", "-m", "hidden")
    elif how == "for all of them":
        bench.user("diff.ignoreSubmodules", "dirty")
    elif how == "not there":
        # Left out along with another, which has no name in .gitmodules.
        second = a_repository(bench.repo / "second")
        git(bench.repo, "add", "second")
        git(bench.repo, "commit", "-q", "-m", "second")
        git(second, "config", "filter.probe.clean", bench.program())
        _dirty(bench, second)
        git(bench.repo, "submodule", "deinit", "-q", "-f", "inner")
    else:
        git(bench.repo, "config", "submodule.inner.ignore", how)
    if how != "not there":
        _dirty(bench, inner)
    got = answered(monkeypatch, "git.status", bench.repo)["payload"]
    assert "inner" in got["not_looked"]
    assert [entry["path"] for entry in got["unstaged"]] == (["second"] if how == "not there" else [])


def test_the_plugin_lists_none_that_has_no_changes(bench: Bench, monkeypatch) -> None:
    inner = with_inner(bench)
    git(inner, "config", "filter.probe.clean", bench.program())
    bench.touch(inner / "a.txt")
    got = answered(monkeypatch, "git.status", bench.repo)["payload"]
    assert got["unstaged"] == [] and got["not_looked"] == ["inner"]
    compared = answered(monkeypatch, "git.diff_branches", bench.repo, base="", compare="")["payload"]
    assert compared["diff"] == ""
    (inner / "new.txt").write_text("new\n", encoding="utf-8")
    got = answered(monkeypatch, "git.status", bench.repo)["payload"]
    assert [entry["path"] for entry in got["unstaged"]] == ["inner"]
    assert bench.ran() == []


@pytest.mark.parametrize("why", ["time", "commands", "further in", "settings", "elsewhere"])
def test_the_plugin_lists_one_that_cannot_be_told(bench: Bench, monkeypatch, why: str) -> None:
    inner = with_inner(bench)
    if why == "further in":
        git(a_repository(inner / "deep"), "config", "filter.probe.clean", bench.program())
        git(inner, "add", "deep")
        git(inner, "commit", "-q", "-m", "deep")
        git(bench.repo, "commit", "-q", "-a", "-m", "deep")
    elif why == "settings":
        with Path(git(inner, "rev-parse", "--absolute-git-dir").strip(), "config").open("ab") as f:
            f.write(b'[filter "\xff"]\n\tclean = ' + bench.program().encode() + b"\n")
    elif why == "elsewhere":
        git(inner, "config", "core.worktree", a_repository(bench.tmp / "elsewhere").as_posix())
    else:
        git(inner, "config", "filter.probe.clean", bench.program())
        assert answered(monkeypatch, "git.status", bench.repo)["payload"]["unstaged"] == []
        monkeypatch.setattr(git_service, "_BY_ITSELF_SECONDS" if why == "time" else "_BY_ITSELF_COMMANDS", 0)
    bench.ran()  # what the setting up did
    got = answered(monkeypatch, "git.status", bench.repo)["payload"]
    assert got["not_looked"] == ["inner"]
    assert [entry["path"] for entry in got["unstaged"]] == ["inner"]
    assert bench.ran() == []


@posix_only
@pytest.mark.parametrize(("tool", "settings"), [("git-lfs", LFS), ("git-crypt", CRYPT)])
@pytest.mark.parametrize("where", ["in the one around", "installed"])
def test_no_known_tool_runs_to_tell_whether_there_are_changes(
    bench: Bench, monkeypatch, tool: str, settings, where: str
) -> None:
    inner = with_inner(bench)
    install(bench, monkeypatch, tool, bench.repo / ".git" / "bin" if where == "in the one around" else None)
    name = {"git-lfs": "lfs"}.get(tool, tool)
    for variable, value in settings.items():
        git(inner, "config", f"filter.{name}.{variable}", value)
    git(inner, "config", "filter.probe.clean", bench.program())
    attributes = Path(git(inner, "rev-parse", "--absolute-git-dir").strip(), "info", "attributes")
    attributes.parent.mkdir(exist_ok=True)
    attributes.write_text(f"*.txt filter={name}\n", encoding="utf-8")
    bench.touch(inner / "a.txt")
    bench.ran()
    got = answered(monkeypatch, "git.status", bench.repo)["payload"]
    assert got["not_looked"] == ["inner"]
    assert bench.ran() == []


def test_only_so_many_are_read_by_themselves_and_only_so_long(bench: Bench, monkeypatch) -> None:
    for name in ("first", "second"):
        git(a_repository(bench.repo / name), "config", "filter.probe.clean", bench.program())
    git(bench.repo, "add", "first", "second")
    git(bench.repo, "commit", "-q", "-m", "both")
    assert answered(monkeypatch, "git.status", bench.repo)["payload"]["unstaged"] == []
    monkeypatch.setattr(git_service, "_BY_ITSELF_MOST", 1)
    monkeypatch.setattr(git_service, "_BY_ITSELF_SECONDS", 50.0)
    allowed: list[float] = []
    real = git_service.run_allowlisted_text

    async def noting(args: list[str], cwd: str, *, timeout: float, **more: Any) -> tuple[int, str, str]:
        if Path(cwd).resolve() == (bench.repo / "first").resolve():
            allowed.append(timeout)
        return await real(args, cwd, timeout=timeout, **more)

    monkeypatch.setattr(git_service, "run_allowlisted_text", noting)
    got = answered(monkeypatch, "git.status", bench.repo)["payload"]
    assert [entry["path"] for entry in got["unstaged"]] == ["second"]
    assert allowed == sorted(allowed, reverse=True) and allowed[0] <= 50.0


def test_with_guard_off_nothing_more_is_run(bench: Bench, monkeypatch) -> None:
    inner = with_inner(bench)
    git(inner, "config", "filter.probe.clean", "cat")
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: False)
    ran: list[list[str]] = []
    for name in ("run_allowlisted_text", "run_allowlisted_capped"):
        def noting(args: list[str], *rest: Any, _real: Any = getattr(git_service, name), **more: Any) -> Any:
            ran.append(list(args))
            return _real(args, *rest, **more)

        monkeypatch.setattr(git_service, name, noting)
    asks = {
        "git.status": ({}, lambda: git_service.get_status(str(bench.repo))),
        "git.diff_file": ({"filepath": "inner"}, lambda: git_service.diff_file(str(bench.repo), "inner")),
        "git.diff_branches": ({"base": "", "compare": ""}, lambda: git_service.diff_branches(str(bench.repo), "", "")),
        "git.log": ({}, lambda: git_service.get_log(str(bench.repo))),
    }
    for kind, (payload, plain) in asks.items():
        ran.clear()
        expected = asyncio.run(plain())
        plainly = list(ran)
        ran.clear()
        got = answered(monkeypatch, kind, bench.repo, **payload)["payload"]
        assert got == ({"commits": expected} if kind == "git.log" else expected), kind
        assert plainly and ran == plainly, kind


@pytest.mark.parametrize("hidden", ["submodule.second.ignore", "diff.ignoreSubmodules", "cannot be told"])
def test_nothing_is_listed_that_has_the_plugin_commit_what_is_hidden(bench: Bench, monkeypatch, hidden: str) -> None:
    """The plugin stages everything a minute after anything is listed."""
    inner = with_inner(bench)
    second = a_repository(bench.repo / "second")
    git(bench.repo, "config", "--file", ".gitmodules", "submodule.second.path", "second")
    git(bench.repo, "add", ".")
    git(bench.repo, "commit", "-q", "-m", "second")
    if hidden == "diff.ignoreSubmodules":
        # So that the first one is not hidden along with it.
        git(bench.repo, "config", "submodule.inner.ignore", "none")
    git(bench.repo, "config", "submodule.second.ignore" if hidden == "cannot be told" else hidden, "all")
    git(inner, "config", "filter.probe.clean", bench.program())
    _dirty(bench, inner)

    def listed() -> list[str]:
        return [entry["path"] for entry in answered(monkeypatch, "git.status", bench.repo)["payload"]["unstaged"]]

    assert listed() == ["inner"]
    if hidden == "cannot be told":
        monkeypatch.setattr(git_service, "_HIDDEN_COMMANDS", 0)
    else:
        git(second, "commit", "-q", "--allow-empty", "-m", "third")
    got = answered(monkeypatch, "git.status", bench.repo)["payload"]
    assert got["not_looked"] == ["inner"]
    assert (got["staged"], got["unstaged"], got["untracked"]) == ([], [], [])
    assert answered(monkeypatch, "git.summary", bench.repo)["payload"]["dirty"] is True
    # With another change in the list it starts anyway.
    (bench.repo / "a.txt").write_text("new\n", encoding="utf-8")
    assert listed() == ["a.txt", "inner"]
    if hidden != "cannot be told":
        asyncio.run(git_service.stage_all(str(bench.repo)))
        assert "second" in [entry["path"] for entry in read("status", bench.repo)["staged"]]


def test_nothing_is_listed_that_has_the_plugin_commit_what_a_filter_changes(bench: Bench, monkeypatch) -> None:
    inner = with_inner(bench)
    git(inner, "config", "filter.probe.clean", bench.program())
    _dirty(bench, inner)
    got = answered(monkeypatch, "git.status", bench.repo)["payload"]
    assert [entry["path"] for entry in got["unstaged"]] == ["inner"]
    # Set up only now: what is committed did not go through it.
    git(bench.repo, "config", "filter.other.clean", "tr a-z A-Z")
    (bench.repo / ".git" / "info" / "attributes").write_text("a.txt filter=other\n", encoding="utf-8")
    bench.touch()
    got = answered(monkeypatch, "git.status", bench.repo)["payload"]
    assert got["not_looked"] == ["inner"]
    assert (got["staged"], got["unstaged"], got["untracked"]) == ([], [], [])
    assert answered(monkeypatch, "git.summary", bench.repo)["payload"]["dirty"] is True
    (bench.repo / "new.txt").write_text("new\n", encoding="utf-8")
    got = answered(monkeypatch, "git.status", bench.repo)["payload"]
    assert [entry["path"] for entry in got["unstaged"]] == ["inner"]
    (bench.repo / "new.txt").unlink()
    asyncio.run(git_service.stage_all(str(bench.repo)))
    assert [entry["path"] for entry in read("status", bench.repo)["staged"]] == ["a.txt"]


def test_the_plugin_is_not_told_that_one_has_no_changes(bench: Bench, monkeypatch) -> None:
    inner = with_inner(bench)
    _dirty(bench, inner)
    git(inner, "config", "filter.probe.clean", bench.program())
    bench.touch(inner / "a.txt")
    shown = answered(monkeypatch, "git.diff_file", bench.repo, filepath="inner")["payload"]
    assert shown["ok"] is False and shown["error"] == note("inner")
    lines = answered(monkeypatch, "git.diff_blame", bench.repo, filepath="inner")["payload"]
    assert lines["ok"] and lines["hunks"] == [{"header": note("inner"), "lines": []}]
    assert bench.ran() == []
    staged = answered(monkeypatch, "git.diff_file", bench.repo, filepath="inner", staged=True)["payload"]
    assert staged == {"ok": True, "diff": ""}
    _commit_inside(inner)
    shown = answered(monkeypatch, "git.diff_file", bench.repo, filepath="inner")["payload"]
    assert shown["ok"] and "Subproject commit" in shown["diff"]


def test_the_plugin_is_told_about_the_one_it_asks_for(bench: Bench, monkeypatch) -> None:
    inner = with_inner(bench)
    a_repository(bench.repo / "libs" / "second")
    git(bench.repo, "config", "--file", ".gitmodules", "submodule.second.path", "libs/second")
    git(bench.repo, "add", ".")
    git(bench.repo, "commit", "-q", "-m", "second")
    git(inner, "config", "filter.probe.clean", bench.program())
    assert not_looked(bench.repo) == ["inner"]
    shown = answered(monkeypatch, "git.diff_file", bench.repo, filepath="libs/second")["payload"]
    assert shown == {"ok": True, "diff": ""}
    lines = answered(monkeypatch, "git.diff_blame", bench.repo, filepath="libs/second")["payload"]
    assert lines == {"ok": True, "hunks": []}
    # The project may be opened at a folder of the repository.
    git(bench.repo / "libs" / "second", "config", "filter.probe.clean", bench.program())
    shown = answered(monkeypatch, "git.diff_file", bench.repo / "libs", filepath="second")["payload"]
    assert shown["ok"] is False and shown["error"] == note("libs/second")


def test_the_file_tree_and_the_editor_are_told_the_same(bench: Bench, monkeypatch) -> None:
    inner = with_inner(bench)
    git(inner, "config", "filter.probe.clean", bench.program())
    _dirty(bench, inner)
    status = answered(monkeypatch, "git.status", bench.repo, plugin=False)["payload"]
    assert status["unstaged"] == [{"path": "inner", "status": "M"}]
    shown = answered(monkeypatch, "git.diff_file", bench.repo, plugin=False, filepath="inner")["payload"]
    assert shown["ok"] is False and shown["error"] == note("inner")


def test_with_guard_off_the_plugin_is_answered_as_before(bench: Bench, monkeypatch) -> None:
    inner = with_inner(bench)
    git(inner, "config", "filter.probe.clean", "cat")
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: False)
    ask = {"git.status": {}, "git.diff_file": {"filepath": "inner"}, "git.diff_blame": {"filepath": "inner"}}
    plain = {kind: answered(monkeypatch, kind, bench.repo, **payload)["payload"] for kind, payload in ask.items()}
    assert plain["git.status"]["unstaged"] == [] and "not_looked" not in plain["git.status"]
    assert plain["git.diff_file"] == {"ok": True, "diff": ""}
    assert plain["git.diff_blame"] == {"ok": True, "hunks": []}


def parts_of(diff: str) -> dict[str, tuple[str, int]]:
    """As the plugin reads a comparison: for each file the heading of its first
    part, and how many lines were added or removed."""
    files = {}
    for part in diff.split("diff --git a/")[1:]:
        lines = part.splitlines()
        at = next(i for i, line in enumerate(lines) if line.startswith("@@"))
        files[lines[0].partition(" b/")[0]] = (lines[at], sum(line[:1] in ("+", "-") for line in lines[at + 1:]))
    return files


def left_out_heading(count: int = 1) -> str:
    from agent_team_backend.channels import notices

    return "@@ -1,0 +1,0 @@ " + notices.text("en-US", "diff_left_out", n=count)


def test_the_plugin_lists_what_a_comparison_leaves_out(bench: Bench, monkeypatch) -> None:
    git(bench.repo, "switch", "-q", "main")
    (bench.repo / "b.txt").write_text("old\n", encoding="utf-8")
    git(bench.repo, "add", ".")
    git(bench.repo, "commit", "-q", "-m", "one more")
    git(bench.repo, "switch", "-q", "-C", "other")
    for name in ("a.txt", "b.txt"):
        (bench.repo / name).write_text("new\n", encoding="utf-8")
    git(bench.repo, "commit", "-q", "-a", "-m", "changes")
    ask = {"base": "main", "compare": "other"}
    whole = answered(monkeypatch, "git.diff_branches", bench.repo, **ask)["payload"]
    assert whole["diff"] == read("review, two branches", bench.repo)["diff"]
    assert {name: lines for name, (_, lines) in parts_of(whole["diff"]).items()} == {"a.txt": 2, "b.txt": 2}

    old = [git(bench.repo, "rev-parse", f"main:{file}").strip() for file in ("a.txt", "b.txt")]
    a_partial_clone(bench, old[0])
    got = parts_of(answered(monkeypatch, "git.diff_branches", bench.repo, **ask)["payload"]["diff"])
    assert got["a.txt"] == (left_out_heading(), 0) and got["b.txt"][1] == 2
    (bench.repo / ".git" / "objects" / old[1][:2] / old[1][2:]).unlink()
    got = parts_of(answered(monkeypatch, "git.diff_branches", bench.repo, **ask)["payload"]["diff"])
    assert got == {"a.txt": (left_out_heading(), 0), "b.txt": (left_out_heading(), 0)}
    assert "diff --git" not in read("review, two branches", bench.repo)["diff"]
    assert bench.ran() == []


def test_the_plugin_lists_one_not_looked_into_beside_the_changes(bench: Bench, monkeypatch) -> None:
    inner = with_inner(bench)
    (bench.repo / "a.txt").write_text("new\n", encoding="utf-8")
    ask = {"base": "", "compare": ""}
    plain = answered(monkeypatch, "git.diff_branches", bench.repo, **ask)["payload"]
    assert list(parts_of(plain["diff"])) == ["a.txt"]
    git(inner, "config", "filter.probe.clean", "cat")
    _dirty(bench, inner)
    got = answered(monkeypatch, "git.diff_branches", bench.repo, **ask)["payload"]
    assert got["diff"].startswith(plain["diff"])
    assert parts_of(got["diff"])["inner"] == (f"@@ -1,0 +1,0 @@ {note('inner')}", 0)
    git(bench.repo, "config", "submodule.inner.ignore", "all")
    got = answered(monkeypatch, "git.diff_branches", bench.repo, **ask)["payload"]
    assert got["not_looked"] == ["inner"] and got["diff"] == plain["diff"]
    git(bench.repo, "config", "--unset", "submodule.inner.ignore")
    git(inner, "checkout", "-q", "a.txt")
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: False)
    assert answered(monkeypatch, "git.diff_branches", bench.repo, **ask)["payload"] == plain


def test_many_files_left_out_and_a_diff_that_was_cut_off(monkeypatch) -> None:
    from agent_team_backend import prompt_skills, ws_handlers

    monkeypatch.setattr(prompt_skills, "language", lambda _settings: "en-US")
    diff = ws_handlers._with_left_out(
        "diff --git a/x b/x\n@@ -1 +1 @@\n-old\n+ne", [f"f{i}" for i in range(105)], [])
    got = parts_of(diff)
    assert got["x"] == ("@@ -1 +1 @@", 2) and got["f99"] == (left_out_heading(), 0)
    assert got["…"] == (left_out_heading(5), 0) and len(got) == 102


def test_a_history_that_could_not_be_read_is_no_empty_one(bench: Bench, monkeypatch) -> None:
    assert len(answered(monkeypatch, "git.log", bench.repo)["payload"]["commits"]) == 2
    empty = bench.tmp / "empty"
    empty.mkdir()
    git(empty, "init", "-q")
    for folder in (empty, bench.tmp / "none"):
        got = answered(monkeypatch, "git.log", folder)
        assert got["ok"] and got["payload"] == {"commits": []}

    async def unreadable(*_args: Any) -> None:
        raise git_read_settings.SettingsUnreadable("not read")

    monkeypatch.setattr(git_read_settings, "_read_entries", unreadable)
    got = answered(monkeypatch, "git.log", bench.repo)
    assert got["ok"] is False and got["error"]["message"] == "not read"
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: False)
    got = answered(monkeypatch, "git.log", bench.repo)
    assert got["ok"] and len(got["payload"]["commits"]) == 2


async def test_the_arena_when_the_folder_cannot_be_read(bench: Bench, monkeypatch) -> None:
    run = await arena.start_run(str(bench.repo), "t", [{"agent": "claude", "model": "a"}, {"agent": "claude", "model": "b"}])
    there = run["candidates"][0]["worktree"]
    (Path(there) / "a.txt").write_text("new\n", encoding="utf-8")

    async def unreadable(*_: Any, **__: Any) -> Any:
        raise git_read_settings.SettingsUnreadable("not read")

    monkeypatch.setattr(git_read_settings, "for_reading", unreadable)
    for call in (arena.merge_preview(str(bench.repo), run["id"]), arena._commit_worktree(there, "x")):
        with pytest.raises(arena.ArenaError, match="not read"):
            await call


async def test_the_arena_says_which_candidate_could_not_be_read(bench: Bench) -> None:
    (bench.repo / "a.txt").write_text("what it was\n", encoding="utf-8")
    git(bench.repo, "commit", "-q", "-a", "-m", "second")
    run = await arena.start_run(str(bench.repo), "t", [{"agent": "claude", "model": "a"}, {"agent": "claude", "model": "b"}])
    first, second = (Path(cand["worktree"]) for cand in run["candidates"])
    (second / "b.txt").write_text("b\n", encoding="utf-8")
    assert "unread" not in await arena.compare(str(bench.repo), run["id"])
    # What the first one changed is not on this machine.
    (first / "a.txt").write_text("changed\n", encoding="utf-8")
    a_partial_clone(bench, git(bench.repo, "rev-parse", "HEAD:a.txt").strip())
    compared = await arena.compare(str(bench.repo), run["id"])
    assert compared["unread"] == [run["candidates"][0]["id"]]
    assert [row["path"] for row in compared["files"]] == ["b.txt"]
    # The run view goes on: its limits are kept with it.
    status = await arena.run_status(str(bench.repo), run["id"], None)
    assert [row["files"] for row in status["candidates"]] == [0, 1]


async def test_the_arena_commits_nothing_without_a_look_inside(bench: Bench) -> None:
    inner = with_inner(bench)
    ordinary = a_repository(bench.repo / "second")
    git(bench.repo, "add", "second")
    git(bench.repo, "commit", "-q", "-m", "second")
    git(inner, "config", "filter.probe.clean", bench.program())
    bench.touch(inner / "a.txt")
    (ordinary / "a.txt").write_text("changed inside\n", encoding="utf-8")
    # With the first left out by its name the second still shows, and there is nothing to commit.
    git(bench.repo, "config", "--file", ".gitmodules", "submodule.second.path", "second")
    git(bench.repo, "commit", "-q", "-a", "-m", "named")
    bench.touch(inner / "a.txt")
    bench.ran()
    with pytest.raises(arena.ArenaError):
        await arena._commit_worktree(str(bench.repo), "nothing")
    assert bench.ran() == []


async def test_the_arena_beside_an_inner_repository(bench: Bench) -> None:
    inner = with_inner(bench)
    git(inner, "config", "filter.probe.clean", bench.program())
    _dirty(bench, inner)
    repo = str(bench.repo)
    run = (await arena.start_run(repo, "t", [{"agent": "claude", "model": "a"}, {"agent": "claude", "model": "b"}]))
    preview = await arena.merge_preview(repo, run["id"])
    assert preview["not_looked"] == ["inner"] and preview["dirty"] is False
    there = Path(run["candidates"][0]["worktree"])
    git(there, "-c", "protocol.file.allow=always", "submodule", "update", "-q", "--init")
    git(there / "inner", "config", "filter.probe.clean", bench.program())
    _dirty(bench, there / "inner")
    compared = await arena.compare(repo, run["id"])
    assert (compared["files"], compared["not_looked"]) == ([], {run["candidates"][0]["id"]: ["inner"]})
    status = await arena.run_status(repo, run["id"], None)
    assert [row.get("not_looked") for row in status["candidates"]] == [["inner"], None]
    (there / "b.txt").write_text("b\n", encoding="utf-8")
    await arena._commit_worktree(str(there), "all")
    assert git(there, "show", "--name-only", "--format=").split() == ["b.txt"]
    assert bench.ran() == []


# ── other shapes ─────────────────────────────────────────────────────────────

def test_the_lists_of_the_git_pane(bench: Bench) -> None:
    git(bench.repo, "tag", "v1")
    commit = git(bench.repo, "rev-parse", "HEAD").strip()
    a_partial_clone(bench, commit)
    subprocess.run(["git", "tag", "-l", "--format=%(contents)"], cwd=bench.repo, capture_output=True)
    assert bench.ran()
    repo, since = str(bench.repo), datetime(2000, 1, 1, tzinfo=timezone.utc)
    for ask in (
        git_service.list_branches(repo), git_service.list_tags(repo), git_service.list_worktrees(repo),
        git_service.default_deploy_branch(repo), git_service.list_tags_created_between(repo, since),
        git_service.discover_repositories(repo, force=True), git_service.list_remotes(repo), git_service.get_config(repo),
    ):
        asyncio.run(ask)
        assert bench.ran() == [], ask
    for name in READS:
        if name != "history, one commit":
            read(name, bench.repo)
            assert bench.ran() == [], name


def test_a_partial_clone_is_read_without_connecting(bench: Bench) -> None:
    program = bench.a_connection()
    for key, value in {
        "core.repositoryFormatVersion": "1", "extensions.partialClone": "origin", "remote.origin.promisor": "true",
        "remote.origin.url": str(bench.repo), "remote.origin.uploadpack": program, "diff.renames": "true",
    }.items():
        git(bench.repo, "config", key, value)
    git(bench.repo, "mv", "a.txt", "b.txt")
    (bench.repo / "b.txt").write_text("two\nmore\n" * 3, encoding="utf-8")
    git(bench.repo, "add", "b.txt")
    old = git(bench.repo, "rev-parse", "HEAD:a.txt").strip()
    (bench.repo / ".git" / "objects" / old[:2] / old[2:]).unlink()
    subprocess.run(["git", "status"], cwd=bench.repo, capture_output=True)
    assert bench.ran()
    for name in READS:
        read(name, bench.repo)
        assert bench.ran() == [], name
    status = read("status", bench.repo)
    assert sorted((e["path"], e["status"]) for e in status["staged"]) == [("a.txt", "D"), ("b.txt", "A")]


def a_partial_clone(bench: Bench, *missing: str) -> None:
    for key, value in {
        "core.repositoryFormatVersion": "1", "extensions.partialClone": "origin", "remote.origin.promisor": "true",
        "remote.origin.url": str(bench.repo), "remote.origin.uploadpack": bench.a_connection(),
    }.items():
        git(bench.repo, "config", key, value)
    for name in missing:
        (bench.repo / ".git" / "objects" / name[:2] / name[2:]).unlink()


@pytest.mark.parametrize("name", ["review, not committed", "chat, not staged", "chat, staged", "review, two branches"])
def test_only_the_files_that_are_not_here_are_left_out(bench: Bench, name: str) -> None:
    odd = "[b] :(top) ü.txt"
    git(bench.repo, "switch", "-q", "-c", "more")
    (bench.repo / odd).write_text("old\n", encoding="utf-8")
    git(bench.repo, "add", ".")
    git(bench.repo, "commit", "-q", "-m", "one more")
    git(bench.repo, "branch", "-f", "main")
    old = [git(bench.repo, "rev-parse", f"HEAD:{file}").strip() for file in (odd, "a.txt")]
    (bench.repo / odd).write_text("new\n", encoding="utf-8")
    (bench.repo / "a.txt").write_text("three\n", encoding="utf-8")
    if name != "chat, not staged":
        git(bench.repo, "add", ".")
    if name == "review, two branches":
        git(bench.repo, "commit", "-q", "-m", "changes")
        git(bench.repo, "branch", "-f", "other")
    whole = read(name, bench.repo)
    assert whole["diff"].count("diff --git") == 2 and "left_out" not in whole

    a_partial_clone(bench, old[0])
    got = read(name, bench.repo)
    assert got["ok"] and len(got["left_out"]) == 1
    assert got["diff"].count("diff --git") == 1 and "+three" in got["diff"]
    (bench.repo / ".git" / "objects" / old[1][:2] / old[1][2:]).unlink()
    got = read(name, bench.repo)
    assert got["ok"] and len(got["left_out"]) == 2 and got["diff"] == ""
    assert bench.ran() == []


def _a_renamed_file_not_here(bench: Bench) -> None:
    """Staged: old.py is new.py now, with one more line. What old.py was is not
    on this machine."""
    lines = [f"x{n} = {n}\n" for n in range(20)]
    (bench.repo / "old.py").write_text("".join(lines), encoding="utf-8")
    git(bench.repo, "add", "old.py")
    git(bench.repo, "commit", "-q", "-m", "third")
    git(bench.repo, "mv", "old.py", "new.py")
    (bench.repo / "new.py").write_text("".join([*lines, "more = 1\n"]), encoding="utf-8")
    git(bench.repo, "add", "new.py")
    a_partial_clone(bench, git(bench.repo, "rev-parse", "HEAD:old.py").strip())


@pytest.mark.parametrize("name", ["checks", "what it says"])
def test_around_a_commit_nothing_connects(bench: Bench, monkeypatch, name: str) -> None:
    _a_renamed_file_not_here(bench)
    asyncio.run(AROUND_A_COMMIT[name](str(bench.repo)))
    assert bench.ran() == []
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: False)
    asyncio.run(AROUND_A_COMMIT[name](str(bench.repo)))
    assert "connection" in bench.ran()


def test_the_messages_of_others_are_read_without_a_connection(bench: Bench, monkeypatch) -> None:
    """A history goes through the project's list of names, kept in the repository
    here and not on this machine."""
    (bench.repo / "names").write_text("Some Name <some@example.invalid> <test@example.invalid>\n", encoding="utf-8")
    git(bench.repo, "add", "names")
    git(bench.repo, "commit", "-q", "-m", "third")
    git(bench.repo, "config", "mailmap.blob", "HEAD:names")
    a_partial_clone(bench, git(bench.repo, "rev-parse", "HEAD:names").strip())
    found = asyncio.run(git_service.get_recent_commit_messages(str(bench.repo)))
    assert bench.ran() == []
    assert found["repository"][0] == found["user"][0] == "third"
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: False)
    asyncio.run(git_service.get_recent_commit_messages(str(bench.repo)))
    assert "connection" in bench.ran()


def test_the_checks_still_see_a_file_whose_old_name_is_not_here(bench: Bench, monkeypatch) -> None:
    ruff = bench.repo / ".venv" / "bin" / "ruff"
    ruff.parent.mkdir(parents=True)
    ruff.touch()
    given = []

    async def noted(args: list[str], cwd: str) -> Any:
        given.append(args)
        return 1, "found", ""

    monkeypatch.setattr(git_service, "_run_with_timeout", noted)
    _a_renamed_file_not_here(bench)
    assert not asyncio.run(git_service.check_staged(str(bench.repo)))["ok"]
    assert given == [[str(ruff), "check", "--output-format", "concise", "new.py"]]
    assert bench.ran() == []


def test_with_guard_off_the_commands_around_a_commit_are_the_plain_ones(bench: Bench, monkeypatch) -> None:
    _all_changed(bench)
    monkeypatch.delenv("LC_ALL", raising=False)
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: False)
    run, seen = git_service._run, []

    async def noted(args: list[str], cwd: str, env: Any = None) -> Any:
        seen.append((args, env))
        return await run(args, cwd, env=env)

    monkeypatch.setattr(git_service, "_run", noted)
    for ask in AROUND_A_COMMIT.values():
        asyncio.run(ask(str(bench.repo)))
    commands = [args for args, _ in seen]
    for plain in (
        ["git", "-c", "core.quotePath=false", "diff", "--cached", "--name-only"],
        ["git", "show", "HEAD:a.txt"],
        ["git", "log", "-n5", "--pretty=format:%s"],
    ):
        assert commands.count(plain) == 1, plain
    changed = [
        (args, {name for name in env.keys() | os.environ.keys() if env.get(name) != os.environ.get(name)})
        for args, env in seen if env not in (None, dict(os.environ))
    ]
    # As in 0.2.59: what this one says is looked for in English.
    assert changed == [(["git", "rev-parse", "--is-inside-work-tree", "--git-dir"], {"LC_ALL"})]

    # And a list that fails is not asked for again.
    async def fails(args: list[str], cwd: str, env: Any = None) -> Any:
        seen.append((args, env))
        return 128, "", ""

    seen.clear()
    monkeypatch.setattr(git_service, "_run", fails)
    assert asyncio.run(git_service.check_staged(str(bench.repo)))["ok"] and len(seen) == 1


def test_a_folder_that_looks_like_a_git_directory(bench: Bench) -> None:
    folder = bench.repo / "looks-like-one"
    (folder / "objects").mkdir(parents=True)
    (folder / "refs").mkdir()
    (folder / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (folder / "config").write_text(
        f"[core]\n\trepositoryformatversion = 0\n\tworktree = ..\n\tfsmonitor = {bench.program()}\n", encoding="utf-8"
    )
    subprocess.run(["git", "status"], cwd=folder, capture_output=True)
    assert bench.ran()
    for name in READS:
        read(name, folder)
        assert bench.ran() == [], name


def test_settings_that_cannot_be_read_stop_the_read(bench: Bench) -> None:
    config = bench.repo / ".git" / "config"
    with config.open("ab") as f:
        f.write(b'[filter "\xff"]\n\tclean = ' + bench.program().encode() + b"\n")
    (bench.repo / ".git" / "info" / "attributes").write_bytes(b"*.txt filter=\xff\n")
    bench.touch()
    git(bench.repo, "status")
    assert bench.ran()
    bench.touch()
    status = read("status", bench.repo)
    assert status["ok"] is False and status["error"]
    assert read("list of panes", bench.repo)["dirty"] is None
    assert read("chat, not staged", bench.repo)["ok"] is False
    assert read("history", bench.repo) == []
    assert bench.ran() == []


def test_a_git_that_cannot_tell_where_a_setting_is_from(bench: Bench, monkeypatch) -> None:
    real = git_service._run
    asked = []

    async def before_2_26(args, cwd, env=None):
        if "--show-scope" in args:
            asked.append(args)
            return 129, "", "error: unknown option `show-scope'"
        return await real(args, cwd, env=env)

    monkeypatch.setattr(git_service, "_run", before_2_26)
    bench.user("filter.mine.clean", bench.program("mine"))
    git(bench.repo, "config", "filter.probe.clean", bench.program())
    bench.touch()
    assert modified(bench.repo) == []
    assert asked and bench.ran() == []
    (bench.repo / ".gitattributes").write_text("*.txt filter=mine\n", encoding="utf-8")
    bench.touch()
    modified(bench.repo)
    assert bench.ran() == ["mine"]


def test_what_the_arena_shows_by_itself(bench: Bench) -> None:
    git(bench.repo, "config", "filter.probe.clean", bench.program())
    (bench.repo / "a.txt").write_text("new\n", encoding="utf-8")
    (bench.repo / "new.txt").write_text("new\n", encoding="utf-8")
    base = git(bench.repo, "rev-parse", "main").strip()
    for args in (["-c", "core.quotepath=off", "diff", "--name-status", "-z", base], ["status", "--porcelain"]):
        bench.touch()
        rc, out, err = asyncio.run(arena._git(args, str(bench.repo), read=True))
        assert (rc, err) == (0, "") and "a.txt" in out
        assert bench.ran() == []
    asyncio.run(arena._git_ok(["add", "-A"], str(bench.repo)))
    assert bench.ran()  # a commit is stored as the project stores it


# ── an AI review's reads ─────────────────────────────────────────────────────

@pytest.mark.parametrize("protected", [True, False])
def test_the_mark_of_a_review_goes_with_its_tasks_and_threads_and_ends(protected: bool) -> None:
    marked = git_read_settings._for_a_review.get

    async def several() -> list[bool]:
        async def step() -> bool:
            return marked()
        return [marked(), await asyncio.to_thread(marked), await asyncio.create_task(step()),
                *await asyncio.gather(step(), step())]

    async def beside() -> tuple[list[bool], bool]:
        with git_read_settings.for_a_review(protected):
            mine = await several()
        with pytest.raises(OSError), git_read_settings.for_a_review(protected):
            raise OSError
        return mine, marked()

    async def both() -> list[Any]:
        return await asyncio.gather(beside(), several())

    mine, others = asyncio.run(both())
    assert mine == ([protected] * 5, False) and others == [False] * 5


def test_turning_the_reviews_protection_off_leaves_the_other_reads_theirs(bench: Bench, monkeypatch) -> None:
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: True)
    monkeypatch.setattr(guard_runtime, "switched_off", lambda name: name == "review")
    git(bench.repo, "config", "core.fsmonitor", bench.program())
    git(bench.repo, "config", "filter.probe.clean", bench.program())
    bench.touch()
    subprocess.run(["git", "status"], cwd=bench.repo, capture_output=True)
    assert bench.ran()
    for name in READS:
        bench.touch()
        read(name, bench.repo)
        assert bench.ran() == [], name


@pytest.mark.parametrize("name", ["review, not committed", "review, two branches"])
def test_a_reviews_reads_stay_protected_with_looking_at_git_switched_off(bench: Bench, monkeypatch, name: str) -> None:
    """Neither a program nor a connection, also once a file is missing and the
    diff is made again without it."""
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: True)
    monkeypatch.setattr(guard_runtime, "switched_off", lambda switch: switch == "git")
    git(bench.repo, "config", "core.fsmonitor", bench.program())
    git(bench.repo, "config", "filter.probe.clean", bench.program())
    old = git(bench.repo, "rev-parse", "HEAD:a.txt" if name == "review, not committed" else "main:a.txt").strip()
    (bench.repo / "a.txt").write_text("three\n", encoding="utf-8")

    def reviewed() -> Any:
        bench.touch()
        with git_read_settings.for_a_review(True):
            return read(name, bench.repo)

    bench.ran()
    assert reviewed()["ok"] and bench.ran() == []
    a_partial_clone(bench, old)
    got = reviewed()
    assert got["ok"] and got["left_out"] == ["a.txt"] and bench.ran() == []
    # The same read, not a review's: as with Guard off.
    bench.touch()
    read(name, bench.repo)
    assert bench.ran()


def test_no_other_read_is_a_reviews(bench: Bench, monkeypatch) -> None:
    marks: list[bool] = []
    real = git_read_settings.on

    def on() -> bool:
        marks.append(git_read_settings._for_a_review.get())
        return real()

    monkeypatch.setattr(git_read_settings, "on", on)
    for name in READS:
        read(name, bench.repo)
    assert marks and not any(marks)
