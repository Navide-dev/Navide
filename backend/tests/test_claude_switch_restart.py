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


# ── c. claude_switch_dirs fallbacks ─────────────────────────────────────────

class DirVault:
    """The vault surface the fallbacks read, before it grows the claude_* calls."""

    def __init__(self, root: Path) -> None:
        self._real_home = str(root / "home")
        self.root = root
        self.live_secret: str | None = None
        self.dir_signed: set[str] = set()
        self.prepared: list[str] = []

    def slot_dir(self, agent: str, slot: str) -> Path:
        return self.root / "slots" / agent / slot

    def account_dir_path(self, slot: str) -> Path:
        return self.root / "accounts" / slot

    def prepare_account_dir(self, slot: str) -> None:
        self.prepared.append(slot)

    def account_dir_spawn_env(self, slot: str) -> tuple[dict[str, str], list[str]]:
        return {"CLAUDE_CONFIG_DIR": str(self.account_dir_path(slot))}, ["ANTHROPIC_API_KEY"]

    def account_dir_signed_in(self, slot: str) -> bool:
        return slot in self.dir_signed

    def read_live(self, agent: str) -> SimpleNamespace:
        return SimpleNamespace(secret=self.live_secret)


@pytest.fixture()
def dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DirVault:
    monkeypatch.setattr(app, "cli_profiles_store", SimpleNamespace(get_home_owner=lambda agent: None))
    return DirVault(tmp_path)


def test_the_home_owner_runs_on_the_real_claude_dir_without_a_config_dir(dirs: DirVault) -> None:
    home = Path(dirs._real_home) / ".claude"
    assert claude_switch_dirs.home_owner() == DEFAULT_SLOT_ID
    assert claude_switch_dirs.config_dir(dirs, None) == home
    assert claude_switch_dirs.is_home(dirs, DEFAULT_SLOT_ID)
    env_set, env_remove = claude_switch_dirs.spawn_env(dirs, DEFAULT_SLOT_ID)
    assert env_set == {} and "CLAUDE_CONFIG_DIR" not in env_set
    assert env_remove == ["CLAUDE_CONFIG_DIR"]
    assert claude_switch_dirs.signed_in(dirs, DEFAULT_SLOT_ID) is False
    dirs.live_secret = "live-" + "x" * 8
    assert claude_switch_dirs.signed_in(dirs, DEFAULT_SLOT_ID) is True


def test_another_account_runs_on_its_own_account_dir(dirs: DirVault) -> None:
    assert claude_switch_dirs.config_dir(dirs, "acct-b") == dirs.account_dir_path("acct-b")
    assert not claude_switch_dirs.is_home(dirs, "acct-b")
    env_set, env_remove = claude_switch_dirs.spawn_env(dirs, "acct-b")
    assert env_set == {"CLAUDE_CONFIG_DIR": str(dirs.account_dir_path("acct-b"))}
    assert env_remove == ["ANTHROPIC_API_KEY"] and dirs.prepared == ["acct-b"]
    assert claude_switch_dirs.signed_in(dirs, "acct-b") is False
    dirs.dir_signed.add("acct-b")
    assert claude_switch_dirs.signed_in(dirs, "acct-b") is True


def test_a_recorded_home_owner_moves_the_default_off_the_real_dir(
    dirs: DirVault, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(app, "cli_profiles_store", SimpleNamespace(get_home_owner=lambda agent: "acct-b"))
    home = Path(dirs._real_home) / ".claude"
    assert claude_switch_dirs.config_dir(dirs, "acct-b") == home
    assert claude_switch_dirs.spawn_env(dirs, "acct-b") == ({}, ["CLAUDE_CONFIG_DIR"])
    default_dir = dirs.slot_dir("claude", DEFAULT_SLOT_ID) / claude_switch_dirs.ACCOUNT_DIR_DIRNAME
    assert claude_switch_dirs.config_dir(dirs, DEFAULT_SLOT_ID) == default_dir
    assert claude_switch_dirs.spawn_env(dirs, DEFAULT_SLOT_ID) == ({"CLAUDE_CONFIG_DIR": str(default_dir)}, [])
    dirs.live_secret = "live-" + "x" * 8
    assert claude_switch_dirs.signed_in(dirs, DEFAULT_SLOT_ID) is False


def test_the_vaults_own_layout_calls_win_over_the_fallbacks(dirs: DirVault, tmp_path: Path) -> None:
    seen: list[tuple[str, str]] = []
    dirs.claude_config_dir = lambda slot: seen.append(("dir", slot)) or tmp_path / "own" / slot  # type: ignore[attr-defined]
    dirs.claude_spawn_env = lambda slot: seen.append(("env", slot)) or ({"X": slot}, ("Y",))  # type: ignore[attr-defined]
    dirs.claude_signed_in = lambda slot: seen.append(("in", slot)) or True  # type: ignore[attr-defined]
    assert claude_switch_dirs.config_dir(dirs, "acct-b") == tmp_path / "own" / "acct-b"
    assert claude_switch_dirs.spawn_env(dirs, "acct-b") == ({"X": "acct-b"}, ["Y"])
    assert claude_switch_dirs.signed_in(dirs, None) is True
    assert seen == [("dir", "acct-b"), ("env", "acct-b"), ("in", DEFAULT_SLOT_ID)]
    assert dirs.prepared == []


def test_an_unreadable_login_is_not_signed_in(dirs: DirVault) -> None:
    def boom(agent: str) -> SimpleNamespace:
        raise OSError("keychain unavailable")

    dirs.read_live = boom  # type: ignore[method-assign]
    assert claude_switch_dirs.signed_in(dirs, DEFAULT_SLOT_ID) is False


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
