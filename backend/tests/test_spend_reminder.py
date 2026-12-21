"""API key accounts: calls filed under the account, this month's estimated
spend, and one reminder per account per month (plan mcp_98adcf, gap b, B1)."""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import api_key_accounts, app, cost_ledger, spend_reminder, ws_handlers
from agent_team_backend.cost_ledger import CostLedger
from agent_team_backend.db import Database
from agent_team_backend.log_readers.base import TokenUsage
from agent_team_backend.profiles_store import CliProfilesStore

PRICING = {"version": 1, "effective": "2026-10-06", "models": {
    "claude-opus-5-5": {"input": 4.0, "output": 20.0, "cache_read": 0.2, "cache_write_5m": 5.0, "cache_write_1h": 8.0},
}}


def _call(key: str, *, ts: str, model: str = "claude-opus-5-5", inp: int = 1_000_000,
          path: str = "/s.jsonl") -> TokenUsage:
    return TokenUsage(vendor="claude", input_tokens=inp, output_tokens=0, cwd="/w", session_id="s",
                      file_path=path, dedup_key=key, model=model, timestamp=ts)


@pytest.fixture
def db(tmp_path: Path) -> Database:
    return Database(tmp_path / "navide.db")


@pytest.fixture
def ledger(db: Database, monkeypatch: pytest.MonkeyPatch) -> CostLedger:
    led = CostLedger(db)
    monkeypatch.setattr(app, "cost_ledger", led)
    monkeypatch.setattr(app, "database", db)
    return led


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> CliProfilesStore:
    s = CliProfilesStore(path=tmp_path / "cli-profiles.json", profiles_root=tmp_path / "root")
    monkeypatch.setattr(app, "cli_profiles_store", s)
    return s


def _key(store: CliProfilesStore, name: str = "Work key", reminder: float | None = 5.0, agent: str = "claude") -> str:
    return store.create_api_key(agent_key=agent, name=name, last4="9z9z", monthly_reminder_usd=reminder)["id"]


def _iso(year: int, month: int, day: int, hour: int = 12) -> str:
    """A local wall-clock moment as the UTC stamp a log would carry."""
    return datetime(year, month, day, hour).astimezone().isoformat()


# ── attribution ─────────────────────────────────────────────────────────────


def test_a_call_no_pane_claimed_is_filed_under_its_profile_dir(ledger: CostLedger, db: Database) -> None:
    path = "/u/.navide/cli-profiles/claude/k1/projects/-w/s.jsonl"
    assert ledger.record(_call("m1::r1", ts=_iso(2026, 12, 3), path=path), profile_id="unknown")
    assert ledger.record(_call("m2::r2", ts=_iso(2026, 12, 3), path=path), profile_id="p-login")
    with db.transaction() as cur:
        rows = dict(cur.execute("SELECT dedup_key, profile_id FROM usage_calls").fetchall())
    # The sink's own answer wins; the dir only fills an unknown one.
    assert rows == {"m1::r1": "k1", "m2::r2": "p-login"}
    assert cost_ledger.account_of("", "/home/me/.claude/projects/x.jsonl") == ""


def test_the_bookkeeping_pin_keeps_the_key_the_pane_was_started_on(
    store: CliProfilesStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = _key(store)
    login = store.create(agent_key="claude", name="Login")["id"]
    term = SimpleNamespace(pane_id="pane-1", closed=False, metadata={"profile_id": key})
    owner = SimpleNamespace(terminals={"t1": term})
    monkeypatch.setattr(app, "_PTY_OWNERS", {"t1": owner})

    # The window repeats the signed-out login it asked for; the pane runs on the key.
    assert ws_handlers._bookkeeping_history_pin("pane-1", login) == key
    # Same account, or no key involved, or no live pane: as before.
    assert ws_handlers._bookkeeping_history_pin("pane-1", key) == key
    term.metadata = {"profile_id": login}
    assert ws_handlers._bookkeeping_history_pin("pane-1", "other-login") == "other-login"
    assert ws_handlers._bookkeeping_history_pin("pane-2", "") == ws_handlers.DEFAULT_SLOT_ID


# ── estimate ────────────────────────────────────────────────────────────────


def test_account_spend_reads_only_the_named_accounts_since_the_start(db: Database, ledger: CostLedger) -> None:
    ledger.record(_call("a", ts=_iso(2026, 11, 30)), profile_id="k1")  # last month
    ledger.record(_call("b", ts=_iso(2026, 12, 2)), profile_id="k1")
    ledger.record(_call("c", ts=_iso(2026, 12, 2), model="mystery-model"), profile_id="k1")
    ledger.record(_call("d", ts=_iso(2026, 12, 2)), profile_id="other")
    _, since = spend_reminder.month_window(datetime(2026, 12, 15).timestamp())

    spend = cost_ledger.account_spend(db, ["k1", "k2"], since, PRICING)

    assert spend == {
        "k1": {"calls": 2, "usd": 4.0, "unpriced_calls": 1},
        "k2": {"calls": 0, "usd": 0.0, "unpriced_calls": 0},
    }


def test_the_month_is_the_local_calendar_month() -> None:
    month, since = spend_reminder.month_window(datetime(2026, 12, 31, 23, 59).timestamp())
    assert month == "2026-12"
    assert since == datetime(2026, 12, 1).timestamp()


def test_estimates_list_every_api_key_account_and_say_they_are_estimates(
    ledger: CostLedger, store: CliProfilesStore
) -> None:
    key = _key(store, reminder=20)
    store.create(agent_key="claude", name="Login")
    now = datetime.now()
    ledger.record(_call("b", ts=_iso(now.year, now.month, 1, 1)), profile_id=key)

    answer = spend_reminder.estimates(ledger, store)

    assert answer["estimate"] is True and answer["available"] is True
    assert answer["pricing"]["effective"]
    assert [a["profileId"] for a in answer["accounts"]] == [key]
    row = answer["accounts"][0]
    assert row["calls"] == 1 and row["unpricedCalls"] == 0 and row["estimatedUsd"] > 0
    assert row["monthlyReminderUsd"] == 20
    assert spend_reminder.estimates(ledger, store, agent="codex")["accounts"] == []


# ── reminder ────────────────────────────────────────────────────────────────


@pytest.fixture
def told(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[Any]]:
    sent: dict[str, list[Any]] = {"window": [], "chat": []}

    async def broadcast(event: dict[str, Any]) -> None:
        sent["window"].append(event)

    class Manager:
        async def notify_main_bot(self, key: str, **fields: Any) -> None:
            sent["chat"].append((key, fields))

    monkeypatch.setattr(app, "broadcast_main_windows", broadcast)
    from agent_team_backend import channels

    monkeypatch.setattr(channels, "get_manager", lambda: Manager())
    return sent


def test_the_reminder_is_told_once_a_month_and_changes_nothing(
    ledger: CostLedger, store: CliProfilesStore, told: dict[str, list[Any]]
) -> None:
    key = _key(store, name="Work key", reminder=5.0)
    store.update_api_key(key, {"autoSwitch": True})
    before = dict(store.get(key))
    dec = datetime(2026, 12, 20).timestamp()

    ledger.record(_call("a", ts=_iso(2026, 12, 2)), profile_id=key)  # US$4: below
    assert asyncio.run(spend_reminder.check(key, now=dec)) is False
    ledger.record(_call("b", ts=_iso(2026, 12, 3)), profile_id=key)  # US$8: past it
    assert asyncio.run(spend_reminder.check(key, now=dec)) is True
    ledger.record(_call("c", ts=_iso(2026, 12, 4)), profile_id=key)
    assert asyncio.run(spend_reminder.check(key, now=dec)) is False  # already told
    # A restart reads the same database: still told.
    app.cost_ledger = CostLedger(app.database)
    assert asyncio.run(spend_reminder.check(key, now=dec)) is False

    [event] = told["window"]
    assert event["type"] == spend_reminder.EVENT
    assert event["payload"] == {"profileId": key, "agentKey": "claude", "name": "Work key",
                                "month": "2026-12", "estimatedUsd": 8.0, "reminderUsd": 5.0}
    [(notice, fields)] = told["chat"]
    assert notice == spend_reminder.NOTICE_KEY
    assert fields == {"name": "Work key", "amount": "US$8.00", "limit": "US$5.00"}
    # Only told: the account is exactly as it was.
    assert store.get(key) == before

    ledger.record(_call("d", ts=_iso(2027, 1, 2, 9)), profile_id=key)
    ledger.record(_call("e", ts=_iso(2027, 1, 2, 10)), profile_id=key)
    assert asyncio.run(spend_reminder.check(key, now=datetime(2027, 1, 5).timestamp())) is True


def test_no_reminder_without_an_amount_or_for_a_login(
    ledger: CostLedger, store: CliProfilesStore, told: dict[str, list[Any]]
) -> None:
    key = _key(store, reminder=None)
    login = store.create(agent_key="claude", name="Login")["id"]
    for pid in (key, login):
        ledger.record(_call(f"x-{pid}", ts=_iso(2026, 12, 2), inp=50_000_000), profile_id=pid)
        assert asyncio.run(spend_reminder.check(pid, now=datetime(2026, 12, 20).timestamp())) is False
    assert told == {"window": [], "chat": []}


def test_note_call_checks_a_burst_once_and_skips_no_account(monkeypatch: pytest.MonkeyPatch) -> None:
    checked: list[str] = []

    async def check(pid: str, now: float | None = None) -> bool:
        checked.append(pid)
        return False

    monkeypatch.setattr(spend_reminder, "check", check)
    monkeypatch.setattr(spend_reminder, "CHECK_DELAY_S", 0.0)
    spend_reminder._reset_for_tests()

    async def burst() -> None:
        for pid in ("k1", "k1", "", "unknown", "__default__", "k1"):
            spend_reminder.note_call(pid)
        await asyncio.gather(*list(spend_reminder._tasks))

    asyncio.run(burst())
    assert checked == ["k1"]


def test_raising_the_amount_reminds_again_and_lowering_it_does_not(
    ledger: CostLedger, store: CliProfilesStore, told: dict[str, list[Any]]
) -> None:
    key = _key(store, reminder=5.0)
    dec = datetime(2026, 12, 20).timestamp()
    for i in range(2):  # US$8
        ledger.record(_call(f"a{i}", ts=_iso(2026, 12, 2 + i)), profile_id=key)
    assert asyncio.run(spend_reminder.check(key, now=dec)) is True

    store.update_api_key(key, {"monthlyReminderUsd": 10.0})
    assert asyncio.run(spend_reminder.check(key, now=dec)) is False  # US$8 < 10
    ledger.record(_call("b", ts=_iso(2026, 12, 5)), profile_id=key)  # US$12
    assert asyncio.run(spend_reminder.check(key, now=dec)) is True

    for lower in (7.0, 5.0, 3.0):
        store.update_api_key(key, {"monthlyReminderUsd": lower})
        assert asyncio.run(spend_reminder.check(key, now=dec)) is False

    assert [e["payload"]["reminderUsd"] for e in told["window"]] == [5.0, 10.0]
    assert [f["limit"] for _, f in told["chat"]] == ["US$5.00", "US$10.00"]


def test_a_month_told_before_the_amount_was_part_of_the_key_stays_told(db: Database) -> None:
    db.migrate("spend_reminders", 1, spend_reminder._create_schema_v1)
    with db.transaction() as cur:
        cur.execute("INSERT INTO spend_reminders VALUES ('k1', '2026-12', 50, 51, 0)")
    assert spend_reminder.claim(db, "k1", "2026-12", 40, 60) is False
    assert spend_reminder.claim(db, "k1", "2026-12", 80, 81) is True
    assert db.schema_version("spend_reminders") == 3



def test_lowering_below_the_last_set_amount_does_not_remind_again(
    ledger: CostLedger, store: CliProfilesStore, told: dict[str, list[Any]]
) -> None:
    key = _key(store, reminder=5.0)
    dec = datetime(2026, 12, 20).timestamp()
    for i in range(2):  # US$8
        ledger.record(_call(f"a{i}", ts=_iso(2026, 12, 2 + i)), profile_id=key)
    assert asyncio.run(spend_reminder.check(key, now=dec)) is True
    # Set in the account settings with no call between: 10 is not reached, then 7 is lower.
    api_key_accounts.update(key, {"monthlyReminderUsd": 10.0})
    api_key_accounts.update(key, {"monthlyReminderUsd": 7.0})
    assert asyncio.run(spend_reminder.check(key, now=dec)) is False
    assert [e["payload"]["reminderUsd"] for e in told["window"]] == [5.0]


def test_raising_the_amount_reminds_once_when_the_new_one_is_reached(
    ledger: CostLedger, store: CliProfilesStore, told: dict[str, list[Any]]
) -> None:
    key = _key(store, reminder=5.0)
    dec = datetime(2026, 12, 20).timestamp()
    for i in range(2):  # US$8
        ledger.record(_call(f"a{i}", ts=_iso(2026, 12, 2 + i)), profile_id=key)
    assert asyncio.run(spend_reminder.check(key, now=dec)) is True
    api_key_accounts.update(key, {"monthlyReminderUsd": 10.0})
    assert asyncio.run(spend_reminder.check(key, now=dec)) is False  # US$8 < 10
    ledger.record(_call("b", ts=_iso(2026, 12, 5)), profile_id=key)  # US$12
    assert asyncio.run(spend_reminder.check(key, now=dec)) is True
    ledger.record(_call("c", ts=_iso(2026, 12, 6)), profile_id=key)  # US$16
    assert asyncio.run(spend_reminder.check(key, now=dec)) is False
    assert [e["payload"]["reminderUsd"] for e in told["window"]] == [5.0, 10.0]


def test_the_same_amount_is_not_reminded_twice_in_a_month(
    ledger: CostLedger, store: CliProfilesStore, told: dict[str, list[Any]]
) -> None:
    key = _key(store, reminder=5.0)
    dec = datetime(2026, 12, 20).timestamp()
    for i in range(2):  # US$8
        ledger.record(_call(f"a{i}", ts=_iso(2026, 12, 2 + i)), profile_id=key)
    assert asyncio.run(spend_reminder.check(key, now=dec)) is True
    assert asyncio.run(spend_reminder.check(key, now=dec)) is False
    # Down to 3 and back up to 5: raising again, but 5 was already told this month.
    api_key_accounts.update(key, {"monthlyReminderUsd": 3.0})
    api_key_accounts.update(key, {"monthlyReminderUsd": 5.0})
    assert asyncio.run(spend_reminder.check(key, now=dec)) is False
    assert [e["payload"]["reminderUsd"] for e in told["window"]] == [5.0]

# ── pricing ─────────────────────────────────────────────────────────────────


def test_the_price_table_names_each_model_the_ledger_records() -> None:
    pricing = cost_ledger.load_pricing()
    assert pricing["version"] == 2 and pricing["effective"] == "2026-12-20"
    one = {"input": 1_000_000, "cache_read": 1_000_000, "cache_write_5m": 0, "cache_write_1h": 0, "output": 1_000_000}
    # A dated snapshot id is priced as its model; an unknown one is not priced.
    assert cost_ledger.call_cost_usd({**one, "model": "claude-haiku-4-5-20251001"}, pricing) == pytest.approx(1 + 0.1 + 5)
    assert cost_ledger.call_cost_usd({**one, "model": "claude-fable-5-2"}, pricing) == pytest.approx(8 + 0.2 + 40)
    assert cost_ledger.call_cost_usd({**one, "model": "claude-sonnet-5-5"}, pricing) == pytest.approx(2 + 0.1 + 10)
    assert cost_ledger.call_cost_usd({**one, "model": "claude-opus-4-5-20251101"}, pricing) == pytest.approx(5 + 0.5 + 25)
    assert cost_ledger.call_cost_usd({**one, "model": "claude-haiku-5-5"}, pricing) is None
    # Other vendors' API ids, as their pricing pages name them.
    assert cost_ledger.call_cost_usd({**one, "model": "grok-4.5"}, pricing) == pytest.approx(2 + 0.3 + 6)
    assert cost_ledger.call_cost_usd({**one, "model": "deepseek-flash"}, pricing) is None
    # Codex records the API model id as-is (gpt-5.5, gpt-5.3-codex).
    assert cost_ledger.call_cost_usd({**one, "model": "gpt-5.5"}, pricing) == pytest.approx(5 + 0.5 + 30)
    assert cost_ledger.call_cost_usd({**one, "model": "gpt-5.3-codex"}, pricing) == pytest.approx(1.75 + 0.175 + 14)
    assert cost_ledger.call_cost_usd({**one, "model": "gpt-5.3-codex-high"}, pricing) is None
    # A token kind the model has no published price for leaves the call unpriced.
    assert cost_ledger.call_cost_usd({**one, "cache_write_5m": 10, "model": "gpt-5.5"}, pricing) is None
    assert cost_ledger.call_cost_usd({**one, "cache_read": 0, "model": "gpt-5.5-pro"}, pricing) == pytest.approx(30 + 180)
