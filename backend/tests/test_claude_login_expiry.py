"""A claude login nearing its hard limit is told at 7 and at 2 days left
(claude_login_expiry). Fake vault and store; fake logins built at run time.
Only timestamps are read; nothing is written."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import app, claude_login_expiry, identity_notice
from agent_team_backend.credential_vault import DEFAULT_SLOT_ID, LiveCredentials

DAY = claude_login_expiry.DAY_MS
NOW = 1_800_000_000_000.0


def _login(ends: float | None, **extra: Any) -> str:
    oauth: dict[str, Any] = {"accessToken": "at-" + "fake", "refreshToken": "rt-" + "fake"}
    if ends is not None:
        oauth["refreshTokenExpiresAt"] = ends
    oauth.update(extra)
    return json.dumps({"claudeAiOauth": oauth})


class Vault:
    """One login per account: the home owner's in ``live``, the others' in
    their own dirs. No slot copies exist to fall back on."""

    def __init__(self, live: str | None, dirs: dict[str, str | None], owner: str = "a10") -> None:
        self.live, self.dirs, self.owner = live, dirs, owner
        self.writes = 0

    def read_claude_login(self, slot_id: str, **_: Any) -> LiveCredentials:
        return LiveCredentials(secret=self.live if slot_id == self.owner else self.dirs.get(slot_id))


def _store(active: str, profiles: list[dict[str, Any]]) -> SimpleNamespace:
    return SimpleNamespace(list=lambda: {"defaults": {"claude": active}, "profiles": profiles})


PROFILES = [
    {"id": "a10", "name": "Account 10", "agentKey": "claude"},
    {"id": "a13", "name": "Account 13", "agentKey": "claude"},
    {"id": "a5", "name": "Account 5", "agentKey": "claude"},
    {"id": "k1", "name": "Key", "agentKey": "claude", "authKind": "api-key"},
    {"id": "c1", "name": "Codex", "agentKey": "codex"},
]


@pytest.mark.parametrize("left_days,expected", [
    (30, None), (7.5, None), (7, ("7", 7)), (6.2, ("7", 7)), (2, ("2", 2)), (0.3, ("2", 1)), (-1, None),
])
def test_expiry_stage(left_days, expected):
    assert claude_login_expiry.expiry_stage(NOW + left_days * DAY, NOW) == expected


def test_expiry_stage_without_an_end_is_nothing():
    assert claude_login_expiry.expiry_stage(None, NOW) is None
    assert claude_login_expiry.expiry_stage(float("inf"), NOW) is None


def test_each_account_is_read_where_it_runs():
    vault = Vault(
        live=_login(NOW + 20 * DAY),
        dirs={"a13": _login(NOW + 6 * DAY), "a5": _login(None, loginEnded="time_limit"), DEFAULT_SLOT_ID: None},
    )
    ends = claude_login_expiry.login_ends(vault, _store("a10", PROFILES))
    assert ends == {
        DEFAULT_SLOT_ID: ("Default", None),
        "a10": ("Account 10", NOW + 20 * DAY),  # the home owner: ~/.claude
        "a13": ("Account 13", NOW + 6 * DAY),   # its own dir
        "a5": ("Account 5", None),              # its one login ended: nothing to fall back on
    }


class _Reports(list):
    ends: list


@pytest.fixture
def told(monkeypatch):
    reports = _Reports()

    async def report(kind, subject, status, label="", *, days=None, stage="", ends_at=None):
        reports.append((kind, subject, status, label, days, stage))
        ends.append(ends_at)

    ends: list = []

    claude_login_expiry._reset_for_tests()
    monkeypatch.setattr(identity_notice, "report", report)
    reports.ends = ends
    yield reports
    claude_login_expiry._reset_for_tests()


def test_check_tells_each_account_its_stage(told, monkeypatch):
    vault = Vault(
        live=_login(NOW + 6.5 * DAY),
        dirs={DEFAULT_SLOT_ID: None, "a13": _login(NOW + 1.5 * DAY), "a5": _login(NOW + 40 * DAY)},
    )
    monkeypatch.setattr(app, "credential_vault", vault, raising=False)
    monkeypatch.setattr(app, "cli_profiles_store", _store("a10", PROFILES), raising=False)
    asyncio.run(claude_login_expiry.check(now_ms=NOW, force=True))
    assert sorted(told) == sorted([
        ("cli", "claude:__default__:expiry", "ok", "", None, ""),
        ("cli", "claude:a10:expiry", "expiring", "Account 10", 7, "7"),
        ("cli", "claude:a13:expiry", "expiring", "Account 13", 2, "2"),
        ("cli", "claude:a5:expiry", "ok", "", None, ""),
    ])
    assert vault.writes == 0


def test_check_is_off_outside_the_packaged_app_and_throttled(told, monkeypatch):
    vault = Vault(live=_login(NOW + DAY), dirs={})
    monkeypatch.setattr(app, "credential_vault", vault, raising=False)
    monkeypatch.setattr(app, "cli_profiles_store", _store("a10", PROFILES[:1]), raising=False)
    monkeypatch.delenv("NAVIDE_LOGIN_EXPIRY", raising=False)
    asyncio.run(claude_login_expiry.check(now_ms=NOW))
    assert told == []
    monkeypatch.setenv("NAVIDE_LOGIN_EXPIRY", "1")
    asyncio.run(claude_login_expiry.check(now_ms=NOW))
    first = len(told)
    assert first > 0
    asyncio.run(claude_login_expiry.check(now_ms=NOW))  # within CHECK_EVERY_S
    assert len(told) == first


def test_no_token_reaches_a_notice(told, monkeypatch):
    secret = _login(NOW + DAY)
    vault = Vault(live=secret, dirs={})
    monkeypatch.setattr(app, "credential_vault", vault, raising=False)
    monkeypatch.setattr(app, "cli_profiles_store", _store("a10", PROFILES[:1]), raising=False)
    asyncio.run(claude_login_expiry.check(now_ms=NOW, force=True))
    assert "at-fake" not in repr(told) and "rt-fake" not in repr(told)


def test_check_passes_each_login_end_along(told, monkeypatch):
    vault = Vault(live=_login(NOW + 1.5 * DAY), dirs={})
    monkeypatch.setattr(app, "credential_vault", vault, raising=False)
    monkeypatch.setattr(app, "cli_profiles_store", _store("a10", PROFILES[:1]), raising=False)
    asyncio.run(claude_login_expiry.check(now_ms=NOW, force=True))
    expiring = [end for row, end in zip(told, told.ends) if row[2] == "expiring"]
    assert expiring == [NOW + 1.5 * DAY]


def test_a_new_sign_in_looks_again_at_once(told, monkeypatch):
    vault = Vault(live=_login(NOW + DAY), dirs={})
    monkeypatch.setattr(app, "credential_vault", vault, raising=False)
    monkeypatch.setattr(app, "cli_profiles_store", _store("a10", PROFILES[:1]), raising=False)
    monkeypatch.setenv("NAVIDE_LOGIN_EXPIRY", "1")

    async def run() -> None:
        await claude_login_expiry.check(now_ms=NOW)
        first = len(told)
        await claude_login_expiry.check(now_ms=NOW)  # throttled
        assert len(told) == first
        claude_login_expiry.recheck()
        await asyncio.gather(*claude_login_expiry._RECHECKS)
        assert len(told) > first

    asyncio.run(run())


def test_a_new_sign_in_reads_nothing_outside_the_packaged_app(told, monkeypatch):
    monkeypatch.delenv("NAVIDE_LOGIN_EXPIRY", raising=False)

    async def run() -> None:
        claude_login_expiry.recheck()
        await asyncio.gather(*claude_login_expiry._RECHECKS)

    asyncio.run(run())
    assert told == []


def test_a_failed_keychain_read_does_not_clear_a_reminder(told, monkeypatch):
    class Locked(Vault):
        def read_claude_login(self, slot_id: str, *, strict: bool = False) -> LiveCredentials:
            if strict:
                raise RuntimeError("keychain read failed")
            return LiveCredentials()

    monkeypatch.setattr(app, "credential_vault", Locked(live=None, dirs={}), raising=False)
    monkeypatch.setattr(app, "cli_profiles_store", _store("a10", PROFILES[:1]), raising=False)
    asyncio.run(claude_login_expiry.check(now_ms=NOW, force=True))
    assert told == []
