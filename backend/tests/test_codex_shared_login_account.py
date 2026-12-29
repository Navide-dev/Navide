"""With one Codex login for every pane, a pane runs on that login whatever
account it was opened with: the window and the usage records are told that one.

The whole ``terminal.create`` with the real accounts file and pane folders in a
temporary home. Made-up logins; no CLI runs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import account_home_migration as migration
from agent_team_backend import app, ws_handlers
from agent_team_backend.cli_vendors.codex import CodexHomeManager
from agent_team_backend.db import Database
from agent_team_backend.pane_account_history import PaneAccountHistory
from agent_team_backend.projects import ProjectStore
from agent_team_backend.tokens_store import TokensStore
from tests.test_account_homes import (  # noqa: F401 — layout is a fixture
    _Attribution,
    _codex_accounts,
    _Terminals,
    _Ws,
    layout,
)


@pytest.fixture
def codex(layout, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:  # noqa: F811
    vault, store, home = layout
    a, b = _codex_accounts(vault, store, home)
    homes = CodexHomeManager(
        real_home=vault.real_account_home("codex"), panes_root=tmp_path / "panes",
        managed_skills_root=tmp_path / "skills")
    monkeypatch.setattr(app, "codex_home_manager", homes)
    monkeypatch.setattr(app, "attribution", _Attribution())
    monkeypatch.setattr(app, "pane_account_history", PaneAccountHistory(db=Database(tmp_path / "history.db")))
    monkeypatch.setattr(app, "_register_workspace_and_backfill", lambda _ws: None)
    monkeypatch.setattr(app, "_probe_agent_cli_for_spawn", lambda agent_key, _command=None: {
        "agent_key": agent_key, "binary_path": f"/test/bin/{agent_key}", "version": "1.0.0", "duration_ms": 1})
    return vault, store, a, b


async def _open(named: str, **metadata: Any) -> tuple[str, str, list[dict[str, Any]]]:
    """(the login its CLI reads, the account on record, what the window is told)."""
    session = app.Session(_Ws())  # type: ignore[arg-type]
    session.terminals = _Terminals()  # type: ignore[assignment]
    await app.handle_message(session, {
        "id": "p", "type": "terminal.create",
        "payload": {
            "pane_id": "p", "agent_key": "codex", "cwd": "/ws", "command": "codex", "pressed_by_user": True,
            "metadata": {"workspace_path": "/ws", "session_home_id": "h", "profile_id": named, **metadata},
        },
    })
    pane = session.terminals.created[-1]
    auth = json.loads((Path(pane["env"]["CODEX_HOME"]) / "auth.json").read_text(encoding="utf-8"))
    told = [m["payload"] for m in session.websocket.sent if m.get("type") == "pane.account_resolved"]
    return auth["tokens"]["account_id"], pane["metadata"]["profile_id"], told


@pytest.mark.parametrize("reopened", [False, True])
async def test_a_pane_opened_with_another_account_is_filed_under_the_login_it_runs_on(
    codex: Any, reopened: bool,
) -> None:
    _vault, _store, a, b = codex

    login, recorded, told = await _open(b, **({"reopened_from": b, "reopen_reason": "restore"} if reopened else {}))

    assert login == "a"
    assert recorded == a
    assert [(t["profile_id"], t["requested_profile_id"], t["fixed"]) for t in told] == [(a, b, False)]


async def test_a_pane_opened_with_the_account_in_use_is_left_as_it_was(codex: Any) -> None:
    _vault, _store, a, _b = codex

    assert await _open(a) == ("a", a, [])


async def test_with_a_folder_per_account_the_pane_keeps_the_account_it_was_opened_with(codex: Any) -> None:
    vault, store, _a, b = codex
    migration.migrate(vault, store, "codex")

    login, recorded, _told = await _open(b)

    assert (login, recorded) == ("b", b)


async def _record(kind: str, workspace: str, named: str) -> str:
    """What the window sends right after the pane opened; the account on its record."""
    payload: dict[str, Any] = {
        "workspace_path": workspace, "pane_id": "p", "agent": "codex", "session_home_id": "h", "profile_id": named}
    if kind == "pipeline.slot_spawn":
        payload |= {"stage_index": 0, "slot_label": "main"}
        app.project_store.start_pipeline(workspace, task_description="t", total_stages=1, stage_blueprint=[
            {"stage_id": "s", "title": "S", "slots": [{"label": "main", "agentLabel": "codex"}]}])
    handler = (ws_handlers.manual_pane_spawn if kind == "manual_pane.spawn" else ws_handlers.pipeline_slot_spawn)
    await handler(app.Session(_Ws()), "r", kind, payload)  # type: ignore[arg-type]
    return next(p.profile_id for p in app.project_store.load_or_create(workspace).panes if p.pane_id == "p")


@pytest.mark.parametrize("in_use", ["a login", "a key"])
@pytest.mark.parametrize("kind", ["manual_pane.spawn", "pipeline.slot_spawn"])
async def test_recording_the_pane_afterwards_leaves_it_on_the_account_it_runs_on(
    codex: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, kind: str, in_use: str,
) -> None:
    _vault, store, a, b = codex
    if in_use == "a key":
        a = store.create_api_key(agent_key="codex", name="K", last4="0000", monthly_reminder_usd=None)["id"]
        store.set_default("codex", a)
    used = TokensStore(db=Database(tmp_path / "used.db"))
    monkeypatch.setattr(app, "project_store", ProjectStore())
    workspace = tmp_path / "ws"
    workspace.mkdir()

    await _open(b)
    recorded = await _record(kind, str(workspace), b)

    history = app.pane_account_history
    assert recorded == a
    assert [pin for pin, _since, _until in history.intervals("p")] == [a]
    used.record(None, source="cli", vendor="codex", agent_key="codex", input_tokens=5,
                profile_id=history.profile_at("p", None))
    assert [(agent, account) for agent, account, _day, _used in used.account_day_rows()] == [("codex", a)]


async def test_a_pane_that_has_not_started_is_recorded_on_the_account_it_was_given(
    codex: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    _vault, _store, _a, b = codex
    monkeypatch.setattr(app, "project_store", ProjectStore())
    workspace = tmp_path / "ws"
    workspace.mkdir()

    assert await _record("manual_pane.spawn", str(workspace), b) == b


async def test_a_record_put_back_on_codex_after_a_failed_switch_takes_no_other_clis_account(
    codex: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """App.vue switchedPaneGone: neither CLI started, so nothing was opened."""
    _vault, store, a, _b = codex
    other = store.create(agent_key="claude", name="C")["id"]
    monkeypatch.setattr(app, "project_store", ProjectStore())
    workspace = tmp_path / "ws"
    workspace.mkdir()
    app.project_store.record_manual_pane_spawn(str(workspace), pane_id="p", agent="claude", profile_id=other)
    app.pane_account_history.pin("p", other)

    await ws_handlers.manual_pane_spawn(app.Session(_Ws()), "r", "manual_pane.spawn", {  # type: ignore[arg-type]
        "workspace_path": str(workspace), "pane_id": "p", "previous_pane_id": "p", "agent": "codex",
        "session_home_id": "h", "profile_id": a})

    record = next(p for p in app.project_store.load_or_create(str(workspace)).panes if p.pane_id == "p")
    assert (record.agent, record.profile_id) == ("codex", a)
