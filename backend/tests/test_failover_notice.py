"""An automatic quota switch is recorded in account_switch_log and handed to the chats
(plan agent-0-2-42_3f728e P3). quota_failover only tells its commit listeners; a listener
cannot hold or fail the switch. Fake store, fake manager, temporary database."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import failover_notice, quota_failover
from agent_team_backend.account_switch_log import AccountSwitchLog
from agent_team_backend.db import Database


class Profiles:
    def list(self) -> dict[str, Any]:
        return {"defaultNames": {"claude": "Home"}}

    def get(self, profile_id: str) -> dict[str, Any] | None:
        return {"p-b": {"name": "Work"}, "p-5": {"name": "Account 5"}}.get(profile_id)


class Vault:
    """The display identity of each slot, as credential_vault.identity reads it."""

    def __init__(self) -> None:
        self.emails: dict[str, str] = {}

    def identity(self, agent_key: str, slot_id: str | None = None) -> dict[str, Any]:
        email = self.emails.get(slot_id or "")
        return {"email": email, "signedIn": True} if email else {"email": None, "signedIn": False}


class Manager:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def notify_failover_switch(self, **kw: Any) -> int:
        self.calls.append(kw)
        return 1

    async def notify_failover_stuck(self, **kw: Any) -> int:
        self.calls.append(kw)
        return 1

    async def notify_on_key(self, **kw: Any) -> int:
        self.calls.append({**kw, "told": set(kw["told"])})
        kw["told"].add("chat")
        return 1

    def spent_notice_wait(self, agent_key: str, at: float) -> float | None:
        return 60.0


@pytest.fixture
def wired(tmp_path, monkeypatch):
    from agent_team_backend import app
    from agent_team_backend import channels

    db = Database(tmp_path / "navide.db")
    log = AccountSwitchLog(db)
    manager = Manager()
    vault = Vault()
    monkeypatch.setattr(app, "account_switch_log", log, raising=False)
    monkeypatch.setattr(app, "cli_profiles_store", Profiles(), raising=False)
    monkeypatch.setattr(app, "credential_vault", vault, raising=False)
    monkeypatch.setattr(channels, "get_manager", lambda: manager)
    manager.vault = vault
    yield log, manager
    db.close()


def _event(**kw: Any) -> dict[str, Any]:
    e = {"transactionId": "tx1", "agentKey": "claude", "fromSlotId": "__default__", "toSlotId": "p-b",
         "automatic": True, "state": "committed", "needsLogin": False, "paneIds": ["pane-1"]}
    e.update(kw)
    return e


async def test_an_automatic_switch_is_recorded_and_told(wired) -> None:
    log, manager = wired
    await failover_notice.on_commit(_event())
    [row] = log.list_recent()
    assert row["source"] == "failover" and row["requester"] == "quota-failover"
    assert row["status"] == "switched" and row["code"] is None
    assert (row["from_profile_id"], row["from_name"]) == ("__default__", "Home")
    assert (row["to_profile_id"], row["to_name"]) == ("p-b", "Work")
    assert row["reason"] == "quota ran out on Home"
    assert manager.calls == [{"agent_key": "claude", "pane_ids": ["pane-1"], "from_id": "__default__",
                              "from_label": "Home", "from_builtin": False, "to_id": "p-b", "to_label": "Work",
                              "to_builtin": False, "needs_login": False}]


async def test_the_chat_names_accounts_as_the_desktop_switcher_does(wired, monkeypatch) -> None:
    # 2026-11-21: the notice said "from Default to Account 5". The chat now gets the header
    # chip's name (alias, else the email's local part, else the given name) and is told
    # when the built-in Default has none; the audit row keeps the given names.
    from agent_team_backend import app

    log, manager = wired
    monkeypatch.setattr(app, "cli_profiles_store", SimpleNamespace(
        list=lambda: {"defaultNames": {}}, get=Profiles().get), raising=False)
    manager.vault.emails["p-5"] = "second.user" + "@example.com"
    await failover_notice.on_commit(_event(toSlotId="p-5"))
    [call] = manager.calls
    assert (call["from_label"], call["from_builtin"]) == ("Default", True)
    assert (call["to_label"], call["to_builtin"]) == ("second.user", False)
    [row] = log.list_recent()
    assert (row["from_name"], row["to_name"]) == ("Default", "Account 5")
    assert "@" not in repr(manager.calls)


async def test_a_switch_the_user_started_is_left_out(wired) -> None:
    log, manager = wired
    await failover_notice.on_commit(_event(automatic=False))
    assert log.list_recent() == [] and manager.calls == []


async def test_a_partial_switch_and_a_sign_in_gap_say_so(wired) -> None:
    log, manager = wired
    await failover_notice.on_commit(_event(state="partial", needsLogin=True))
    [row] = log.list_recent()
    assert row["status"] == "partial" and row["code"] == "target-needs-login"
    assert manager.calls[0]["needs_login"] is True


@pytest.mark.parametrize("needs_login", [False, True])
async def test_a_switch_to_an_api_key_is_told_as_one(wired, monkeypatch, needs_login: bool) -> None:
    from agent_team_backend import app

    _, manager = wired
    monkeypatch.setattr(app, "cli_profiles_store", SimpleNamespace(
        list=lambda: {"defaultNames": {}}, get=lambda _id: {"name": "My key", "authKind": "api-key"}), raising=False)
    await failover_notice.on_commit(_event(agentKey="codex", needsLogin=needs_login))
    assert manager.calls[0].get("on_key", False) is not needs_login


async def test_panes_moved_to_an_api_key_are_told_once_until_a_subscription_takes_them(wired, monkeypatch) -> None:
    _, manager = wired
    monkeypatch.setattr(failover_notice, "_told_on_key", {})
    run = SimpleNamespace(id="i1", agent_key="claude")
    for paid in (True, True, False, True):
        failover_notice.panes_moved(run, ["pane-1"], paid=paid)
        await asyncio.sleep(0)
    # The chats that heard it are handed back, so that they are passed over.
    assert [c["told"] for c in manager.calls] == [set(), {"chat"}, set()]
    assert {(c["agent_key"], *c["pane_ids"]) for c in manager.calls} == {("claude", "pane-1")}


async def test_a_key_notice_that_fails_or_has_no_channels_does_not_reach_the_move(wired, monkeypatch) -> None:
    from agent_team_backend import channels

    _, manager = wired

    async def broken(**_kw: Any) -> int:
        raise RuntimeError("no chat")

    monkeypatch.setattr(manager, "notify_on_key", broken)
    run = SimpleNamespace(id="i2", agent_key="claude")
    failover_notice.panes_moved(run, ["pane-1"], paid=True)
    await asyncio.sleep(0)
    monkeypatch.setattr(channels, "get_manager", lambda: None)
    failover_notice.panes_moved(run, ["pane-1"], paid=True)


async def test_no_channels_still_records(wired, monkeypatch) -> None:
    from agent_team_backend import channels

    log, _ = wired
    monkeypatch.setattr(channels, "get_manager", lambda: None)
    await failover_notice.on_commit(_event())
    assert len(log.list_recent()) == 1


async def test_a_stopped_continuation_is_told_to_the_chats(wired) -> None:
    # 2026-11-21: incident 8b0adfc46290 sat in notify-stopped for 20 hours unseen.
    import time

    from agent_team_backend import app

    _, manager = wired
    expires = quota_failover._now_iso(time.time() + 3 * 3600 + 30)
    event = {
        "incidentId": "i1", "agentKey": "claude", "reason": "credential-override", "outgoingSlotId": "p-b",
        "stoppedForSec": 900, "expiresAt": expires, "final": False, "paneIds": ["pane-1"], "at": 5.0,
        "targetSlotId": "p-b", "currentSlotId": "__default__", "allSpent": True, "backAt": expires,
    }
    assert await failover_notice.on_stuck({**event, "about": []}) is None and manager.calls == []
    assert await failover_notice.on_stuck({**event, "about": ["p-b"]}) == 60.0
    assert manager.calls == [{"agent_key": "claude", "pane_ids": ["pane-1"], "reason": "credential-override",
                              "minutes": 15, "expires_in": "3h00m", "final": False,
                              "blocked_pane": None, "held_pane": None, "held_follows": False,
                              "target": failover_notice.chat_name(app, "claude", "p-b"),
                              "current": failover_notice.chat_name(app, "claude", "__default__"),
                              "all_spent": True, "back_at": expires,
                              "key_held": None, "key_held_builtin": False, "key_held_why": "",
                              "busy_panes": [], "own_panes": {"pane-1"},
                              "at": 5.0, "held": False, "accounts": [], "first_pane": "", "spent_round": "",
                              "capped": False, "given_up_at": None, "force": False, "joined": False}]


@pytest.mark.parametrize("unread,named", [
    (["p-b"], "p-b"), (["__default__", "p-b"], "p-b"), (["__default__"], "__default__"),
])
async def test_the_account_whose_unread_quota_kept_the_key_out_is_named(wired, unread: list[str], named: str) -> None:
    from agent_team_backend import app

    _log, manager = wired
    await failover_notice.on_stuck({"agentKey": "claude", "reason": "no-candidate", "paneIds": ["pane-1"],
                                    "about": ["p-b"], "at": 5.0, "heldSlotIds": unread})
    assert manager.calls[0]["key_held"] == failover_notice.chat_name(app, "claude", named)
    assert manager.calls[0]["key_held_builtin"] is (named == "__default__")


@pytest.mark.parametrize("why", ["signing-in", "signed-out", "reads-off"])
async def test_the_chat_is_told_why_the_account_keeps_the_key_out(wired, why: str) -> None:
    _log, manager = wired
    await failover_notice.on_stuck({"agentKey": "claude", "reason": "no-candidate", "paneIds": ["pane-1"],
                                    "about": ["p-b"], "at": 5.0, "heldSlotIds": ["p-b"], "heldWhy": why})
    assert manager.calls[0]["key_held_why"] == why


@pytest.mark.parametrize("agent,where,follows", [
    ("claude", ("p-b", False), True), ("claude", ("p-b", True), False), ("claude", ("", False), False),
    ("codex", ("p-b", False), False),
])
async def test_only_a_pane_known_to_follow_is_told_it_will_move(
    wired, monkeypatch, agent: str, where: tuple[str, bool], follows: bool,
) -> None:
    from agent_team_backend.mcp_server import pane_accounts

    monkeypatch.setattr(pane_accounts, "_account_dir_profile", lambda pane_id: where)
    _, manager = wired
    held = {"paneId": "pane-9", "workspacePath": "/w", "end": "unanswered"}
    await failover_notice.on_stuck({"agentKey": agent, "reason": "x", "final": True, "paneIds": ["pane-1"],
                                    "about": ["p-b"], "at": 5.0, "heldPane": held})
    assert manager.calls[0]["held_pane"] == held and manager.calls[0]["held_follows"] is follows


async def test_the_accounts_of_a_notice_go_by_the_names_the_user_knows(wired) -> None:
    _, manager = wired
    manager.vault.emails["p-5"] = "second.user" + "@example.com"
    await failover_notice.on_stuck({
        "agentKey": "claude", "reason": "no-candidate", "paneIds": ["pane-1"], "firstPaneId": "pane-1",
        "outgoingSlotId": "p-b", "about": ["p-b", "p-5"], "at": 5.0, "accounts": [
            {"slotId": "p-b", "resetsAt": None, "paneIds": ["pane-1"], "told": True},
            {"slotId": "p-5", "resetsAt": "2026-01-02T03:04:00Z", "paneIds": ["pane-2"], "told": True},
            {"slotId": "__default__", "resetsAt": None, "paneIds": ["pane-3"], "told": False},
        ],
    })
    [call] = manager.calls
    # A reminder of both accounts; "read as spent" alone tells nobody.
    assert call["pane_ids"] == ["pane-1", "pane-2"] and call["first_pane"] == "pane-1"
    assert call["at"] == 5.0
    assert [(a["label"], a["resets_at"], a["pane_ids"]) for a in call["accounts"]] == [
        ("Work", "", ["pane-1"]), ("second.user", "2026-01-02T03:04:00Z", ["pane-2"]), ("Home", "", ["pane-3"])]


def _tx(**kw: Any) -> SimpleNamespace:
    tx = SimpleNamespace(id="tx1", agent_key="claude", from_slot_id="__default__", to_slot_id="p-b",
                         automatic=True, state="committed",
                         panes={"pane-2": {"paneId": "pane-2"}}, hot_switched_panes=[{"paneId": "pane-1"}],
                         overridden_panes=[])
    for k, v in kw.items():
        setattr(tx, k, v)
    return tx


async def test_commit_listeners_get_the_event_and_cannot_fail_the_switch() -> None:
    got: list[dict[str, Any]] = []

    async def good(event: dict[str, Any]) -> None:
        got.append(event)

    async def bad(event: dict[str, Any]) -> None:
        raise RuntimeError("listener broke")

    def not_a_coroutine(event: dict[str, Any]) -> None:
        raise RuntimeError("never started")

    removers = [quota_failover.add_commit_listener(f) for f in (bad, not_a_coroutine, good)]
    try:
        svc = quota_failover.QuotaFailoverService.__new__(quota_failover.QuotaFailoverService)
        svc._notify_commit_listeners(_tx(), "ok")  # must not raise
        await asyncio.sleep(0)
        await asyncio.sleep(0)
    finally:
        for remove in removers:
            remove()
    assert got == [{"transactionId": "tx1", "agentKey": "claude", "fromSlotId": "__default__",
                    "toSlotId": "p-b", "automatic": True, "state": "committed", "needsLogin": False,
                    "paneIds": ["pane-1", "pane-2"], "overriddenPaneIds": []}]
    assert quota_failover._commit_listeners == []


def test_install_registers_once_and_uninstall_removes() -> None:
    before = list(quota_failover._commit_listeners)
    failover_notice.install()
    failover_notice.install()
    try:
        assert quota_failover._commit_listeners.count(failover_notice.on_commit) == 1
    finally:
        failover_notice.uninstall()
    assert quota_failover._commit_listeners == before


class Asker(Manager):
    def __init__(self) -> None:
        super().__init__()
        self.asked: list[dict[str, Any]] = []

    async def ask_new_conversation(self, **kw: Any) -> list[str]:
        self.asked.append(kw)
        return ["req-1", "req-2"]


async def test_a_switch_that_starts_new_conversations_is_asked_in_the_chats(wired, monkeypatch) -> None:
    from agent_team_backend import app, change_gate
    from agent_team_backend import channels

    asker = Asker()
    asker.vault = Vault()
    monkeypatch.setattr(channels, "get_manager", lambda: asker)
    answered: list[tuple[str, str]] = []

    class Engine:
        async def confirm(self, tx_id: str) -> None:
            answered.append(("confirm", tx_id))

        async def cancel(self, tx_id: str, reason: str = "user-cancelled") -> None:
            answered.append(("cancel", tx_id))

        async def cancel_confirmation(self, tx_id: str) -> None:
            # Only while still asked: a reject after another side said yes is refused.
            answered.append(("cancel_confirmation", tx_id))

    monkeypatch.setattr(app, "quota_failover", Engine(), raising=False)
    settled: list[tuple[str, str]] = []

    async def settle(request_id: str, status: str, error: str | None = None) -> bool:
        settled.append((request_id, status))
        return True

    monkeypatch.setattr(change_gate, "settle", settle)
    await failover_notice.on_confirmation(_event(agentKey="codex", state="awaiting-confirmation",
                                                 automatic=False, paneIds=["pane-1"]))
    [kw] = asker.asked
    assert (kw["agent_key"], kw["pane_ids"], kw["to_label"]) == ("codex", ["pane-1"], "Work")
    await kw["confirm"]()
    await kw["cancel"]()
    assert answered == [("confirm", "tx1"), ("cancel_confirmation", "tx1")]
    # Answered in the window: the chat cards stop asking.
    await failover_notice.on_confirmation(_event(agentKey="codex", state="preparing", automatic=False))
    assert settled == [("req-1", "completed"), ("req-2", "completed")]
    await failover_notice.on_confirmation(_event(agentKey="codex", state="cancelled", automatic=False))
    assert len(settled) == 2  # nothing left to settle
