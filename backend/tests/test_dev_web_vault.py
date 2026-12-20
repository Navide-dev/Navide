"""Dev web mode's file vault: app secrets in 0600 files under the run dir.

The isolated dev web backend cannot reach the Keychain (devWebPlugin.ts puts a
fake `security` first on PATH and sandbox-exec denies the real one), so the
launcher points the vault at files instead. It must stay inert everywhere
else and must never write outside NAVIDE_DEV_WEB_DIR.
"""

from __future__ import annotations

import ast
import os
import secrets
import stat
import sys
from pathlib import Path

import pytest

from agent_team_backend import cloud_secrets
from agent_team_backend.credential_vault import CredentialVault
from agent_team_backend.dev_web_vault import DevWebVaultError

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX mode bits")


class _NoKeychain:
    """A security runner that records calls and answers "not found"."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str], input_text: str | None = None) -> tuple[int, str]:
        self.calls.append(args)
        return 44, "The specified item could not be found in the keychain."


def _env(monkeypatch, run_dir: Path, secrets_dir: Path, *, flag: str | None = "1") -> None:
    if flag is None:
        monkeypatch.delenv("NAVIDE_DEV_WEB", raising=False)
    else:
        monkeypatch.setenv("NAVIDE_DEV_WEB", flag)
    monkeypatch.setenv("NAVIDE_DEV_WEB_DIR", str(run_dir))
    monkeypatch.setenv("NAVIDE_DEV_WEB_SECRETS_DIR", str(secrets_dir))


def _vault(tmp_path: Path, runner: _NoKeychain) -> CredentialVault:
    return CredentialVault(root=tmp_path / "profiles", security_runner=runner, platform="darwin")


@posix_only
def test_round_trip_in_owner_only_files(tmp_path, monkeypatch):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    _env(monkeypatch, run_dir, run_dir / "secrets")
    runner = _NoKeychain()
    vault = _vault(tmp_path, runner)
    value = secrets.token_hex(16)

    vault.write_app_secret("navide-server-token", value)
    path = vault.app_secret_path("navide-server-token")

    assert vault.read_app_secret("navide-server-token") == value
    assert path.parent == Path(os.path.realpath(run_dir / "secrets"))
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    vault.write_app_secret("navide-server-token", None)
    assert not path.exists()
    assert vault.read_app_secret("navide-server-token") is None
    assert runner.calls == []  # the Keychain was never asked


def test_cloud_secrets_write_to_the_file_vault(tmp_path, monkeypatch):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    _env(monkeypatch, run_dir, run_dir / "secrets")
    runner = _NoKeychain()
    vault = _vault(tmp_path, runner)
    value = secrets.token_hex(16)

    cloud_secrets.write(vault, "navide-server-token", value)

    assert vault.read_app_secret("navide-server-token") == value
    assert runner.calls == []


@pytest.mark.parametrize("where", ["outside", "root", "escape"])
def test_refuses_a_secrets_dir_outside_the_run_dir(tmp_path, monkeypatch, where):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    outside = tmp_path / "elsewhere"
    target = {
        "outside": outside,
        "root": run_dir,
        "escape": run_dir / ".." / "elsewhere",
    }[where]
    _env(monkeypatch, run_dir, target)

    with pytest.raises(DevWebVaultError):
        _vault(tmp_path, _NoKeychain())
    assert not outside.exists()


@posix_only
def test_refuses_a_symlink_that_leads_outside_the_run_dir(tmp_path, monkeypatch):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (run_dir / "secrets").symlink_to(outside)
    _env(monkeypatch, run_dir, run_dir / "secrets")

    with pytest.raises(DevWebVaultError):
        _vault(tmp_path, _NoKeychain())


def test_refuses_without_a_run_dir(tmp_path, monkeypatch):
    _env(monkeypatch, tmp_path, tmp_path / "secrets")
    monkeypatch.delenv("NAVIDE_DEV_WEB_DIR")

    with pytest.raises(DevWebVaultError):
        _vault(tmp_path, _NoKeychain())


@pytest.mark.parametrize("flag", [None, "0", "true"])
def test_inactive_without_navide_dev_web_1(tmp_path, monkeypatch, flag):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    _env(monkeypatch, run_dir, run_dir / "secrets", flag=flag)
    runner = _NoKeychain()
    vault = _vault(tmp_path, runner)

    assert vault.read_app_secret("navide-server-token") is None
    assert runner.calls and runner.calls[0][0] == "find-generic-password"
    assert not (run_dir / "secrets").exists()


def test_release_builds_exclude_the_module():
    spec = Path(__file__).resolve().parents[1] / "agent_team_backend.spec"
    tree = ast.parse(spec.read_text(encoding="utf-8"))
    excludes: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == "excludes":
            excludes = list(ast.literal_eval(node.value))
    assert "agent_team_backend.dev_web_vault" in excludes
