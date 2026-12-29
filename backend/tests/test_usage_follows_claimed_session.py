"""Usage counted on a pane only guessed to be on a Claude session (two panes in
one folder, one of them typed /clear) goes with the session to the pane that
claims it: the usage book (pane, group, stage, account, day) and the cost
ledger alike, every total unchanged."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

import agent_team_backend.app as app_module
from agent_team_backend import agent_messaging
from agent_team_backend.cost_ledger import CostLedger
from agent_team_backend.db import Database
from agent_team_backend.log_readers.base import ActivityEvent, TokenUsage
from agent_team_backend.pane_account_history import PaneAccountHistory, parse_event_time
from agent_team_backend.tokens_store import TokensStore
from tests.test_cli_hook_endpoint import _rotated_post, client, events, rotated  # noqa: F401

WS = "/ws/alpha"
TS = "2026-12-28T12:00:00Z"
T = parse_event_time(TS)


def _at(offset: float) -> str:
    from datetime import datetime, timezone

    return datetime.fromtimestamp(T + offset, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _usage(n: int, at: str = TS) -> TokenUsage:
    return TokenUsage(vendor="claude", input_tokens=100, output_tokens=10, cwd=WS, session_id="new-sid",
                      file_path="/p/new-sid.jsonl", dedup_key=f"m{n}::r{n}", timestamp=at)


def _store(tmp_path: Path) -> TokensStore:
    return TokensStore(global_path=tmp_path / "tokens.json", workspace_base_dir=tmp_path / "workspaces",
                       ingestion_state_path=tmp_path / "token-ingestion-state.json",
                       db=Database(tmp_path / "tokens.db"))


@pytest.fixture()
def books(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, rotated: Any) -> SimpleNamespace:  # noqa: F811
    """Both books in a temporary home, a run going, "other" guessed to be on
    new-sid; each pane has its own stage, slot, group and account."""
    store = _store(tmp_path)
    store.start_run(WS, run_id="run-1", task="t", run_dir="")
    db = Database(tmp_path / "ledger.db")
    monkeypatch.setattr(app_module, "tokens_store", store)
    monkeypatch.setattr(app_module, "cost_ledger", CostLedger(db))
    monkeypatch.setattr(app_module, "_schedule_tokens_broadcast", lambda _ws: None)
    history = PaneAccountHistory(Database(tmp_path / "accounts.db"))
    history.pin("other", "acc-b", T - 1000)
    history.pin("pw", "acc-a", T - 1000)
    monkeypatch.setattr(app_module, "pane_account_history", history)
    for name in ("_ALIASES", "_ALIASES_BY_TARGET", "_ALIAS_ORDER", "_RETIRED_ALIASES"):
        monkeypatch.setattr(agent_messaging, name, {})
    attribution = rotated.attribution
    monkeypatch.setattr(attribution, "_lookup_workspace_for", lambda _u: WS)
    pw = attribution._panes["pw"]
    pw.stage_id, pw.slot_key, pw.group_id = "s-a", "s-a:A", "g-a"
    attribution.register_pane("other", vendor="claude", cwd=WS, workspace_path=WS,
                              stage_id="s-b", slot_key="s-b:B", group_id="g-b")
    monkeypatch.setattr(attribution, "_cwd_matches", lambda *_a: True)
    record = SimpleNamespace(vendor="claude", session_id="new-sid", file_path="/p/new-sid.jsonl")
    assert attribution._lookup_pane_for(record)[0] == "other"
    assert attribution.is_guessed("new-sid")
    return SimpleNamespace(store=store, db=db, attribution=attribution, tmp_path=tmp_path, history=history)


def _renumber(b: SimpleNamespace, old: str, new: str) -> None:
    """What a pane rebuilt, reopened or restored under a new id declares
    (ws_handlers agent_msg_register: add_aliases, then the kept usage notes it)."""
    aliased = agent_messaging.add_aliases(new, [old], WS)
    app_module.tokens_store.note_pane_ids(new, aliased)


def _restart(b: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Navide started anew: the books and the accounts from disk, no pane known,
    no id resolving to another."""
    from agent_team_backend.log_readers.attribution import Attribution

    b.store.flush()
    b.store = _store(b.tmp_path)
    monkeypatch.setattr(app_module, "tokens_store", b.store)
    b.history = PaneAccountHistory(Database(b.tmp_path / "accounts.db"))
    monkeypatch.setattr(app_module, "pane_account_history", b.history)
    for name in ("_ALIASES", "_ALIASES_BY_TARGET", "_ALIAS_ORDER", "_RETIRED_ALIASES"):
        monkeypatch.setattr(agent_messaging, name, {})
    fresh = Attribution(list(b.attribution._readers.values()), workspaces_path=b.tmp_path / "again.json")
    monkeypatch.setattr(fresh, "_lookup_workspace_for", lambda _u: WS)
    monkeypatch.setattr(app_module, "attribution", fresh)
    b.attribution = fresh
    return fresh


def _on_session(b: SimpleNamespace, pane: str, *, slot: str, stage: str | None, group: str) -> None:
    """``pane`` comes on the session for certain (its own id, a restore, a resume)."""
    b.attribution.register_pane(pane, vendor="claude", cwd=WS, workspace_path=WS, stage_id=stage,
                                slot_key=slot, group_id=group, explicit_session_id="new-sid", defer_baseline=True)


def _ledger_accounts(b: SimpleNamespace) -> dict[str, str]:
    with b.db.transaction() as cur:
        return {r["dedup_key"]: r["profile_id"] for r in cur.execute("SELECT * FROM usage_calls")}


def _pane_sessions(b: SimpleNamespace) -> list[str]:
    with b.db.transaction() as cur:
        return sorted(r["pane"] for r in cur.execute("SELECT pane FROM pane_sessions WHERE session_id = 'new-sid'"))


def _nonzero(buckets: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in buckets.items() if any(v.get(f) for f in ("input", "output", "calls"))}


def _views(b: SimpleNamespace) -> dict[str, Any]:
    snap = b.store.snapshot(WS)
    ws, g = snap["workspace"], snap["global"]
    cum, run = ws["cumulative"], ws["current_run"] or {}
    days = {p: {f: sum(d[f] for d in by_day.values()) for f in ("input", "cache_read", "output", "calls")}
            for p, by_day in g["by_account_day"].get("claude", {}).items()}
    return {
        "accounts": _nonzero(cum["by_account"]), "groups": _nonzero(cum["by_group"]),
        "stages": _nonzero(cum["by_stage"]), "panes": _nonzero(run.get("by_pane", {})),
        "run_groups": _nonzero(run.get("by_group", {})), "run_stages": _nonzero(run.get("by_stage", {})),
        "global_accounts": _nonzero(g["by_account"]),
        "account_days": {p: d for p, d in days.items() if d["calls"]},
        "ledger": _ledger(b),
    }


def _totals(b: SimpleNamespace) -> dict[str, Any]:
    snap = b.store.snapshot(WS)
    ws, g = snap["workspace"], snap["global"]
    cum = ws["cumulative"]
    return {"ws": cum["totals"], "run": (ws["current_run"] or {}).get("totals"), "vendor": cum["by_vendor"],
            "all_time": g["all_time"], "by_day": g["by_day"], "g_vendor": g["by_vendor"]}


def _sums(views: dict[str, Any]) -> dict[str, int]:
    return {name: sum(v["calls"] for v in buckets.values())
            for name, buckets in views.items() if name != "ledger"} | {"ledger": len(views["ledger"])}


def _ledger(b: SimpleNamespace) -> list[tuple[str, str]]:
    with b.db.transaction() as cur:
        return [(r["pane"], r["profile_id"]) for r in cur.execute("SELECT * FROM usage_calls ORDER BY dedup_key")]


def _negatives(b: SimpleNamespace) -> list[str]:
    snap = b.store.snapshot(WS)
    found: list[str] = []

    def walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, f"{path}/{k}")
        elif isinstance(node, (int, float)) and not isinstance(node, bool) and node < 0:
            found.append(path)

    walk(snap, "")
    return found


def _claim(client: TestClient) -> None:  # noqa: F811
    _rotated_post(client, "session_start", hook_event_name="SessionStart", source="clear")
    assert app_module.attribution.pane_for_session("new-sid")[0] == "pw"


def _on(pane: str, account: str, stage: str, slot: str, group: str, calls: int) -> dict[str, Any]:
    bucket = {"input": 100 * calls, "output": 10 * calls, "calls": calls}
    return {
        "accounts": {account: bucket}, "groups": {group: bucket}, "stages": {stage: bucket},
        "panes": {slot: bucket}, "run_groups": {group: bucket}, "run_stages": {stage: bucket},
        "global_accounts": {account: bucket},
        "account_days": {account: {"input": 100 * calls, "cache_read": 0, "output": 10 * calls, "calls": calls}},
        "ledger": [(slot, account)] * calls,
    }


async def test_usage_counted_on_the_guessed_pane_goes_to_the_pane_that_claims_the_session(
    books: SimpleNamespace, client: TestClient,  # noqa: F811
) -> None:
    for n in (1, 2):
        assert (await app_module._on_log_token_usage(_usage(n))).handled
    assert _views(books) == _on("other", "acc-b", "s-b", "s-b:B", "g-b", 2)
    _claim(client)
    assert _views(books) == _on("pw", "acc-a", "s-a", "s-a:A", "g-a", 2)


async def test_moving_it_changes_no_total_anywhere(books: SimpleNamespace, client: TestClient) -> None:  # noqa: F811
    for n in (1, 2, 3):
        await app_module._on_log_token_usage(_usage(n))
    totals, sums = _totals(books), _sums(_views(books))
    _claim(client)
    assert set(_views(books)["accounts"]) == {"acc-a"}  # it did move
    assert _totals(books) == totals
    assert _sums(_views(books)) == sums
    assert _negatives(books) == []


@pytest.mark.parametrize("scope", ["run", "workspace", "global"])
async def test_what_was_cleared_meanwhile_is_not_taken_back(
    books: SimpleNamespace, client: TestClient, scope: str,  # noqa: F811
) -> None:
    """The user cleared the totals after the first call: only the second moves,
    and nothing anywhere goes below zero."""
    await app_module._on_log_token_usage(_usage(1))
    books.store.reset(scope, WS)
    await app_module._on_log_token_usage(_usage(2))
    _claim(client)
    assert _negatives(books) == []
    views = _views(books)
    assert "acc-b" not in views["accounts"] and "acc-b" not in views["global_accounts"]
    assert "s-b:B" not in views["panes"] and "g-b" not in views["groups"]
    # What each clear empties: the run's totals; the folder's (its run goes too); everything else.
    panes, folder, everywhere = {"run": (1, 2, 2), "workspace": (None, 1, 2), "global": (2, 2, 1)}[scope]
    assert views["panes"].get("s-a:A", {}).get("calls") == panes
    assert views["accounts"]["acc-a"]["calls"] == folder
    assert views["global_accounts"]["acc-a"]["calls"] == everywhere


async def test_a_session_nobody_claims_stays_where_it_was_counted(
    books: SimpleNamespace, client: TestClient,  # noqa: F811
) -> None:
    """Without the claim nothing moves, and both books keep saying the same pane
    and account for each call."""
    for n in (1, 2):
        await app_module._on_log_token_usage(_usage(n))
    other = _on("other", "acc-b", "s-b", "s-b:B", "g-b", 2)
    assert _views(books) == other
    _rotated_post(client, "stop", last_assistant_message="the turn")  # a hook, not a claim
    await app_module._on_log_token_usage(_usage(3))
    assert app_module.attribution.pane_for_session("new-sid")[0] == "other"
    assert _views(books) == _on("other", "acc-b", "s-b", "s-b:B", "g-b", 3)


def _binding(**kw: Any) -> Any:
    from agent_team_backend.log_readers.attribution import SessionBinding

    return SessionBinding(pane_id="pw", resume_id="new-sid", workspace_path=WS, **kw)


async def test_the_claiming_pane_restored_under_a_new_id_takes_it_on_its_old_account(
    books: SimpleNamespace, client: TestClient, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    """T1 (restart; put away and opened again). The claim (what /clear left,
    take_up_clear_marks) names the saved id; the pane comes back under a new one,
    pinned anew, and its first usage moves what was kept, each call on the
    account the pane ran on at that call's time."""
    for n in (1, 2):
        await app_module._on_log_token_usage(_usage(n))
    _restart(books, monkeypatch)
    await app_module._publish_bound_session(_binding(released_pane="other"), "claude", "new-sid", WS)
    assert _views(books) == _on("other", "acc-b", "s-b", "s-b:B", "g-b", 2)  # kept, not lost
    _renumber(books, "pw", "pw2")
    books.history.pin("pw2", "acc-a2", T + 5000)
    _on_session(books, "pw2", slot="s-a:A", stage="s-a", group="g-a")
    await app_module._on_log_token_usage(_usage(3, _at(6000)))
    views = _views(books)
    assert views["accounts"] == {"acc-a": {"input": 200, "output": 20, "calls": 2},
                                 "acc-a2": {"input": 100, "output": 10, "calls": 1}}
    assert views["panes"] == {"s-a:A": {"input": 300, "output": 30, "calls": 3}}
    assert _ledger_accounts(books) == {"m1::r1": "acc-a", "m2::r2": "acc-a", "m3::r3": "acc-a2"}


@pytest.mark.parametrize("restarted", [False, True])
async def test_the_guessed_pane_under_a_new_id_keeps_what_it_counted(
    books: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, restarted: bool,
) -> None:
    """T2, and after a restart: the guess held. Nobody claims the session, the
    pane it was counted on goes on with it under a new id: every number and
    every account stays as it was, nothing becomes unknown. A manual pane, its
    usage filed under its id, which changes."""
    books.attribution._panes["other"].slot_key = ""
    for n in (1, 2):
        await app_module._on_log_token_usage(_usage(n))
    before = _views(books)
    assert before["ledger"] == [("other", "acc-b")] * 2
    if restarted:
        _restart(books, monkeypatch)
    else:
        books.attribution.unregister_pane("other")
    _renumber(books, "other", "other2")
    books.history.pin("other2", "acc-b", T + 5000)
    _on_session(books, "other2", slot="", stage="s-b", group="g-b")
    await app_module._on_log_token_usage(_usage(3, _at(6000)))
    views = _views(books)
    assert views["accounts"] == {"acc-b": {"input": 300, "output": 30, "calls": 3}}
    assert views["global_accounts"] == {"acc-b": {"input": 300, "output": 30, "calls": 3}}
    assert views["stages"] == {"s-b": {"input": 300, "output": 30, "calls": 3}}
    assert views["groups"] == {"g-b": {"input": 300, "output": 30, "calls": 3}}
    assert views["ledger"] == before["ledger"] + [("other2", "acc-b")]
    if not restarted:
        assert views["panes"] == {"other": {"input": 200, "output": 20, "calls": 2},
                                  "other2": {"input": 100, "output": 10, "calls": 1}}
    assert app_module.tokens_store.kept_guessed("new-sid") is None


async def test_an_account_switched_under_the_running_cli_is_read_where_it_was_switched(
    books: SimpleNamespace, client: TestClient,  # noqa: F811
) -> None:
    """T3 (window reloaded, group detached): the CLI keeps its id, the pane is
    shown under a new one pinned on restore; the account switched without a
    rebuild only on the CLI's id. Each call goes to the account of its time."""
    _renumber(books, "pw", "pw2")
    books.history.pin("pw2", "acc-a", T - 500)
    books.history.pin("pw", "acc-c", T + 100)
    await app_module._on_log_token_usage(_usage(1))
    await app_module._on_log_token_usage(_usage(2, _at(200)))
    _claim(client)
    assert _ledger_accounts(books) == {"m1::r1": "acc-a", "m2::r2": "acc-c"}
    accounts = _views(books)["accounts"]
    assert {p: v["calls"] for p, v in accounts.items()} == {"acc-a": 1, "acc-c": 1}


async def test_a_pane_rebuilt_on_another_account_takes_its_calls_on_the_old_one(books: SimpleNamespace) -> None:
    """T4 (rebuilt for an account switch, rescue): a call written just before the
    rebuild pinned the new id stays on the account it ran on."""
    await app_module._on_log_token_usage(_usage(1, _at(-5)))
    books.history.release("pw", T)
    _renumber(books, "pw", "pw2")
    books.history.pin("pw2", "acc-c", T)
    books.attribution.unregister_pane("pw")
    books.attribution.register_pane("pw2", vendor="claude", cwd=WS, workspace_path=WS, stage_id="s-a",
                                    slot_key="s-a:A", group_id="g-a", defer_baseline=True)
    await app_module._publish_bound_session(_binding_for("pw2"), "claude", "new-sid", WS)
    assert _ledger_accounts(books) == {"m1::r1": "acc-a"}
    assert set(_views(books)["accounts"]) == {"acc-a"}


@pytest.mark.parametrize("whose", ["claiming", "guessed"])
async def test_a_pane_renumbered_twice_before_a_restart_is_still_known(
    books: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, whose: str,
) -> None:
    """T5: a restart keeps only the last of the ids; the kept usage noted the others."""
    for n in (1, 2):
        await app_module._on_log_token_usage(_usage(n))
    if whose == "claiming":
        books.attribution.unregister_pane("pw")
        await app_module._publish_bound_session(_binding(released_pane="other"), "claude", "new-sid", WS)
        _renumber(books, "pw", "pw2")
        _renumber(books, "pw2", "pw3")
        _restart(books, monkeypatch)
        _renumber(books, "pw3", "pw4")
        _on_session(books, "pw4", slot="s-a:A", stage="s-a", group="g-a")
        await app_module._on_log_token_usage(_usage(3, _at(6000)))
        assert {k: v["calls"] for k, v in _views(books)["accounts"].items()} == {"acc-a": 2, "unknown": 1}
        assert _ledger_accounts(books)["m1::r1"] == "acc-a"
    else:
        _renumber(books, "other", "other2")
        _renumber(books, "other2", "other3")
        _restart(books, monkeypatch)
        _renumber(books, "other3", "other4")
        books.attribution.register_pane("other4", vendor="claude", cwd=WS, workspace_path=WS, stage_id="s-b",
                                        slot_key="s-b:B", group_id="g-b", defer_baseline=True)
        await app_module._publish_bound_session(_binding_for("other4"), "claude", "new-sid", WS)
        assert _views(books)["accounts"] == {"acc-b": {"input": 200, "output": 20, "calls": 2}}
        assert app_module.tokens_store.kept_guessed("new-sid") is None


async def test_the_guessed_pane_switched_to_another_cli_does_not_drop_what_is_kept(
    books: SimpleNamespace, client: TestClient,  # noqa: F811
) -> None:
    """T6: the guessed pane changes CLI (a new id resolving to the old one) before
    the right pane claims the session: it still moves."""
    for n in (1, 2):
        await app_module._on_log_token_usage(_usage(n))
    books.attribution.unregister_pane("other")
    _renumber(books, "other", "other2")
    books.history.pin("other2", "codex-acc", T + 50)
    books.attribution.register_pane("other2", vendor="codex", cwd=WS, workspace_path=WS, defer_baseline=True)
    _claim(client)
    assert _views(books) == _on("pw", "acc-a", "s-a", "s-a:A", "g-a", 2)


async def test_a_pane_resumed_from_history_with_no_claim_moves_nothing(books: SimpleNamespace) -> None:
    """T7: closed, then resumed from history under an id nothing ties to the old
    one, and nobody claims: nothing moves, no account becomes unknown."""
    for n in (1, 2):
        await app_module._on_log_token_usage(_usage(n))
    books.attribution.unregister_pane("other")
    _on_session(books, "other9", slot="", stage=None, group="")
    await app_module._on_log_token_usage(_usage(3, _at(6000)))
    assert _ledger_accounts(books)["m1::r1"] == "acc-b" and _ledger_accounts(books)["m2::r2"] == "acc-b"
    assert _views(books)["accounts"]["acc-b"]["calls"] == 2
    assert app_module.tokens_store.kept_guessed("new-sid") is None


async def test_calls_kept_under_two_ids_of_the_guessed_pane_all_move(
    books: SimpleNamespace, client: TestClient,  # noqa: F811
) -> None:
    """T8: the guessed pane is rebuilt while it is guessed to be on the session;
    calls on both of its ids move, and neither keeps its pane-session row."""
    record = SimpleNamespace(vendor="claude", session_id="new-sid", file_path="/p/new-sid.jsonl")
    await app_module._on_log_token_usage(_usage(1))
    books.attribution.unregister_pane("other")
    books.attribution._released_session_ids.discard("new-sid")  # guessed again, to the rebuilt pane
    _renumber(books, "other", "other2")
    books.history.pin("other2", "acc-b", T - 1000)
    books.attribution.register_pane("other2", vendor="claude", cwd=WS, workspace_path=WS, group_id="g-b")
    assert books.attribution._lookup_pane_for(record)[0] == "other2"
    assert books.attribution.is_guessed("new-sid")
    await app_module._on_log_token_usage(_usage(2))
    assert _pane_sessions(books) == ["other2", "s-b:B"]
    _claim(client)
    assert _pane_sessions(books) == ["s-a:A"]
    assert _ledger_accounts(books) == {"m1::r1": "acc-a", "m2::r2": "acc-a"}
    assert set(_views(books)["accounts"]) == {"acc-a"}


@pytest.mark.parametrize("guessed", [True, False])
async def test_a_turn_end_says_the_session_only_while_it_is_guessed(
    monkeypatch: pytest.MonkeyPatch, guessed: bool,
) -> None:
    seen: list[dict[str, Any]] = []
    monkeypatch.setattr(app_module.attribution, "attribute",
                        lambda usage: SimpleNamespace(workspace_path=WS, pane_id="other", stage_id="", usage=usage))
    monkeypatch.setattr(app_module.attribution, "is_guessed", lambda sid: guessed and sid == "new-sid")
    monkeypatch.setattr(app_module, "_note_guessed_session", _passthrough)
    monkeypatch.setattr(app_module.tokens_store, "record_turn", lambda *a, **k: seen.append(k))

    async def broadcast(_event: Any) -> None:
        return None

    monkeypatch.setattr(app_module, "broadcast", broadcast)
    monkeypatch.setattr(app_module, "_record_pane_activity", lambda *a, **k: None)
    monkeypatch.setattr(app_module.dev_time_store, "agent_event", lambda *a, **k: False)
    monkeypatch.setattr(app_module, "_held_back", lambda _e: False)
    await app_module._on_log_activity(ActivityEvent(
        vendor="claude", event_type="turn_complete", cwd=WS, session_id="new-sid", file_path="/p/new-sid.jsonl",
        dedup_key="turn:1", timestamp=TS, detail=""))
    assert [sorted(k) for k in seen] == ([["guessed_pane_ids", "guessed_session"]] if guessed else [[]])
    if guessed:
        assert seen[0]["guessed_session"] == "new-sid" and "other" in seen[0]["guessed_pane_ids"]


async def _passthrough(_vendor: str, _sid: str, attributed: Any) -> Any:
    return attributed


def _binding_for(pane: str) -> Any:
    from agent_team_backend.log_readers.attribution import SessionBinding

    return SessionBinding(pane_id=pane, resume_id="new-sid", workspace_path=WS)


async def test_it_goes_to_the_pane_that_claims_it_while_the_guess_still_stands(
    books: SimpleNamespace,
) -> None:
    """The /clear notice was lost and the right pane, put away, is opened again:
    the session is still on the guessed pane here, and goes to the one claiming it."""
    for n in (1, 2):
        await app_module._on_log_token_usage(_usage(n))
    assert books.attribution.pane_for_session("new-sid")[0] == "other"
    await app_module._publish_bound_session(_binding(released_pane="other"), "claude", "new-sid", WS)
    assert _views(books) == _on("pw", "acc-a", "s-a", "s-a:A", "g-a", 2)


async def test_it_still_goes_when_the_guessed_pane_was_closed_first(
    books: SimpleNamespace, client: TestClient,  # noqa: F811
) -> None:
    for n in (1, 2):
        await app_module._on_log_token_usage(_usage(n))
    books.attribution.unregister_pane("other")
    await app_module._on_log_token_usage(_usage(3))  # on no pane now
    _claim(client)
    views = _views(books)
    assert views["panes"] == {"s-a:A": {"input": 200, "output": 20, "calls": 2}}
    assert "acc-b" not in views["accounts"] and "acc-b" not in views["global_accounts"]
    assert views["accounts"]["acc-a"]["calls"] == 2 and "g-b" not in views["groups"]
    assert views["ledger"][:2] == [("s-a:A", "acc-a")] * 2


@pytest.mark.parametrize(("guessed_stage", "claiming_stage"), [("s-b", None), (None, "s-a")])
async def test_a_stage_on_one_side_only_is_taken_or_given_alone(
    books: SimpleNamespace, client: TestClient, guessed_stage: str | None, claiming_stage: str | None,  # noqa: F811
) -> None:
    """A pipeline pane has a stage, a manual one has none."""
    books.attribution._panes["other"].stage_id = guessed_stage
    books.attribution._panes["pw"].stage_id = claiming_stage
    for n in (1, 2):
        await app_module._on_log_token_usage(_usage(n))
    _claim(client)
    views = _views(books)
    want = {claiming_stage: {"input": 200, "output": 20, "calls": 2}} if claiming_stage else {}
    assert views["stages"] == want and views["run_stages"] == want


async def test_the_turns_go_with_the_calls(books: SimpleNamespace, client: TestClient) -> None:  # noqa: F811
    await app_module._on_log_token_usage(_usage(1))
    app_module.tokens_store.record_turn("claude", "acc-b", "2026-12-28T12:00:00Z", guessed_session="new-sid")
    _claim(client)
    turns = {p: sum(d["turns"] for d in by_day.values())
             for p, by_day in books.store.snapshot(WS)["global"]["by_account_day"]["claude"].items()}
    assert turns == {"acc-a": 1, "acc-b": 0}
