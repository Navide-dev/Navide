"""Whether an automatic switch reaches an API key account the user opened to
it, once every account keeps its login in a folder of its own. The installed
app moves the logins there at startup (claude_login_migration,
account_home_migration); a source checkout does not move codex, so the other
tests of the automatic switch run on the layout from before.

The real failover service, accounts file, vault and migrations in a temporary
home, with made-up logins and made-up keys. No CLI runs."""

from __future__ import annotations

import json
import time

import pytest

from agent_team_backend import account_home_migration, claude_login_migration, quota_failover, ws_handlers
from agent_team_backend import api_key_accounts as ak
from agent_team_backend.credential_vault import DEFAULT_SLOT_ID, LiveCredentials
from tests.test_automatic_switch_and_api_keys import (  # noqa: F401
    _Accounts,
    _Codex,
    _open_on_a,
    _open_to_automatic_switching,
    accounts,
)
from tests.test_quota_failover import snap, window


def _split_codex(accounts: _Accounts, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr("agent_team_backend.credential_vault.is_packaged_production_app", lambda: True)
    moved = account_home_migration.migrate(accounts.vault, accounts.store, "codex")
    assert moved and all(row.action != account_home_migration.FAILED for row in moved)
    assert quota_failover.config_dir_switch("codex")


def _split_claude(accounts: _Accounts) -> None:  # noqa: F811
    """A, the active account, gets the real home; B keeps its own folder."""
    vault, store = accounts.vault, accounts.store
    vault.home_owner = store.get_home_owner
    (vault._real_home / ".claude").mkdir(parents=True, exist_ok=True)
    for slot in (accounts.a, accounts.b):
        login = {"accessToken": "at-" + "fake", "refreshToken": "rt-" + "fake",
                 "expiresAt": (time.time() + 8 * 3600) * 1000}
        (vault.account_dir_path(slot) / ".credentials.json").write_text(
            json.dumps({"claudeAiOauth": login}), encoding="utf-8")
    moved = claude_login_migration.migrate(vault, store)
    assert moved and all(row.action != claude_login_migration.FAILED for row in moved)
    assert vault.claude_single_login() and vault.claude_owns_home(accounts.a)
    assert vault.claude_signed_in(accounts.a) and vault.claude_signed_in(accounts.b)


async def test_claude_goes_to_the_key_when_every_login_is_out(accounts: _Accounts) -> None:  # noqa: F811
    _split_claude(accounts)
    await _open_to_automatic_switching(accounts)
    accounts.h.exhausted_reading("claude", accounts.b)
    _open_on_a(accounts, "p1")

    assert await accounts.run_out() == "api-key-takeover"

    assert accounts.moved == [(accounts.key, ["p1"], True)]
    assert (accounts.active, accounts.new_panes) == ("A", "key")


async def test_claude_goes_to_a_login_that_has_quota_first(accounts: _Accounts) -> None:  # noqa: F811
    _split_claude(accounts)
    await _open_to_automatic_switching(accounts)
    accounts.h.headroom_reading("claude", accounts.b)

    await accounts.run_out()

    assert (accounts.active, accounts.new_panes, accounts.moved) == ("B", "", [])


async def test_codex_before_the_split_waits_and_then_goes_to_the_key(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    codex = _Codex(accounts)
    signing_in = [("term", None)]
    monkeypatch.setattr(ws_handlers, "_running_login_terminals",
                        lambda agent_key, slot: signing_in if slot == codex.b else [])
    assert not quota_failover.config_dir_switch("codex")

    assert await codex.run_out() == "no-candidate"
    assert codex.active == "A", "B is being signed in"

    signing_in.clear()
    codex.h.service.look_soon("codex")  # as a completed sign-in does
    codex.h.exhausted_reading("codex", codex.b)
    await accounts.look_again()
    assert codex.active == "key"


async def test_codex_after_the_split_does_not_go_to_the_key(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    """A known shortcoming, the same in 0.2.59: the key account has no folder
    of its own, so it reads as signed out and is never a target. Change this
    test when that is fixed."""
    codex = _Codex(accounts)
    codex.h.exhausted_reading("codex", codex.b)
    _split_codex(accounts, monkeypatch)

    assert await codex.run_out() == "no-candidate"

    assert codex.active == "A"
    rows = {row["slotId"]: row["loginState"] for row in await codex.h.service.candidates("codex")}
    assert (rows[codex.key], rows[codex.b]) == ("signed-out", "ok")


async def test_codex_after_the_split_still_goes_to_a_login(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    codex = _Codex(accounts)
    codex.h.headroom_reading("codex", codex.b)
    _split_codex(accounts, monkeypatch)

    await codex.run_out()

    assert codex.active == "B"


@pytest.mark.parametrize("quota", [False, True])
async def test_another_cli_goes_to_a_login_but_never_to_the_key(
    accounts: _Accounts, quota: bool,  # noqa: F811
) -> None:
    """grok stands for every CLI but claude and codex: their keys are not kept
    where the switch looks, so the key reads as signed out. The same in 0.2.59,
    and there is no split for them."""
    h, vault, store = accounts.h, accounts.vault, accounts.store

    def login(name: str) -> str:
        entry = {"key": f"at-{name}-" + "fake", "email": f"{name}@example.com"}
        return json.dumps({"https://auth.x.ai::fake": entry})

    vault.write_live("grok", LiveCredentials(secret=login("a")))
    b = str(store.create(agent_key="grok", name="B")["id"])
    vault.write_slot("grok", b, LiveCredentials(secret=login("b")))
    key = str(ak.create("grok", "key", "xai-" + "fakefakefake" + "3E5D")["id"])
    ak.update(key, {"autoSwitch": True})
    now = h.clock.now()
    h.usage.account_snapshots["grok"] = {
        slot: snap("grok", [window("monthly", used, 86400, now=now)], fetched_at=now)
        for slot, used in ((DEFAULT_SLOT_ID, 100), (b, 20 if quota else 100))
    }
    await h.service.set_policy("auto")

    incident, _ = await h.service.report(
        h.report_payload("grok", "", workspace_path="", window_kind="monthly"), _slot_id=DEFAULT_SLOT_ID)

    assert (store.list()["defaults"].get("grok") or DEFAULT_SLOT_ID) == (b if quota else DEFAULT_SLOT_ID)
    if not quota:
        assert incident.reason == "no-candidate"
    rows = {row["slotId"]: row["loginState"] for row in await h.service.candidates("grok")}
    assert rows[key] == "signed-out" and ak.key_present(store.get(key))
