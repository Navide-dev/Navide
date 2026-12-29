"""A claude pane put back on the live login (its own account ran out, or the
user made it follow) runs on that login, not on the API key chosen for new
panes. Only when every login is out does it get the key the user opened to
that."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import api_key_accounts as ak
from agent_team_backend import app, ws_handlers
from agent_team_backend.credential_vault import DEFAULT_SLOT_ID, CredentialVault
from agent_team_backend.profiles_store import CliProfilesStore
from tests.test_api_key_accounts import (
    ANTHROPIC_KEY,
    UNCLEAR,
    _capture_events,
    _folder_login,
    _incident,
    _row,
    _Service,
    _unclear,
    store,  # noqa: F401 — fixture
    vault,  # noqa: F401 — fixture
)
from tests.test_app_cli_profiles import (  # noqa: F401 — pytest fixtures
    FakeAttribution,
    _session,
    _stub_agent_cli_probe,
    spawn_stubs,
)
from tests.test_claude_account_dir_spawn import _sign_in_dir, _spawn


class _Policy(_Service):
    """The failover service as far as a pane going back to the login asks it."""

    mode = "auto"
    tier = "exhausted"
    #: Other accounts whose own reading says they are out.
    spent: frozenset[str] = frozenset()
    #: No run is open.
    incidents: dict[str, Any] = {}

    def policy_mode(self) -> str:
        return self.mode

    def _slot_tier(self, agent_key: str, slot_id: str) -> str:
        if slot_id == self._current_slot(agent_key):
            return self.tier
        return "exhausted" if slot_id in self.spent else "unknown"

    def _ledger_vetoes(self, agent_key: str, slot_ids: list[str], snapshots: dict | None = None) -> set[str]:
        return super()._ledger_vetoes(agent_key, slot_ids)


@pytest.fixture
def service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Policy:
    s = _Policy(tmp_path)
    for name in ("policy_mode", "_slot_tier", "candidates", "_ledger_vetoes"):
        monkeypatch.setattr(app.quota_failover, name, getattr(s, name))
    # The app has one service for every test here: not the last test's ranking.
    monkeypatch.setattr(app.quota_failover, "_start_ranking", None)
    return s


def _key(store: CliProfilesStore, *, auto: bool, by_user: bool = True) -> str:  # noqa: F811
    key = ak.create("claude", "a", ANTHROPIC_KEY)["id"]
    if auto:
        ak.update(key, {"autoSwitch": True})
    store.set_pane_default("claude", key, automatic=not by_user)
    return key


# ── The whole start of a pane ────────────────────────────────────────────────


@pytest.mark.parametrize("auto", [False, True])
async def test_a_pane_put_back_on_the_login_does_not_get_the_key(
    store: CliProfilesStore, vault: CredentialVault, spawn_stubs: FakeAttribution,  # noqa: F811
    service: _Policy, auto: bool,
) -> None:
    login = store.create(agent_key="claude", name="A")
    store.set_default("claude", login["id"])
    _sign_in_dir(vault, login["id"])
    _key(store, auto=auto)
    service.tier = "fresh-headroom"

    created = await _spawn(_session(), metadata={"profile_id": "", "follow_login": True})

    assert created["metadata"]["profile_id"] == login["id"]
    assert created["env"]["CLAUDE_CONFIG_DIR"] == str(vault.account_dir_path(login["id"]))
    # It follows: the next account switch, or the login running out, moves it.
    assert created["metadata"]["credential_source"] == "vault"
    assert created["metadata"]["requested_profile_id"] == ""
    assert "follow_login" not in created["metadata"]


@pytest.mark.parametrize("tier", ["fresh-headroom", "unknown", "exhausted"])
@pytest.mark.parametrize("ran_on", ["", DEFAULT_SLOT_ID, "gone", "signed out"])
async def test_a_reopened_pane_nobody_pressed_for_goes_to_the_login(
    store: CliProfilesStore, vault: CredentialVault, spawn_stubs: FakeAttribution,  # noqa: F811
    service: _Policy, ran_on: str, tier: str,
) -> None:
    """Not to the key chosen for new panes: not with every login out either (that
    key was not opened to stepping in), nor when its own account is signed out."""
    service.tier = tier
    login = store.create(agent_key="claude", name="A")
    store.set_default("claude", login["id"])
    _sign_in_dir(vault, login["id"])
    named = store.create(agent_key="claude", name="B")["id"] if ran_on == "signed out" else ""
    key = _key(store, auto=False)

    created = await _spawn(_session(), metadata={
        "profile_id": named, "reopened_from": named or ran_on, "reopen_reason": "restore"})

    assert key != created["metadata"]["profile_id"] == login["id"]
    assert not {"reopened_from", "reopen_reason"} & set(created["metadata"])


@pytest.mark.parametrize("reason", [None, "", "a way added later"])
@pytest.mark.parametrize("ran_on", ["", DEFAULT_SLOT_ID, "gone"])
async def test_a_way_to_reopen_that_is_not_listed_gets_no_key_and_is_logged(
    store: CliProfilesStore, vault: CredentialVault, spawn_stubs: FakeAttribution,  # noqa: F811
    service: _Policy, caplog: pytest.LogCaptureFixture, ran_on: str, reason: str | None,
) -> None:
    service.tier = "fresh-headroom"
    login = store.create(agent_key="claude", name="A")["id"]
    store.set_default("claude", login)
    _sign_in_dir(vault, login)
    key = _key(store, auto=False)
    sent = {"profile_id": "", "reopened_from": ran_on, **({} if reason is None else {"reopen_reason": reason})}

    with caplog.at_level("WARNING"):
        created = await _spawn(_session(), metadata=sent)

    assert created["metadata"]["profile_id"] == login
    said = [r for r in caplog.records if "in a way that is not listed" in r.getMessage()]
    assert len(said) == 1 and repr(reason or "") in said[0].getMessage()
    assert not any(secret in said[0].getMessage() for secret in (key, login, ANTHROPIC_KEY))
    assert not {"reopened_from", "reopen_reason"} & set(created["metadata"])


@pytest.mark.parametrize("reason", sorted(ak.REOPEN_REASONS))
async def test_no_way_to_reopen_gives_the_key_and_the_listed_ones_are_not_logged(
    store: CliProfilesStore, vault: CredentialVault, spawn_stubs: FakeAttribution,  # noqa: F811
    service: _Policy, caplog: pytest.LogCaptureFixture, reason: str,
) -> None:
    service.tier = "fresh-headroom"
    login = store.create(agent_key="claude", name="A")["id"]
    store.set_default("claude", login)
    _sign_in_dir(vault, login)
    _key(store, auto=False)

    created = await _spawn(_session(), metadata={"profile_id": "", "reopened_from": "", "reopen_reason": reason})

    assert created["metadata"]["profile_id"] == login
    assert "in a way that is not listed" not in caplog.text


@pytest.mark.parametrize("tier", ["fresh-headroom", "unknown", "exhausted"])
@pytest.mark.parametrize("ran_on", ["", DEFAULT_SLOT_ID, "gone"])
async def test_a_reopened_pane_gets_no_key_that_was_not_chosen_for_new_panes(
    store: CliProfilesStore, vault: CredentialVault, spawn_stubs: FakeAttribution,  # noqa: F811
    service: _Policy, ran_on: str, tier: str,
) -> None:
    """Opened again after it was put away, after a restart or by a rebuild: no
    more use of a key than in 0.2.59, also with one allowed to step in."""
    service.tier = tier
    login = store.create(agent_key="claude", name="A")["id"]
    store.set_default("claude", login)
    _sign_in_dir(vault, login)
    ak.update(ak.create("claude", "a", ANTHROPIC_KEY)["id"], {"autoSwitch": True})

    created = await _spawn(_session(), metadata={"profile_id": "", "reopened_from": ran_on})

    assert created["metadata"]["profile_id"] == login


async def test_a_reopened_pane_fixed_to_a_login_stays_on_it(
    store: CliProfilesStore, vault: CredentialVault, spawn_stubs: FakeAttribution,  # noqa: F811
    service: _Policy,
) -> None:
    login = store.create(agent_key="claude", name="A")["id"]
    _sign_in_dir(vault, login)
    _key(store, auto=False)

    created = await _spawn(_session(), metadata={"profile_id": login, "reopened_from": login})

    assert created["metadata"]["profile_id"] == login


@pytest.mark.parametrize("ran_on", ["", DEFAULT_SLOT_ID])
async def test_a_reopened_pane_does_not_get_a_key_automatic_switching_chose_while_the_login_has_quota(
    store: CliProfilesStore, vault: CredentialVault, spawn_stubs: FakeAttribution,  # noqa: F811
    service: _Policy, ran_on: str,
) -> None:
    service.tier = "fresh-headroom"
    _key(store, auto=True, by_user=False)

    created = await _spawn(_session(), metadata={"profile_id": "", "reopened_from": ran_on})

    assert created["metadata"]["profile_id"] == DEFAULT_SLOT_ID


@pytest.mark.parametrize("named", [False, True])
async def test_a_reopened_pane_that_ran_on_the_key_stays_on_it(
    store: CliProfilesStore, vault: CredentialVault, spawn_stubs: FakeAttribution,  # noqa: F811
    service: _Policy, named: bool,
) -> None:
    service.tier = "fresh-headroom"
    key = _key(store, auto=False)

    created = await _spawn(_session(), metadata={"profile_id": key if named else "", "reopened_from": key})

    assert created["metadata"]["profile_id"] == key


async def test_a_reopened_pane_gets_the_key_opened_to_that_with_every_login_out(
    store: CliProfilesStore, vault: CredentialVault, spawn_stubs: FakeAttribution,  # noqa: F811
    service: _Policy,
) -> None:
    key = _key(store, auto=True)

    created = await _spawn(_session(), metadata={"profile_id": "", "reopened_from": DEFAULT_SLOT_ID})

    assert created["metadata"]["profile_id"] == key


@pytest.mark.parametrize("active", ["login", "key"])
@pytest.mark.parametrize("chosen", [False, True])
@pytest.mark.parametrize("pin", ["", "login", "other", "signed out", "unread", "key"])
async def test_a_key_is_looked_at_where_a_claude_pane_starts(
    store: CliProfilesStore, vault: CredentialVault, spawn_stubs: FakeAttribution,  # noqa: F811
    service: _Policy, monkeypatch: pytest.MonkeyPatch, active: str, chosen: bool, pin: str,
) -> None:
    """What an agent is told of the account it names is what the pane then runs
    on; the user's own pane on the same account opens whatever that is."""
    from agent_team_backend import pane_cli_switch
    from agent_team_backend.mcp_server import open_agent_account

    ids = {"": ""} | {name: store.create(agent_key="claude", name=name)["id"] for name in ("login", "other", "signed out", "unread")}
    for name in ("login", "other"):
        _sign_in_dir(vault, ids[name])
    ids["key"] = _key(store, auto=False)
    if not chosen:
        store.set_pane_default("claude", None)
    store.set_default("claude", ids[active])
    monkeypatch.setattr(vault, "claude_login_unreadable", lambda slot: slot == ids["unread"])
    service.tier = "fresh-headroom"

    refused = open_agent_account.key_refusal("claude", ids[pin])
    moved = pane_cli_switch.closed_key("claude", ids[pin])
    created = await _spawn(_session(), metadata={"profile_id": ids[pin]})

    on_key = created["metadata"]["profile_id"] == ids["key"]
    assert on_key == {"": chosen or active == "key", "signed out": chosen or active == "key", "key": True}.get(pin, False)
    assert (refused is not None) == on_key
    # A pane moved with none named goes to the account in use, not to the key for new panes.
    assert (moved is not None) == (on_key if pin else active == "key")
    ak.update(ids["key"], {"allowAgents": True})
    assert open_agent_account.key_refusal("claude", ids[pin]) is None and pane_cli_switch.closed_key("claude", ids[pin]) is None


async def test_with_every_login_out_a_key_not_opened_to_that_is_not_used(
    store: CliProfilesStore, vault: CredentialVault, spawn_stubs: FakeAttribution,  # noqa: F811
    service: _Policy,
) -> None:
    """The key is the user's choice for new panes only."""
    key = _key(store, auto=False)

    created = await _spawn(_session(), metadata={"profile_id": "", "follow_login": True})

    assert created["metadata"]["profile_id"] != key


async def test_a_new_pane_still_gets_the_key_chosen_for_new_panes(
    store: CliProfilesStore, vault: CredentialVault, spawn_stubs: FakeAttribution,  # noqa: F811
    service: _Policy,
) -> None:
    key = _key(store, auto=False)
    service.tier = "fresh-headroom"

    created = await _spawn(_session())

    assert created["metadata"]["profile_id"] == key


async def test_with_every_login_out_the_pane_gets_the_key_opened_to_that(
    store: CliProfilesStore, vault: CredentialVault, spawn_stubs: FakeAttribution,  # noqa: F811
    service: _Policy,
) -> None:
    key = _key(store, auto=True)

    created = await _spawn(_session(), metadata={"profile_id": "", "follow_login": True})

    assert created["metadata"]["profile_id"] == key
    assert created["env"]["CLAUDE_CONFIG_DIR"] == str(vault.account_dir_path(key))


@pytest.mark.parametrize("tier,fixed", [("exhausted", True), ("fresh-headroom", False)])
async def test_the_window_is_told_whether_the_pane_is_on_the_live_login(
    store: CliProfilesStore, vault: CredentialVault, spawn_stubs: FakeAttribution,  # noqa: F811
    service: _Policy, tier: str, fixed: bool,
) -> None:
    _key(store, auto=True)
    service.tier = tier
    session = _session()

    await _spawn(session, metadata={"profile_id": "", "follow_login": True})

    resolved = next(m for m in session.websocket.sent  # type: ignore[attr-defined]
                    if m.get("type") == "pane.account_resolved")
    assert resolved["payload"]["fixed"] is fixed
    assert resolved["payload"]["on_key"] is fixed  # the only thing it is fixed to here


def test_the_pane_is_filed_under_the_account_it_runs_on(
    store: CliProfilesStore, vault: CredentialVault, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    """Filed under the key, a restore would open the pane on it."""
    key = _key(store, auto=False)
    running = {"on-login": DEFAULT_SLOT_ID, "new-pane": key}
    monkeypatch.setattr(app.quota_failover, "_running_account", running.get)

    pin = ws_handlers._profile_pin_for_bookkeeping
    assert pin("claude", "on-login", "") == DEFAULT_SLOT_ID
    assert pin("claude", "new-pane", "") == key
    assert pin("claude", "no-terminal", "") == key
    assert pin("claude", "on-login", key) == key


@pytest.mark.parametrize("ran_on", ["login", "key"])
async def test_a_pane_whose_cli_ended_at_once_reopens_on_what_it_ran_on(
    store: CliProfilesStore, vault: CredentialVault, spawn_stubs: FakeAttribution,  # noqa: F811
    service: _Policy, monkeypatch: pytest.MonkeyPatch, ran_on: str,
) -> None:
    """One that ran on the login, filed under the key, would count as one that ran
    on a key at the next start of the app and be charged. One that did run on the
    key stays on it."""
    service.tier = "fresh-headroom"
    login = store.create(agent_key="claude", name="A")["id"]
    store.set_default("claude", login)
    _sign_in_dir(vault, login)
    account = {"login": login, "key": _key(store, auto=False)}[ran_on]
    monkeypatch.setattr(app.quota_failover, "_running_account", lambda _pane: None)
    pane = f"ended-{ran_on}"

    # Opened for real: a new pane is on the key, a restored one on the login.
    opened = await _spawn(_session(), pane_id=pane, metadata={
        "profile_id": "", **({"reopened_from": "", "reopen_reason": "restore"} if ran_on == "login" else {})})
    noted = app.pane_account_history.current_profile(pane)
    filed = ws_handlers._profile_pin_for_bookkeeping("claude", pane, "")
    reopened = await _spawn(_session(), metadata={
        "profile_id": "", "reopened_from": filed, "reopen_reason": "restore"})

    assert opened["metadata"]["profile_id"] == noted == filed == account
    assert reopened["metadata"]["profile_id"] == account


def test_a_pane_that_ended_is_filed_under_the_key_as_before_when_that_is_its_own_or_nothing_is_noted(
    store: CliProfilesStore, vault: CredentialVault, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    key = _key(store, auto=False)
    monkeypatch.setattr(app.quota_failover, "_running_account", lambda _pane: None)
    app.pane_account_history.pin("ended-named", DEFAULT_SLOT_ID)
    app.pane_account_history.pin("ended-long-ago", DEFAULT_SLOT_ID)
    app.pane_account_history.release("ended-long-ago")

    pin = ws_handlers._profile_pin_for_bookkeeping
    assert pin("claude", "ended-named", key) == key
    assert pin("claude", "ended-long-ago", "") == key


async def _record(kind: str, ws: str, pane: str, **payload: Any) -> str:
    """A window writes ``pane`` down in place of "before", with no terminal yet:
    its start still waits. The account on record after it."""
    session = _session()
    where = ({"stage_index": 0, "slot_label": "a"} if kind == "pipeline.slot_spawn"
             else {"previous_pane_id": "before"})
    await app.handle_message(session, {"id": "r1", "type": kind, "payload": {
        "workspace_path": ws, "pane_id": pane, "agent": "claude", "profile_id": "", **where, **payload}})
    assert session.websocket.sent[0]["ok"] is True, session.websocket.sent  # type: ignore[attr-defined]
    return next(p for p in app.project_store.peek(ws).panes if p.pane_id == pane).profile_id


def _recorded_before(kind: str, ws: str, account: str, agent: str = "claude") -> None:
    if kind == "pipeline.slot_spawn":
        app.project_store.start_pipeline(ws, task_description="t", total_stages=1, stage_blueprint=[
            {"stage_id": "01", "slots": [{"label": "a", "agent": agent}]}])
        app.project_store.record_slot_spawn(
            ws, stage_index=0, slot_label="a", pane_id="before", agent=agent, profile_id=account)
    else:
        app.project_store.record_manual_pane_spawn(ws, pane_id="before", agent=agent, profile_id=account)


RECORDS = ["manual_pane.spawn", "pipeline.slot_spawn"]


@pytest.mark.parametrize("kind", RECORDS)
@pytest.mark.parametrize("ran_on", ["login", "key"])
async def test_a_pane_nobody_pressed_to_reopen_keeps_its_recorded_account_until_it_starts(
    store: CliProfilesStore, vault: CredentialVault, tmp_path: Path, ran_on: str, kind: str,  # noqa: F811
) -> None:
    ws, pane = str(tmp_path), f"waits-{ran_on}-{kind}"
    login = store.create(agent_key="claude", name="A")["id"]
    old_key = ak.create("claude", "old", ANTHROPIC_KEY + "-old")["id"]
    _key(store, auto=False)  # new panes get another key than the one it ran on
    account = {"login": login, "key": old_key}[ran_on]
    _recorded_before(kind, ws, account)

    assert await _record(kind, ws, pane, reopened_unpressed=True) == account
    # Not known, so not noted as an account either.
    assert app.pane_account_history.intervals(pane) == []


@pytest.mark.parametrize("kind", RECORDS)
async def test_a_pane_the_user_reopened_or_a_new_one_of_a_run_is_still_filed_under_the_key(
    store: CliProfilesStore, vault: CredentialVault, tmp_path: Path, kind: str,  # noqa: F811
) -> None:
    """The user's rebuild left for another tab meanwhile, and a run started again
    whose folder waits for them: both will start on the key."""
    ws = str(tmp_path)
    login = store.create(agent_key="claude", name="A")["id"]
    key = _key(store, auto=False)
    _recorded_before(kind, ws, login)

    assert await _record(kind, ws, f"pressed-{kind}") == key
    assert app.pane_account_history.current_profile(f"pressed-{kind}") == key


@pytest.mark.parametrize("by_user", [True, False])
@pytest.mark.parametrize("kind", RECORDS)
async def test_a_pane_put_back_on_the_login_is_filed_under_the_active_account_until_it_starts(
    store: CliProfilesStore, vault: CredentialVault, tmp_path: Path, kind: str, by_user: bool,  # noqa: F811
) -> None:
    """After an account switch the pane waited for: the user's too, which counts as
    pressed. Neither the key for new panes nor the key it left."""
    ws = str(tmp_path)
    login = store.create(agent_key="claude", name="A")["id"]
    store.set_default("claude", login)
    key = _key(store, auto=False)
    _recorded_before(kind, ws, key)

    said = {} if by_user else {"reopened_unpressed": True}
    assert await _record(kind, ws, f"back-{by_user}-{kind}", follow_login=True, **said) == login


@pytest.mark.parametrize("kind", RECORDS)
async def test_a_pane_on_another_cli_is_not_filed_under_the_old_ones_account_or_the_key(
    store: CliProfilesStore, vault: CredentialVault, tmp_path: Path, kind: str,  # noqa: F811
) -> None:
    ws = str(tmp_path)
    other = store.create(agent_key="codex", name="C")["id"]
    login = store.create(agent_key="claude", name="A")["id"]
    store.set_default("claude", login)
    _key(store, auto=False)
    _recorded_before(kind, ws, other, agent="codex")

    assert await _record(kind, ws, f"other-cli-{kind}", reopened_unpressed=True) == login


async def test_a_pane_whose_switch_to_another_cli_failed_wakes_on_the_login_it_had(
    store: CliProfilesStore, vault: CredentialVault, spawn_stubs: FakeAttribution, tmp_path: Path,  # noqa: F811
) -> None:
    """Neither CLI started: the record goes back to claude under the same pane id, on
    the account the window names (switchedPaneGone). New panes get a key."""
    ws = str(tmp_path)
    other = store.create(agent_key="codex", name="C")["id"]
    login = store.create(agent_key="claude", name="A")["id"]
    _sign_in_dir(vault, login)
    store.set_default("claude", login)
    key = _key(store, auto=False)
    _recorded_before("manual_pane.spawn", ws, other, agent="codex")
    app.pane_account_history.pin("before", other)

    filed = await _record("manual_pane.spawn", ws, "before", profile_id=login)
    assert filed == login
    # A chat asks before it wakes the pane, as a key is chosen for new ones.
    assert ak.wake_verdict("claude", filed) == "unclear"
    # On its card's account, and with none named, as a chat's wake opens it.
    for i, asked in enumerate((filed, "")):
        woken = await _spawn(_session(), metadata={
            "profile_id": asked, "reopened_from": asked, "reopen_reason": "restore" if asked else "agent-resume"})
        assert woken["metadata"]["profile_id"] == login != key, i


@pytest.mark.parametrize("active", ["login", "key"])
async def test_a_pane_opened_by_nobodys_press_with_no_record_is_filed_under_the_active_account(
    store: CliProfilesStore, vault: CredentialVault, spawn_stubs: FakeAttribution,  # noqa: F811
    tmp_path: Path, active: str,
) -> None:
    """An agent's resume of an old conversation, and the new conversation agreed to
    when an account ran out, whose folder waits for the user."""
    login = store.create(agent_key="claude", name="A")["id"]
    _sign_in_dir(vault, login)
    account = {"login": login, "key": ak.create("claude", "own", ANTHROPIC_KEY + "-own")["id"]}[active]
    store.set_default("claude", account)
    new_panes = _key(store, auto=False)

    pane = f"no-record-{active}"
    ws = str(tmp_path)
    filed = await _record("manual_pane.spawn", ws, pane, previous_pane_id="", reopened_unpressed=True)
    reopened = await _spawn(_session(), metadata={
        "profile_id": filed, "reopened_from": filed, "reopen_reason": "restore"})

    assert filed == reopened["metadata"]["profile_id"] == account != new_panes
    # A new pane, and one the user opened, still get the key for new panes.
    assert await _record("manual_pane.spawn", ws, f"new-{active}", previous_pane_id="") == new_panes


# ── A new pane when automatic switching chose the key ────────────────────────


@pytest.mark.parametrize("change", [
    {"tier": "fresh-headroom"},  # the quota is back
    # Not known to be out: nothing is charged, though the pane may stop there.
    {"tier": "unknown"},
    # The user turned automatic switching off since.
    {"auto": False},
    {"mode": "notify"},
    {"mode": "off"},
])
async def test_a_new_pane_starts_on_the_login_unless_every_login_is_known_to_be_out(
    store: CliProfilesStore, vault: CredentialVault, spawn_stubs: FakeAttribution,  # noqa: F811
    service: _Policy, change: dict[str, Any],
) -> None:
    key = _key(store, auto=True, by_user=False)
    if "auto" in change:
        ak.update(key, {"autoSwitch": change["auto"]})
    service.tier = change.get("tier", "exhausted")
    service.mode = change.get("mode", "auto")

    created = await _spawn(_session())

    assert created["metadata"]["profile_id"] == DEFAULT_SLOT_ID


async def test_a_new_pane_gets_that_key_while_every_login_is_out(
    store: CliProfilesStore, vault: CredentialVault, spawn_stubs: FakeAttribution,  # noqa: F811
    service: _Policy,
) -> None:
    key = _key(store, auto=True, by_user=False)

    created = await _spawn(_session())

    assert created["metadata"]["profile_id"] == key


@pytest.mark.parametrize("change", [
    {"tier": "fresh-headroom"}, {"tier": "unknown"}, {"mode": "off"}, {"auto": False},
])
async def test_the_key_the_user_chose_for_new_panes_is_never_passed_over(
    store: CliProfilesStore, vault: CredentialVault, spawn_stubs: FakeAttribution,  # noqa: F811
    service: _Policy, change: dict[str, Any],
) -> None:
    key = _key(store, auto=change.get("auto", True))
    service.tier = change.get("tier", "exhausted")
    service.mode = change.get("mode", "auto")
    # Automatic switching landing on the same key does not make it its own.
    store.set_pane_default("claude", key, automatic=True)

    created = await _spawn(_session())

    assert created["metadata"]["profile_id"] == key


async def test_a_pane_that_names_the_key_runs_on_it_whoever_chose_the_default(
    store: CliProfilesStore, vault: CredentialVault, spawn_stubs: FakeAttribution,  # noqa: F811
    service: _Policy,
) -> None:
    """As the window does when automatic switching moves its panes."""
    key = _key(store, auto=True, by_user=False)
    service.tier = "unknown"

    created = await _spawn(_session(), metadata={"profile_id": key})

    assert created["metadata"]["profile_id"] == key


def test_who_chose_the_default_is_kept_and_the_user_takes_it_over(
    store: CliProfilesStore, vault: CredentialVault, service: _Policy,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = ak.create("claude", "a", ANTHROPIC_KEY)["id"]
    ak.update(key, {"autoSwitch": True})
    _capture_events(monkeypatch)
    assert asyncio.run(ak.take_over(service, _incident())) is True
    assert store.pane_default_is_automatic("claude") is True
    # Read again from the file, as after a restart of the app.
    assert CliProfilesStore(path=store.path, profiles_root=store.profiles_root).pane_default_is_automatic("claude")

    store.set_pane_default("claude", key)
    assert store.pane_default_is_automatic("claude") is False


async def test_pressing_the_key_already_in_use_makes_it_the_users_choice(
    store: CliProfilesStore, vault: CredentialVault, spawn_stubs: FakeAttribution,  # noqa: F811
    service: _Policy, monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = _key(store, auto=True, by_user=False)
    service.tier = "fresh-headroom"
    _capture_events(monkeypatch)

    session = _session()
    await ws_handlers.cli_profiles_set_pane_default(
        session, "m1", "cli_profiles.set_pane_default", {"agent_key": "claude", "profile_id": key})

    assert session.websocket.sent[0]["payload"]["ok"] is True  # type: ignore[attr-defined]
    assert store.pane_default_is_automatic("claude") is False
    created = await _spawn(_session())
    assert created["metadata"]["profile_id"] == key


# ── What it runs on instead of the login ─────────────────────────────────────


def test_after_the_takeover_a_pane_that_runs_out_later_still_gets_the_key(
    store: CliProfilesStore, vault: CredentialVault, service: _Policy,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every login ran out and the key took over. A pane fixed to another
    account runs out after that: the login's incident is spent, so no second
    takeover would come and move the pane off the spent login."""
    key = ak.create("claude", "a", ANTHROPIC_KEY)["id"]
    ak.update(key, {"autoSwitch": True})
    _capture_events(monkeypatch)
    assert asyncio.run(ak.take_over(service, _incident())) is True
    assert store.get_pane_default("claude") == key

    assert asyncio.run(ak.slot_in_place_of_login(service)) == key


@pytest.mark.parametrize("change", [
    {"auto": False},  # the key is for new panes only
    {"mode": "notify"},
    {"mode": "off"},
    {"tier": "fresh-headroom"},
    {"tier": "stale-headroom"},
    {"tier": "reset-expected"},
    {"tier": "unknown"},
])
def test_the_key_is_not_spent_unless_the_login_is_known_to_be_out(
    store: CliProfilesStore, vault: CredentialVault, service: _Policy, change: dict[str, Any],  # noqa: F811
) -> None:
    _key(store, auto=change.get("auto", True))
    service.mode = change.get("mode", "auto")
    service.tier = change.get("tier", "exhausted")

    assert asyncio.run(ak.slot_in_place_of_login(service)) == ""


def test_another_login_that_can_take_the_pane_comes_before_the_key(
    store: CliProfilesStore, vault: CredentialVault, service: _Policy,  # noqa: F811
) -> None:
    key = _key(store, auto=True)
    other = store.create(agent_key="claude", name="B")["id"]
    _sign_in_dir(vault, other)
    # The key is a candidate of its own and does not count as a login.
    service.ranked = [_row(DEFAULT_SLOT_ID, "exhausted", "current"), _row(key, "unknown", None)]
    assert asyncio.run(ak.slot_in_place_of_login(service)) == key
    service.ranked.append(_row(other, "fresh-headroom", None))
    assert asyncio.run(ak.slot_in_place_of_login(service)) == other


@pytest.mark.parametrize("tier", ["unknown", "reset-expected", "stale-headroom"])
def test_another_login_is_used_only_on_a_current_reading(
    store: CliProfilesStore, vault: CredentialVault, service: _Policy, tier: str,  # noqa: F811
) -> None:
    """Without one the pane goes on the live login: neither is charged."""
    _key(store, auto=True)
    other = store.create(agent_key="claude", name="B")["id"]
    _sign_in_dir(vault, other)
    service.ranked = [_row(other, tier, None)]

    assert asyncio.run(ak.slot_in_place_of_login(service)) == ""


def test_another_login_that_no_pane_can_start_on_is_not_used(
    store: CliProfilesStore, vault: CredentialVault, service: _Policy,  # noqa: F811
) -> None:
    _key(store, auto=True)
    other = store.create(agent_key="claude", name="B")["id"]
    service.ranked = [_row(other, "fresh-headroom", None)]

    assert asyncio.run(ak.slot_in_place_of_login(service)) == ""


@pytest.mark.parametrize("tier,uses", [("fresh-headroom", "other"), ("unknown", "login")])
def test_an_account_a_run_already_tried_is_not_out(
    store: CliProfilesStore, vault: CredentialVault, service: _Policy, tier: str, uses: str,  # noqa: F811
) -> None:
    _key(store, auto=True)
    other = store.create(agent_key="claude", name="B")["id"]
    _sign_in_dir(vault, other)
    service.ranked = [{**_row(other, tier, "tried"), "loginState": "ok"}]

    assert asyncio.run(ak.slot_in_place_of_login(service)) == (other if uses == "other" else "")


@pytest.mark.parametrize("known_by", ["reading", "ledger", "expired"])
def test_a_tried_account_leaves_the_pane_to_the_key_only_when_its_reading_says_it_is_out(
    store: CliProfilesStore, vault: CredentialVault, service: _Policy, known_by: str,  # noqa: F811
) -> None:
    """A sign-in that expired may have quota behind it, and the ledger is also
    stamped by what a pane showed: neither is enough for a charge."""
    key = _key(store, auto=True)
    other = store.create(agent_key="claude", name="B")["id"]
    _sign_in_dir(vault, other)
    # A spent account's row reads "unknown", as rank_candidates writes it.
    service.ranked = [{**_row(other, "unknown", "tried"), "loginState": "expired" if known_by == "expired" else "ok"}]
    if known_by == "reading":
        service.spent = frozenset({other})
    if known_by == "ledger":
        service.vetoed = {other}

    assert asyncio.run(ak.slot_in_place_of_login(service)) == (key if known_by == "reading" else "")


def test_a_tried_account_signed_in_only_in_its_folder_comes_before_the_key(
    store: CliProfilesStore, vault: CredentialVault, service: _Policy,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _key(store, auto=True)
    login = _folder_login(store, vault, monkeypatch)
    service.ranked = [{**_row(login, excluded="tried"), "loginState": "signed-out"}]

    assert asyncio.run(ak.slot_in_place_of_login(service)) == login


@pytest.mark.parametrize("in_folder_only", [False, True])
async def test_a_pane_is_not_put_back_on_the_account_that_just_ran_out(
    store: CliProfilesStore, vault: CredentialVault, spawn_stubs: FakeAttribution,  # noqa: F811
    service: _Policy, monkeypatch: pytest.MonkeyPatch, in_folder_only: bool,
) -> None:
    """The reading from before it ran out still shows quota. The key is paid
    for once the pane's own log holds the error too, not on its screen alone."""
    key = _key(store, auto=True)
    if in_folder_only:
        left = _folder_login(store, vault, monkeypatch)
        service.ranked = [_row(left)]
    else:
        left = store.create(agent_key="claude", name="B")["id"]
        _sign_in_dir(vault, left)
        service.ranked = [_row(left, "fresh-headroom", None)]

    # The user made the pane follow: nothing says that account is out.
    assert await ak.slot_in_place_of_login(service) == left

    failover, now = app.quota_failover, app.quota_failover._now()
    monkeypatch.setattr(app, "_pane_activity", {})
    monkeypatch.setattr(failover, "_said", {("claude", left): {"p1": (now, now + 3600, "session", None)}})
    monkeypatch.setattr(failover, "_said_sure", {})
    assert await ak.slot_in_place_of_login(failover, left) == ""

    app._record_pane_activity("p1", "turn_complete", "You've hit your session limit · resets 3pm (Asia/Taipei)",
                              detail="api_error", source="log", event_wall=now)
    created = await _spawn(_session(), metadata={"profile_id": "", "follow_login": True, "spent_account": left})
    assert created["metadata"]["profile_id"] == key
    assert "spent_account" not in created["metadata"]


async def test_a_pane_on_another_login_stays_there(
    store: CliProfilesStore, vault: CredentialVault, spawn_stubs: FakeAttribution,  # noqa: F811
    service: _Policy, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _key(store, auto=True)
    other = store.create(agent_key="claude", name="B")["id"]
    _sign_in_dir(vault, other)
    service.ranked = [_row(other, "fresh-headroom", None)]

    session = _session()
    created = await _spawn(session, metadata={"profile_id": "", "follow_login": True})

    assert created["metadata"]["profile_id"] == other
    resolved = next(m for m in session.websocket.sent  # type: ignore[attr-defined]
                    if m.get("type") == "pane.account_resolved")["payload"]
    assert (resolved["fixed"], resolved["on_key"]) == (True, False)
    # Fixed: a switch does not restart it on the login that ran out.
    assert created["metadata"]["credential_source"] == "account-dir"
    # It is filed under that account, and a pane that names it opens on it.
    monkeypatch.setattr(app.quota_failover, "_running_account", lambda _pane: other)
    assert ws_handlers._profile_pin_for_bookkeeping("claude", "claude-pane", "") == other
    reopened = await _spawn(_session(), metadata={"profile_id": other})
    assert reopened["metadata"]["profile_id"] == other


def test_a_login_with_quota_in_its_own_folder_comes_before_the_key(
    store: CliProfilesStore, vault: CredentialVault, service: _Policy,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _key(store, auto=True)
    login = _folder_login(store, vault, monkeypatch)
    service.ranked = [_row(login)]

    assert asyncio.run(ak.slot_in_place_of_login(service)) == login


@pytest.mark.parametrize("folder_tier", ["fresh-headroom", "unknown"])
def test_a_login_that_may_have_quota_does_not_hide_one_that_has(
    store: CliProfilesStore, vault: CredentialVault, service: _Policy, folder_tier: str,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _key(store, auto=True)
    unsure = store.create(agent_key="claude", name="B")["id"]
    _sign_in_dir(vault, unsure)
    login = _folder_login(store, vault, monkeypatch)
    service.ranked = [_row(unsure, "unknown", None), _row(login, folder_tier)]

    # With neither known to have quota it stays on the live login: no charge.
    expected = login if folder_tier == "fresh-headroom" else ""
    assert asyncio.run(ak.slot_in_place_of_login(service)) == expected


@pytest.mark.parametrize("how", list(UNCLEAR))
@pytest.mark.parametrize("excluded", ["signed-out", "tried"])
async def test_a_pane_opens_on_the_login_while_an_account_is_not_understood(
    store: CliProfilesStore, vault: CredentialVault, spawn_stubs: FakeAttribution,  # noqa: F811
    service: _Policy, how: str, excluded: str,
) -> None:
    login = store.create(agent_key="claude", name="A")["id"]
    store.set_default("claude", login)
    _sign_in_dir(vault, login)
    _key(store, auto=True)
    other = store.create(agent_key="claude", name="B")["id"]
    service.ranked = [_unclear(_row(other, excluded=excluded), how)]

    assert await ak.slot_in_place_of_login(service) == ""
    created = await _spawn(_session(), metadata={"profile_id": "", "follow_login": True})
    assert created["metadata"]["profile_id"] == login


def test_accounts_that_cannot_be_read_spend_nothing(
    store: CliProfilesStore, vault: CredentialVault, service: _Policy,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _key(store, auto=True)

    async def unreadable(agent_key: str) -> list[dict]:
        raise RuntimeError("no accounts")

    monkeypatch.setattr(service, "candidates", unreadable)
    assert asyncio.run(ak.slot_in_place_of_login(service)) == ""
