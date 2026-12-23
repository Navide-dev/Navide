"""The readiness check after an automatic account switch (pane_readiness).

What these pin: only an automatic, committed switch is checked, after the
delay; the moved panes are asked of their windows by their current id with
the stuck-state filter; the rows land on the switch's incident; and
quota_failover names a restarted pane by the replacement id settle reported.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app, pane_readiness
from agent_team_backend.mcp_server import pane_rebuild_tool


@pytest.fixture(autouse=True)
def _clean_registry() -> Any:
    agent_messaging._reset_for_test()
    agent_messaging.register("p1-new", "one", "/ws/alpha", agent_key="claude")
    agent_messaging.register("p2", "two", "/ws/beta", agent_key="claude")
    yield
    agent_messaging._reset_for_test()


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    recorded: list[Any] = []

    async def record_readiness(tx_id: str, rows: list[dict[str, Any]]) -> None:
        recorded.append((tx_id, rows))

    fake = SimpleNamespace(
        readiness_targets=lambda tx_id: ["p1-new", "p2", "gone"],
        record_readiness=record_readiness,
        recorded=recorded,
    )
    monkeypatch.setattr(app, "quota_failover", fake, raising=False)
    return fake


@pytest.fixture
def window(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    async def fake(workspace_path: str, **kwargs: Any) -> tuple[list[dict[str, Any]], None]:
        calls.append({"workspace_path": workspace_path, **kwargs})
        rows = [{"pane_id": "p1-new", "ok": True, "rebuilt": True, "status": "exited"}] if workspace_path == "/ws/alpha" else []
        return rows, None

    monkeypatch.setattr(pane_rebuild_tool, "rebuild_in_window", fake)
    return calls


@pytest.mark.asyncio
async def test_a_check_rebuilds_stuck_panes_per_window_and_records_them(
    service: SimpleNamespace, window: list[dict[str, Any]],
) -> None:
    rows = await pane_readiness.check("tx1")

    assert [(c["workspace_path"], c["args"]["paneIds"]) for c in window] == [
        ("/ws/alpha", ["p1-new"]), ("/ws/beta", ["p2"])]
    assert window[0]["args"]["filter"]["status"] == ["error", "exited", "account_mismatch"]
    assert "force" not in window[0]["args"]
    assert rows == [{"pane_id": "p1-new", "ok": True, "rebuilt": True, "status": "exited"}]
    assert service.recorded == [("tx1", rows)]


@pytest.mark.asyncio
async def test_only_an_automatic_committed_switch_is_checked_after_the_delay(
    monkeypatch: pytest.MonkeyPatch, service: SimpleNamespace, window: list[dict[str, Any]],
) -> None:
    slept: list[float] = []

    async def sleep(s: float) -> None:
        slept.append(s)

    monkeypatch.setattr(pane_readiness, "_sleep", sleep)

    await pane_readiness.on_commit({"transactionId": "m", "automatic": False, "state": "committed"})
    await pane_readiness.on_commit({"transactionId": "p", "automatic": True, "state": "partial"})
    assert window == [] and slept == []

    await pane_readiness.on_commit({"transactionId": "a", "automatic": True, "state": "committed"})
    assert slept == [pane_readiness.READINESS_DELAY_S]
    assert 30 <= pane_readiness.READINESS_DELAY_S <= 60
    assert service.recorded[0][0] == "a"


@pytest.mark.asyncio
async def test_quota_failover_names_moved_panes_by_their_current_id_and_keeps_the_rows() -> None:
    from agent_team_backend.quota_failover import Incident, QuotaFailoverService

    svc = QuotaFailoverService.__new__(QuotaFailoverService)
    svc._now = lambda: 100.0
    incident = Incident(agent_key="claude", auth_scope="claude", outgoing_slot_id="a", epoch=1, now=1.0,
                        trusted=True, attribution="", resets_at=None, window_kind=None, auto_allowed=True)
    tx = SimpleNamespace(
        incident_id=incident.id,
        panes={"p1": {"paneId": "p1", "newPaneId": "p1-new"}, "p3": {"paneId": "p3"}},
        hot_switched_panes=[{"paneId": "p2"}, {"paneId": "p3"}],
    )
    svc.transactions = {"tx1": tx}
    svc.incidents = {incident.id: incident}
    broadcasts: list[int] = []

    async def broadcast() -> None:
        broadcasts.append(1)

    svc._broadcast_changed = broadcast

    assert svc.readiness_targets("tx1") == ["p1-new", "p3", "p2"]
    assert svc.readiness_targets("nope") == []
    await svc.record_readiness("tx1", [{"pane_id": "p1-new", "rebuilt": True}])
    assert incident.to_dict()["readiness"] == [
        {"pane_id": "p1-new", "rebuilt": True, "checkedAt": incident.to_dict()["readiness"][0]["checkedAt"]}]
    assert broadcasts == [1]
