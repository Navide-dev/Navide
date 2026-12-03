"""Shipped Log and Skills are core features (builtin_features), not plugins.

What the plugin host gave them is kept: the tools land on the core server in
the same order after the Plans tools, the skills wiring starts with the
backend, and a failure in one never blocks the other, startup or a spawn.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from agent_team_backend import builtin_features
from agent_team_backend.plugins import wiring
from agent_team_backend.plugins.builtin.navide_plans import plan_tools
from agent_team_backend.shipped_log import ship_log_tools
from agent_team_backend.skills import skills_tools, skills_wiring


class _Probe:
    """Records tool names in registration order, like FastMCP's registry."""

    def __init__(self) -> None:
        self.names: list[str] = []

    def tool(self, *args: Any, **kwargs: Any) -> Any:
        def register(fn: Any) -> Any:
            self.names.append(kwargs.get("name") or fn.__name__)
            return fn

        return register


@pytest.fixture
def started() -> Iterator[None]:
    builtin_features.activate()
    yield
    builtin_features.deactivate()


def test_neither_is_a_builtin_plugin_dir_any_more() -> None:
    dirs = wiring.discover_backend_plugin_dirs(wiring.builtin_plugins_root())
    assert [path.name for path in dirs] == ["navide_plans"]


def test_activate_starts_and_deactivate_stops_the_skills_wiring(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(skills_wiring, "_active", False)
    builtin_features.activate()
    assert skills_wiring.active()
    builtin_features.deactivate()
    assert not skills_wiring.active()


def test_tools_install_in_the_plugin_hosts_order(started: None) -> None:
    before = _Probe()
    plan_tools.install(before)
    ship_log_tools.install(before)
    skills_tools.install(before)

    after = _Probe()
    plan_tools.install(after)
    assert builtin_features.install_mcp_tools(after) == ["shipped-log", "skills"]

    assert after.names == before.names
    assert any(name.startswith("ship_log_") for name in after.names)
    assert any(name.startswith("skills_") for name in after.names)


def test_a_failing_installer_is_isolated(started: None, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(server: Any) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(ship_log_tools, "install", broken)
    probe = _Probe()
    assert builtin_features.install_mcp_tools(probe) == ["skills"]
    assert all(name.startswith("skills_") for name in probe.names)


def test_a_failed_skills_start_leaves_no_wiring_and_no_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(running: bool) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(skills_wiring, "set_active", broken)
    builtin_features.activate()  # logged, never raised
    called: list[Any] = []
    monkeypatch.setattr(skills_wiring, "wire_command", lambda *args: called.append(args) or "wired")
    assert builtin_features.apply_spawn_wiring("claude", "claude", 4567) == "claude"
    assert called == []
    probe = _Probe()
    assert builtin_features.install_mcp_tools(probe) == ["shipped-log"]
    builtin_features.deactivate()


def test_spawn_wiring_calls_the_skills_wiring_with_the_full_shape(
    started: None, monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[Any, ...]] = []
    monkeypatch.setattr(skills_wiring, "wire_command", lambda *args: seen.append(args) or "wired")
    env: dict[str, str] = {}
    assert builtin_features.apply_spawn_wiring("claude", "claude", 4567, "pane-1", env, "/ws") == "wired"
    assert seen == [("claude", "claude", 4567, "pane-1", env, "/ws")]


def test_a_failing_spawn_wiring_leaves_the_command(started: None, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*args: Any) -> Any:
        raise RuntimeError("boom")

    monkeypatch.setattr(skills_wiring, "wire_command", broken)
    assert builtin_features.apply_spawn_wiring("claude", ["claude"], None) == ["claude"]


def test_the_reserved_prefixes_still_cover_ship_and_skills() -> None:
    from agent_team_backend.plugins.agent_tools_contract import RESERVED_TOOL_PREFIXES

    assert "ship_" in RESERVED_TOOL_PREFIXES
    assert "skills_" in RESERVED_TOOL_PREFIXES
