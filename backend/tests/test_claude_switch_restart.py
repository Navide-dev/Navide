"""claude account switch, scheme A (plan fb667e): one login per account in its
own config dir; a switch moves no credential, it re-points the following panes
at the target account's dir and restarts them with ``--resume``.

Fake vault, temporary profiles store and database — no real credentials, no
Keychain. Which dir is signed in is the fake's ``claude_signed_in``.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import app, claude_switch_dirs, quota_failover as qf, ws_handlers
from agent_team_backend.credential_vault import DEFAULT_SLOT_ID
from tests.test_quota_failover import CLAUDE_SECRET, Harness, _call, _ready


class Recorder:
    """Every credential-moving vault call a claude switch must no longer make."""

    def __init__(self, vault: Any) -> None:
        self.calls: list[tuple[str, tuple]] = []
        for name in ("switch", "capture", "restore", "harvest_login_home"):
            original = getattr(vault, name, None)

            def wrapped(*args: Any, _name: str = name, _orig: Any = original, **kwargs: Any) -> Any:
                self.calls.append((_name, args))
                return _orig(*args, **kwargs) if _orig is not None else None

            setattr(vault, name, wrapped)


@pytest.fixture()
def h(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Harness:
    harness = Harness(tmp_path, monkeypatch)
    harness.vault._real_home = str(tmp_path / "home")  # type: ignore[attr-defined]
    harness.vault.claude_config_dir = lambda slot: (  # type: ignore[attr-defined]
        tmp_path / "home" / ".claude" if slot == DEFAULT_SLOT_ID else tmp_path / "accounts" / slot
    )
    harness.signed = {DEFAULT_SLOT_ID}  # type: ignore[attr-defined]
    harness.vault.claude_signed_in = lambda slot: slot in harness.signed  # type: ignore[attr-defined]
    harness.recorder = Recorder(harness.vault)  # type: ignore[attr-defined]
    monkeypatch.setattr(ws_handlers, "_switch_history", {})
    return harness


def _account(h: Harness, name: str = "B", *, signed_in: bool = True) -> str:
    h.vault.slot_secrets[("claude", DEFAULT_SLOT_ID)] = CLAUDE_SECRET
    slot = h.profile("claude", name, secret=CLAUDE_SECRET)
    if signed_in:
        h.signed.add(slot)  # type: ignore[attr-defined]
    return slot


def _moves(h: Harness) -> list[tuple[str, tuple]]:
    return h.recorder.calls  # type: ignore[attr-defined]


def test_claude_declares_a_restart_switch_on_the_real_registry() -> None:
    cap = qf.capability("claude")
    assert cap["supported"] is True and cap["switchMode"] == "restart"
    assert "claude" in qf.CONFIG_DIR_SWITCH_AGENTS
    assert "claude" not in ws_handlers.HOT_SWAP_AGENTS


# ── a. manual cli_profiles.set_default ──────────────────────────────────────

@pytest.mark.asyncio
async def test_manual_switch_moves_no_credential_and_changes_the_default(h: Harness) -> None:
    b = _account(h)
    got = await _call(h.session(), "cli_profiles.set_default", {"agent_key": "claude", "profile_id": b})
    assert got["ok"], got
    assert got["payload"]["needsLogin"] is False and got["payload"]["needsLoginReason"] is None
    assert got["payload"]["adoptedLiveLogin"] is False and got["payload"]["warning"] is None
    assert _moves(h) == [] and h.vault.switch_calls == []
    assert h.store.list()["defaults"]["claude"] == b
    changed = h.events_of("cli_profiles.changed")[-1]["payload"]
    assert changed["forced"] is False


@pytest.mark.asyncio
async def test_a_live_following_pane_needs_force_and_force_restarts_it(h: Harness) -> None:
    b = _account(h)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin=DEFAULT_SLOT_ID, credential_source="vault")
    got = await _call(s, "cli_profiles.set_default", {"agent_key": "claude", "profile_id": b})
    assert not got["ok"] and got["error"]["code"] == "PANES_RUNNING"
    assert got["error"]["details"]["count"] == 1
    assert h.store.list()["defaults"].get("claude") in (None, DEFAULT_SLOT_ID)
    assert _moves(h) == []

    got = await _call(s, "cli_profiles.set_default",
                      {"agent_key": "claude", "profile_id": b, "force": True})
    assert got["ok"], got
    assert h.store.list()["defaults"]["claude"] == b
    assert h.events_of("cli_profiles.changed")[-1]["payload"]["forced"] is True
    assert _moves(h) == []


@pytest.mark.asyncio
async def test_a_pane_fixed_to_its_own_account_dir_does_not_hold_the_switch(h: Harness) -> None:
    b = _account(h)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", credential_source="account-dir")
    got = await _call(s, "cli_profiles.set_default", {"agent_key": "claude", "profile_id": b})
    assert got["ok"], got
    assert h.store.list()["defaults"]["claude"] == b


@pytest.mark.asyncio
async def test_a_target_dir_that_is_not_signed_in_asks_for_a_sign_in(h: Harness) -> None:
    b = _account(h, signed_in=False)
    got = await _call(h.session(), "cli_profiles.set_default", {"agent_key": "claude", "profile_id": b})
    assert got["ok"], got
    assert got["payload"]["needsLogin"] is True and got["payload"]["needsLoginReason"] == "signed-out"
    assert h.store.list()["defaults"]["claude"] == b
    assert _moves(h) == []


@pytest.mark.asyncio
async def test_switching_back_to_default_broadcasts_the_restart_when_the_caller_hangs_up(
    h: Harness, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """0.2.55 VM #30: switch to an account that is not signed in, then back to
    the built-in default, from a client that closes right after the answer.
    The disconnect cancels the handler task; the forced broadcast that makes
    every window restart its panes must still go out, or the pane stays in
    the other account's dir with nothing on screen."""
    import asyncio

    b = _account(h, signed_in=False)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin=DEFAULT_SLOT_ID, credential_source="vault")
    got = await _call(s, "cli_profiles.set_default",
                      {"agent_key": "claude", "profile_id": b, "force": True})
    assert got["ok"] and got["payload"]["needsLogin"] is True
    assert h.store.list()["defaults"]["claude"] == b

    answered = asyncio.Event()
    release = asyncio.Event()
    real_send = s.send_json

    async def send_json(msg: dict) -> None:
        await real_send(msg)
        if msg.get("id") == "m1":
            answered.set()

    async def slow_audit(*args, **kwargs) -> None:
        await release.wait()

    monkeypatch.setattr(s, "send_json", send_json)
    monkeypatch.setattr(ws_handlers, "_audit_manual_switch", slow_audit)
    before = len(h.events_of("cli_profiles.changed"))
    handler = ws_handlers.lookup("cli_profiles.set_default")
    task = asyncio.create_task(handler(
        s, "m1", "cli_profiles.set_default",
        {"agent_key": "claude", "profile_id": None, "force": True},
    ))
    await asyncio.wait_for(answered.wait(), 5)
    task.cancel()  # the client hung up: Session cancels its handler tasks
    with pytest.raises(asyncio.CancelledError):
        await task
    release.set()
    for _ in range(50):
        if len(h.events_of("cli_profiles.changed")) > before:
            break
        await asyncio.sleep(0.01)
    changed = h.events_of("cli_profiles.changed")[before:]
    assert changed, "the forced switch back was never broadcast"
    assert changed[-1]["payload"]["forced"] is True
    assert changed[-1]["payload"]["defaults"].get("claude") in (None, DEFAULT_SLOT_ID)


# ── b. failover transaction ─────────────────────────────────────────────────

async def _auto_incident(h: Harness, b: str) -> tuple[qf.Incident, qf.Transaction, Any]:
    await h.service.set_policy("auto")
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin=DEFAULT_SLOT_ID, auth_scope="claude", workspace="/ws-1")
    h.exhausted_reading("claude", DEFAULT_SLOT_ID)
    h.headroom_reading("claude", b)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1"))
    assert incident.transaction_ids, incident.reason
    return incident, h.service.transactions[incident.transaction_ids[0]], s


@pytest.mark.asyncio
async def test_automatic_failover_restarts_and_commits_without_moving_a_credential(h: Harness) -> None:
    b = _account(h)
    incident, tx, s = await _auto_incident(h, b)
    assert tx.switch_mode == "restart" and tx.restart_strategy == "resume"
    assert tx.state == "preparing"
    prep = [m for m in s.websocket.sent if m["type"] == "quota_failover.prepare"]
    assert len(prep) == 1 and [p["paneId"] for p in prep[0]["payload"]["panes"]] == ["pane-1"]
    assert prep[0]["payload"]["restartStrategy"] == "resume"
    await h.service.ack(_ready(tx.id, "pane-1"))
    assert tx.state == "committed" and tx.swapped, (tx.state, tx.reason, tx.error)
    assert h.vault.switch_calls == [] and _moves(h) == []
    assert h.store.list()["defaults"]["claude"] == b
    assert h.service.epoch("claude") == 1
    commit = h.events_of("quota_failover.commit")
    assert len(commit) == 1 and commit[0]["payload"]["switchMode"] == "restart"
    assert commit[0]["payload"]["restartStrategy"] == "resume"
    assert incident.state == "settling"


@pytest.mark.asyncio
async def test_manual_failover_route_restarts_and_commits_without_moving_a_credential(h: Harness) -> None:
    b = _account(h)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin=DEFAULT_SLOT_ID, auth_scope="claude", workspace="/ws-1")
    tx = await h.service.begin_switch({
        "agent_key": "claude", "to_slot_id": b, "expected_current_slot_id": DEFAULT_SLOT_ID,
        "expected_epoch": 0, "idempotency_key": "m1", "automatic": False,
    })
    assert tx.switch_mode == "restart" and tx.restart_strategy == "resume"
    assert tx.state == "preparing"
    assert [m for m in s.websocket.sent if m["type"] == "quota_failover.prepare"]
    await h.service.ack(_ready(tx.id, "pane-1"))
    assert tx.state == "committed" and tx.swapped, (tx.state, tx.reason, tx.error)
    assert h.vault.switch_calls == [] and _moves(h) == []
    assert h.store.list()["defaults"]["claude"] == b
    commit = h.events_of("quota_failover.commit")
    assert len(commit) == 1 and commit[0]["payload"]["switchMode"] == "restart"


@pytest.mark.asyncio
async def test_automatic_failover_never_ranks_a_signed_out_dir(h: Harness) -> None:
    b = _account(h, signed_in=False)
    await h.service.set_policy("auto")
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin=DEFAULT_SLOT_ID, auth_scope="claude")
    h.exhausted_reading("claude", DEFAULT_SLOT_ID)
    h.headroom_reading("claude", b)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1"))
    assert incident.state == "notify-stopped" and incident.reason == "no-candidate"
    assert incident.transaction_ids == [] and _moves(h) == []


@pytest.mark.asyncio
async def test_automatic_commit_refuses_a_target_dir_signed_out_meanwhile(h: Harness) -> None:
    b = _account(h)
    incident, tx, _ = await _auto_incident(h, b)
    h.signed.discard(b)  # type: ignore[attr-defined]
    await h.service.ack(_ready(tx.id, "pane-1"))
    assert tx.state == "cancelled" and tx.reason == "target-signed-out"
    assert not tx.swapped and h.service.epoch("claude") == 0
    assert h.store.list()["defaults"].get("claude") in (None, DEFAULT_SLOT_ID)
    assert _moves(h) == [] and h.events_of("quota_failover.commit") == []


# ── c. claude_switch_dirs reads the vault's one-login layout ──────────────

@pytest.fixture()
def layout(tmp_path: Path) -> SimpleNamespace:
    from agent_team_backend.credential_vault import CredentialVault

    owners: dict[str, str] = {}
    vault = CredentialVault(
        root=tmp_path / "cli-profiles", real_home=tmp_path / "home",
        security_runner=lambda args, input_text=None: (1, ""), platform="linux",
        home_owner=lambda agent: owners.get(agent, ""),
    )
    (tmp_path / "home" / ".claude").mkdir(parents=True)
    return SimpleNamespace(vault=vault, owners=owners, home=tmp_path / "home" / ".claude")


def test_the_home_owner_runs_on_the_real_claude_dir_without_a_config_dir(layout) -> None:
    v = layout.vault
    assert claude_switch_dirs.config_dir(v, None) == layout.home
    assert claude_switch_dirs.is_home(v, DEFAULT_SLOT_ID)
    env_set, env_remove = claude_switch_dirs.spawn_env(v, DEFAULT_SLOT_ID)
    assert env_set == {} and "CLAUDE_CONFIG_DIR" in env_remove
    assert claude_switch_dirs.signed_in(v, DEFAULT_SLOT_ID) is False


def test_another_owner_moves_default_into_its_own_dir(layout) -> None:
    v = layout.vault
    layout.owners["claude"] = "acct-10"
    assert claude_switch_dirs.is_home(v, "acct-10") and not claude_switch_dirs.is_home(v, DEFAULT_SLOT_ID)
    assert claude_switch_dirs.config_dir(v, "acct-10") == layout.home
    default_dir = claude_switch_dirs.config_dir(v, DEFAULT_SLOT_ID)
    assert default_dir != layout.home
    env_set, _ = claude_switch_dirs.spawn_env(v, DEFAULT_SLOT_ID)
    assert env_set == {"CLAUDE_CONFIG_DIR": str(default_dir)} and default_dir.is_dir()


def test_an_unreadable_login_is_not_signed_in(layout, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(_slot: str | None) -> bool:
        raise OSError("keychain unavailable")

    monkeypatch.setattr(layout.vault, "claude_signed_in", boom)
    assert claude_switch_dirs.signed_in(layout.vault, DEFAULT_SLOT_ID) is False


# ── d. cli_profiles.switch_interrupted ──────────────────────────────────────

@pytest.mark.asyncio
async def test_switch_interrupted_tells_the_chats_of_both_pane_ids(
    h: Harness, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_team_backend import channels

    b = _account(h, "Work")
    told: list[dict[str, Any]] = []

    class Manager:
        async def notify_switch_interrupted(self, **kwargs: Any) -> int:
            told.append(kwargs)
            return 2

    monkeypatch.setattr(channels, "get_manager", lambda: Manager())
    got = await _call(h.session(), "cli_profiles.switch_interrupted", {
        "pane_id": "pane-new", "previous_pane_id": "pane-old", "pane_name": "Builder",
        "agent_key": "claude", "profile_id": b,
    })
    assert got["ok"] and got["payload"] == {"ok": True, "told": 2}
    assert told == [{"pane_ids": ["pane-new", "pane-old"], "pane": "Builder",
                     "to_label": "Work", "to_builtin": False}]


@pytest.mark.asyncio
async def test_switch_interrupted_needs_a_pane_id_and_survives_a_failing_notice(
    h: Harness, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_team_backend import channels

    class Manager:
        async def notify_switch_interrupted(self, **kwargs: Any) -> int:
            raise RuntimeError("chat down")

    monkeypatch.setattr(channels, "get_manager", lambda: Manager())
    got = await _call(h.session(), "cli_profiles.switch_interrupted", {"agent_key": "claude"})
    assert not got["ok"] and got["error"]["code"] == "BAD_REQUEST"
    got = await _call(h.session(), "cli_profiles.switch_interrupted",
                      {"pane_id": "pane-new", "agent_key": "claude"})
    assert got["ok"] and got["payload"] == {"ok": True, "told": 0}


# ── e. panes.recovery_failed (G4, plan 0-2-55_72703f) ───────────────────────

@pytest.mark.asyncio
async def test_pane_recovery_failure_goes_to_the_workspaces_chats(
    h: Harness, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_team_backend import channels

    told: list[tuple[str, str]] = []

    class Manager:
        async def notify_panes_not_recovered(self, text: str, workspace: str) -> int:
            told.append((text, workspace))
            return 1

    monkeypatch.setattr(channels, "get_manager", lambda: Manager())
    monkeypatch.setattr(app, "is_main_window", lambda session: True)
    got = await _call(h.session(), "panes.recovery_failed", {"text": "1 pane did not come back\nweb: exited",
                                                             "workspace_path": "/ws/a"})
    assert got["ok"] and got["payload"] == {"ok": True, "told": 1}
    assert told == [("1 pane did not come back\nweb: exited", "/ws/a")]


@pytest.mark.asyncio
async def test_pane_recovery_failure_needs_text_and_survives_a_failing_notice(
    h: Harness, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_team_backend import channels

    class Manager:
        async def notify_panes_not_recovered(self, text: str, workspace: str) -> int:
            raise RuntimeError("chat down")

    monkeypatch.setattr(channels, "get_manager", lambda: Manager())
    monkeypatch.setattr(app, "is_main_window", lambda session: True)
    got = await _call(h.session(), "panes.recovery_failed", {"text": "  "})
    assert not got["ok"] and got["error"]["code"] == "BAD_REQUEST"
    got = await _call(h.session(), "panes.recovery_failed", {"text": "x" * 9000})
    assert got["ok"] and got["payload"] == {"ok": True, "told": 0}


@pytest.mark.asyncio
async def test_pane_recovery_failure_is_refused_outside_a_main_window(
    h: Harness, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Review 12-09: a plugin or editor session must not make the chats speak.
    from agent_team_backend import channels

    told: list[str] = []

    class Manager:
        async def notify_panes_not_recovered(self, text: str, workspace: str) -> int:
            told.append(text)
            return 1

    monkeypatch.setattr(channels, "get_manager", lambda: Manager())
    monkeypatch.setattr(app, "is_main_window", lambda session: False)
    got = await _call(h.session(), "panes.recovery_failed", {"text": "1 pane did not come back"})
    assert not got["ok"] and got["error"]["code"] == "FORBIDDEN"
    assert told == []


@pytest.mark.asyncio
async def test_a_recovery_notice_names_the_pane_that_closed(
    h: Harness, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Neither CLI of a switch started: the closed pane's own chat hears it as well."""
    from agent_team_backend import channels

    told: list[tuple[str, str, str]] = []

    class Manager:
        async def notify_panes_not_recovered(self, text: str, workspace: str, *, closed_pane_id: str = "") -> int:
            told.append((text, workspace, closed_pane_id))
            return 1

    monkeypatch.setattr(channels, "get_manager", lambda: Manager())
    monkeypatch.setattr(app, "is_main_window", lambda session: True)
    got = await _call(h.session(), "panes.recovery_failed", {"text": "gone", "workspace_path": "/ws", "closed_pane_id": "p1"})
    assert got["ok"]
    assert told == [("gone", "/ws", "p1")]
