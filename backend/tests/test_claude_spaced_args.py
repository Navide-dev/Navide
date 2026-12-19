"""Navide's own path arguments to claude carry no space before another option.

Claude Code 2.1.347 refuses to start ("Not starting: a file name may have
added --add-dir ...") when a value holding a space is followed by another
option word: it reads that as a file name a wildcard split into words. The
macOS app data dir is ``~/Library/Application Support/Agent-Team``, so the
``--mcp-config`` and ``--settings`` files Navide hands every pane did exactly
that, and the option named was whichever came next.
"""

from __future__ import annotations

import os
import shlex
from pathlib import Path

import pytest

from agent_team_backend import claude_spaced_args as spaced
from agent_team_backend.osplat import paths

posix_only = pytest.mark.skipif(os.name == "nt", reason="symlinks and shlex quoting are POSIX here")


def _q(path: Path) -> str:
    return paths.quote_arg(str(path))


@pytest.fixture
def dirs(tmp_path: Path) -> dict[str, Path]:
    data = tmp_path / "Library" / "Application Support" / "Agent-Team"
    (data / "plan-mcp-panes").mkdir(parents=True)
    (data / "runtime" / "claude").mkdir(parents=True)
    (data / "runtime" / "skills-views" / "claude").mkdir(parents=True)
    (data / "plan-mcp-panes" / "claude-x.json").write_text("{}", encoding="utf-8")
    (data / "runtime" / "claude" / "settings.quiet-tips.json").write_text("{}", encoding="utf-8")
    home = tmp_path / "home"
    home.mkdir()
    return {"data": data, "home": home}


def _navide_command(data: Path, head: str = "claude --resume abc --dangerously-skip-permissions") -> str:
    return (
        f"{head}"
        f" --mcp-config {_q(data / 'plan-mcp-panes' / 'claude-x.json')}"
        f" --add-dir {_q(data / 'runtime' / 'skills-views' / 'claude')}"
        f" --settings {_q(data / 'runtime' / 'claude' / 'settings.quiet-tips.json')}"
    )


def _spaced_value_before_option(command: str) -> str | None:
    """The option 2.1.347 would name: the first option word right after a
    value that holds whitespace."""
    tokens = shlex.split(command)
    for before, word in zip(tokens, tokens[1:]):
        if word.startswith("-") and any(c.isspace() for c in before):
            return word
    return None


def test_the_command_navide_builds_today_trips_the_check(dirs) -> None:
    # The reproduction: what the 4feb75a7 Mac logged at 19:03:22 on 12-15.
    assert _spaced_value_before_option(_navide_command(dirs["data"])) == "--add-dir"


@posix_only
@pytest.mark.parametrize(
    "head",
    [
        "claude --resume abc --dangerously-skip-permissions",
        "claude --dangerously-skip-permissions --session-id 1234",
        "claude",
        "claude --model opus",
    ],
)
def test_every_launch_shape_comes_out_clean(dirs, head) -> None:
    out = spaced.rewrite(_navide_command(dirs["data"], head), data_dir=dirs["data"], home=dirs["home"])

    assert _spaced_value_before_option(out) is None
    tokens = shlex.split(out)
    assert tokens[: len(shlex.split(head))] == shlex.split(head)
    # --add-dir keeps the real, trusted path and comes last.
    assert tokens[-2:] == ["--add-dir", str(dirs["data"] / "runtime" / "skills-views" / "claude")]


@posix_only
def test_the_files_are_reached_through_a_space_free_link(dirs) -> None:
    out = spaced.rewrite(_navide_command(dirs["data"]), data_dir=dirs["data"], home=dirs["home"])
    tokens = shlex.split(out)
    mcp = Path(tokens[tokens.index("--mcp-config") + 1])
    settings = Path(tokens[tokens.index("--settings") + 1])

    for value in (mcp, settings):
        assert not any(c.isspace() for c in str(value))
        assert str(value).startswith(str(dirs["home"]))
    assert mcp.read_text(encoding="utf-8") == "{}"
    assert os.path.realpath(mcp) == os.path.realpath(dirs["data"] / "plan-mcp-panes" / "claude-x.json")
    assert os.path.realpath(settings) == os.path.realpath(
        dirs["data"] / "runtime" / "claude" / "settings.quiet-tips.json"
    )


@posix_only
def test_a_shell_wrapped_command_is_rewritten_in_its_last_element(dirs) -> None:
    command = ["/bin/zsh", "-ilc", _navide_command(dirs["data"])]

    out = spaced.rewrite(command, data_dir=dirs["data"], home=dirs["home"])

    assert out[:2] == ["/bin/zsh", "-ilc"]
    assert _spaced_value_before_option(out[2]) is None


@posix_only
def test_a_link_left_pointing_elsewhere_is_replaced(dirs, tmp_path) -> None:
    spaced.rewrite(_navide_command(dirs["data"]), data_dir=dirs["data"], home=dirs["home"])
    link = spaced.alias_root(dirs["data"], dirs["home"])
    assert link is not None
    link.unlink()
    os.symlink(tmp_path, link)

    assert spaced.alias_root(dirs["data"], dirs["home"]) == link
    assert os.path.realpath(link) == os.path.realpath(dirs["data"])


def test_a_data_dir_without_spaces_is_left_alone(tmp_path) -> None:
    data = tmp_path / "Agent-Team"
    command = (
        f"claude --mcp-config {_q(data / 'm.json')} --add-dir {_q(data / 'view')} --settings {_q(data / 's.json')}"
    )

    assert spaced.rewrite(command, data_dir=data, home=tmp_path / "home") == command
    assert not (tmp_path / "home").exists()


@posix_only
def test_the_users_own_arguments_are_untouched(dirs, tmp_path) -> None:
    own = tmp_path / "my settings.json"
    command = f"claude --settings {_q(own)} --model opus"

    assert spaced.rewrite(command, data_dir=dirs["data"], home=dirs["home"]) == command


@posix_only
def test_no_link_when_home_itself_has_a_space(dirs, tmp_path) -> None:
    home = tmp_path / "John Smith"
    home.mkdir()

    out = spaced.rewrite(_navide_command(dirs["data"]), data_dir=dirs["data"], home=home)

    # Nothing space-free to link from: the files keep their paths, and only
    # --add-dir moves last, so at least it no longer follows one.
    assert spaced.alias_root(dirs["data"], home) is None
    assert shlex.split(out)[-2] == "--add-dir"
    assert not (home / ".navide").exists()
