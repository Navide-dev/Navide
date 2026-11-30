"""local_accounts.status: names and states of the local credentials, never a
secret value or any piece of one."""

from __future__ import annotations

import json
import logging
import secrets
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import app as app_module
from agent_team_backend import channels, local_accounts, webhook_keystore, webhook_service, ws_handlers


class Session:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)


async def call() -> dict[str, Any]:
    session = Session()
    await local_accounts.HANDLERS["local_accounts.status"](session, "id", "local_accounts.status", {})
    return session.sent[-1]


# The secret uses only uppercase letters the answer never holds in a row (no
# hex, no digits, no timestamp or key name can form a 4-letter run of them), so
# a 4-character piece found in the answer or the log can only be a leak.
SECRET_ALPHABET = "JKQVWXZ"


def fake_token(prefix: str) -> str:
    # Built at run time so no token-shaped literal sits in the repository.
    return prefix + "-" + "".join(secrets.choice(SECRET_ALPHABET) for _ in range(32))


class Profiles:
    def list(self) -> dict[str, Any]:
        return {
            "profiles": [
                {"id": "p1", "agentKey": "claude", "name": "Work", "authKind": None},
                {"id": "p2", "agentKey": "codex", "name": "Key", "authKind": "api-key"},
            ],
            "defaults": {},
            "defaultNames": {"claude": "Personal"},
        }


@pytest.fixture
def tokens(monkeypatch) -> dict[str, str]:
    t = {k: fake_token(k) for k in ("cli", "bot", "hook", "gh")}
    monkeypatch.setattr(app_module, "is_main_window", lambda session: True)
    monkeypatch.setattr(app_module, "cli_profiles_store", Profiles(), raising=False)
    monkeypatch.setattr(ws_handlers, "_profile_account_view", lambda: {
        "identities": {
            "claude": {
                "__default__": {"email": "me@example.test", "signedIn": True, "token": t["cli"]},
                "p1": {"email": "work@example.test", "signedIn": False},
            },
            "codex": {"p2": {"email": None, "signedIn": True, "apiKey": t["cli"]}},
        },
        "duplicates": {}, "accountDirs": {},
    })
    manager = SimpleNamespace(list=lambda: {"enabled": True, "platforms": [
        {"platform": "telegram", "accounts": [
            {"account": "default", "name": "Ops bot", "configured": True, "enabled": True,
             "status": {"connected": True, "identity": t["bot"]},
             "config": {"secret_hint": t["bot"][:4] + "…" + t["bot"][-4:], "token": t["bot"]}},
            {"account": "b2", "name": "", "configured": True, "enabled": False,
             "status": {"connected": False}, "config": {}},
        ]},
        {"platform": "slack", "accounts": [{"account": "default", "configured": False}]},
    ]})
    monkeypatch.setattr(channels, "get_manager", lambda: manager)
    store = SimpleNamespace(list=lambda: [
        {"id": "w1", "name": "CI", "enabled": True, "token_hash": t["hook"], "github_secret": t["gh"]},
        {"id": "w2", "name": "Form", "enabled": False},
    ])
    monkeypatch.setattr(webhook_service, "current", lambda: SimpleNamespace(store=store))
    return t


async def test_lists_names_and_states(tokens):
    resp = await call()
    assert resp["ok"]
    body = resp["payload"]
    cli = {a["agent"]: a["accounts"] for a in body["cli"]["agents"]}
    assert cli["claude"] == [
        {"id": "__default__", "name": "Personal", "kind": "login", "email": "me@example.test", "signed_in": True},
        {"id": "p1", "name": "Work", "kind": "login", "email": "work@example.test", "signed_in": False},
    ]
    assert cli["codex"] == [{"id": "p2", "name": "Key", "kind": "api-key", "email": "", "signed_in": True}]
    assert body["bots"]["items"] == [
        {"platform": "telegram", "account": "default", "name": "Ops bot", "enabled": True, "state": "connected"},
        {"platform": "telegram", "account": "b2", "name": "", "enabled": False, "state": "disabled"},
    ]
    assert body["webhooks"] | {"storage": None} == {"available": True, "storage": None, "triggers": 2, "enabled": 1}


def pieces(token: str) -> list[str]:
    secret = token.split("-", 1)[1]
    # Every 4-character slice: the masked hints are first-4 and last-4.
    return [secret[i:i + 4] for i in range(len(secret) - 3)]


def assert_no_piece(text: str, source: str, token: str) -> None:
    for piece in pieces(token):
        assert piece not in text, f"a piece of the {source} secret leaked"


async def test_answer_holds_no_piece_of_any_secret(tokens):
    text = json.dumps(await call())
    for source, token in tokens.items():
        assert_no_piece(text, source, token)


def hostile_cli(token: str, monkeypatch) -> None:
    # A buggy or hostile identity read echoes the credential in every field,
    # the whitelisted name and email included.
    class EchoProfiles:
        def list(self) -> dict[str, Any]:
            return {"profiles": [{"id": token, "agentKey": "claude", "name": token, "authKind": token}],
                    "defaultNames": {"claude": token}}

    monkeypatch.setattr(app_module, "cli_profiles_store", EchoProfiles(), raising=False)
    monkeypatch.setattr(ws_handlers, "_profile_account_view", lambda: {"identities": {"claude": {
        "__default__": {"email": token, "signedIn": True, "token": token},
        token: {"email": f"{token}@example.test", "signedIn": True},
    }}})


def hostile_bots(token: str, monkeypatch) -> None:
    manager = SimpleNamespace(list=lambda: {"platforms": [{"platform": token, "token": token, "accounts": [
        {"account": token, "name": f"bot {token}", "configured": True, "enabled": True,
         "status": {"connected": False, "last_error": f"401 {token}", "lifecycle": token},
         "config": {"secret_hint": token, "token": token}, "bot_id": token},
    ]}]})
    monkeypatch.setattr(channels, "get_manager", lambda: manager)


def hostile_webhooks(token: str, monkeypatch) -> None:
    store = SimpleNamespace(list=lambda: [{"id": token, "name": token, "enabled": True,
                                           "token_hash": token, "github_secret": token}])
    monkeypatch.setattr(webhook_service, "current", lambda: SimpleNamespace(store=store))
    monkeypatch.setattr(webhook_keystore, "protection", lambda: token)


HOSTILE = {"cli": hostile_cli, "bots": hostile_bots, "webhooks": hostile_webhooks}


@pytest.mark.parametrize("source", sorted(HOSTILE))
async def test_a_source_echoing_its_credential_leaks_nothing(tokens, monkeypatch, source):
    token = fake_token(source)
    HOSTILE[source](token, monkeypatch)
    text = json.dumps(await call())
    assert_no_piece(text, source, token)


@pytest.mark.parametrize("source", sorted(HOSTILE))
async def test_a_source_failing_with_its_credential_leaks_nothing(tokens, monkeypatch, caplog, source):
    token = fake_token(source)

    def boom(*_args: Any) -> Any:
        raise RuntimeError(f"could not read {token}")

    if source == "cli":
        monkeypatch.setattr(ws_handlers, "_profile_account_view", boom)
    elif source == "bots":
        monkeypatch.setattr(channels, "get_manager", lambda: SimpleNamespace(list=boom))
    else:
        monkeypatch.setattr(webhook_service, "current", lambda: SimpleNamespace(store=SimpleNamespace(list=boom)))
    caplog.set_level(logging.DEBUG)
    resp = await call()
    assert resp["payload"][source] == {"available": False}
    assert_no_piece(json.dumps(resp) + caplog.text, source, token)


async def test_one_failing_source_leaves_the_others(tokens, monkeypatch):
    def broken() -> None:
        raise RuntimeError("down")

    monkeypatch.setattr(channels, "get_manager", broken)
    monkeypatch.setattr(webhook_service, "current", lambda: None)
    body = (await call())["payload"]
    assert body["bots"] == {"available": False}
    assert body["webhooks"] == {"available": False}
    assert body["cli"]["available"] is True


async def test_refused_outside_a_main_window(tokens, monkeypatch):
    monkeypatch.setattr(app_module, "is_main_window", lambda session: False)
    resp = await call()
    assert not resp["ok"] and resp["error"]["code"] == "FORBIDDEN"


def test_registered_on_the_socket():
    assert "local_accounts.status" in ws_handlers._REGISTRY
