"""An isolated backend (dev web mode) never reads the user's real home.

The readers below look the home up in the password database so a shimmed
``$HOME`` cannot redirect them. Under ``AGENT_TEAM_ISOLATED_HOME=1`` they must
use the scratch ``$HOME`` instead; without it they keep the passwd entry.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from agent_team_backend import native_mcp, native_skills, skills_store
from agent_team_backend.mcp_server import pane_home
from agent_team_backend.skills import skills_wiring
from tests.cli_regression.support.isolation import backend_locations, isolated_environment, outside

READERS = [native_skills._home, skills_store._real_home, native_mcp._home,
           pane_home.real_home, skills_wiring.real_home]


@pytest.mark.parametrize("reader", READERS, ids=lambda f: f"{f.__module__}.{f.__name__}")
def test_isolated_backend_resolves_home_to_scratch_home(reader, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))  # Path.home() on Windows
    monkeypatch.setenv("AGENT_TEAM_ISOLATED_HOME", "1")
    assert reader() == tmp_path


@pytest.mark.parametrize("reader", READERS, ids=lambda f: f"{f.__module__}.{f.__name__}")
def test_without_the_flag_the_passwd_home_still_wins_over_home(reader, tmp_path, monkeypatch):
    pwd = pytest.importorskip("pwd")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("AGENT_TEAM_ISOLATED_HOME", raising=False)
    assert reader() == Path(pwd.getpwuid(os.getuid()).pw_dir)


def test_these_tests_run_in_the_temporary_folder():
    assert os.environ.get("AGENT_TEAM_ISOLATED_HOME") == "1"
    assert outside(backend_locations(), Path(tempfile.gettempdir())) == {}


def _asked_in_a_new_process(env: dict[str, str]) -> dict[str, Path]:
    """Where a backend with this environment would keep things. Starts none:
    fixtures replace some of the readers in this process, not in a new one."""
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    script = ("import json; from tests.cli_regression.support.isolation import backend_locations; "
              "print(json.dumps({name: str(path) for name, path in backend_locations().items()}))")
    done = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, check=True)
    return {name: Path(path) for name, path in json.loads(done.stdout.splitlines()[-1]).items()}


def test_a_backend_started_by_a_test_stays_in_its_folder(tmp_path, monkeypatch):
    monkeypatch.delenv("AGENT_TEAM_ISOLATED_HOME")
    assert outside(_asked_in_a_new_process(isolated_environment(tmp_path)), tmp_path) == {}


def test_a_dropped_setting_is_noticed(tmp_path):
    pytest.importorskip("pwd")  # without it the backend always follows HOME
    env = isolated_environment(tmp_path)
    del env["AGENT_TEAM_ISOLATED_HOME"]
    locations = _asked_in_a_new_process(env)
    assert set(outside(locations, tmp_path)) == set(locations) - {"app data"}


BACKENDS = ["agent_team_backend", "tests.cli_regression.support.backend_entry"]
# The program does not exist, so nothing starts even if the check is gone.
_START = """
import os, subprocess, sys
try:
    subprocess.Popen([sys.argv[1], "-u", "-m", sys.argv[2]], env=None if sys.argv[3] == "inherited" else {})
except Exception as err:
    print(type(err).__name__, err)
"""


@pytest.mark.parametrize("module", BACKENDS)
@pytest.mark.parametrize("env", ["inherited", "empty"])
def test_a_backend_without_the_setting_is_not_started(module, env, tmp_path, monkeypatch):
    monkeypatch.delenv("AGENT_TEAM_ISOLATED_HOME")
    missing = str(tmp_path / "no-such-python")
    with pytest.raises(RuntimeError, match="AGENT_TEAM_ISOLATED_HOME"):
        subprocess.Popen([missing, "-u", "-m", module], env=None if env == "inherited" else {})
    # The same in a Python process a test starts.
    done = subprocess.run([sys.executable, "-c", _START, missing, module, env], capture_output=True, text=True, check=True)
    assert done.stdout.startswith("RuntimeError") and "AGENT_TEAM_ISOLATED_HOME" in done.stdout


@pytest.mark.parametrize("module", [*BACKENDS, "agent_team_backend.mobile_settings"])
def test_with_the_setting_the_start_goes_ahead(module, tmp_path):
    missing = str(tmp_path / "no-such-python")
    with pytest.raises(FileNotFoundError):
        subprocess.Popen([missing, "-m", module])
    done = subprocess.run([sys.executable, "-c", _START, missing, module, "inherited"], capture_output=True, text=True, check=True)
    assert done.stdout.startswith("FileNotFoundError")
