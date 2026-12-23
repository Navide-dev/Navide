"""Accounts say whose they are: cli_usage and cli_accounts_list name each
account, and a newly added account is named after the email it signs in with.

Emails are display identity only — claude's oauthAccount record, never a
credential. Fake emails are built at run time.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging
from agent_team_backend import app as backend_app
from agent_team_backend import usage_service as usage_service_module
from agent_team_backend.mcp_server import account_labels
from agent_team_backend.mcp_server import server as plan_mcp
from agent_team_backend.mcp_server import wiring as plan_mcp_wiring
from agent_team_backend.profiles_store import CliProfilesStore


def _email(user: str) -> str:
    return user + "@" + "example." + "test"


def _ctx(pane_id: str = "pa") -> Any:
    params = {"pane": pane_id, "t": plan_mcp_wiring.caller_token(pane_id)}
    return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(query_params=params)))


class _DisplayOnlyVault:
    """Answers the display-identity reads; anything else fails the test."""

    def __init__(self, accounts: dict[str, str]) -> None:
        self._accounts = accounts
        self.touched: list[str] = []

    def claude_single_login(self) -> bool:
        return True

    def claude_login_identity(self, slot_id: str | None) -> dict[str, str] | None:
        email = self._accounts.get(slot_id or "__default__")
        return {"emailAddress": email} if email else None

    def __getattr__(self, name: str) -> Any:
        self.touched.append(name)
        raise AssertionError(f"touched credential_vault.{name}")


_DOC: dict[str, Any] = {
    "profiles": [
        {"id": "a5", "agentKey": "claude", "name": "Account 5", "createdAt": "2026-12-01T00:00:00Z"},
        {"id": "a6", "agentKey": "claude", "name": "Work", "nameIsCustom": True,
         "createdAt": "2026-12-01T00:00:00Z"},
        {"id": "c2", "agentKey": "codex", "name": "Account 2", "createdAt": "2026-12-01T00:00:00Z"},
    ],
    "defaults": {"claude": "a5", "codex": None},
    "defaultNames": {},
    "paneDefaults": {},
}


class _Store:
    def list(self) -> dict[str, Any]:
        return _DOC


@pytest.fixture
def vault(monkeypatch: pytest.MonkeyPatch) -> _DisplayOnlyVault:
    agent_messaging._reset_for_test()
    agent_messaging.register("pa", "caller", "/ws/alpha", agent_key="claude")
    v = _DisplayOnlyVault({"a5": _email("ann"), "a6": _email("bob"), "__default__": _email("cy")})
    monkeypatch.setattr(backend_app, "credential_vault", v, raising=False)
    monkeypatch.setattr(backend_app, "cli_profiles_store", _Store(), raising=False)
    monkeypatch.setattr(backend_app, "_PTY_OWNERS", {})
    monkeypatch.setattr(backend_app, "pane_account_history",
                        SimpleNamespace(current_profile=lambda _pane: "unknown"), raising=False)
    yield v
    agent_messaging._reset_for_test()


def test_the_label_is_the_users_name_then_the_email_then_the_stored_name() -> None:
    assert account_labels.account_label(_DOC, "claude", "a6", _email("bob")) == "Work"
    assert account_labels.account_label(_DOC, "claude", "a5", _email("ann")) == _email("ann")
    assert account_labels.account_label(_DOC, "codex", "c2", None) == "Account 2"
    assert account_labels.account_label(_DOC, "claude", "__default__", None) == "Default"
    named = {**_DOC, "defaultNames": {"claude": "Home"}}
    assert account_labels.account_label(named, "claude", "__default__", _email("cy")) == "Home"


def test_only_claude_has_an_email_and_no_credential_is_read(vault: _DisplayOnlyVault) -> None:
    assert account_labels.account_email(vault, _DOC, "claude", "a5") == _email("ann")
    assert account_labels.account_email(vault, _DOC, "codex", "c2") is None
    assert vault.touched == []


@pytest.mark.asyncio
async def test_cli_usage_names_each_account_and_keeps_the_vendor_fields(
    vault: _DisplayOnlyVault, monkeypatch: pytest.MonkeyPatch,
) -> None:
    snap = {"provider": "claude", "status": "ok", "windows": [{"used": 7}]}
    payload = {
        "providers": {},
        "accounts": {
            "claude": {"a5": snap, "a6": dict(snap), "__default__": dict(snap)},
            "codex": {"c2": {"provider": "codex", "status": "ok"}},
        },
        "enabled": True,
        "intervalSec": 300,
    }
    monkeypatch.setattr(usage_service_module, "service", SimpleNamespace(payload=lambda: payload))

    result = await plan_mcp.cli_usage(_ctx())

    claude = result["accounts"]["claude"]
    assert claude["a5"] == {**snap, "accountName": _email("ann"), "accountEmail": _email("ann")}
    assert claude["a6"]["accountName"] == "Work"
    assert claude["a6"]["accountEmail"] == _email("bob")
    assert claude["__default__"]["accountName"] == _email("cy")
    assert result["accounts"]["codex"]["c2"] == {
        "provider": "codex", "status": "ok", "accountName": "Account 2"}
    assert "accountName" not in snap  # the service's own snapshot is untouched
    assert vault.touched == []


@pytest.mark.asyncio
async def test_cli_accounts_list_adds_the_email_to_claude_rows(vault: _DisplayOnlyVault) -> None:
    result = await plan_mcp.cli_accounts_list(_ctx())

    rows = {row["id"]: row for row in result["accounts"]}
    assert rows["a5"]["name"] == "Account 5"  # an existing name is not changed
    assert rows["a5"]["email"] == _email("ann")
    assert "email" not in rows["c2"]
    assert result["defaultEmails"] == {"claude": _email("cy")}
    assert result["paneCounts"] == {"claude": {"a5": 1}}
    assert "panes" not in result
    assert vault.touched == []


# ── A new account takes its email as its name ──────────────────────────────


@pytest.fixture
def store(tmp_path: Path) -> CliProfilesStore:
    return CliProfilesStore(path=tmp_path / "cli-profiles.json", profiles_root=tmp_path / "root")


def test_a_new_account_is_named_after_its_email_once(store: CliProfilesStore) -> None:
    profile = store.create(agent_key="claude", name="Account 3")
    assert store.adopt_email_name(profile["id"], _email("dee")) is True
    assert store.get(profile["id"])["name"] == _email("dee")
    assert "nameIsCustom" not in store.get(profile["id"])
    assert store.adopt_email_name(profile["id"], _email("eve")) is False
    assert store.get(profile["id"])["name"] == _email("dee")


def test_an_existing_account_n_keeps_its_name(store: CliProfilesStore) -> None:
    profile = store.create(agent_key="claude", name="Account 3")
    doc = store.list()
    doc["profiles"][0].pop("nameFromEmail")  # as written before this change
    store._write(doc)  # noqa: SLF001

    assert store.adopt_email_name(profile["id"], _email("dee")) is False
    assert store.get(profile["id"])["name"] == "Account 3"


def test_a_name_the_user_gave_wins(store: CliProfilesStore) -> None:
    profile = store.create(agent_key="claude", name="Account 3")
    store.rename(profile["id"], "Team")
    assert store.adopt_email_name(profile["id"], _email("dee")) is False
    assert store.get(profile["id"])["name"] == "Team"


def test_an_email_too_long_for_a_name_leaves_account_n(store: CliProfilesStore) -> None:
    profile = store.create(agent_key="claude", name="Account 3")
    assert store.adopt_email_name(profile["id"], _email("x" * 80)) is False
    assert store.get(profile["id"])["name"] == "Account 3"
