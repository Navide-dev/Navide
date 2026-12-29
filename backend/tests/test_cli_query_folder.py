"""A CLI that is only asked something (usage, version, a list) starts in a folder
of Navide's own, not in the one Navide happened to be started from."""

from __future__ import annotations

import ast
import asyncio
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_team_backend import (
    app, applog, claude_hooks, cli_extensions, cli_vendors, onboarding_deps, osplat, review_project,
)
from agent_team_backend.cli_vendors import antigravity, claude, grok, muse, registry
from agent_team_backend.guard import runtime

BINARY = __file__  # any file that is there; nothing here is started
DEP = replace(registry.VENDORS["claude"].install_dep, identity_regex="x")

QUERIES = {
    "claude usage": lambda: claude.read_usage_panel(BINARY),
    "claude sign-in": lambda: claude._run_probe(BINARY, 1),
    "antigravity usage": lambda: antigravity._read_agy_usage(BINARY),
    "grok usage": lambda: grok.grok_billing_rpc(BINARY),
    "muse models": lambda: muse._run_list_models(),
    "extensions": lambda: cli_extensions._run_readonly([BINARY], 1),
    "version before a pane": lambda: app._run_spawn_probe([BINARY]),
    "version for the hooks": lambda: claude_hooks._probe_claude_version(),
    "version for a review": lambda: review_project.cli_doubt(BINARY),
    "version on the setup page": lambda: onboarding_deps.detect_dep(DEP),
    "which tool it is": lambda: onboarding_deps._is_that_tool(DEP, BINARY),
    "npm latest version": lambda: onboarding_deps._npm_query("x-cli"),
    "npm folder": lambda: onboarding_deps._npm_global_bin_dirs(),
    "another copy of it": lambda: onboarding_deps._probe_alternate(DEP, BINARY),
}


@pytest.fixture
def started_in(monkeypatch: pytest.MonkeyPatch) -> list[str | None]:
    """The folder each process was to be started in; none is."""
    seen: list[str | None] = []

    def start(*_a, **kwargs):
        seen.append(kwargs.get("cwd"))
        raise OSError("not started")

    async def start_async(*_a, **kwargs):
        start(**kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", start_async)
    monkeypatch.setattr(subprocess, "run", start)
    monkeypatch.setattr(subprocess, "Popen", start)
    monkeypatch.setattr("shutil.which", lambda *_a, **_k: BINARY)
    monkeypatch.setattr(osplat.paths, "resolve_program", lambda *_a, **_k: BINARY)
    monkeypatch.setattr(osplat.paths, "launch_argv", lambda program, args: [program, *args])
    monkeypatch.setattr(onboarding_deps, "resolve_executable", lambda *_a, **_k: BINARY)
    monkeypatch.setattr(onboarding_deps, "_IDENTITY_CACHE", {})
    monkeypatch.setattr(review_project, "_versions", {})
    return seen


@pytest.mark.parametrize("guard", [True, False])
@pytest.mark.parametrize("query", QUERIES)
async def test_a_query_starts_in_navides_own_folder(tmp_path, monkeypatch, started_in, query, guard) -> None:
    monkeypatch.setattr(runtime, "store", lambda: SimpleNamespace(master_enabled=lambda: guard))
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    try:
        answer = QUERIES[query]()
        if asyncio.iscoroutine(answer):
            await answer
    except OSError:
        pass
    assert started_in and set(started_in) == {applog.cli_query_dir()}
    assert not list(project.iterdir())


def test_the_folder_is_the_empty_one_ai_rewrites_run_in(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT_TEAM_DATA_DIR", str(tmp_path / "data"))
    assert applog.CLI_QUERY_FOLDER == "editor-rewrite"
    folder = Path(applog.cli_query_dir())
    assert folder == tmp_path / "data" / "editor-rewrite"
    assert folder.is_dir() and not list(folder.iterdir())
    assert applog.cli_query_dir() == str(folder)  # there already


def test_the_home_folder_when_it_cannot_be_made(tmp_path, monkeypatch) -> None:
    (tmp_path / "data").write_text("")  # a file where the data folder should be
    monkeypatch.setenv("AGENT_TEAM_DATA_DIR", str(tmp_path / "data"))
    assert applog.cli_query_dir() == str(Path.home())


def test_one_word_makes_it_the_home_folder(monkeypatch) -> None:
    monkeypatch.setattr(applog, "CLI_QUERY_FOLDER", "~")
    assert Path(applog.cli_query_dir()) == Path.home()


def test_every_process_a_vendor_starts_names_its_folder() -> None:
    """Besides those that are no AI CLI: the keychain tool and GitHub's own."""
    unnamed = set()
    for file in Path(cli_vendors.__file__).parent.glob("*.py"):
        tree = ast.parse(file.read_text(encoding="utf-8"))
        for function in ast.walk(tree):
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for call in ast.walk(function):
                if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                        and call.func.attr in ("create_subprocess_exec", "run", "Popen")
                        and ast.unparse(call.func.value) in ("asyncio", "subprocess")
                        and "cwd" not in {k.arg for k in call.keywords}):
                    unnamed.add(function.name)
    assert unnamed == {"read_claude_credentials", "read_cursor_credentials", "_copilot_gh_token"}


@pytest.mark.parametrize("query", ["npm latest version", "npm folder"])
def test_npm_still_finds_the_users_own_settings(monkeypatch, started_in, query) -> None:
    """npm finds them by HOME, which it gets as it is: only the folder changes."""
    given: list[dict] = []

    def run(*_a, **kwargs):
        given.append(kwargs)
        raise OSError("not started")

    monkeypatch.setattr(subprocess, "run", run)
    QUERIES[query]()
    assert [kwargs["cwd"] for kwargs in given] == [applog.cli_query_dir()]
    assert "env" not in given[0]
