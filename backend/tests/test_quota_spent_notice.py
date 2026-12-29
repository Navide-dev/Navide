"""A spent account reaches somebody.

An account ran out at 04:39 on a machine that only notifies. The usage poll
opened the incident, and for six hours nobody heard of it: an incident that
only waits was never reminded of, and one opened by the poll names no pane.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, failover_notice
from agent_team_backend import quota_failover as qf
from agent_team_backend.channels import account_menu as am
from agent_team_backend.channels import manager as manager_mod
from agent_team_backend.channels.base import Location
from agent_team_backend.channels.text import TEXT_LIMITS, chunk_discord, chunk_text
from agent_team_backend.db import Database
from agent_team_backend.guard import runtime
from agent_team_backend.guard.store import GuardStore
from tests.channels.test_manager import Env, env, fast_timers  # noqa: F401 — fixtures
from tests.channels.test_notice_scope import ME, _bot_key, _bots, _direct, _told as _chats_told
from tests.channels.test_outgoing import _key
from tests.test_quota_failover import (
    CLAUDE_SECRET, Harness, _claude_restart_incident, _codex_incident, _held_after_commit, _prompt, _ready, iso,
)
from tests.test_quota_failover import h  # noqa: F401 — fixture
from tests.test_quota_failover_attribution import _accounts, _pane, _weekly
from tests.test_quota_failover_attribution import _drain as _drain_service

HOUR = 3600.0


async def _drain() -> None:
    """The service, then the notices: those look the account names up on a thread."""
    await _drain_service()
    while told := [t for t in asyncio.all_tasks() if t.get_coro().__name__ == "say"]:
        await asyncio.wait(told, timeout=10)


def _listed(monkeypatch: pytest.MonkeyPatch, *pane_ids: str, not_open: tuple[str, ...] = ()) -> None:
    rows = [SimpleNamespace(pane_id=p, name=p, qualified_name=p, agent_key="claude", realized=p not in not_open)
            for p in (*pane_ids, *not_open)]
    monkeypatch.setattr(agent_messaging, "list_panes", lambda: rows)


def _told(h: Harness) -> list[dict[str, Any]]:
    return [e["payload"] for e in h.events_of("quota_failover.stuck")]


async def _spent(h: Harness, mode: str = "notify", *, resets_in: float = 90 * HOUR) -> tuple[str, str, qf.Incident]:
    spent, other = await _accounts(h)
    await h.service.set_policy(mode)
    h.service.observe_usage("claude", spent, _weekly(h, spent, 100, resets_in))
    await _drain()
    return spent, other, next(i for i in h.service.incidents.values() if i.open)


async def _tick(h: Harness, incident: qf.Incident, seconds: float) -> None:
    h.clock.advance(seconds)
    await h.service._on_timer(f"stuck:{incident.id}")
    await _drain()


@pytest.mark.asyncio
async def test_told_at_once_then_on_the_clock_of_a_stopped_run(h: Harness) -> None:
    spent, _, incident = await _spent(h)
    [first] = _told(h)
    assert first["spent"] and first["outgoingSlotId"] == spent and first["reminders"] == 0 and not first["final"]
    assert first["resetsAt"] and first["reportedPaneIds"] == []
    # The same reading again, and any other change, says nothing more.
    h.service.observe_usage("claude", spent, _weekly(h, spent, 100, 90 * HOUR))
    await h.service._broadcast_changed()
    await _drain()
    assert len(_told(h)) == 1
    await _tick(h, incident, qf.STUCK_REMIND_S - 1)
    assert len(_told(h)) == 1
    await _tick(h, incident, 1)
    await _tick(h, incident, 60)
    assert [e["reminders"] for e in _told(h)] == [0, 1]
    await _tick(h, incident, qf.STUCK_REMIND_EVERY_S)
    await _tick(h, incident, qf.STUCK_REMIND_EVERY_S)
    assert [e["reminders"] for e in _told(h)] == [0, 1, 2, 3]
    # The reminders end; the incident and its choices stay, as they did.
    await _tick(h, incident, qf.STUCK_EXPIRE_S)
    assert len(_told(h)) == 4 and incident.open and incident.state == "detected"
    assert f"stuck:{incident.id}" not in h.service._timers
    state = h.service.state()["incidents"][0]
    assert state["stoppedAt"] is None and state["expiresAt"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("ends", ["recovered", "reset", "switched", "off", "auto"])
async def test_the_reminders_stop(h: Harness, ends: str) -> None:
    spent, other, incident = await _spent(h, resets_in=0.1 * HOUR if ends == "reset" else 90 * HOUR)
    h.clock.advance(1)
    if ends == "recovered":
        h.headroom_reading("claude", spent)
        h.service.observe_usage("claude", spent, h.usage.account_snapshots["claude"][spent])
    elif ends == "switched":
        await h.service.on_manual_switch("claude", other)
    elif ends in ("off", "auto"):
        await h.service.set_policy(ends)
    await _drain()
    await _tick(h, incident, qf.STUCK_REMIND_S)
    await _tick(h, incident, qf.STUCK_REMIND_EVERY_S)
    assert len(_told(h)) == 1 and f"stuck:{incident.id}" not in h.service._timers


@pytest.mark.asyncio
async def test_an_account_that_runs_out_after_a_switch_is_told_at_once_too(h: Harness) -> None:
    """The chained run is opened stopped."""
    spent, other, incident = await _spent(h)
    h.store.set_default("claude", other)  # the active one now; an account that is not joins the open run
    _weekly(h, other, 100, 80 * HOUR)
    chained, _ = await h.service.report(h.report_payload(
        "claude", "", window_kind="weekly", resets_at=iso(h.clock.now() + 80 * HOUR)), _slot_id=other)
    await _drain()
    assert chained.id != incident.id and chained.state == "notify-stopped"
    assert [(e["incidentId"], e["spent"]) for e in _told(h)] == [(incident.id, True), (chained.id, True)]
    # It is not closed after six hours either: a new one would be told all over again.
    for seconds in (qf.STUCK_REMIND_S, qf.STUCK_REMIND_EVERY_S, qf.STUCK_REMIND_EVERY_S, qf.STUCK_EXPIRE_S):
        await _tick(h, chained, seconds)
    assert chained.open and [e["reminders"] for e in _told(h)] == [0, 0, 1, 2, 3]
    assert not any(e["final"] for e in _told(h))


@pytest.mark.asyncio
async def test_the_announcement_stays_until_recovery_or_a_switch(h: Harness) -> None:
    """The window lists the open incidents."""
    spent, other, incident = await _spent(h, resets_in=30 * HOUR)
    await _tick(h, incident, qf.STUCK_REMIND_S)
    for _ in range(10):
        h.clock.advance(4 * HOUR)
        h.service.observe_usage("claude", spent, _weekly(h, spent, 100, 30 * HOUR))
        await _drain()
        assert [i["id"] for i in h.service.state()["incidents"]] == [incident.id]
    h.headroom_reading("claude", spent)
    h.service.observe_usage("claude", spent, h.usage.account_snapshots["claude"][spent])
    await _drain()
    assert h.service.state()["incidents"] == [] and incident.reason == "outgoing-recovered"


@pytest.mark.asyncio
async def test_no_reminder_after_the_user_chose_the_spent_account(h: Harness) -> None:
    spent, _, incident = await _spent(h)
    await h.service.on_manual_switch("claude", spent)
    for seconds in (qf.STUCK_REMIND_S, qf.STUCK_REMIND_EVERY_S, qf.STUCK_EXPIRE_S):
        await _tick(h, incident, seconds)
    assert len(_told(h)) == 1 and incident.open


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["notify", "auto"])
async def test_an_incident_without_a_pane_names_the_panes_of_its_account(
    h: Harness, monkeypatch: pytest.MonkeyPatch, mode: str,
) -> None:
    spent, other = await _accounts(h)
    _weekly(h, other, 100, 80 * HOUR)
    _pane(h, "on-spent", pin=spent, runs_on=spent)
    _pane(h, "on-other", pin=other, runs_on=other)
    _listed(monkeypatch, "on-spent", "on-other", "follows-the-active-one")
    await h.service.set_policy(mode)
    h.service.observe_usage("claude", spent, h.usage.account_snapshots["claude"][spent])
    await _drain()
    told = _told(h)
    assert [e["paneIds"] for e in told] == [["follows-the-active-one", "on-spent"]]
    assert told[0]["spent"] is (mode == "notify")


@pytest.mark.asyncio
async def test_under_the_automatic_policy_only_the_panes_are_new(h: Harness) -> None:
    spent, other, incident = await _spent(h, "auto")
    assert incident.transaction_ids and _told(h) == []


@pytest.mark.asyncio
async def test_a_pane_that_reported_it_is_the_one_named(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    spent, _ = await _accounts(h)
    await h.service.set_policy("notify")
    _pane(h, "pane-1", pin=spent, runs_on=spent)
    _listed(monkeypatch, "pane-1", "pane-2")
    await h.service.report(h.report_payload("claude", "pane-1", window_kind="weekly"))
    await _drain()
    [event] = _told(h)
    assert event["paneIds"] == event["reportedPaneIds"] == ["pane-1"] and event["spent"]


@pytest.mark.asyncio
async def test_what_the_chats_are_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_team_backend import channels

    calls: list[dict[str, Any]] = []

    class Manager:
        async def notify_quota_spent(self, **kw: Any) -> int:
            calls.append(kw)
            return 1

        def spent_notice_wait(self, *_: Any) -> None:
            return None

    monkeypatch.setattr(channels, "get_manager", Manager)
    event = {"spent": True, "agentKey": "claude", "paneIds": ["a", "b"], "reportedPaneIds": ["a"],
             "resetsAt": "2026-01-02T03:04:00Z", "reminders": 0, "about": ["A"], "outgoingSlotId": "A", "at": 5.0}
    await failover_notice.on_stuck(event)
    await failover_notice.on_stuck({**event, "reminders": 1, "resetsAt": None})
    await failover_notice.on_stuck({**event, "resetsAt": None})  # its own run would say nothing
    base = {"agent_key": "claude", "pane_ids": ["a", "b"], "at": 5.0, "held": False,
            "accounts": [], "first_pane": "", "spent_round": "", "capped": False, "force": False, "joined": False}
    assert calls == [{**base, "resets_at": "2026-01-02T03:04:00Z", "told_pane_ids": ["a"]},
                     *[{**base, "resets_at": "", "told_pane_ids": []}] * 2]
    await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_the_chat_of_a_pane_on_the_spent_account_hears_it(
    h: Harness, env: Env, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    """From the usage reading to the bots: only the project whose pane runs on it."""
    from agent_team_backend import channels

    token, client = await _bots(env)
    spent, other = await _accounts(h)
    await h.service.set_policy("notify")
    _pane(h, "nav-cmd", pin=other, runs_on=other)
    _pane(h, "token-cmd", pin=spent, runs_on=spent)
    _listed(monkeypatch, "nav-cmd", "token-cmd")
    monkeypatch.setattr(channels, "get_manager", lambda: env.m)
    failover_notice.install()
    try:
        h.service.observe_usage("claude", spent, _weekly(h, spent, 100, 90 * HOUR))
        await _drain()
        [incident] = [i for i in h.service.incidents.values() if i.open]
        assert _chats_told(env.tg, token, client, text="⚠️ Claude 額度已用完，") == [("bot-token", "7")]
        await _tick(h, incident, qf.STUCK_REMIND_S)
        assert len(_chats_told(env.tg, token, client, text="⚠️ Claude 額度已用完，")) == 2
    finally:
        failover_notice.uninstall()


@pytest.fixture
async def chat(env: Env, monkeypatch: pytest.MonkeyPatch) -> Any:  # noqa: F811
    """One chat with a topic per pane; answers what it was sent."""
    from agent_team_backend import channels

    token, _ = await _bots(env)
    monkeypatch.setattr(channels, "get_manager", lambda: env.m)

    def bind(*pane_ids: str) -> None:
        for pane in pane_ids:
            env.store.bind(pane, Location("telegram", token.account, ME, pane, "me"), verbosity="full")
        _listed(monkeypatch, *pane_ids)

    failover_notice.install()
    yield SimpleNamespace(bind=bind, sent=token.sent)
    failover_notice.uninstall()


@pytest.mark.asyncio
async def test_a_pane_not_opened_yet_hides_none_of_the_others(
    h: Harness, chat: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The reading alone says it: no pane reported. One pane of the CLI is only
    a placeholder, which runs on no account."""
    spent, other = await _accounts(h)
    for pane, account in (("on-spent", spent), ("on-other", other)):
        _pane(h, pane, pin=account, runs_on=account)
    chat.bind("on-spent", "on-other")
    _listed(monkeypatch, "on-spent", "on-other", not_open=("asleep",))
    await h.service.set_policy("notify")
    h.service.observe_usage("claude", spent, _weekly(h, spent, 100, 90 * HOUR))
    await _drain()
    assert [e["paneIds"] for e in _told(h)] == [["on-spent"]]
    assert [loc.thread_id for loc, _ in chat.sent] == ["on-spent"]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["notify", "auto"])
async def test_one_chat_hears_once_whatever_the_policy(h: Harness, chat: Any, mode: str) -> None:
    """13 panes on the account, each in a topic of its own, and no other account to go to."""
    spent, other = await _accounts(h)
    _weekly(h, other, 100, 80 * HOUR)
    panes = [f"p{n}" for n in range(13)]
    for pane in panes:
        _pane(h, pane, pin=spent, runs_on=spent)
    chat.bind(*panes)
    await h.service.set_policy(mode)
    h.service.observe_usage("claude", spent, h.usage.account_snapshots["claude"][spent])
    await _drain()
    assert len(chat.sent) == 1
    [incident] = [i for i in h.service.incidents.values() if i.open]
    await _tick(h, incident, qf.STUCK_REMIND_S)
    assert len(chat.sent) == 2


async def _three_spent(h: Harness, chat: Any, mode: str = "notify") -> tuple[list[str], list[str]]:
    """The machine of 12-21: 13 panes fixed to three spent accounts, each in a topic
    of its own, reporting in turn. On "auto" there is no account left to go to."""
    h.vault.slot_secrets[("claude", "__default__")] = CLAUDE_SECRET
    _weekly(h, "__default__", 100 if mode == "auto" else 21, 40 * HOUR)
    accounts = [h.profile("claude", f"A{n}", secret=CLAUDE_SECRET) for n in range(3)]
    for account in accounts:
        _weekly(h, account, 100, 40 * HOUR)
    panes = [f"p{n % 3}-{n // 3}" for n in range(13)]
    for pane in panes:
        account = accounts[int(pane[1])]
        term = h.pane(h.session(), f"t-{pane}", "claude", pane, pin=account, auth_scope="claude",
                      credential_source="account-dir")
        term.metadata["profile_id"] = account
    chat.bind(*panes)
    await h.service.set_policy(mode)
    return accounts, panes


async def _report(h: Harness, pane: str, n: int) -> None:
    await h.service.report(h.report_payload("claude", pane, window_kind="weekly", idempotency_key=f"{pane}:{n}",
                                            resets_at=iso(h.clock.now() + 40 * HOUR)))
    await _drain()


async def _all_timers(h: Harness) -> None:
    """Whatever is due now."""
    for agent, held in list(h.service._held_notices.items()):
        if held and h.clock.now() >= h.service._held_until[agent]:
            await h.service._on_timer(f"held:{agent}")
    for incident in [i for i in h.service.incidents.values() if i.open]:
        if incident.stopped_at is not None and h.clock.now() >= h.service._stuck_next_due(incident):
            await h.service._on_timer(f"stuck:{incident.id}")
    await _drain()


async def _hear(h: Harness, chat: Any, minutes: int, each: Any = None) -> list[int]:
    """The minutes at which the chat heard something."""
    start, heard = h.clock.now(), []
    for minute in range(minutes):
        before = len(chat.sent)
        if each is not None:
            await each(minute)
        await _all_timers(h)
        heard += [minute] * (len(chat.sent) - before)
        h.clock.advance(60)
    assert h.clock.now() == start + minutes * 60
    return heard


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["notify", "auto"])
async def test_three_spent_accounts_do_not_flood_a_chat(
    h: Harness, chat: Any, monkeypatch: pytest.MonkeyPatch, mode: str,
) -> None:
    """The first flood: 13 panes within a quarter of a minute."""
    accounts, panes = await _three_spent(h, chat, mode)
    names = {slot: (f"A{n}", False) for n, slot in enumerate(accounts)}
    names["__default__"] = ("", True)  # the active one, which a stopped run names too
    monkeypatch.setattr(failover_notice, "chat_name", lambda _app, _agent, slot: names[slot])
    first = panes[4]
    for pane in [first, *panes]:
        h.clock.advance(1)
        await _report(h, pane, 0)
    assert len(h.service.incidents) >= 12 and len(chat.sent) == 1
    [(loc, text)] = chat.sent
    assert loc.thread_id == first  # who said it first
    assert [text.count(f"Claude (A{n}) 額度已用完，") for n in range(3)] == [1, 1, 1]
    assert ("⏸" in text) is (mode == "auto")  # stopped, not only spent
    if mode == "notify":  # each account was told once: the window names it
        assert sorted(e["outgoingSlotId"] for e in _told(h)) == sorted(accounts)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["notify", "auto"])
async def test_panes_that_keep_reporting_do_not_flood_a_chat(h: Harness, chat: Any, mode: str) -> None:
    """The second flood: a report every five minutes for nine hours."""
    _, panes = await _three_spent(h, chat, mode)

    async def report(minute: int) -> None:
        if minute % 5 == 0:
            await _report(h, panes[minute // 5 % 13], minute)

    heard = await _hear(h, chat, 9 * 60, report)
    # One for all three. Without an account to go to they go on, as in 0.2.59.
    assert heard == [0, 15, 135, 255, *([] if mode == "notify" else [375, 495])]
    assert {loc.thread_id for loc, _ in chat.sent} == {panes[0]}


@pytest.mark.asyncio
async def test_a_stopped_run_is_reminded_of_as_in_0_2_59(h: Harness, chat: Any) -> None:
    """"auto" and no account to go to: at once, after 15 minutes, every two hours,
    the end after six; the next reading starts over, for as long as it lasts."""
    spent, other = await _accounts(h)
    _weekly(h, other, 100, 80 * HOUR)
    _pane(h, "p", pin=spent, runs_on=spent)
    chat.bind("p")
    await h.service.set_policy("auto")

    async def read(minute: int) -> None:
        if minute % 5 == 0:
            h.service.observe_usage("claude", spent, _weekly(h, spent, 100, 80 * HOUR))
            await _drain()

    # 0.2.59 told the end at 360 and the new run at 365: ten minutes apart now.
    assert await _hear(h, chat, 720, read) == [0, 15, 135, 255, 360, 370, 380, 500, 620]
    h.headroom_reading("claude", spent)
    h.service.observe_usage("claude", spent, h.usage.account_snapshots["claude"][spent])
    await _drain()
    assert await _hear(h, chat, 720) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["notify", "auto"])
async def test_every_switch_given_up_on_is_told(h: Harness, chat: Any, mode: str) -> None:
    """Missed before: the second one, more than six hours after the first notice."""
    chat.bind("pane-1")
    await h.service.set_policy(mode)
    h.vault.slot_secrets[("codex", "__default__")] = "secret"
    b, end = h.profile("codex", "B"), h.clock.now() + 90 * HOUR
    h.pane(h.session(), "t1", "codex", "pane-1", pin="__default__", auth_scope="codex", workspace="/ws-pane-1")
    gave_up = am.text("zh-TW", "failover_stuck_busy", agent="Codex", panes="「ws-pane-1」")
    for n in range(1, 4):
        h.exhausted_reading("codex", "__default__", resets_in=end - h.clock.now())
        h.headroom_reading("codex", b)
        incident, created = await h.service.report(
            h.report_payload("codex", "pane-1", idempotency_key=f"r{n}", resets_at=iso(end)))
        assert created
        if mode == "notify":
            await h.service.begin_switch({
                "agent_key": "codex", "to_slot_id": b, "expected_current_slot_id": "__default__",
                "expected_epoch": h.service.epoch("codex"), "idempotency_key": f"m{n}", "automatic": False,
                "incident_id": incident.id})
        [tx] = [tx for tx in h.service.transactions.values() if tx.open]
        await h.service.ack({"transaction_id": tx.id, "pane_id": "pane-1", "ready": False, "reason": "busy"})
        h.clock.advance(qf.WAIT_SAFE_MAX_S)
        await h.service.tick(tx.id)
        await _drain()
        assert (tx.state, tx.reason) == ("cancelled", "wait-timeout")
        assert chat.sent[-1][1] == gave_up
        # Its own reminders, and the end.
        assert await _hear(h, chat, 7 * 60) == [120, 240, 360] and not incident.open


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["notify", "auto"])
@pytest.mark.parametrize("hours", [1, 4.5, 5.5])
async def test_an_account_that_runs_out_later_is_told_at_once(
    h: Harness, chat: Any, monkeypatch: pytest.MonkeyPatch, mode: str, hours: float,
) -> None:
    """Missed before: one between the last reminder of the first and its six hours."""
    accounts, _ = await _three_spent(h, chat, mode)
    names = {slot: (f"A{n}", False) for n, slot in enumerate(accounts)}
    names["__default__"] = ("", True)  # the active one, which a stopped run names too
    monkeypatch.setattr(failover_notice, "chat_name", lambda _app, _agent, slot: names[slot])
    for slot in accounts[1:]:
        _weekly(h, slot, 30, 40 * HOUR)
    await _report(h, "p0-0", 0)
    await _hear(h, chat, int(hours * 60))
    before = len(chat.sent)
    assert not any("(A1)" in text for _, text in chat.sent)
    _weekly(h, accounts[1], 100, 40 * HOUR)
    await _report(h, "p1-0", 1)
    assert len(chat.sent) == before + 1 and "Claude (A1) 額度已用完" in chat.sent[-1][1]
    if mode == "notify":  # its own reminders
        assert await _hear(h, chat, 12 * 60) == [15, 135, 255]


@pytest.mark.asyncio
@pytest.mark.parametrize("ends", ["recovered", "switched", "off", "stays"])
async def test_a_notice_held_back_is_told_only_while_it_is_so(h: Harness, chat: Any, ends: str) -> None:
    accounts, _ = await _three_spent(h, chat)
    for slot in accounts[1:]:
        _weekly(h, slot, 30, 40 * HOUR)
    await _report(h, "p0-0", 0)
    h.clock.advance(59)
    _weekly(h, accounts[1], 100, 40 * HOUR)
    await _report(h, "p1-0", 0)
    assert len(chat.sent) == 1
    h.clock.advance(1)
    if ends == "recovered":
        for slot in accounts[:2]:
            h.headroom_reading("claude", slot)
            h.service.observe_usage("claude", slot, h.usage.account_snapshots["claude"][slot])
    elif ends == "switched":
        await h.service.on_manual_switch("claude", accounts[2])
    elif ends == "off":
        await h.service.set_policy("off")
    await _drain()
    assert await _hear(h, chat, 12) == ([9] if ends == "stays" else [])


@pytest.mark.asyncio
async def test_a_chat_reads_only_of_the_accounts_its_own_panes_run_on(h: Harness, env: Env, chat: Any) -> None:  # noqa: F811
    accounts, _ = await _three_spent(h, chat)
    adapter = next(a for a in env.m._adapters.values() if a.account == "bot-token")
    env.store.unbind("p1-0")
    _direct(env, adapter, "p1-0", chat="99")
    await _report(h, "p1-0", 0)
    await _report(h, "p0-0", 0)
    other = [text for loc, text in chat.sent if loc.chat_id == "99"]
    assert len(other) == 1 and "\n" not in other[0] and "(A" not in other[0]


@pytest.mark.asyncio
async def test_a_notice_that_did_not_go_is_not_counted(h: Harness, env: Env, chat: Any) -> None:  # noqa: F811
    await _three_spent(h, chat)
    adapter = next(a for a in env.m._adapters.values() if a.account == "bot-token")
    adapter.fail_sends_after, adapter.fail_times = 0, 1
    await _report(h, "p0-0", 0)
    assert chat.sent == []
    assert await _hear(h, chat, 14) == [10]


@pytest.mark.asyncio
@pytest.mark.parametrize("fails, hears", [(1, [25, 135, 255]), (3, [45, 135, 255]), (4, [135, 255])])
async def test_a_notice_that_did_not_go_is_tried_three_times_more(
    h: Harness, env: Env, chat: Any, fails: int, hears: list[int],  # noqa: F811
) -> None:
    """Ten minutes after it failed, whatever went before."""
    await _three_spent(h, chat)
    adapter = next(a for a in env.m._adapters.values() if a.account == "bot-token")
    await _report(h, "p0-0", 0)
    assert len(chat.sent) == 1

    async def fail(minute: int) -> None:
        if minute == 15:
            adapter.fail_sends_after, adapter.fail_times = len(adapter.sent), fails

    assert await _hear(h, chat, 9 * 60, fail) == hears


async def _codex_switch(h: Harness, mode: str, incident: qf.Incident, b: str, n: int) -> qf.Transaction:
    """The switch under way: the user's own where nothing switches by itself."""
    if mode == "notify":
        await h.service.begin_switch({
            "agent_key": "codex", "to_slot_id": b, "expected_current_slot_id": "__default__",
            "expected_epoch": h.service.epoch("codex"), "idempotency_key": f"m{n}", "automatic": False,
            "incident_id": incident.id})
    for _ in range(500):  # the automatic one reads the accounts on a thread first
        if any(tx.open for tx in h.service.transactions.values()):
            break
        await asyncio.sleep(0.01)
    [tx] = [tx for tx in h.service.transactions.values() if tx.open]
    return tx


async def _codex_spent(h: Harness, chat: Any, mode: str) -> tuple[qf.Incident, str]:
    """The account of pane-1 ran out and there is nowhere to go."""
    chat.bind("pane-1")
    await h.service.set_policy(mode)
    h.vault.slot_secrets[("codex", "__default__")] = "secret"
    b, end = h.profile("codex", "B"), h.clock.now() + 90 * HOUR
    h.pane(h.session(), "t1", "codex", "pane-1", pin="__default__", auth_scope="codex", workspace="/ws-pane-1")
    h.exhausted_reading("codex", "__default__", resets_in=90 * HOUR)
    h.exhausted_reading("codex", b, resets_in=90 * HOUR)
    incident, _ = await h.service.report(h.report_payload("codex", "pane-1", resets_at=iso(end)))
    await _drain()
    return incident, b


async def _back(h: Harness, slot: str) -> None:
    h.headroom_reading("codex", slot)
    h.service.observe_usage("codex", slot, h.usage.account_snapshots["codex"][slot])
    await _drain()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["notify", "auto"])
@pytest.mark.parametrize("minutes", [3, 20, 300])
@pytest.mark.parametrize("ends", ["prepare-timeout", "wait-timeout", "pane-permission-pending"])
async def test_a_switch_is_told_of_when_it_is_given_up_on_whatever_the_reason(
    h: Harness, chat: Any, mode: str, minutes: int, ends: str,
) -> None:
    """Missed before: only the 30 minutes of waiting were. At once, or when the chat
    may hear something again; then as often as for an account that just ran out."""
    incident, b = await _codex_spent(h, chat, mode)
    await _hear(h, chat, minutes)
    await _back(h, b)
    tx = await _codex_switch(h, mode, incident, b, 1)
    before = len(chat.sent)
    if ends == "prepare-timeout":
        h.clock.advance(60)
        await h.service.tick(tx.id)
    elif ends == "wait-timeout":
        await h.service.ack({"transaction_id": tx.id, "pane_id": "pane-1", "ready": False, "reason": "busy"})
        h.clock.advance(qf.WAIT_SAFE_MAX_S)
        await h.service.tick(tx.id)
    else:
        await h.service.ack({"transaction_id": tx.id, "pane_id": "pane-1", "ready": False,
                             "reason": ends.removeprefix("pane-")})
    await _drain()
    assert (tx.state, tx.reason) == ("cancelled", ends) and incident.open
    waits = {("prepare-timeout", 3): 6, ("pane-permission-pending", 3): 7,
             ("prepare-timeout", 20): 4, ("pane-permission-pending", 20): 5}
    first = waits.get((ends, minutes), 0)
    assert len(chat.sent) == before + (first == 0)
    assert await _hear(h, chat, 7 * 60) == [*([first] if first else []), 120, 240, 360]
    assert not incident.open


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["notify", "auto"])
async def test_a_switch_the_user_called_off_is_not_told(h: Harness, chat: Any, mode: str) -> None:
    incident, b = await _codex_spent(h, chat, mode)
    await _hear(h, chat, 20)
    await _back(h, b)
    tx = await _codex_switch(h, mode, incident, b, 1)
    before = len(chat.sent)
    await h.service.cancel(tx.id)
    assert await _hear(h, chat, 5 * 60) == [] and len(chat.sent) == before


@pytest.mark.asyncio
async def test_nobody_is_asked_to_switch_while_a_switch_is_under_way(h: Harness, env: Env, chat: Any) -> None:  # noqa: F811
    """Another CLI's notice held "stopped" back; by the time it may go, it switches."""
    loc = Location("telegram", "bot-token", ME, "pane-1", "me")
    env.m._spent_last[manager_mod._chat_of(loc)] = h.clock.now()
    incident, b = await _codex_spent(h, chat, "auto")
    assert chat.sent == [] and h.service._held_notices["codex"]
    h.clock.advance(180)
    await _back(h, b)
    tx = await _codex_switch(h, "auto", incident, b, 1)
    await h.service.ack({"transaction_id": tx.id, "pane_id": "pane-1", "ready": False, "reason": "busy"})
    assert await _hear(h, chat, 15) == []
    h.clock.advance(qf.WAIT_SAFE_MAX_S)
    await h.service.tick(tx.id)
    await _drain()
    assert [text for _, text in chat.sent] == [
        am.text("zh-TW", "failover_stuck_busy", agent="Codex", panes="「ws-pane-1」")]


@pytest.mark.asyncio
@pytest.mark.parametrize("switching", [True, False])
async def test_a_run_replaced_while_its_notice_waited(h: Harness, chat: Any, switching: bool) -> None:
    """A switch given up on waits to be told; the next account runs out too, and
    the user is already switching to a third."""
    accounts, _ = await _three_spent(h, chat)
    for slot in accounts[1:]:
        _weekly(h, slot, 30, 40 * HOUR)
    await _report(h, "p0-0", 0)
    [old] = [i for i in h.service.incidents.values() if i.open]
    old.transaction_ids.append("gone")
    old.state, old.reason = "notify-stopped", "prepare-timeout"
    h.clock.advance(180)
    h.service._tell_given_up(old, None, h.clock.now())
    await _drain()
    h.clock.advance(120)
    _weekly(h, accounts[1], 100, 40 * HOUR)
    await _report(h, "p1-0", 1)
    [new] = [i for i in h.service.incidents.values() if i.open]
    assert new is not old and old.reason in ("superseded", "chained-exhaustion") and len(chat.sent) == 1
    if switching:
        new.transaction_ids.append("open")
        new.state = "waiting-safe"
    h.clock.advance(300)
    await _all_timers(h)
    assert len(chat.sent) == (1 if switching else 2)
    if switching:  # and once that is given up on as well, it is told at once
        new.state, new.reason = "notify-stopped", "prepare-timeout"
        h.service._given_up[new.id] = "open"
        await h.service._broadcast_changed()
        await _drain()
        assert len(chat.sent) == 2 and am.text("zh-TW", "failover_reason_prepare_timeout") in chat.sent[-1][1]


@pytest.mark.asyncio
@pytest.mark.parametrize("answered", [True, False])
async def test_a_pane_left_behind_is_told_of_again_when_that_did_not_go(
    h: Harness, env: Env, chat: Any, answered: bool,  # noqa: F811
) -> None:
    chat.bind("pane-1")
    _, tx, *_ = await _held_after_commit(h)
    await _drain()
    before = len(chat.sent)
    adapter = next(a for a in env.m._adapters.values() if a.account == "bot-token")
    adapter.fail_sends_after, adapter.fail_times = len(adapter.sent), 1
    h.clock.advance(qf.DEFERRED_WAIT_S)
    await h.service.tick(f"deferred:{tx.id}:pane-1")
    await _drain()
    assert len(chat.sent) == before and h.service._held_notices["claude"]
    if answered:
        tx.deferred_panes["pane-1"]["follow"] = "current"
    h.clock.advance(qf.SPENT_NOTICE_GAP_S)
    await h.service._on_timer("held:claude")
    await _drain()
    assert len(chat.sent) == before + (not answered)


def _waits_for(h: Harness, incident: qf.Incident, pane_id: str, *, given_up: bool = False) -> bool:
    """Whether a waiting notice that names this pane may still be told."""
    now = h.clock.now()
    said = {"incident": incident, "epoch": h.service.epoch("claude"), "policy": h.service.policy_mode(),
            "event": {"final": False, "givenUpAt": now if given_up else None, "blockedPane": {"paneId": pane_id}}}
    return h.service._still_so(said, incident.outgoing_slot_id, now)


@pytest.mark.asyncio
@pytest.mark.parametrize("given_up", [True, False])
async def test_a_pane_that_held_back_a_cancelled_switch_is_not_one_left_behind(h: Harness, given_up: bool) -> None:
    """The next switch is under way: nobody is told that it stands still for that pane."""
    incident, tx, *_ = await _claude_restart_incident(h, panes=2)
    await h.service.ack(_prompt(tx.id, "pane-1"))
    assert "pane-1" in tx.deferred_panes and not tx.swapped
    await h.service.cancel(tx.id, "prepare-timeout")
    await _drain()
    assert incident.state == "notify-stopped" and not tx.deferred_panes["pane-1"].get("follow")
    incident.state = "waiting-safe"
    assert not _waits_for(h, incident, "pane-1", given_up=given_up)


@pytest.mark.asyncio
async def test_a_pane_left_behind_and_closed_since_is_not_told_of(h: Harness) -> None:
    incident, tx, _, s = await _held_after_commit(h)
    assert _waits_for(h, incident, "pane-1") and not _waits_for(h, incident, "pane-1", given_up=True)
    s.terminals.registry[tx.deferred_panes["pane-1"]["termId"]].closed = True  # type: ignore[attr-defined]
    assert not _waits_for(h, incident, "pane-1")


@pytest.mark.asyncio
async def test_a_chat_that_heard_enough_still_hears_that_a_switch_was_given_up_on(env: Env, chat: Any) -> None:  # noqa: F811
    """Even where all it has left is an account it was told of often enough."""
    chat.bind("p0")
    env.m._spent_count[(("telegram", "bot-token", ME), "A:1")] = qf.SPENT_REMINDERS_MAX + 1
    stuck = {"agent_key": "claude", "pane_ids": ["p0"], "minutes": 0, "expires_in": "6h00m", "final": False,
             "reason": "prepare-timeout", "capped": True, "spent_round": "B:2",
             "accounts": [{"label": "A", "builtin": False, "resets_at": "", "pane_ids": ["p0"], "round": "A:1"}]}
    assert await env.m.notify_failover_stuck(**stuck, at=0.0) == 0
    assert await env.m.notify_failover_stuck(**stuck, at=0.0, given_up_at=0.0) == 1


@pytest.mark.asyncio
async def test_a_switch_the_user_called_off_starts_no_new_round(h: Harness, chat: Any) -> None:
    incident, b = await _codex_spent(h, chat, "notify")
    assert await _hear(h, chat, 5 * 60) == [15, 135, 255]
    before = h.service._round("codex", "__default__")
    await _back(h, b)
    tx = await _codex_switch(h, "notify", incident, b, 1)
    await h.service.cancel(tx.id)
    await _drain()
    assert incident.reason == "user-cancelled" and h.service._round("codex", "__default__") == before


@pytest.mark.asyncio
async def test_a_switch_in_another_pool_of_the_same_cli_changes_nothing(h: Harness) -> None:
    """A CLI with a pool per provider: what waits goes by the run of its own pool."""
    now = h.clock.now()

    def run(pool: str, slot: str, state: str) -> qf.Incident:
        incident = qf.Incident(agent_key="codex", auth_scope=pool, outgoing_slot_id=slot, epoch=0, now=now,
                               trusted=True, attribution="", resets_at=None, window_kind=None, auto_allowed=True)
        incident.state = state
        h.service.incidents[incident.id] = incident
        h.service._note_told(incident, now)
        return incident

    stopped, switching = run("codex:one", "A", "notify-stopped"), run("codex:two", "B", "waiting-safe")

    def waits(incident: qf.Incident) -> bool:
        said = {"incident": incident, "event": {"final": False, "givenUpAt": None, "blockedPane": None},
                "epoch": h.service.epoch("codex"), "policy": h.service.policy_mode()}
        return h.service._still_so(said, incident.outgoing_slot_id, now)

    assert waits(stopped) and not waits(switching)


@pytest.mark.asyncio
async def test_a_chat_hears_four_times_of_an_account_whatever_the_others_do(
    h: Harness, env: Env, chat: Any, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    accounts, panes = await _three_spent(h, chat)
    names = {slot: (f"A{n}", False) for n, slot in enumerate(accounts)}
    monkeypatch.setattr(failover_notice, "chat_name", lambda _app, _agent, slot: names.get(slot, (slot, False)))
    adapter = next(a for a in env.m._adapters.values() if a.account == "bot-token")
    for pane in panes:
        if pane[1] != "0":
            env.store.unbind(pane)
    for n in (1, 2):  # the panes of each account have a chat of their own
        _direct(env, adapter, f"p{n}-0", chat=str(90 + n))
    for slot in accounts[1:]:
        _weekly(h, slot, 30, 40 * HOUR)

    async def run_out(minute: int) -> None:
        for n, at in enumerate((0, 60, 150)):
            if minute == at:
                _weekly(h, accounts[n], 100, 40 * HOUR)
                await _report(h, f"p{n}-0", n)

    start = h.clock.now()
    heard: dict[str, list[int]] = {}
    for minute in range(12 * 60):
        before = len(chat.sent)
        await run_out(minute)
        await _all_timers(h)
        for loc, _ in chat.sent[before:]:
            heard.setdefault(loc.chat_id, []).append(round((h.clock.now() - start) / 60))
        h.clock.advance(60)
    assert heard == {ME: [0, 15, 75, 165], "91": [60, 75, 165, 285], "92": [150, 165, 285, 405]}


@pytest.mark.asyncio
async def test_an_account_a_chat_heard_enough_of_does_not_silence_another(
    h: Harness, chat: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    accounts, _ = await _three_spent(h, chat)
    names = {slot: (f"A{n}", False) for n, slot in enumerate(accounts)}
    monkeypatch.setattr(failover_notice, "chat_name", lambda _app, _agent, slot: names[slot])
    for slot in accounts[1:]:
        _weekly(h, slot, 30, 40 * HOUR)
    await _report(h, "p0-0", 0)
    assert await _hear(h, chat, 300) == [15, 135, 255]
    _weekly(h, accounts[1], 100, 40 * HOUR)
    await _report(h, "p1-0", 1)
    await _hear(h, chat, 12 * 60)
    assert [("(A0)" in text, "(A1)" in text) for _, text in chat.sent[4:]] == [(False, True)] * 4


@pytest.mark.asyncio
async def test_after_the_last_reminder_a_switch_is_still_told_of(h: Harness, env: Env, chat: Any) -> None:  # noqa: F811
    incident, b = await _codex_spent(h, chat, "notify")
    assert await _hear(h, chat, 10 * 60) == [15, 135, 255]
    assert await env.m.notify_failover_switch(
        agent_key="codex", pane_ids=["pane-1"], from_id="__default__", from_label="A", from_builtin=False,
        to_id=b, to_label="B", to_builtin=False, needs_login=False) == 1
    await _back(h, b)
    for n in range(1, 4):  # every one of them
        tx = await _codex_switch(h, "notify", incident, b, n)
        before = len(chat.sent)
        h.clock.advance(11 * 60)
        await h.service.tick(tx.id)
        await _drain()
        assert tx.reason == "prepare-timeout" and len(chat.sent) == before + 1
        assert am.text("zh-TW", "failover_reason_prepare_timeout") in chat.sent[-1][1]
        await h.service._broadcast_changed()  # not once more for the same one
        await _drain()
        assert len(chat.sent) == before + 1
    tx = await _codex_switch(h, "notify", incident, b, 9)
    before = len(chat.sent)
    await h.service.ack(_ready(tx.id, "pane-1", "sess-1"))
    assert tx.state == "committed"
    assert await _hear(h, chat, 60) == [] and len(chat.sent) == before


@pytest.mark.asyncio
async def test_a_switch_given_up_on_waits_ten_minutes_at_most(env: Env, chat: Any) -> None:  # noqa: F811
    """Two CLIs share what a chat may hear."""
    chat.bind("p0", "p1")
    stuck = {"minutes": 0, "expires_in": "6h00m", "final": False}
    other = {**stuck, "agent_key": "claude", "pane_ids": ["p0"], "reason": "no-candidate"}
    gave_up = {**stuck, "agent_key": "codex", "pane_ids": ["p1"], "reason": "prepare-timeout", "given_up_at": 240.0}
    assert await env.m.notify_failover_stuck(**other, at=0.0) == 1
    assert await env.m.notify_failover_stuck(**gave_up, at=240.0) == 0
    assert env.m.spent_notice_wait("codex", 240.0) == 360.0
    assert await env.m.notify_failover_stuck(**other, at=600.0) == 1
    assert await env.m.notify_failover_stuck(**gave_up, at=600.0, held=True) == 0
    assert env.m.spent_notice_wait("codex", 600.0) == 240.0
    assert await env.m.notify_failover_stuck(**gave_up, at=840.0, held=True) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("fires", ["claude", "codex"])
async def test_a_switch_given_up_on_goes_before_another_cli_s_notice(
    h: Harness, env: Env, chat: Any, fires: str,  # noqa: F811
) -> None:
    loc = Location("telegram", "bot-token", ME, "pane-1", "me")
    incident, b = await _codex_spent(h, chat, "notify")
    await _hear(h, chat, 30)
    await _back(h, b)
    tx = await _codex_switch(h, "notify", incident, b, 1)
    env.m._spent_last[manager_mod._chat_of(loc)] = h.clock.now() + 60
    h.clock.advance(60)
    await h.service.tick(tx.id)
    spent, _ = await _accounts(h)
    await h.service.set_policy("notify")
    _pane(h, "c", pin=spent, runs_on=spent)
    chat.bind("pane-1", "c")
    h.service.observe_usage("claude", spent, _weekly(h, spent, 100, 40 * HOUR))
    await _drain()
    before = len(chat.sent)
    assert h.service._held_notices["codex"] and h.service._held_notices["claude"]
    h.clock.advance(600)
    await h.service._on_timer(f"held:{fires}")
    await _drain()
    assert [("Codex" in text) for _, text in chat.sent[before:]] == [True]
    h.clock.advance(600)
    await h.service._on_timer("held:claude")
    await _drain()
    assert [("Codex" in text) for _, text in chat.sent[before:]] == [True, False]


@pytest.mark.asyncio
async def test_the_end_of_a_run_is_told_though_its_switch_still_waited(h: Harness, env: Env, chat: Any) -> None:  # noqa: F811
    """Given up on and over within the ten minutes a chat waits: the end is what it hears."""
    loc = Location("telegram", "bot-token", ME, "pane-1", "me")
    incident, b = await _codex_spent(h, chat, "notify")
    await _hear(h, chat, 30)
    await _back(h, b)
    tx = await _codex_switch(h, "notify", incident, b, 1)
    env.m._spent_last[manager_mod._chat_of(loc)] = h.clock.now() + 60
    h.clock.advance(60)
    await h.service.tick(tx.id)
    await _drain()
    before = len(chat.sent)
    assert h.service._held_notices["codex"]
    h.service._notify_stuck(incident, "expired", h.clock.now(), final=True)
    h.service._close_incident(incident, "notify-stopped", "expired", h.clock.now())
    await _drain()
    assert len(chat.sent) == before
    h.clock.advance(600)
    await h.service._on_timer("held:codex")
    await _drain()
    [(_, text)] = chat.sent[before:]
    assert text == am.text("zh-TW", "failover_stuck_expired", agent="Codex")


@pytest.mark.asyncio
async def test_what_did_not_go_goes_with_the_next_news(h: Harness, env: Env, chat: Any) -> None:  # noqa: F811
    """A switch given up on, not delivered; another account runs out before the next try."""
    accounts, _ = await _three_spent(h, chat)
    for slot in accounts[1:]:
        _weekly(h, slot, 30, 40 * HOUR)
    await _report(h, "p0-0", 0)
    await _hear(h, chat, 30)
    [incident] = [i for i in h.service.incidents.values() if i.open]
    incident.transaction_ids.append("gone")
    incident.state, incident.reason = "notify-stopped", "prepare-timeout"
    adapter = next(a for a in env.m._adapters.values() if a.account == "bot-token")
    adapter.fail_sends_after, adapter.fail_times = len(adapter.sent), 1
    h.service._tell_given_up(incident, None, h.clock.now())
    await _drain()
    before = len(chat.sent)
    h.clock.advance(180)
    _weekly(h, accounts[1], 100, 40 * HOUR)
    await _report(h, "p1-0", 1)
    [(_, text)] = chat.sent[before:]
    assert am.text("zh-TW", "failover_reason_prepare_timeout") in text and text.count("額度已用完") == 2
    assert await _hear(h, chat, 11) == []


@pytest.mark.asyncio
async def test_a_pane_to_act_on_is_named_in_its_own_topic(env: Env, chat: Any) -> None:  # noqa: F811
    """Once for the chat, and not held back by what it heard of the accounts."""
    chat.bind("a", "b", "c")
    stuck = {"agent_key": "claude", "pane_ids": ["a", "b", "c"], "minutes": 15, "expires_in": "5h45m",
             "final": False, "at": 1.0, "first_pane": "a"}
    assert await env.m.notify_failover_stuck(**stuck, reason="no-candidate") == 1
    blocked = {"paneId": "b", "workspacePath": "/w/b", "reason": "permission-pending"}
    assert await env.m.notify_failover_stuck(**stuck, reason="pane-permission-pending", blocked_pane=blocked) == 1
    assert [loc.thread_id for loc, _ in chat.sent] == ["a", "b"]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["auto", "notify"])
async def test_a_switch_given_up_on_is_told_at_once_with_the_panes_it_waited_for(
    h: Harness, chat: Any, mode: str,
) -> None:
    """12-24 05:09: cancelled after 30 minutes; the first word of it came 15 minutes later."""
    s = h.session()
    chat.bind("pane-1", "pane-2")
    if mode == "auto":
        incident, tx, _ = await _codex_incident(h, panes=[(s, "t1", "pane-1"), (s, "t2", "pane-2")])
        said = 0
    else:
        h.vault.slot_secrets[("codex", "__default__")] = "secret"
        b = h.profile("codex", "B")
        for n in ("1", "2"):
            h.pane(s, f"t{n}", "codex", f"pane-{n}", pin="__default__", auth_scope="codex", workspace=f"/ws-pane-{n}")
        h.exhausted_reading("codex", "__default__")
        incident, _ = await h.service.report(h.report_payload("codex", "pane-1"))
        await _drain()
        said = len(chat.sent)  # that the account ran out
        assert said == 1
        tx = await h.service.begin_switch({
            "agent_key": "codex", "to_slot_id": b, "expected_current_slot_id": "__default__",
            "expected_epoch": 0, "idempotency_key": "m", "automatic": False, "incident_id": incident.id,
        })
        incident = h.service.incidents[tx.incident_id]
    await h.service.ack(_ready(tx.id, "pane-2", "sess-2"))
    await h.service.ack({"transaction_id": tx.id, "pane_id": "pane-1", "ready": False, "reason": "busy"})
    await _drain()
    assert len(chat.sent) == said
    h.clock.advance(qf.WAIT_SAFE_MAX_S)
    await h.service.tick(tx.id)
    await _drain()
    assert (tx.state, tx.reason) == ("cancelled", "wait-timeout") and h.vault.switch_calls == []
    assert [text for _, text in chat.sent[said:]] == [
        am.text("zh-TW", "failover_stuck_busy", agent="Codex", panes="「ws-pane-1」")]
    # That was the first word of it: no reminder 15 minutes on.
    await _tick(h, incident, qf.STUCK_REMIND_S)
    assert len(chat.sent) == said + 1 and incident.open


@pytest.mark.asyncio
@pytest.mark.parametrize("named", [
    {"reason": "wait-timeout", "busyPanes": [{"paneId": "a", "workspacePath": "/w/secret-project"}]},
    {"reason": "pane-permission-pending",
     "blockedPane": {"paneId": "a", "workspacePath": "/w/secret-project", "reason": "permission-pending"}},
])
@pytest.mark.parametrize("bound, reads_name", [("a", True), ("same-account", True), ("other-account", False)])
async def test_a_chat_of_another_account_does_not_read_a_pane_s_name(
    chat: Any, monkeypatch: pytest.MonkeyPatch, named: dict[str, Any], bound: str, reads_name: bool,
) -> None:
    monkeypatch.setattr(failover_notice, "chat_name", lambda _app, _agent, slot: (slot, False))
    chat.bind(bound)
    await failover_notice.on_stuck({
        "agentKey": "claude", "outgoingSlotId": "A", "paneIds": ["a"], "stoppedForSec": 900,
        "about": ["A", "B"], "at": 1.0, "firstPaneId": "a", **named,
        "accounts": [{"slotId": "A", "resetsAt": None, "paneIds": ["a", "same-account"], "told": True},
                     {"slotId": "B", "resetsAt": None, "paneIds": ["other-account"], "told": True}]})
    assert len(chat.sent) == 1 and ("secret-project" in chat.sent[0][1]) is reads_name


@pytest.mark.asyncio
async def test_a_long_list_of_busy_panes_is_cut(env: Env, chat: Any) -> None:  # noqa: F811
    chat.bind("p0")
    await env.m.notify_failover_stuck(
        agent_key="claude", pane_ids=["p0"], minutes=0, expires_in="6h00m", final=False, reason="wait-timeout",
        busy_panes=[{"paneId": f"p{n}", "workspacePath": f"/w/f{n}"} for n in range(5)])
    assert "「f0」、「f1」、「f2」 +2" in chat.sent[0][1]


@pytest.mark.asyncio
async def test_one_notice_in_ten_minutes_whatever_the_cli(env: Env, chat: Any) -> None:  # noqa: F811
    chat.bind("p0", "p1")
    stuck = {"minutes": 0, "expires_in": "6h00m", "final": False, "reason": "no-candidate"}
    assert await env.m.notify_failover_stuck(**stuck, agent_key="claude", pane_ids=["p0"], at=0.0) == 1
    assert await env.m.notify_failover_stuck(**stuck, agent_key="codex", pane_ids=["p1"], at=599.0) == 0
    assert env.m.spent_notice_wait("codex", 599.0) == 1.0 and env.m.spent_notice_wait("claude", 599.0) is None
    assert await env.m.notify_failover_stuck(**stuck, agent_key="codex", pane_ids=["p1"], at=600.0, held=True) == 1
    assert env.m.spent_notice_wait("codex", 600.0) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("held", [False, True])
@pytest.mark.parametrize("on", [True, False])
async def test_a_notice_is_masked_by_the_guard_switch(
    env: Env, chat: Any, tmp_path: Path, on: bool, held: bool,  # noqa: F811
) -> None:
    store = GuardStore(Database(tmp_path / "guard.db"))
    store.set_enabled(on)
    runtime.set_store_for_test(store)
    try:
        chat.bind("p0")
        key = _key()
        stuck = {"agent_key": "claude", "pane_ids": ["p0"], "minutes": 0, "expires_in": "6h00m", "final": False,
                 "reason": "wait-timeout", "busy_panes": [{"paneId": "p0", "workspacePath": f"/w/{key}"}]}
        if held:
            env.m._spent_last[("telegram", "bot-token", ME)] = 0.0
            assert await env.m.notify_failover_stuck(**stuck, at=60.0) == 0
        assert await env.m.notify_failover_stuck(**stuck, at=600.0, held=held) == 1
        assert (key in chat.sent[0][1]) is not on
    finally:
        runtime.set_store_for_test(None)


@pytest.mark.asyncio
@pytest.mark.parametrize("platform", sorted(TEXT_LIMITS))
async def test_every_chat_is_told_how_to_switch_there_in_one_message(env: Env, platform: str) -> None:  # noqa: F811
    env.store.unbind("pane-1")
    adapter = env.m._adapters[(platform, "default")] = type(env.tg)(platform, "t")
    env.store.remember_chat(platform, _bot_key(adapter), ME, "me", "direct", False, 1)
    env.store.bind("p0", Location(platform, "default", ME, "", "me"), verbosity="full")
    assert await env.m.notify_failover_stuck(
        agent_key="claude", pane_ids=["p0"], minutes=0, expires_in="6h00m", final=False, reason="wait-timeout",
        busy_panes=[{"paneId": "p0", "workspacePath": "/w/後端"}, {"paneId": "p1", "workspacePath": "/w/測試"}]) == 1
    [(_, text)] = adapter.sent
    print(f"--- {platform}\n{text}")
    said, does = text.split("\n\n")
    assert said.startswith("⏸ Claude 額度用完，還沒換帳號：等了 30 分鐘，分格「後端」、「測試」看起來還在忙。")
    assert does == "切換會重開這些分格，對話會接回，進行中的動作會中斷。"
    if platform == "telegram":
        assert "你可以直接在這裡切換帳號，" in said and am.OPEN_CALLBACK in str(adapter.buttons[text])
    else:
        assert f"你可以在這裡傳 {'account' if platform == 'mattermost' else '/account'} 切換帳號，" in said
    chunks = chunk_discord(text) if platform == "discord" else chunk_text(text, TEXT_LIMITS[platform])
    assert chunks == [text]


@pytest.mark.asyncio
async def test_a_pane_s_unproven_word_names_no_account(h: Harness) -> None:
    spent, _ = await _accounts(h)
    await h.service.set_policy("auto")
    incident = SimpleNamespace(agent_key="claude", outgoing_slot_id=spent, resets_at=None, trusted=False, panes={"p": "/w"})
    assert h.service._note_told(incident, h.clock.now())
    assert h.service._spent_accounts(incident, h.clock.now()) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("since", ["recovered", "switched", "hours"])
async def test_a_later_running_out_is_news(h: Harness, chat: Any, since: str) -> None:
    accounts, _ = await _three_spent(h, chat)
    first = accounts[0]
    await _report(h, "p0-0", 0)
    h.clock.advance(qf.SPENT_NOTICE_GAP_S)
    if since == "recovered":
        h.headroom_reading("claude", first)
        h.service.observe_usage("claude", first, h.usage.account_snapshots["claude"][first])
        await _drain()
        h.clock.advance(60)
        _weekly(h, first, 100, 40 * HOUR)
        await _report(h, "p0-1", 1)
    elif since == "switched":
        await h.service.on_manual_switch("claude", accounts[1])
        await _report(h, "p1-0", 1)
    else:
        h.clock.advance(7 * HOUR)
        await _report(h, "p1-0", 1)
    assert len(chat.sent) == 2


@pytest.mark.asyncio
async def test_a_chat_that_heard_nothing_is_not_held_back(h: Harness, env: Env, chat: Any) -> None:  # noqa: F811
    await _three_spent(h, chat)
    adapter = next(a for a in env.m._adapters.values() if a.account == "bot-token")
    _direct(env, adapter, "p1-0", chat="99")
    await _report(h, "p0-0", 0)
    await _report(h, "p1-0", 0)
    assert [loc.chat_id for loc, _ in chat.sent] == [ME, "99"]
