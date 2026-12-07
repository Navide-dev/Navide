"""Claude panes start with spinner tips off, unless the user's settings say.

In a narrow pane the "Tip: …" line under the spinner wraps to several rows;
once Claude Code's live area is taller than the pane it stops repainting until
the turn ends. ``--settings`` outranks the user's own settings files, so a
user who names ``spinnerTipsEnabled`` themselves gets nothing about tips.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import claude_hooks, convenience_wiring, guard_fail_closed
from agent_team_backend.osplat import paths

from .test_claude_pane_hooks import _spawn, carried, homes, spawnable  # noqa: F401
from .test_app_terminal_create import _stub_agent_cli_probe  # noqa: F401

QUIET = {"spinnerTipsEnabled": False}


def _flag(path: Path) -> str:
    return f"--settings {paths.quote_arg(str(path))}"


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


# ── spawns ──────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_pane_without_navides_settings_gets_tips_off_alone(homes, carried, spawnable) -> None:
    port = str(homes["port"])
    convenience_wiring.install_hooks_gated("claude", claude_hooks.install_hooks, port)
    convenience_wiring.set_feature("claude.hooks", False, port_file=port)

    spawned = await _spawn("claude --dangerously-skip-permissions")

    assert spawned.count("--settings") == 1
    assert _flag(claude_hooks.quiet_tips_path()) in spawned
    assert _read(claude_hooks.quiet_tips_path()) == QUIET


@pytest.mark.asyncio
async def test_a_carried_pane_gets_its_hooks_and_tips_off_in_one_file(homes, carried, spawnable) -> None:
    convenience_wiring.install_hooks_gated("claude", claude_hooks.install_hooks, str(homes["port"]))
    pane = claude_hooks.pane_settings_path()

    spawned = await _spawn("claude")

    quiet = claude_hooks.quiet_tips_path(pane)
    assert spawned.count("--settings") == 1
    assert _flag(quiet) in spawned
    assert _read(quiet) == {**_read(pane), **QUIET}
    assert _read(pane)["hooks"]
    assert "spinnerTipsEnabled" not in _read(pane)


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [True, False])
async def test_a_user_who_names_tips_in_their_settings_is_given_nothing_about_them(
    homes, carried, spawnable, value
) -> None:
    (homes["config"] / "settings.json").write_text(json.dumps({"spinnerTipsEnabled": value}), encoding="utf-8")
    convenience_wiring.install_hooks_gated("claude", claude_hooks.install_hooks, str(homes["port"]))

    spawned = await _spawn("claude")

    assert _flag(claude_hooks.pane_settings_path()) in spawned
    assert "quiet-tips" not in spawned


@pytest.mark.asyncio
async def test_a_user_who_names_tips_and_carries_no_hooks_gets_no_settings(homes, carried, spawnable) -> None:
    (homes["config"] / "settings.json").write_text(json.dumps({"spinnerTipsEnabled": True}), encoding="utf-8")

    assert "--settings" not in await _spawn("claude")


@pytest.mark.asyncio
async def test_a_command_naming_its_own_settings_is_left_alone(homes, carried, spawnable, tmp_path) -> None:
    own = tmp_path / "mine.json"
    own.write_text("{}", encoding="utf-8")

    spawned = await _spawn(f"claude {_flag(own)}")

    assert spawned.count("--settings") == 1
    assert "quiet-tips" not in spawned


@pytest.mark.asyncio
async def test_a_login_pane_gets_nothing_about_tips(homes, carried, spawnable) -> None:
    assert "--settings" not in await _spawn("claude", is_login=True)


# ── the user's settings files ──────────────────────────────────────────────


@pytest.mark.parametrize("name", ["settings.json", "settings.local.json"])
def test_a_project_setting_counts_as_the_users(tmp_path, name) -> None:
    project = tmp_path / "project"
    (project / ".claude").mkdir(parents=True)
    (project / ".claude" / name).write_text(json.dumps({"spinnerTipsEnabled": True}), encoding="utf-8")

    assert claude_hooks.user_sets_spinner_tips(tmp_path / "config", str(project))
    assert claude_hooks.quiet_spinner_tips("claude", config_dir=tmp_path / "config", cwd=str(project)) == "claude"


def test_an_account_dir_is_where_the_user_setting_is_read(tmp_path, homes) -> None:
    account = tmp_path / "account"
    account.mkdir()
    (account / "settings.json").write_text(json.dumps({"spinnerTipsEnabled": True}), encoding="utf-8")

    assert claude_hooks.quiet_spinner_tips("claude", config_dir=account, cwd="") == "claude"
    assert "quiet-tips" in claude_hooks.quiet_spinner_tips("claude", config_dir=homes["config"], cwd="")


def test_an_unreadable_user_file_does_not_count(tmp_path) -> None:
    (tmp_path / "settings.json").write_text("{not json", encoding="utf-8")

    assert not claude_hooks.user_sets_spinner_tips(tmp_path, "")


# ── Navide's other settings files ──────────────────────────────────────────


def test_the_fail_closed_file_is_swapped_for_its_quiet_copy(homes, carried) -> None:
    convenience_wiring.install_hooks_gated("claude", claude_hooks.install_hooks, str(homes["port"]))
    fail_closed = guard_fail_closed.claude_settings(str(homes["port"]))
    command = ["/bin/zsh", "-lc", f"claude {_flag(fail_closed)}"]

    quieted = claude_hooks.quiet_spinner_tips(command, config_dir=homes["config"], cwd="")

    quiet = claude_hooks.quiet_tips_path(fail_closed)
    assert quieted[-1] == f"claude {_flag(quiet)}"
    assert _read(quiet) == {**_read(fail_closed), **QUIET}


def test_rewriting_the_pane_file_refreshes_its_quiet_copy(homes, carried) -> None:
    port = str(homes["port"])
    pane = claude_hooks.prepare_pane_settings(port, frozenset())
    claude_hooks.quiet_spinner_tips("claude", config_dir=homes["config"], cwd="")
    claude_hooks.quiet_spinner_tips(f"claude {_flag(pane)}", config_dir=homes["config"], cwd="")
    quiet = claude_hooks.quiet_tips_path(pane)

    claude_hooks.prepare_pane_settings(port, frozenset({"Notification:notification"}))

    assert "Notification" not in _read(pane)["hooks"]
    assert _read(quiet) == {**_read(pane), **QUIET}


def test_a_quiet_copy_that_cannot_be_written_leaves_the_command_alone(homes, monkeypatch, caplog) -> None:
    def broken(*_a: Any, **_k: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(claude_hooks, "_write_quiet_tips", broken)

    assert claude_hooks.quiet_spinner_tips("claude", config_dir=homes["config"], cwd="") == "claude"
    assert "spinner tips left on" in caplog.text


# ── remote panes (0.2.55) ──────────────────────────────────────────────────
#
# A remote pane's claude runs on another host or in a container, where the
# user's settings files live: the check runs there, in sh, before claude.


@pytest.fixture
def remote_shell(tmp_path):
    import os
    import shutil

    if os.name == "nt" or not shutil.which("sh"):
        pytest.skip("needs a POSIX sh")
    bin_dir, home, project = tmp_path / "bin", tmp_path / "home", tmp_path / "project"
    for folder in (bin_dir, home / ".claude", project / ".claude"):
        folder.mkdir(parents=True)
    claude = bin_dir / "claude"
    claude.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n', encoding="utf-8")
    claude.chmod(0o755)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(home)}
    return {"env": env, "home": home, "project": project}


def _remote_claude_argv(shell: dict[str, Any]) -> list[str]:
    import subprocess

    from agent_team_backend import remote_devcontainer as rd

    argv = rd.cli_argv("claude", "http://127.0.0.1:45000/plan-mcp?pane=p1")
    done = subprocess.run(argv, capture_output=True, env=shell["env"], cwd=shell["project"], timeout=10, check=True)
    return done.stdout.decode().splitlines()


def test_a_remote_claude_starts_with_tips_off(remote_shell) -> None:
    got = _remote_claude_argv(remote_shell)

    assert "--mcp-config" in got
    assert json.loads(got[got.index("--settings") + 1]) == QUIET


@pytest.mark.parametrize("where", ["home", "project", "project-local", "config-dir"])
def test_a_remote_users_own_tips_setting_is_left_alone(remote_shell, where) -> None:
    files = {
        "home": remote_shell["home"] / ".claude" / "settings.json",
        "project": remote_shell["project"] / ".claude" / "settings.json",
        "project-local": remote_shell["project"] / ".claude" / "settings.local.json",
        "config-dir": remote_shell["home"] / "account" / "settings.json",
    }
    files[where].parent.mkdir(parents=True, exist_ok=True)
    files[where].write_text(json.dumps({"spinnerTipsEnabled": True}), encoding="utf-8")
    if where == "config-dir":
        remote_shell["env"]["CLAUDE_CONFIG_DIR"] = str(files[where].parent)

    got = _remote_claude_argv(remote_shell)

    assert "--mcp-config" in got and "--settings" not in got
