"""quota_failover: the backend authority for quota-exhaustion account failover.

Plan: .agent-team/plans/quota-exhaustion-auto-switch_7b3e91.html, Phase B/E.
Everything runs against a temporary database, a temporary profiles store and
a fake vault — no real credentials, no Keychain, no UI.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import app, quota_failover as qf, usage_service, ws_handlers
from agent_team_backend.db import Database
from agent_team_backend.log_readers.attribution import Attribution
from agent_team_backend.pane_account_history import PaneAccountHistory
from agent_team_backend.profiles_store import CliProfilesStore
from agent_team_backend.quota_ledger import QuotaLedger
from tests.claude_legacy_hot import claude_hot  # noqa: F401 — fixture


NOW = 1_800_000_000.0  # 2027-01-15T08:00:00Z


def iso(ts: float) -> str:
    return qf._now_iso(ts)


# ── fakes ───────────────────────────────────────────────────────────────────

class Clock:
    def __init__(self, start: float = NOW) -> None:
        self.t = start

    def now(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


class FakeWebSocket:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)


class FakeTerminals:
    def __init__(self) -> None:
        self.registry: dict[str, SimpleNamespace] = {}

    def get(self, session_id: str) -> SimpleNamespace | None:
        return self.registry.get(session_id)


class FakeVault:
    """Mirrors the vault surface the authority touches. ``switch`` records
    calls and can be made to fail; slots hold a secret or None."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.switch_calls: list[tuple[str, str, str, str | None]] = []
        self.fail_switch = False
        self.slot_secrets: dict[tuple[str, str], str | None] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self.login_harvests: list[tuple[str, str]] = []

    def switch_lock(self, agent_key: str) -> asyncio.Lock:
        return self._locks.setdefault(agent_key, asyncio.Lock())

    def slot_secrets_in_plain_file(self) -> bool:
        return False

    # The vault's one-login claude layout (plan fb667e): the built-in Default
    # owns ~/.claude and every account's login is usable unless a test says so.
    def claude_owns_home(self, slot_id: str | None) -> bool:
        return (slot_id or "__default__") == "__default__"

    def claude_single_login(self) -> bool:
        return True

    def claude_config_dir(self, slot_id: str | None) -> Path:
        if self.claude_owns_home(slot_id):
            return self.root / "home" / ".claude"
        return self.root / "accounts" / str(slot_id)

    def claude_spawn_env(self, slot_id: str | None) -> tuple[dict[str, str], list[str]]:
        if self.claude_owns_home(slot_id):
            return {}, ["CLAUDE_CONFIG_DIR"]
        return {"CLAUDE_CONFIG_DIR": str(self.claude_config_dir(slot_id))}, []

    def claude_signed_in(self, slot_id: str | None) -> bool:
        # A slot a test emptied stands for an account dir with no login.
        return self.slot_secrets.get(("claude", slot_id or "__default__"), "login") is not None

    def switch(self, agent_key: str, from_slot_id: str, to_slot_id: str, *, scope: str | None = None) -> None:
        self.switch_calls.append((agent_key, from_slot_id, to_slot_id, scope))
        if self.fail_switch:
            raise RuntimeError("swap boom")

    def read_slot(self, agent_key: str, slot_id: str, *, scope: str | None = None) -> SimpleNamespace:
        return SimpleNamespace(secret=self.slot_secrets.get((agent_key, slot_id)), account=None)

    def login_home_path(self, agent_key: str, slot_id: str) -> Path:
        return self.root / agent_key / slot_id / "login-home"

    def harvest_login_home(self, agent_key: str, slot_id: str, *, scope: str | None = None) -> bool:
        self.login_harvests.append((agent_key, slot_id))
        home = self.login_home_path(agent_key, slot_id)
        if not home.is_dir():
            return False
        shutil.rmtree(home)
        return True

    def identity(self, agent_key: str, slot_id: str | None = None, *, scope: str | None = None) -> dict:
        # ``emails`` maps a secret payload to the account it belongs to; a
        # secret it does not know carries no identity (an opaque credential).
        emails = self.__dict__.get("emails")
        if emails is None:
            return {"email": "live@example.com", "signedIn": True}
        secret = self.read_live(agent_key).secret if slot_id is None else self.slot_secrets.get((agent_key, slot_id))
        return {"email": emails.get(str(secret)), "signedIn": secret is not None}

    # Login seam (mirrors the vault's contract for a vendor without login
    # isolation): a parked pre-login snapshot marks a pending sign-in.
    live_secrets: dict[str, str | None]
    pending_logins: set[tuple[str, str]]
    discarded: list[tuple[str, str]]
    captures: list[tuple[str, str]]

    # No claude account has signed in inside its own config dir.
    def account_dir_signed_in(self, slot_id: str) -> bool:
        return False

    def account_dir_identity(self, slot_id: str) -> dict | None:
        return None

    def _login_isolated(self, agent_key: str) -> bool:
        return agent_key not in getattr(self, "global_login_vendors", set())

    def login_pending(self, agent_key: str, slot_id: str) -> bool:
        return (agent_key, slot_id) in getattr(self, "pending_logins", set()) or \
            self.login_home_path(agent_key, slot_id).is_dir()

    def discard_pending_login(self, agent_key: str, slot_id: str, *, scope: str | None = None) -> bool:
        self.__dict__.setdefault("discarded", []).append((agent_key, slot_id))
        return bool(self.__dict__.setdefault("pending_logins", set()).discard((agent_key, slot_id)) or True)

    def read_live(self, agent_key: str, *, strict: bool = False, scope: str | None = None) -> SimpleNamespace:
        return SimpleNamespace(secret=self.__dict__.setdefault("live_secrets", {}).get(agent_key), account=None)

    def capture(self, agent_key: str, slot_id: str, *, scope: str | None = None) -> SimpleNamespace:
        live = self.read_live(agent_key)
        self.slot_secrets[(agent_key, slot_id)] = live.secret
        self.__dict__.setdefault("captures", []).append((agent_key, slot_id))
        return live


CLAUDE_SECRET = json.dumps({"claudeAiOauth": {
    "accessToken": "at", "refreshToken": "rt", "expiresAt": int((NOW + 86400) * 1000),
}})


def window(kind: str, used: float, resets_in: float, *, now: float = NOW) -> dict:
    return {"kind": kind, "label": kind, "usedPercent": used, "resetsAt": iso(now + resets_in)}


def snap(agent: str, windows: list[dict], *, fetched_at: float = NOW, status: str = "ok",
         stale: bool = False) -> dict:
    return {"provider": agent, "status": status, "windows": windows,
            "fetchedAt": iso(fetched_at), "lastSuccessAt": iso(fetched_at), "stale": stale}


class Harness:
    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.clock = Clock()
        self.db = Database(tmp_path / "navide.db")
        self.store = CliProfilesStore(
            path=tmp_path / "cli-profiles.json", profiles_root=tmp_path / "cli-profiles",
        )
        self.vault = FakeVault(tmp_path / "vault")
        self.history = PaneAccountHistory(self.db)
        self.ledger = QuotaLedger(db=self.db, totals_provider=lambda *a, **k: {})
        self.service = qf.QuotaFailoverService(self.db, now=self.clock.now)
        self.events: list[dict[str, Any]] = []
        self.owners: dict[str, Any] = {}
        self.activity: dict[str, dict[str, Any]] = {}
        monkeypatch.setattr(app, "cli_profiles_store", self.store)
        monkeypatch.setattr(app, "credential_vault", self.vault)
        monkeypatch.setattr(app, "pane_account_history", self.history)
        monkeypatch.setattr(app, "quota_ledger", self.ledger)
        monkeypatch.setattr(app, "quota_failover", self.service)
        monkeypatch.setattr(app, "_PTY_OWNERS", self.owners)
        monkeypatch.setattr(app, "_pane_activity", self.activity)
        monkeypatch.setattr(app, "attribution", Attribution(app._readers, db=self.db))

        async def record(event: dict[str, Any], *, exclude: Any = None) -> None:
            self.events.append(event)

        monkeypatch.setattr(app, "broadcast", record)
        # The usage poller singleton: start from an empty, disabled state.
        svc = usage_service.service
        monkeypatch.setattr(svc, "account_snapshots", {})
        monkeypatch.setattr(svc, "snapshots", {})
        monkeypatch.setattr(svc, "_agent_epochs", {})
        monkeypatch.setattr(svc, "enabled", True)
        self.usage = svc

    # -- setup helpers --
    def profile(self, agent: str, name: str, *, secret: str | None = "secret", scope: str | None = None) -> str:
        p = self.store.create(agent_key=agent, name=name, scope=scope)
        self.vault.slot_secrets[(agent, p["id"])] = secret
        return str(p["id"])

    def session(self) -> app.Session:
        s = app.Session(FakeWebSocket())  # type: ignore[arg-type]
        s.terminals = FakeTerminals()  # type: ignore[assignment]
        return s

    def pane(self, session: app.Session, term_id: str, agent: str, pane_id: str, *,
             auth_scope: str | None = None, workspace: str = "/ws", pin: str | None = None,
             credential_source: str | None = None, started: float = 0.0) -> SimpleNamespace:
        meta: dict[str, Any] = {"workspace_path": workspace}
        if auth_scope is not None:
            meta["auth_scope"] = auth_scope
        if credential_source is not None:
            meta["credential_source"] = credential_source
        term = SimpleNamespace(id=term_id, pane_id=pane_id, agent_key=agent, closed=False,
                               metadata=meta, cwd=workspace, started_monotonic=started)
        session.terminals.registry[term_id] = term  # type: ignore[attr-defined]
        self.owners[term_id] = session
        if pin is not None:
            self.history.pin(pane_id, pin, ts=self.clock.now() - 100)
        return term

    def exhausted_reading(self, agent: str, slot: str, *, resets_in: float = 3600) -> None:
        self.usage.account_snapshots.setdefault(agent, {})[slot] = snap(
            agent, [window("session", 100, resets_in, now=self.clock.now())],
            fetched_at=self.clock.now(),
        )

    def headroom_reading(self, agent: str, slot: str, used: float = 20, *, fetched_at: float | None = None) -> None:
        at = self.clock.now() if fetched_at is None else fetched_at
        self.usage.account_snapshots.setdefault(agent, {})[slot] = snap(
            agent, [window("session", used, 3600, now=at), window("weekly", used, 86400, now=at)],
            fetched_at=at,
        )

    def report_payload(self, agent: str, pane: str, **over: Any) -> dict[str, Any]:
        base = {"agent_key": agent, "pane_id": pane, "at": iso(self.clock.now()),
                "resets_at": iso(self.clock.now() + 3600), "window_kind": "session",
                "signal": "quota-exhausted", "source": "usage-window",
                "idempotency_key": f"r:{pane}", "workspace_path": "/ws"}
        base.update(over)
        return base

    def events_of(self, kind: str) -> list[dict[str, Any]]:
        return [e for e in self.events if e["type"] == kind]


@pytest.fixture()
def h(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Harness:
    return Harness(tmp_path, monkeypatch)


# ── capability / scope derivation ───────────────────────────────────────────

def test_capabilities_cover_every_registry_vendor_and_fail_closed() -> None:
    from agent_team_backend.cli_vendors.registry import VENDORS

    caps = qf.capabilities()
    assert set(caps) == set(VENDORS)
    for key, cap in caps.items():
        assert cap["switchMode"] in ("hot", "restart", "manual", "unsupported")
        if not cap["supported"]:
            assert cap["switchMode"] == "unsupported", key
    # Plan fb667e (scheme A): claude restarts onto the account's own dir.
    assert caps["claude"]["switchMode"] == "restart"
    assert caps["codex"]["switchMode"] == "restart"
    # No vendor inherits another's behaviour: a key that declares nothing is
    # unsupported (and an unknown key is too, rather than defaulting to any).
    assert qf.capability("no-such-vendor")["supported"] is False
    assert qf.capability("no-such-vendor")["switchMode"] == "unsupported"


def test_auth_scope_is_canonical_for_single_scope_vendors(h: Harness) -> None:
    legacy = {"id": "k1", "agentKey": "kilo"}          # predates the scope field
    explicit = {"id": "k2", "agentKey": "kilo", "scope": "kilo"}
    assert qf.auth_scope_for("kilo", None) == "kilo:kilo"
    assert qf.auth_scope_for("kilo", legacy) == qf.auth_scope_for("kilo", explicit) == "kilo:kilo"
    assert qf.auth_scope_for("codex", None) == "codex"
    assert qf.scope_matches("opencode", "opencode:anthropic")
    assert not qf.scope_matches("opencode:openai", "opencode:anthropic")


def test_pane_provenance_records_credential_source_without_values() -> None:
    plain = qf.pane_auth_scope("claude", None, env={"PATH": "/bin"})
    assert plain["credentialSource"] == "vault" and plain["credentialEnv"] == []
    shadowed = qf.pane_auth_scope("claude", None, env={"CLAUDE_CODE_OAUTH_TOKEN": "sk-secret"})
    assert shadowed["credentialSource"] == "env-override"
    assert shadowed["credentialEnv"] == ["CLAUDE_CODE_OAUTH_TOKEN"]
    assert "sk-secret" not in json.dumps(shadowed)
    removed = qf.pane_auth_scope(
        "claude", None, env={"CLAUDE_CODE_OAUTH_TOKEN": "x"}, env_remove=["CLAUDE_CODE_OAUTH_TOKEN"],
    )
    assert removed["credentialSource"] == "vault"


# ── candidate ranking (pure) ────────────────────────────────────────────────

def test_ranking_tiers_and_exclusions() -> None:
    snapshots = {
        "fresh": snap("codex", [window("session", 30, 3600), window("weekly", 50, 86400)]),
        "stale": snap("codex", [window("session", 10, 3600)], fetched_at=NOW - 3 * 3600),
        "reset": snap("codex", [window("session", 100, -60)], fetched_at=NOW - 7200),
        "nodata": None,
        "spent": snap("codex", [window("session", 100, 1800)]),
        "future": snap("codex", [window("session", 5, 3600)], fetched_at=NOW + 3600),
        "signed-out": snap("codex", [window("session", 1, 3600)]),
        "current": snap("codex", [window("session", 1, 3600)]),
        "tried": snap("codex", [window("session", 1, 3600)]),
    }
    rows = qf.rank_candidates(
        slot_ids=list(snapshots), current_slot_id="current", snapshots=snapshots,
        login_states={"signed-out": "signed-out"}, tried={"tried"}, now=NOW,
    )
    eligible = [(r["slotId"], r["tier"]) for r in rows if r["excluded"] is None]
    assert eligible == [
        ("fresh", "fresh-headroom"), ("reset", "reset-expected"), ("stale", "stale-headroom"),
        ("future", "unknown"), ("nodata", "unknown"),
    ]
    excluded = {r["slotId"]: r["excluded"] for r in rows if r["excluded"] is not None}
    assert excluded == {"spent": "exhausted", "signed-out": "signed-out",
                        "current": "current", "tried": "tried"}


def test_weekly_exhaustion_vetoes_even_when_the_session_window_reset() -> None:
    weekly_spent = snap("codex", [window("session", 100, -60), window("weekly", 100, 5 * 86400)])
    rows = qf.rank_candidates(
        slot_ids=["a"], current_slot_id="cur", snapshots={"a": weekly_spent},
        login_states={}, tried=set(), now=NOW,
    )
    assert rows[0]["excluded"] == "exhausted"


def test_promotional_per_model_window_never_vetoes_alone() -> None:
    promo = snap("claude", [window("session", 20, 3600), window("weekly", 20, 86400), window("weekly-model", 100, 86400)])
    rows = qf.rank_candidates(
        slot_ids=["a"], current_slot_id="cur", snapshots={"a": promo},
        login_states={}, tried=set(), now=NOW,
    )
    assert rows[0]["excluded"] is None and rows[0]["tier"] == "fresh-headroom"


def test_ledger_veto_beats_an_older_snapshot_whose_reset_passed() -> None:
    # Snapshot says the spent session window reset; the ledger holds a newer
    # weekly exhaustion whose reset is days away. The old snapshot must not
    # lift the hard veto.
    old = snap("codex", [window("session", 100, -60)], fetched_at=NOW - 7200)
    rows = qf.rank_candidates(
        slot_ids=["a"], current_slot_id="cur", snapshots={"a": old},
        login_states={}, tried=set(), now=NOW, ledger_vetoes={"a"},
    )
    assert rows[0]["excluded"] == "exhausted"


def test_unknown_login_and_unknown_quota_are_different_unknowns() -> None:
    rows = qf.rank_candidates(
        slot_ids=["ok-unknown", "expired-unknown", "pending-unknown"], current_slot_id="cur",
        snapshots={}, login_states={"expired-unknown": "expired", "pending-unknown": "login-pending"},
        tried=set(), now=NOW,
    )
    by = {r["slotId"]: r for r in rows}
    assert by["ok-unknown"]["excluded"] is None and by["ok-unknown"]["tier"] == "unknown"
    assert by["expired-unknown"]["excluded"] == "expired"
    assert by["pending-unknown"]["excluded"] == "login-pending"


def test_same_tier_orders_by_weakest_headroom_then_freshness_then_id() -> None:
    a = snap("codex", [window("session", 40, 3600), window("weekly", 90, 86400)])
    b = snap("codex", [window("session", 40, 3600), window("weekly", 70, 86400)])
    c = snap("codex", [window("session", 40, 3600), window("weekly", 70, 86400)], fetched_at=NOW - 60)
    rows = qf.rank_candidates(
        slot_ids=["a", "b", "c"], current_slot_id="cur", snapshots={"a": a, "b": b, "c": c},
        login_states={}, tried=set(), now=NOW,
    )
    assert [r["slotId"] for r in rows] == ["b", "c", "a"]


def _mixed_snapshots() -> dict[str, dict[str, Any] | None]:
    return {
        "fresh": snap("codex", [window("session", 30, 3600)]),
        "stale": snap("codex", [window("session", 10, 3600)], fetched_at=NOW - 3 * 3600),
        "reset": snap("codex", [window("session", 100, -60)], fetched_at=NOW - 7200),
        "nodata": None,
        "spent": snap("codex", [window("session", 100, 1800)]),
        "signed-out": snap("codex", [window("session", 1, 3600)]),
        "current": snap("codex", [window("session", 1, 3600)]),
    }


@pytest.mark.parametrize("slot_order", [None, []])
def test_no_account_order_ranks_exactly_as_before(slot_order: list[str] | None) -> None:
    snapshots = _mixed_snapshots()
    args = dict(
        slot_ids=list(snapshots), current_slot_id="current", snapshots=snapshots,
        login_states={"signed-out": "signed-out"}, tried=set(), now=NOW,
    )
    assert qf.rank_candidates(**args, slot_order=slot_order) == qf.rank_candidates(**args)
    assert [r["slotId"] for r in qf.rank_candidates(**args, slot_order=slot_order)] == [
        "fresh", "reset", "stale", "nodata", "spent", "signed-out", "current",
    ]


def test_account_order_picks_the_first_usable_account_in_the_users_order() -> None:
    snapshots = _mixed_snapshots()
    rows = qf.rank_candidates(
        slot_ids=list(snapshots), current_slot_id="current", snapshots=snapshots,
        login_states={"signed-out": "signed-out"}, tried=set(), now=NOW,
        # The current, signed-out and spent accounts come first in the
        # user's order but are skipped; the weaker-tier "nodata" is next.
        slot_order=["current", "signed-out", "spent", "nodata", "stale", "fresh", "reset"],
    )
    eligible = [r["slotId"] for r in rows if r["excluded"] is None]
    assert eligible == ["nodata", "stale", "fresh", "reset"]
    excluded = {r["slotId"]: r["excluded"] for r in rows if r["excluded"] is not None}
    assert excluded == {"spent": "exhausted", "signed-out": "signed-out", "current": "current"}


def test_accounts_missing_from_the_order_follow_it_in_quota_order() -> None:
    snapshots = _mixed_snapshots()
    rows = qf.rank_candidates(
        slot_ids=list(snapshots), current_slot_id="current", snapshots=snapshots,
        login_states={"signed-out": "signed-out"}, tried=set(), now=NOW,
        slot_order=["stale", "gone"],
    )
    assert [r["slotId"] for r in rows if r["excluded"] is None] == ["stale", "fresh", "reset", "nodata"]


@pytest.mark.asyncio
async def test_candidates_follow_the_stored_account_order(h: Harness) -> None:
    a, b, c = h.profile("codex", "A"), h.profile("codex", "B"), h.profile("codex", "C")
    for slot in (a, b, c):
        h.headroom_reading("codex", slot, used=20)
    h.headroom_reading("codex", c, used=5)
    unordered = [r["slotId"] for r in await h.service.candidates("codex") if r["excluded"] is None]
    assert unordered[0] == c
    h.store.set_slot_order("codex", [b, a, c])
    ordered = [r["slotId"] for r in await h.service.candidates("codex") if r["excluded"] is None]
    assert ordered[:3] == [b, a, c]


def test_same_account_compares_ids_first_then_emails() -> None:
    assert qf.same_account({"id": "u|org", "email": "a@x"}, {"id": "u|org", "email": "b@x"})
    # One email, a personal and a team account: two accounts.
    assert not qf.same_account({"id": "u|personal", "email": "a@x"}, {"id": "u|team", "email": "a@x"})
    assert qf.same_account({"id": None, "email": "a@x"}, {"id": "u|org", "email": "a@x"})
    assert not qf.same_account({"id": None, "email": None}, {"id": None, "email": None})


def test_ranking_never_targets_a_slot_holding_the_account_in_use() -> None:
    snapshots = {slot: snap("codex", [window("session", 10, 3600)]) for slot in ("cur", "twin", "other")}
    rows = qf.rank_candidates(
        slot_ids=list(snapshots), current_slot_id="cur", snapshots=snapshots,
        login_states={}, tried=set(), now=NOW, slot_order=["twin", "other"], same_account_slots={"twin"},
    )
    assert [r["slotId"] for r in rows if r["excluded"] is None] == ["other"]
    assert {r["slotId"]: r["excluded"] for r in rows if r["excluded"]} == {"cur": "current", "twin": "same-account"}


@pytest.mark.asyncio
async def test_candidates_skip_slots_holding_the_account_in_use(h: Harness) -> None:
    twin = h.profile("codex", "Twin", secret=_codex_secret("me@example.com", "acct-me", 1))
    live_twin = h.profile("codex", "Live", secret=_codex_secret("live@example.com", "acct-live", 1))
    other = h.profile("codex", "Other", secret=_codex_secret("me@example.com", "acct-team", 1))
    # The current (built-in Default) slot stores acct-me; the live login is acct-live.
    h.vault.slot_secrets[("codex", "__default__")] = _codex_secret("me@example.com", "acct-me", 2)
    h.vault.live_secrets = {"codex": _codex_secret("live@example.com", "acct-live", 2)}
    for slot in (twin, live_twin, other):
        h.headroom_reading("codex", slot, used=20)
    h.store.set_slot_order("codex", [twin, live_twin, other])
    rows = {r["slotId"]: r["excluded"] for r in await h.service.candidates("codex")}
    assert rows[twin] == "same-account"
    assert rows[live_twin] == "same-account"
    # Same email, another account id: a different account, still a target.
    assert rows[other] is None
    assert rows["__default__"] == "current"


# ── policy / budget persistence ─────────────────────────────────────────────

@pytest.mark.asyncio
async def test_policy_defaults_to_notify_and_persists_across_restart(h: Harness) -> None:
    assert h.service.policy_mode() == "notify"
    await h.service.set_policy("auto")
    again = qf.QuotaFailoverService(h.db, now=h.clock.now)
    assert again.policy_mode() == "auto"
    with pytest.raises(qf.FailoverRefused):
        await h.service.set_policy("sometimes")


@pytest.mark.asyncio
async def test_budget_counts_only_actual_automatic_swaps_and_survives_restart(h: Harness) -> None:
    await h.service.set_policy("auto")
    incident = qf.Incident(agent_key="codex", auth_scope="codex", outgoing_slot_id="__default__",
                           epoch=0, now=NOW, trusted=True, attribution="pane-history",
                           resets_at=None, window_kind=None, auto_allowed=True)
    h.service.incidents[incident.id] = incident

    def tx(state: str, swapped: bool, automatic: bool = True, at: float = NOW) -> qf.Transaction:
        t = qf.Transaction(incident=incident, agent_key="codex", auth_scope="codex",
                           from_slot_id="__default__", to_slot_id="p", automatic=automatic,
                           idempotency_key=f"k{at}{state}{swapped}", switch_mode="restart",
                           restart_strategy="resume", epoch=0, now=at)
        t.state, t.swapped, t.committed_at = state, swapped, at
        return t

    h.service.store.record(tx("committed", True, at=NOW - 100), now=NOW)
    h.service.store.record(tx("partial", True, at=NOW - 50), now=NOW)       # metadata failed: still counts
    h.service.store.record(tx("cancelled", False, at=NOW - 40), now=NOW)   # refused: never counts
    h.service.store.record(tx("failed", False, at=NOW - 30), now=NOW)      # swap failed: never counts
    h.service.store.record(tx("committed", True, automatic=False, at=NOW - 20), now=NOW)  # manual: separate
    budget = h.service.budget("codex", "codex")
    assert budget["used"] == 2 and "limit" not in budget
    # 10-minute spacing after the last automatic swap.
    assert qf._parse_iso(budget["nextAllowedAt"]) == pytest.approx(NOW - 50 + 600)
    h.service.store.record(tx("committed", True, at=NOW - 10), now=NOW)
    budget = h.service.budget("codex", "codex")
    assert budget["used"] == 3
    # No ceiling on the count: only the 10-minute spacing from the latest.
    assert qf._parse_iso(budget["nextAllowedAt"]) == pytest.approx(NOW - 10 + 600)
    # A backend restart reads the same rows.
    again = qf.QuotaFailoverService(h.db, now=h.clock.now)
    assert again.budget("codex", "codex")["used"] == 3


def test_budget_reads_two_index_rows_however_long_the_history(h: Harness) -> None:
    # 5,000 old automatic swaps (and noise that never counts) must not make
    # budget() slower: it reads the latest counted row and the few inside the
    # gap, both through the partial index, never the whole history.
    store = h.service.store
    rows = []
    for i in range(5000):
        at = NOW - 86400 - i * 60
        rows.append((f"old{i}", "claude", "claude", "x", "a", "b", 1, 1, "committed", at, "{}"))
        rows.append((f"noise{i}", "claude", "claude", "x", "a", "b", 1, 0, "failed", at + 1, "{}"))
    rows.append(("recent", "claude", "claude", "x", "a", "b", 1, 1, "committed", NOW - 120, "{}"))
    rows.append(("intent", "claude", "claude", "x", "a", "b", 1, 0, "swapping", NOW - 60, "{}"))
    with h.db.transaction() as cur:
        cur.executemany(
            "INSERT INTO quota_failover_switches (id, agent_key, auth_scope, incident_id, from_slot,"
            " to_slot, automatic, swapped, state, at, detail) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            rows,
        )
    budget = h.service.budget("claude", "claude")
    assert budget["used"] == 2
    assert qf._parse_iso(budget["nextAllowedAt"]) == pytest.approx(NOW - 60 + qf.AUTO_MIN_GAP_S)
    assert store.last_automatic_swap("claude", "claude") == NOW - 60
    with h.db.transaction() as cur:
        assert len(cur.execute(store._LAST_SWAP_SQL, ("claude", "claude")).fetchall()) == 1
        for sql, args in ((store._LAST_SWAP_SQL, ("claude", "claude")),
                          (store._RECENT_SWAPS_SQL, ("claude", "claude", NOW - 600))):
            plan = " ".join(r["detail"] for r in cur.execute("EXPLAIN QUERY PLAN " + sql, args))
            assert "quota_failover_switches_counted" in plan, plan
            assert "TEMP B-TREE" not in plan, plan


@pytest.mark.asyncio
async def test_a_durable_intent_row_counts_until_reconciled(h: Harness) -> None:
    incident = qf.Incident(agent_key="codex", auth_scope="codex", outgoing_slot_id="__default__",
                           epoch=0, now=NOW, trusted=True, attribution="pane-history",
                           resets_at=None, window_kind=None, auto_allowed=True)
    t = qf.Transaction(incident=incident, agent_key="codex", auth_scope="codex",
                       from_slot_id="__default__", to_slot_id="p", automatic=True,
                       idempotency_key="k", switch_mode="restart", restart_strategy="resume",
                       epoch=0, now=NOW)
    t.state = "swapping"
    h.service.store.record(t, now=NOW)
    assert h.service.budget("codex", "codex")["used"] == 1


# ── reports → incidents ─────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_report_refuses_signals_that_are_not_quota_exhaustion(h: Harness) -> None:
    with pytest.raises(qf.FailoverRefused) as err:
        await h.service.report(h.report_payload("codex", "pane-1", signal="rate-limited"))
    assert err.value.code == "BAD_SIGNAL"


@pytest.mark.asyncio
async def test_report_without_pane_attribution_only_notifies(h: Harness) -> None:
    await h.service.set_policy("auto")
    h.profile("codex", "B")
    incident, created = await h.service.report(h.report_payload("codex", "pane-unknown"))
    assert created and incident.attribution == "unknown" and incident.trusted is False
    assert incident.auto_allowed is False and incident.transaction_ids == []
    assert h.vault.switch_calls == []


@pytest.mark.asyncio
async def test_report_is_untrusted_when_the_backend_snapshot_disagrees(h: Harness) -> None:
    await h.service.set_policy("auto")
    s = h.session()
    h.pane(s, "t1", "codex", "pane-1", pin="__default__")
    h.headroom_reading("codex", "__default__")
    incident, _ = await h.service.report(h.report_payload("codex", "pane-1"))
    assert incident.trusted is False and incident.reason == "usage-window-disagrees"
    assert h.vault.switch_calls == []


@pytest.mark.asyncio
async def test_cli_text_report_needs_a_declared_detector(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    await h.service.set_policy("auto")
    s = h.session()
    h.pane(s, "t1", "codex", "pane-1", pin="__default__")
    incident, _ = await h.service.report(h.report_payload(
        "codex", "pane-1", source="cli-text", text="You've hit your usage limit",
    ))
    assert incident.trusted is False and incident.reason == "no-declared-detector"
    # With a vendor-declared pattern the same text is evidence.
    monkeypatch.setattr(qf, "quota_text_patterns", lambda key: [__import__("re").compile("usage limit")])
    h.service.incidents.clear()
    incident, _ = await h.service.report(h.report_payload(
        "codex", "pane-1", source="cli-text", text="You've hit your usage limit", idempotency_key="r2",
    ))
    assert incident.trusted is True


@pytest.mark.asyncio
async def test_non_quota_signals_are_classified_and_never_open_an_incident(h: Harness) -> None:
    for signal in ("rate-limited", "auth-expired", "payment", "network", "context-full"):
        with pytest.raises(qf.FailoverRefused) as err:
            await h.service.report(h.report_payload("codex", "pane-1", signal=signal))
        assert err.value.code == "BAD_SIGNAL"
        assert err.value.details["classified"] == signal
        assert err.value.details["action"] == "notify-only"
    with pytest.raises(qf.FailoverRefused) as err:
        await h.service.report(h.report_payload("codex", "pane-1", signal="whatever"))
    assert err.value.details["classified"] == "unknown"
    assert h.service.incidents == {} and h.vault.switch_calls == []


def _recorded_turn_end(h: Harness, pane_id: str, detail: str, *, age_s: float = 1.0,
                       started_offset_s: float = 5.0) -> None:
    import time as _time

    now = _time.monotonic()
    h.activity[pane_id] = {
        "event_type": "turn_complete", "text": "", "ts_monotonic": now - age_s,
        "turn_started_monotonic": now - age_s - started_offset_s, "detail": detail,
    }


@pytest.mark.asyncio
async def test_structured_report_is_verified_against_the_panes_own_recorded_turn_end(
    h: Harness, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import re as _re

    monkeypatch.setattr(qf, "quota_text_patterns",
                        lambda key: [_re.compile(r"^model_usage_exhausted$")] if key == "codex" else [])
    s = h.session()
    h.pane(s, "t1", "codex", "pane-1", pin="__default__", auth_scope="codex")
    h.pane(s, "t2", "codex", "pane-2", pin="__default__", auth_scope="codex")
    # The renderer's payload text is NOT the evidence — only what the reader
    # recorded for that pane is. No recorded turn end: untrusted.
    incident, _ = await h.service.report(h.report_payload(
        "codex", "pane-1", source="structured", text="model_usage_exhausted",
    ))
    assert incident.trusted is False and incident.reason == "no-recorded-turn-end"
    h.service.incidents.clear()
    # A recorded turn end with a non-quota reason: untrusted (classified apart).
    _recorded_turn_end(h, "pane-1", "model_authentication_failed")
    incident, _ = await h.service.report(h.report_payload(
        "codex", "pane-1", source="structured", idempotency_key="r2",
    ))
    assert incident.trusted is False and incident.reason == "detail-did-not-match"
    h.service.incidents.clear()
    # The right pane, the right reason: trusted.
    _recorded_turn_end(h, "pane-1", "model_usage_exhausted")
    incident, _ = await h.service.report(h.report_payload(
        "codex", "pane-1", source="structured", idempotency_key="r3",
    ))
    assert incident.trusted is True
    # Another pane pointing at pane-1's evidence gets nothing: the check is
    # per reported pane.
    h.service.incidents.clear()
    incident, _ = await h.service.report(h.report_payload(
        "codex", "pane-2", source="structured", idempotency_key="r4",
    ))
    assert incident.trusted is False and incident.reason == "no-recorded-turn-end"
    # A turn end far older than the report is not this exhaustion.
    h.service.incidents.clear()
    _recorded_turn_end(h, "pane-1", "model_usage_exhausted", age_s=qf.STRUCTURED_MATCH_WINDOW_S + 60)
    incident, _ = await h.service.report(h.report_payload(
        "codex", "pane-1", source="structured", idempotency_key="r5",
    ))
    assert incident.trusted is False and incident.reason == "turn-end-too-old"
    # A turn end recorded before the pool's last swap is the old account's.
    h.service.incidents.clear()
    _recorded_turn_end(h, "pane-1", "model_usage_exhausted", age_s=1.0)
    import time as _time
    h.service._last_commit_monotonic["codex"] = _time.monotonic()
    incident, _ = await h.service.report(h.report_payload(
        "codex", "pane-1", source="structured", idempotency_key="r6",
    ))
    assert incident.trusted is False and incident.reason == "structured-stale-epoch"


@pytest.mark.asyncio
async def test_report_attributes_to_the_account_pinned_at_that_time_not_todays_default(h: Harness) -> None:
    b = h.profile("codex", "B")
    s = h.session()
    # The pane ran on B when it saw the message; the default moved to A after.
    h.pane(s, "t1", "codex", "pane-1", pin=b)
    a = h.profile("codex", "A")
    h.store.set_default("codex", a)
    h.exhausted_reading("codex", b)
    incident, _ = await h.service.report(h.report_payload("codex", "pane-1"))
    assert incident.outgoing_slot_id == b
    assert incident.trusted is True


@pytest.mark.asyncio
async def test_same_exhaustion_from_two_windows_is_one_incident(h: Harness) -> None:
    s1, s2 = h.session(), h.session()
    h.pane(s1, "t1", "codex", "pane-1", pin="__default__")
    h.pane(s2, "t2", "codex", "pane-2", pin="__default__", workspace="/other")
    h.exhausted_reading("codex", "__default__")
    first, created1 = await h.service.report(h.report_payload("codex", "pane-1"))
    second, created2 = await h.service.report(h.report_payload("codex", "pane-2"))
    assert created1 and not created2 and first is second
    assert set(first.panes) == {"pane-1", "pane-2"}
    # Replaying the same idempotency key changes nothing.
    again, created3 = await h.service.report(h.report_payload("codex", "pane-1"))
    assert again is first and not created3
    assert len([i for i in h.service.incidents.values() if i.open]) == 1


@pytest.mark.asyncio
async def test_report_stamps_the_quota_ledger_like_tokens_quota_exhausted(h: Harness) -> None:
    s = h.session()
    h.pane(s, "t1", "codex", "pane-1", pin="__default__")
    h.exhausted_reading("codex", "__default__")
    h.ledger.observe("codex", "__default__", h.usage.account_snapshots["codex"]["__default__"])
    await h.service.report(h.report_payload("codex", "pane-1"))
    cycles = h.ledger.cycles("codex", "__default__", now=h.clock.now())
    assert cycles and cycles[0]["exhausted_at"] is not None


@pytest.mark.asyncio
@pytest.mark.parametrize(("precision", "stamped"), [("exact", True), ("minute", False), (None, False)])
async def test_report_passes_its_reset_precision_to_the_ledger(
    h: Harness, precision: str | None, stamped: bool,
) -> None:
    # 0.2.58: report() called mark_exhausted without reset_precision, and the
    # ledger declines every "unknown" precision, so a report never stamped.
    # Only an exact reset time stamps from a report. The ledger saw the window
    # below 100 %; only the report can stamp it.
    s = h.session()
    h.pane(s, "t1", "codex", "pane-1", pin="__default__")
    h.headroom_reading("codex", "__default__", used=90)
    h.ledger.observe("codex", "__default__", h.usage.account_snapshots["codex"]["__default__"])
    h.exhausted_reading("codex", "__default__")
    h.clock.advance(60)
    over = {} if precision is None else {"reset_precision": precision}
    incident, _ = await h.service.report(h.report_payload(
        "codex", "pane-1", resets_at=iso(h.clock.now() + 3600 - 60), **over))
    assert incident.trusted
    session = next(c for c in h.ledger.cycles("codex", "__default__", now=h.clock.now())
                   if c["window_kind"] == "session")
    assert (session["exhausted_source"] == "cli") is stamped, session


@pytest.mark.asyncio
async def test_usage_poll_report_says_its_reset_time_is_exact(
    h: Harness, monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[dict[str, Any]] = []

    async def capture(payload: dict[str, Any], *, _slot_id: str | None = None) -> None:
        sent.append(payload)

    monkeypatch.setattr(h.service, "report", capture)
    h.exhausted_reading("codex", "__default__")
    reading = h.usage.account_snapshots["codex"]["__default__"]
    h.service._open_from_reading("codex", "__default__", reading, h.clock.now(), h.clock.now())
    await asyncio.sleep(0)
    assert [p["reset_precision"] for p in sent] == ["exact"]


# ── automatic hot switch (claude) ───────────────────────────────────────────

async def _claude_two_accounts(h: Harness) -> str:
    h.vault.slot_secrets[("claude", "__default__")] = CLAUDE_SECRET
    b = h.profile("claude", "B", secret=CLAUDE_SECRET)
    return b


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_auto_hot_switch_swaps_once_across_windows_and_counts_budget(h: Harness) -> None:
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    s1, s2 = h.session(), h.session()
    h.pane(s1, "t1", "claude", "pane-1", pin="__default__", auth_scope="claude")
    h.pane(s2, "t2", "claude", "pane-2", pin="__default__", auth_scope="claude")
    h.exhausted_reading("claude", "__default__")
    h.headroom_reading("claude", b)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1"))
    await h.service.report(h.report_payload("claude", "pane-2"))
    assert h.vault.switch_calls == [("claude", "__default__", b, None)], [(t.state, t.reason, t.error) for t in h.service.transactions.values()]
    assert h.store.list()["defaults"]["claude"] == b
    assert incident.state == "settling" and incident.tried == {b}
    tx = h.service.transactions[incident.transaction_ids[0]]
    assert tx.state == "committed" and tx.swapped and tx.automatic and tx.switch_mode == "hot"
    assert tx.epoch_after == 1 and h.service.epoch("claude") == 1
    # Hot: listed for evidence, never restarted.
    assert {p["paneId"] for p in tx.panes.values()} == {"pane-1", "pane-2"}
    commit = h.events_of("quota_failover.commit")
    assert len(commit) == 1 and commit[0]["payload"]["switchMode"] == "hot"
    assert commit[0]["payload"]["restartStrategy"] == "none"
    state = h.service.state()
    assert state["budget"]["claude"]["used"] == 1
    assert [t["id"] for t in state["transactions"]] == [tx.id]
    # The usage poller was told inside the lock and asked for a fresh read.
    assert h.usage._active_claude_slot == b
    assert h.usage.account_snapshots["claude"][b].get("refreshPending") is True
    assert h.events_of("cli_profiles.changed")[-1]["payload"]["forced"] is False


@pytest.mark.asyncio
async def test_notify_policy_never_switches(h: Harness) -> None:
    b = await _claude_two_accounts(h)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__")
    h.exhausted_reading("claude", "__default__")
    h.headroom_reading("claude", b)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1"))
    assert incident.state == "detected" and incident.auto_allowed and incident.transaction_ids == []
    assert h.vault.switch_calls == []


@pytest.mark.asyncio
async def test_client_cannot_authorise_automatic_without_the_persisted_policy(h: Harness) -> None:
    b = await _claude_two_accounts(h)
    with pytest.raises(qf.FailoverRefused) as err:
        await h.service.begin_switch({
            "agent_key": "claude", "to_slot_id": b, "expected_current_slot_id": "__default__",
            "expected_epoch": 0, "idempotency_key": "k", "automatic": True,
        })
    assert err.value.code == "AUTO_DISABLED" and h.vault.switch_calls == []


@pytest.mark.asyncio
async def test_auto_stops_with_no_candidate_and_never_tries_a_second_one(h: Harness) -> None:
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__")
    h.exhausted_reading("claude", "__default__")
    h.exhausted_reading("claude", b)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1"))
    assert incident.state == "notify-stopped" and incident.reason == "no-candidate"
    assert h.vault.switch_calls == []


@pytest.mark.asyncio
async def test_no_candidate_logs_why_each_account_was_passed_over(
    h: Harness, caplog: pytest.LogCaptureFixture,
) -> None:
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__")
    h.exhausted_reading("claude", "__default__")
    h.exhausted_reading("claude", b)
    with caplog.at_level(logging.INFO, logger="agent_team_backend.quota_failover"):
        incident, _ = await h.service.report(h.report_payload("claude", "pane-1"))
    assert incident.reason == "no-candidate"
    line = next(r.getMessage() for r in caplog.records if "candidates:" in r.getMessage())
    assert "__default__=current/" in line and f"{b}=exhausted/" in line


@pytest.mark.asyncio
async def test_auto_refuses_a_target_that_cannot_sign_in(h: Harness) -> None:
    await h.service.set_policy("auto")
    h.vault.slot_secrets[("claude", "__default__")] = CLAUDE_SECRET
    dead = h.profile("claude", "Dead", secret=None)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__")
    h.exhausted_reading("claude", "__default__")
    h.headroom_reading("claude", dead)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1"))
    assert incident.state == "notify-stopped" and incident.reason == "no-candidate"
    assert h.vault.switch_calls == []
    # Direct request naming it is refused too — the ranking excludes it.
    with pytest.raises(qf.FailoverRefused) as err:
        await h.service.begin_switch({
            "agent_key": "claude", "to_slot_id": dead, "incident_id": incident.id,
            "expected_current_slot_id": "__default__", "expected_epoch": 0,
            "idempotency_key": "k", "automatic": False,
        })
    assert err.value.code == "CANDIDATE_EXCLUDED" and err.value.details["excluded"] == "signed-out"


def _seed_automatic_swaps(h: Harness, ages: list[float]) -> None:
    """Earlier automatic swaps of the claude pool, ``ages`` seconds ago."""
    for i, age in enumerate(ages):
        stub = qf.Incident(agent_key="claude", auth_scope="claude", outgoing_slot_id="x",
                           epoch=0, now=NOW, trusted=True, attribution="pane-history",
                           resets_at=None, window_kind=None, auto_allowed=True)
        t = qf.Transaction(incident=stub, agent_key="claude", auth_scope="claude",
                           from_slot_id="x", to_slot_id="y", automatic=True,
                           idempotency_key=f"old{i}", switch_mode="hot", restart_strategy="none",
                           epoch=0, now=NOW)
        t.state, t.swapped, t.committed_at = "committed", True, NOW - age
        h.service.store.record(t, now=NOW)


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
@pytest.mark.parametrize("earlier", [3, 4])
async def test_auto_switch_has_no_cap_within_five_hours(h: Harness, earlier: int) -> None:
    # The fourth and fifth automatic switch inside five hours still happen:
    # only the 10-minute spacing applies (plan_054cc6 A8).
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    _seed_automatic_swaps(h, [3600 + i * 700 for i in range(earlier)])
    assert h.service.budget("claude", "claude")["nextAllowedAt"] is None
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__", auth_scope="claude")
    h.exhausted_reading("claude", "__default__")
    h.headroom_reading("claude", b)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1"))
    assert incident.state == "settling"
    assert h.vault.switch_calls == [("claude", "__default__", b, None)]
    # `used` counts only the swaps inside the 10-minute gap: just this one.
    assert h.service.budget("claude", "claude")["used"] == 1


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_auto_switch_keeps_the_ten_minute_gap(h: Harness) -> None:
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    _seed_automatic_swaps(h, [300])
    budget = h.service.budget("claude", "claude")
    assert qf._parse_iso(budget["nextAllowedAt"]) == pytest.approx(NOW - 300 + qf.AUTO_MIN_GAP_S)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__")
    h.exhausted_reading("claude", "__default__")
    h.headroom_reading("claude", b)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1"))
    assert incident.state == "notify-stopped" and incident.reason == "auto_budget_exhausted"
    assert h.vault.switch_calls == []
    # Manual switching is independent of the automatic spacing.
    tx = await h.service.begin_switch({
        "agent_key": "claude", "to_slot_id": b, "expected_current_slot_id": "__default__",
        "expected_epoch": 0, "idempotency_key": "manual", "automatic": False,
    })
    assert tx.state == "committed" and len(h.vault.switch_calls) == 1


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_ping_pong_between_two_accounts_stops_and_notifies(h: Harness) -> None:
    # A → B automatically; B runs out after the gap has passed while A has
    # recovered. Without a cap on the count, the chain is what stops the two
    # accounts from bouncing: no switch back, the run stops and says so.
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__", auth_scope="claude")
    h.exhausted_reading("claude", "__default__")
    h.headroom_reading("claude", b)
    first, _ = await h.service.report(h.report_payload("claude", "pane-1"))
    assert h.vault.switch_calls == [("claude", "__default__", b, None)]
    h.clock.advance(qf.AUTO_MIN_GAP_S + 60)
    assert h.service.budget("claude", "claude")["nextAllowedAt"] is None
    h.headroom_reading("claude", "__default__")
    h.pane(s, "t2", "claude", "pane-2", pin=b, auth_scope="claude")
    h.exhausted_reading("claude", b)
    chained, created = await h.service.report(h.report_payload("claude", "pane-2"))
    assert created and chained is not first
    assert chained.state == "notify-stopped" and chained.reason == "chained-exhaustion"
    assert chained.auto_allowed is False and chained.exhausted >= {"__default__", b} and chained.tried == {b}
    assert len(h.vault.switch_calls) == 1
    # The stopped run is announced to the user.
    h.events.clear()
    h.clock.advance(qf.STUCK_REMIND_S)
    await h.service.tick(f"stuck:{chained.id}")
    await asyncio.sleep(0)
    stuck = [e["payload"] for e in h.events_of("quota_failover.stuck")]
    assert [(e["incidentId"], e["reason"]) for e in stuck] == [(chained.id, "chained-exhaustion")]


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_swap_failure_stops_the_run_and_counts_nothing(h: Harness) -> None:
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    h.vault.fail_switch = True
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__")
    h.exhausted_reading("claude", "__default__")
    h.headroom_reading("claude", b)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1"))
    tx = h.service.transactions[incident.transaction_ids[0]]
    assert tx.state == "failed" and tx.reason == "swap-failed" and not tx.swapped
    assert incident.state == "notify-stopped" and incident.reason == "swap-failed"
    assert h.service.budget("claude", "claude")["used"] == 0
    assert h.store.list()["defaults"]["claude"] is None


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_a_credential_store_the_vault_cannot_account_for_stops_without_retry(h: Harness) -> None:
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    real_switch = h.vault.switch

    def refuse(*args: Any, **kwargs: Any) -> None:
        h.vault.switch_calls.append(args[:3] + (kwargs.get("scope"),))
        raise RuntimeError("copilot stores its token in plaintext (storeTokenPlaintext); refusing")

    h.vault.switch = refuse  # type: ignore[method-assign]
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__", auth_scope="claude")
    h.exhausted_reading("claude", "__default__")
    h.headroom_reading("claude", b)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1"))
    tx = h.service.transactions[incident.transaction_ids[0]]
    assert tx.state == "failed" and tx.reason == "credential-source-unknown" and not tx.swapped
    assert incident.state == "notify-stopped" and incident.reason == "credential-source-unknown"
    assert h.service.budget("claude", "claude")["used"] == 0
    assert len(h.vault.switch_calls) == 1  # no second attempt
    h.vault.switch = real_switch  # type: ignore[method-assign]


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_metadata_failure_after_the_swap_is_partial_visible_and_counted(
    h: Harness, monkeypatch: pytest.MonkeyPatch,
) -> None:
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)

    def boom(agent_key: str, profile_id: str | None) -> dict:
        raise RuntimeError("disk full")

    monkeypatch.setattr(h.store, "set_default", boom)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__")
    h.exhausted_reading("claude", "__default__")
    h.headroom_reading("claude", b)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1"))
    tx = h.service.transactions[incident.transaction_ids[0]]
    assert tx.state == "partial" and tx.swapped and tx.reason == "default-persist-failed"
    assert tx.live_identity == {"email": "live@example.com", "signedIn": True}
    assert h.service.budget("claude", "claude")["used"] == 1
    assert h.events_of("quota_failover.commit")[0]["payload"]["state"] == "partial"


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_a_partial_swap_blocks_every_switch_until_reconciled(
    h: Harness, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Data-loss guard: after vault.switch(A -> B) succeeded but the default
    could not be persisted, live is B while the store still says A. A later
    switch reading the store's A as "current" would capture B's live
    credentials INTO A's slot and destroy A's. Both routes must refuse until
    the user reconciles; reconciling moves no credential."""
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    real_set_default = h.store.set_default
    fail = {"on": True}

    def flaky(agent_key: str, profile_id: str | None) -> dict:
        if fail["on"]:
            raise RuntimeError("disk full")
        return real_set_default(agent_key, profile_id)

    monkeypatch.setattr(h.store, "set_default", flaky)
    s = h.session()
    term = h.pane(s, "t1", "claude", "pane-1", pin="__default__", auth_scope="claude", credential_source="vault")
    h.exhausted_reading("claude", "__default__")
    h.headroom_reading("claude", b)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1"))
    tx = h.service.transactions[incident.transaction_ids[0]]
    assert tx.state == "partial" and tx.reason == "default-persist-failed"
    assert h.history.profile_at("pane-1", h.clock.now()) == "__default__"
    assert h.store.list()["defaults"]["claude"] is None            # store: A
    assert h.vault.switch_calls == [("claude", "__default__", b, None)]  # live: B
    pending = h.service.state()["unreconciled"]["claude"]
    assert pending["transactionId"] == tx.id and pending["liveSlotId"] == b
    # The failover route refuses to guess "current".
    with pytest.raises(qf.FailoverRefused) as err:
        await h.service.begin_switch({
            "agent_key": "claude", "to_slot_id": b, "expected_current_slot_id": "__default__",
            "expected_epoch": 1, "idempotency_key": "again", "automatic": False,
        })
    assert err.value.code == "UNRECONCILED_STATE"
    # So does the legacy manual route — with the same code and details.
    monkeypatch.setattr(ws_handlers, "_switch_history", {})
    got = await _call(s, "cli_profiles.set_default", {"agent_key": "claude", "profile_id": b})
    assert not got["ok"] and got["error"]["code"] == "UNRECONCILED_STATE"
    assert len(h.vault.switch_calls) == 1  # A's slot was never overwritten
    # A backend restart still knows.
    again = qf.QuotaFailoverService(h.db, now=h.clock.now)
    assert again.unreconciled("claude")["transactionId"] == tx.id
    # Manual recovery: persist the default that matches the live account. A
    # client naming another account is refused without any change.
    fail["on"] = False
    got = await _call(s, "quota_failover.reconcile", {"agent_key": "claude", "transaction_id": tx.id,
                                                      "live_slot_id": "__default__"})
    assert not got["ok"] and got["error"]["code"] == "BAD_REQUEST"
    assert h.store.list()["defaults"]["claude"] is None and h.service.unreconciled("claude")
    got = await _call(s, "quota_failover.reconcile", {"agent_key": "claude", "transaction_id": tx.id})
    assert got["ok"] and got["payload"]["liveSlotId"] == b
    assert got["payload"]["hotSwitchedPanes"] == [{"paneId": "pane-1", "termId": "t1", "profileId": b}]
    assert h.history.profile_at("pane-1", h.clock.now()) == b
    assert term.metadata["launch_profile_id"] == b
    assert h.store.list()["defaults"]["claude"] == b
    assert h.service.unreconciled("claude") is None
    assert len(h.vault.switch_calls) == 1  # reconciling moved nothing
    assert qf.QuotaFailoverService(h.db, now=h.clock.now).unreconciled("claude") is None
    # Switching works again, from the right "current".
    tx2 = await h.service.begin_switch({
        "agent_key": "claude", "to_slot_id": "__default__", "expected_current_slot_id": b,
        "expected_epoch": h.service.epoch("claude"), "idempotency_key": "back", "automatic": False,
    })
    assert tx2.state == "committed" and h.vault.switch_calls[-1] == ("claude", b, "__default__", None)


@pytest.mark.asyncio
async def test_an_interrupted_swap_needs_the_live_slot_named_to_reconcile(h: Harness) -> None:
    incident = qf.Incident(agent_key="codex", auth_scope="codex", outgoing_slot_id="__default__",
                           epoch=0, now=NOW, trusted=True, attribution="pane-history",
                           resets_at=None, window_kind=None, auto_allowed=True)
    t = qf.Transaction(incident=incident, agent_key="codex", auth_scope="codex",
                       from_slot_id="__default__", to_slot_id="p", automatic=True,
                       idempotency_key="k", switch_mode="restart", restart_strategy="resume",
                       epoch=0, now=NOW)
    t.state = "swapping"
    h.service.store.record(t, now=NOW)  # the process died right after this
    svc = qf.QuotaFailoverService(h.db, now=h.clock.now)
    pending = svc.unreconciled("codex")
    assert pending and pending["liveSlotId"] is None and pending["reason"] == "interrupted-swap"
    with pytest.raises(qf.FailoverRefused) as err:
        await svc.reconcile("codex", t.id)
    assert err.value.code == "BAD_REQUEST"
    p = h.profile("codex", "P")
    c = h.profile("codex", "C")
    # A third account is never a valid answer — no mutation.
    with pytest.raises(qf.FailoverRefused) as err:
        await svc.reconcile("codex", t.id, c)
    assert err.value.code == "BAD_REQUEST" and h.store.list()["defaults"]["codex"] is None
    assert svc.unreconciled("codex") is not None
    # The swap moved between __default__ and "p"; "p" is not a known profile id
    # in this store, so the record's own toSlotId must be re-pointed to a real one.
    svc._unreconciled["codex"]["toSlotId"] = p
    await svc.reconcile("codex", t.id, p)
    assert h.store.list()["defaults"]["codex"] == p and svc.unreconciled("codex") is None


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_changed_events_carry_the_final_incident_state(h: Harness) -> None:
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__", auth_scope="claude")
    h.exhausted_reading("claude", "__default__")
    h.headroom_reading("claude", b)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1"))
    h.events.clear()
    h.clock.advance(5)
    h.service.observe_usage("claude", b, snap("claude", [window("session", 12, 3600, now=h.clock.now()), window("weekly", 12, 86400, now=h.clock.now())], fetched_at=h.clock.now()))
    await asyncio.sleep(0.01)  # observe_usage schedules the broadcast
    changed = h.events_of("quota_failover.changed")
    assert changed, "closing an incident must announce it"
    state = changed[-1]["payload"]
    assert state["incidents"] == []
    final = [i for i in state["recentIncidents"] if i["id"] == incident.id]
    assert final and final[0]["state"] == "ready" and final[0]["reason"] == "quota-confirmed"
    assert final[0]["closedAt"] is not None
    # And the committed transaction a switch-back needs is still there.
    tx = [t for t in state["recentTransactions"] if t["incidentId"] == incident.id]
    assert tx and tx[0]["fromSlotId"] == "__default__" and tx[0]["toSlotId"] == b and tx[0]["epochAfter"] == 1
    # Retention: it ages out after a day.
    h.clock.advance(qf.RECENT_RETENTION_S + 1)
    assert h.service.state()["recentIncidents"] == []


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_audit_write_failure_pauses_automatic_switching(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    real_record = h.service.store.record
    calls = {"n": 0}

    def flaky(tx: qf.Transaction, *, now: float) -> None:
        calls["n"] += 1
        if calls["n"] == 2:  # the post-swap write
            raise RuntimeError("db locked")
        real_record(tx, now=now)

    monkeypatch.setattr(h.service.store, "record", flaky)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__")
    h.exhausted_reading("claude", "__default__")
    h.headroom_reading("claude", b)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1"))
    tx = h.service.transactions[incident.transaction_ids[0]]
    assert tx.state == "partial" and tx.reason == "audit-write-failed" and tx.swapped
    assert h.service.audit_degraded
    # The intent row still counts, and the next automatic attempt is refused.
    assert h.service.budget("claude", "claude")["used"] == 1
    with pytest.raises(qf.FailoverRefused) as err:
        await h.service.begin_switch({
            "agent_key": "claude", "to_slot_id": "__default__", "expected_current_slot_id": b,
            "expected_epoch": 1, "idempotency_key": "k2", "automatic": True,
        }, _internal=True)
    assert err.value.code == "AUTO_BUDGET_UNVERIFIABLE"


@pytest.mark.asyncio
async def test_stale_epoch_and_stale_state_and_force_are_refused(h: Harness) -> None:
    b = await _claude_two_accounts(h)
    base = {"agent_key": "claude", "to_slot_id": b, "idempotency_key": "k", "automatic": False}
    with pytest.raises(qf.FailoverRefused) as err:
        await h.service.begin_switch({**base, "expected_current_slot_id": "__default__",
                                      "expected_epoch": 0, "force": True})
    assert err.value.code == "BAD_REQUEST"
    with pytest.raises(qf.FailoverRefused) as err:
        await h.service.begin_switch({**base, "expected_current_slot_id": "__default__"})
    assert err.value.code == "BAD_REQUEST"
    with pytest.raises(qf.FailoverRefused) as err:
        await h.service.begin_switch({**base, "expected_current_slot_id": "__default__",
                                      "expected_epoch": 7})
    assert err.value.code == "STALE_EPOCH"
    with pytest.raises(qf.FailoverRefused) as err:
        await h.service.begin_switch({**base, "expected_current_slot_id": b, "expected_epoch": 0})
    assert err.value.code == "STALE_STATE"
    assert h.vault.switch_calls == []


@pytest.mark.asyncio
async def test_manual_route_cancels_pending_proposals_and_bumps_the_epoch(h: Harness) -> None:
    await h.service.set_policy("auto")
    h.vault.slot_secrets[("codex", "__default__")] = "secret"
    b = h.profile("codex", "B")
    s = h.session()
    h.pane(s, "t1", "codex", "pane-1", pin="__default__", auth_scope="codex")
    h.exhausted_reading("codex", "__default__")
    h.headroom_reading("codex", b)
    incident, _ = await h.service.report(h.report_payload("codex", "pane-1"))
    tx = h.service.transactions[incident.transaction_ids[0]]
    assert tx.state == "preparing" and incident.state == "waiting-safe"
    await h.service.on_manual_switch("codex", b)
    assert tx.state == "cancelled" and tx.reason == "manual-switch"
    assert incident.state == "notify-stopped" and h.service.epoch("codex") == 1
    # An old button (epoch 0) can no longer commit.
    with pytest.raises(qf.FailoverRefused) as err:
        await h.service.begin_switch({
            "agent_key": "codex", "to_slot_id": b, "expected_current_slot_id": "__default__",
            "expected_epoch": 0, "idempotency_key": "old-button", "automatic": False,
        })
    assert err.value.code == "STALE_EPOCH"
    assert h.vault.switch_calls == []


# ── restart vendors: prepare → ack → commit ─────────────────────────────────

async def _codex_incident(h: Harness, *, panes: list[tuple[app.Session, str, str]]) -> tuple[qf.Incident, qf.Transaction, str]:
    await h.service.set_policy("auto")
    h.vault.slot_secrets[("codex", "__default__")] = "secret"
    b = h.profile("codex", "B")
    for session, term_id, pane_id in panes:
        h.pane(session, term_id, "codex", pane_id, pin="__default__", auth_scope="codex",
               workspace=f"/ws-{pane_id}")
    h.exhausted_reading("codex", "__default__")
    h.headroom_reading("codex", b)
    incident, _ = await h.service.report(h.report_payload("codex", panes[0][2]))
    tx = h.service.transactions[incident.transaction_ids[0]]
    return incident, tx, b


def _ready(tx_id: str, pane_id: str, session_id: str = "sess-1") -> dict[str, Any]:
    return {"transaction_id": tx_id, "pane_id": pane_id, "ready": True, "idle": "turn-boundary",
            "resume": {"resumable": True, "session_id": session_id}}


def _restarted_pane(h: Harness, owner: app.Session, tx: qf.Transaction,
                    pane_id: str, term_id: str) -> None:
    pane = tx.panes[pane_id]
    term = h.pane(owner, term_id, tx.agent_key, pane_id, auth_scope=tx.auth_scope,
                  workspace=pane["workspacePath"], credential_source="vault",
                  started=tx.committed_monotonic + 0.5)
    term.metadata.update(launch_profile_id=tx.to_slot_id, credential_epoch=tx.epoch_after)
    app.attribution.register_pane(pane_id, vendor=tx.agent_key, cwd=pane["workspacePath"],
                                  explicit_session_id=pane["sessionId"], defer_baseline=True)


@pytest.mark.asyncio
async def test_restart_vendor_collects_every_window_and_commits_only_when_all_ready(h: Harness) -> None:
    s1, s2 = h.session(), h.session()
    incident, tx, b = await _codex_incident(h, panes=[(s1, "t1", "pane-1"), (s2, "t2", "pane-2")])
    assert tx.state == "preparing" and tx.restart_strategy == "resume"
    # Each owner got a prepare naming only its panes; the credentials are untouched.
    prep1 = [m for m in s1.websocket.sent if m["type"] == "quota_failover.prepare"]
    prep2 = [m for m in s2.websocket.sent if m["type"] == "quota_failover.prepare"]
    assert [p["paneId"] for p in prep1[0]["payload"]["panes"]] == ["pane-1"]
    assert [p["paneId"] for p in prep2[0]["payload"]["panes"]] == ["pane-2"]
    assert prep1[0]["payload"]["restartStrategy"] == "resume"
    assert h.vault.switch_calls == []
    await h.service.ack(_ready(tx.id, "pane-1"))
    assert tx.state == "preparing" and h.vault.switch_calls == []
    await h.service.ack(_ready(tx.id, "pane-2", "sess-2"))
    assert tx.state == "committed" and tx.swapped
    assert h.vault.switch_calls == [("codex", "__default__", b, None)]
    commit = h.events_of("quota_failover.commit")[0]["payload"]
    assert {p["paneId"] for p in commit["panes"]} == {"pane-1", "pane-2"}
    assert commit["restartStrategy"] == "resume" and commit["switchMode"] == "restart"
    assert incident.state == "settling"
    assert h.service.state()["budget"]["codex"]["used"] == 1


@pytest.mark.asyncio
async def test_a_busy_pane_parks_the_transaction_instead_of_cancelling_it(h: Harness) -> None:
    s = h.session()
    incident, tx, b = await _codex_incident(h, panes=[(s, "t1", "pane-1"), (s, "t2", "pane-2")])
    await h.service.ack(_ready(tx.id, "pane-1"))
    await h.service.ack({"transaction_id": tx.id, "pane_id": "pane-2", "ready": False, "reason": "busy"})
    assert tx.state == "waiting-safe" and incident.state == "waiting-safe"
    assert h.vault.switch_calls == []
    # Waiting costs no budget and does not retry on a timer; the window
    # re-acks when the pane reaches its turn boundary.
    assert h.service.budget("codex", "codex")["used"] == 0
    await h.service.ack(_ready(tx.id, "pane-2", "sess-2"))
    assert tx.state == "committed" and len(h.vault.switch_calls) == 1


@pytest.mark.asyncio
async def test_readiness_needs_explicit_resume_data(h: Harness) -> None:
    s = h.session()
    incident, tx, _ = await _codex_incident(h, panes=[(s, "t1", "pane-1")])
    await h.service.ack({"transaction_id": tx.id, "pane_id": "pane-1", "ready": True,
                         "idle": "turn-boundary", "resume": {}})
    assert tx.state == "cancelled" and tx.reason == "pane-resume-data-missing"
    assert incident.state == "notify-stopped" and h.vault.switch_calls == []


@pytest.mark.asyncio
async def test_automatic_readiness_needs_a_turn_boundary_not_silence(h: Harness) -> None:
    s = h.session()
    incident, tx, _ = await _codex_incident(h, panes=[(s, "t1", "pane-1")])
    payload = _ready(tx.id, "pane-1")
    payload.pop("idle")
    await h.service.ack(payload)
    assert tx.state == "cancelled" and tx.reason == "pane-idle-unverified"
    assert h.vault.switch_calls == []


@pytest.mark.asyncio
async def test_a_pane_that_cannot_resume_stops_the_run_without_touching_credentials(h: Harness) -> None:
    s = h.session()
    incident, tx, _ = await _codex_incident(h, panes=[(s, "t1", "pane-1"), (s, "t2", "pane-2")])
    await h.service.ack(_ready(tx.id, "pane-1"))
    await h.service.ack({"transaction_id": tx.id, "pane_id": "pane-2", "ready": False,
                         "reason": "not-resumable"})
    assert tx.state == "cancelled" and tx.reason == "pane-not-resumable"
    assert incident.state == "notify-stopped" and h.vault.switch_calls == []
    assert h.service.budget("codex", "codex")["used"] == 0


# ── a pane parked on a prompt stays behind (12-20 five-hour stall) ────────────
#
# 12-20 five-hour stall; design B decided by the CEO (Navide指揮) under the
# user's authority (12-20 12:24)
# (fix/failover-stall-0259 → feat/failover-per-pane-0259): a pane waiting on a permission prompt or a
# question no longer cancels an automatic switch. It stays on its account, the
# others move, and once it is free it alone follows the account the pool is on.

async def _claude_restart_incident(h: Harness, *, panes: int) -> tuple[qf.Incident, qf.Transaction, str, app.Session]:
    """Claude (each account in its own config dir): ``panes`` panes on the
    spent Default, B with headroom; the automatic run is preparing."""
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    s = h.session()
    for i in range(panes):
        h.pane(s, f"t{i}", "claude", f"pane-{i}", pin="__default__", auth_scope="claude",
               workspace=f"/ws-pane-{i}")
    h.exhausted_reading("claude", "__default__")
    h.headroom_reading("claude", b)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-0"))
    tx = h.service.transactions[incident.transaction_ids[0]]
    assert tx.state == "preparing" and tx.switch_mode == "restart" and tx.restart_strategy == "resume"
    return incident, tx, b, s


def _prompt(tx_id: str, pane_id: str) -> dict[str, Any]:
    return {"transaction_id": tx_id, "pane_id": pane_id, "ready": False, "reason": "permission-pending"}


async def _held_after_commit(h: Harness) -> tuple[qf.Incident, qf.Transaction, str, app.Session]:
    """pane-1 waits on a prompt, pane-0 answered ready: the switch to B went
    through without pane-1."""
    incident, tx, b, s = await _claude_restart_incident(h, panes=2)
    await h.service.ack(_prompt(tx.id, "pane-1"))
    await h.service.ack(_ready(tx.id, "pane-0", session_id="sess-0"))
    assert tx.state == "committed" and tx.swapped and "pane-1" in tx.deferred_panes
    return incident, tx, b, s


def _follow_of(h: Harness, tx: qf.Transaction, pane_id: str) -> qf.Transaction:
    return h.service.transactions[tx.deferred_panes[pane_id]["followTransactionId"]]


@pytest.mark.asyncio
async def test_one_pane_on_a_permission_prompt_stays_behind_while_the_rest_switch(
    h: Harness, caplog: pytest.LogCaptureFixture,
) -> None:
    """12-20 reproduction (fix/failover-stall-0259): 33 panes on a spent
    account, one waiting on a permission prompt cancelled the automatic switch
    4 s in and the account stayed spent for 5 hours. This test pinned that
    behavior (as test_one_pane_on_a_permission_prompt_stops_the_whole_run_for_good)
    until the change for the 12-20 five-hour stall (design B decided by the
    CEO (Navide指揮) under the user's authority (12-20 12:24)) replaced it: the other 32 switch, and once the waiting pane is answered it
    alone switches and resumes. (That each restarted pane is told to carry on
    is the window's part: useQuotaFailover / App.quotaFailover tests.)"""
    incident, tx, b, s = await _claude_restart_incident(h, panes=33)
    for i in range(11):
        await h.service.ack(_ready(tx.id, f"pane-{i}", session_id=f"sess-{i}"))
    with caplog.at_level(logging.INFO, logger="agent_team_backend.quota_failover"):
        await h.service.ack(_prompt(tx.id, "pane-11"))
        assert tx.state == "preparing" and incident.state == "waiting-safe"
        for i in range(12, 33):
            await h.service.ack(_ready(tx.id, f"pane-{i}", session_id=f"sess-{i}"))
    assert tx.state == "committed" and tx.swapped and incident.state == "settling"
    assert h.store.list()["defaults"]["claude"] == b
    assert h.service.budget("claude", "claude")["used"] == 1
    # Restarted: the other 32. Held: pane-11, on its account, its prompt untouched.
    commit = h.events_of("quota_failover.commit")[0]["payload"]
    assert len(commit["panes"]) == 32 and "pane-11" not in {p["paneId"] for p in commit["panes"]}
    assert set(tx.deferred_panes) == {"pane-11"} and tx.deferred_panes["pane-11"]["ack"] == "deferred"
    # Nothing stopped: no stop log line, nobody named as blocking.
    messages = [r.getMessage() for r in caplog.records]
    assert not any("is not ready" in m or "stopped (" in m for m in messages)
    assert any("waits on a prompt" in m and "pane-11" in m for m in messages)
    assert incident.blocked_pane is None
    # The 32 come back on B.
    for i in (j for j in range(33) if j != 11):
        _restarted_pane(h, s, tx, f"pane-{i}", f"t{i}-new")
        await h.service.settle({"transaction_id": tx.id, "pane_id": f"pane-{i}", "outcome": "resumed",
                                "session_id": f"sess-{i}", "term_id": f"t{i}-new"})
    assert all(p["settle"] == "resumed" for p in tx.panes.values()) and len(tx.panes) == 32
    # pane-11 is answered: it alone switches to B and resumes its conversation.
    h.events.clear()
    await h.service.ack(_ready(tx.id, "pane-11", session_id="sess-11"))
    follow = _follow_of(h, tx, "pane-11")
    commits = [e["payload"] for e in h.events_of("quota_failover.commit")]
    assert [[p["paneId"] for p in c["panes"]] for c in commits] == [["pane-11"]]
    assert commits[0]["toSlotId"] == b and commits[0]["followsTransactionId"] == tx.id
    _restarted_pane(h, s, follow, "pane-11", "t11-new")
    await h.service.settle({"transaction_id": follow.id, "pane_id": "pane-11", "outcome": "resumed",
                            "session_id": "sess-11", "term_id": "t11-new"})
    assert follow.panes["pane-11"]["settle"] == "resumed" and follow.closed_at is not None
    assert h.service.budget("claude", "claude")["used"] == 1
    await asyncio.sleep(0)
    assert h.events_of("quota_failover.stuck") == []


@pytest.mark.asyncio
async def test_a_held_pane_never_answered_is_left_alone_and_the_wait_expires(
    h: Harness, caplog: pytest.LogCaptureFixture,
) -> None:
    """3a: the rest of the run completes; the held pane is never switched and
    nothing answers its prompt; the wait ends like a stopped run does."""
    incident, tx, b, s = await _held_after_commit(h)
    _restarted_pane(h, s, tx, "pane-0", "t0-new")
    await h.service.settle({"transaction_id": tx.id, "pane_id": "pane-0", "outcome": "resumed",
                            "session_id": "sess-0", "term_id": "t0-new"})
    h.clock.advance(5)
    h.headroom_reading("claude", b)
    h.service.observe_usage("claude", b, h.usage.account_snapshots["claude"][b])
    assert not incident.open and incident.state == "ready" and incident.reason == "quota-confirmed"
    key = f"deferred:{tx.id}:pane-1"
    assert key in h.service._timers
    expires = h.service._deferred_expires(incident, tx.deferred_panes["pane-1"])
    h.events.clear()
    # Still within its wait: nothing is said, nobody is named.
    h.clock.advance(qf.DEFERRED_WAIT_S - 60)
    await h.service.tick(key)
    await asyncio.sleep(0)
    assert h.events_of("quota_failover.stuck") == []
    # The wait ran out: for this pane the run stands still, so it is logged
    # and named (the stall log line and reminder of 7a0f10096).
    h.clock.advance(60)
    with caplog.at_level(logging.INFO, logger="agent_team_backend.quota_failover"):
        await h.service.tick(key)
    line = next(r.getMessage() for r in caplog.records if "is still not ready" in r.getMessage())
    assert incident.id in line and "pane-permission-pending" in line and "pane-1" in line and tx.id in line
    await asyncio.sleep(0)
    reminders = [e["payload"] for e in h.events_of("quota_failover.stuck")]
    assert [(e["final"], e["reminders"], e["blockedPane"]["paneId"]) for e in reminders] == [(False, 1, "pane-1")]
    assert reminders[0]["reason"] == "pane-permission-pending" and reminders[0]["expiresAt"] == iso(expires)
    # The wait is bounded like a stopped run: STUCK_EXPIRE_S, or the old
    # account's reset if that comes first (here, an hour in).
    assert expires < tx.deferred_panes["pane-1"]["deferredAt"] + qf.STUCK_REMIND_S + qf.STUCK_REMIND_EVERY_S
    assert key in h.service._timers
    h.clock.t = expires
    await h.service.tick(key)
    await asyncio.sleep(0)
    final = h.events_of("quota_failover.stuck")[-1]["payload"]
    assert final["final"] is True and final["reason"] == "pane-permission-pending"
    # Its notice says, in the user's words, that it was never answered.
    assert final["heldPane"] == {"paneId": "pane-1", "workspacePath": tx.deferred_panes["pane-1"]["workspacePath"],
                                 "end": "unanswered"}
    held = tx.deferred_panes["pane-1"]
    assert held["follow"] == "stayed" and held["followReason"] == "stuck-expired"
    assert key not in h.service._timers
    # Answered after that: nothing moves any more.
    await h.service.ack(_ready(tx.id, "pane-1", session_id="sess-1"))
    assert incident.transaction_ids == [tx.id] and h.events_of("quota_failover.commit") == []


@pytest.mark.asyncio
async def test_a_held_pane_that_closes_stops_waiting_quietly(h: Harness) -> None:
    incident, tx, _b, s = await _held_after_commit(h)
    s.terminals.registry["t1"].closed = True  # type: ignore[attr-defined]
    h.events.clear()
    h.clock.advance(qf.DEFERRED_WAIT_S)
    await h.service.tick(f"deferred:{tx.id}:pane-1")
    await asyncio.sleep(0)
    assert tx.deferred_panes["pane-1"]["follow"] == "closed"
    assert h.events_of("quota_failover.stuck") == []


@pytest.mark.asyncio
async def test_a_held_pane_follows_alone_once_answered_without_a_second_swap(h: Harness) -> None:
    """Step 2: answered, the pane alone moves to the account the run moved to,
    resuming its conversation. No credential moves and the default stays, so it
    is not a second automatic swap: the budget stays at one, and the 600 s gap
    does not hold it."""
    incident, tx, b, s = await _held_after_commit(h)
    assert h.service._budget_retry_after("claude", "claude") > 0
    h.events.clear()
    await h.service.ack(_ready(tx.id, "pane-1", session_id="sess-1"))
    follow = _follow_of(h, tx, "pane-1")
    assert follow.follows == tx.id and follow.incident_id == incident.id
    assert follow.state == "committed" and follow.swapped and not follow.automatic
    assert (follow.from_slot_id, follow.to_slot_id) == ("__default__", b)
    assert follow.epoch_after == tx.epoch_after == h.service.epoch("claude")
    assert list(follow.panes) == ["pane-1"] and follow.panes["pane-1"]["sessionId"] == "sess-1"
    commit = h.events_of("quota_failover.commit")
    assert len(commit) == 1 and commit[0]["payload"]["followsTransactionId"] == tx.id
    assert [p["paneId"] for p in commit[0]["payload"]["panes"]] == ["pane-1"]
    assert commit[0]["payload"]["toSlotId"] == b
    assert h.service.budget("claude", "claude")["used"] == 1
    assert h.store.list()["defaults"]["claude"] == b and h.service.epoch("claude") == tx.epoch_after
    assert f"deferred:{tx.id}:pane-1" not in h.service._timers
    # The restart is proven and settled like any other; then the follow-up ends.
    _restarted_pane(h, s, follow, "pane-1", "t1-new")
    await h.service.settle({"transaction_id": follow.id, "pane_id": "pane-1", "outcome": "resumed",
                            "session_id": "sess-1", "term_id": "t1-new"})
    assert follow.closed_at is not None and follow.panes["pane-1"]["settle"] == "resumed"
    # The same answer again (another window): no second follow-up.
    await h.service.ack(_ready(tx.id, "pane-1", session_id="sess-1"))
    assert len(h.events_of("quota_failover.commit")) == 1


@pytest.mark.asyncio
async def test_a_held_pane_still_waiting_changes_nothing(h: Harness) -> None:
    incident, tx, _b, _s = await _held_after_commit(h)
    h.events.clear()
    for reason in ("permission-pending", "busy", "input-pending"):
        await h.service.ack({"transaction_id": tx.id, "pane_id": "pane-1", "ready": False, "reason": reason})
    assert "follow" not in tx.deferred_panes["pane-1"] and incident.transaction_ids == [tx.id]
    assert h.events == []


@pytest.mark.asyncio
async def test_a_held_pane_follows_the_account_the_pool_is_on_now(h: Harness) -> None:
    """3b: the pool moved again (here by hand) while the prompt waited: the
    pane follows the active account, not the run's old target."""
    incident, tx, b, _s = await _held_after_commit(h)
    c = h.profile("claude", "C", secret=CLAUDE_SECRET)
    h.headroom_reading("claude", c)
    h.store.set_default("claude", c)
    await h.service.on_manual_switch("claude", c)
    await h.service.ack(_ready(tx.id, "pane-1", session_id="sess-1"))
    follow = _follow_of(h, tx, "pane-1")
    assert (follow.from_slot_id, follow.to_slot_id) == ("__default__", c)
    assert follow.epoch_after == h.service.epoch("claude") != tx.epoch_after
    assert h.service.budget("claude", "claude")["used"] == 1


@pytest.mark.asyncio
async def test_a_held_pane_is_never_moved_onto_a_spent_account(h: Harness) -> None:
    """3b: the account the pool is on ran out meanwhile: the pane stays where it
    is and the user is told, instead of landing on a spent account."""
    incident, tx, b, _s = await _held_after_commit(h)
    h.exhausted_reading("claude", b)
    h.events.clear()
    await h.service.ack(_ready(tx.id, "pane-1", session_id="sess-1"))
    await asyncio.sleep(0)
    held = tx.deferred_panes["pane-1"]
    assert held["follow"] == "stayed" and held["followReason"] == "no-candidate"
    assert incident.transaction_ids == [tx.id] and h.events_of("quota_failover.commit") == []
    told = [e["payload"] for e in h.events_of("quota_failover.stuck")]
    assert [(e["final"], e["reason"]) for e in told] == [(True, "no-candidate")]
    assert "pane-1" in told[0]["paneIds"]
    assert told[0]["heldPane"]["paneId"] == "pane-1" and told[0]["heldPane"]["end"] == "no-account"


@pytest.mark.asyncio
async def test_a_held_pane_that_cannot_be_moved_is_told_as_a_failed_switch(h: Harness) -> None:
    """Answered, but it cannot be brought back on its conversation: it stays,
    and the notice says the switch failed (not a reason code)."""
    incident, tx, _b, _s = await _held_after_commit(h)
    h.events.clear()
    await h.service.ack({"transaction_id": tx.id, "pane_id": "pane-1", "ready": False, "reason": "not-resumable"})
    await asyncio.sleep(0)
    held = tx.deferred_panes["pane-1"]
    assert held["follow"] == "stayed" and held["followReason"] == "pane-not-resumable"
    told = [e["payload"] for e in h.events_of("quota_failover.stuck")]
    assert [(e["final"], e["heldPane"]["paneId"], e["heldPane"]["end"]) for e in told] == [(True, "pane-1", "failed")]


@pytest.mark.asyncio
async def test_a_held_pane_stays_when_the_pool_is_back_on_its_account(h: Harness) -> None:
    incident, tx, _b, _s = await _held_after_commit(h)
    h.store.set_default("claude", None)
    await h.service.on_manual_switch("claude", None)
    h.events.clear()
    await h.service.ack(_ready(tx.id, "pane-1", session_id="sess-1"))
    await asyncio.sleep(0)
    assert tx.deferred_panes["pane-1"]["follow"] == "current"
    assert h.events_of("quota_failover.commit") == [] and h.events_of("quota_failover.stuck") == []


@pytest.mark.asyncio
async def test_a_failed_follow_up_offers_the_retry_and_leaves_the_others_alone(h: Harness) -> None:
    """3c: the held pane's restart fails: reported like a pane of the switch
    (resume-failed, retry possible); the panes the switch moved are unaffected."""
    incident, tx, b, s = await _held_after_commit(h)
    _restarted_pane(h, s, tx, "pane-0", "t0-new")
    await h.service.settle({"transaction_id": tx.id, "pane_id": "pane-0", "outcome": "resumed",
                            "session_id": "sess-0", "term_id": "t0-new"})
    h.clock.advance(5)
    h.headroom_reading("claude", b)
    h.service.observe_usage("claude", b, h.usage.account_snapshots["claude"][b])
    assert incident.state == "ready" and not incident.open
    await h.service.ack(_ready(tx.id, "pane-1", session_id="sess-1"))
    follow = _follow_of(h, tx, "pane-1")
    await h.service.settle({"transaction_id": follow.id, "pane_id": "pane-1", "outcome": "failed",
                            "reason": "missing-session"})
    assert follow.state == "partial" and follow.reason == "resume-failed" and follow.closed_at is None
    assert incident.state == "notify-stopped" and incident.reason == "resume-failed"
    assert tx.state == "committed" and tx.panes["pane-0"]["settle"] == "resumed"
    # The retry is the existing one: a new spawn for the failed pane is accepted.
    h.service.validate_restart_spawn(
        follow.id, "pane-1", owner=s, agent_key="claude",
        metadata={"workspace_path": "/ws-pane-1", "auth_scope": "claude", "credential_source": "vault",
                  "launch_profile_id": b, "credential_epoch": follow.epoch_after,
                  "credential_store_id": follow.panes["pane-1"].get("credentialStoreId")},
    )


@pytest.mark.asyncio
async def test_a_failed_follow_up_does_not_close_a_run_still_settling(h: Harness) -> None:
    """3c, early answer: the run's own restarts are still coming back; the held
    pane's failure leaves them (and the run) as they are."""
    incident, tx, _b, _s = await _held_after_commit(h)
    await h.service.ack(_ready(tx.id, "pane-1", session_id="sess-1"))
    follow = _follow_of(h, tx, "pane-1")
    await h.service.settle({"transaction_id": follow.id, "pane_id": "pane-1", "outcome": "failed",
                            "reason": "missing-session"})
    assert follow.state == "partial" and follow.closed_at is None
    assert incident.open and incident.state == "settling"
    assert tx.closed_at is None and tx.state == "committed"


@pytest.mark.asyncio
async def test_a_held_pane_answered_before_the_commit_moves_with_the_rest(h: Harness) -> None:
    incident, tx, _b, _s = await _claude_restart_incident(h, panes=2)
    await h.service.ack(_prompt(tx.id, "pane-1"))
    await h.service.ack(_prompt(tx.id, "pane-1"))  # asked again: still held, nothing else
    assert "pane-1" in tx.deferred_panes and tx.state == "preparing"
    await h.service.ack(_ready(tx.id, "pane-1", session_id="sess-1"))
    assert tx.deferred_panes == {} and tx.panes["pane-1"]["ack"] == "ready"
    await h.service.ack(_ready(tx.id, "pane-0", session_id="sess-0"))
    assert tx.state == "committed"
    commit = h.events_of("quota_failover.commit")[0]["payload"]
    assert {p["paneId"] for p in commit["panes"]} == {"pane-0", "pane-1"}


@pytest.mark.asyncio
async def test_a_prompt_still_stops_a_vendor_with_one_shared_credential(h: Harness) -> None:
    """Design B needs each account in its own config dir: where the switch moves
    the one shared credential (codex without account homes), no pane can stay
    on the old account, so a prompt still stops the run as before."""
    s = h.session()
    incident, tx, _ = await _codex_incident(h, panes=[(s, "t1", "pane-1"), (s, "t2", "pane-2")])
    await h.service.ack(_ready(tx.id, "pane-1"))
    await h.service.ack(_prompt(tx.id, "pane-2"))
    assert tx.state == "cancelled" and tx.reason == "pane-permission-pending"
    assert incident.state == "notify-stopped" and h.vault.switch_calls == []
    assert tx.deferred_panes == {}
    # The run really stops here, so the pane is still named (7a0f10096).
    assert incident.blocked_pane is not None and incident.blocked_pane["paneId"] == "pane-2"


@pytest.mark.asyncio
async def test_a_prompt_still_stops_a_manual_switch(h: Harness) -> None:
    """Manual switches are unchanged: the user asked for all panes at once."""
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    s = h.session()
    h.pane(s, "t0", "claude", "pane-0", pin="__default__", auth_scope="claude")
    h.pane(s, "t1", "claude", "pane-1", pin="__default__", auth_scope="claude")
    tx = await h.service.begin_switch({
        "agent_key": "claude", "to_slot_id": b, "expected_current_slot_id": "__default__",
        "expected_epoch": 0, "idempotency_key": "m", "automatic": False,
    })
    await h.service.ack(_prompt(tx.id, "pane-1"))
    assert tx.state == "cancelled" and tx.reason == "pane-permission-pending"
    assert tx.deferred_panes == {}


@pytest.mark.asyncio
async def test_a_stuck_notice_names_no_pane_for_a_stop_it_did_not_cause(h: Harness) -> None:
    incident = await _stopped_claude_incident(h)
    h.clock.advance(qf.STUCK_REMIND_S)
    await h.service.tick(f"stuck:{incident.id}")
    await asyncio.sleep(0)
    assert [e["payload"]["blockedPane"] for e in h.events_of("quota_failover.stuck")] == [None]


@pytest.mark.asyncio
async def test_a_pane_spawned_during_prepare_joins_the_switch(h: Harness) -> None:
    """12-11: a pane opened while the switch waited cancelled the whole
    automatic switch for good (new-pane-during-prepare), and the exhausted
    account stayed live until someone switched by hand. The new pane is
    queued into the switch instead: asked like the others, then committed."""
    s = h.session()
    incident, tx, _ = await _codex_incident(h, panes=[(s, "t1", "pane-1")])
    h.pane(s, "t-new", "codex", "pane-new", pin="__default__", auth_scope="codex")
    sent_before = len(s.websocket.sent)  # type: ignore[attr-defined]
    await h.service.ack(_ready(tx.id, "pane-1"))
    assert tx.open and tx.state == "waiting-safe" and incident.open
    assert tx.panes["pane-new"]["ack"] == "busy" and h.vault.switch_calls == []
    await h.service.tick(f"recommit:{tx.id}")
    asked = [m for m in s.websocket.sent[sent_before:] if m["type"] == "quota_failover.prepare"]  # type: ignore[attr-defined]
    assert len(asked) == 1 and [p["paneId"] for p in asked[0]["payload"]["panes"]] == ["pane-new"]
    await h.service.ack(_ready(tx.id, "pane-new", "sess-new"))
    assert tx.state == "committed" and len(h.vault.switch_calls) == 1


@pytest.mark.asyncio
async def test_a_turn_starting_after_the_ack_waits_then_switches(h: Harness) -> None:
    """12-06: one pane of 38 turned busy between its ack and the commit, and
    the whole automatic switch was cancelled for good. Busy waits instead."""
    s = h.session()
    incident, tx, _ = await _codex_incident(h, panes=[(s, "t1", "pane-1"), (s, "t2", "pane-2")])
    h.activity["pane-1"] = {"event_type": "agent_active", "text": "", "ts_monotonic": 1.0}
    await h.service.ack(_ready(tx.id, "pane-2", "sess-2"))
    await h.service.ack(_ready(tx.id, "pane-1"))
    assert tx.state == "waiting-safe" and tx.open
    assert incident.state == "waiting-safe" and incident.open
    assert tx.panes["pane-1"]["ack"] == "busy" and tx.panes["pane-2"]["ack"] == "ready"
    assert h.vault.switch_calls == []
    # Still working: the backend looks again later and asks nobody yet.
    sent_before = len(s.websocket.sent)  # type: ignore[attr-defined]
    await h.service.tick(f"recommit:{tx.id}")
    assert tx.state == "waiting-safe"
    assert [m for m in s.websocket.sent[sent_before:] if m["type"] == "quota_failover.prepare"] == []  # type: ignore[attr-defined]
    # The turn ends: the parked pane alone is asked again, and its ready commits.
    h.activity["pane-1"] = {"event_type": "turn_complete", "text": "", "ts_monotonic": 2.0}
    await h.service.tick(f"recommit:{tx.id}")
    again = [m for m in s.websocket.sent[sent_before:] if m["type"] == "quota_failover.prepare"]  # type: ignore[attr-defined]
    assert len(again) == 1 and [p["paneId"] for p in again[0]["payload"]["panes"]] == ["pane-1"]
    await h.service.ack(_ready(tx.id, "pane-1"))
    assert tx.state == "committed" and len(h.vault.switch_calls) == 1


@pytest.mark.asyncio
async def test_a_pane_busy_at_every_commit_still_ends_at_the_wait_ceiling(h: Harness) -> None:
    """ack() disarms the ceiling before each commit; a second park must arm it
    again, or a pane that keeps reading busy holds the run open for good."""
    s = h.session()
    incident, tx, _ = await _codex_incident(h, panes=[(s, "t1", "pane-1")])
    h.activity["pane-1"] = {"event_type": "agent_active", "text": "", "ts_monotonic": 1.0}
    await h.service.ack(_ready(tx.id, "pane-1"))  # commit -> busy -> parked
    assert tx.state == "waiting-safe"
    h.activity["pane-1"] = {"event_type": "turn_complete", "text": "", "ts_monotonic": 2.0}
    await h.service.tick(f"recommit:{tx.id}")
    h.activity["pane-1"] = {"event_type": "agent_active", "text": "", "ts_monotonic": 3.0}
    await h.service.ack(_ready(tx.id, "pane-1"))  # commit again -> busy again
    assert tx.state == "waiting-safe" and tx.id in h.service._timers
    await h.service.tick(tx.id)
    assert tx.state == "cancelled" and tx.reason == "wait-timeout"
    assert incident.state == "notify-stopped" and h.vault.switch_calls == []


@pytest.mark.asyncio
async def test_a_parked_pane_closed_while_waiting_drops_out_and_the_switch_goes_on(h: Harness) -> None:
    s = h.session()
    incident, tx, _ = await _codex_incident(h, panes=[(s, "t1", "pane-1"), (s, "t2", "pane-2")])
    h.activity["pane-1"] = {"event_type": "agent_active", "text": "", "ts_monotonic": 1.0}
    await h.service.ack(_ready(tx.id, "pane-2", "sess-2"))
    await h.service.ack(_ready(tx.id, "pane-1"))
    assert tx.state == "waiting-safe"
    s.terminals.registry["t1"].closed = True  # type: ignore[attr-defined]
    h.owners.pop("t1")
    await h.service.tick(f"recommit:{tx.id}")
    assert "pane-1" not in tx.panes
    assert tx.state == "committed" and len(h.vault.switch_calls) == 1


@pytest.mark.asyncio
async def test_prepare_and_wait_deadlines_stop_the_run(h: Harness) -> None:
    s = h.session()
    incident, tx, _ = await _codex_incident(h, panes=[(s, "t1", "pane-1")])
    await h.service.tick(tx.id)
    assert tx.state == "cancelled" and tx.reason == "prepare-timeout"
    assert incident.state == "notify-stopped" and incident.reason == "prepare-timeout"
    # waiting-safe has its own ceiling
    h.service.incidents.clear(); h.service.transactions.clear(); h.service._idempotency.clear()
    h.vault.switch_calls.clear()
    incident2, tx2, _ = await _codex_incident(h, panes=[(s, "t1", "pane-1")])
    await h.service.ack({"transaction_id": tx2.id, "pane_id": "pane-1", "ready": False, "reason": "busy"})
    assert tx2.state == "waiting-safe"
    await h.service.tick(tx2.id)
    assert tx2.state == "cancelled" and tx2.reason == "wait-timeout"
    assert h.vault.switch_calls == []


@pytest.mark.asyncio
async def test_deadlines_fire_from_the_running_event_loop_without_a_manual_tick(
    h: Harness, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The timers are armed with loop.call_later inside the handlers, so in the
    # real app they fire on their own; this drives one through the loop.
    monkeypatch.setattr(qf, "PREPARE_ACK_DEADLINE_S", 0.05)
    s = h.session()
    incident, tx, _ = await _codex_incident(h, panes=[(s, "t1", "pane-1")])
    assert tx.state == "preparing"
    await asyncio.sleep(0.3)
    assert tx.state == "cancelled" and tx.reason == "prepare-timeout"
    assert incident.state == "notify-stopped"
    # notify-stopped keeps the incident open (later reports of the same
    # exhaustion fold into it); the changed event carries its final reason.
    shown = h.events_of("quota_failover.changed")[-1]["payload"]["incidents"]
    assert [i["reason"] for i in shown if i["id"] == incident.id] == ["prepare-timeout"]
    monkeypatch.setattr(qf, "SETTLE_TIMEOUT_S", 0.05)
    h.service.incidents.clear(); h.service.transactions.clear(); h.service._idempotency.clear()
    h.vault.switch_calls.clear()
    incident2, tx2, _ = await _codex_incident(h, panes=[(s, "t1", "pane-1")])
    await h.service.ack(_ready(tx2.id, "pane-1"))
    assert tx2.state == "committed" and incident2.state == "settling"
    await asyncio.sleep(0.3)
    assert incident2.state == "notify-stopped" and incident2.reason == "quota-unconfirmed"


@pytest.mark.asyncio
async def test_turning_auto_off_withdraws_pending_automatic_proposals(h: Harness) -> None:
    s = h.session()
    incident, tx, _ = await _codex_incident(h, panes=[(s, "t1", "pane-1")])
    await h.service.set_policy("notify")
    assert tx.state == "cancelled" and tx.reason == "policy-changed"
    # A late ack cannot revive it.
    with pytest.raises(qf.FailoverRefused):
        await h.service.ack(_ready(tx.id, "pane-1"))
    assert h.vault.switch_calls == []


@pytest.mark.asyncio
async def test_policy_change_while_waiting_for_the_lock_is_honoured(h: Harness) -> None:
    s = h.session()
    incident, tx, b = await _codex_incident(h, panes=[(s, "t1", "pane-1")])
    lock = h.vault.switch_lock("codex")
    await lock.acquire()
    ack_task = asyncio.create_task(h.service.ack(_ready(tx.id, "pane-1")))
    await asyncio.sleep(0)
    await h.service.set_policy("off")
    lock.release()
    await ack_task
    assert tx.state == "cancelled" and h.vault.switch_calls == []


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_turning_auto_off_while_the_commit_waits_for_the_lock_settles_the_incident(h: Harness) -> None:
    # Reported by the API contract suite: the transaction was cancelled by the
    # policy change but the incident kept saying "switching" with no open
    # transaction — a permanent "switching" badge that swallows later reports.
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__", auth_scope="claude")
    h.exhausted_reading("claude", "__default__")
    h.headroom_reading("claude", b)
    lock = h.vault.switch_lock("claude")
    await lock.acquire()
    report = asyncio.create_task(h.service.report(h.report_payload("claude", "pane-1")))
    for _ in range(200):
        await asyncio.sleep(0.005)
        pending = [t for t in h.service.transactions.values() if t.open]
        if pending:
            break
    assert len(pending) == 1
    await h.service.set_policy("off")
    lock.release()
    incident, _ = await report
    tx = pending[0]
    assert tx.state == "cancelled" and tx.reason == "policy-changed"
    assert incident.state == "notify-stopped" and incident.reason == "policy-changed"
    assert h.vault.switch_calls == [] and h.service.budget("claude", "claude")["used"] == 0
    assert not [t for t in h.service.state()["transactions"]]


@pytest.mark.asyncio
async def test_identity_less_vendors_never_switch_automatically_or_confirm_quota(
    h: Harness, monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = qf.capability

    def opaque(agent_key: str) -> dict[str, Any]:
        cap = real(agent_key)
        if agent_key == "codex":
            cap["hasIdentity"] = False
        return cap

    monkeypatch.setattr(qf, "capability", opaque)
    await h.service.set_policy("auto")
    h.vault.slot_secrets[("codex", "__default__")] = "secret"
    b = h.profile("codex", "B")
    s = h.session()
    h.pane(s, "t1", "codex", "pane-1", pin="__default__", auth_scope="codex")
    h.exhausted_reading("codex", "__default__")
    h.headroom_reading("codex", b)
    incident, _ = await h.service.report(h.report_payload("codex", "pane-1"))
    assert incident.state == "notify-stopped" and incident.reason == "identity-unknown"
    assert h.vault.switch_calls == []
    # Manual is allowed, but a reading can never be presented as confirmed.
    tx = await h.service.begin_switch({
        "agent_key": "codex", "to_slot_id": b, "expected_current_slot_id": "__default__",
        "expected_epoch": 0, "idempotency_key": "m", "automatic": False,
    })
    await h.service.ack(_ready(tx.id, "pane-1"))
    assert tx.state == "committed"
    manual = h.service.incidents[tx.incident_id]
    _restarted_pane(h, s, tx, "pane-1", "t1-new")
    await h.service.settle({"transaction_id": tx.id, "pane_id": "pane-1", "outcome": "resumed",
                            "session_id": "sess-1", "term_id": "t1-new"})
    h.clock.advance(5)
    h.service.observe_usage("codex", b, snap("codex", [window("session", 5, 3600, now=h.clock.now())], fetched_at=h.clock.now()))
    assert manual.state == "settling"
    await h.service.tick(f"settle:{tx.id}")
    assert manual.state == "notify-stopped" and manual.reason == "quota-unconfirmed"


@pytest.mark.asyncio
async def test_auto_never_restarts_a_vendor_that_cannot_resume(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    await h.service.set_policy("auto")
    real = qf.capability

    def lossy(agent_key: str) -> dict[str, Any]:
        cap = real(agent_key)
        if agent_key == "codex":
            cap["resume"] = "lossy"
        return cap

    monkeypatch.setattr(qf, "capability", lossy)
    h.vault.slot_secrets[("codex", "__default__")] = "secret"
    b = h.profile("codex", "B")
    s = h.session()
    h.pane(s, "t1", "codex", "pane-1", pin="__default__", auth_scope="codex")
    h.exhausted_reading("codex", "__default__")
    h.headroom_reading("codex", b)
    incident, _ = await h.service.report(h.report_payload("codex", "pane-1"))
    assert incident.state == "notify-stopped" and incident.reason == "no-resume"
    # Manual: allowed, but only after the user confirms the new conversation.
    tx = await h.service.begin_switch({
        "agent_key": "codex", "to_slot_id": b, "expected_current_slot_id": "__default__",
        "expected_epoch": 0, "idempotency_key": "m", "automatic": False,
    })
    assert tx.state == "awaiting-confirmation" and tx.confirmation == "required"
    assert tx.restart_strategy == "new-conversation" and h.vault.switch_calls == []
    await h.service.confirm(tx.id)
    assert tx.state == "preparing" and tx.confirmation == "confirmed"
    await h.service.ack({"transaction_id": tx.id, "pane_id": "pane-1", "ready": True,
                         "resume": {"resumable": False}})
    assert tx.state == "committed"
    assert h.events_of("quota_failover.commit")[-1]["payload"]["restartStrategy"] == "new-conversation"


@pytest.mark.asyncio
async def test_env_credential_panes_do_not_stop_auto_for_the_vault_panes(h: Harness) -> None:
    # One pane on an environment credential used to cancel the whole run; the
    # vault-backed panes now move and the env pane is named as untouched.
    await h.service.set_policy("auto")
    h.vault.slot_secrets[("codex", "__default__")] = "secret"
    b = h.profile("codex", "B")
    s = h.session()
    h.pane(s, "t1", "codex", "pane-1", pin="__default__", auth_scope="codex")
    h.pane(s, "t2", "codex", "pane-env", pin="__default__", auth_scope="codex",
           credential_source="env-override")
    h.exhausted_reading("codex", "__default__")
    h.headroom_reading("codex", b)
    incident, _ = await h.service.report(h.report_payload("codex", "pane-1"))
    assert incident.reason != "credential-override"
    tx = h.service.transactions[incident.transaction_ids[0]]
    assert tx.automatic and tx.state == "preparing"
    assert tx.overridden_panes == ["pane-env"]
    assert set(tx.panes) == {"pane-1"}


@pytest.mark.asyncio
async def test_manual_switch_lists_env_credential_panes_untouched(h: Harness) -> None:
    h.vault.slot_secrets[("codex", "__default__")] = "secret"
    b = h.profile("codex", "B")
    s = h.session()
    h.pane(s, "t1", "codex", "pane-1", pin="__default__", auth_scope="codex")
    h.pane(s, "t2", "codex", "pane-env", pin="__default__", auth_scope="codex",
           credential_source="env-override")
    tx = await h.service.begin_switch({
        "agent_key": "codex", "to_slot_id": b, "expected_current_slot_id": "__default__",
        "expected_epoch": 0, "idempotency_key": "m", "automatic": False,
    })
    assert tx.overridden_panes == ["pane-env"]
    assert set(tx.panes) == {"pane-1"}


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_auto_hot_switch_moves_vault_panes_and_names_env_panes(h: Harness) -> None:
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__", auth_scope="claude", credential_source="vault")
    h.pane(s, "t2", "claude", "pane-env", pin="__default__", auth_scope="claude",
           credential_source="env-override")
    h.exhausted_reading("claude", "__default__")
    h.headroom_reading("claude", b)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1"))
    assert h.vault.switch_calls == [("claude", "__default__", b, None)]
    assert incident.state == "settling"
    tx = h.service.transactions[incident.transaction_ids[0]]
    assert tx.state == "committed" and tx.overridden_panes == ["pane-env"]
    commit = h.events_of("quota_failover.commit")[-1]["payload"]
    assert commit["overriddenPanes"] == ["pane-env"]
    assert {p["paneId"] for p in commit["panes"]} == {"pane-1"}


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_auto_still_refuses_when_every_pane_is_on_an_env_credential(h: Harness) -> None:
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-env", pin="__default__", auth_scope="claude",
           credential_source="env-override")
    h.exhausted_reading("claude", "__default__")
    h.headroom_reading("claude", b)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-env"))
    assert incident.state == "notify-stopped" and incident.reason == "credential-override"
    assert h.vault.switch_calls == []


# ── stopped incidents: reminder and expiry ──────────────────────────────────

async def _stopped_claude_incident(h: Harness, *, resets_in: float = 7 * 86400) -> qf.Incident:
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__")
    h.exhausted_reading("claude", "__default__")
    h.exhausted_reading("claude", b)
    incident, _ = await h.service.report(h.report_payload(
        "claude", "pane-1", resets_at=iso(h.clock.now() + resets_in), window_kind="weekly"))
    assert incident.state == "notify-stopped" and incident.reason == "no-candidate"
    # No account to switch to is announced the moment it stops (see
    # test_quota_failover_attribution); the reminders below follow it.
    await asyncio.sleep(0)
    assert [e["payload"]["reason"] for e in h.events_of("quota_failover.stuck")] == ["no-candidate"]
    h.events.clear()
    return incident


@pytest.mark.asyncio
async def test_a_stopped_incident_reminds_then_expires(h: Harness) -> None:
    incident = await _stopped_claude_incident(h)
    key = f"stuck:{incident.id}"
    assert incident.stopped_at == NOW and key in h.service._timers
    state = h.service.state()["incidents"][0]
    assert state["stoppedAt"] == iso(NOW) and state["expiresAt"] == iso(NOW + qf.STUCK_EXPIRE_S)
    # Too early: nothing.
    await h.service.tick(key)
    await asyncio.sleep(0)
    assert h.events_of("quota_failover.stuck") == []
    h.clock.advance(qf.STUCK_REMIND_S)
    await h.service.tick(key)
    await asyncio.sleep(0)
    stuck = h.events_of("quota_failover.stuck")
    assert len(stuck) == 1
    ev = stuck[0]["payload"]
    assert ev["incidentId"] == incident.id and ev["reason"] == "no-candidate"
    assert ev["final"] is False and ev["reminders"] == 1 and ev["paneIds"] == ["pane-1"]
    assert incident.open
    # The next reminder waits its interval.
    h.clock.advance(60)
    await h.service.tick(key)
    await asyncio.sleep(0)
    assert len(h.events_of("quota_failover.stuck")) == 1
    h.clock.advance(qf.STUCK_EXPIRE_S)
    await h.service.tick(key)
    await asyncio.sleep(0)
    final = h.events_of("quota_failover.stuck")[-1]["payload"]
    assert final["final"] is True and final["reason"] == "no-candidate"
    assert not incident.open and incident.reason == "stuck-expired"
    assert key not in h.service._timers
    # The next exhaustion opens a fresh run instead of landing in the old one.
    h.clock.advance(60)
    again, created = await h.service.report(h.report_payload("claude", "pane-1", idempotency_key="r2"))
    assert created and again.id != incident.id


async def _settle_tasks() -> None:
    # The candidate ranking hops to a thread; give background tasks room.
    for _ in range(20):
        await asyncio.sleep(0.01)


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_a_run_with_no_candidate_rearms_when_another_account_recovers(h: Harness) -> None:
    """Every account was spent, so the run stopped. When another account
    reads fresh headroom later, the run picks it up by itself."""
    incident = await _stopped_claude_incident(h)
    b = next(p["id"] for p in h.store.list()["profiles"] if p["agentKey"] == "claude")
    h.clock.advance(3600)
    h.headroom_reading("claude", b)
    h.service.observe_usage("claude", b, h.usage.account_snapshots["claude"][b])
    await _settle_tasks()
    assert h.vault.switch_calls == [("claude", "__default__", b, None)]
    assert incident.state == "settling" and b in incident.rearmed


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_rearm_needs_a_reading_newer_than_the_stop_and_the_auto_policy(h: Harness) -> None:
    incident = await _stopped_claude_incident(h)
    b = next(p["id"] for p in h.store.list()["profiles"] if p["agentKey"] == "claude")
    # A reading taken before the run stopped proves nothing new.
    h.headroom_reading("claude", b, fetched_at=h.clock.now() - 10)
    h.service.observe_usage("claude", b, h.usage.account_snapshots["claude"][b])
    await _settle_tasks()
    assert incident.state == "notify-stopped" and h.vault.switch_calls == []
    # Under "notify" nothing switches on its own.
    await h.service.set_policy("notify")
    h.clock.advance(60)
    h.headroom_reading("claude", b)
    h.service.observe_usage("claude", b, h.usage.account_snapshots["claude"][b])
    await _settle_tasks()
    assert incident.state == "notify-stopped" and h.vault.switch_calls == []


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_a_chained_run_rearms_when_the_account_it_left_recovers(h: Harness) -> None:
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__", auth_scope="claude")
    h.exhausted_reading("claude", "__default__")
    h.headroom_reading("claude", b)
    await h.service.report(h.report_payload("claude", "pane-1"))
    h.clock.advance(5)
    h.service.observe_usage("claude", b, snap("claude", [window("session", 100, 3600, now=h.clock.now())], fetched_at=h.clock.now()))
    h.pane(s, "t2", "claude", "pane-2", pin=b, auth_scope="claude")
    h.exhausted_reading("claude", b)
    chained, _ = await h.service.report(h.report_payload("claude", "pane-2"))
    assert chained.reason == "chained-exhaustion" and chained.open
    # The first account's window resets; past the swap spacing it reads fresh.
    h.clock.advance(qf.AUTO_MIN_GAP_S + 60)
    h.headroom_reading("claude", "__default__")
    h.service.observe_usage("claude", "__default__", h.usage.account_snapshots["claude"]["__default__"])
    await _settle_tasks()
    assert h.vault.switch_calls[-1] == ("claude", b, "__default__", None)
    assert len(h.vault.switch_calls) == 2


@pytest.mark.asyncio
async def test_an_expired_run_on_a_still_spent_account_reopens_from_the_next_reading(h: Harness) -> None:
    """The poll opens one run per spent window. When that run expires while
    the pool is still on the spent account, the next reading of the same
    window opens a fresh run instead of waiting for a pane to print again."""
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    h.exhausted_reading("claude", b)
    resets = iso(NOW + 7 * 86400)

    def spent() -> dict:
        reading = snap("claude", [{"kind": "session", "label": "s", "usedPercent": 100, "resetsAt": resets}],
                       fetched_at=h.clock.now())
        h.usage.account_snapshots["claude"]["__default__"] = reading
        return reading

    h.clock.advance(5)
    h.service.observe_usage("claude", "__default__", spent())
    await _settle_tasks()
    first = next(i for i in h.service.incidents.values() if i.open)
    assert first.reason == "no-candidate"
    h.clock.advance(qf.STUCK_EXPIRE_S + 1)
    await h.service.tick(f"stuck:{first.id}")
    assert not first.open and first.reason == "stuck-expired"
    h.service.observe_usage("claude", "__default__", spent())
    await _settle_tasks()
    again = [i for i in h.service.incidents.values() if i.open]
    assert len(again) == 1 and again[0].id != first.id


@pytest.mark.asyncio
async def test_a_stopped_incident_expires_when_its_window_resets_first(h: Harness) -> None:
    incident = await _stopped_claude_incident(h, resets_in=3600)
    assert incident.stuck_expires_at() == NOW + 3600
    h.clock.advance(3600)
    await h.service.tick(f"stuck:{incident.id}")
    await asyncio.sleep(0)
    assert not incident.open and incident.reason == "stuck-expired"


@pytest.mark.asyncio
async def test_a_stop_the_user_caused_is_not_reminded_but_still_expires(h: Harness) -> None:
    incident = await _stopped_claude_incident(h)
    incident.reason = "user-cancelled"
    key = f"stuck:{incident.id}"
    h.clock.advance(qf.STUCK_REMIND_S)
    await h.service.tick(key)
    await asyncio.sleep(0)
    assert h.events_of("quota_failover.stuck") == []
    h.clock.advance(qf.STUCK_EXPIRE_S)
    await h.service.tick(key)
    await asyncio.sleep(0)
    assert h.events_of("quota_failover.stuck") == [] and not incident.open


@pytest.mark.asyncio
async def test_stuck_listeners_hear_reminders(h: Harness) -> None:
    heard: list[dict[str, Any]] = []

    async def listener(event: dict[str, Any]) -> None:
        heard.append(event)

    remove = qf.add_stuck_listener(listener)
    try:
        incident = await _stopped_claude_incident(h)
        h.clock.advance(qf.STUCK_REMIND_S)
        await h.service.tick(f"stuck:{incident.id}")
        await asyncio.sleep(0)
    finally:
        remove()
    # The notice at the stop, then the reminder.
    assert [(e["incidentId"], e["reminders"]) for e in heard] == [(incident.id, 0), (incident.id, 1)]


@pytest.mark.asyncio
async def test_scope_unknown_panes_stop_a_provider_bound_switch(h: Harness) -> None:
    # A default-launched pane of a multi-provider store may use any provider
    # in the file; nothing observes which, so the run stops rather than guess.
    await h.service.set_policy("auto")
    h.vault.emails = {}  # no account identity: none of these slots names the same account
    a = h.profile("opencode", "A", scope="anthropic")
    b = h.profile("opencode", "B", scope="anthropic")
    h.vault.slot_secrets[("opencode", a)] = "sa"
    h.vault.slot_secrets[("opencode", b)] = "sb"
    h.store.set_default("opencode", a)
    s = h.session()
    h.pane(s, "t1", "opencode", "pane-a", pin=a, auth_scope="opencode:anthropic")
    h.pane(s, "t2", "opencode", "pane-default", pin="__default__", auth_scope="opencode")
    h.exhausted_reading("opencode", a)
    h.headroom_reading("opencode", b)
    incident, _ = await h.service.report(h.report_payload("opencode", "pane-a"))
    assert incident.auth_scope == "opencode:anthropic"
    assert incident.state == "notify-stopped" and incident.reason == "pane-scope-unknown"
    assert h.vault.switch_calls == []


@pytest.mark.asyncio
async def test_compound_default_round_trip_keeps_other_providers_and_one_budget(h: Harness) -> None:
    await h.service.set_policy("auto")
    a = h.profile("opencode", "A", scope="anthropic")
    other = h.profile("opencode", "O", scope="openai")
    h.vault.slot_secrets[("opencode", a)] = "sa"
    h.vault.slot_secrets[("opencode", "__default__")] = "sd"
    h.vault.slot_secrets[("opencode", other)] = "so"
    s = h.session()
    h.pane(s, "t-o", "opencode", "pane-openai", pin=other, auth_scope="opencode:openai")
    # default -> A (the default takes A's provider)
    tx1 = await h.service.begin_switch({
        "agent_key": "opencode", "to_slot_id": a, "expected_current_slot_id": "__default__",
        "expected_epoch": 0, "idempotency_key": "k1", "automatic": False,
    })
    assert tx1.auth_scope == "opencode:anthropic" and tx1.state == "committed"
    assert h.vault.switch_calls[-1] == ("opencode", "__default__", a, "anthropic")
    # The openai pane was never part of it.
    assert tx1.panes == {} and tx1.overridden_panes == []
    # A -> a profile on another provider is a different pool.
    with pytest.raises(qf.FailoverRefused) as err:
        await h.service.begin_switch({
            "agent_key": "opencode", "to_slot_id": other, "expected_current_slot_id": a,
            "expected_epoch": 1, "idempotency_key": "k3", "automatic": False,
        })
    assert err.value.code == "SCOPE_MISMATCH"
    # A -> default
    tx2 = await h.service.begin_switch({
        "agent_key": "opencode", "to_slot_id": "__default__", "expected_current_slot_id": a,
        "expected_epoch": 1, "idempotency_key": "k2", "automatic": False,
    })
    assert tx2.auth_scope == "opencode:anthropic"
    assert h.vault.switch_calls[-1] == ("opencode", a, "__default__", "anthropic")
    assert len(h.vault.switch_calls) == 2
    budget = h.service.state()["budget"]
    assert "opencode:anthropic" in budget and budget["opencode:anthropic"]["used"] == 0  # manual


@pytest.mark.asyncio
async def test_kilo_legacy_and_explicit_profiles_share_one_pool_and_one_budget(h: Harness) -> None:
    await h.service.set_policy("auto")
    h.vault.emails = {}  # no account identity: none of these slots names the same account
    h.vault.slot_secrets[("kilo", "__default__")] = "sd"
    b = h.profile("kilo", "B")  # scope defaulted to the single declared one
    s = h.session()
    h.pane(s, "t1", "kilo", "pane-1", pin="__default__", auth_scope="kilo:kilo")
    h.exhausted_reading("kilo", "__default__")
    h.headroom_reading("kilo", b)
    h.usage.account_snapshots["kilo"]["__default__"]["windows"] = [{"kind": "credits", "balance": 0}]
    h.usage.account_snapshots["kilo"][b]["windows"] = [{"kind": "credits", "balance": 10}]
    incident, _ = await h.service.report(h.report_payload("kilo", "pane-1"))
    assert incident.auth_scope == "kilo:kilo"
    tx = h.service.transactions[incident.transaction_ids[0]]
    await h.service.ack(_ready(tx.id, "pane-1"))
    assert tx.state == "committed", (tx.reason, tx.error)
    assert h.vault.switch_calls == [("kilo", "__default__", b, "kilo")]
    assert h.service.state()["budget"]["kilo:kilo"]["used"] == 1


# ── an account with no session window ───────────────────────────────────────

def _weekly_only(agent: str = "claude", used: float = 30, **extra: Any) -> dict:
    return {**snap(agent, [window("weekly", used, 86400)], **extra), "absentWindows": ["session"]}


@pytest.mark.parametrize("agent", ["claude", "codex"])
def test_a_confirmed_absent_window_no_longer_blocks_a_positive_reading(agent: str) -> None:
    assert qf.classify_candidate(_weekly_only(agent), now=NOW)[0] == "fresh-headroom"


@pytest.mark.parametrize("agent", ["claude", "codex"])
def test_a_missing_window_nobody_confirmed_stays_unknown(agent: str) -> None:
    reading = _weekly_only(agent)
    del reading["absentWindows"]

    assert qf.classify_candidate(reading, now=NOW)[0] == "unknown"


def test_a_confirmed_absent_window_does_not_lift_a_spent_weekly_one() -> None:
    assert qf.classify_candidate(_weekly_only(used=100), now=NOW)[0] == "exhausted"


def test_a_spent_session_window_still_blocks_whatever_the_reading_claims() -> None:
    reading = {
        **snap("claude", [window("session", 100, 3600), window("weekly", 30, 86400)]),
        "absentWindows": ["session"],
    }

    assert qf.classify_candidate(reading, now=NOW)[0] == "exhausted"


def test_a_confirmed_absent_window_does_not_excuse_a_missing_weekly_one() -> None:
    reading = {**snap("claude", [window("session", 30, 3600)]), "absentWindows": ["session"]}

    assert qf.classify_candidate(reading, now=NOW)[0] == "unknown"


def test_a_spent_weekly_window_counts_with_no_session_window() -> None:
    spent = _weekly_only(used=100)
    assert qf.snapshot_exhausted(spent, NOW)
    assert qf.classify_candidate(spent, now=NOW)[0] == "exhausted"


def test_weekly_headroom_ranks_an_account_with_no_session_window() -> None:
    rows = qf.rank_candidates(
        slot_ids=["cur", "near", "room", "out"], current_slot_id="cur",
        snapshots={"near": _weekly_only(used=95), "room": _weekly_only(used=20), "out": _weekly_only(used=100)},
        login_states={}, tried=set(), now=NOW,
    )
    assert [r["slotId"] for r in rows if r["excluded"] is None] == ["room", "near"]
    assert next(r for r in rows if r["slotId"] == "out")["excluded"] == "exhausted"
    assert next(r for r in rows if r["slotId"] == "room")["headroom"] == 80


def test_a_weekly_reset_brings_an_account_with_no_session_window_back() -> None:
    spent = _weekly_only(used=100)
    assert qf.classify_candidate(spent, now=NOW + 86401)[0] == "reset-expected"
    assert not qf.snapshot_exhausted(spent, NOW + 86401)
    assert qf.classify_candidate(_weekly_only(used=2), now=NOW)[0] == "fresh-headroom"


def test_only_a_successful_read_can_confirm_a_window_is_absent() -> None:
    assert qf.classify_candidate(_weekly_only(status="error"), now=NOW)[0] == "unknown"


def test_a_stale_confirmed_reading_ranks_as_stale_headroom() -> None:
    reading = {**_weekly_only(), "stale": True}

    assert qf.classify_candidate(reading, now=NOW)[0] == "stale-headroom"


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_settling_accepts_a_reading_with_a_confirmed_absent_window(h: Harness) -> None:
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__", auth_scope="claude")
    h.exhausted_reading("claude", "__default__")
    h.headroom_reading("claude", b)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1"))
    assert incident.state == "settling"
    h.clock.advance(5)
    h.service.observe_usage("claude", b, {
        **snap("claude", [window("weekly", 30, 86400, now=h.clock.now())], fetched_at=h.clock.now()),
        "absentWindows": ["session"],
    })
    assert incident.state == "ready" and incident.reason == "quota-confirmed"


# ── settling ────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_settling_needs_a_positive_reading_of_the_target_after_the_commit(h: Harness) -> None:
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__", auth_scope="claude")
    h.exhausted_reading("claude", "__default__")
    h.headroom_reading("claude", b)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1"))
    tx = h.service.transactions[incident.transaction_ids[0]]
    assert incident.state == "settling"
    # A reading from before the commit, however fresh it looks, is not evidence.
    h.service.observe_usage("claude", b, snap("claude", [window("session", 10, 3600)], fetched_at=tx.committed_at - 1))
    assert incident.state == "settling"
    # Empty windows prove nothing.
    h.clock.advance(5)
    h.service.observe_usage("claude", b, snap("claude", [], fetched_at=h.clock.now()))
    assert incident.state == "settling"
    # A reading of another slot proves nothing.
    h.service.observe_usage("claude", "__default__", snap("claude", [window("session", 1, 3600)], fetched_at=h.clock.now()))
    assert incident.state == "settling"
    # A positive, fresh reading of the target settles it.
    h.service.observe_usage("claude", b, snap("claude", [window("session", 12, 3600, now=h.clock.now()), window("weekly", 12, 86400, now=h.clock.now())], fetched_at=h.clock.now()))
    assert incident.state == "ready" and incident.reason == "quota-confirmed"
    assert tx.closed_at is not None


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_target_exhausted_after_the_switch_stops_the_run(h: Harness) -> None:
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__", auth_scope="claude")
    h.exhausted_reading("claude", "__default__")
    h.headroom_reading("claude", b)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1"))
    h.clock.advance(5)
    h.service.observe_usage("claude", b, snap("claude", [window("session", 100, 3600, now=h.clock.now())], fetched_at=h.clock.now()))
    assert incident.state == "notify-stopped" and incident.reason == "target-exhausted"
    # The new account also running out is the same run, not a fresh one: the
    # report on B chains, the tried set carries over and nothing switches back.
    h.pane(s, "t2", "claude", "pane-2", pin=b, auth_scope="claude")
    h.exhausted_reading("claude", b)
    chained, created = await h.service.report(h.report_payload("claude", "pane-2"))
    assert created and chained is not incident
    assert chained.state == "notify-stopped" and chained.reason == "chained-exhaustion"
    assert chained.exhausted >= {"__default__", b} and chained.tried == {b} and chained.auto_allowed is False
    assert len(h.vault.switch_calls) == 1


LIMIT_TEXT = "You've hit your weekly limit · resets Dec 11 at 12pm (Asia/Taipei)"


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_a_repainted_limit_on_an_account_with_quota_does_not_chain(h: Harness) -> None:
    """12-08: a pane resumed onto the new account repaints the old account's
    limit message; with the new account's own reading at 62 % that is not an
    exhaustion, and must not stop automatic switching."""
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__", auth_scope="claude")
    h.exhausted_reading("claude", "__default__")
    h.headroom_reading("claude", b)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1"))
    # Past the switch's own repaint grace: the reading is what decides here.
    h.clock.advance(qf.CLI_TEXT_REPAINT_GRACE_S + 5)
    h.service.observe_usage("claude", b, snap("claude", [
        window("session", 62, 3600, now=h.clock.now()), window("weekly", 62, 86400, now=h.clock.now()),
    ], fetched_at=h.clock.now()))
    h.headroom_reading("claude", b, used=62)
    h.pane(s, "t2", "claude", "pane-2", pin=b, auth_scope="claude")
    stray, created = await h.service.report(h.report_payload(
        "claude", "pane-2", source="cli-text", text=LIMIT_TEXT, idempotency_key="r:repaint"))
    assert created and stray.trusted is False and stray.reason == "cli-text-usage-has-headroom"
    assert incident.reason != "chained-exhaustion"
    assert not any(i.reason == "chained-exhaustion" for i in h.service.incidents.values())
    # The same text with the account really spent still chains.
    h.exhausted_reading("claude", b)
    chained, _ = await h.service.report(h.report_payload(
        "claude", "pane-2", source="cli-text", text=LIMIT_TEXT, idempotency_key="r:real"))
    assert chained.trusted and chained.reason == "chained-exhaustion"


async def _ws_call(msg_type: str, **payload: Any) -> dict[str, Any]:
    session = app.Session(FakeWebSocket())  # type: ignore[arg-type]
    await app.handle_message(session, {"id": "m1", "type": msg_type, "payload": payload})
    return session.websocket.sent[-1]["payload"]  # type: ignore[attr-defined]


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_a_repainted_limit_does_not_stamp_the_new_accounts_ledger(h: Harness) -> None:
    """12-14 03:29:50Z: a pane rebuilt onto Account 5 by an automatic switch
    resumed a session holding the Default account's "resets Dec 18 at 12pm"
    message, and tokens.quota_exhausted stamped Account 5's weekly cycle —
    the two accounts reset at the same moment — while the failover had judged
    the same text a repaint. The ledger stamp follows the failover's
    judgement; a really spent account is still stamped."""
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__", auth_scope="claude")
    h.exhausted_reading("claude", "__default__")
    h.headroom_reading("claude", b)
    await h.service.report(h.report_payload("claude", "pane-1"))
    assert len(h.vault.switch_calls) == 1
    h.clock.advance(qf.CLI_TEXT_REPAINT_GRACE_S + 60)
    h.headroom_reading("claude", b, used=62)
    reading = h.usage.account_snapshots["claude"][b]
    h.service.observe_usage("claude", b, reading)
    h.ledger.observe("claude", b, reading, now=h.clock.now())
    weekly_reset = next(w["resetsAt"] for w in reading["windows"] if w["kind"] == "weekly")
    h.pane(s, "t2", "claude", "pane-2", pin=b, auth_scope="claude")
    payload = {"agent_key": "claude", "pane_id": "pane-2", "at": iso(h.clock.now()),
               "resets_at": weekly_reset, "reset_precision": "minute"}
    repaint = await _ws_call("tokens.quota_exhausted", **payload)
    assert repaint["updated"] == []
    assert not any(c["exhausted_at"] for c in h.ledger.cycles("claude", b, now=h.clock.now()))
    # The same message with the account's own reading at 100 % is stamped.
    h.usage.account_snapshots["claude"][b] = snap("claude", [
        window("session", 40, 3600, now=h.clock.now()), window("weekly", 100, 86400, now=h.clock.now()),
    ], fetched_at=h.clock.now())
    real = await _ws_call("tokens.quota_exhausted", **payload)
    assert real["updated"] == ["weekly"]


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_limit_text_seen_before_the_last_switch_is_not_trusted(h: Harness) -> None:
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__", auth_scope="claude")
    h.exhausted_reading("claude", "__default__")
    h.headroom_reading("claude", b)
    seen_at = h.clock.now()
    await h.service.report(h.report_payload("claude", "pane-1"))
    h.clock.advance(30)
    h.pane(s, "t2", "claude", "pane-2", pin=b, auth_scope="claude")
    late, _ = await h.service.report(h.report_payload(
        "claude", "pane-2", source="cli-text", text=LIMIT_TEXT, at=iso(seen_at - 1), idempotency_key="r:late"))
    assert late.trusted is False and late.reason == "cli-text-stale-epoch"


@pytest.mark.asyncio
async def test_limit_text_seen_before_a_manual_switch_is_not_trusted(h: Harness) -> None:
    """A switch made outside this module (settings, a chat command, an agent)
    moves the account as surely as a committed swap does."""
    b = await _claude_two_accounts(h)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin=b, auth_scope="claude")
    seen_at = h.clock.now()
    h.clock.advance(30)
    h.store.set_default("claude", b)
    await h.service.on_manual_switch("claude", b)
    h.clock.advance(5)
    late, _ = await h.service.report(h.report_payload(
        "claude", "pane-1", source="cli-text", text=LIMIT_TEXT, at=iso(seen_at), idempotency_key="r:late"))
    assert late.trusted is False and late.reason == "cli-text-stale-epoch"


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_a_repaint_right_after_a_switch_does_not_chain_without_a_reading(h: Harness) -> None:
    """12-08: the panes resumed onto the new account within a minute of the
    switch and repainted the old limit message before the new account had a
    reading of its own. Inside the grace window that text is not believed;
    past it, or with the account's reading at 100 %, it still chains."""
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__", auth_scope="claude")
    h.exhausted_reading("claude", "__default__")
    h.headroom_reading("claude", b)
    await h.service.report(h.report_payload("claude", "pane-1"))
    assert len(h.vault.switch_calls) == 1
    h.usage.account_snapshots["claude"].pop(b)
    h.clock.advance(60)
    h.pane(s, "t2", "claude", "pane-2", pin=b, auth_scope="claude")
    stray, _ = await h.service.report(h.report_payload(
        "claude", "pane-2", source="cli-text", text=LIMIT_TEXT, idempotency_key="r:repaint"))
    assert stray.trusted is False and stray.reason == "cli-text-switch-grace"
    assert not any(i.reason == "chained-exhaustion" for i in h.service.incidents.values())
    h.clock.advance(qf.CLI_TEXT_REPAINT_GRACE_S)
    chained, _ = await h.service.report(h.report_payload(
        "claude", "pane-2", source="cli-text", text=LIMIT_TEXT, idempotency_key="r:real"))
    assert chained.trusted and chained.reason == "chained-exhaustion"


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_settle_timeout_reports_switched_but_unconfirmed(h: Harness) -> None:
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__", auth_scope="claude")
    h.exhausted_reading("claude", "__default__")
    h.headroom_reading("claude", b)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1"))
    tx = h.service.transactions[incident.transaction_ids[0]]
    await h.service.tick(f"settle:{tx.id}")
    assert incident.state == "notify-stopped" and incident.reason == "quota-unconfirmed"
    # A later reading only updates state; nothing switches again.
    h.clock.advance(5)
    h.service.observe_usage("claude", b, snap("claude", [window("session", 12, 3600, now=h.clock.now())], fetched_at=h.clock.now()))
    assert len(h.vault.switch_calls) == 1


@pytest.mark.asyncio
async def test_turn_complete_evidence_requires_membership_lineage_and_resume(h: Harness) -> None:
    s = h.session()
    incident, tx, b = await _codex_incident(h, panes=[(s, "t1", "pane-1"), (s, "t2", "pane-2")])
    await h.service.ack(_ready(tx.id, "pane-1"))
    await h.service.ack(_ready(tx.id, "pane-2", "sess-2"))
    assert tx.state == "committed" and incident.state == "settling"
    # A pane outside the transaction is refused outright.
    with pytest.raises(qf.FailoverRefused):
        await h.service.settle({"transaction_id": tx.id, "pane_id": "pane-x", "outcome": "turn-complete"})
    # A turn newer than the commit on an old PTY, before the pane reported
    # its resume, is not evidence.
    h.activity["pane-1"] = {"event_type": "turn_complete", "text": "", "ts_monotonic": tx.committed_monotonic + 1}
    await h.service.settle({"transaction_id": tx.id, "pane_id": "pane-1", "outcome": "turn-complete"})
    assert incident.state == "settling"
    # Both panes come back on new PTYs started after the commit ...
    _restarted_pane(h, s, tx, "pane-1", "t1-new")
    _restarted_pane(h, s, tx, "pane-2", "t2-new")
    await h.service.settle({"transaction_id": tx.id, "pane_id": "pane-1", "outcome": "resumed",
                            "session_id": "sess-1", "term_id": "t1-new"})
    # ... but pane-2 has not reported yet: quota cannot paper over it.
    await h.service.settle({"transaction_id": tx.id, "pane_id": "pane-1", "outcome": "turn-complete", "term_id": "t1-new"})
    assert incident.state == "settling"
    await h.service.settle({"transaction_id": tx.id, "pane_id": "pane-2", "outcome": "resumed",
                            "session_id": "sess-2", "term_id": "t2-new"})
    await h.service.settle({"transaction_id": tx.id, "pane_id": "pane-1", "outcome": "turn-complete", "term_id": "t1-new"})
    assert incident.state == "ready" and incident.reason == "turn-complete"


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_hot_turn_complete_evidence_uses_the_backends_turn_start_pairing(h: Harness) -> None:
    await h.service.set_policy("auto")
    b = await _claude_two_accounts(h)
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__", auth_scope="claude")
    h.exhausted_reading("claude", "__default__")
    h.headroom_reading("claude", b)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1"))
    tx = h.service.transactions[incident.transaction_ids[0]]
    assert tx.state == "committed" and incident.state == "settling"
    # A turn that BEGAN before the swap and ended after it: the old account's
    # work, whatever the renderer claims about its start.
    h.activity["pane-1"] = {"event_type": "turn_complete", "text": "",
                            "ts_monotonic": tx.committed_monotonic + 2,
                            "turn_started_monotonic": tx.committed_monotonic - 1, "detail": "end_turn"}
    await h.service.settle({"transaction_id": tx.id, "pane_id": "pane-1", "outcome": "turn-complete",
                            "turn_started_at": iso(h.clock.now() + 999)})
    assert incident.state == "settling"
    # Equal clock ticks cannot prove that the turn began after the commit.
    h.activity["pane-1"]["turn_started_monotonic"] = tx.committed_monotonic
    await h.service.settle({"transaction_id": tx.id, "pane_id": "pane-1", "outcome": "turn-complete"})
    assert incident.state == "settling"
    # A turn whose recorded end is an exhaustion is not a working turn either.
    h.activity["pane-1"] = {"event_type": "turn_complete", "text": "",
                            "ts_monotonic": tx.committed_monotonic + 3,
                            "turn_started_monotonic": tx.committed_monotonic + 1,
                            "detail": "model_usage_exhausted"}
    import re as _re
    real = qf.quota_text_patterns
    qf.quota_text_patterns = lambda key: [_re.compile("model_usage_exhausted")] if key == "claude" else real(key)
    try:
        await h.service.settle({"transaction_id": tx.id, "pane_id": "pane-1", "outcome": "turn-complete"})
        assert incident.state == "settling"
    finally:
        qf.quota_text_patterns = real
    # A turn that began and ended after the swap: evidence.
    h.activity["pane-1"] = {"event_type": "turn_complete", "text": "",
                            "ts_monotonic": tx.committed_monotonic + 4,
                            "turn_started_monotonic": tx.committed_monotonic + 1, "detail": "end_turn"}
    await h.service.settle({"transaction_id": tx.id, "pane_id": "pane-1", "outcome": "turn-complete"})
    assert incident.state == "ready" and incident.reason == "turn-complete"


def test_activity_store_pairs_turn_start_with_its_end(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app, "_pane_activity", {})
    ticks = iter([10.0, 11.0, 12.0, 13.0, 14.0])
    monkeypatch.setattr(app, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    app._record_pane_activity("p", "agent_active", "")
    first = app.pane_activity("p")
    assert first["turn_started_monotonic"] == first["ts_monotonic"]
    app._record_pane_activity("p", "agent_active", "")
    assert app.pane_activity("p")["turn_started_monotonic"] == first["ts_monotonic"]
    app._record_pane_activity("p", "turn_complete", "done", detail="end_turn")
    ended = app.pane_activity("p")
    assert ended["turn_started_monotonic"] == first["ts_monotonic"]
    assert ended["detail"] == "end_turn" and ended["text"] == "done"
    # The next activity opens a new turn; detail is kept only on turn ends.
    app._record_pane_activity("p", "agent_active", "", detail="ignored")
    again = app.pane_activity("p")
    assert again["turn_started_monotonic"] > first["ts_monotonic"] and again["detail"] == ""
    assert again["turn_started_monotonic"] == again["ts_monotonic"] == 13.0
    # A turn end with no observed start has an unknown start, never "now".
    app._record_pane_activity("q", "turn_complete", "done")
    assert app.pane_activity("q")["turn_started_monotonic"] is None


def test_activity_store_pairs_turns_that_share_a_clock_tick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app, "_pane_activity", {})
    ticks = iter([9.0, 10.0, 10.0, 11.0, 12.0])
    monkeypatch.setattr(app, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    app._record_pane_activity("p", "agent_active", "")
    app._record_pane_activity("p", "turn_complete", "first", detail="end_turn")
    assert app.pane_activity("p")["turn_started_monotonic"] == 9.0
    app._record_pane_activity("p", "agent_active", "", detail="ignored")
    assert app.pane_activity("p")["detail"] == ""
    # A later active event belongs to the second turn, even though its start
    # shared a tick with the preceding turn's end.
    app._record_pane_activity("p", "agent_active", "")
    assert app.pane_activity("p")["turn_started_monotonic"] == 10.0
    app._record_pane_activity("p", "turn_complete", "second", detail="end_turn")
    ended = app.pane_activity("p")
    assert ended["turn_started_monotonic"] == 10.0 and ended["ts_monotonic"] == 12.0
    assert ended["text"] == "second" and ended["detail"] == "end_turn"


@pytest.mark.asyncio
async def test_a_failed_resume_marks_the_transaction_partial_and_stops(h: Harness) -> None:
    s = h.session()
    incident, tx, _ = await _codex_incident(h, panes=[(s, "t1", "pane-1")])
    await h.service.ack(_ready(tx.id, "pane-1"))
    await h.service.settle({"transaction_id": tx.id, "pane_id": "pane-1", "outcome": "failed",
                            "reason": "session not found"})
    assert tx.state == "partial" and tx.reason == "resume-failed"
    assert incident.state == "notify-stopped" and incident.reason == "resume-failed"
    # Credentials moved: it still counts.
    assert h.service.budget("codex", "codex")["used"] == 1
    # A later positive reading does not flip a partial transaction to ready.
    h.clock.advance(5)
    h.service.observe_usage("codex", tx.to_slot_id, snap("codex", [window("session", 12, 3600, now=h.clock.now())], fetched_at=h.clock.now()))
    assert incident.state == "notify-stopped"


@pytest.mark.asyncio
async def test_outgoing_recovery_closes_a_notify_only_incident(h: Harness) -> None:
    s = h.session()
    h.pane(s, "t1", "codex", "pane-1", pin="__default__")
    h.exhausted_reading("codex", "__default__")
    incident, _ = await h.service.report(h.report_payload("codex", "pane-1"))
    assert incident.state == "detected"
    h.clock.advance(5)
    # Still 100 % but reset "passed" per the stamp: not a positive reading.
    h.service.observe_usage("codex", "__default__", snap("codex", [window("session", 100, -1, now=h.clock.now())], fetched_at=h.clock.now()))
    assert incident.state == "detected"
    h.service.observe_usage("codex", "__default__", snap("codex", [window("session", 3, 3600, now=h.clock.now())], fetched_at=h.clock.now()))
    assert incident.state == "ready" and incident.reason == "outgoing-recovered"


@pytest.mark.asyncio
async def test_state_exposes_open_and_unsettled_transactions_for_reconnect(h: Harness) -> None:
    s = h.session()
    incident, tx, _ = await _codex_incident(h, panes=[(s, "t1", "pane-1")])
    state = h.service.state()
    assert [t["id"] for t in state["transactions"]] == [tx.id]
    assert state["transactions"][0]["state"] == "preparing"
    assert state["incidents"][0]["id"] == incident.id
    assert state["policy"]["mode"] == "auto"
    await h.service.ack(_ready(tx.id, "pane-1"))
    assert h.service.state()["transactions"][0]["state"] == "committed"
    assert h.events_of("quota_failover.changed")


# ── usage_service generalisation ───────────────────────────────────────────

@pytest.mark.asyncio
async def test_non_claude_switch_marks_the_account_and_drops_a_mid_read_poll(
    h: Harness, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_team_backend.cli_vendors import registry

    svc = h.usage
    b = h.profile("codex", "B")
    h.store.set_default("codex", b)
    gate = asyncio.Event()

    async def slow_fetch(home: Path) -> dict:
        await gate.wait()
        return {"provider": "codex", "status": "ok", "fetchedAt": iso(h.clock.now() + 30),
                "windows": [{"kind": "session", "label": "5h", "usedPercent": 7}]}

    import dataclasses
    patched = {k: (dataclasses.replace(v, fetch_usage=slow_fetch) if k == "codex"
                   else dataclasses.replace(v, fetch_usage=None)) for k, v in registry.VENDORS.items()}
    monkeypatch.setattr(usage_service, "_CLI_VENDORS", patched)
    monkeypatch.setattr(svc, "_claude_credentials_by_slot", lambda: asyncio.sleep(0, result=None))
    monkeypatch.setattr(svc, "_harvest_active_slots", lambda: asyncio.sleep(0))
    monkeypatch.setattr(svc, "_file_quota_samples", lambda: asyncio.sleep(0))
    monkeypatch.setattr(usage_service, "fetch_claude", lambda home: asyncio.sleep(0, result={"provider": "claude", "status": "unavailable", "fetchedAt": iso(NOW), "windows": []}))
    poll = asyncio.create_task(svc.poll_once(home=Path("/nonexistent")))
    await asyncio.sleep(0.01)
    # The account switches while the read is out.
    svc.begin_switch_epoch("codex", "__default__", reading=True)
    assert svc._agent_epochs["codex"] == 1
    assert svc.account_snapshots["codex"]["__default__"]["refreshPending"] is True
    gate.set()
    await poll
    # The late read was dropped: the provider view is untouched and the
    # incoming account still says "reading".
    assert "codex" not in svc.snapshots
    assert svc.account_snapshots["codex"]["__default__"]["refreshPending"] is True
    # The next cycle, with no switch in between, files the reading under the
    # active account and clears the mark.
    await svc.poll_once(home=Path("/nonexistent"))
    assert svc.snapshots["codex"]["status"] == "ok"
    active = svc.account_snapshots["codex"][b]
    assert active["status"] == "ok" and "refreshPending" not in active


@pytest.mark.asyncio
async def test_announce_claude_switch_still_works_through_the_generalised_path(h: Harness) -> None:
    svc = h.usage
    await svc.announce_claude_switch("acct-b", reading=True)
    assert svc._active_claude_slot == "acct-b"
    assert svc.account_snapshots["claude"]["acct-b"]["refreshPending"] is True
    assert h.events_of("usage.changed")


# ── WS handlers ─────────────────────────────────────────────────────────────

async def _call(session: app.Session, msg_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    handler = ws_handlers.lookup(msg_type)
    assert handler is not None, msg_type
    await handler(session, "m1", msg_type, payload)
    return session.websocket.sent[-1]  # type: ignore[attr-defined]


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_ws_handlers_dispatch_and_map_refusals(h: Harness) -> None:
    s = h.session()
    got = await _call(s, "quota_failover.get_state", {})
    assert got["ok"] and got["payload"]["policy"]["mode"] == "notify"
    got = await _call(s, "quota_failover.set_policy", {"mode": "auto"})
    assert got["ok"] and got["payload"]["policy"]["mode"] == "auto"
    got = await _call(s, "quota_failover.set_policy", {"mode": "maybe"})
    assert not got["ok"] and got["error"]["code"] == "BAD_REQUEST"
    got = await _call(s, "quota_failover.report", h.report_payload("codex", "p", signal="network"))
    assert not got["ok"] and got["error"]["code"] == "BAD_SIGNAL"
    got = await _call(s, "quota_failover.candidates", {"agent_key": "no-such-vendor"})
    assert not got["ok"] and got["error"]["code"] == "UNSUPPORTED"
    b = await _claude_two_accounts(h)
    got = await _call(s, "quota_failover.candidates", {"agent_key": "claude"})
    assert got["ok"] and {c["slotId"] for c in got["payload"]["candidates"]} == {"__default__", b}
    got = await _call(s, "quota_failover.switch", {
        "agent_key": "claude", "to_slot_id": b, "expected_current_slot_id": "__default__",
        "expected_epoch": 0, "idempotency_key": "ws", "automatic": False,
    })
    assert got["ok"] and got["payload"]["transaction"]["state"] == "committed"
    got = await _call(s, "quota_failover.switch", {
        "agent_key": "claude", "to_slot_id": b, "expected_current_slot_id": "__default__",
        "expected_epoch": 0, "idempotency_key": "ws", "automatic": False,
    })
    # Same idempotency key: the same transaction, no second swap.
    assert got["ok"] and len(h.vault.switch_calls) == 1
    got = await _call(s, "quota_failover.cancel", {"transaction_id": "nope"})
    assert not got["ok"] and got["error"]["code"] == "NOT_FOUND"


def _login_pane(h: Harness, session: app.Session, agent: str, profile_id: str, *, live: bool) -> None:
    meta = {"login_profile_id": profile_id}
    if live:
        meta["live_login"] = True
    term = SimpleNamespace(id=f"login-{profile_id}", pane_id="p-login", agent_key=agent, closed=False,
                           metadata=meta, cwd="/ws", started_monotonic=0.0)
    session.terminals.registry[term.id] = term  # type: ignore[attr-defined]
    h.owners[term.id] = session


@pytest.mark.asyncio
async def test_switching_is_refused_while_any_live_store_sign_in_runs(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ws_handlers, "_switch_history", {})
    monkeypatch.setattr(usage_service, "start_login_watch", lambda *a: None)
    h.vault.slot_secrets[("codex", "__default__")] = "secret-a"
    b = h.profile("codex", "B", secret=None)
    c = h.profile("codex", "C")
    s = h.session()
    # The target's own sign-in pane (home or no home) blocks a switch to it.
    _login_pane(h, s, "codex", b, live=False)
    got = await _call(s, "cli_profiles.set_default", {"agent_key": "codex", "profile_id": b})
    assert not got["ok"] and got["error"]["code"] == "LOGIN_IN_PROGRESS"
    # A live-store sign-in of ANY profile blocks every switch of the agent —
    # the live credential is nobody's own until it is harvested.
    h.owners.clear(); s.terminals.registry.clear()  # type: ignore[attr-defined]
    _login_pane(h, s, "codex", b, live=True)
    got = await _call(s, "cli_profiles.set_default", {"agent_key": "codex", "profile_id": c})
    assert not got["ok"] and got["error"]["code"] == "LOGIN_IN_PROGRESS"
    with pytest.raises(qf.FailoverRefused) as err:
        await h.service.begin_switch({
            "agent_key": "codex", "to_slot_id": c, "expected_current_slot_id": "__default__",
            "expected_epoch": 0, "idempotency_key": "k", "automatic": False,
        })
    assert err.value.code == "LOGIN_IN_PROGRESS" and err.value.details["profileId"] == b
    assert h.vault.switch_calls == []


@pytest.mark.asyncio
async def test_live_drift_parks_the_fresh_sign_in_instead_of_overwriting_the_active_slot(
    h: Harness, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A vendor without login isolation: the sign-in as B replaced the live
    credential (A's) with B's. Switching to B must not capture B's live
    credential into A's slot."""
    monkeypatch.setattr(ws_handlers, "_switch_history", {})
    monkeypatch.setattr(usage_service, "start_login_watch", lambda *a: None)
    # kilo signs in against the live store (no login isolation).
    h.vault.global_login_vendors = {"kilo"}
    h.vault.emails = {'{"token":"A"}': "a@x", '{"token":"B"}': "b@x", '{"token":"C"}': "c@x", '{"token":"X"}': "x@x"}
    a = h.profile("kilo", "A", secret='{"token":"A"}')
    h.store.set_default("kilo", a)
    b = h.profile("kilo", "B", secret=None)
    h.vault.live_secrets = {"kilo": '{"token":"B"}'}  # the completed live sign-in
    s = h.session()
    got = await _call(s, "cli_profiles.set_default", {"agent_key": "kilo", "profile_id": b})
    assert got["ok"] and got["payload"]["adoptedLiveLogin"] is True
    assert got["payload"]["needsLogin"] is False
    assert h.vault.switch_calls == []                       # nothing swapped
    assert h.vault.captures == [("kilo", b)]                # live -> B's slot
    assert h.vault.slot_secrets[("kilo", a)] == '{"token":"A"}'
    assert h.vault.slot_secrets[("kilo", b)] == '{"token":"B"}'
    assert h.store.list()["defaults"]["kilo"] == b
    # With a NON-empty target the live credential could be anyone's: the
    # failover route stops (ok frame, cancelled tx) — a manual switch does not
    # (test_manual_switch_proceeds_when_the_live_credential_drifted_...).
    h.vault.live_secrets["kilo"] = '{"token":"X"}'
    c = h.profile("kilo", "C", secret='{"token":"C"}')
    fp = qf.live_fingerprint(h.vault, "kilo", None)
    tx = await h.service.begin_switch({
        "agent_key": "kilo", "to_slot_id": c, "expected_current_slot_id": b,
        "expected_epoch": h.service.epoch("kilo"), "idempotency_key": "k", "automatic": False,
        "assume_live_is_current": True, "live_fingerprint": fp,
    })
    assert tx.state == "cancelled" and tx.reason == "live-drift" and h.vault.switch_calls == []
    assert tx.live_identity == {"email": "x@x", "signedIn": True}
    # The same idempotency key returns the cancelled transaction, never a retry.
    again = await h.service.begin_switch({
        "agent_key": "kilo", "to_slot_id": c, "expected_current_slot_id": b,
        "expected_epoch": h.service.epoch("kilo"), "idempotency_key": "k", "automatic": False,
        "assume_live_is_current": True, "live_fingerprint": fp,
    })
    assert again is tx and h.vault.switch_calls == []


def test_live_drift_is_about_identity_not_token_rotation(h: Harness) -> None:
    v = FakeVault(h.vault.root)
    v.global_login_vendors = {"kilo"}
    v.slot_secrets[("kilo", "a")] = '{"token":"A1"}'
    v.emails = {'{"token":"A1"}': "a@x", '{"token":"A2"}': "a@x", '{"token":"B"}': "b@x"}
    # Same account, rotated token (a refresh): not a drift.
    v.live_secrets = {"kilo": '{"token":"A2"}'}
    assert qf.live_drift(v, "kilo", "a", None) == "none"
    # A different identity live: drift.
    v.live_secrets = {"kilo": '{"token":"B"}'}
    assert qf.live_drift(v, "kilo", "a", None) == "drifted"
    # Identical payload: nothing to ask.
    v.live_secrets = {"kilo": '{"token":"A1"}'}
    assert qf.live_drift(v, "kilo", "a", None) == "none"
    # No identity to compare: a refresh and a foreign credential look alike,
    # so neither is assumed — the caller asks the user.
    v.emails = {}
    v.slot_secrets[("codex", "a")] = '{"token":"A1"}'
    v.live_secrets = {"codex": '{"token":"A2"}', "kilo": '{"token":"A2"}'}
    assert qf.live_drift(v, "codex", "a", None) == "unverifiable"
    assert qf.live_drift(v, "kilo", "a", None) == "unverifiable"
    # Unreadable store: unknown, and the caller lets the vault's own refusal speak.
    class Boom(FakeVault):
        def read_live(self, agent_key: str, *, strict: bool = False, scope: str | None = None) -> SimpleNamespace:
            raise RuntimeError("storeTokenPlaintext")
    bv = Boom(h.vault.root); bv.slot_secrets[("kilo", "a")] = "x"
    assert qf.live_drift(bv, "kilo", "a", None) == "unknown"


def _codex_secret(email: str, account_id: str, gen: int, *, in_claims: bool = False) -> str:
    import base64

    claims: dict[str, Any] = {"email": email}
    tokens: dict[str, Any] = {"access_token": f"at-{gen}", "refresh_token": f"rt-{gen}"}
    if in_claims:
        claims["https://api.openai.com/auth"] = {"chatgpt_account_id": account_id}
    else:
        tokens["account_id"] = account_id
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    tokens["id_token"] = f"h.{payload}.s"
    return json.dumps({"tokens": tokens})


def test_stable_account_id_beats_the_email_when_judging_drift(h: Harness) -> None:
    v = FakeVault(h.vault.root)
    # codex: same email, same chatgpt_account_id, rotated tokens → refresh.
    v.slot_secrets[("codex", "a")] = _codex_secret("a@x", "acct-1", 1)
    v.live_secrets = {"codex": _codex_secret("a@x", "acct-1", 2)}
    assert qf.live_drift(v, "codex", "a", None) == "none"
    # Same email, DIFFERENT account id (a team login): a different account.
    v.live_secrets = {"codex": _codex_secret("a@x", "acct-team", 2)}
    assert qf.live_drift(v, "codex", "a", None) == "drifted"
    # The id may also come from the id_token claim when auth.json lacks it.
    v.slot_secrets[("codex", "a")] = _codex_secret("a@x", "acct-1", 1, in_claims=True)
    v.live_secrets = {"codex": _codex_secret("a@x", "acct-1", 2, in_claims=True)}
    assert qf.live_drift(v, "codex", "a", None) == "none"
    v.live_secrets = {"codex": _codex_secret("a@x", "acct-team", 2, in_claims=True)}
    assert qf.live_drift(v, "codex", "a", None) == "drifted"
    # claude: the account record beside the secret carries accountUuid /
    # organizationUuid; same id, new tokens → refresh; same email in another
    # organization → drift.
    class ClaudeVault(FakeVault):
        def __init__(self, root: Path) -> None:
            super().__init__(root)
            self.accounts: dict[str, dict] = {}

        def read_slot(self, agent_key: str, slot_id: str, *, scope: str | None = None) -> SimpleNamespace:
            return SimpleNamespace(secret=self.slot_secrets.get((agent_key, slot_id)),
                                   account=self.accounts.get(f"slot:{slot_id}"))

        def read_live(self, agent_key: str, *, strict: bool = False, scope: str | None = None) -> SimpleNamespace:
            return SimpleNamespace(secret=self.__dict__.setdefault("live_secrets", {}).get(agent_key),
                                   account=self.accounts.get("live"))

    cv = ClaudeVault(h.vault.root)
    cv.slot_secrets[("claude", "a")] = json.dumps({"claudeAiOauth": {"accessToken": "1", "refreshToken": "r1"}})
    cv.live_secrets = {"claude": json.dumps({"claudeAiOauth": {"accessToken": "2", "refreshToken": "r2"}})}
    cv.accounts = {"slot:a": {"accountUuid": "u1", "organizationUuid": "o1", "emailAddress": "a@x"},
                   "live": {"accountUuid": "u1", "organizationUuid": "o1", "emailAddress": "a@x"}}
    assert qf.live_drift(cv, "claude", "a", None) == "none"
    cv.accounts["live"] = {"accountUuid": "u1", "organizationUuid": "o-team", "emailAddress": "a@x"}
    assert qf.live_drift(cv, "claude", "a", None) == "drifted"
    # No ids on either side: the email decides; no email either: unverifiable.
    cv.accounts = {"slot:a": {"emailAddress": "a@x"}, "live": {"emailAddress": "a@x"}}
    assert qf.live_drift(cv, "claude", "a", None) == "none"
    cv.accounts = {}
    assert qf.live_drift(cv, "claude", "a", None) == "unverifiable"


@pytest.mark.asyncio
async def test_unverifiable_live_credential_needs_the_users_word_on_the_failover_route(
    h: Harness, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ws_handlers, "_switch_history", {})
    monkeypatch.setattr(usage_service, "start_login_watch", lambda *a: None)
    h.vault.emails = {}  # an opaque credential: nothing names the account
    a = h.profile("kimi", "A", secret='{"token":"A1"}')
    h.store.set_default("kimi", a)
    b = h.profile("kimi", "B", secret='{"token":"B"}')
    h.vault.live_secrets = {"kimi": '{"token":"A2"}'}  # rotated — or foreign
    s = h.session()
    tx = await h.service.begin_switch({
        "agent_key": "kimi", "to_slot_id": b, "expected_current_slot_id": a,
        "expected_epoch": 0, "idempotency_key": "k1", "automatic": False,
    })
    assert tx.state == "cancelled" and tx.reason == "live-drift-unverified"
    assert tx.live_identity == {"email": None, "signedIn": True}
    # Re-sending the SAME key (even with the user's word) returns the cancelled
    # transaction: a confirmation is a new request with a new key.
    same = await h.service.begin_switch({
        "agent_key": "kimi", "to_slot_id": b, "expected_current_slot_id": a,
        "expected_epoch": 0, "idempotency_key": "k1", "automatic": False,
        "assume_live_is_current": True,
    })
    assert same is tx and h.vault.switch_calls == []
    # The account moving under the confirmation is caught by the expected fields.
    with pytest.raises(qf.FailoverRefused) as err:
        await h.service.begin_switch({
            "agent_key": "kimi", "to_slot_id": b, "expected_current_slot_id": a,
            "expected_epoch": 7, "idempotency_key": "k-late", "automatic": False,
            "assume_live_is_current": True,
        })
    assert err.value.code == "STALE_EPOCH"
    fingerprint = qf.live_fingerprint(h.vault, "kimi", None)
    assert fingerprint and tx.live_fingerprint == fingerprint
    assert h.service.epoch("kimi") == 0
    # The manual route never asks for the word, but a caller that sends it
    # must still bind it to a state: missing expected_* → BAD_REQUEST;
    # another account → STALE_STATE; same account but the epoch moved
    # (A -> C -> A) → STALE_EPOCH. None of these touches a credential.
    got = await _call(s, "cli_profiles.set_default", {"agent_key": "kimi", "profile_id": b,
                                                      "assume_live_is_current": True})
    assert not got["ok"] and got["error"]["code"] == "BAD_REQUEST"
    got = await _call(s, "cli_profiles.set_default", {"agent_key": "kimi", "profile_id": b,
                                                      "assume_live_is_current": True,
                                                      "expected_current_slot_id": "__default__",
                                                      "expected_epoch": 0,
                                                      "live_fingerprint": fingerprint})
    assert not got["ok"] and got["error"]["code"] == "STALE_STATE"
    assert got["error"]["details"]["currentSlotId"] == a
    got = await _call(s, "cli_profiles.set_default", {"agent_key": "kimi", "profile_id": b,
                                                      "assume_live_is_current": True,
                                                      "expected_current_slot_id": a,
                                                      "expected_epoch": 3,
                                                      "live_fingerprint": fingerprint})
    assert not got["ok"] and got["error"]["code"] == "STALE_EPOCH"
    assert got["error"]["details"]["epoch"] == 0
    # Without the fingerprint the word is refused outright: the epoch cannot
    # see a CLI rewriting the live store while the dialog is open.
    got = await _call(s, "cli_profiles.set_default", {"agent_key": "kimi", "profile_id": b,
                                                      "assume_live_is_current": True,
                                                      "expected_current_slot_id": a,
                                                      "expected_epoch": 0})
    assert not got["ok"] and got["error"]["code"] == "BAD_REQUEST"
    assert h.vault.switch_calls == [] and getattr(h.vault, "captures", []) == []
    assert h.vault.slot_secrets[("kimi", a)] == '{"token":"A1"}'
    # Same state as shown: a normal switch, and A's slot keeps the rotated
    # token so a switch back does not revive a dead one.
    got = await _call(s, "cli_profiles.set_default", {"agent_key": "kimi", "profile_id": b,
                                                      "assume_live_is_current": True,
                                                      "expected_current_slot_id": a,
                                                      "expected_epoch": 0,
                                                      "live_fingerprint": fingerprint})
    assert got["ok"] and got["payload"].get("adoptedLiveLogin") is False
    assert h.vault.switch_calls == [("kimi", a, b, None)]
    assert h.service.epoch("kimi") == 1
    # (The fake vault's switch does not move the live payload; the real one
    # restores B's — mirror that so the next reads see B live.)
    h.vault.live_secrets["kimi"] = h.vault.slot_secrets[("kimi", b)]
    # An ordinary manual call (no assume, no expected_*) is unchanged.
    got = await _call(s, "cli_profiles.set_default", {"agent_key": "kimi", "profile_id": a})
    assert got["ok"] and h.vault.switch_calls[-1] == ("kimi", b, a, None)
    h.vault.live_secrets["kimi"] = h.vault.slot_secrets[("kimi", a)]
    # A -> C -> A: the account is the same as first shown, the epoch is not.
    got = await _call(s, "cli_profiles.set_default", {"agent_key": "kimi", "profile_id": b,
                                                      "assume_live_is_current": True,
                                                      "expected_current_slot_id": a,
                                                      "expected_epoch": 0,
                                                      "live_fingerprint": fingerprint})
    assert not got["ok"] and got["error"]["code"] == "STALE_EPOCH"
    assert got["error"]["details"]["epoch"] == 2
    h.vault.live_secrets["kimi"] = '{"token":"B2"}'
    # The failover route: expected_* are mandatory there already; the
    # fingerprint is mandatory with the word, must match, and the word is
    # manual-only.
    with pytest.raises(qf.FailoverRefused) as err:
        await h.service.begin_switch({
            "agent_key": "kimi", "to_slot_id": b, "expected_current_slot_id": a,
            "expected_epoch": h.service.epoch("kimi"), "idempotency_key": "k3", "automatic": False,
            "assume_live_is_current": True,
        })
    assert err.value.code == "BAD_REQUEST"
    tx3 = await h.service.begin_switch({
        "agent_key": "kimi", "to_slot_id": b, "expected_current_slot_id": a,
        "expected_epoch": h.service.epoch("kimi"), "idempotency_key": "k4", "automatic": False,
    })
    assert tx3.state == "cancelled" and tx3.reason == "live-drift-unverified" and tx3.live_fingerprint
    tx4 = await h.service.begin_switch({
        "agent_key": "kimi", "to_slot_id": b, "expected_current_slot_id": a,
        "expected_epoch": h.service.epoch("kimi"), "idempotency_key": "k5", "automatic": False,
        "assume_live_is_current": True, "live_fingerprint": "stale",
    })
    assert tx4.state == "cancelled" and tx4.reason == "live-drift-unverified"
    tx5 = await h.service.begin_switch({
        "agent_key": "kimi", "to_slot_id": b, "expected_current_slot_id": a,
        "expected_epoch": h.service.epoch("kimi"), "idempotency_key": "k6", "automatic": False,
        "assume_live_is_current": True, "live_fingerprint": tx3.live_fingerprint,
    })
    assert tx5.state in ("committed", "preparing") and h.vault.switch_calls[-1] == ("kimi", a, b, None)


@pytest.mark.asyncio
async def test_manual_switch_proceeds_when_the_live_credential_drifted_and_the_target_is_not_empty(
    h: Harness, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A switch the user picked by hand is never refused for drift: the
    reconcile gate belongs to the quota failover transaction alone."""
    monkeypatch.setattr(ws_handlers, "_switch_history", {})
    monkeypatch.setattr(usage_service, "start_login_watch", lambda *a: None)
    h.vault.global_login_vendors = {"kilo"}
    h.vault.emails = {'{"token":"A"}': "a@x", '{"token":"B"}': "b@x", '{"token":"X"}': "x@x"}
    a = h.profile("kilo", "A", secret='{"token":"A"}')
    h.store.set_default("kilo", a)
    b = h.profile("kilo", "B", secret='{"token":"B"}')
    h.vault.live_secrets = {"kilo": '{"token":"X"}'}  # someone else signed in
    s = h.session()
    got = await _call(s, "cli_profiles.set_default", {"agent_key": "kilo", "profile_id": b})
    assert got["ok"], got
    assert got["payload"]["warning"] == "live-drift"
    assert [c[:3] for c in h.vault.switch_calls] == [("kilo", a, b)]
    assert h.store.list()["defaults"]["kilo"] == b
    # The failover transaction in the same situation still refuses.
    h.vault.live_secrets["kilo"] = '{"token":"X"}'
    tx = await h.service.begin_switch({
        "agent_key": "kilo", "to_slot_id": a, "expected_current_slot_id": b,
        "expected_epoch": h.service.epoch("kilo"), "idempotency_key": "k", "automatic": False,
    })
    assert tx.state == "cancelled" and tx.reason == "live-drift"
    assert [c[:3] for c in h.vault.switch_calls] == [("kilo", a, b)]


@pytest.mark.asyncio
async def test_manual_switch_does_not_ask_to_confirm_an_unverifiable_live_credential(
    h: Harness, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ws_handlers, "_switch_history", {})
    monkeypatch.setattr(usage_service, "start_login_watch", lambda *a: None)
    h.vault.emails = {}  # an opaque credential: nothing names the account
    a = h.profile("kimi", "A", secret='{"token":"A1"}')
    h.store.set_default("kimi", a)
    b = h.profile("kimi", "B", secret='{"token":"B"}')
    h.vault.live_secrets = {"kimi": '{"token":"A2"}'}  # rotated — or foreign
    s = h.session()
    got = await _call(s, "cli_profiles.set_default", {"agent_key": "kimi", "profile_id": b})
    assert got["ok"], got
    assert got["payload"]["warning"] == "live-drift-unverified"
    assert h.vault.switch_calls == [("kimi", a, b, None)]
    assert h.store.list()["defaults"]["kimi"] == b


@pytest.mark.asyncio
async def test_manual_switch_works_under_the_auto_policy(
    h: Harness, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ws_handlers, "_switch_history", {})
    monkeypatch.setattr(usage_service, "start_login_watch", lambda *a: None)
    await h.service.set_policy("auto")
    h.vault.emails = {'{"token":"A"}': "a@x", '{"token":"B"}': "b@x", '{"token":"X"}': "x@x"}
    a = h.profile("codex", "A", secret='{"token":"A"}')
    h.store.set_default("codex", a)
    b = h.profile("codex", "B", secret='{"token":"B"}')
    h.vault.live_secrets = {"codex": '{"token":"X"}'}
    s = h.session()
    got = await _call(s, "cli_profiles.set_default", {"agent_key": "codex", "profile_id": b})
    assert got["ok"], got
    assert h.store.list()["defaults"]["codex"] == b


@pytest.mark.asyncio
@pytest.mark.parametrize("drift", ["drifted", "unverifiable", "unknown", "none"])
async def test_manual_switch_never_runs_a_failover_gate_without_an_exhaustion_event(
    h: Harness, monkeypatch: pytest.MonkeyPatch, drift: str,
) -> None:
    """With no exhaustion incident, whatever the drift reading says, the manual
    route opens no failover transaction and refuses nothing."""
    monkeypatch.setattr(ws_handlers, "_switch_history", {})
    monkeypatch.setattr(usage_service, "start_login_watch", lambda *a: None)
    monkeypatch.setattr(qf, "live_drift", lambda *a, **k: drift)

    async def no_transaction(*a: Any, **k: Any) -> None:
        raise AssertionError("the manual route opened a failover transaction")

    monkeypatch.setattr(h.service, "begin_switch", no_transaction)
    a = h.profile("codex", "A", secret='{"token":"A"}')
    h.store.set_default("codex", a)
    b = h.profile("codex", "B", secret='{"token":"B"}')
    h.vault.live_secrets = {"codex": '{"token":"A"}'}
    s = h.session()
    got = await _call(s, "cli_profiles.set_default", {"agent_key": "codex", "profile_id": b})
    assert got["ok"], got
    assert h.vault.switch_calls == [("codex", a, b, None)]
    assert h.service.incidents == {} and h.service.transactions == {}


@pytest.mark.asyncio
async def test_regular_spawn_is_refused_while_a_live_store_sign_in_is_pending(h: Harness) -> None:
    h.vault.global_login_vendors = {"codex"}
    b = h.profile("codex", "B", secret=None)
    h.vault.pending_logins = {("codex", b)}
    assert ws_handlers._live_login_pending("codex") is True
    h.vault.pending_logins = set()
    assert ws_handlers._live_login_pending("codex") is False
    # An isolated vendor never reports a live-store sign-in.
    h.vault.global_login_vendors = set()
    h.vault.pending_logins = {("codex", b)}
    assert ws_handlers._live_login_pending("codex") is False


@pytest.mark.asyncio
async def test_both_capability_surfaces_carry_login_isolation(h: Harness) -> None:
    # cli_profiles.list (accounts UI) and quota_failover.get_state read the
    # same record; neither leaves the field to be guessed from login_home_env.
    s = h.session()
    listed = (await _call(s, "cli_profiles.list", {}))["payload"]["account_capabilities"]
    state = (await _call(s, "quota_failover.get_state", {}))["payload"]["capabilities"]
    from agent_team_backend.cli_vendors.registry import VENDORS
    for key in VENDORS:
        assert listed[key]["loginIsolation"] in ("isolated", "global"), key
        assert listed[key]["loginIsolation"] == state[key]["loginIsolation"], key


def test_capabilities_name_the_login_isolation_shape() -> None:
    caps = qf.capabilities()
    assert caps["claude"]["loginIsolation"] == "isolated"
    assert caps["codex"]["loginIsolation"] == "isolated"
    assert caps["kilo"]["loginIsolation"] == "global"
    assert all(c["loginIsolation"] in ("isolated", "global") for c in caps.values())


@pytest.mark.asyncio
async def test_manual_set_default_handler_calls_the_failover_hook(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    b = await _claude_two_accounts(h)
    monkeypatch.setattr(ws_handlers, "_switch_history", {})
    monkeypatch.setattr(usage_service, "start_login_watch", lambda *a: None)
    s = h.session()
    got = await _call(s, "cli_profiles.set_default", {"agent_key": "claude", "profile_id": b})
    assert got["ok"]
    assert h.service.epoch("claude") == 1


@pytest.mark.asyncio
async def test_a_manual_switch_away_from_the_exhausted_account_closes_its_incident(h: Harness) -> None:
    """12-12: after a manual switch the incident sat in notify-stopped, open,
    reminding about an account nobody is on any more (cf82d1d142ad)."""
    await h.service.set_policy("auto")
    h.vault.slot_secrets[("codex", "__default__")] = "secret"
    b = h.profile("codex", "B")
    s = h.session()
    h.pane(s, "t1", "codex", "pane-1", pin="__default__", auth_scope="codex")
    h.exhausted_reading("codex", "__default__")
    h.headroom_reading("codex", b)
    incident, _ = await h.service.report(h.report_payload("codex", "pane-1"))
    tx = h.service.transactions[incident.transaction_ids[0]]
    await h.service.on_manual_switch("codex", b)
    assert tx.state == "cancelled" and tx.reason == "manual-switch"
    assert incident.state == "notify-stopped" and incident.reason == "manual-switch"
    assert not incident.open
    assert f"stuck:{incident.id}" not in h.service._timers


@pytest.mark.asyncio
async def test_an_incident_already_stopped_is_closed_by_a_manual_switch_away_too(h: Harness) -> None:
    h.vault.slot_secrets[("codex", "__default__")] = "secret"
    b = h.profile("codex", "B")
    s = h.session()
    h.pane(s, "t1", "codex", "pane-1", pin="__default__", auth_scope="codex")
    h.exhausted_reading("codex", "__default__")
    incident, _ = await h.service.report(h.report_payload("codex", "pane-1"))
    incident.state = "notify-stopped"
    incident.reason = "no-candidate"
    await h.service.on_manual_switch("codex", b)
    assert not incident.open and incident.reason == "manual-switch"


@pytest.mark.asyncio
async def test_a_manual_switch_back_onto_the_exhausted_account_leaves_the_incident_open(h: Harness) -> None:
    await h.service.set_policy("auto")
    h.vault.slot_secrets[("codex", "__default__")] = "secret"
    b = h.profile("codex", "B")
    s = h.session()
    h.pane(s, "t1", "codex", "pane-1", pin="__default__", auth_scope="codex")
    h.exhausted_reading("codex", "__default__")
    h.headroom_reading("codex", b)
    incident, _ = await h.service.report(h.report_payload("codex", "pane-1"))
    await h.service.on_manual_switch("codex", None)
    assert incident.open and incident.state == "notify-stopped"


@pytest.mark.asyncio
@pytest.mark.parametrize(("answer", "expected"), [("confirm", "preparing"), ("cancel", "cancelled")])
async def test_a_switch_waiting_for_its_new_conversation_tells_the_confirmation_listeners(
        h: Harness, monkeypatch: pytest.MonkeyPatch, answer: str, expected: str) -> None:
    real = qf.capability

    def lossy(agent_key: str) -> dict[str, Any]:
        cap = real(agent_key)
        if agent_key == "codex":
            cap["resume"] = "lossy"
        return cap

    monkeypatch.setattr(qf, "capability", lossy)
    seen: list[dict[str, Any]] = []

    async def listener(event: dict[str, Any]) -> None:
        seen.append(event)

    remove = qf.add_confirmation_listener(listener)
    try:
        h.vault.slot_secrets[("codex", "__default__")] = "secret"
        b = h.profile("codex", "B")
        s = h.session()
        h.pane(s, "t1", "codex", "pane-1", pin="__default__", auth_scope="codex")
        tx = await h.service.begin_switch({
            "agent_key": "codex", "to_slot_id": b, "expected_current_slot_id": "__default__",
            "expected_epoch": 0, "idempotency_key": "m", "automatic": False,
        })
        await asyncio.sleep(0)
        assert [(e["transactionId"], e["state"], e["toSlotId"], e["paneIds"]) for e in seen] == [
            (tx.id, "awaiting-confirmation", b, ["pane-1"])]
        if answer == "confirm":
            await h.service.confirm(tx.id)
        else:
            await h.service.cancel(tx.id)
        await asyncio.sleep(0)
        assert (seen[-1]["transactionId"], seen[-1]["state"]) == (tx.id, expected)
        assert len(seen) == 2
    finally:
        remove()


@pytest.mark.asyncio
async def test_a_late_no_to_the_new_conversation_question_does_not_undo_a_confirmed_switch(
        h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    real = qf.capability

    def lossy(agent_key: str) -> dict[str, Any]:
        cap = real(agent_key)
        if agent_key == "codex":
            cap["resume"] = "lossy"
        return cap

    monkeypatch.setattr(qf, "capability", lossy)
    h.vault.slot_secrets[("codex", "__default__")] = "secret"
    b = h.profile("codex", "B")
    s = h.session()
    h.pane(s, "t1", "codex", "pane-1", pin="__default__", auth_scope="codex")
    tx = await h.service.begin_switch({
        "agent_key": "codex", "to_slot_id": b, "expected_current_slot_id": "__default__",
        "expected_epoch": 0, "idempotency_key": "m", "automatic": False,
    })
    # One side said yes (a chat card); the window's late "Cancel" arrives after.
    await h.service.confirm(tx.id)
    got = await _call(s, "quota_failover.cancel_confirmation", {"transaction_id": tx.id})
    assert not got["ok"] and got["error"]["code"] == "BAD_STATE"
    with pytest.raises(qf.FailoverRefused) as err:
        await h.service.cancel_confirmation(tx.id)
    assert err.value.code == "BAD_STATE"
    assert tx.state == "preparing" and tx.confirmation == "confirmed"


@pytest.mark.asyncio
async def test_no_to_the_new_conversation_question_cancels_while_it_is_still_asked(
        h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    real = qf.capability

    def lossy(agent_key: str) -> dict[str, Any]:
        cap = real(agent_key)
        if agent_key == "codex":
            cap["resume"] = "lossy"
        return cap

    monkeypatch.setattr(qf, "capability", lossy)
    h.vault.slot_secrets[("codex", "__default__")] = "secret"
    b = h.profile("codex", "B")
    s = h.session()
    h.pane(s, "t1", "codex", "pane-1", pin="__default__", auth_scope="codex")
    tx = await h.service.begin_switch({
        "agent_key": "codex", "to_slot_id": b, "expected_current_slot_id": "__default__",
        "expected_epoch": 0, "idempotency_key": "m", "automatic": False,
    })
    got = await _call(s, "quota_failover.cancel_confirmation", {"transaction_id": tx.id})
    assert got["ok"] and got["payload"]["transaction"]["state"] == "cancelled"
    assert h.vault.switch_calls == []


# ── the account whose quota resets soonest ────────────────────────────────────

def test_ranking_prefers_the_account_that_resets_soonest_after_the_users_order() -> None:
    soon = snap("claude", [window("session", 70, 3600), window("weekly", 70, 86400)])
    late = snap("claude", [window("session", 10, 3600), window("weekly", 10, 5 * 86400)])
    spent = snap("claude", [window("session", 100, 600)])
    args = dict(
        slot_ids=["__default__", "late", "soon", "spent"], current_slot_id="__default__",
        snapshots={"late": late, "soon": soon, "spent": spent}, login_states={},
        tried=set(), now=NOW,
    )
    rows = qf.rank_candidates(**args)
    # Soonest reset first, though it has less headroom; a spent account is
    # still left out, however soon it resets.
    assert [(r["slotId"], r["excluded"]) for r in rows] == [
        ("soon", None), ("late", None), ("__default__", "current"), ("spent", "exhausted"),
    ]
    assert rows[0]["resetsAt"] == iso(NOW + 86400)
    assert rows[-1]["resetsAt"] == iso(NOW + 600)
    # The user's own order still comes first.
    ordered = qf.rank_candidates(**args, slot_order=["late", "soon"])
    assert [r["slotId"] for r in ordered][:2] == ["late", "soon"]


async def _claude_accounts(h: Harness, *names: str) -> list[str]:
    h.vault.slot_secrets[("claude", "__default__")] = CLAUDE_SECRET
    return [h.profile("claude", name, secret=CLAUDE_SECRET) for name in names]


def _reading(h: Harness, slot: str, used: float, weekly_resets_in: float) -> None:
    now = h.clock.now()
    h.usage.account_snapshots.setdefault("claude", {})[slot] = snap(
        "claude", [window("session", min(used, 50), 3600, now=now),
                   window("weekly", used, weekly_resets_in, now=now)], fetched_at=now,
    )


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_auto_switches_to_the_account_that_resets_soonest(h: Harness) -> None:
    await h.service.set_policy("auto")
    late, soon, spent = await _claude_accounts(h, "Late", "Soon", "Spent")
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__", auth_scope="claude")
    h.exhausted_reading("claude", "__default__")
    _reading(h, late, 10, 5 * 86400)
    _reading(h, soon, 80, 86400)
    h.exhausted_reading("claude", spent, resets_in=600)
    await h.service.report(h.report_payload("claude", "pane-1"))
    await _settle_tasks()
    assert h.vault.switch_calls == [("claude", "__default__", soon, None)]


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_every_account_spent_switches_when_the_first_one_resets(h: Harness) -> None:
    await h.service.set_policy("auto")
    later, first = await _claude_accounts(h, "Later", "First")
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__", auth_scope="claude")
    h.exhausted_reading("claude", "__default__", resets_in=9 * 86400)
    h.exhausted_reading("claude", later, resets_in=2 * 86400)
    h.exhausted_reading("claude", first, resets_in=86400)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1"))
    assert incident.state == "notify-stopped" and incident.reason == "no-candidate"
    key = f"reset:{incident.id}:{first}"
    assert key in h.service._timers and f"reset:{incident.id}:{later}" not in h.service._timers
    # Before the reset nothing moves.
    await h.service.tick(key)
    await _settle_tasks()
    assert h.vault.switch_calls == []
    incident.rearmed.clear()
    # Once it has reset — no new usage reading needed — the run takes it.
    h.clock.advance(86400 + qf.RESET_GRACE_S)
    await h.service.tick(key)
    await _settle_tasks()
    assert h.vault.switch_calls == [("claude", "__default__", first, None)]


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_an_account_that_recovers_early_is_taken_without_waiting(h: Harness) -> None:
    await h.service.set_policy("auto")
    early, first = await _claude_accounts(h, "Early", "First")
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__", auth_scope="claude")
    h.exhausted_reading("claude", "__default__", resets_in=9 * 86400)
    h.exhausted_reading("claude", early, resets_in=3 * 86400)
    h.exhausted_reading("claude", first, resets_in=86400)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1"))
    assert f"reset:{incident.id}:{first}" in h.service._timers
    # Another account reads headroom well before that reset.
    h.clock.advance(3600)
    h.headroom_reading("claude", early)
    h.service.observe_usage("claude", early, h.usage.account_snapshots["claude"][early])
    await _settle_tasks()
    assert h.vault.switch_calls == [("claude", "__default__", early, None)]


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_no_reset_wait_outside_the_auto_policy(h: Harness) -> None:
    await h.service.set_policy("notify")
    (first,) = await _claude_accounts(h, "First")
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__", auth_scope="claude")
    h.exhausted_reading("claude", "__default__")
    h.exhausted_reading("claude", first, resets_in=600)
    await h.service.report(h.report_payload("claude", "pane-1"))
    await _settle_tasks()
    assert not [k for k in h.service._timers if k.startswith("reset:")]


# ── the reset wait outlives a restart ─────────────────────────────────────────

async def _spent_run_waiting(h: Harness) -> tuple[qf.Incident, str, str]:
    await h.service.set_policy("auto")
    later, first = await _claude_accounts(h, "Later", "First")
    s = h.session()
    h.pane(s, "t1", "claude", "pane-1", pin="__default__", auth_scope="claude")
    h.exhausted_reading("claude", "__default__", resets_in=9 * 86400)
    h.exhausted_reading("claude", later, resets_in=2 * 86400)
    h.exhausted_reading("claude", first, resets_in=86400)
    incident, _ = await h.service.report(h.report_payload("claude", "pane-1"))
    assert incident.reason == "no-candidate"
    return incident, later, first


def _restart(h: Harness, monkeypatch: pytest.MonkeyPatch) -> qf.QuotaFailoverService:
    for handle in h.service._timers.values():
        handle.cancel()
    h.service = qf.QuotaFailoverService(h.db, now=h.clock.now)
    monkeypatch.setattr(app, "quota_failover", h.service)
    return h.service


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_a_reset_wait_is_kept_and_taken_after_a_restart(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    _incident, _later, first = await _spent_run_waiting(h)
    wait = h.service.store.reset_waits()["claude"]
    assert wait["slotId"] == first and wait["from"] == "__default__"
    assert wait["at"] == pytest.approx(h.clock.now() + 86400, abs=1)
    service = _restart(h, monkeypatch)
    service.restore_reset_waits()
    assert "reset-wait:claude" in service._timers
    # The reset has passed by the time it is due: a fresh run takes the account.
    h.clock.advance(86400 + qf.RESET_GRACE_S)
    await service.tick("reset-wait:claude")
    await _settle_tasks()
    assert h.vault.switch_calls == [("claude", "__default__", first, None)]
    assert service.store.reset_waits() == {}


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_a_reset_wait_already_past_at_restart_is_looked_at_at_once(
    h: Harness, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _incident, _later, first = await _spent_run_waiting(h)
    h.clock.advance(2 * 3600 + 86400)
    service = _restart(h, monkeypatch)
    service.restore_reset_waits()
    assert service._timers["reset-wait:claude"].when() <= asyncio.get_running_loop().time() + 0.01
    await _settle_tasks()
    assert h.vault.switch_calls == [("claude", "__default__", first, None)]


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_a_restored_wait_does_nothing_once_the_pool_moved_or_outside_auto(
    h: Harness, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _incident, later, _first = await _spent_run_waiting(h)
    service = _restart(h, monkeypatch)
    h.clock.advance(86400 + qf.RESET_GRACE_S)
    await service.set_policy("notify")
    await service.tick("reset-wait:claude")
    await _settle_tasks()
    assert h.vault.switch_calls == [] and service.store.reset_waits() == {}
    # The user moved the pool themselves: a wait left from the old account is dropped.
    await service.set_policy("auto")
    service.store.set_reset_wait("claude", {"slotId": later, "from": later, "at": h.clock.now()}, now=h.clock.now())
    await service.tick("reset-wait:claude")
    await _settle_tasks()
    assert h.vault.switch_calls == [] and service.store.reset_waits() == {}


@pytest.mark.asyncio
@pytest.mark.usefixtures("claude_hot")
async def test_the_wait_is_cleared_when_the_run_takes_the_reset_account(h: Harness) -> None:
    incident, _later, first = await _spent_run_waiting(h)
    h.clock.advance(86400 + qf.RESET_GRACE_S)
    await h.service.tick(f"reset:{incident.id}:{first}")
    await _settle_tasks()
    assert h.vault.switch_calls == [("claude", "__default__", first, None)]
    assert h.service.store.reset_waits() == {}
