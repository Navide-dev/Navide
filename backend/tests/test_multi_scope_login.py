"""Sign-in judgement for vendors that declare several provider scopes.

A slot of such a vendor (mcode, aider, opencode, pi) can only be read with a
scope; an unscoped read is refused by the vault. The judgement used to drop
that refusal and report the slot as signed in, so task routing picked an
mcode with no credentials at all and quota failover counted it a target.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

import agent_team_backend.app as app
from agent_team_backend import cli_routing, ws_handlers
from agent_team_backend.credential_vault import CredentialVault, LiveCredentials
from agent_team_backend.profiles_store import DEFAULT_SLOT_ID, CliProfilesStore, declared_scopes
from agent_team_backend.quota_failover import QuotaFailoverService

MULTI_SCOPE = ("mcode", "aider", "opencode", "pi")


@pytest.fixture
def vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> CredentialVault:
    v = CredentialVault(
        root=tmp_path / "root",
        real_home=tmp_path / "home",
        security_runner=lambda args, input_text=None: (1, ""),
        platform="linux",
    )
    monkeypatch.setattr(app, "credential_vault", v)
    store = CliProfilesStore(path=tmp_path / "cli-profiles.json", profiles_root=tmp_path / "root")
    monkeypatch.setattr(app, "cli_profiles_store", store)
    return v


def _portion(agent: str, scope: str) -> str:
    """One provider's credential in the vendor's own slot shape; the fake
    value is assembled at run time."""
    key = "sk" + "-" + "fake" * 6
    if agent == "mcode":
        from agent_team_backend.cli_vendors.mcode import MCODE_CLIENT_ID

        return json.dumps({
            "accessToken": "at" + "-" + key, "refreshToken": "rt" + "-" + key,
            "clientId": MCODE_CLIENT_ID, "generation": 1,
        })
    if agent == "aider":
        from agent_team_backend.cli_vendors.aider import _aider_env_name

        return json.dumps({_aider_env_name(scope): key})
    return json.dumps({"type": "api", "key": key})


def _seed(vault: CredentialVault, agent: str, slot: str, scope: str) -> None:
    vault.write_slot(agent, slot, LiveCredentials(secret=_portion(agent, scope)), scope=scope)
    assert vault.read_slot(agent, slot, scope=scope).secret is not None


@pytest.mark.parametrize("agent", MULTI_SCOPE)
def test_the_vendors_declare_several_scopes(agent: str) -> None:
    assert len(declared_scopes(agent)) >= 2


@pytest.mark.parametrize("agent", MULTI_SCOPE)
def test_an_empty_default_slot_is_signed_out(vault: CredentialVault, agent: str) -> None:
    assert ws_handlers._slot_login_reason(agent, DEFAULT_SLOT_ID) == "signed-out"
    assert QuotaFailoverService._login_state(agent, DEFAULT_SLOT_ID) == "signed-out"


@pytest.mark.parametrize("agent", MULTI_SCOPE)
def test_a_default_slot_with_any_one_scope_is_signed_in(vault: CredentialVault, agent: str) -> None:
    _seed(vault, agent, DEFAULT_SLOT_ID, declared_scopes(agent)[-1])
    assert ws_handlers._slot_login_reason(agent, DEFAULT_SLOT_ID) is None
    assert QuotaFailoverService._login_state(agent, DEFAULT_SLOT_ID) == "ok"


@pytest.mark.parametrize("agent", MULTI_SCOPE)
def test_a_named_account_is_read_under_its_own_scope(vault: CredentialVault, agent: str) -> None:
    first, second = declared_scopes(agent)[:2]
    profile = app.cli_profiles_store.create(agent_key=agent, name="acct", scope=first)
    slot = profile["id"]
    assert ws_handlers._slot_login_reason(agent, slot) == "signed-out"
    # Another provider's credential in the slot is not this account's login.
    _seed(vault, agent, slot, second)
    assert ws_handlers._slot_login_reason(agent, slot) == "signed-out"
    _seed(vault, agent, slot, first)
    assert ws_handlers._slot_login_reason(agent, slot) is None


def test_a_read_failure_still_does_not_invent_a_logout(
    vault: CredentialVault, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_team_backend.credential_vault import CredentialVaultError

    def boom(*_a, **_k):
        raise CredentialVaultError("mcode credential extract failed: disk")

    monkeypatch.setattr(vault, "read_slot", boom)
    assert ws_handlers._slot_login_reason("mcode", DEFAULT_SLOT_ID) is None


def test_routing_falls_back_past_a_signed_out_mcode(vault: CredentialVault) -> None:
    probe = cli_routing.app_probe()
    assert asyncio.run(probe("mcode", "")) == "signed-out"
    _seed(vault, "mcode", DEFAULT_SLOT_ID, "en")
    assert asyncio.run(probe("mcode", "")) is None


def test_a_refused_call_is_not_taken_for_a_login(
    vault: CredentialVault, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_team_backend.credential_vault import CredentialScopeError

    def refuse(*_a, **_k):
        raise CredentialScopeError("mcode needs a provider scope from ['cn', 'en'], got None")

    monkeypatch.setattr(vault, "read_slot", refuse)
    assert ws_handlers._slot_login_reason("mcode", DEFAULT_SLOT_ID) == "signed-out"
