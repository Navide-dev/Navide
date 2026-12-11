"""Per-account CLAUDE_CONFIG_DIR: each claude account signs in once inside its
own config dir and Claude Code keeps that login itself. Navide prepares the
directory, points panes at it and reads the login only to judge whether it
can still sign in — it never copies or writes the token. Fake ``security``
runner, tmp homes and fake tokens built at run time only."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from agent_team_backend.credential_vault import (
    DEFAULT_SLOT_ID,
    CredentialVault,
    legacy_claude_keychain_service,
)
from tests.test_credential_vault import FakeSecurity


def _login(**extra) -> str:
    """A fake claude login JSON, its token values built at run time."""
    oauth = {"accessToken": "at-" + "fake", "refreshToken": "rt-" + "fake", "expiresAt": 2_000_000_000_000}
    oauth.update(extra)
    return json.dumps({"claudeAiOauth": oauth})


def _vault(tmp_path: Path, platform: str = "darwin") -> tuple[CredentialVault, FakeSecurity]:
    sec = FakeSecurity()
    vault = CredentialVault(
        root=tmp_path / "root",
        real_home=tmp_path / "home",
        security_runner=sec,
        platform=platform,
    )
    return vault, sec


def _real_claude(tmp_path: Path) -> Path:
    real = tmp_path / "home" / ".claude"
    (real / "projects").mkdir(parents=True)
    (real / "skills").mkdir()
    (real / "settings.json").write_text('{"hooks": {}}', encoding="utf-8")
    (real / "daemon.lock").write_text("", encoding="utf-8")
    (real / ".credentials.json").write_text('{"claudeAiOauth": {}}', encoding="utf-8")
    return real


def test_account_dir_path_is_stable_and_default_has_none(tmp_path: Path) -> None:
    vault, _ = _vault(tmp_path)
    path = vault.account_dir_path("p1")
    assert path == vault.account_dir_path("p1")
    assert path.name == "config-dir"
    assert path != vault.profile_home_path("claude", "p1")
    with pytest.raises(ValueError):
        vault.account_dir_path(DEFAULT_SLOT_ID)


def test_prepare_links_shared_entries_but_not_credentials_or_runtime_state(tmp_path: Path) -> None:
    vault, _ = _vault(tmp_path)
    real = _real_claude(tmp_path)
    directory = vault.prepare_account_dir("p1")
    assert (directory / "projects").is_symlink()
    assert (directory / "projects").resolve() == (real / "projects").resolve()
    assert (directory / "settings.json").is_symlink()
    assert (directory / "skills").is_symlink()
    assert not (directory / ".credentials.json").exists()
    assert not (directory / "daemon.lock").exists()
    # An entry the real home does not have is not invented there.
    assert not (directory / "commands").exists()
    assert not (real / "commands").exists()
    if os.name != "nt":
        # Windows has no POSIX mode bits: chmod(0o700) cannot narrow access
        # there, and st_mode always reads 0o777 for a directory.
        assert (directory.stat().st_mode & 0o777) == 0o700


def test_prepare_is_idempotent(tmp_path: Path) -> None:
    vault, _ = _vault(tmp_path)
    _real_claude(tmp_path)
    first = vault.prepare_account_dir("p1")
    second = vault.prepare_account_dir("p1")
    assert first == second
    assert (second / "projects").is_symlink()


def test_seed_copies_settings_but_never_identity_or_keys(tmp_path: Path) -> None:
    vault, _ = _vault(tmp_path)
    _real_claude(tmp_path)
    (tmp_path / "home" / ".claude.json").write_text(json.dumps({
        "hasCompletedOnboarding": True,
        "theme": "dark",
        "projects": {"/w": {"hasTrustDialogAccepted": True}},
        "mcpServers": {"a": {"command": "x"}},
        "oauthAccount": {"emailAddress": "real@example.com"},
        "primaryApiKey": "sk-secret",
        "userID": "u1",
    }), encoding="utf-8")
    directory = vault.prepare_account_dir("p1")
    seeded = json.loads((directory / ".claude.json").read_text(encoding="utf-8"))
    assert seeded["hasCompletedOnboarding"] is True
    assert seeded["projects"] == {"/w": {"hasTrustDialogAccepted": True}}
    assert seeded["mcpServers"] == {"a": {"command": "x"}}
    assert "oauthAccount" not in seeded
    assert "primaryApiKey" not in seeded
    assert "userID" not in seeded
    assert not (directory / ".claude.json").is_symlink()


def _key_tail(n: int) -> str:
    # Claude Code keeps only a key's tail here; built at run time, no key-shaped literal.
    return "".join(["tail", "-", str(n), "x" * 8])


def test_user_state_reaches_an_existing_account_dir(tmp_path: Path) -> None:
    """0.2.51 VM (Linux): a Default dir seeded before the user answered the
    custom API key prompt stopped on "Detected a custom API key", default No.
    Every spawn folds the real file's user-level answers in."""
    vault, _ = _vault(tmp_path)
    _real_claude(tmp_path)
    real_json = tmp_path / "home" / ".claude.json"
    real_json.write_text(json.dumps({"theme": "dark"}), encoding="utf-8")
    directory = vault.prepare_account_dir("p1")
    real_json.write_text(json.dumps({
        "customApiKeyResponses": {"approved": [_key_tail(1)], "rejected": []},
        "bypassPermissionsModeAccepted": True,
        "projects": {"/w": {"hasTrustDialogAccepted": True, "allowedTools": ["Bash(ls:*)"]}},
        "oauthAccount": {"emailAddress": "real@example.com"},
        "userID": "u1",
    }), encoding="utf-8")
    vault.prepare_account_dir("p1")
    after = json.loads((directory / ".claude.json").read_text(encoding="utf-8"))
    assert after["customApiKeyResponses"]["approved"] == [_key_tail(1)]
    assert after["bypassPermissionsModeAccepted"] is True
    assert after["projects"]["/w"]["hasTrustDialogAccepted"] is True
    assert after["projects"]["/w"]["allowedTools"] == ["Bash(ls:*)"]
    assert "oauthAccount" not in after
    assert "userID" not in after


def test_merging_never_overwrites_what_the_account_dir_decided(tmp_path: Path) -> None:
    vault, _ = _vault(tmp_path)
    _real_claude(tmp_path)
    real_json = tmp_path / "home" / ".claude.json"
    real_json.write_text("{}", encoding="utf-8")
    directory = vault.prepare_account_dir("p1")
    own = {
        "oauthAccount": {"emailAddress": "b@example.com"},
        "theme": "light",
        "customApiKeyResponses": {"approved": [], "rejected": [_key_tail(1)]},
        "projects": {"/w": {"hasTrustDialogAccepted": False, "allowedTools": ["Read"], "lastSessionId": "s-own"}},
    }
    (directory / ".claude.json").write_text(json.dumps(own), encoding="utf-8")
    real_json.write_text(json.dumps({
        "theme": "dark",
        "customApiKeyResponses": {"approved": [_key_tail(1), _key_tail(2)], "rejected": []},
        "projects": {
            "/w": {"hasTrustDialogAccepted": True, "allowedTools": ["Read", "Edit"], "lastSessionId": "s-home"},
            "/v": {"hasTrustDialogAccepted": True},
        },
        "oauthAccount": {"emailAddress": "real@example.com"},
    }), encoding="utf-8")
    vault.prepare_account_dir("p1")
    first = (directory / ".claude.json").read_text(encoding="utf-8")
    after = json.loads(first)
    assert after["oauthAccount"] == {"emailAddress": "b@example.com"}
    assert after["theme"] == "light"
    # The dir said no to tail 1: it stays no; tail 2 is new to the dir.
    assert after["customApiKeyResponses"] == {"approved": [_key_tail(2)], "rejected": [_key_tail(1)]}
    assert after["projects"]["/w"] == {
        "hasTrustDialogAccepted": True, "allowedTools": ["Read", "Edit"], "lastSessionId": "s-own",
    }
    assert after["projects"]["/v"] == {"hasTrustDialogAccepted": True}
    # Idempotent: a second spawn changes nothing.
    vault.prepare_account_dir("p1")
    assert (directory / ".claude.json").read_text(encoding="utf-8") == first


def test_a_newer_onboarding_version_wins(tmp_path: Path) -> None:
    vault, _ = _vault(tmp_path)
    _real_claude(tmp_path)
    real_json = tmp_path / "home" / ".claude.json"
    real_json.write_text(json.dumps({"lastOnboardingVersion": "2.1.9"}), encoding="utf-8")
    directory = vault.prepare_account_dir("p1")
    real_json.write_text(json.dumps({"lastOnboardingVersion": "2.1.10"}), encoding="utf-8")
    vault.prepare_account_dir("p1")
    assert json.loads((directory / ".claude.json").read_text(encoding="utf-8"))["lastOnboardingVersion"] == "2.1.10"
    real_json.write_text(json.dumps({"lastOnboardingVersion": "2.0.1"}), encoding="utf-8")
    vault.prepare_account_dir("p1")
    assert json.loads((directory / ".claude.json").read_text(encoding="utf-8"))["lastOnboardingVersion"] == "2.1.10"


def test_prepare_keeps_the_accounts_own_config_and_resyncs_mcp(tmp_path: Path) -> None:
    vault, _ = _vault(tmp_path)
    _real_claude(tmp_path)
    real_json = tmp_path / "home" / ".claude.json"
    real_json.write_text(json.dumps({"mcpServers": {"a": {}}}), encoding="utf-8")
    directory = vault.prepare_account_dir("p1")
    own = {"oauthAccount": {"emailAddress": "b@example.com"}, "mcpServers": {"a": {}}}
    (directory / ".claude.json").write_text(json.dumps(own), encoding="utf-8")
    real_json.write_text(json.dumps({"mcpServers": {"a": {}, "b": {}}}), encoding="utf-8")
    vault.prepare_account_dir("p1")
    after = json.loads((directory / ".claude.json").read_text(encoding="utf-8"))
    assert after["oauthAccount"] == {"emailAddress": "b@example.com"}
    assert after["mcpServers"] == {"a": {}, "b": {}}


def test_signed_in_needs_a_login_that_can_still_sign_in(tmp_path: Path) -> None:
    vault, sec = _vault(tmp_path)
    _real_claude(tmp_path)
    assert vault.account_dir_signed_in("p1") is False  # no dir yet
    directory = vault.prepare_account_dir("p1")
    assert vault.account_dir_signed_in("p1") is False
    service = legacy_claude_keychain_service(directory)
    sec.items[service] = _login()
    assert vault.account_dir_signed_in("p1") is True
    assert vault.account_dir_login_state("p1") == "signed-in"
    # Presence alone no longer counts: an empty wrapper holds no login.
    sec.items[service] = '{"claudeAiOauth": {}}'
    assert vault.account_dir_signed_in("p1") is False
    assert vault.account_dir_login_state("p1") == "ended"


def test_a_login_that_reached_its_time_limit_does_not_count(tmp_path: Path) -> None:
    """Claude Code records loginEnded once the login's hard limit passed; the
    tokens may still be there, and the item certainly is."""
    vault, sec = _vault(tmp_path)
    _real_claude(tmp_path)
    service = legacy_claude_keychain_service(vault.prepare_account_dir("p1"))
    sec.items[service] = _login(loginEnded="time_limit")
    assert vault.account_dir_signed_in("p1") is False
    assert vault.account_dir_login_state("p1") == "ended"
    sec.items[service] = _login(refreshTokenExpiresAt=1_000)  # limit long past
    assert vault.account_dir_signed_in("p1") is False
    sec.items[service] = _login(refreshTokenExpiresAt=4_000_000_000_000)
    assert vault.account_dir_signed_in("p1") is True


def test_signed_in_on_file_platforms(tmp_path: Path) -> None:
    vault, _ = _vault(tmp_path, platform="linux")
    _real_claude(tmp_path)
    directory = vault.prepare_account_dir("p1")
    assert vault.account_dir_signed_in("p1") is False
    (directory / ".credentials.json").write_text("{}", encoding="utf-8")
    assert vault.account_dir_signed_in("p1") is False
    (directory / ".credentials.json").write_text(_login(), encoding="utf-8")
    assert vault.account_dir_signed_in("p1") is True


def test_identity_comes_from_the_dirs_own_claude_json(tmp_path: Path) -> None:
    vault, _ = _vault(tmp_path)
    _real_claude(tmp_path)
    assert vault.account_dir_identity("p1") is None
    directory = vault.prepare_account_dir("p1")
    (directory / ".claude.json").write_text(
        json.dumps({"oauthAccount": {"emailAddress": "b@example.com"}}), encoding="utf-8")
    assert vault.account_dir_identity("p1") == {"emailAddress": "b@example.com"}
    assert vault.account_dir_identity(DEFAULT_SLOT_ID) is None


def test_spawn_env_points_at_the_dir_and_drops_api_key_overrides(tmp_path: Path) -> None:
    vault, _ = _vault(tmp_path)
    env, remove = vault.account_dir_spawn_env("p1")
    assert env == {"CLAUDE_CONFIG_DIR": os.fspath(vault.account_dir_path("p1"))}
    assert "ANTHROPIC_API_KEY" in remove


def test_account_dir_never_touches_live_or_slot_credentials(tmp_path: Path) -> None:
    vault, sec = _vault(tmp_path)
    _real_claude(tmp_path)
    sec.items["Claude Code-credentials"] = "live"
    sec.items["Navide CLI account claude-p1"] = "slot"
    before = dict(sec.items)
    directory = vault.prepare_account_dir("p1")
    sec.items[legacy_claude_keychain_service(directory)] = "dir"
    vault.account_dir_signed_in("p1")
    vault.account_dir_identity("p1")
    vault.account_dir_spawn_env("p1")
    assert {k: v for k, v in sec.items.items() if k in before} == before
    assert sec.items[legacy_claude_keychain_service(directory)] == "dir"
    for call in sec.calls:
        assert call[0] != "-i", "no Keychain writes"


def test_deleting_the_account_removes_its_config_dir_login(tmp_path: Path) -> None:
    """The dir's login lives in a Keychain item named after the dir. The
    store archives the slot dir by renaming it, which would leave that item —
    a working refresh token — behind with nothing able to reach it."""
    vault, sec = _vault(tmp_path)
    _real_claude(tmp_path)
    directory = vault.prepare_account_dir("p1")
    service = legacy_claude_keychain_service(directory)
    sec.items[service] = '{"claudeAiOauth": {}}'
    sec.items["Claude Code-credentials"] = "live"
    vault.delete_slot_secrets("claude", "p1")
    assert service not in sec.items
    assert sec.items["Claude Code-credentials"] == "live"


class _StampedSecurity(FakeSecurity):
    """FakeSecurity that also answers an attributes-only lookup the way
    `security find-generic-password -s` does: a modification date, no
    password. `stamps` is what each item's mdat currently reads."""

    def __init__(self) -> None:
        super().__init__()
        self.stamps: dict[str, str] = {}

    def __call__(self, args, input_text=None):
        if args and args[0] == "find-generic-password" and "-g" not in args and "-w" not in args:
            self.calls.append(list(args))
            service = args[args.index("-s") + 1]
            if service not in self.items:
                return 44, ""
            stamp = self.stamps.get(service, "20261008000000Z")
            return 0, (
                'keychain: "/x/login.keychain-db"\nattributes:\n'
                f'    "mdat"<timedate>=0x00  "{stamp}\\000"\n'
            )
        return super().__call__(args, input_text)


def test_an_expired_dir_login_stops_counting_until_the_account_signs_in_again(tmp_path: Path) -> None:
    """A pane reported the dir's login expired (a revoked token can look
    intact): the dir stops counting until the item changes, which is what a
    new sign-in does — and the mark survives a restart."""
    sec = _StampedSecurity()
    vault = CredentialVault(
        root=tmp_path / "root", real_home=tmp_path / "home",
        security_runner=sec, platform="darwin",
    )
    _real_claude(tmp_path)
    directory = vault.prepare_account_dir("p1")
    service = legacy_claude_keychain_service(directory)
    sec.items[service] = _login()
    sec.stamps[service] = "20261008010000Z"
    assert vault.account_dir_signed_in("p1") is True

    vault.mark_account_dir_expired("p1")
    assert vault.account_dir_signed_in("p1") is False
    restarted = CredentialVault(
        root=tmp_path / "root", real_home=tmp_path / "home",
        security_runner=sec, platform="darwin",
    )
    assert restarted.account_dir_signed_in("p1") is False

    sec.stamps[service] = "20261008020000Z"  # signed in again: the item changed
    assert restarted.account_dir_signed_in("p1") is True
    assert vault.account_dir_signed_in("p1") is True
    vault.mark_account_dir_expired("p1")
    assert vault.account_dir_signed_in("p1") is False


def test_an_expired_dir_login_on_file_platforms_clears_when_the_file_changes(tmp_path: Path) -> None:
    vault, _ = _vault(tmp_path, platform="linux")
    _real_claude(tmp_path)
    directory = vault.prepare_account_dir("p1")
    creds = directory / ".credentials.json"
    creds.write_text(_login(), encoding="utf-8")
    os.utime(creds, ns=(1_000_000_000, 1_000_000_000))
    vault.mark_account_dir_expired("p1")
    assert vault.account_dir_signed_in("p1") is False
    os.utime(creds, ns=(2_000_000_000, 2_000_000_000))
    assert vault.account_dir_signed_in("p1") is True


def _extended_readlink(real_readlink):
    """os.readlink as Windows reports it: with the \\\\?\\ prefix. On Windows
    the real call already carries it, so it is added only when absent."""
    def readlink(path):
        raw = real_readlink(path)
        return raw if raw.startswith("\\\\?\\") else "\\\\?\\" + raw
    return readlink


def test_a_correct_link_is_left_alone_when_readlink_reports_an_extended_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows' os.readlink returns the target with a \\\\?\\ prefix. Compared
    as a raw string against the target, every already-correct link read as
    wrong and was deleted and recreated on every prepare — a window in which
    a running pane writing into projects/ would create a real directory in
    its place."""
    vault, _ = _vault(tmp_path)
    _real_claude(tmp_path)
    directory = vault.prepare_account_dir("p1")
    monkeypatch.setattr(os, "readlink", _extended_readlink(os.readlink))
    recreated: list[str] = []
    real_symlink_to = Path.symlink_to

    def spy(self, target, target_is_directory=False):
        recreated.append(self.name)
        return real_symlink_to(self, target, target_is_directory)

    monkeypatch.setattr(Path, "symlink_to", spy)
    vault.prepare_account_dir("p1")
    assert recreated == []
    assert (directory / "projects").is_symlink()


def _settings_with_env_credentials(real: Path) -> str:
    """Write a user settings.json whose env carries credentials; returns the
    fake value (built at run time) so a test can check it never lands."""
    fake = "fake-" + "token-" + "0" * 8
    env = {
        "ANTHROPIC_AUTH_TOKEN": fake,
        "ANTHROPIC_API_KEY": fake,
        "CLAUDE_CODE_OAUTH_TOKEN": fake,
        "ANTHROPIC_BASE_URL": "https://gateway.example",
    }
    (real / "settings.json").write_text(json.dumps({"env": env, "hooks": {}}), encoding="utf-8")
    return fake


def test_a_signed_in_account_dir_drops_the_users_credential_env(tmp_path: Path) -> None:
    """A token in the user's settings env would outrank the account's own
    sign-in once Claude Code loads it: the account dir gets a copy without it."""
    vault, _ = _vault(tmp_path)
    real = _real_claude(tmp_path)
    fake = _settings_with_env_credentials(real)

    directory = vault.prepare_account_dir("p1")

    settings_file = directory / "settings.json"
    assert not settings_file.is_symlink()
    settings = json.loads(settings_file.read_text(encoding="utf-8"))
    assert settings["env"] == {"ANTHROPIC_BASE_URL": "https://gateway.example"}
    assert settings["hooks"] == {}
    assert fake not in settings_file.read_text(encoding="utf-8")
    # The user's own file is left exactly as it was.
    assert fake in (real / "settings.json").read_text(encoding="utf-8")
    # The copy is the account dir's own on purpose, not an unshared leftover.
    assert vault.account_dir_unshared("p1") == []
    # Refreshed on every prepare.
    assert vault.prepare_account_dir("p1") == directory
    assert fake not in settings_file.read_text(encoding="utf-8")


def test_the_link_comes_back_once_the_users_env_has_no_credentials(tmp_path: Path) -> None:
    vault, _ = _vault(tmp_path)
    real = _real_claude(tmp_path)
    _settings_with_env_credentials(real)
    directory = vault.prepare_account_dir("p1")
    assert not (directory / "settings.json").is_symlink()

    (real / "settings.json").write_text('{"env": {"OTHER": "1"}}', encoding="utf-8")
    vault.prepare_account_dir("p1")

    assert (directory / "settings.json").is_symlink()
    assert (directory / "settings.json").resolve() == (real / "settings.json").resolve()
    assert json.loads((real / "settings.json").read_text(encoding="utf-8")) == {"env": {"OTHER": "1"}}
    assert not list(directory.glob("settings.json.*"))


def test_settings_without_env_credentials_stay_linked(tmp_path: Path) -> None:
    vault, _ = _vault(tmp_path)
    real = _real_claude(tmp_path)
    (real / "settings.json").write_text(
        '{"env": {"ANTHROPIC_BASE_URL": "https://gateway.example"}}', encoding="utf-8"
    )
    directory = vault.prepare_account_dir("p1")
    assert (directory / "settings.json").is_symlink()
