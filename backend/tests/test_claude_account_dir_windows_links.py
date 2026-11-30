"""Account dirs on a Windows box that cannot create symlinks (no Developer
Mode, not elevated: ``WinError 1314``). The shared ``projects`` store used to
be drained into the real home and then left unlinked, so every ``claude
--resume`` of a pinned pane answered "No conversation found". Junctions need no
privilege; when no link can be made at all, nothing is moved. Files
(settings.json, history.jsonl) are shared by hardlink, else by a copy
reconciled on every spawn. The platform answer comes from a fake osplat. Tmp
homes and fake session ids only."""

from __future__ import annotations

import errno
import os
from pathlib import Path

import pytest

from agent_team_backend import credential_vault as cv
from agent_team_backend import osplat
from agent_team_backend.credential_vault import CredentialVault
from tests.test_credential_vault import FakeSecurity

SID = "00000000-0000-4000-8000-000000000001"
PROJECT = "C--Users-Robert-Desktop-Robert-Dev"


def _vault(tmp_path: Path, platform: str, **kw) -> CredentialVault:
    return CredentialVault(
        root=tmp_path / "root",
        real_home=tmp_path / "home",
        security_runner=FakeSecurity(),
        platform=platform,
        **kw,
    )


def _no_symlinks(
    monkeypatch: pytest.MonkeyPatch,
    _vault: CredentialVault | None = None,
    *,
    dirs: tuple[str, ...] = ("junction",),
    files: tuple[str, ...] = ("hardlink", "copy"),
) -> None:
    """A fake osplat answering as Windows without Developer Mode does (or
    with *dirs*/*files* for another box), and symlinks that fail with 1314."""

    def refuse(self, *_a, **_k):
        raise OSError(errno.EPERM, "A required privilege is not held by the client")

    monkeypatch.setattr(
        osplat.paths, "shared_link_methods", lambda *, is_dir: dirs if is_dir else files
    )
    monkeypatch.setattr(Path, "symlink_to", refuse)


def _no_hardlinks(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real home on another volume: an NTFS hardlink cannot cross it."""

    def cross_volume(*_a, **_k):
        raise OSError(errno.EXDEV, "The system cannot move the file to a different disk drive")

    monkeypatch.setattr(cv.os, "link", cross_volume)


def _fake_junctions(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Stand in for _winapi.CreateJunction with a plain os.symlink (which
    the patched Path.symlink_to does not block)."""
    made: list[tuple[str, str]] = []

    def junction(target: Path, link: Path) -> None:
        made.append((os.fspath(target), os.fspath(link)))
        os.symlink(target, link, target_is_directory=True)

    monkeypatch.setattr(cv, "_create_junction", junction)
    return made


def _write_transcript(projects: Path) -> Path:
    path = projects / PROJECT / f"{SID}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}\n", encoding="utf-8")
    return path


def _real(tmp_path: Path) -> Path:
    real = tmp_path / "home" / ".claude"
    (real / "projects").mkdir(parents=True)
    (real / "settings.json").write_text("{}", encoding="utf-8")
    return real


def test_windows_without_symlinks_links_projects_with_a_junction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vault = _vault(tmp_path, "win32")
    _no_symlinks(monkeypatch, vault)
    made = _fake_junctions(monkeypatch)
    real = _real(tmp_path)
    directory = vault.prepare_account_dir("p1")
    assert (directory / "projects").resolve() == (real / "projects").resolve()
    assert [link for _t, link in made] == [os.fspath(directory / "projects")]
    # A file cannot be a junction: settings.json is one file by hardlink.
    assert os.path.samefile(directory / "settings.json", real / "settings.json")


def test_resume_survives_a_second_spawn_without_symlinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The field failure: the transcript a pinned pane wrote must still be
    visible from its config dir on the next spawn (its --resume)."""
    vault = _vault(tmp_path, "win32")
    _no_symlinks(monkeypatch, vault)
    _fake_junctions(monkeypatch)
    _real(tmp_path)
    directory = vault.prepare_account_dir("p1")
    _write_transcript(directory / "projects")
    directory = vault.prepare_account_dir("p1")
    assert (directory / "projects" / PROJECT / f"{SID}.jsonl").is_file()


def test_a_real_projects_dir_is_merged_then_junctioned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A dir left by an earlier build that could not link is drained into the
    real home only because a junction can then take its place."""
    vault = _vault(tmp_path, "win32")
    _no_symlinks(monkeypatch, vault)
    _fake_junctions(monkeypatch)
    real = _real(tmp_path)
    directory = vault.account_dir_path("p1")
    _write_transcript(directory / "projects")
    vault.prepare_account_dir("p1")
    assert (real / "projects" / PROJECT / f"{SID}.jsonl").is_file()
    assert (directory / "projects" / PROJECT / f"{SID}.jsonl").is_file()


def test_no_link_possible_leaves_the_sessions_where_they_are(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Neither a symlink nor a junction: never drain the store into the real
    home, or the CLI on this config dir loses every session (WinError 1314)."""
    vault = _vault(tmp_path, "win32")
    _no_symlinks(monkeypatch, vault)

    def junction_fails(target: Path, link: Path) -> None:
        raise OSError(errno.EINVAL, "junctions unsupported on this volume")

    monkeypatch.setattr(cv, "_create_junction", junction_fails)
    real = _real(tmp_path)
    directory = vault.account_dir_path("p1")
    transcript = _write_transcript(directory / "projects")
    vault.prepare_account_dir("p1")
    assert transcript.is_file()
    assert not (real / "projects" / PROJECT).exists()


def test_no_link_method_at_all_moves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Off Windows there is no junction to fall back on: a store that cannot
    be linked stays in place."""
    vault = _vault(tmp_path, "linux")
    _no_symlinks(monkeypatch, vault, dirs=(), files=())
    real = _real(tmp_path)
    directory = vault.account_dir_path("p1")
    transcript = _write_transcript(directory / "projects")
    vault.prepare_account_dir("p1")
    assert transcript.is_file()
    assert not (real / "projects" / PROJECT).exists()


def test_account_dir_unshared_names_the_entries_left_unlinked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vault = _vault(tmp_path, "win32")
    _no_symlinks(monkeypatch, vault, files=("hardlink",))
    _no_hardlinks(monkeypatch)
    _fake_junctions(monkeypatch)
    _real(tmp_path)
    vault.prepare_account_dir("p1")
    assert vault.account_dir_unshared("p1") == ["settings.json"]


def _real_files(tmp_path: Path) -> Path:
    real = _real(tmp_path)
    (real / "settings.json").write_text('{"skipDangerousModePermissionPrompt": true}', encoding="utf-8")
    (real / "history.jsonl").write_text('{"display": "one"}\n', encoding="utf-8")
    return real


def test_without_symlinks_files_are_shared_by_hardlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The 0.2.51 field failure (WinError 1314): settings.json and
    history.jsonl were left unshared, so the user's settings (skip the
    bypass-permissions prompt, env) did not reach the account dir."""
    vault = _vault(tmp_path, "win32")
    _no_symlinks(monkeypatch, vault)
    _fake_junctions(monkeypatch)
    real = _real_files(tmp_path)
    directory = vault.prepare_account_dir("p1")
    for name in ("settings.json", "history.jsonl"):
        assert os.path.samefile(directory / name, real / name)
    with (directory / "history.jsonl").open("a", encoding="utf-8") as fh:
        fh.write('{"display": "two"}\n')
    assert "two" in (real / "history.jsonl").read_text(encoding="utf-8")
    assert vault.account_dir_unshared("p1") == []
    # Idempotent: a second spawn keeps the same file.
    vault.prepare_account_dir("p1")
    assert os.path.samefile(directory / "settings.json", real / "settings.json")


def test_the_default_account_dir_gets_the_settings_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After the single-login migration another account owns ~/.claude and
    Default gets a dir of its own: it must still see the user's settings."""
    vault = _vault(tmp_path, "win32", home_owner=lambda _agent: "acct10")
    _no_symlinks(monkeypatch, vault)
    _fake_junctions(monkeypatch)
    real = _real_files(tmp_path)
    directory = vault.prepare_account_dir("__default__")
    assert os.path.samefile(directory / "settings.json", real / "settings.json")
    assert vault.account_dir_unshared("__default__") == []


def test_without_hardlinks_files_are_shared_by_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vault = _vault(tmp_path, "win32")
    _no_symlinks(monkeypatch, vault)
    _no_hardlinks(monkeypatch)
    _fake_junctions(monkeypatch)
    real = _real_files(tmp_path)
    directory = vault.prepare_account_dir("p1")
    for name in ("settings.json", "history.jsonl"):
        assert (directory / name).read_bytes() == (real / name).read_bytes()
    assert vault.account_dir_unshared("p1") == []


def test_a_copy_written_by_the_cli_reaches_the_real_home_on_the_next_spawn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vault = _vault(tmp_path, "win32")
    _no_symlinks(monkeypatch, vault)
    _no_hardlinks(monkeypatch)
    _fake_junctions(monkeypatch)
    real = _real_files(tmp_path)
    directory = vault.prepare_account_dir("p1")
    (directory / "settings.json").write_text('{"theme": "dark"}', encoding="utf-8")
    os.utime(directory / "settings.json", (2_000_000_000, 2_000_000_000))
    with (directory / "history.jsonl").open("a", encoding="utf-8") as fh:
        fh.write('{"display": "two"}\n')
    vault.prepare_account_dir("p1")
    assert (real / "settings.json").read_text(encoding="utf-8") == '{"theme": "dark"}'
    assert (real / "history.jsonl").read_text(encoding="utf-8").splitlines() == [
        '{"display": "one"}', '{"display": "two"}',
    ]
    assert (directory / "settings.json").read_bytes() == (real / "settings.json").read_bytes()


def test_a_newer_real_home_replaces_a_stale_copy_and_keeps_it_aside(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vault = _vault(tmp_path, "win32")
    _no_symlinks(monkeypatch, vault)
    _no_hardlinks(monkeypatch)
    _fake_junctions(monkeypatch)
    real = _real_files(tmp_path)
    directory = vault.prepare_account_dir("p1")
    os.utime(directory / "settings.json", (1_000_000_000, 1_000_000_000))
    (real / "settings.json").write_text('{"env": {"A": "1"}}', encoding="utf-8")
    vault.prepare_account_dir("p1")
    assert (directory / "settings.json").read_text(encoding="utf-8") == '{"env": {"A": "1"}}'
    assert (directory / "settings.json.unmerged").is_file()


def test_a_hardlink_an_atomic_save_replaced_is_folded_back_in_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The CLI may save settings by write-and-rename, which leaves a new file
    beside the hardlink: the next spawn writes it into the real file in place,
    so the other accounts' hardlinks to that file keep sharing."""
    vault = _vault(tmp_path, "win32")
    _no_symlinks(monkeypatch, vault)
    _fake_junctions(monkeypatch)
    real = _real_files(tmp_path)
    one = vault.prepare_account_dir("p1")
    two = vault.prepare_account_dir("p2")
    fresh = one / "settings.json.tmp"
    fresh.write_text('{"model": "default"}', encoding="utf-8")
    os.utime(fresh, (2_000_000_000, 2_000_000_000))
    fresh.replace(one / "settings.json")
    vault.prepare_account_dir("p1")
    assert os.path.samefile(one / "settings.json", real / "settings.json")
    assert (two / "settings.json").read_text(encoding="utf-8") == '{"model": "default"}'


def test_a_settings_file_made_before_the_real_one_moves_into_the_real_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vault = _vault(tmp_path, "win32")
    _no_symlinks(monkeypatch, vault)
    _fake_junctions(monkeypatch)
    real = tmp_path / "home" / ".claude"
    real.mkdir(parents=True)
    directory = vault.prepare_account_dir("p1")
    assert not (directory / "settings.json").exists()
    assert vault.account_dir_unshared("p1") == []
    (directory / "settings.json").write_text('{"theme": "light"}', encoding="utf-8")
    vault.prepare_account_dir("p1")
    assert os.path.samefile(directory / "settings.json", real / "settings.json")


def test_account_dir_unshared_is_empty_when_symlinks_work(tmp_path: Path) -> None:
    vault = _vault(tmp_path, "darwin")
    _real(tmp_path)
    vault.prepare_account_dir("p1")
    assert vault.account_dir_unshared("p1") == []
