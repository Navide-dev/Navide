"""Telling a claude login that cannot be read right now from one that is not
there. Made-up logins and a made-up ``security``; no real keychain."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent_team_backend import claude_switch_dirs
from agent_team_backend.credential_vault import DEFAULT_SLOT_ID, CredentialVault, CredentialVaultError

SLOT = "0f0f0f0f"


def _vault(tmp_path: Path, platform: str, rc: int = 44, out: str = "") -> CredentialVault:
    vault = CredentialVault(
        root=tmp_path / "root", real_home=tmp_path / "home",
        security_runner=lambda args, input_text=None: (rc, out), platform=platform,
    )
    vault.account_dir_path(SLOT).mkdir(parents=True)
    (tmp_path / "home" / ".claude").mkdir(parents=True)
    return vault


@pytest.mark.parametrize("slot", [SLOT, DEFAULT_SLOT_ID])
@pytest.mark.parametrize(("rc", "out", "unreadable"), [
    (44, "", False),
    (1, "The specified item could not be found in the keychain.", False),
    (36, "User interaction is not allowed.", True),
    (0, "not a keychain item", True),
])
def test_the_keychain_says_missing_or_does_not_answer(
    tmp_path: Path, slot: str, rc: int, out: str, unreadable: bool,
) -> None:
    vault = _vault(tmp_path, "darwin", rc, out)
    assert vault.claude_login_unreadable(slot) is unreadable
    assert claude_switch_dirs.signed_in(vault, slot) is False
    assert claude_switch_dirs.sign_in_unknown(vault, slot) is unreadable


@pytest.mark.parametrize("platform", ["linux", "win32"])
@pytest.mark.parametrize("slot", [SLOT, DEFAULT_SLOT_ID])
def test_a_login_file_is_missing_or_cannot_be_opened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str, slot: str,
) -> None:
    vault = _vault(tmp_path, platform)
    assert vault.claude_login_unreadable(slot) is False
    file = vault._live_file("claude") if slot == DEFAULT_SLOT_ID \
        else vault.account_dir_path(slot) / ".credentials.json"
    file.write_text("{}", encoding="utf-8")
    assert vault.claude_login_unreadable(slot) is False, "read, and it holds no login"

    real_open = Path.open

    def in_use(self: Path, *args: object, **kwargs: object) -> object:
        if self == file:
            raise PermissionError(13, "in use")
        return real_open(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "open", in_use)
    assert vault.claude_login_unreadable(slot) is True


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_a_login_that_cannot_be_read_is_not_one_that_ended(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str,
) -> None:
    vault = _vault(tmp_path, platform)
    file = vault.account_dir_path(SLOT) / ".credentials.json"
    file.write_text("{}", encoding="utf-8")
    # The item's attributes answer without a prompt; its content is refused.
    vault._security = lambda args, _input: (  # type: ignore[method-assign]
        (128, "User canceled the operation.") if "-g" in args else (0, ""))
    real_read = Path.read_text

    def in_use(self: Path, *args: object, **kwargs: object) -> str:
        if self == file:
            raise PermissionError(13, "in use")
        return real_read(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", in_use)
    with pytest.raises((CredentialVaultError, OSError)):
        vault.account_dir_login_state(SLOT)
    assert vault.account_dir_signed_in(SLOT) is False, "still no account to start a pane on"


def test_a_vault_that_cannot_tell_changes_nothing() -> None:
    assert claude_switch_dirs.sign_in_unknown(object(), SLOT) is False
