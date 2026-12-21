"""cli_profiles.account_status: the login state of every sign-in account (and
each CLI's Default row) and the month's API key spend estimate, for the
Accounts page. Fake store; no credential is read."""

from __future__ import annotations

from typing import Any

from agent_team_backend import account_status_ws, app, cli_login_check, spend_reminder
from agent_team_backend.profiles_store import SUPPORTED_AGENT_KEYS


class _Store:
    def __init__(self, doc: dict[str, Any]) -> None:
        self.doc = doc

    def list(self) -> dict[str, Any]:
        return self.doc


DOC = {
    "defaults": {"codex": "p2"},
    "profiles": [
        {"id": "p1", "agentKey": "codex", "name": "one"},
        {"id": "p2", "agentKey": "codex", "name": "two"},
        {"id": "k1", "agentKey": "claude", "name": "key", "authKind": "api-key"},
    ],
}


def test_every_sign_in_account_and_default_row_gets_a_state_and_keys_none(monkeypatch):
    asked: list[tuple[str, str, bool]] = []

    def fake_state(agent: str, slot: str, *, in_use: bool, api_key: bool = False) -> str:
        asked.append((agent, slot, in_use))
        return "expired" if slot == "p1" else "ok"

    monkeypatch.setattr(cli_login_check, "login_state", fake_state)
    states = account_status_ws.login_states(_Store(DOC))

    assert states["codex"] == {"__default__": "ok", "p1": "expired", "p2": "ok"}
    assert "k1" not in states.get("claude", {})
    assert set(states) >= set(SUPPORTED_AGENT_KEYS)
    # In use is the CLI's active account: p2 for codex, Default elsewhere.
    assert ("codex", "p2", True) in asked and ("codex", "p1", False) in asked
    assert ("codex", "__default__", False) in asked and ("claude", "__default__", True) in asked


def test_the_payload_carries_the_spend_estimate(monkeypatch):
    store, ledger = _Store(DOC), object()
    monkeypatch.setattr(app, "cli_profiles_store", store, raising=False)
    monkeypatch.setattr(app, "cost_ledger", ledger, raising=False)
    monkeypatch.setattr(cli_login_check, "login_state", lambda *a, **k: "unknown")
    seen: list[tuple[Any, Any]] = []

    def fake_estimates(led: Any, st: Any, agent: str = "", now: float | None = None) -> dict[str, Any]:
        seen.append((led, st))
        return {"estimate": True, "available": True, "accounts": []}

    monkeypatch.setattr(spend_reminder, "estimates", fake_estimates)
    payload = account_status_ws.account_status()

    assert payload["apiKeySpend"] == {"estimate": True, "available": True, "accounts": []}
    assert seen == [(ledger, store)]
    assert payload["loginStates"]["codex"]["p1"] == "unknown"
