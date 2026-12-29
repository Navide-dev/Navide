"""An API key that charges is used only when every subscription account surely
ran out. What counts as surely, for claude and for
codex, whose key is switched to like a login; and what stops a run instead.

The real failover service, accounts file and vault in a temporary home, with
made-up logins and made-up keys. No CLI runs."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest

from agent_team_backend import api_key_accounts as ak
from agent_team_backend import app, quota_failover, ws_handlers
from agent_team_backend.credential_vault import DEFAULT_SLOT_ID, CredentialVault, LiveCredentials
from agent_team_backend.db import Database
from agent_team_backend.pane_account_history import UNKNOWN_PROFILE_ID, PaneAccountHistory
from agent_team_backend.tokens_store import TokensStore
from tests.test_automatic_switch_and_api_keys import (  # noqa: F401
    FAKE_CODEX_KEY,
    _Accounts,
    _Codex,
    _open_on_a,
    _open_to_automatic_switching,
    accounts,
)

SESSION = "You've hit your session limit · resets 3pm (Asia/Taipei)"
ONE_MODEL = "You've hit your weekly (Fable only) limit · resets 3pm (Asia/Taipei)"


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(quota_failover, "SLOT_REREAD_S", 0.0)


def _told(accounts: _Accounts) -> list[dict]:  # noqa: F811
    return [e["payload"] for e in accounts.h.events_of("quota_failover.stuck")]


def _logged(accounts: _Accounts, pane: str, text: str, ago: float = 0.0) -> None:  # noqa: F811
    """The pane's own log ended a turn with this API error."""
    app._record_pane_activity(pane, "turn_complete", text, detail="api_error", source="log",
                              event_wall=accounts.h.clock.now() - ago)


async def _says(accounts: _Accounts, slot: str, pane: str, text: str = SESSION, **over) -> object:  # noqa: F811
    """The pane shows the message, on that account."""
    incident, _ = await accounts.h.service.report(accounts.h.report_payload(
        "claude", pane, source="cli-text", text=text, idempotency_key=f"{pane}:{text}", **over), _slot_id=slot)
    return incident


# ── What the CLI says itself ─────────────────────────────────────────────────


async def _a_ran_out_unread(accounts: _Accounts, **over) -> object:  # noqa: F811
    """A ran out as its pane shows it; no reading of A says so yet."""
    await _open_to_automatic_switching(accounts)
    accounts.h.exhausted_reading("claude", accounts.b)
    del accounts.h.usage.account_snapshots["claude"][accounts.a]
    _open_on_a(accounts, "p1")
    accounts.incident = await _says(accounts, accounts.a, "p1", **over)
    return accounts.incident


@pytest.mark.parametrize("logged,uses_key", [
    ("the same error", True),
    ("nothing", False),
    ("an old error", False),
    ("one model's limit", False),
    ("another error", False),
])
async def test_the_message_on_screen_counts_only_with_the_panes_own_log(
    accounts: _Accounts, logged: str, uses_key: bool,  # noqa: F811
) -> None:
    """A pane can quote the sentence, or print it again when it is resumed."""
    if logged == "the same error":
        _logged(accounts, "p1", SESSION)
    elif logged == "an old error":
        _logged(accounts, "p1", SESSION, ago=quota_failover.STRUCTURED_MATCH_WINDOW_S + 1)
    elif logged == "one model's limit":
        _logged(accounts, "p1", ONE_MODEL)
    elif logged == "another error":
        _logged(accounts, "p1", "API Error: 529 overloaded")

    incident = await _a_ran_out_unread(accounts)

    assert incident.trusted
    assert (accounts.active, accounts.new_panes) == ("A", "key" if uses_key else "")


async def test_a_log_read_after_the_screen_still_counts(accounts: _Accounts) -> None:  # noqa: F811
    await _a_ran_out_unread(accounts)
    assert accounts.new_panes == ""

    _logged(accounts, "p1", SESSION)
    await accounts.look_again()

    assert accounts.new_panes == "key"


async def test_the_hook_that_follows_does_not_hide_the_error(accounts: _Accounts) -> None:  # noqa: F811
    _logged(accounts, "p1", SESSION)
    app._record_pane_activity("p1", "turn_complete", "", source="hook")

    await _a_ran_out_unread(accounts)

    assert accounts.new_panes == "key"


async def test_a_turn_that_ended_well_since_takes_the_error_back(accounts: _Accounts) -> None:  # noqa: F811
    _logged(accounts, "p1", SESSION)
    app._record_pane_activity("p1", "turn_complete", "done", detail="end_turn", source="log",
                              event_wall=accounts.h.clock.now())

    await _a_ran_out_unread(accounts)

    assert accounts.new_panes == ""


async def test_an_unproven_message_still_moves_to_a_login_with_quota(accounts: _Accounts) -> None:  # noqa: F811
    await _open_to_automatic_switching(accounts)
    accounts.h.headroom_reading("claude", accounts.b)
    del accounts.h.usage.account_snapshots["claude"][accounts.a]

    await _says(accounts, accounts.a, "p1")

    assert (accounts.active, accounts.new_panes) == ("B", "")


async def test_one_models_limit_never_leads_to_the_key(accounts: _Accounts) -> None:  # noqa: F811
    _logged(accounts, "p1", ONE_MODEL)

    await _a_ran_out_unread(accounts, text=ONE_MODEL, window_kind="weekly-model")

    assert (accounts.active, accounts.new_panes) == ("A", "")


@pytest.mark.parametrize("reset", ["known", "unknown"])
async def test_an_account_that_said_so_itself_is_out_only_until_a_known_reset(
    accounts: _Accounts, reset: str,  # noqa: F811
) -> None:
    """No reading of B. With no reset known B may be back."""
    service = accounts.h.service
    _logged(accounts, "p2", SESSION)
    await _says(accounts, accounts.b, "p2", window_kind=None, **({} if reset == "known" else {"resets_at": None}))

    assert service.known_spent("claude", accounts.b) is (reset == "known")
    accounts.h.clock.advance(3601)
    assert not service.known_spent("claude", accounts.b)


# ── Codex: where 0.2.59 stopped, no key ──────────────────────────────────────


async def test_codex_with_one_login_and_a_key_goes_to_the_key(accounts: _Accounts) -> None:  # noqa: F811
    codex = _Codex(accounts)
    codex.h.exhausted_reading("codex", codex.b)

    await codex.run_out()

    assert codex.active == "key"


async def test_codex_stops_for_a_signed_out_account_and_names_it(accounts: _Accounts) -> None:  # noqa: F811
    codex = _Codex(accounts)
    accounts.vault.write_slot("codex", codex.b, LiveCredentials(secret=None))

    assert await codex.run_out() == "no-candidate"
    await asyncio.sleep(0.01)

    assert codex.active == "A"
    assert [e["heldSlotIds"] for e in _told(accounts)] == [[codex.b]]


async def test_codex_goes_on_to_a_login_but_not_to_the_key_when_the_next_one_runs_out(
    accounts: _Accounts,  # noqa: F811
) -> None:
    codex = _Codex(accounts)
    codex.h.headroom_reading("codex", codex.b)
    await codex.run_out()
    assert codex.active == "B"

    codex.h.clock.advance(quota_failover.AUTO_MIN_GAP_S + 60)
    codex.h.exhausted_reading("codex", DEFAULT_SLOT_ID)
    codex.h.exhausted_reading("codex", codex.b)
    chained, _ = await codex.h.service.report(codex.h.report_payload(
        "codex", "", workspace_path="", idempotency_key="b"), _slot_id=codex.b)

    assert codex.active == "B"
    assert (chained.reason, chained.no_key) == ("no-candidate", True)


async def test_codex_does_not_go_to_the_key_once_the_spacing_has_passed(accounts: _Accounts) -> None:  # noqa: F811
    codex = _Codex(accounts)
    codex.h.exhausted_reading("codex", codex.b)
    service = codex.h.service
    budget = service._budget_retry_after
    service._budget_retry_after = lambda *_a: 60.0  # type: ignore[method-assign]
    assert await codex.run_out() == "auto_budget_exhausted"
    service._budget_retry_after = budget  # type: ignore[method-assign]

    await service.tick(f"gap:{accounts.incident.id}")

    assert codex.active == "A" and accounts.incident.reason == "no-candidate"


async def test_codex_does_not_go_to_the_key_when_its_next_account_ran_out_before_the_switch(
    accounts: _Accounts,  # noqa: F811
) -> None:
    codex = _Codex(accounts)
    codex.h.headroom_reading("codex", codex.b)
    commit = codex.h.service._commit_once

    async def b_runs_out(tx, incident) -> None:
        codex.h.exhausted_reading("codex", codex.b)
        await commit(tx, incident)

    codex.h.service._commit_once = b_runs_out  # type: ignore[method-assign]
    await codex.run_out()

    assert codex.active == "A" and accounts.incident.reason == "no-candidate"


async def test_a_report_without_a_reset_is_not_enough_for_the_codex_key(accounts: _Accounts) -> None:  # noqa: F811
    codex = _Codex(accounts)
    codex.h.service._note_ran_out("codex", codex.b, codex.h.clock.now(), None, None)

    assert await codex.run_out() == "no-candidate"

    assert codex.active == "A"


@pytest.mark.parametrize("reading,told", [("none", True), ("headroom", False)])
async def test_words_that_cannot_be_checked_are_told_about(
    accounts: _Accounts, reading: str, told: bool,  # noqa: F811
) -> None:
    """Codex declares no such message: nothing switches on it."""
    codex = _Codex(accounts)
    del codex.h.usage.account_snapshots["codex"][DEFAULT_SLOT_ID]
    if reading == "headroom":
        codex.h.headroom_reading("codex", DEFAULT_SLOT_ID)
    await codex.h.service.set_policy("auto")

    incident, _ = await codex.h.service.report(codex.h.report_payload(
        "codex", "p1", source="cli-text", text="You've hit your usage limit"), _slot_id=DEFAULT_SLOT_ID)
    await asyncio.sleep(0.01)

    assert not incident.trusted and codex.active == "A"
    assert len(_told(accounts)) == int(told)


# ── A stored login that cannot be read ───────────────────────────────────────


@pytest.mark.parametrize("back", ["never", "at once", "at the second look"])
async def test_an_unreadable_codex_login_is_not_signed_out(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, back: str,  # noqa: F811
) -> None:
    codex = _Codex(accounts)
    accounts.vault._slot_secret_path("codex", codex.b).unlink()  # reads as signed out
    looks = []

    def present(agent_key: str, slot_id: str) -> bool:
        if slot_id != codex.b:
            return CredentialVault.slot_document_present(accounts.vault, agent_key, slot_id)
        looks.append(slot_id)
        if back == "at once" or (back == "at the second look" and len(looks) > 1):
            accounts.vault.write_slot("codex", codex.b, LiveCredentials(secret=codex._login("b")))
            return True
        raise OSError("locked")

    monkeypatch.setattr(accounts.vault, "slot_document_present", present)
    await codex.run_out()
    await asyncio.sleep(0.01)

    if back == "never":
        assert codex.active == "A" and accounts.incident.reason == "no-candidate"
        assert [e["heldSlotIds"] for e in _told(accounts)] == [[codex.b]]
    else:
        assert codex.active == "B"


async def test_a_codex_login_that_cannot_be_read_right_before_the_switch_stops_the_run(
    accounts: _Accounts,  # noqa: F811
) -> None:
    codex = _Codex(accounts)
    codex.h.headroom_reading("codex", codex.b)
    commit = codex.h.service._commit_once

    async def unreadable(tx, incident) -> None:
        accounts.vault._slot_secret_path("codex", codex.b).write_bytes(b"\xff\xfe")
        await commit(tx, incident)

    codex.h.service._commit_once = unreadable  # type: ignore[method-assign]
    assert await codex.run_out() == "target-signed-out"
    await asyncio.sleep(0.01)

    assert codex.active == "A" and len(_told(accounts)) == 1


@pytest.mark.parametrize("left", ["nothing", "bytes that are no text"])
def test_a_missing_file_is_signed_out_and_a_broken_one_is_not_known(tmp_path: Path, left: str) -> None:
    vault = CredentialVault(root=tmp_path / "root", real_home=tmp_path / "home", platform="linux",
                            security_runner=lambda args, input_text=None: (1, ""))
    assert vault.slot_document_present("codex", "x") is False
    vault.write_slot("codex", "x", LiveCredentials(secret=json.dumps({"auth_mode": "chatgpt"})))
    assert vault.slot_document_present("codex", "x") is True
    path = vault._slot_secret_path("codex", "x")
    if left == "nothing":
        path.unlink()
        assert vault.slot_document_present("codex", "x") is False
    else:
        path.write_bytes(b"\xff\xfe")
        with pytest.raises(UnicodeDecodeError):
            vault.slot_document_present("codex", "x")
    assert vault.read_slot("codex", "x").secret is None, "the user's own switch reads as before"


@pytest.mark.parametrize("store,answer", [
    ("keychain", "refused"), ("keychain", "a part is gone"), ("secret-service", "refused"),
    ("secret-service", "fails"),
])
def test_a_store_that_does_not_answer_is_not_signed_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store: str, answer: str,
) -> None:
    vault = CredentialVault(root=tmp_path / "root", real_home=tmp_path / "home", platform="linux",
                            security_runner=lambda args, input_text=None: (1, ""))
    monkeypatch.setattr(vault, "_slot_store", lambda: store)

    def keychain(service: str, *, strict: bool = False, account: str | None = None) -> str | None:
        if answer == "refused":
            raise RuntimeError("locked")
        return None if " part " in service else "header"

    def lookup(args: list[str], text: str | None) -> tuple[int, str]:
        if answer == "fails":
            raise OSError("no service")
        return 1, ""

    monkeypatch.setattr(vault, "_keychain_read", keychain)
    monkeypatch.setattr(vault, "_read_split_item",
                        lambda service, *, strict=False: None if answer == "a part is gone" else keychain(service))
    monkeypatch.setattr(vault, "_secret_tool", lookup)
    marker = vault._slot_store_marker("codex", "x")
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("kept in the store", encoding="utf-8")

    with pytest.raises((RuntimeError, OSError)):
        vault.slot_document_present("codex", "x")


# ── The built-in account ─────────────────────────────────────────────────────


@pytest.mark.parametrize("trace", ["none", "quota", "usage", "reading", "file", "no records"])
async def test_the_built_in_account_counts_unless_nobody_ever_signed_in_to_it(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, trace: str,  # noqa: F811
) -> None:
    """It cannot be removed, so an empty one must not block the key for good."""
    h = accounts.h
    await _open_to_automatic_switching(accounts)
    h.exhausted_reading("claude", accounts.b)
    if trace == "quota":
        h.headroom_reading("claude", DEFAULT_SLOT_ID)
        h.ledger.observe("claude", DEFAULT_SLOT_ID, h.usage.account_snapshots["claude"].pop(DEFAULT_SLOT_ID),
                         now=h.clock.now())
    elif trace == "usage":
        monkeypatch.setattr(app.tokens_store, "account_day_rows",
                            lambda: [("claude", DEFAULT_SLOT_ID, "2026-12-01", {})])
    elif trace == "reading":
        h.headroom_reading("claude", DEFAULT_SLOT_ID)
    elif trace == "file":
        folder = accounts.vault.slot_dir("claude", DEFAULT_SLOT_ID)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "left-over").write_text("x", encoding="utf-8")
    elif trace == "no records":
        monkeypatch.setattr(h.ledger, "identities", lambda: set())

    reason = await accounts.run_out()
    await asyncio.sleep(0.01)

    assert (reason, accounts.new_panes) == (
        ("api-key-takeover", "key") if trace == "none" else ("no-candidate", ""))
    if trace != "none":
        # Signed out, it is named also when its last reading shows quota: signing in again helps.
        assert _told(accounts)[0]["heldSlotIds"] == [DEFAULT_SLOT_ID]
        assert _told(accounts)[0]["heldWhy"] == "signed-out"


@pytest.mark.parametrize("otherwise", ["every login is out", "B has quota", "the key is not open to this"])
@pytest.mark.parametrize("said", ["as it ran", "after it was closed", "outside of Navide"])
async def test_usage_of_no_known_account_is_no_trace_of_a_login(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, said: str, otherwise: str,  # noqa: F811
) -> None:
    """A turn read after its pane closed, or run in another terminal, is filed under no
    known account. With the real records; what else holds the key back still does."""
    db, now = Database(tmp_path / "records.db"), time.time()
    history, used = PaneAccountHistory(db), TokensStore(db=db)
    history.pin("p", accounts.a, now - 60)
    if said == "after it was closed":
        history.release("p", now - 1)
    profile = history.profile_at("" if said == "outside of Navide" else "p", now)
    assert profile == (accounts.a if said == "as it ran" else UNKNOWN_PROFILE_ID)
    used.record(None, source="cli", vendor="claude", agent_key="claude", input_tokens=5, profile_id=profile)
    monkeypatch.setattr(app, "tokens_store", used)
    await _open_to_automatic_switching(accounts)
    if otherwise == "the key is not open to this":
        ak.update(accounts.key, {"autoSwitch": False})
    if otherwise == "B has quota":
        accounts.h.headroom_reading("claude", accounts.b)
    else:
        accounts.h.exhausted_reading("claude", accounts.b)

    reason = await accounts.run_out()

    if otherwise == "every login is out":
        assert (reason, accounts.active, accounts.new_panes) == ("api-key-takeover", "A", "key")
    else:
        assert reason != "api-key-takeover"
        assert accounts.new_panes == "" and accounts.active != "key"


@pytest.mark.parametrize("built_in_used", [False, True])
async def test_the_same_for_the_codex_key(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, built_in_used: bool,  # noqa: F811
) -> None:
    """Two logins of the user's own, and a built-in account nobody signed in to. The codex
    key becomes the active account; usage on the built-in one still holds it back."""
    h, store, vault = accounts.h, accounts.store, accounts.vault
    b, c = (str(store.create(agent_key="codex", name=n)["id"]) for n in "BC")
    for name, slot in (("b", b), ("c", c)):
        vault.write_slot("codex", slot, LiveCredentials(secret=_Codex._login(name)))
        h.exhausted_reading("codex", slot)
    vault.write_live("codex", LiveCredentials(secret=_Codex._login("b")))
    store.set_default("codex", b)
    key = str(ak.create("codex", "key", FAKE_CODEX_KEY)["id"])
    ak.update(key, {"autoSwitch": True})
    used = TokensStore(db=Database(tmp_path / "records.db"))
    for profile in (UNKNOWN_PROFILE_ID, *([DEFAULT_SLOT_ID] if built_in_used else [])):
        used.record(None, source="cli", vendor="codex", agent_key="codex", input_tokens=5, profile_id=profile)
    monkeypatch.setattr(app, "tokens_store", used)
    await h.service.set_policy("auto")

    accounts.incident, _ = await h.service.report(h.report_payload("codex", "", workspace_path=""), _slot_id=b)
    await asyncio.sleep(0.01)

    active = store.list()["defaults"]["codex"]
    if built_in_used:
        assert (active, accounts.incident.reason) == (b, "no-candidate")
        assert [e["heldSlotIds"] for e in _told(accounts)] == [[DEFAULT_SLOT_ID]]
    else:
        assert active == key, accounts.incident.reason


async def test_an_account_being_signed_in_to_is_named_as_that(
    accounts: _Accounts, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    monkeypatch.setattr(ws_handlers, "_running_login_terminals",
                        lambda agent_key, slot: [("term", None)] if slot == accounts.b else [])
    await _open_to_automatic_switching(accounts)

    assert await accounts.run_out() == "no-candidate"
    await asyncio.sleep(0.01)

    assert [(e["heldWhy"], e["heldSlotIds"]) for e in _told(accounts)] == [("signing-in", [accounts.b])]


async def test_a_pane_that_leaves_its_own_account_gets_the_key_only_when_that_one_surely_ran_out(
    accounts: _Accounts,  # noqa: F811
) -> None:
    """A pane fixed to B shows the message, maybe an old one it printed again.
    B has no reading; A and every other account ran out."""
    accounts.store.set_pane_default("claude", accounts.key, automatic=True)
    await _says(accounts, accounts.b, "p2")
    await _open_to_automatic_switching(accounts)
    service = accounts.h.service

    assert await ak.slot_in_place_of_login(service, accounts.b) == ""

    _logged(accounts, "p2", SESSION)
    assert await ak.slot_in_place_of_login(service, accounts.b) == accounts.key


async def test_an_account_removed_since_is_not_named(accounts: _Accounts) -> None:  # noqa: F811
    codex = _Codex(accounts)
    accounts.vault.write_slot("codex", codex.b, LiveCredentials(secret=None))
    await codex.run_out()
    accounts.store.delete(codex.b)

    codex.h.service._notify_stuck(accounts.incident, "no-candidate", codex.h.clock.now(), final=False)
    await asyncio.sleep(0.01)

    assert [e["heldSlotIds"] for e in _told(accounts)] == [[codex.b], []]


async def test_a_new_pane_gets_no_key_while_a_switch_could_not_be_made(accounts: _Accounts) -> None:  # noqa: F811
    await _open_to_automatic_switching(accounts)
    accounts.h.exhausted_reading("claude", accounts.b)
    accounts.store.set_pane_default("claude", accounts.key, automatic=True)
    assert await ak.slot_in_place_of_login(accounts.h.service) == accounts.key

    await accounts.h.service.set_policy("notify")
    await accounts.run_out()
    await accounts.h.service.set_policy("auto")
    accounts.incident.failed.add(accounts.b)

    assert await ak.slot_in_place_of_login(accounts.h.service) == ""


async def test_words_of_a_cli_that_declares_no_such_message_stamp_no_ledger(
    accounts: _Accounts,  # noqa: F811
) -> None:
    from tests.test_quota_failover_stale_text import _ws_call

    h = accounts.h
    h.headroom_reading("codex", DEFAULT_SLOT_ID, used=90)
    h.ledger.observe("codex", DEFAULT_SLOT_ID, h.usage.account_snapshots["codex"][DEFAULT_SLOT_ID], now=h.clock.now())
    h.history.pin("p1", DEFAULT_SLOT_ID, ts=h.clock.now() - 100)

    answer = await _ws_call(
        "tokens.quota_exhausted", agent_key="codex", pane_id="p1", at=quota_failover._now_iso(h.clock.now()),
        resets_at=quota_failover._now_iso(h.clock.now() + 3600), reset_precision="exact", window_kind="session")

    assert answer["ok"] is True and answer["updated"] == []


@pytest.mark.parametrize("b_has_quota", [True, False])
async def test_a_codex_pane_that_runs_out_beside_the_users_key_stays_and_the_user_is_told(
    accounts: _Accounts, b_has_quota: bool,  # noqa: F811
) -> None:
    """The user made the key active; a pane is still on the login, which runs
    out. No other login with quota: the notice says so. With one, it asks for a
    switch by hand."""
    codex = _Codex(accounts)
    (codex.h.headroom_reading if b_has_quota else codex.h.exhausted_reading)("codex", codex.b)
    term = codex.h.pane(codex.h.session(), "t1", "codex", "p1", pin=DEFAULT_SLOT_ID,
                        auth_scope="codex", credential_source="vault")
    term.metadata.update(requested_profile_id="")
    accounts.store.set_default("codex", codex.key)
    await codex.h.service.set_policy("auto")

    incident, _ = await codex.h.service.report(codex.h.report_payload("codex", "p1"))
    await asyncio.sleep(0.01)

    reason = "left-on-spent" if b_has_quota else "no-candidate"
    assert (incident.outgoing_slot_id, incident.reason, incident.open) == (DEFAULT_SLOT_ID, reason, True)
    assert codex.active == "key" and accounts.moved == [] and incident.transaction_ids == []
    assert [(e["paneIds"], e["reason"]) for e in _told(accounts)] == [(["p1"], reason)]
