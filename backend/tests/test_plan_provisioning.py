"""Unit tests for workspace plan-asset provisioning."""

import hashlib
import subprocess
from pathlib import Path

import pytest

from agent_team_backend import plan_provisioning
from agent_team_backend.plan_provisioning import (
    SPEC_FILENAME,
    TEMPLATE_FILENAME,
    ensure_plan_assets,
    plan_spec_exists,
)


def _plans_dir(workspace: Path) -> Path:
    return workspace / ".agent-team" / "plans"


def test_fresh_workspace_provisions_spec_and_template(tmp_path):
    assert ensure_plan_assets(str(tmp_path)) is True

    spec = _plans_dir(tmp_path) / SPEC_FILENAME
    template = _plans_dir(tmp_path) / TEMPLATE_FILENAME
    assert spec.is_file()
    assert template.is_file()
    assert "provisioned by Navide, spec-version: 3" in spec.read_text(encoding="utf-8")

    tpl_text = template.read_text(encoding="utf-8")
    # Workspace name substituted into the eyebrow; placeholder gone.
    assert f"{tmp_path.name} · Plan" in tpl_text
    assert "{{WORKSPACE_NAME}}" not in tpl_text
    # Validation stays a per-project placeholder.
    assert "fill in this project's verification commands" in tpl_text

    assert plan_spec_exists(str(tmp_path)) is True


def test_existing_files_are_never_overwritten(tmp_path):
    plans = _plans_dir(tmp_path)
    plans.mkdir(parents=True)
    (plans / SPEC_FILENAME).write_text("custom spec", encoding="utf-8")
    (plans / TEMPLATE_FILENAME).write_text("custom template", encoding="utf-8")

    assert ensure_plan_assets(str(tmp_path)) is True

    assert (plans / SPEC_FILENAME).read_text(encoding="utf-8") == "custom spec"
    assert (plans / TEMPLATE_FILENAME).read_text(encoding="utf-8") == "custom template"


def test_partial_install_fills_only_missing_files(tmp_path):
    plans = _plans_dir(tmp_path)
    plans.mkdir(parents=True)
    (plans / SPEC_FILENAME).write_text("custom spec", encoding="utf-8")

    assert ensure_plan_assets(str(tmp_path)) is True

    # Pre-existing spec untouched; missing template filled in.
    assert (plans / SPEC_FILENAME).read_text(encoding="utf-8") == "custom spec"
    tpl_text = (plans / TEMPLATE_FILENAME).read_text(encoding="utf-8")
    assert f"{tmp_path.name} · Plan" in tpl_text


def test_write_failure_is_swallowed(tmp_path, monkeypatch):
    def boom(self, *args, **kwargs):
        raise OSError("read-only file system")

    monkeypatch.setattr(Path, "write_text", boom)

    # Must not raise; reports the spec as unavailable.
    assert ensure_plan_assets(str(tmp_path)) is False


def test_missing_or_empty_workspace_returns_false(tmp_path):
    assert ensure_plan_assets("") is False
    assert ensure_plan_assets(str(tmp_path / "does-not-exist")) is False
    assert plan_spec_exists("") is False
    assert plan_spec_exists(str(tmp_path)) is False


def test_subdirectory_of_a_repo_provisions_into_the_repo_root(tmp_path):
    """Provisioning per opened folder is what scatters a project's plans."""
    (tmp_path / ".git").mkdir()
    subdir = tmp_path / "backend" / "src"
    subdir.mkdir(parents=True)

    assert ensure_plan_assets(str(subdir)) is True

    assert (_plans_dir(tmp_path) / SPEC_FILENAME).is_file()
    assert not (subdir / ".agent-team").exists()
    # The subdirectory reports the spec as present — same resolution both ways.
    assert plan_spec_exists(str(subdir)) is True


def test_a_container_folder_stays_its_own_plan_root(tmp_path):
    """No repository above it, so the folder the user opened is the root."""
    assert ensure_plan_assets(str(tmp_path)) is True
    assert (_plans_dir(tmp_path) / SPEC_FILENAME).is_file()


_BUNDLED_SPEC = Path(plan_provisioning.__file__).parent / "plan_assets" / SPEC_FILENAME


# The spec the current one replaced, kept as a file: the upgrade tests must not
# depend on git history, which CI's depth-1 checkout does not have.
_PREVIOUS_SPEC = (Path(__file__).parent / "data" / "plan_spec_v2.md").read_bytes()


def _earlier_specs() -> list[bytes]:
    """Every _spec.md an earlier commit shipped, read from git history."""
    repo = Path(plan_provisioning.__file__).parents[2]
    rel = "backend/agent_team_backend/plan_assets/_spec.md"
    try:
        shallow = subprocess.run(
            ["git", "rev-parse", "--is-shallow-repository"], cwd=repo, check=True,
            capture_output=True, text=True,
        ).stdout.strip()
        commits = subprocess.run(
            ["git", "log", "--format=%H", "--", rel], cwd=repo, check=True,
            capture_output=True, text=True,
        ).stdout.split()
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git history is not available; runs in the release gate with full history")
    if shallow == "true":
        pytest.skip("shallow clone (CI checks out depth 1); runs in the release gate with full history")
    current = _BUNDLED_SPEC.read_bytes()
    blobs = {
        subprocess.run(["git", "show", f"{c}:{rel}"], cwd=repo, check=True, capture_output=True).stdout
        for c in commits
    }
    return [b for b in blobs if b != current]


def test_every_earlier_bundled_spec_is_known_as_superseded():
    earlier = _earlier_specs()
    assert earlier
    for blob in earlier:
        assert hashlib.sha256(blob).hexdigest() in plan_provisioning._SUPERSEDED_SPEC_SHA256  # noqa: SLF001
    current = hashlib.sha256(_BUNDLED_SPEC.read_bytes()).hexdigest()
    assert current not in plan_provisioning._SUPERSEDED_SPEC_SHA256  # noqa: SLF001


def test_the_previous_spec_fixture_is_a_superseded_spec():
    assert _PREVIOUS_SPEC != _BUNDLED_SPEC.read_bytes()
    assert hashlib.sha256(_PREVIOUS_SPEC).hexdigest() in plan_provisioning._SUPERSEDED_SPEC_SHA256  # noqa: SLF001


@pytest.mark.parametrize("windows_text_mode", [False, True])
@pytest.mark.parametrize("upgrade", [False, True])
def test_written_assets_are_byte_for_byte_the_bundled_ones(tmp_path, monkeypatch, windows_text_mode, upgrade):
    if windows_text_mode:
        # What Windows text mode does to a write without newline="\n", on any host.
        real = Path.write_text

        def text_mode(self, data, encoding=None, errors=None, newline=None):
            if newline is None:
                data = data.replace("\n", "\r\n")
            return real(self, data, encoding=encoding, errors=errors, newline=newline)

        monkeypatch.setattr(Path, "write_text", text_mode)
    plans = _plans_dir(tmp_path)
    if upgrade:
        plans.mkdir(parents=True)
        (plans / SPEC_FILENAME).write_bytes(_PREVIOUS_SPEC.replace(b"\n", b"\r\n"))

    assert ensure_plan_assets(str(tmp_path)) is True

    assets = _BUNDLED_SPEC.parent
    assert (plans / SPEC_FILENAME).read_bytes() == _BUNDLED_SPEC.read_bytes()
    template = (assets / TEMPLATE_FILENAME).read_bytes().replace(b"{{WORKSPACE_NAME}}", tmp_path.name.encode())
    assert (plans / TEMPLATE_FILENAME).read_bytes() == template


@pytest.mark.parametrize("crlf", [False, True])
def test_an_unedited_earlier_spec_is_upgraded(tmp_path, crlf):
    old = _PREVIOUS_SPEC
    if crlf:
        old = old.replace(b"\n", b"\r\n")
    plans = _plans_dir(tmp_path)
    plans.mkdir(parents=True)
    (plans / SPEC_FILENAME).write_bytes(old)
    (plans / TEMPLATE_FILENAME).write_text("custom template", encoding="utf-8")

    assert ensure_plan_assets(str(tmp_path)) is True

    assert (plans / SPEC_FILENAME).read_bytes() == _BUNDLED_SPEC.read_bytes()
    assert (plans / TEMPLATE_FILENAME).read_text(encoding="utf-8") == "custom template"


def test_an_edited_earlier_spec_is_left_alone(tmp_path):
    edited = _PREVIOUS_SPEC + b"\nProject rule: keep plans short.\n"
    plans = _plans_dir(tmp_path)
    plans.mkdir(parents=True)
    (plans / SPEC_FILENAME).write_bytes(edited)

    assert ensure_plan_assets(str(tmp_path)) is True

    assert (plans / SPEC_FILENAME).read_bytes() == edited


def test_a_symlinked_earlier_spec_is_never_written_through(tmp_path):
    outside = tmp_path / "outside.md"
    outside.write_bytes(_PREVIOUS_SPEC)
    plans = _plans_dir(tmp_path / "ws")
    plans.mkdir(parents=True)
    (plans / SPEC_FILENAME).symlink_to(outside)

    assert ensure_plan_assets(str(tmp_path / "ws")) is True

    assert outside.read_bytes() == _PREVIOUS_SPEC
