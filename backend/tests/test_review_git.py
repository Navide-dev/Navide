"""The Git settings an AI review works with: real git, marker programs only."""

import asyncio
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from agent_team_backend import git_service, review_git, review_project

pytestmark = pytest.mark.skipif(sys.platform == "win32" or not shutil.which("git"), reason="needs git and sh")


@pytest.fixture
def home(tmp_path, monkeypatch):
    folder = tmp_path / "home"
    folder.mkdir()
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in ("XDG_CONFIG_HOME", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_COUNT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(review_git.git_read_settings, "on", lambda: True)
    return folder


def git(folder, *args, env=None, check=True):
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "protocol.file.allow=always", *args],
        cwd=folder, env={**os.environ, **(env or {})}, capture_output=True, text=True,
    )
    assert not check or done.returncode == 0, (args, done.stderr)
    return done


class Programs:
    def __init__(self, folder: Path):
        self.folder, self.marks = folder / "programs", folder / "marks"
        self.folder.mkdir()
        self.marks.mkdir()

    def __call__(self, name, then="exit 1"):
        file = self.folder / name
        file.write_text(f"#!/bin/sh\n: > '{self.marks / name}'\n{then}\n")
        file.chmod(0o755)
        return str(file)

    def ran(self):
        names = sorted(mark.name for mark in self.marks.iterdir())
        for mark in self.marks.iterdir():
            mark.unlink()
        return names


@pytest.fixture
def programs(tmp_path):
    return Programs(tmp_path)


def project(folder, attributes="a.txt filter=mine diff=mine merge=mine\n"):
    folder.mkdir()
    git(folder, "init", "-q")
    (folder / ".gitattributes").write_text(attributes)
    (folder / "a.txt").write_text("1\n")
    git(folder, "add", "-A")
    git(folder, "commit", "-qm", "1")
    return folder


def changed(folder):
    (folder / "a.txt").write_text("2\n")  # as long as before: git has to look inside
    os.utime(folder / "a.txt", (1, 1))
    return folder


def environment(folder, run=git_service._run):
    try:
        return asyncio.run(review_git.environment(str(folder), run))
    except review_git.WithoutGit as reason:
        return reason.reason


READS = (("status",), ("diff",), ("log", "-p"), ("show",), ("blame", "a.txt"), ("ls-files", "-m"), ("grep", "2"),
         ("describe", "--always", "--dirty"), ("stash", "show", "-p"))

SETTINGS = {
    "fsmonitor": ("core.fsmonitor", "exit 1"),
    "textconv": ("diff.mine.textconv", 'cat "$1"'),
    "clean": ("filter.mine.clean", "cat"),
    "smudge": ("filter.mine.smudge", "cat"),
    "process": ("filter.mine.process", "exit 1"),
}


@pytest.mark.parametrize("name", SETTINGS)
def test_a_program_the_project_names_is_not_started(home, tmp_path, programs, name):
    here = changed(project(tmp_path / "p"))
    key, then = SETTINGS[name]
    git(here, "config", "diff.mine.textconv", "cat")  # what asks for "smudge"
    git(here, "config", key, programs(name, then))
    for args in READS:
        git(here, *args, check=False)
    assert programs.ran() == [name]
    env = environment(here)
    for args in READS[:-1]:
        assert git(here, *args, env=env).stdout, args
    assert programs.ran() == []


#: What the CLI lets the reviewer run without asking, and looks at the files.
LOOKS = ("status", "status --porcelain", "status --ignore-submodules=none", "diff", "diff HEAD", "diff --stat",
         "diff --cached", "diff --word-diff", "diff --no-index a.txt .gitattributes", "blame a.txt", "ls-files -m",
         "ls-files --eol", "grep two", "log -p -1", "show", "stash list", "worktree list", "describe --always")


@pytest.mark.parametrize("users", ("none", "another"))
@pytest.mark.parametrize("look", [*LOOKS, pytest.param("describe --always --dirty", marks=pytest.mark.xfail(
    strict=True, reason="known: this one writes it down whatever the settings say"))])
def test_what_the_reviewer_looks_at_is_staged_as_before(home, tmp_path, look, users):
    """On the disk the file is what is stored, but the project's filter stores something else from now on."""
    here = project(tmp_path / "p")
    (here / "a.txt").write_text("two\n")
    git(here, "commit", "-qam", "stored as it is")
    if users == "another":
        git(home, "config", "--global", "filter.mine.clean", "cat")
    git(here, "config", "filter.mine.clean", "sed s/two/2/")
    os.utime(here / "a.txt", (1, 1))
    git(here, *look.split(), env=environment(here), check=False)
    git(here, "add", "a.txt")
    assert git(here, "show", ":a.txt").stdout == "2\n"


def test_a_needed_filter_is_done_without(home, tmp_path, programs):
    here = changed(project(tmp_path / "p"))
    git(here, "config", "filter.mine.clean", programs("clean", "cat"))
    git(here, "config", "filter.mine.required", "true")
    assert "+2" in git(here, "diff", env=environment(here)).stdout
    assert programs.ran() == []


def test_a_hook_is_not_started(home, tmp_path, programs):
    here = project(tmp_path / "p")
    shutil.copy(programs("hook", "exit 0"), here / ".git/hooks/post-index-change")
    git(here, "config", "hook.new.command", programs("hook-new", "exit 0"))
    git(here, "config", "hook.new.event", "post-index-change")
    env = environment(here)

    def status(env=None):
        os.utime(here / "a.txt", (1, 1))
        os.utime(here / ".git/index", (5, 5))
        git(here, "status", env=env)
        return programs.ran()

    assert "hook" in status()
    assert status(env) == []


def test_a_signature_is_not_checked_by_the_projects_program(home, tmp_path, programs):
    here = project(tmp_path / "p")
    signer = programs("signer", "echo '[GNUPG:] SIG_CREATED x' >&2; printf -- "
                                "'-----BEGIN PGP SIGNATURE-----\\n\\nx\\n-----END PGP SIGNATURE-----\\n'")
    git(here, "-c", f"gpg.program={signer}", "commit", "-qS", "--allow-empty", "-m", "2")
    git(here, "config", "log.showSignature", "true")
    git(here, "config", "gpg.program", programs("signature"))
    programs.ran()
    git(here, "log")
    assert programs.ran() == ["signature"]
    assert "commit" in git(here, "log", env=environment(here)).stdout
    assert programs.ran() == []


def test_a_merge_is_not_done_again_by_the_projects_program(home, tmp_path, programs):
    here = project(tmp_path / "p")
    git(here, "checkout", "-qb", "side")
    for branch, text in (("side", "2\n"), ("-", "3\n")):
        if branch == "-":
            git(here, "checkout", "-q", branch)
        (here / "a.txt").write_text(text)
        git(here, "commit", "-qam", text)
    git(here, "merge", "-q", "-s", "ours", "side", "-m", "m")
    git(here, "config", "merge.mine.driver", programs("merge", "exit 0"))
    git(here, "config", "log.diffMerges", "remerge")
    git(here, "show", "-m")
    assert programs.ran() == ["merge"]
    assert "commit" in git(here, "show", "-m", env=environment(here)).stdout
    assert programs.ran() == []


def test_nothing_is_fetched(home, tmp_path, programs):
    here = project(tmp_path / "p")
    git(here, "config", "remote.origin.url", str(tmp_path))
    git(here, "config", "remote.origin.uploadpack", programs("uploadpack"))
    git(here, "ls-remote", check=False)
    assert programs.ran() == ["uploadpack"]
    git(here, "ls-remote", env=environment(here), check=False)
    assert programs.ran() == []


def inside(folder, *names):
    """Repositories one in the other; the innermost last."""
    here, made = folder, []
    for name in names:
        source = project(folder.parent / f"source-{name}")
        git(here, "submodule", "add", "-q", str(source), name)
        here = here / name
        made.append(here)
    return made


@pytest.mark.parametrize("names", [("one",), ("one", "two")])
def test_a_repository_inside_starts_nothing_either(home, tmp_path, programs, names):
    here = project(tmp_path / "p")
    inner = changed(inside(here, *names)[-1])
    git(inner, "config", "filter.mine.clean", programs("clean", "cat"))
    git(inner, "config", "core.fsmonitor", programs("fsmonitor"))
    git(here, "status")
    assert programs.ran() == ["clean", "fsmonitor"]
    env = environment(here)
    assert names[0] in git(here, "status", env=env).stdout
    git(here, "diff", env=env)
    assert programs.ran() == []


def test_a_diff_program_only_a_repository_inside_has_leaves_git_out(home, tmp_path, programs):
    here = project(tmp_path / "p")
    [inner] = inside(here, "one")
    git(inner, "config", "diff.external", programs("external"))
    assert environment(here) == "programs"


@pytest.mark.parametrize("place", ["included", "worktree"])
def test_settings_kept_in_another_file_count(home, tmp_path, programs, place):
    here = project(tmp_path / "p")
    program = programs("fsmonitor"), programs("textconv", 'cat "$1"')
    if place == "included":
        (tmp_path / "more").write_text(f'[core]\nfsmonitor = {program[0]}\n[diff "mine"]\ntextconv = {program[1]}\n')
        git(here, "config", "include.path", str(tmp_path / "more"))
    else:
        git(here, "worktree", "add", "-q", str(tmp_path / "linked"))
        git(here, "config", "extensions.worktreeConfig", "true")
        here = tmp_path / "linked"
        git(here, "config", "--worktree", "core.fsmonitor", program[0])
        git(here, "config", "--worktree", "diff.mine.textconv", program[1])
    changed(here)
    git(here, "diff")
    assert programs.ran() == ["fsmonitor", "textconv"]
    assert "+2" in git(here, "diff", env=environment(here)).stdout
    assert programs.ran() == []


def test_a_working_tree_in_the_project_starts_nothing_either(home, tmp_path, programs):
    here = project(tmp_path / "p")
    git(here, "worktree", "add", "-q", "tree")
    git(here, "config", "extensions.worktreeConfig", "true")
    tree = changed(here / "tree")
    git(tree, "config", "--worktree", "diff.mine.textconv", programs("textconv", 'cat "$1"'))
    git(tree, "diff")
    assert programs.ran() == ["textconv"]
    assert "+2" in git(tree, "diff", env=environment(here)).stdout
    assert programs.ran() == []
    git(tree, "config", "--worktree", "diff.external", programs("external"))
    assert environment(here) == "programs"


def test_the_users_own_programs_still_run(home, tmp_path, programs):
    here = changed(project(tmp_path / "p"))
    for key, name, then in (("diff.mine.textconv", "own-textconv", 'cat "$1"'), ("filter.mine.clean", "own-clean", "cat"),
                            ("core.fsmonitor", "own-fsmonitor", "exit 1"), ("diff.external", "own-external", "echo own")):
        git(home, "config", "--global", key, programs(name, then))
    for key in ("diff.mine.textconv", "filter.mine.clean", "core.fsmonitor", "diff.external"):
        git(here, "config", key, programs("projects-" + key))
    env = environment(here)
    assert git(here, "diff", env=env).stdout == "own\n"
    git(here, "blame", "a.txt", env=env)
    assert programs.ran() == ["own-clean", "own-external", "own-fsmonitor", "own-textconv"]


def test_plain_settings_stay_as_they_are(home, tmp_path):
    here = changed(project(tmp_path / "p"))
    for key, value in {"log.date": "iso-strict", "format.pretty": "oneline", "pack.threads": "1", "blame.date": "iso",
                       "grep.patternType": "perl", "branch.main.remote": "origin", "alias.st": "status"}.items():
        git(here, "config", key, value)
    env = environment(here)
    # A line that is not committed is blamed on the time of asking.
    clock = re.compile(r"\d\d:\d\d:\d\d")
    for args in READS[:-1]:
        assert clock.sub("", git(here, *args, env=env).stdout) == clock.sub("", git(here, *args).stdout)


def test_settings_already_in_the_environment_stay(home, tmp_path, monkeypatch):
    here = project(tmp_path / "p")
    for name, value in {"COUNT": "1", "KEY_0": "user.name", "VALUE_0": "from outside"}.items():
        monkeypatch.setenv("GIT_CONFIG_" + name, value)
    env = {**os.environ, **environment(here)}
    ask = lambda key: subprocess.run(["git", "config", key], cwd=here, env=env, capture_output=True, text=True).stdout
    assert (ask("user.name"), ask("core.fsmonitor")) == ("from outside\n", "false\n")


@pytest.mark.parametrize("key", ["diff.external", "diff.mine.command"])
def test_a_diff_program_only_the_project_has_leaves_git_out(home, tmp_path, programs, key):
    here = project(tmp_path / "p")
    git(here, "config", key, programs("external"))
    assert environment(here) == "programs"


def test_an_old_git_or_unreadable_settings_leave_git_out(home, tmp_path):
    here = project(tmp_path / "p")
    (here / ".git/config").write_text("[broken\n")
    assert environment(here) == "unreadable"

    def answering(*answer):
        async def run(args, cwd, env=None):
            return answer
        return environment(here, run)

    assert answering(0, "git version 2.30.9\n", "") == "old"
    assert answering(128, "", "git timed out") == "unreadable"
    assert answering(127, "", "git not found") == {}


def test_outside_a_repository(home, tmp_path):
    assert environment(tmp_path)["GIT_CONFIG_COUNT"] == "2"


@pytest.mark.parametrize("command, only", [
    ("git status", True), ("timeout 5 git diff", True), ("cd a && git log", True), ("git status; git diff", True),
    ("LANG=C git log | head -5", True), ("true && command git status", True), ("npm test", False), ("git status && npm test", False), ("cd a", False), ("legit x", False), ("", False),
])
def test_only_git(command, only):
    assert review_git.only_git({"tool_name": "Bash", "tool_input": {"command": command}}) is only


def test_the_sentences_together(monkeypatch, tmp_path):
    def told(reason, *others):
        return review_project.refused([review_git.WithoutGit(reason, {}), *others], str(tmp_path))

    other = {"tool_name": "Bash", "tool_input": {"command": "npm test"}}
    monkeypatch.setattr(review_project, "_language", lambda: "zh-TW")
    first = "這個專案的 Git 設定會執行程式，這次審查沒有使用 Git 指令。"
    assert told("programs") == first
    assert told("programs", other) == first + "沒有讀到或沒有執行的項目：1 個。這次審查不包含：npm test"
    assert told("unreadable") == "無法確認這個專案的 Git 設定，這次審查沒有使用 Git 指令。"
    assert told("old") == "電腦上的 Git 版本太舊，這次審查沒有使用 Git 指令。更新 Git 到 2.31 以上就能恢復。"
    monkeypatch.setattr(review_project, "_language", lambda: "fr-FR")
    assert "commandes Git. Éléments" in told("programs", other)


def test_the_version_is_that_of_the_first_git_on_the_path(home, tmp_path, monkeypatch):
    here = project(tmp_path / "p")
    first = tmp_path / "first"
    first.mkdir()
    (first / "git").write_text("#!/bin/sh\necho git version 2.25.1\n")
    (first / "git").chmod(0o755)
    path = os.environ["PATH"]
    monkeypatch.setenv("PATH", f"{first}{os.pathsep}{path}")
    assert environment(here) == "old"
    monkeypatch.setenv("PATH", f"{path}{os.pathsep}{first}")
    assert "GIT_CONFIG_COUNT" in environment(here)


def test_settings_given_the_way_git_does_stay(home, tmp_path, monkeypatch):
    here = project(tmp_path / "p")
    monkeypatch.setenv("GIT_CONFIG_PARAMETERS", "'user.name'='from outside'")
    assert git(here, "config", "user.email", env=environment(here)).stdout == "t@example.invalid\n"
    done = subprocess.run(["git", "config", "user.name"], cwd=here, env={**os.environ, **environment(here)}, capture_output=True, text=True)
    assert done.stdout == "from outside\n"


@pytest.mark.parametrize("name, clear", [("tree", True), ("tree\nprunable x", False)])
def test_a_working_tree_whose_name_has_two_lines(home, tmp_path, programs, name, clear):
    here = project(tmp_path / "p")
    git(here, "worktree", "add", "-q", "-b", "other", name)
    git(here, "config", "extensions.worktreeConfig", "true")
    git(here / name, "config", "--worktree", "diff.external", programs("external"))
    assert environment(here) == "programs"

    async def before_2_36(args, cwd, env=None):
        return (129, "", "") if args[1] == "worktree" and "-z" in args else await git_service._run(args, cwd, env)

    assert environment(here, before_2_36) == ("programs" if clear else "unreadable")


def test_without_git_the_other_programs_are_answered_too(home, tmp_path, programs):
    here = changed(project(tmp_path / "p"))
    git(here, "config", "diff.external", programs("external"))
    git(here, "config", "filter.mine.clean", programs("clean", "cat"))
    git(here, "status")
    assert programs.ran() == ["clean"]
    with pytest.raises(review_git.WithoutGit) as without:
        asyncio.run(review_git.environment(str(here), git_service._run))
    os.utime(here / "a.txt", (2, 2))
    git(here, "status", env=without.value.env)
    assert programs.ran() == []
