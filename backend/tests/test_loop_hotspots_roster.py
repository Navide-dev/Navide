"""Roster reads that ran a full scan per call (or per pane) on the event loop.

Each index below must answer exactly what the scan it replaces answered; the
reference implementations here are those scans, kept verbatim.
"""

from __future__ import annotations

import random
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app, remote_roster
from agent_team_backend.mcp_server import server as plan_mcp


@pytest.fixture(autouse=True)
def _clean_registry() -> Any:
    agent_messaging._reset_for_test()
    yield
    agent_messaging._reset_for_test()


def _scan_former_ids(pane_id: str) -> list[str]:
    return [k for k, alias in agent_messaging._ALIASES.items() if alias.pane_id == pane_id]


def test_former_ids_matches_a_full_scan_through_random_reloads() -> None:
    rng = random.Random(252)
    ids = [f"p{i}" for i in range(12)]
    for _ in range(400):
        op = rng.random()
        pane = rng.choice(ids)
        if op < 0.45:
            agent_messaging.register(pane, pane, "/ws/a")
            agent_messaging.add_aliases(pane, rng.sample(ids, rng.randint(1, 3)), "/ws/a")
        elif op < 0.75:
            agent_messaging.unregister(pane)
        else:
            agent_messaging.register(pane, pane, "/ws/a")
        for target in ids:
            assert agent_messaging.former_ids(target) == _scan_former_ids(target)
    # The reverse index never names an alias that is gone.
    indexed = {k for keys in agent_messaging._ALIASES_BY_TARGET.values() for k in keys}
    assert indexed == set(agent_messaging._ALIASES)


def test_purge_expired_skips_the_scan_when_nothing_is_offline(monkeypatch) -> None:
    for i in range(50):
        agent_messaging.register(f"p{i}", f"n{i}", "/ws/a")

    class NoScan(dict):
        def items(self):  # pragma: no cover - failing is the assertion
            raise AssertionError("purge_expired scanned the registry")

    monkeypatch.setattr(agent_messaging, "_PANES", NoScan(agent_messaging._PANES))
    assert agent_messaging.purge_expired() == []


def test_purge_expired_still_forgets_panes_flagged_on_the_field() -> None:
    owner = object()
    for name in ("a", "b", "c"):
        agent_messaging.register(name, name, "/ws/a", owner=owner)
    agent_messaging.drop_owner(owner)
    # A direct write, as tests and older paths do, is seen too.
    agent_messaging._PANES["c"].offline_since = -agent_messaging.OFFLINE_GRACE_S
    agent_messaging._PANES["a"].offline_since = -agent_messaging.OFFLINE_GRACE_S
    assert agent_messaging.purge_expired() == ["a", "c"]  # registry order
    assert agent_messaging.get("b") is not None and agent_messaging.get("b").offline
    # A reconnect re-registers the pane: no longer a candidate once looked at.
    agent_messaging.register("b", "b", "/ws/a", owner=object())
    assert agent_messaging.purge_expired() == []
    assert agent_messaging._OFFLINE_CANDIDATES == set()


def test_workspace_label_is_unchanged() -> None:
    for path, label in (("/ws/repo", "repo"), ("/ws/repo/", "repo"), ("/", "/"), ("", "")):
        entry = agent_messaging.register("x", "n", path)
        expected = __import__("os").path.basename(entry.workspace_path.rstrip("/")) or entry.workspace_path
        assert entry.workspace_label == expected == label


def _terminals(monkeypatch, sessions: list[Any]) -> list[int]:
    scans = [0]

    class Sessions(dict):
        def values(self):
            scans[0] += 1
            return super().values()

    service = SimpleNamespace(_sessions=Sessions({i: s for i, s in enumerate(sessions)}))
    monkeypatch.setattr(app, "_TERMINALS", service, raising=False)
    return scans


def test_pane_cwds_match_the_per_pane_answer(monkeypatch) -> None:
    _terminals(monkeypatch, [
        SimpleNamespace(pane_id="a", closed=True, cwd="/closed"),
        SimpleNamespace(pane_id="a", closed=False, cwd="/wt/a"),
        SimpleNamespace(pane_id="a", closed=False, cwd="/wt/a-second"),
        SimpleNamespace(pane_id="b", closed=False, cwd=None),
    ])
    assert plan_mcp._pane_cwd("a") == "/wt/a"
    assert plan_mcp._pane_cwd("b") == ""
    assert plan_mcp._pane_cwd("missing") == ""


@pytest.mark.asyncio
async def test_network_git_scans_the_terminals_once_for_every_pane(monkeypatch) -> None:
    from agent_team_backend import git_service, ws_handlers

    scans = _terminals(monkeypatch, [
        SimpleNamespace(pane_id=f"p{i}", closed=False, cwd=f"/wt/{i}") for i in range(30)
    ])
    peeked: list[str] = []
    monkeypatch.setattr(
        git_service.pane_git_snapshots, "peek",
        lambda path: peeked.append(path) or {"worktreeRoot": path},
    )
    for i in range(30):
        agent_messaging.register(f"p{i}", f"n{i}", "/ws/a")
    snapshot = {"devices": [{"isLocal": True, "panes": [{"paneId": f"p{i}"} for i in range(30)]}]}
    await ws_handlers._add_local_pane_git(snapshot)
    assert scans[0] == 1
    assert peeked == [f"/wt/{i}" for i in range(30)]


def test_sign_public_keys_match_the_per_device_lookup(monkeypatch) -> None:
    panes = {
        f"k{i}": SimpleNamespace(device_id=f"d{i % 4}", device_sign_public_key=("" if i % 3 else f"key{i}"))
        for i in range(20)
    }
    monkeypatch.setattr(remote_roster, "_PANES", panes)
    keys = remote_roster.sign_public_keys()
    for device in ("d0", "d1", "d2", "d3", "d9"):
        assert keys.get(device, "") == remote_roster.sign_public_key_for(device)

