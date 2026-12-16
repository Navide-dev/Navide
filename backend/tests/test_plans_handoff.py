"""Plan P5: Plans duties a first-party Plans package may take over from core.

The Electron Host reports them on ``host.register`` as ``plans_handoff`` (only
while a first-party ``navide.plans`` backend that declares ``backend.provides``
is up). Until then, and whenever no Host is registered, core provisions
``_spec.md``/``_template.html`` and records plan snapshots exactly as before.
The history handoff also waits for a read-only check of the existing history;
a failed check keeps core snapshotting.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio

from agent_team_backend import app, plan_history_migration, plugin_host_events
from navide_plugin_sdk import plan_versions


class FakeWebSocket:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)


@pytest.fixture(autouse=True)
def fresh_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app, "_host_reported_disabled", None)
    monkeypatch.delenv(app.DISABLED_BUILTIN_PLUGINS_ENV, raising=False)
    plan_history_migration._reset_for_tests()  # noqa: SLF001


@pytest_asyncio.fixture
async def host_session(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(app, "_HOST_SESSION_TOKEN", "host-secret")
    session = app.Session(FakeWebSocket())  # type: ignore[arg-type]
    app._SESSIONS.add(session)  # noqa: SLF001
    yield session
    app._SESSIONS.discard(session)  # noqa: SLF001


async def _register(session: app.Session, features: dict[str, Any]) -> dict[str, Any]:
    await app.handle_message(session, {
        "id": "host", "type": "host.register", "payload": {"token": "host-secret", "features": features},
    })
    return session.websocket.sent[-1]  # type: ignore[attr-defined]


async def test_host_register_carries_the_handoff(host_session) -> None:
    reply = await _register(host_session, {"plans_backend_v2": True, "plans_handoff": ["plans.history", "plans.provisioning"]})
    assert reply["payload"] == {"registered": True}
    assert app.plans_handoff_claimed("plans.history") is True
    assert app.plans_handoff_claimed("plans.provisioning") is True

    # Re-registering without the key (the Plans backend went down) hands both back.
    await _register(host_session, {"plans_backend_v2": False})
    assert app.plans_handoff_claimed("plans.history") is False
    assert app.plans_handoff_claimed("plans.provisioning") is False


@pytest.mark.parametrize("value", [["plans.other"], "plans.history", [1], ["plans.history"] * 3])
async def test_host_register_refuses_unknown_duties(host_session, value) -> None:
    reply = await _register(host_session, {"plans_backend_v2": True, "plans_handoff": value})
    assert reply["error"]["code"] == "UNAUTHORIZED"
    assert app.plans_handoff_claimed("plans.history") is False


async def test_host_register_carries_the_plans_agent_methods(host_session) -> None:
    assert app.plans_agent_method_offered("plans.delete") is None  # registered, but said nothing yet
    await _register(host_session, {"plans_backend_v2": True, "plans_agent_methods": ["plans.read", "plans.rename"]})
    assert app.plans_agent_method_offered("plans.rename") is True
    assert app.plans_agent_method_offered("plans.delete") is False

    # Re-registering without the key (the Plans backend went down): nothing is known, nothing refused.
    await _register(host_session, {"plans_backend_v2": False})
    assert app.plans_agent_method_offered("plans.delete") is None


@pytest.mark.parametrize("value", ["plans.read", [1], ["other.read"], ["plans.Read"], ["plans.read"] * 129])
async def test_host_register_refuses_malformed_plans_agent_methods(host_session, value) -> None:
    reply = await _register(host_session, {"plans_backend_v2": True, "plans_agent_methods": value})
    assert reply["error"]["code"] == "UNAUTHORIZED"
    assert app.plans_agent_method_offered("plans.read") is None


async def test_no_host_means_core_keeps_every_duty() -> None:
    assert app.plans_handoff_claimed("plans.history") is False
    assert app.plans_handoff_claimed("plans.provisioning") is False


def _register_workspace(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[str]:
    provisioned: list[str] = []
    monkeypatch.setattr(app, "ensure_plan_assets", provisioned.append)
    monkeypatch.setattr(app.attribution, "register_workspace", lambda _ws: None)
    monkeypatch.setattr(app.attribution, "known_workspaces", lambda: {str(tmp_path)})
    monkeypatch.setattr(app, "_git_watcher", None)
    return provisioned


def test_core_provisions_until_the_plugin_takes_it_over(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    provisioned = _register_workspace(monkeypatch, tmp_path)
    app._register_workspace_and_backfill(str(tmp_path))  # noqa: SLF001
    assert provisioned == [str(tmp_path)]

    monkeypatch.setattr(app, "plans_handoff_claimed", lambda duty: duty == "plans.provisioning")
    app._register_workspace_and_backfill(str(tmp_path))  # noqa: SLF001
    assert provisioned == [str(tmp_path)]


def _plan_with_history(root: Path) -> Path:
    plans = root / ".agent-team" / "plans"
    plans.mkdir(parents=True)
    plan = plans / "demo_abc123.html"
    plan.write_text('<script type="application/json" id="plan-meta">{"stage": "draft"}</script>', encoding="utf-8")
    plan_versions.record_version(plan, plan.read_bytes(), stage="draft", author={"kind": "external"}, reason="external")
    # An older stage snapshot without an index line, as earlier Navide wrote them.
    (plan_versions.history_dir_for(plan) / "20250101T000000_draft.html").write_bytes(plan.read_bytes())
    return plan


@pytest.mark.parametrize(("claimed", "snapshotted"), [(False, True), (True, False)])
async def test_snapshots_move_only_after_a_claim_and_a_passed_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, claimed: bool, snapshotted: bool,
) -> None:
    _plan_with_history(tmp_path)
    snapshots: list[str] = []

    async def broadcast(_event: dict[str, Any]) -> None:
        return None

    monkeypatch.setattr(app.plan_history, "snapshot_plans", snapshots.append)
    monkeypatch.setattr(app, "broadcast", broadcast)
    monkeypatch.setattr(app, "plans_handoff_claimed", lambda duty: claimed and duty == "plans.history")
    await app._broadcast_plans_changed(str(tmp_path))  # noqa: SLF001
    assert snapshots == ([str(tmp_path)] if snapshotted else [])


async def test_a_failed_check_keeps_core_snapshotting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    snapshots: list[str] = []

    async def broadcast(_event: dict[str, Any]) -> None:
        return None

    def broken(_workspace: str) -> dict[str, Any]:
        raise OSError("disk went away")

    monkeypatch.setattr(app.plan_history, "snapshot_plans", snapshots.append)
    monkeypatch.setattr(app, "broadcast", broadcast)
    monkeypatch.setattr(app, "plans_handoff_claimed", lambda duty: duty == "plans.history")
    monkeypatch.setattr(plan_history_migration, "check_history", broken)
    with caplog.at_level(logging.INFO, logger="agent_team_backend.plan_history_migration"):
        await app._broadcast_plans_changed(str(tmp_path))  # noqa: SLF001
    assert snapshots == [str(tmp_path)]
    assert "plan history migration failed" in caplog.text


def test_the_check_reads_history_and_changes_nothing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture,
) -> None:
    plan = _plan_with_history(tmp_path)
    history = plan_versions.history_dir_for(plan)
    before = {path.name: path.read_bytes() for path in history.iterdir()}

    with caplog.at_level(logging.INFO, logger="agent_team_backend.plan_history_migration"):
        assert plan_history_migration.ensure_migrated(str(tmp_path)) is True
    summary = plan_history_migration.check_history(str(tmp_path))
    assert summary == {"dirs": 1, "versions": 2, "indexed": 1, "legacy": 1, "unreadable": 0}
    assert "plan history migration passed" in caplog.text
    # Nothing was rewritten, added or removed; running it again is the same.
    assert {path.name: path.read_bytes() for path in history.iterdir()} == before
    assert plan_history_migration.check_history(str(tmp_path)) == summary


def test_a_symlinked_history_fails_the_check(tmp_path: Path) -> None:
    plans = tmp_path / ".agent-team" / "plans"
    plans.mkdir(parents=True)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (plans / ".history").symlink_to(elsewhere)
    assert plan_history_migration.check_history(str(tmp_path))["unreadable"] == 1
    assert plan_history_migration.ensure_migrated(str(tmp_path)) is False


def test_workspace_opened_is_sent_once_per_workspace(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[tuple[str, str, dict[str, Any]]] = []
    monkeypatch.setattr(plugin_host_events, "_loop", object())
    monkeypatch.setattr(plugin_host_events, "_emit", lambda event, ws, payload: sent.append((event, ws, payload)))
    plugin_host_events._opened.clear()  # noqa: SLF001
    plugin_host_events.on_workspace_opened("/work/a")
    plugin_host_events.on_workspace_opened("/work/a")
    plugin_host_events.on_workspace_opened("/work/b")
    plugin_host_events.on_workspace_opened("")
    assert sent == [("workspace.opened", "/work/a", {}), ("workspace.opened", "/work/b", {})]
    plugin_host_events._opened.clear()  # noqa: SLF001


def test_the_open_survey_runs_once_per_workspace_in_the_background(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[str] = []
    monkeypatch.setattr(plan_history_migration, "_start", started.append)
    plan_history_migration.survey_on_open("/work/a")
    plan_history_migration.survey_on_open("/work/a")
    plan_history_migration.survey_on_open("/work/b")
    plan_history_migration.survey_on_open("")
    assert started == ["/work/a", "/work/b"]


def test_registering_a_workspace_starts_the_survey(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _register_workspace(monkeypatch, tmp_path)
    surveyed: list[str] = []
    monkeypatch.setattr(plan_history_migration, "survey_on_open", surveyed.append)
    app._register_workspace_and_backfill(str(tmp_path))  # noqa: SLF001
    assert surveyed == [str(tmp_path)]


def test_the_survey_logs_statistics_and_changes_nothing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture,
) -> None:
    plan = _plan_with_history(tmp_path)
    history = plan_versions.history_dir_for(plan)
    before = {path.name: path.read_bytes() for path in history.iterdir()}
    with caplog.at_level(logging.INFO, logger="agent_team_backend.plan_history_migration"):
        plan_history_migration._survey(str(tmp_path))  # noqa: SLF001
    assert "plan history survey for" in caplog.text
    assert "dirs=1 versions=2 indexed=1 legacy=1 unreadable=0" in caplog.text
    assert {path.name: path.read_bytes() for path in history.iterdir()} == before
    # A survey never decides the handoff.
    assert str(tmp_path) not in plan_history_migration._results  # noqa: SLF001


def test_the_survey_skips_a_workspace_without_history(
    tmp_path: Path, caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO, logger="agent_team_backend.plan_history_migration"):
        plan_history_migration._survey(str(tmp_path))  # noqa: SLF001
    assert caplog.text == ""
    assert not (tmp_path / ".agent-team").exists()


def test_a_failed_survey_only_logs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    def broken(_workspace: str) -> dict[str, Any]:
        raise OSError("disk went away")

    monkeypatch.setattr(plan_history_migration, "check_history", broken)
    with caplog.at_level(logging.INFO, logger="agent_team_backend.plan_history_migration"):
        plan_history_migration._survey(str(tmp_path))  # noqa: SLF001
    assert "plan history survey failed" in caplog.text


# Hostile workspaces (P5 review): nothing in a history is followed or blocked on.

def _run_bounded(fn, *args):  # noqa: ANN001, ANN202 — test helper
    """Run ``fn`` on a thread; fail instead of hanging when it blocks."""
    import threading

    result: dict[str, Any] = {}

    def target() -> None:
        result["value"] = fn(*args)

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(timeout=5)
    assert not thread.is_alive(), f"{fn.__name__} blocked"
    return result["value"]


def test_a_symlinked_agent_team_is_unreadable(tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    _plan_with_history(elsewhere)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / ".agent-team").symlink_to(elsewhere / ".agent-team")
    summary = plan_history_migration.check_history(str(workspace))
    assert summary["unreadable"] == 1
    assert summary["versions"] == 0
    assert plan_history_migration.ensure_migrated(str(workspace)) is False


def test_a_symlinked_index_is_neither_read_nor_followed(tmp_path: Path) -> None:
    plan = _plan_with_history(tmp_path)
    history = plan_versions.history_dir_for(plan)
    outside = tmp_path / "outside.jsonl"
    outside.write_bytes((history / plan_versions.INDEX_NAME).read_bytes())
    (history / plan_versions.INDEX_NAME).unlink()
    (history / plan_versions.INDEX_NAME).symlink_to(outside)
    warnings: list[str] = []
    assert plan_versions.read_index(history, warnings.append) == {}
    assert any("symbolic link" in line for line in warnings)
    summary = plan_history_migration.check_history(str(tmp_path))
    assert summary["unreadable"] == 1
    assert summary["indexed"] == 0


def test_a_symlinked_version_file_is_unreadable(tmp_path: Path) -> None:
    plan = _plan_with_history(tmp_path)
    history = plan_versions.history_dir_for(plan)
    outside = tmp_path / "secret.html"
    outside.write_text("not a plan", encoding="utf-8")
    (history / "20250102T000000_draft.html").symlink_to(outside)
    summary = plan_history_migration.check_history(str(tmp_path))
    assert summary["versions"] == 3
    assert summary["unreadable"] == 1


@pytest.mark.skipif(not hasattr(__import__("os"), "mkfifo"), reason="no FIFOs on this platform")
def test_a_fifo_index_never_blocks(tmp_path: Path) -> None:
    import os

    plan = _plan_with_history(tmp_path)
    history = plan_versions.history_dir_for(plan)
    (history / plan_versions.INDEX_NAME).unlink()
    os.mkfifo(history / plan_versions.INDEX_NAME)
    assert _run_bounded(plan_versions.read_index, history) == {}
    summary = _run_bounded(plan_history_migration.check_history, str(tmp_path))
    assert summary["unreadable"] == 1
    assert _run_bounded(plan_history_migration.ensure_migrated, str(tmp_path)) is False


@pytest.mark.skipif(not hasattr(__import__("os"), "mkfifo"), reason="no FIFOs on this platform")
def test_a_fifo_version_file_never_blocks(tmp_path: Path) -> None:
    import os

    plan = _plan_with_history(tmp_path)
    os.mkfifo(plan_versions.history_dir_for(plan) / "20250102T000000_draft.html")
    summary = _run_bounded(plan_history_migration.check_history, str(tmp_path))
    assert summary["unreadable"] == 1


def test_an_oversized_index_is_not_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan = _plan_with_history(tmp_path)
    history = plan_versions.history_dir_for(plan)
    monkeypatch.setattr(plan_versions, "INDEX_MAX_BYTES", 8)
    warnings: list[str] = []
    assert plan_versions.read_index(history, warnings.append) == {}
    assert any("larger than" in line for line in warnings)


def test_a_symlinked_index_is_never_written_through(tmp_path: Path) -> None:
    from agent_team_backend import plan_history

    plan = _plan_with_history(tmp_path)
    history = plan_versions.history_dir_for(plan)
    target = tmp_path / "outside.txt"
    target.write_bytes(b"keep me\n")
    (history / plan_versions.INDEX_NAME).unlink()
    (history / plan_versions.INDEX_NAME).symlink_to(target)
    warnings: list[str] = []

    # A new plan state: the core snapshot still records its version file...
    plan.write_text('<script type="application/json" id="plan-meta">{"stage": "approved"}</script>', encoding="utf-8")
    created = plan_history.snapshot_plans(str(tmp_path))
    assert len(created) == 1
    assert (tmp_path / created[0]).is_file()
    # ...and neither it nor an announcement writes through the link.
    plan_versions.announce_write(plan, b"next", author={"kind": "user"}, reason="save", warn=warnings.append)
    assert target.read_bytes() == b"keep me\n"
    assert (history / plan_versions.INDEX_NAME).is_symlink()
    assert any("symbolic link" in line for line in warnings)
