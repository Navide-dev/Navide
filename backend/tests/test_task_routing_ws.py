"""task_routing.resolve: a main window asks which pick a step's pane opens on."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from agent_team_backend import app, cli_routing, task_routing_ws, ws_handlers


class _Session:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, msg: dict[str, Any]) -> None:
        self.sent.append(msg)


def _call(payload: dict[str, Any]) -> dict[str, Any]:
    session = _Session()
    asyncio.run(task_routing_ws.task_routing_resolve(session, "m1", "task_routing.resolve", payload))
    return session.sent[0]


def test_registered() -> None:
    assert ws_handlers._REGISTRY["task_routing.resolve"] is task_routing_ws.task_routing_resolve


def test_answers_the_resolution_for_the_workspace(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []

    async def fake(category: str, workspace: str, command: Any) -> dict[str, Any]:
        seen.append((category, workspace, command))
        return {"ok": False, "error_code": "no-usable-pick", "skipped": []}

    monkeypatch.setattr(app, "is_main_window", lambda _s: True)
    monkeypatch.setattr(cli_routing, "resolve_for_workspace", fake)
    msg = _call({"workspace_path": "/ws", "category": "Images", "model": "m"})
    assert msg["ok"] is True
    assert msg["payload"]["error_code"] == "no-usable-pick"
    assert seen == [("Images", "/ws", {"agent": None, "model": "m", "effort": None, "account": None})]


def test_refused_outside_a_main_window(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app, "is_main_window", lambda _s: False)
    assert _call({"workspace_path": "/ws", "category": "Images"})["ok"] is False


def test_bad_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app, "is_main_window", lambda _s: True)
    assert _call({"workspace_path": "/ws", "category": 3})["error"]["code"] == "BAD_REQUEST"


# ── task_routing.get / task_routing.save ─────────────────────────────────

from agent_team_backend.db import WorkspaceDatabases  # noqa: E402
from agent_team_backend.ui_settings import UiSettingsStore  # noqa: E402

TABLE = {"categories": [
    {"name": " Images ", "hint": "Pictures", "picks": [{"cli": "mcode", "model": "vision-1", "account": ""}]},
    {"name": "Code", "picks": [{"cli": "claude"}, {"cli": "codex", "effort": "high"}]},
]}


@pytest.fixture
def stores(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    ui = UiSettingsStore(path=tmp_path / "data" / "ui_settings.json")
    dbs = WorkspaceDatabases()
    monkeypatch.setattr(app, "ui_settings_store", ui)
    monkeypatch.setattr(app, "workspace_databases", dbs)
    monkeypatch.setattr(app, "is_main_window", lambda _s: True)
    ws = tmp_path / "ws"
    ws.mkdir()
    yield str(ws)
    dbs.close_all()


def _send(handler: Any, msg_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    session = _Session()
    asyncio.run(handler(session, "m2", msg_type, payload))
    return session.sent[0]


def _get(payload: dict[str, Any]) -> dict[str, Any]:
    return _send(task_routing_ws.task_routing_get, "task_routing.get", payload)


def _save(payload: dict[str, Any]) -> dict[str, Any]:
    return _send(task_routing_ws.task_routing_save, "task_routing.save", payload)


def test_get_and_save_are_registered() -> None:
    assert ws_handlers._REGISTRY["task_routing.get"] is task_routing_ws.task_routing_get
    assert ws_handlers._REGISTRY["task_routing.save"] is task_routing_ws.task_routing_save


def test_empty_tables_read_without_creating_project_data(stores: str, tmp_path: Any) -> None:
    msg = _get({"workspace_path": stores})
    assert msg["ok"] is True
    assert msg["payload"] == {"global": {"categories": []}, "project": {"categories": []}, "categories": []}
    assert not (tmp_path / "ws" / ".agent-team").exists()


def test_global_round_trip_is_normalized_and_stored_in_ui_settings(stores: str) -> None:
    msg = _save({"layer": "global", "table": TABLE})
    assert msg["ok"] is True
    want = cli_routing.normalize_table(TABLE)
    assert msg["payload"]["global"] == want
    assert msg["payload"]["global"]["categories"][0] == {"name": "Images", "hint": "Pictures", "picks": [{"cli": "mcode", "model": "vision-1"}]}
    assert app.ui_settings_store.get()[cli_routing.GLOBAL_SETTING_KEY] == want
    assert _get({})["payload"]["global"] == want


def test_project_round_trip_overrides_global_by_name(stores: str) -> None:
    _save({"layer": "global", "table": TABLE})
    project = {"categories": [{"name": "code", "picks": [{"cli": "gemini"}]}, {"name": "Docs", "picks": [{"cli": "claude"}]}]}
    msg = _save({"layer": "project", "workspace_path": stores, "table": project})
    assert msg["ok"] is True
    assert cli_routing.read_project(stores) == cli_routing.normalize_table(project)
    rows = _get({"workspace_path": stores})["payload"]["categories"]
    assert [(r["name"], r["layer"]) for r in rows] == [("Images", "global"), ("code", "project"), ("Docs", "project")]
    # "Use the all-projects setting": dropping the project row brings the global one back.
    _save({"layer": "project", "workspace_path": stores, "table": {"categories": project["categories"][1:]}})
    rows = _get({"workspace_path": stores})["payload"]["categories"]
    assert [(r["name"], r["layer"]) for r in rows] == [("Images", "global"), ("Code", "global"), ("Docs", "project")]


@pytest.mark.parametrize("table,reason", [
    ({"categories": [{"name": "A", "picks": []}]}, "invalid-picks"),
    ({"categories": [{"name": "A", "picks": [{"cli": "a"}, {"cli": "b"}, {"cli": "c"}, {"cli": "d"}]}]}, "invalid-picks"),
    ({"categories": [{"name": "A", "picks": [{"cli": "a"}]}, {"name": "a", "picks": [{"cli": "b"}]}]}, "duplicate-name"),
    ({"categories": [{"name": "", "picks": [{"cli": "a"}]}]}, "invalid-name"),
    ({"categories": [{"name": "A", "picks": [{"model": "m"}]}]}, "invalid-pick"),
    ("nope", "invalid-table"),
])
def test_invalid_table_is_refused_and_not_stored(stores: str, table: Any, reason: str) -> None:
    msg = _save({"layer": "global", "table": table})
    assert msg["ok"] is False
    assert msg["error"]["code"] == "BAD_REQUEST"
    assert msg["error"]["details"]["reason"] == reason
    assert cli_routing.GLOBAL_SETTING_KEY not in app.ui_settings_store.get()


@pytest.mark.parametrize("payload", [
    {"layer": "both", "table": TABLE},
    {"layer": "project", "table": TABLE},
    {"layer": "project", "workspace_path": 3, "table": TABLE},
])
def test_save_bad_request(stores: str, payload: dict[str, Any]) -> None:
    assert _save(payload)["error"]["code"] == "BAD_REQUEST"


def test_get_and_save_refused_outside_a_main_window(stores: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app, "is_main_window", lambda _s: False)
    assert _get({"workspace_path": stores})["error"]["code"] == "FORBIDDEN"
    assert _save({"layer": "global", "table": TABLE})["error"]["code"] == "FORBIDDEN"
    assert cli_routing.GLOBAL_SETTING_KEY not in app.ui_settings_store.get()
