"""--prewarm maps the bundle's native files ahead of the backend, and nothing else.

What Defender does with the mapping was measured on a Windows VM (see the
module docstring); here: what the mode reads, that it never fails anyone, and
that it runs before, and without, the rest of the backend.
"""

from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from agent_team_backend import prewarm


def _bundle(tmp_path: Path) -> Path:
    root = tmp_path / "_internal"
    for rel in ("python312.dll", "a/_x.cp312-win_arm64.pyd", "a/b/LIB.DLL", "a/readme.txt", "base_library.zip"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(b"x")
    return root


def test_native_files_are_every_pyd_and_dll_under_the_root(tmp_path):
    root = _bundle(tmp_path)
    assert [Path(p).relative_to(root).as_posix() for p in prewarm.native_files(str(root))] == [
        "a/_x.cp312-win_arm64.pyd", "a/b/LIB.DLL", "python312.dll",
    ]


def test_the_frozen_bundle_is_mapped_until_the_deadline(tmp_path, monkeypatch, capsys):
    root = _bundle(tmp_path)
    seen: list[tuple[list[str], float]] = []
    monkeypatch.setattr(sys, "_MEIPASS", str(root), raising=False)
    monkeypatch.setitem(prewarm._MAPPERS, sys.platform, lambda paths, deadline: seen.append((paths, deadline)) or 2)
    assert prewarm.main() == 0
    (paths, _deadline), = seen
    assert paths == prewarm.native_files(str(root))
    assert "prewarm: mapped 2/3 native files" in capsys.readouterr().err


def test_a_failure_ends_quietly_with_the_error_type_only(tmp_path, monkeypatch, capsys):
    root = _bundle(tmp_path)
    monkeypatch.setattr(sys, "_MEIPASS", str(root), raising=False)

    def boom(_paths, _deadline):
        raise OSError(f"cannot map {root}")

    monkeypatch.setitem(prewarm._MAPPERS, sys.platform, boom)
    assert prewarm.main() == 0
    err = capsys.readouterr().err
    assert err.strip() == "prewarm: stopped (OSError)"
    assert str(root) not in err


def test_only_windows_has_anything_to_warm():
    assert prewarm._MAPPERS.keys() == {"win32"}  # macOS and Linux paths are unchanged


def test_nothing_runs_outside_a_frozen_bundle(monkeypatch, capsys):
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    monkeypatch.setitem(prewarm._MAPPERS, sys.platform, lambda *_: pytest.fail("mapped without a bundle"))
    assert prewarm.main() == 0
    assert "nothing to do" in capsys.readouterr().err


def test_the_flag_runs_before_and_without_the_rest_of_the_backend():
    # Importing the backend is what maps the native files one by one; the
    # prewarm process must not, and must not listen or touch a data dir.
    probe = textwrap.dedent(
        """
        import runpy, sys
        sys.argv = ["agent_team_backend", "--prewarm"]
        try:
            runpy.run_module("agent_team_backend", run_name="__main__")
        except SystemExit as stop:
            code = stop.code
        loaded = sorted(m for m in sys.modules if m.startswith("agent_team_backend"))
        print("EXIT", code)
        print("LOADED", ",".join(loaded))
        print("UVICORN", "uvicorn" in sys.modules)
        """
    )
    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, timeout=60, check=True)
    lines = dict(line.split(" ", 1) for line in out.stdout.splitlines())
    assert lines["EXIT"] == "0"
    # runpy runs __main__ without registering it; prewarm is the only module it imported.
    assert lines["LOADED"] == "agent_team_backend,agent_team_backend.prewarm"
    assert lines["UVICORN"] == "False"
