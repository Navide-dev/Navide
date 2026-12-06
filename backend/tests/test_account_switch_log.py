"""account_switch_log (plan agent-0-2-42_3f728e D7): the after-the-fact record
of switches nobody clicked. 90 days, only names, ids and 300 characters of
reason; a failure is swallowed, never raised at the switch."""

from __future__ import annotations

from typing import Any

from agent_team_backend.account_switch_log import RETENTION_S, AccountSwitchLog
from agent_team_backend.db import Database


class _Clock:
    def __init__(self) -> None:
        self.now = 1_000_000_000.0

    def __call__(self) -> float:
        return self.now


class _Profiles:
    def __init__(self, names: dict[str, str]) -> None:
        self._names = names

    def get(self, profile_id: str) -> dict[str, str] | None:
        return {"name": self._names[profile_id]} if profile_id in self._names else None

    def list(self) -> dict[str, Any]:
        return {"defaultNames": {}}


def _store(tmp_path: Any, clock: _Clock | None = None) -> AccountSwitchLog:
    return AccountSwitchLog(Database(tmp_path / "navide.db"), clock=clock or _Clock())


def test_a_request_is_recorded_then_settled(tmp_path: Any) -> None:
    log = _store(tmp_path)
    row_id = log.record_request(
        source="mcp", requester="builder", agent_key="claude", to_profile_id="p-2",
        to_name="Work", pane_name=None, reason="quota ran out",
    )
    assert row_id is not None
    assert log.get(row_id)["status"] == "requested"
    assert log.finish(row_id, "switched", from_profile_id="p-1", from_name="Personal")
    row = log.get(row_id)
    assert (row["status"], row["from_profile_id"], row["from_name"], row["to_name"]) == ("switched", "p-1", "Personal", "Work")


def test_the_reason_is_cut_at_300_characters(tmp_path: Any) -> None:
    log = _store(tmp_path)
    row_id = log.record_request(source="mcp", requester="b", agent_key="claude", to_profile_id="p", reason="y" * 400)
    assert log.get(row_id)["reason"] == "y" * 300


def test_rows_older_than_90_days_are_dropped(tmp_path: Any) -> None:
    clock = _Clock()
    log = _store(tmp_path, clock)
    old = log.record_request(source="mcp", requester="b", agent_key="claude", to_profile_id="p", reason="old")
    clock.now += RETENTION_S + 1
    assert [r["reason"] for r in log.list_recent()] == []
    log.record_request(source="mcp", requester="b", agent_key="claude", to_profile_id="p", reason="new")
    assert log.get(old) is None
    assert [r["reason"] for r in log.list_recent()] == ["new"]


def test_newest_first(tmp_path: Any) -> None:
    clock = _Clock()
    log = _store(tmp_path, clock)
    for reason in ("one", "two", "three"):
        log.record_request(source="telegram", requester="t", agent_key="claude", to_profile_id="p", reason=reason)
        clock.now += 1
    assert [r["reason"] for r in log.list_recent()] == ["three", "two", "one"]
    assert len(log.list_recent(limit=2)) == 2


def test_a_closed_database_is_swallowed(tmp_path: Any) -> None:
    db = Database(tmp_path / "navide.db")
    log = AccountSwitchLog(db)
    db._conn.close()
    assert log.record_request(source="mcp", requester="b", agent_key="claude", to_profile_id="p", reason="x") is None
    assert log.finish(1, "switched") is False
    assert log.list_recent() == []


def test_an_open_request_is_found_until_its_route_settles_it(tmp_path: Any) -> None:
    clock = _Clock()
    log = _store(tmp_path, clock)
    row_id = log.record_request(source="telegram", requester="t", agent_key="claude", to_profile_id="p-2", reason="")
    assert log.has_open_request("claude", "p-2")
    assert not log.has_open_request("claude", "p-3")
    log.finish(row_id, "switched")
    assert not log.has_open_request("claude", "p-2")
    # A queued request stands for the switch the window runs later, however
    # long the pane stays busy (bounded at a day).
    queued = log.record_request(source="mcp", requester="b", agent_key="claude", to_profile_id="p-5", reason="")
    log.finish(queued, "queued")
    clock.now += 3600
    assert log.has_open_request("claude", "p-5")
    clock.now += 86400
    assert not log.has_open_request("claude", "p-5")
    # A requested row only counts for the last few minutes.
    stale = log.record_request(source="mcp", requester="b", agent_key="claude", to_profile_id="p-4", reason="")
    clock.now += 301
    assert stale is not None and not log.has_open_request("claude", "p-4")


async def test_a_switch_made_in_the_window_is_recorded_as_manual_ui(tmp_path: Any, monkeypatch: Any) -> None:
    from agent_team_backend import app, ws_handlers

    log = _store(tmp_path)
    monkeypatch.setattr(app, "account_switch_log", log, raising=False)
    await ws_handlers._audit_manual_switch("claude", "p-1", "p-2")
    rows = log.list_recent()
    assert [(r["source"], r["from_profile_id"], r["to_profile_id"], r["status"]) for r in rows] == [
        ("manual-ui", "p-1", "p-2", "switched"),
    ]


async def test_a_switch_an_agent_asked_for_is_not_recorded_twice(tmp_path: Any, monkeypatch: Any) -> None:
    from agent_team_backend import app, ws_handlers

    log = _store(tmp_path)
    monkeypatch.setattr(app, "account_switch_log", log, raising=False)
    log.record_request(source="mcp", requester="builder", agent_key="claude", to_profile_id="p-2", reason="")
    await ws_handlers._audit_manual_switch("claude", None, "p-2")
    assert [r["source"] for r in log.list_recent()] == ["mcp"]


async def test_a_queued_agent_switch_run_later_leaves_one_row(tmp_path: Any, monkeypatch: Any) -> None:
    from agent_team_backend import app, ws_handlers

    clock = _Clock()
    log = _store(tmp_path, clock)
    monkeypatch.setattr(app, "account_switch_log", log, raising=False)
    row = log.record_request(source="mcp", requester="builder", agent_key="claude", to_profile_id="p-2", reason="")
    log.finish(row, "queued")
    clock.now += 1800  # the pane stays busy for half an hour
    await ws_handlers._audit_manual_switch("claude", "p-1", "p-2")
    log.finish(row, "switched", from_profile_id="p-1")
    assert [(r["source"], r["status"]) for r in log.list_recent()] == [("mcp", "switched")]


async def test_a_queued_switch_is_settled_where_it_lands_without_the_windows_report(
    tmp_path: Any, monkeypatch: Any,
) -> None:
    """12-06: a chat's switch was queued, ran 30 seconds later, and its row
    stayed "queued" for good, because the window's settle report never came."""
    from agent_team_backend import app, ws_handlers
    from agent_team_backend.mcp_server import server as mcp

    log = _store(tmp_path)
    monkeypatch.setattr(app, "account_switch_log", log, raising=False)
    row = log.record_request(source="telegram", requester="telegram:x", agent_key="claude", to_profile_id="p-2", reason="")
    log.finish(row, "queued")
    pane_row = log.record_request(source="mcp", requester="b", agent_key="claude", to_profile_id="p-2",
                                  reason="", pane_name="worker")
    log.finish(pane_row, "queued")
    told: list[dict[str, Any]] = []

    async def on_done(done: dict[str, Any]) -> None:
        told.append(done)

    monkeypatch.setitem(mcp._switch_settled_callbacks, str(row), on_done)
    monkeypatch.setattr(app, "cli_profiles_store", _Profiles({"p-1": "Account 1", "p-2": "Account 2"}), raising=False)
    await ws_handlers._audit_manual_switch("claude", "p-1", "p-2")
    got = log.get(row)
    assert got is not None and got["status"] == "switched" and got["from_profile_id"] == "p-1"
    assert [(d["status"], d["from"], d["to"]) for d in told] == [("switched", "Account 1", "Account 2")]
    # A pane move is its own request: a CLI-wide switch does not settle it.
    assert (log.get(pane_row) or {}).get("status") == "queued"
    assert [r["source"] for r in log.list_recent()].count("manual-ui") == 0


async def test_a_queued_switch_onto_a_signed_out_account_is_settled_as_such(tmp_path: Any, monkeypatch: Any) -> None:
    """The requester must hear the account needs signing in again, not just
    "switched": the early settle is the only notice it gets."""
    from agent_team_backend import app, ws_handlers
    from agent_team_backend.mcp_server import server as mcp

    log = _store(tmp_path)
    monkeypatch.setattr(app, "account_switch_log", log, raising=False)
    monkeypatch.setattr(app, "cli_profiles_store", _Profiles({"p-1": "Account 1", "p-2": "Account 2"}), raising=False)
    row = log.record_request(source="telegram", requester="telegram:x", agent_key="claude", to_profile_id="p-2", reason="")
    log.finish(row, "queued")
    told: list[dict[str, Any]] = []

    async def on_done(done: dict[str, Any]) -> None:
        told.append(done)

    monkeypatch.setitem(mcp._switch_settled_callbacks, str(row), on_done)
    await ws_handlers._audit_manual_switch("claude", "p-1", "p-2", needs_login=True)
    assert (log.get(row) or {}).get("status") == "switched-signed-out"
    assert [d["status"] for d in told] == ["switched-signed-out"]


async def test_a_stale_request_does_not_hide_a_window_switch(tmp_path: Any, monkeypatch: Any) -> None:
    from agent_team_backend import app, ws_handlers

    clock = _Clock()
    log = _store(tmp_path, clock)
    monkeypatch.setattr(app, "account_switch_log", log, raising=False)
    log.record_request(source="telegram", requester="t", agent_key="claude", to_profile_id="p-2", reason="")
    clock.now += 301
    await ws_handlers._audit_manual_switch("claude", "p-1", "p-2")
    assert sorted(r["source"] for r in log.list_recent()) == ["manual-ui", "telegram"]


async def test_switching_back_onto_the_active_account_is_not_a_switch(tmp_path: Any, monkeypatch: Any) -> None:
    from agent_team_backend import app, ws_handlers

    log = _store(tmp_path)
    monkeypatch.setattr(app, "account_switch_log", log, raising=False)
    await ws_handlers._audit_manual_switch("claude", "p-2", "p-2")
    await ws_handlers._audit_manual_switch("claude", None, None)
    assert log.list_recent() == []
