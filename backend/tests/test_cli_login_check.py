"""A CLI account other than claude whose login stopped working is told once,
naming the CLI and the account, and cleared on recovery (plan mcp_98adcf, C2).
Accounts not in use are judged locally: cursor from its own token end times,
codex not at all ("unknown"). cli_accounts_list's loginState reads only what
Navide already holds. Fake vault, fake store, fake tokens built at run time."""

from __future__ import annotations

import asyncio
import base64
import json
import time
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import cli_login_check, identity_notice, server_link
from agent_team_backend.channels import quick_menu
from agent_team_backend.cli_vendors.cursor import (
    CURSOR_KEYCHAIN_ACCOUNT, CURSOR_KEYCHAIN_SERVICE, CURSOR_REFRESH_KEYCHAIN_SERVICE,
)


def _fake_jwt(exp: float | None) -> str:
    # Built at run time: no credential-shaped literal in the repository.
    def part(obj: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")

    claims: dict[str, Any] = {"sub": "auth0|" + "user_" + "x" * 6}
    if exp is not None:
        claims["exp"] = exp
    return ".".join([part({"alg": "none"}), part(claims), "s" + "i" * 8])


def _cursor_secret(access: str | None, refresh: str | None = None) -> str:
    items: dict[str, str] = {}
    if access is not None:
        items[f"{CURSOR_KEYCHAIN_SERVICE}|{CURSOR_KEYCHAIN_ACCOUNT}"] = access
    if refresh is not None:
        items[f"{CURSOR_REFRESH_KEYCHAIN_SERVICE}|{CURSOR_KEYCHAIN_ACCOUNT}"] = refresh
    return json.dumps({"keychain": items})


NOW = 1_800_000_000.0
PAST = NOW - 3600
FUTURE = NOW + 3600


@pytest.mark.parametrize("secret,state", [
    (lambda: _cursor_secret(_fake_jwt(FUTURE)), "ok"),
    (lambda: _cursor_secret(_fake_jwt(PAST)), "expired"),
    (lambda: _cursor_secret(_fake_jwt(PAST), _fake_jwt(PAST)), "expired"),
    # A renewal token still inside its end may renew the session: not a lapse.
    (lambda: _cursor_secret(_fake_jwt(PAST), _fake_jwt(FUTURE)), "unknown"),
    (lambda: _cursor_secret(_fake_jwt(PAST), _fake_jwt(None)), "unknown"),
    (lambda: _cursor_secret(_fake_jwt(None)), "unknown"),
    (lambda: _cursor_secret(None), "signed-out"),
    (lambda: "not json", "signed-out"),
])
def test_a_parked_cursor_login_is_judged_from_its_own_end_times(secret, state):
    assert cli_login_check.cursor_slot_state(secret(), now=NOW) == state


class Manager:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def notify_identity(self, kind: str, status: str, **kw: Any) -> None:
        self.sent.append({"kind": kind, "status": status, **kw})

    def bot_login_states(self) -> dict[str, tuple[str | None, str]]:
        return {}


class Store:
    def __init__(self, profiles: list[dict[str, Any]], defaults: dict[str, str] | None = None) -> None:
        self.profiles = profiles
        self.defaults = defaults or {}

    def list(self) -> dict[str, Any]:
        return {"profiles": self.profiles, "defaults": self.defaults, "defaultNames": {"codex": "Home"}}

    def get(self, profile_id: str) -> dict[str, Any] | None:
        return next((p for p in self.profiles if p["id"] == profile_id), None)


class Vault:
    def __init__(self, secrets: dict[tuple[str, str], str | None]) -> None:
        self.secrets = secrets
        self.reads: list[tuple[str, str]] = []

    def read_slot(self, agent: str, slot_id: str, **_: Any) -> Any:
        self.reads.append((agent, slot_id))
        return SimpleNamespace(secret=self.secrets.get((agent, slot_id)))


@pytest.fixture
def wired(monkeypatch):
    from agent_team_backend import app, channels

    identity_notice._reset_for_tests()
    cli_login_check._reset_for_tests()
    events: list[dict[str, Any]] = []

    async def broadcast(event: dict[str, Any]) -> None:
        events.append(event)

    manager = Manager()
    monkeypatch.setattr(app, "broadcast_main_windows", broadcast, raising=False)
    monkeypatch.setattr(channels, "get_manager", lambda: manager)
    monkeypatch.setattr(server_link, "_link", None)
    yield SimpleNamespace(events=events, manager=manager, app=app)
    identity_notice._reset_for_tests()
    cli_login_check._reset_for_tests()


def test_a_refused_read_of_the_codex_account_in_use_is_told_once_and_cleared(wired, monkeypatch):
    from agent_team_backend.usage_service import service

    monkeypatch.setattr(wired.app, "cli_profiles_store",
                        Store([{"id": "p-work", "agentKey": "codex", "name": "work@example.com"}]), raising=False)
    asyncio.run(service._tell_cli_login("codex", "p-work", {"status": "expired"}))
    asyncio.run(service._tell_cli_login("codex", "p-work", {"status": "expired"}))
    assert len(wired.manager.sent) == 1
    sent = wired.manager.sent[0]
    assert sent["status"] == "needs-login" and sent["cli"] == "Codex CLI"
    assert sent["label"] == "w***@example.com" and sent["relogin"] == ("codex", "p-work")
    notice = wired.events[0]["payload"]
    assert notice["key"] == "cli:codex:p-work" and notice["cli"] == "Codex CLI"
    # Anything but ok / expired (a rate limit, an error) says nothing.
    asyncio.run(service._tell_cli_login("codex", "p-work", {"status": "error"}))
    assert len(wired.events) == 1
    asyncio.run(service._tell_cli_login("codex", "p-work", {"status": "ok"}))
    assert wired.events[-1]["type"] == identity_notice.CLEARED_EVENT


def test_a_default_cursor_account_is_named_default(wired, monkeypatch):
    from agent_team_backend.usage_service import service

    monkeypatch.setattr(wired.app, "cli_profiles_store", Store([]), raising=False)
    asyncio.run(service._tell_cli_login("cursor", "__default__", {"status": "expired"}))
    assert wired.manager.sent[0]["label"] == "Default" and wired.manager.sent[0]["cli"] == "Cursor CLI"
    # The built-in Default signs in from Settings: no chat button.
    assert wired.manager.sent[0]["relogin"] is None


def test_parked_accounts_are_looked_at_locally_and_told_once(wired, monkeypatch):
    store = Store([
        {"id": "c-live", "agentKey": "cursor", "name": "Live"},
        {"id": "c-old", "agentKey": "cursor", "name": "Old"},
        {"id": "x-park", "agentKey": "codex", "name": "Parked"},
        {"id": "x-key", "agentKey": "codex", "name": "Key", "authKind": "api-key"},
    ], defaults={"cursor": "c-live", "codex": "__default__"})
    vault = Vault({
        ("cursor", "c-old"): _cursor_secret(_fake_jwt(time.time() - 60)),
        ("cursor", "__default__"): _cursor_secret(_fake_jwt(time.time() + 3600)),
        ("codex", "x-park"): "{}",
    })
    monkeypatch.setattr(wired.app, "cli_profiles_store", store, raising=False)
    monkeypatch.setattr(wired.app, "credential_vault", vault, raising=False)
    asyncio.run(cli_login_check.check(force=True))
    # The accounts in use and the API key are never read here.
    assert sorted(vault.reads) == [("codex", "x-park"), ("cursor", "__default__"), ("cursor", "c-old")]
    assert [s["label"] for s in wired.manager.sent] == ["Old"]
    assert wired.manager.sent[0]["cli"] == "Cursor CLI" and wired.manager.sent[0]["relogin"] == ("cursor", "c-old")
    assert cli_login_check._states == {
        ("cursor", "__default__"): "ok", ("cursor", "c-old"): "expired", ("codex", "x-park"): "unknown",
    }
    asyncio.run(cli_login_check.check(force=True))
    assert len(wired.manager.sent) == 1
    # Signed in again: cleared.
    vault.secrets[("cursor", "c-old")] = _cursor_secret(_fake_jwt(time.time() + 3600))
    asyncio.run(cli_login_check.check(force=True))
    assert wired.events[-1] == {**wired.events[-1], "type": identity_notice.CLEARED_EVENT}
    assert wired.events[-1]["payload"]["key"] == "cli:cursor:c-old:parked"


def test_a_dev_backend_does_not_look_on_its_own(wired, monkeypatch):
    vault = Vault({})
    monkeypatch.delenv("NAVIDE_LOGIN_EXPIRY", raising=False)
    monkeypatch.setattr(wired.app, "credential_vault", vault, raising=False)
    monkeypatch.setattr(wired.app, "cli_profiles_store", Store([], {"cursor": "x"}), raising=False)
    asyncio.run(cli_login_check.check())
    assert vault.reads == []


def test_login_state_reads_only_what_navide_holds(wired, monkeypatch):
    from agent_team_backend.usage_service import service

    monkeypatch.setattr(service, "account_snapshots", {
        "codex": {"p-ok": {"status": "ok", "stale": False}, "p-stale": {"status": "ok", "stale": True},
                  "p-gone": {"status": "no-credentials"}, "p-dead": {"status": "expired", "stale": True}},
    })
    cli_login_check._states[("cursor", "c-old")] = "expired"
    assert cli_login_check.login_state("codex", "p-ok", in_use=True) == "ok"
    assert cli_login_check.login_state("codex", "p-stale", in_use=False) == "unknown"
    assert cli_login_check.login_state("codex", "p-gone", in_use=True) == "signed-out"
    assert cli_login_check.login_state("codex", "p-dead", in_use=False) == "expired"
    assert cli_login_check.login_state("cursor", "c-old", in_use=False) == "expired"
    assert cli_login_check.login_state("codex", "p-none", in_use=False) == "unknown"
    assert cli_login_check.login_state("codex", "p-ok", in_use=True, api_key=True) == "unknown"
    # An open "needs sign-in" notice (a pane or a refused read) wins.
    asyncio.run(identity_notice.report("cli", "codex:p-ok", identity_notice.NEEDS_LOGIN, "Work"))
    assert cli_login_check.login_state("codex", "p-ok", in_use=True) == "expired"
    assert set(cli_login_check.LOGIN_STATES) == {"ok", "expired", "signed-out", "unknown"}


@pytest.mark.parametrize("lang", sorted(quick_menu.STRINGS))
def test_the_named_chat_text_exists_in_every_language(lang):
    text = quick_menu.text(lang, "identity_cli_needs_login_named", name="Work", cli="Codex CLI", platform="", days="")
    assert "Work" in text and "Codex CLI" in text and "{" not in text
    if lang != "en-US":
        assert text != quick_menu.text("en-US", "identity_cli_needs_login_named", name="Work", cli="Codex CLI")


def test_the_manager_sends_the_named_text_with_a_sign_in_button():
    from agent_team_backend import prompt_skills
    from agent_team_backend.channels import manager as manager_mod

    sent: list[dict[str, Any]] = []
    owner = SimpleNamespace(location=lambda: "owner-chat", platform="telegram")

    async def send(loc: Any, text: str, **kw: Any) -> None:
        sent.append({"loc": loc, "text": text, **kw})

    async def lang() -> str:
        return prompt_skills.language({prompt_skills.LANGUAGE_KEY: "en-US"})

    fake = SimpleNamespace(mirror=SimpleNamespace(send=send), _main_bot_chats=lambda: [owner], _lang=lang)
    asyncio.run(manager_mod.ChannelManager.notify_identity(
        fake, "cli", "needs-login", label="Work", platform="codex", relogin=("codex", "p-1"), cli="Codex CLI"))
    assert sent[0]["text"] == quick_menu.text("en-US", "identity_cli_needs_login_named", name="Work", cli="Codex CLI")
    assert sent[0]["buttons"] == [(quick_menu.text("en-US", "identity_relogin_button"),
                                   manager_mod.RELOGIN_CALLBACK_PREFIX + "codex:p-1")]


def _malformed_tokens() -> list[str]:
    # Each built at run time; each makes decoding fail a different way.
    body = "x" * 12
    return [
        "hdr." + "!!" + body + "." + "sig",  # payload not base64
        "hdr." + base64.urlsafe_b64encode(b"not-json-" + body.encode()).decode() + ".sig",  # not JSON
        "hdr." + base64.urlsafe_b64encode(b"[1,2]").decode() + ".sig" + body,  # JSON but not an object
        "only-two." + body,  # not three parts
        "hdr." + base64.urlsafe_b64encode(b'{"exp":"soon"}').decode() + ".sig" + body,  # exp not a number
    ]


@pytest.mark.asyncio
async def test_no_cursor_token_text_reaches_logs_errors_notices_or_the_mcp_list(wired, monkeypatch, caplog):
    import logging

    from agent_team_backend import agent_messaging
    from agent_team_backend.mcp_server import server as plan_mcp
    from agent_team_backend.mcp_server import wiring as plan_mcp_wiring

    caplog.set_level(logging.DEBUG)
    expired = _fake_jwt(time.time() - 60)
    malformed = _malformed_tokens()
    raising = _fake_jwt(time.time() - 60) + "raise"
    secrets = {("cursor", "c-exp"): _cursor_secret(expired, expired)}
    profiles = [{"id": "c-live", "agentKey": "cursor", "name": "Live"},
                {"id": "c-exp", "agentKey": "cursor", "name": "Old"},
                {"id": "c-raise", "agentKey": "cursor", "name": "Raise"}]
    for i, token in enumerate(malformed):
        slot = f"c-bad{i}"
        profiles.append({"id": slot, "agentKey": "cursor", "name": f"Bad {i}"})
        secrets[("cursor", slot)] = _cursor_secret(token, token)

    class LeakyVault(Vault):
        def read_slot(self, agent: str, slot_id: str, **kw: Any) -> Any:
            if slot_id == "c-raise":
                # A read failure whose message carries the credential.
                raise RuntimeError("keychain said " + raising)
            return super().read_slot(agent, slot_id, **kw)

    store = Store(profiles, defaults={"cursor": "c-live"})
    monkeypatch.setattr(wired.app, "cli_profiles_store", store, raising=False)
    monkeypatch.setattr(wired.app, "credential_vault", LeakyVault(secrets), raising=False)
    monkeypatch.setattr(wired.app, "_PTY_OWNERS", {})
    monkeypatch.setattr(wired.app, "pane_account_history",
                        SimpleNamespace(current_profile=lambda _pane: "unknown"), raising=False)

    # Decoding failures read as a state, never as an error carrying the text.
    for token in malformed:
        assert cli_login_check.cursor_slot_state(_cursor_secret(token)) in ("unknown", "signed-out")
    await cli_login_check.check(force=True)
    assert cli_login_check._states[("cursor", "c-exp")] == "expired"
    assert cli_login_check._states[("cursor", "c-raise")] == "unknown"
    assert all(cli_login_check._states[("cursor", f"c-bad{i}")] == "unknown" for i in range(len(malformed)))

    agent_messaging._reset_for_test()
    agent_messaging.register("pa", "caller", "/ws/alpha", agent_key="claude")
    params = {"pane": "pa", "t": plan_mcp_wiring.caller_token("pa")}
    ctx = SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(query_params=params)))
    try:
        listed = await plan_mcp.cli_accounts_list(ctx, agent="cursor")
    finally:
        agent_messaging._reset_for_test()
    rows = {r["id"]: r["loginState"] for r in listed["accounts"]}
    assert rows["c-exp"] == "expired" and rows["c-bad0"] == "unknown"

    seen = "\n".join([
        caplog.text,
        json.dumps(listed, ensure_ascii=False),
        json.dumps(wired.events, ensure_ascii=False, default=str),
        json.dumps(wired.manager.sent, ensure_ascii=False, default=str),
        repr(cli_login_check._states),
    ])
    for token in [expired, raising, *malformed]:
        assert token not in seen
        # Nor any of its parts long enough to mean something.
        assert all(part not in seen for part in token.split(".") if len(part) >= 12)
