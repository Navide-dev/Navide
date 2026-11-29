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
    def __init__(self, live: str | None, slots: dict[str, str | None], dirs: dict[str, str | None]) -> None:
        self.live, self.slots, self.dirs = live, slots, dirs
        self.writes = 0

    def read_live(self, agent: str, **_: Any) -> LiveCredentials:
        return LiveCredentials(secret=self.live)

    def read_slot(self, agent: str, slot_id: str, **_: Any) -> LiveCredentials:
        return LiveCredentials(secret=self.slots.get(slot_id))

    def account_dir_secret(self, slot_id: str) -> str | None:
        return self.dirs.get(slot_id)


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
        slots={"a13": _login(NOW + 1 * DAY), "a5": _login(NOW + 5 * DAY), DEFAULT_SLOT_ID: None},
        dirs={"a13": _login(NOW + 6 * DAY), "a5": _login(None, loginEnded="time_limit")},
    )
    ends = claude_login_expiry.login_ends(vault, _store("a10", PROFILES))
    assert ends == {
        DEFAULT_SLOT_ID: ("Default", None),
        "a10": ("Account 10", NOW + 20 * DAY),  # the active account: live
        "a13": ("Account 13", NOW + 6 * DAY),   # its own dir wins over the slot
        "a5": ("Account 5", NOW + 5 * DAY),     # dir ended: the slot is what it has
    }


@pytest.fixture
def told(monkeypatch):
    reports: list[tuple] = []

    async def report(kind, subject, status, label="", *, days=None, stage=""):
        reports.append((kind, subject, status, label, days, stage))

    claude_login_expiry._reset_for_tests()
    monkeypatch.setattr(identity_notice, "report", report)
    yield reports
    claude_login_expiry._reset_for_tests()


def test_check_tells_each_account_its_stage(told, monkeypatch):
    vault = Vault(
        live=_login(NOW + 6.5 * DAY),
        slots={DEFAULT_SLOT_ID: None},
        dirs={"a13": _login(NOW + 1.5 * DAY), "a5": _login(NOW + 40 * DAY)},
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
    vault = Vault(live=_login(NOW + DAY), slots={}, dirs={})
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
    vault = Vault(live=secret, slots={}, dirs={})
    monkeypatch.setattr(app, "credential_vault", vault, raising=False)
    monkeypatch.setattr(app, "cli_profiles_store", _store("a10", PROFILES[:1]), raising=False)
    asyncio.run(claude_login_expiry.check(now_ms=NOW, force=True))
    assert "at-fake" not in repr(told) and "rt-fake" not in repr(told)
