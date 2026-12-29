"""What an automatic switch does with a claude API key account the user opened
to it: the key is for when every login is known to be out, and the active
account stays a login. Panes the key took over stay on it when a login has
quota again, until the user puts them back.

The real failover service, accounts file and credential vault in a temporary
home, with made-up logins and made-up keys. Every test comes in through the
quota report; nothing in between is replaced. No pane is open, no CLI runs."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from agent_team_backend import api_key_accounts as ak
from agent_team_backend import app, quota_failover, ws_handlers
from agent_team_backend.credential_vault import DEFAULT_SLOT_ID, CredentialVault, LiveCredentials
from agent_team_backend.profiles_store import CliProfilesStore
from tests.test_claude_account_dir_spawn import _sign_in_dir
from tests.test_quota_failover import Harness


# Split so no scanner reads these as real credentials.
FAKE_KEY = "sk-ant-" + "api03-" + "fakefakefake" + "7F2A"
FAKE_CODEX_KEY = "sk-" + "proj-" + "fakefakefake" + "9C1B"


class _Accounts:
    """Logins A (active) and B, and a key, on the real vault and store."""

    def __init__(self, h: Harness, vault: CredentialVault, store: CliProfilesStore) -> None:
        self.h, self.vault, self.store = h, vault, store
        self.a, self.b = (str(store.create(agent_key="claude", name=n)["id"]) for n in "AB")
        for slot, email in ((self.a, "a@example.com"), (self.b, "b@example.com")):
            _sign_in_dir(vault, slot, email)
        store.set_default("claude", self.a)
        self.key = str(ak.create("claude", "key", FAKE_KEY)["id"])
        h.exhausted_reading("claude", self.a)
        # The ledger keeps records, so that it has none of the built-in claude
        # account says nobody ever signed in to it.
        h.exhausted_reading("copilot", DEFAULT_SLOT_ID)
        h.ledger.observe("copilot", DEFAULT_SLOT_ID, h.usage.account_snapshots["copilot"][DEFAULT_SLOT_ID],
                         now=h.clock.now())

    async def run_out(self) -> str:
        """The usage poll reads the active account as spent. The outcome."""
        self.incident, created = await self.h.service.report(
            self.h.report_payload("claude", "", workspace_path=""), _slot_id=self.a)
        assert created and self.incident.trusted
        return str(self.incident.reason)

    async def look_again(self) -> None:
        """The wait of a run that was not sure of a login is over."""
        look = f"look:{self.incident.id}"
        assert look in self.h.service._timers
        self.h.clock.advance(quota_failover.LOOK_AGAIN_S)
        self.h.service._disarm_timer(look)
        await self.h.service.tick(look)

    @property
    def moved(self) -> list[tuple[str, list[str], bool]]:
        """What the windows were told to reopen: (account, panes, paid)."""
        return [(e["payload"]["profileId"], e["payload"]["paneIds"], e["payload"]["paid"])
                for e in self.h.events_of(ak.TAKEOVER_EVENT)]

    @property
    def active(self) -> str:
        return {self.a: "A", self.b: "B", self.key: "key"}[self.store.list()["defaults"]["claude"]]

    @property
    def new_panes(self) -> str:
        chosen = self.store.get_pane_default("claude")
        return "key" if chosen == self.key else "login" if chosen else ""


@pytest.fixture
def accounts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Accounts:
    h = Harness(tmp_path, monkeypatch)  # its vault and store are replaced below
    vault = CredentialVault(
        root=tmp_path / "root", real_home=tmp_path / "home",
        security_runner=lambda args, input_text=None: (1, ""), platform="linux",
    )
    store = CliProfilesStore(path=tmp_path / "accounts.json", profiles_root=tmp_path / "root")
    monkeypatch.setattr(app, "credential_vault", vault)
    monkeypatch.setattr(app, "cli_profiles_store", store)
    monkeypatch.setattr(app.tokens_store, "account_day_rows", lambda: [])
    monkeypatch.setattr(ws_handlers, "_switch_history", {})
    monkeypatch.setattr(ak.osplat, "impl_name", "_linux")  # Windows takes no claude key
    monkeypatch.setattr(ak, "login_policy_blocks", lambda agent_key: False)

    async def record(event: dict) -> None:
        h.events.append(event)

    monkeypatch.setattr(app, "broadcast_main_windows", record)
    return _Accounts(h, vault, store)


@pytest.fixture
def key_used_past_0259(monkeypatch: pytest.MonkeyPatch) -> None:
    """The user decided that the key is also used where 0.2.59 did not. What it
    is until then is ``test_key_after_a_switch_as_in_0259``'s."""
    monkeypatch.setattr(ak, "KEY_USED_PAST_0259", True)


async def _open_to_automatic_switching(accounts: _Accounts) -> None:
    ak.update(accounts.key, {"autoSwitch": True})
    await accounts.h.service.set_policy("auto")


async def test_with_every_login_out_the_key_is_used(accounts: _Accounts) -> None:
    """What the user asked for by opening the key to automatic switching."""
    await _open_to_automatic_switching(accounts)
    accounts.h.exhausted_reading("claude", accounts.b)

    await accounts.run_out()

    assert "key" in (accounts.active, accounts.new_panes)


async def test_with_every_login_out_the_key_does_not_become_the_active_account(accounts: _Accounts) -> None:
    await _open_to_automatic_switching(accounts)
    accounts.h.exhausted_reading("claude", accounts.b)

    reason = await accounts.run_out()

    assert (accounts.active, accounts.new_panes, reason) == ("A", "key", "api-key-takeover")


async def test_after_the_key_took_over_the_active_account_is_still_a_login(accounts: _Accounts) -> None:
    """The panes stay on the key: only the user puts them back. New panes start
    on the login once it has quota again (the user's choice, 2026-12-28)."""
    await _open_to_automatic_switching(accounts)
    accounts.h.exhausted_reading("claude", accounts.b)
    await accounts.run_out()

    accounts.h.clock.advance(2 * 3600)
    for slot in (accounts.a, accounts.b):
        accounts.h.headroom_reading("claude", slot)
        accounts.h.service.observe_usage("claude", slot, accounts.h.usage.account_snapshots["claude"][slot])
        for _ in range(50):
            await asyncio.sleep(0.01)

    assert (accounts.active, accounts.new_panes) == ("A", "")


@pytest.mark.parametrize("reading", ["current", "old", "none"])
async def test_a_login_that_may_have_quota_is_taken_before_the_key(accounts: _Accounts, reading: str) -> None:
    await _open_to_automatic_switching(accounts)
    if reading != "none":
        at = accounts.h.clock.now() - (45 * 60 if reading == "old" else 0)
        accounts.h.headroom_reading("claude", accounts.b, fetched_at=at)

    await accounts.run_out()

    assert (accounts.active, accounts.new_panes) == ("B", "")


async def test_a_login_policy_keeps_the_key_out(accounts: _Accounts, monkeypatch: pytest.MonkeyPatch) -> None:
    await _open_to_automatic_switching(accounts)
    accounts.h.exhausted_reading("claude", accounts.b)
    monkeypatch.setattr(ak, "login_policy_blocks", lambda agent_key: True)

    await accounts.run_out()

    assert (accounts.active, accounts.new_panes) == ("A", "")

    # Its panes are not left for good: the first login back takes them.
    accounts.h.clock.advance(60)
    accounts.h.headroom_reading("claude", accounts.b)
    accounts.h.service.observe_usage("claude", accounts.b, accounts.h.usage.account_snapshots["claude"][accounts.b])
    for _ in range(50):
        await asyncio.sleep(0.01)
    assert (accounts.active, accounts.new_panes) == ("B", "")


@pytest.mark.parametrize("moves", [True, False])
async def test_only_a_run_that_is_still_stopped_is_reminded_about(accounts: _Accounts, moves: bool) -> None:
    if moves:
        await _open_to_automatic_switching(accounts)
    else:
        await accounts.h.service.set_policy("auto")  # the key stays closed to it
    accounts.h.exhausted_reading("claude", accounts.b, resets_in=9 * 3600)
    assert await accounts.run_out() == ("api-key-takeover" if moves else "no-candidate")
    await asyncio.sleep(0.01)
    said = len(accounts.h.events_of("quota_failover.stuck"))

    accounts.h.clock.advance(quota_failover.STUCK_REMIND_S)
    await accounts.h.service.tick(f"stuck:{accounts.incident.id}")
    await asyncio.sleep(0.01)

    assert len(accounts.h.events_of("quota_failover.stuck")) == said + (0 if moves else 1)


async def test_the_panes_on_the_spent_login_reopen_on_the_key(accounts: _Accounts) -> None:
    await _open_to_automatic_switching(accounts)
    accounts.h.exhausted_reading("claude", accounts.b)
    accounts.h.pane(accounts.h.session(), "t1", "claude", "p1", auth_scope="claude", credential_source="vault")

    await accounts.run_out()

    assert accounts.moved == [(accounts.key, ["p1"], True)]


@pytest.mark.parametrize("quota", [True, False])
async def test_a_login_being_signed_in_again_is_waited_for(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, quota: bool,
) -> None:
    """Whether it has quota is not known yet. Once it is, the run goes on by
    itself: to that login, or to the key when that one is out too."""
    signing_in = [("term", None)]
    monkeypatch.setattr(ws_handlers, "_running_login_terminals",
                        lambda agent_key, slot: signing_in if slot == accounts.b else [])
    await _open_to_automatic_switching(accounts)
    accounts.h.exhausted_reading("claude", accounts.b)

    assert await accounts.run_out() == "no-candidate"
    assert (accounts.active, accounts.new_panes, accounts.moved) == ("A", "", [])

    await asyncio.sleep(0.01)
    told = len(accounts.h.events_of("quota_failover.stuck"))
    await accounts.look_again()
    assert (accounts.active, accounts.new_panes, accounts.moved) == ("A", "", [])
    assert len(accounts.h.events_of("quota_failover.stuck")) == told, "said once, not at every look"

    signing_in.clear()
    if quota:
        accounts.h.headroom_reading("claude", accounts.b)
    await accounts.look_again()

    assert (accounts.active, accounts.new_panes) == (("B", "") if quota else ("A", "key"))


@pytest.mark.parametrize("quota", [True, False])
async def test_the_key_is_not_used_once_the_quota_of_the_active_login_may_be_back(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, quota: bool,
) -> None:
    """The run waited for B past the time A's quota resets. A is read again
    before any charge: still out, the key takes over; with quota, nothing moves."""
    signing_in: list = [("term", None)]
    monkeypatch.setattr(ws_handlers, "_running_login_terminals",
                        lambda agent_key, slot: signing_in if slot == accounts.b else [])
    await _open_to_automatic_switching(accounts)
    assert await accounts.run_out() == "no-candidate"
    accounts.h.clock.advance(3600)
    signing_in.clear()
    accounts.h.exhausted_reading("claude", accounts.b)

    for _ in range(2):
        await accounts.look_again()
    await asyncio.sleep(0.01)
    assert (accounts.new_panes, accounts.incident.reason) == ("", "no-candidate")
    assert len(accounts.h.events_of("quota_failover.stuck")) == 1, "nothing is said again meanwhile"

    if quota:
        accounts.h.headroom_reading("claude", accounts.a)
        accounts.h.service.observe_usage(
            "claude", accounts.a, accounts.h.usage.account_snapshots["claude"][accounts.a])
        assert not accounts.incident.open
    else:
        accounts.h.exhausted_reading("claude", accounts.a)
        await accounts.look_again()
    assert (accounts.active, accounts.new_panes) == ("A", "" if quota else "key")


@pytest.mark.skipif(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                    reason="needs a folder the test itself cannot read")
@pytest.mark.parametrize("quota", [True, False])
async def test_a_login_that_cannot_be_read_right_now_is_not_out(accounts: _Accounts, quota: bool) -> None:
    """Nothing moves to the key, nor to that login. Once it can be read the
    run goes on by itself."""
    await _open_to_automatic_switching(accounts)
    if quota:
        accounts.h.headroom_reading("claude", accounts.b)
    folder = accounts.vault.account_dir_path(accounts.b)
    folder.chmod(0)
    try:
        assert await accounts.run_out() == "no-candidate"
        await accounts.look_again()
        assert (accounts.active, accounts.new_panes, accounts.moved) == ("A", "", [])
    finally:
        folder.chmod(0o700)
    if not quota:
        accounts.h.exhausted_reading("claude", accounts.b)

    await accounts.look_again()

    assert (accounts.active, accounts.new_panes) == (("B", "") if quota else ("A", "key"))


@pytest.mark.parametrize("readable", [True, pytest.param(False, marks=pytest.mark.skipif(
    os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="needs a folder the test itself cannot read"))])
async def test_an_older_login_left_in_its_folder_is_not_the_login_of_the_home_account(
    accounts: _Accounts, readable: bool,
) -> None:
    """B runs in the real home. The startup migration leaves an older copy in
    B's own folder when it cannot tell which one is newer. A pane moved to B
    would run on the login in the home, which is signed out or cannot be read."""
    accounts.store.set_home_owner("claude", accounts.b)
    accounts.vault.home_owner = accounts.store.get_home_owner
    home = accounts.vault.claude_config_dir(accounts.b)
    home.mkdir(parents=True, exist_ok=True)
    assert accounts.vault.account_dir_signed_in(accounts.b) and not accounts.vault.claude_signed_in(accounts.b)
    await _open_to_automatic_switching(accounts)
    accounts.h.headroom_reading("claude", accounts.b)
    home.chmod(0o700 if readable else 0)
    try:
        reason = await accounts.run_out()
    finally:
        home.chmod(0o700)

    assert (accounts.active, reason, accounts.new_panes) == ("A", "no-candidate", "")


@pytest.mark.usefixtures("key_used_past_0259")
@pytest.mark.parametrize("quota", [True, False])
async def test_accounts_that_cannot_be_read_do_not_use_the_key(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, quota: bool,
) -> None:
    """Whether any login is out is not known. The run waits, and goes on by
    itself once the accounts can be read."""
    await _open_to_automatic_switching(accounts)
    if quota:
        accounts.h.headroom_reading("claude", accounts.b)
    else:
        accounts.h.exhausted_reading("claude", accounts.b)
    read, broken = accounts.h.service.candidates, [True]

    async def candidates(agent_key: str) -> list[dict]:
        if broken:
            raise RuntimeError("keychain")
        return await read(agent_key)

    monkeypatch.setattr(accounts.h.service, "candidates", candidates)

    assert await accounts.run_out() == "no-candidate"
    await accounts.look_again()
    assert (accounts.active, accounts.new_panes, accounts.moved) == ("A", "", [])

    broken.clear()
    await accounts.look_again()

    assert (accounts.active, accounts.new_panes) == (("B", "") if quota else ("A", "key"))
    # The same run: its row in the notifications no longer says there is no account.
    assert accounts.incident.reason != "no-candidate"


async def test_a_new_pane_does_not_get_the_key_when_the_second_read_fails(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A pane that starts looks at the accounts twice. The first look got too
    old to share in between, and the new one fails."""
    ranked = await _key_stands_in_for_new_panes(accounts, monkeypatch)
    read = accounts.h.service.candidates

    async def candidates(agent_key: str) -> list[dict]:
        rows = await read(agent_key)
        if len(ranked) == 1:
            accounts.h.clock.advance(quota_failover.START_RANKING_S)
        elif len(ranked) == 2:
            raise RuntimeError("keychain")
        return rows

    monkeypatch.setattr(accounts.h.service, "candidates", candidates)

    assert await _start(accounts) == {""} and len(ranked) == 2
    assert await _start(accounts) == {accounts.key}


async def test_a_login_known_to_be_spent_need_not_be_read(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _open_to_automatic_switching(accounts)
    accounts.h.exhausted_reading("claude", accounts.b)
    signed_in = accounts.vault.claude_signed_in
    monkeypatch.setattr(accounts.vault, "claude_signed_in", lambda slot: slot != accounts.b and signed_in(slot))
    monkeypatch.setattr(accounts.vault, "claude_login_unreadable", lambda slot: slot == accounts.b)

    await accounts.run_out()

    assert (accounts.active, accounts.new_panes) == ("A", "key")


async def test_a_login_that_turns_out_to_be_signed_out_still_holds_back_the_key(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _open_to_automatic_switching(accounts)
    accounts.h.headroom_reading("claude", accounts.b)
    (accounts.vault.account_dir_path(accounts.b) / ".credentials.json").unlink()
    unreadable = {accounts.b}
    monkeypatch.setattr(accounts.vault, "claude_login_unreadable", lambda slot: slot in unreadable)

    assert await accounts.run_out() == "no-candidate"
    assert (accounts.active, accounts.new_panes) == ("A", "")

    unreadable.clear()
    await accounts.look_again()

    assert (accounts.active, accounts.new_panes) == ("A", ""), "it may have quota: the user is asked to sign in"

    accounts.h.exhausted_reading("claude", accounts.b)
    await accounts.look_again()

    assert (accounts.active, accounts.new_panes) == ("A", "key"), "never the login that is not there"


@pytest.mark.skipif(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                    reason="needs a folder the test itself cannot read")
async def test_a_login_that_stays_unreadable_is_looked_at_less_often(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each look reads the keychain and the system may ask each time: every
    minute for three minutes, then every ten, also in the next run for the same
    account. Once the login can be read it is every minute again."""
    service, unreadable = accounts.h.service, accounts.vault.claude_login_unreadable
    folder = accounts.vault.account_dir_path(accounts.b)
    signing_in, reads = [], []

    def read(slot: str) -> bool:
        reads.append(slot)
        return unreadable(slot)

    monkeypatch.setattr(accounts.vault, "claude_login_unreadable", read)
    monkeypatch.setattr(ws_handlers, "_running_login_terminals",
                        lambda agent_key, slot: signing_in if slot == accounts.b else [])

    def next_look() -> int:
        timer = service._timers[f"look:{accounts.incident.id}"]
        return round(timer.when() - asyncio.get_running_loop().time(), -1)

    await _open_to_automatic_switching(accounts)
    accounts.h.headroom_reading("claude", accounts.b)
    folder.chmod(0)
    try:
        assert await accounts.run_out() == "no-candidate"
        waits = [next_look()]
        for _ in range(4):
            await accounts.look_again()
            waits.append(next_look())
        assert waits == [60, 60, 60, 600, 600]

        seen = len(reads)
        await service.set_policy("notify")
        await accounts.look_again()
        assert len(reads) == seen, "with automatic switching off nothing is read"
        await service.set_policy("auto")

        service._close_incident(accounts.incident, "notify-stopped", "stuck-expired", accounts.h.clock.now())
        assert await accounts.run_out() == "no-candidate"
        assert next_look() == 600, "the next run goes on where this one was"
    finally:
        folder.chmod(0o700)

    signing_in.append(("term", None))
    await accounts.look_again()
    assert next_look() == 60
    assert accounts.new_panes == ""

    signing_in.clear()
    accounts.h.headroom_reading("claude", accounts.b)
    await accounts.look_again()
    assert (accounts.active, accounts.new_panes) == ("B", "")


@pytest.mark.skipif(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                    reason="needs a folder the test itself cannot read")
async def test_a_completed_sign_in_brings_the_next_look_forward(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In a minute: not at once (its sign-in pane is still open then), and not
    after the ten minutes a login that cannot be read is waited for."""
    service, unreadable = accounts.h.service, accounts.vault.claude_login_unreadable
    folder = accounts.vault.account_dir_path(accounts.b)
    reads = []

    def read(slot: str) -> bool:
        reads.append(slot)
        return unreadable(slot)

    monkeypatch.setattr(accounts.vault, "claude_login_unreadable", read)
    monkeypatch.setattr(ws_handlers, "_send_profiles_changed", AsyncMock())

    def next_look() -> int:
        timer = service._timers[f"look:{accounts.incident.id}"]
        return round(timer.when() - asyncio.get_running_loop().time(), -1)

    await _open_to_automatic_switching(accounts)
    accounts.h.headroom_reading("claude", accounts.b)
    folder.chmod(0)
    try:
        assert await accounts.run_out() == "no-candidate"
        for _ in range(3):
            await accounts.look_again()
        assert next_look() == 600
        seen = len(reads)

        for reason in ("create", "rename", "delete", "set_default", "account_dir_expired"):
            await ws_handlers._broadcast_profiles_changed(reason)
        assert next_look() == 600, "no sign-in was completed"
    finally:
        folder.chmod(0o700)

    await ws_handlers._broadcast_profiles_changed("login-harvest")
    await asyncio.sleep(0.01)
    assert (next_look(), len(reads), accounts.active) == (60, seen, "A")

    await accounts.look_again()
    assert (accounts.active, accounts.new_panes) == ("B", "")


async def test_a_completed_sign_in_does_nothing_when_no_run_waits(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ranked = AsyncMock()
    monkeypatch.setattr(accounts.h.service, "candidates", ranked)
    monkeypatch.setattr(ws_handlers, "_send_profiles_changed", AsyncMock())
    await _open_to_automatic_switching(accounts)
    before = dict(accounts.h.service._timers)

    await ws_handlers._broadcast_profiles_changed("login-harvest")
    await asyncio.sleep(0.01)

    assert accounts.h.service._timers == before and not ranked.called
    assert not accounts.h.service.incidents


async def test_switching_by_hand_to_another_account_ends_the_wait(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    reads: list[str] = []

    def cannot_read(slot: str) -> bool:
        reads.append(slot)
        return True

    monkeypatch.setattr(accounts.vault, "claude_signed_in", lambda slot: slot == accounts.a)
    monkeypatch.setattr(accounts.vault, "claude_login_unreadable", cannot_read)
    await _open_to_automatic_switching(accounts)
    assert await accounts.run_out() == "no-candidate"
    assert reads

    accounts.store.set_default("claude", accounts.b)
    await accounts.h.service.on_manual_switch("claude", accounts.b)
    reads.clear()
    await accounts.look_again()

    assert not accounts.incident.open and reads == []
    assert f"look:{accounts.incident.id}" not in accounts.h.service._timers


async def _left_on_a_after_the_user_took_the_key(
    accounts: _Accounts, *, waits: bool = False, fixed: bool = False,
) -> None:
    """A ran out; the user pressed the switch button of the notice and took the
    key. Pane "p1" of A was not reopened. ``waits``: it was busy, and the
    window still has to reopen it as part of that switch. ``fixed``: the user
    fixed it to A."""
    h = accounts.h
    ak.update(accounts.key, {"autoSwitch": True})  # the policy is still "notify"
    h.exhausted_reading("claude", accounts.b)

    def pane_on_a() -> None:
        term = h.pane(h.session(), "t1", "claude", "p1", pin=accounts.a, auth_scope="claude",
                      credential_source="account-dir" if fixed else "vault")
        term.metadata.update(profile_id=accounts.a, requested_profile_id=accounts.a if fixed else "")

    if waits:
        pane_on_a()
    await accounts.run_out()
    tx = await h.service.begin_switch({
        "agent_key": "claude", "to_slot_id": accounts.key, "incident_id": accounts.incident.id,
        "expected_current_slot_id": accounts.a, "expected_epoch": accounts.incident.epoch,
        "idempotency_key": "button", "automatic": False,
    })
    if waits:
        await h.service.ack({"transaction_id": tx.id, "pane_id": "p1", "ready": True,
                             "idle": "turn-boundary", "resume": {"resumable": True, "session_id": "s1"}})
    assert tx.state == "committed" and accounts.active == "key"
    if not waits:
        pane_on_a()
    await h.service.set_policy("auto")


async def _switch_is_over(accounts: _Accounts) -> None:
    """The user's switch has settled; panes still on A start a run of their own."""
    h, before = accounts.h, set(accounts.h.service.incidents)
    settle = next(k for k in h.service._timers if k.startswith("settle:"))
    h.clock.advance(quota_failover.SETTLE_TIMEOUT_S)
    h.service._disarm_timer(settle)
    await h.service.tick(settle)
    for new in set(h.service.incidents) - before:
        accounts.incident = h.service.incidents[new]


@pytest.mark.usefixtures("key_used_past_0259")
async def test_a_pane_left_behind_follows_to_the_key_once_every_login_is_out(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    chats: list[tuple] = []
    monkeypatch.setattr(ak.failover_notice, "panes_moved", lambda _run, panes, *, paid: chats.append((panes, paid)))
    await _left_on_a_after_the_user_took_the_key(accounts)

    await _switch_is_over(accounts)

    assert chats == [(["p1"], True)]

    assert accounts.moved == [(accounts.key, ["p1"], True)], "and it is told as charged"
    assert accounts.active == "key"


async def test_a_pane_left_behind_goes_to_a_login_with_quota(accounts: _Accounts) -> None:
    """Alone, and the account the user chose stays the active one."""
    await _left_on_a_after_the_user_took_the_key(accounts)
    accounts.h.headroom_reading("claude", accounts.b)

    await _switch_is_over(accounts)

    assert accounts.moved == [(accounts.b, ["p1"], False)]
    assert accounts.active == "key"
    assert accounts.h.events_of(ak.TAKEOVER_EVENT)[0]["payload"]["follow"] is False


@pytest.mark.usefixtures("key_used_past_0259")
@pytest.mark.parametrize("quota", [True, False])
async def test_a_pane_left_behind_waits_while_a_login_is_not_known_to_be_out(
    accounts: _Accounts, quota: bool,
) -> None:
    await _left_on_a_after_the_user_took_the_key(accounts)
    del accounts.h.usage.account_snapshots["claude"][accounts.b]

    await _switch_is_over(accounts)
    assert (accounts.moved, accounts.incident.reason) == ([], "no-candidate")
    await asyncio.sleep(0.01)
    told = len(accounts.h.events_of("quota_failover.stuck"))
    await accounts.look_again()
    assert accounts.moved == []
    assert len(accounts.h.events_of("quota_failover.stuck")) == told, "said once, not at every look"

    if quota:
        accounts.h.headroom_reading("claude", accounts.b)
    else:
        accounts.h.exhausted_reading("claude", accounts.b)
    await accounts.look_again()

    assert accounts.moved == [(accounts.b, ["p1"], False) if quota else (accounts.key, ["p1"], True)]
    assert accounts.active == "key"


@pytest.mark.usefixtures("key_used_past_0259")
async def test_a_pane_left_behind_does_not_go_to_the_key_while_an_account_changes(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _left_on_a_after_the_user_took_the_key(accounts)
    changes, signs = iter(range(1000)), accounts.h.service.login_signs
    monkeypatch.setattr(accounts.h.service, "login_signs", lambda: next(changes))
    await _switch_is_over(accounts)
    assert (accounts.moved, accounts.incident.reason) == ([], "no-candidate")

    monkeypatch.setattr(accounts.h.service, "login_signs", signs)
    await accounts.look_again()
    assert accounts.moved == [(accounts.key, ["p1"], True)]


@pytest.mark.parametrize("quota", [True, False])
async def test_a_pane_fixed_to_the_spent_login_waits_and_moves_like_the_others(
    accounts: _Accounts, quota: bool,
) -> None:
    """Until 0.2.59 the window put it back on the active account: the key."""
    await _left_on_a_after_the_user_took_the_key(accounts, fixed=True)
    del accounts.h.usage.account_snapshots["claude"][accounts.b]
    await _switch_is_over(accounts)
    assert (accounts.moved, accounts.incident.reason) == ([], "no-candidate")

    if quota:
        accounts.h.headroom_reading("claude", accounts.b)
    else:
        accounts.h.exhausted_reading("claude", accounts.b)
    await accounts.look_again()

    assert accounts.moved == [(accounts.b, ["p1"], False) if quota else (accounts.key, ["p1"], True)]


@pytest.mark.parametrize("elsewhere", ["remote", "ssh_remote"])
async def test_a_fixed_pane_on_another_host_is_left_alone(accounts: _Accounts, elsewhere: str) -> None:
    await _left_on_a_after_the_user_took_the_key(accounts, fixed=True)
    accounts.h.owners["t1"].terminals.registry["t1"].metadata[elsewhere] = {"host": "h"}

    await _switch_is_over(accounts)

    assert accounts.moved == []


async def test_a_pane_left_behind_stays_when_its_own_account_has_quota_again(accounts: _Accounts) -> None:
    await _left_on_a_after_the_user_took_the_key(accounts)
    del accounts.h.usage.account_snapshots["claude"][accounts.b]
    await _switch_is_over(accounts)

    accounts.h.clock.advance(60)
    accounts.h.headroom_reading("claude", accounts.a)
    accounts.h.service.observe_usage("claude", accounts.a, accounts.h.usage.account_snapshots["claude"][accounts.a])

    assert not accounts.incident.open and accounts.moved == []


async def test_a_pane_the_users_own_switch_still_reopens_is_not_held_back(accounts: _Accounts) -> None:
    """It was busy when the user took the key: it goes there, whatever quota a
    login has, and no run of its own starts for it."""
    await _left_on_a_after_the_user_took_the_key(accounts, waits=True)
    accounts.h.headroom_reading("claude", accounts.b)
    commit = accounts.h.events_of("quota_failover.commit")[-1]["payload"]
    assert commit["toSlotId"] == accounts.key and [p["paneId"] for p in commit["panes"]] == ["p1"]

    runs = len(accounts.h.service.incidents)
    await _switch_is_over(accounts)

    assert len(accounts.h.service.incidents) == runs and accounts.moved == []


@pytest.mark.parametrize("old_limit", [False, True])
async def test_a_login_the_run_already_tried_is_tried_again_after_the_spacing(
    accounts: _Accounts, old_limit: bool,
) -> None:
    """Until then neither it nor the key is used, and there is no switching
    back and forth. ``old_limit``: it was out before its last reading."""
    await _open_to_automatic_switching(accounts)
    h = accounts.h
    if old_limit:
        h.exhausted_reading("claude", accounts.b)
        h.ledger.observe("claude", accounts.b, h.usage.account_snapshots["claude"][accounts.b], now=h.clock.now())
        assert any(c["exhausted_at"] for c in h.ledger.cycles("claude", accounts.b, now=h.clock.now()))
        h.clock.advance(60)
    h.headroom_reading("claude", accounts.b)
    signed_in = accounts.vault.claude_signed_in
    accounts.vault.claude_signed_in = lambda slot: False if slot == accounts.b else signed_in(slot)  # type: ignore[method-assign]
    accounts.vault.claude_login_unreadable = lambda slot: slot == accounts.b  # type: ignore[method-assign]
    assert await accounts.run_out() == "no-candidate"
    # An attempt this run made on B that did not go through.
    accounts.incident.tried.add(accounts.b)
    getattr(accounts.incident, "tried_at", {})[accounts.b] = h.clock.now()
    del accounts.vault.claude_signed_in, accounts.vault.claude_login_unreadable

    await accounts.look_again()
    assert (accounts.active, accounts.new_panes) == ("A", "")

    h.clock.advance(quota_failover.AUTO_MIN_GAP_S)
    await accounts.look_again()
    assert (accounts.active, accounts.new_panes) == ("B", "")


async def test_a_run_the_user_stopped_does_not_look_again(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    signing_in = [("term", None)]
    monkeypatch.setattr(ws_handlers, "_running_login_terminals",
                        lambda agent_key, slot: signing_in if slot == accounts.b else [])
    await _open_to_automatic_switching(accounts)
    await accounts.run_out()

    await accounts.h.service.on_manual_switch("claude", accounts.a)
    signing_in.clear()
    accounts.h.exhausted_reading("claude", accounts.b)
    await accounts.look_again()

    assert (accounts.active, accounts.new_panes) == ("A", "")


async def test_a_key_not_opened_to_automatic_switching_is_never_used(accounts: _Accounts) -> None:
    await accounts.h.service.set_policy("auto")
    accounts.h.exhausted_reading("claude", accounts.b)

    reason = await accounts.run_out()

    assert (accounts.active, accounts.new_panes, reason) == ("A", "", "no-candidate")


async def test_only_the_automatic_policy_uses_the_key(accounts: _Accounts) -> None:
    ak.update(accounts.key, {"autoSwitch": True})  # the policy stays "notify", as shipped
    accounts.h.exhausted_reading("claude", accounts.b)

    await accounts.run_out()

    assert (accounts.active, accounts.new_panes) == ("A", "")


async def test_a_codex_key_becomes_the_active_account(accounts: _Accounts) -> None:
    """A codex key is swapped in like a login: this is how it is meant to work."""
    login = json.dumps({"auth_mode": "chatgpt", "tokens": {"access_token": "at-" + "fake"}})
    accounts.vault.write_live("codex", LiveCredentials(secret=login))
    key = str(ak.create("codex", "key", FAKE_CODEX_KEY)["id"])
    ak.update(key, {"autoSwitch": True})
    await accounts.h.service.set_policy("auto")
    accounts.h.exhausted_reading("codex", DEFAULT_SLOT_ID)

    incident, _ = await accounts.h.service.report(
        accounts.h.report_payload("codex", "", workspace_path=""), _slot_id=DEFAULT_SLOT_ID)

    assert accounts.store.list()["defaults"]["codex"] == key, incident.reason
    assert json.loads(accounts.vault.read_live("codex").secret)["OPENAI_API_KEY"] == FAKE_CODEX_KEY
    assert accounts.vault.read_slot("codex", DEFAULT_SLOT_ID).secret == login


class _Codex:
    """The default codex login, which ran out, a login B and a key the user
    opened to automatic switching."""

    def __init__(self, accounts: _Accounts) -> None:
        self.accounts, self.h, vault = accounts, accounts.h, accounts.vault
        vault.write_live("codex", LiveCredentials(secret=self._login("a")))
        self.b = str(accounts.store.create(agent_key="codex", name="B")["id"])
        vault.write_slot("codex", self.b, LiveCredentials(secret=self._login("b")))
        self.key = str(ak.create("codex", "key", FAKE_CODEX_KEY)["id"])
        ak.update(self.key, {"autoSwitch": True})
        self.h.exhausted_reading("codex", DEFAULT_SLOT_ID)

    @staticmethod
    def _login(name: str) -> str:
        return json.dumps({"auth_mode": "chatgpt", "tokens": {"access_token": f"at-{name}-" + "fake"}})

    async def run_out(self) -> str:
        await self.h.service.set_policy("auto")
        self.accounts.incident, _ = await self.h.service.report(
            self.h.report_payload("codex", "", workspace_path=""), _slot_id=DEFAULT_SLOT_ID)
        return str(self.accounts.incident.reason)

    @property
    def active(self) -> str:
        now = self.accounts.store.list()["defaults"].get("codex") or DEFAULT_SLOT_ID
        return {DEFAULT_SLOT_ID: "A", self.b: "B", self.key: "key"}[now]


@pytest.mark.parametrize("quota", [True, False])
async def test_a_codex_key_waits_for_a_login_being_signed_in(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, quota: bool,
) -> None:
    codex = _Codex(accounts)
    signing_in = [("term", None)]
    monkeypatch.setattr(ws_handlers, "_running_login_terminals",
                        lambda agent_key, slot: signing_in if slot == codex.b else [])

    assert await codex.run_out() == "no-candidate"
    await asyncio.sleep(0.01)
    told = len(accounts.h.events_of("quota_failover.stuck"))
    await accounts.look_again()
    await asyncio.sleep(0.01)
    assert codex.active == "A"
    assert len(accounts.h.events_of("quota_failover.stuck")) == told, "said once, not at every look"
    assert not [k for k in accounts.h.service._timers if k.startswith("look:")], "and it looks only once"

    signing_in.clear()
    accounts.h.service.look_soon("codex")  # as a completed sign-in does
    (codex.h.headroom_reading if quota else codex.h.exhausted_reading)("codex", codex.b)
    await accounts.look_again()
    assert codex.active == ("B" if quota else "key")


async def test_a_codex_key_waits_for_a_login_the_run_already_tried(accounts: _Accounts) -> None:
    """That login may have quota: it gets a second try after the spacing."""
    codex = _Codex(accounts)
    codex.h.exhausted_reading("codex", codex.b)
    report = codex.h.service._try_automatic

    async def tried_b_before(incident) -> None:
        incident.tried.add(codex.b)
        del codex.h.usage.account_snapshots["codex"][codex.b]
        await report(incident)

    codex.h.service._try_automatic = tried_b_before  # type: ignore[method-assign]
    assert await codex.run_out() == "no-candidate"
    codex.h.service._try_automatic = report  # type: ignore[method-assign]
    assert codex.active == "A"

    codex.h.clock.advance(quota_failover.AUTO_MIN_GAP_S)
    await accounts.look_again()
    assert codex.active == "B"


async def test_a_codex_key_is_not_used_when_a_login_comes_back_before_the_switch(accounts: _Accounts) -> None:
    """The switch can wait for busy panes long after it was proposed. The key
    is not used on the run's own next look, only once the user signed in
    somewhere and every login is out."""
    codex = _Codex(accounts)
    codex.h.exhausted_reading("codex", codex.b)
    commit = codex.h.service._commit

    async def b_is_back(tx, incident) -> None:
        codex.h.headroom_reading("codex", codex.b)
        await commit(tx, incident)

    codex.h.service._commit = b_is_back  # type: ignore[method-assign]
    assert await codex.run_out() == "no-candidate"
    codex.h.service._commit = commit  # type: ignore[method-assign]
    assert codex.active == "A"

    codex.h.exhausted_reading("codex", codex.b)
    await accounts.look_again()
    assert codex.active == "A"

    codex.h.service.look_soon("codex")
    await accounts.look_again()
    assert codex.active == "key"


async def test_a_codex_key_waits_once_the_active_login_may_have_quota_again(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    codex = _Codex(accounts)
    signing_in = [("term", None)]
    monkeypatch.setattr(ws_handlers, "_running_login_terminals",
                        lambda agent_key, slot: signing_in if slot == codex.b else [])
    assert await codex.run_out() == "no-candidate"
    codex.h.clock.advance(3600)
    signing_in.clear()
    codex.h.exhausted_reading("codex", codex.b)
    codex.h.service.look_soon("codex")
    await accounts.look_again()
    assert codex.active == "A"

    codex.h.exhausted_reading("codex", DEFAULT_SLOT_ID)
    codex.h.service.look_soon("codex")
    await accounts.look_again()
    assert codex.active == "key"


async def test_the_button_of_a_notice_still_switches_to_a_codex_key(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The user chose it: nothing is waited for."""
    codex = _Codex(accounts)
    monkeypatch.setattr(ws_handlers, "_running_login_terminals",
                        lambda agent_key, slot: [("term", None)] if slot == codex.b else [])
    await codex.run_out()
    service = codex.h.service

    await service.begin_switch({
        "agent_key": "codex", "to_slot_id": codex.key, "incident_id": accounts.incident.id,
        "expected_current_slot_id": DEFAULT_SLOT_ID, "expected_epoch": service.epoch("codex"),
        "idempotency_key": "button",
    })
    assert codex.active == "key"


# ── Panes that start together ────────────────────────────────────────────────


async def _key_stands_in_for_new_panes(accounts: _Accounts, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every login is out and automatic switching chose the key for new panes.
    Returns the rankings made from here on."""
    await _open_to_automatic_switching(accounts)
    accounts.h.exhausted_reading("claude", accounts.b)
    accounts.store.set_pane_default("claude", accounts.key, automatic=True)
    ranked, candidates = [], accounts.h.service.candidates

    async def counted(agent_key: str) -> list[dict]:
        ranked.append(agent_key)
        return await candidates(agent_key)

    monkeypatch.setattr(accounts.h.service, "candidates", counted)
    return ranked


async def _start(accounts: _Accounts, panes: int = 1) -> set[str]:
    """The accounts ``panes`` panes opened at the same moment run on."""
    service = accounts.h.service
    return set(await asyncio.gather(*(ak.slot_in_place_of_login(service) for _ in range(panes))))


async def test_thirty_panes_that_start_together_rank_the_accounts_once(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ranked = await _key_stands_in_for_new_panes(accounts, monkeypatch)

    assert await _start(accounts, 30) == {accounts.key}
    assert len(ranked) == 1

    accounts.h.clock.advance(quota_failover.START_RANKING_S - 1)
    assert await _start(accounts) == {accounts.key}
    assert len(ranked) == 1

    accounts.h.clock.advance(1)
    assert await _start(accounts) == {accounts.key}
    assert len(ranked) == 2


@pytest.mark.parametrize("while_ranking", [False, True])
@pytest.mark.parametrize("event", ["switch", "sign-in", "reading"])
async def test_a_pane_that_starts_after_a_change_does_not_get_the_older_answer(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, event: str, while_ranking: bool,
) -> None:
    """A login just got quota: the key is not used on what was true before."""
    ranked, service = await _key_stands_in_for_new_panes(accounts, monkeypatch), accounts.h.service
    monkeypatch.setattr(ws_handlers, "_send_profiles_changed", AsyncMock())

    async def change() -> None:
        accounts.h.headroom_reading("claude", accounts.b)
        if event == "switch":
            await service.on_manual_switch("claude", accounts.a)
        elif event == "sign-in":
            await ws_handlers._broadcast_profiles_changed("login-harvest")
        else:
            service.observe_usage("claude", accounts.b, accounts.h.usage.account_snapshots["claude"][accounts.b])

    if while_ranking:
        candidates = service.candidates

        async def changed_meanwhile(agent_key: str) -> list[dict]:
            rows = await candidates(agent_key)
            if len(ranked) == 1:
                await change()
            return rows

        monkeypatch.setattr(service, "candidates", changed_meanwhile)
    else:
        assert await _start(accounts) == {accounts.key}
        await change()

    assert await _start(accounts, 3) == {accounts.b}
    assert len(ranked) == 2


async def test_a_ranking_that_failed_is_not_kept_and_leads_to_no_key(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ranked = await _key_stands_in_for_new_panes(accounts, monkeypatch)
    candidates = accounts.h.service.candidates

    async def fails_once(agent_key: str) -> list[dict]:
        rows = await candidates(agent_key)
        if len(ranked) == 1:
            raise RuntimeError("no accounts")
        return rows

    monkeypatch.setattr(accounts.h.service, "candidates", fails_once)
    assert await _start(accounts, 30) == {""}
    assert len(ranked) == 1

    assert await _start(accounts) == {accounts.key}


async def test_a_ranking_that_was_cancelled_does_not_stop_the_next_pane(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ranked, service = await _key_stands_in_for_new_panes(accounts, monkeypatch), accounts.h.service
    first = asyncio.create_task(ak.slot_in_place_of_login(service))
    while service._start_ranking is None:
        await asyncio.sleep(0)
    service._start_ranking.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first

    before = len(ranked)
    assert await _start(accounts) == {accounts.key}
    assert len(ranked) == before + 1


@pytest.mark.skipif(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                    reason="needs a folder the test itself cannot read")
async def test_a_login_that_cannot_be_read_leads_to_no_key_for_any_of_them(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ranked = await _key_stands_in_for_new_panes(accounts, monkeypatch)
    del accounts.h.usage.account_snapshots["claude"][accounts.b]
    folder = accounts.vault.account_dir_path(accounts.b)
    folder.chmod(0)
    try:
        assert await _start(accounts, 30) == {""}
    finally:
        folder.chmod(0o700)
    assert len(ranked) == 1


async def test_a_switch_never_goes_by_the_ranking_of_panes_that_start(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _key_stands_in_for_new_panes(accounts, monkeypatch)
    accounts.h.headroom_reading("claude", accounts.b)
    assert await _start(accounts) == {accounts.b}

    accounts.h.exhausted_reading("claude", accounts.b)  # nothing told the service
    assert await _start(accounts) == {accounts.b}, "still the shared one: a login costs nothing"
    await accounts.run_out()

    assert (accounts.active, accounts.new_panes) == ("A", "key")


@pytest.mark.parametrize("back", ["quota", "sign-in", "sign-in-with-quota", "signing-in"])
async def test_a_login_that_came_back_without_any_event_is_used_before_the_key(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, back: str,
) -> None:
    """Within the seconds panes share a ranking. The key costs money, so it is
    never used on what was true a moment ago."""
    await _key_stands_in_for_new_panes(accounts, monkeypatch)
    login = accounts.vault.account_dir_path(accounts.b) / ".credentials.json"
    kept = login.read_text()
    signing_in: list = []
    monkeypatch.setattr(ws_handlers, "_running_login_terminals",
                        lambda agent_key, slot: signing_in if slot == accounts.b else [])
    if back == "quota":
        accounts.h.exhausted_reading("claude", accounts.b, resets_in=5)
    elif back != "signing-in":
        login.unlink()
        if back == "sign-in-with-quota":
            accounts.h.headroom_reading("claude", accounts.b)
        else:
            del accounts.h.usage.account_snapshots["claude"][accounts.b]
    # A signed-out account may have quota, so it holds the key back already.
    assert await _start(accounts) == ({""} if back.startswith("sign-in") else {accounts.key})

    accounts.h.clock.advance(6)
    if back.startswith("sign-in"):
        login.write_text(kept)
    elif back == "signing-in":
        signing_in.append(("term", None))

    # "": on the subscription login, as while it is not known to be out.
    assert await _start(accounts, 30) == ({accounts.b} if back == "sign-in-with-quota" else {""})


async def test_accounts_that_keep_changing_do_not_lead_to_the_key(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ranked = await _key_stands_in_for_new_panes(accounts, monkeypatch)
    changes = iter(range(1000))
    monkeypatch.setattr(accounts.h.service, "login_signs", lambda: (next(changes), []))

    assert await _start(accounts) == {""}
    assert len(ranked) == 2


def test_looking_once_more_before_the_key_reads_no_login(
    accounts: _Accounts, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only when each was last written: a locked keychain is not asked again."""
    asked: list[list[str]] = []

    def security(args: list[str], input_text: str | None = None) -> tuple[int, str]:
        asked.append(args)
        return 0, '    "mdat"<timedate>=0x00  "20261225000000Z"'

    monkeypatch.setattr(app, "credential_vault", CredentialVault(
        root=tmp_path / "root", real_home=tmp_path / "home", security_runner=security, platform="darwin"))

    accounts.h.service.login_signs()

    assert len(asked) == 4, "Default, A, B and the key"
    assert all(args[:2] == ["find-generic-password", "-s"] and len(args) == 3 for args in asked)


def _open_on_a(accounts: _Accounts, pane_id: str) -> SimpleNamespace:
    """A pane that follows the active account runs on A."""
    term = accounts.h.pane(accounts.h.session(), f"t-{pane_id}", "claude", pane_id, pin=accounts.a,
                           auth_scope="claude", credential_source="vault")
    term.metadata.update(profile_id=accounts.a, requested_profile_id="")
    return term


async def _starts_on_a_after_the_key_took_over(accounts: _Accounts, monkeypatch: pytest.MonkeyPatch) -> list:
    """The key took the panes over. Then the user signs B in again, so B is not
    known to be out, and a new pane, "p2", starts on A, which is spent, and
    says so. Returns the sign-in panes; empty it to end the sign-in."""
    signing_in: list = []
    monkeypatch.setattr(ws_handlers, "_running_login_terminals",
                        lambda agent_key, slot: signing_in if slot == accounts.b else [])
    await _open_to_automatic_switching(accounts)
    accounts.h.exhausted_reading("claude", accounts.b)
    first = _open_on_a(accounts, "p1")
    assert await accounts.run_out() == "api-key-takeover"
    assert accounts.moved == [(accounts.key, ["p1"], True)]
    first.closed = True  # the window reopened it on the key

    del accounts.h.usage.account_snapshots["claude"][accounts.b]
    signing_in.append(("term", None))
    accounts.h.clock.advance(quota_failover.AUTO_MIN_GAP_S)
    assert await _start(accounts) == {""}
    _open_on_a(accounts, "p2")
    incident, created = await accounts.h.service.report(accounts.h.report_payload("claude", "p2"))
    assert incident is accounts.incident and not created
    return signing_in


@pytest.mark.usefixtures("key_used_past_0259")
async def test_a_pane_that_started_on_the_spent_login_goes_to_the_key_once_all_are_out(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    signing_in = await _starts_on_a_after_the_key_took_over(accounts, monkeypatch)
    await accounts.look_again()
    assert len(accounts.moved) == 1, "B is not known to be out"

    signing_in.clear()
    accounts.h.exhausted_reading("claude", accounts.b)
    await accounts.look_again()

    assert accounts.moved[1:] == [(accounts.key, ["p2"], True)]
    assert (accounts.active, accounts.incident.reason) == ("A", "api-key-takeover")


async def test_a_pane_that_started_on_the_spent_login_goes_to_a_login_that_has_quota(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    (await _starts_on_a_after_the_key_took_over(accounts, monkeypatch)).clear()
    accounts.h.headroom_reading("claude", accounts.b)

    await accounts.look_again()

    tx = accounts.h.service.transactions[accounts.incident.transaction_ids[-1]]
    assert (tx.to_slot_id, list(tx.panes)) == (accounts.b, ["p2"])
    assert len(accounts.moved) == 1, "nothing more went to the key"


async def test_a_pane_that_started_on_the_spent_login_waits_a_minute_between_looks(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """While B is not known to be out: no key, and one ranking at each look."""
    await _starts_on_a_after_the_key_took_over(accounts, monkeypatch)
    ranked, candidates = [], accounts.h.service.candidates

    async def counted(agent_key: str) -> list[dict]:
        ranked.append(agent_key)
        return await candidates(agent_key)

    monkeypatch.setattr(accounts.h.service, "candidates", counted)
    for _ in range(5):
        await accounts.look_again()

    assert len(accounts.moved) == 1 and len(ranked) == 5
    assert f"look:{accounts.incident.id}" in accounts.h.service._timers


async def test_a_pane_that_waits_on_the_spent_login_is_told_about_once(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _starts_on_a_after_the_key_took_over(accounts, monkeypatch)
    await accounts.look_again()
    assert accounts.h.events_of("quota_failover.stuck") == []

    accounts.incident.resets_at = None  # so that it lasts past the second reminder
    stuck = f"stuck:{accounts.incident.id}"
    for wait in (quota_failover.STUCK_REMIND_S, quota_failover.STUCK_REMIND_EVERY_S, quota_failover.STUCK_EXPIRE_S):
        assert stuck in accounts.h.service._timers
        accounts.h.clock.advance(wait)
        accounts.h.service._disarm_timer(stuck)
        await accounts.h.service.tick(stuck)
        await asyncio.sleep(0.01)

    [told] = [e["payload"] for e in accounts.h.events_of("quota_failover.stuck")]
    assert (told["reason"], told["paneIds"], told["final"]) == ("no-candidate", ["p2"], False)
    assert told["stoppedForSec"] == quota_failover.STUCK_REMIND_S


@pytest.mark.usefixtures("key_used_past_0259")
async def test_a_pane_that_stayed_at_the_takeover_is_asked_again(accounts: _Accounts) -> None:
    """Its window kept it: it was at work, or its conversation was not saved
    yet. It is asked again within the switch spacing, and alone."""
    await _open_to_automatic_switching(accounts)
    accounts.h.exhausted_reading("claude", accounts.b)
    moved, stays = _open_on_a(accounts, "p1"), _open_on_a(accounts, "p2")
    await accounts.run_out()
    assert accounts.moved == [(accounts.key, ["p1", "p2"], True)]
    moved.closed = True

    await accounts.look_again()
    assert len(accounts.moved) == 1, "not before the switch spacing has passed"
    accounts.h.clock.advance(quota_failover.AUTO_MIN_GAP_S)
    await accounts.look_again()
    assert accounts.moved[1:] == [(accounts.key, ["p2"], True)]
    assert [e["payload"]["again"] for e in accounts.h.events_of(ak.TAKEOVER_EVENT)] == [False, True]

    stays.closed = True
    accounts.h.clock.advance(quota_failover.AUTO_MIN_GAP_S)
    await accounts.look_again()
    assert len(accounts.moved) == 2 and accounts.incident.reason == "api-key-takeover"


@pytest.mark.parametrize("quota", [True, False])
async def test_a_switch_the_user_cancelled_after_a_takeover_is_not_made_up_for(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, quota: bool,
) -> None:
    """B's reading offers the switch while the next look is still to come. After
    the "no", that look neither offers it again nor, with B out too, moves the
    pane to the key."""
    h = accounts.h
    signing_in = await _starts_on_a_after_the_key_took_over(accounts, monkeypatch)
    await accounts.look_again()
    signing_in.clear()
    h.headroom_reading("claude", accounts.b)
    h.service.observe_usage("claude", accounts.b, h.usage.account_snapshots["claude"][accounts.b])
    for _ in range(20):  # the ranking hops to a thread
        await asyncio.sleep(0.01)
    [tx_id] = accounts.incident.transaction_ids
    assert h.service.transactions[tx_id].to_slot_id == accounts.b

    await h.service.cancel(tx_id)
    h.clock.advance(quota_failover.AUTO_MIN_GAP_S)  # B may be tried again
    (h.headroom_reading if quota else h.exhausted_reading)("claude", accounts.b)
    await accounts.look_again()

    assert accounts.incident.transaction_ids == [tx_id]
    assert accounts.incident.reason == "user-cancelled"
    assert len(accounts.moved) == 1, "nothing more went to the key"


async def test_after_a_takeover_that_left_no_pane_no_login_is_read(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _open_to_automatic_switching(accounts)
    accounts.h.exhausted_reading("claude", accounts.b)
    await accounts.run_out()
    read: list[str] = []
    monkeypatch.setattr(accounts.h.service, "_login_state", lambda agent_key, slot: read.append(slot) or "ok")
    accounts.h.clock.advance(quota_failover.AUTO_MIN_GAP_S)

    for _ in range(3):
        await accounts.look_again()

    assert read == [] and len(accounts.moved) == 1


async def test_the_key_does_not_take_over_while_an_account_changes(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _open_to_automatic_switching(accounts)
    accounts.h.exhausted_reading("claude", accounts.b)
    changes = iter(range(1000))
    monkeypatch.setattr(accounts.h.service, "login_signs", lambda: next(changes))

    assert await accounts.run_out() == "no-candidate"
    assert (accounts.moved, accounts.new_panes) == ([], "")
    assert f"look:{accounts.incident.id}" in accounts.h.service._timers


async def _user_leaves_the_key(accounts: _Accounts, how: str) -> None:
    if how == "new panes follow A again":
        accounts.store.set_pane_default("claude", None)
    elif how == "new panes start on B":
        accounts.store.set_pane_default("claude", accounts.b)
    else:  # switched to A, which is spent too
        accounts.store.set_default("claude", accounts.a)
        await accounts.h.service.on_manual_switch("claude", accounts.a)


LEAVING = ["new panes follow A again", "new panes start on B", "switched to A"]


@pytest.mark.usefixtures("key_used_past_0259")
@pytest.mark.parametrize("how", LEAVING[:2])
async def test_a_user_who_left_the_key_is_not_put_back_on_it_by_the_next_look(
    accounts: _Accounts, how: str,
) -> None:
    await _open_to_automatic_switching(accounts)
    accounts.h.exhausted_reading("claude", accounts.b)
    _open_on_a(accounts, "p1")
    assert await accounts.run_out() == "api-key-takeover"
    await _user_leaves_the_key(accounts, how)
    chosen = accounts.store.get_pane_default("claude")

    accounts.h.clock.advance(quota_failover.AUTO_MIN_GAP_S)
    accounts.h.exhausted_reading("claude", accounts.a)
    accounts.h.exhausted_reading("claude", accounts.b)
    await accounts.look_again()

    assert len(accounts.moved) == 1
    assert accounts.store.get_pane_default("claude") == chosen
    assert accounts.incident.reason == "no-candidate"


@pytest.mark.parametrize("restarted", [False, True])
@pytest.mark.parametrize("how", LEAVING)
async def test_a_user_who_left_the_key_is_not_put_back_on_it_by_a_later_run(
    accounts: _Accounts, how: str, restarted: bool,
) -> None:
    """The first run ended, by itself after six hours or with a restart, and
    every login is still out."""
    await _open_to_automatic_switching(accounts)
    accounts.h.exhausted_reading("claude", accounts.b)
    _open_on_a(accounts, "p1")
    assert await accounts.run_out() == "api-key-takeover"
    await _user_leaves_the_key(accounts, how)
    chosen = accounts.store.get_pane_default("claude")
    service = accounts.h.service
    if accounts.incident.open:
        service._close_incident(accounts.incident, "notify-stopped", "stuck-expired", service._now())
    if restarted:
        service.store = quota_failover.QuotaFailoverStore(service.store._db)

    accounts.h.clock.advance(quota_failover.STUCK_EXPIRE_S)
    accounts.h.exhausted_reading("claude", accounts.a)
    accounts.h.exhausted_reading("claude", accounts.b)
    assert await accounts.run_out() == "no-candidate"

    assert len(accounts.moved) == 1
    assert accounts.store.get_pane_default("claude") == chosen


@pytest.mark.parametrize("restarted", [False, True])
@pytest.mark.parametrize("to", ["A", "B"])
async def test_after_the_user_switched_accounts_no_pane_opens_on_the_key(
    accounts: _Accounts, to: str, restarted: bool,
) -> None:
    """Settings, a chat and an agent only switch the account; the usage badge
    also clears the account for new panes. Every login is still out."""
    await _open_to_automatic_switching(accounts)
    accounts.h.exhausted_reading("claude", accounts.b)
    assert await accounts.run_out() == "api-key-takeover"
    assert await _start(accounts) == {accounts.key}
    service = accounts.h.service
    if restarted:
        service.store = quota_failover.QuotaFailoverStore(service.store._db)

    slot = {"A": accounts.a, "B": accounts.b}[to]
    accounts.store.set_default("claude", slot)
    await service.on_manual_switch("claude", slot)

    # A pane that follows the login and is reopened, and a new one.
    assert await _start(accounts) == {""}
    assert ws_handlers._claude_spawn_slot("") == (slot, False)


async def test_after_the_switch_button_of_a_notice_no_pane_opens_on_the_key(accounts: _Accounts) -> None:
    """B has quota again and the user takes it with the button. B runs out
    before any reading of it as the active account."""
    h = accounts.h
    await _open_to_automatic_switching(accounts)
    h.exhausted_reading("claude", accounts.b)
    assert await accounts.run_out() == "api-key-takeover"
    h.headroom_reading("claude", accounts.b)
    tx = await h.service.begin_switch({
        "agent_key": "claude", "to_slot_id": accounts.b, "incident_id": accounts.incident.id,
        "expected_current_slot_id": accounts.a, "expected_epoch": accounts.incident.epoch,
        "idempotency_key": "button", "automatic": False,
    })
    assert tx.state == "committed" and accounts.active == "B"

    h.exhausted_reading("claude", accounts.b)

    assert await _start(accounts) == {""} and accounts.new_panes == ""


async def test_switching_accounts_keeps_the_key_the_user_chose_for_new_panes(accounts: _Accounts) -> None:
    await _open_to_automatic_switching(accounts)
    accounts.h.exhausted_reading("claude", accounts.b)
    accounts.store.set_pane_default("claude", accounts.key)
    assert await accounts.run_out() == "api-key-takeover"

    accounts.store.set_default("claude", accounts.b)
    await accounts.h.service.on_manual_switch("claude", accounts.b)

    assert accounts.new_panes == "key"


async def test_the_key_is_used_again_the_next_time_every_login_runs_out(accounts: _Accounts) -> None:
    await _open_to_automatic_switching(accounts)
    accounts.h.exhausted_reading("claude", accounts.b)
    _open_on_a(accounts, "p1")
    assert await accounts.run_out() == "api-key-takeover"
    accounts.store.set_pane_default("claude", None)

    accounts.h.clock.advance(quota_failover.AUTO_MIN_GAP_S)
    accounts.h.headroom_reading("claude", accounts.a)
    accounts.h.service.observe_usage("claude", accounts.a, accounts.h.usage.account_snapshots["claude"][accounts.a])
    assert not accounts.incident.open

    accounts.h.clock.advance(quota_failover.AUTO_MIN_GAP_S)
    accounts.h.exhausted_reading("claude", accounts.a)
    accounts.h.exhausted_reading("claude", accounts.b)
    assert await accounts.run_out() == "api-key-takeover"
    assert len(accounts.moved) == 2


@pytest.mark.usefixtures("key_used_past_0259")
async def test_a_user_who_chose_the_same_key_again_keeps_being_helped(accounts: _Accounts) -> None:
    await _open_to_automatic_switching(accounts)
    accounts.h.exhausted_reading("claude", accounts.b)
    _open_on_a(accounts, "p1")
    assert await accounts.run_out() == "api-key-takeover"
    accounts.store.set_pane_default("claude", None)
    accounts.store.set_pane_default("claude", accounts.key)

    accounts.h.clock.advance(quota_failover.AUTO_MIN_GAP_S)
    accounts.h.exhausted_reading("claude", accounts.a)
    accounts.h.exhausted_reading("claude", accounts.b)
    await accounts.look_again()

    assert len(accounts.moved) == 2
    assert not accounts.store.pane_default_is_automatic("claude"), "it stays the user's choice"
