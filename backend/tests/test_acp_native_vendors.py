"""CLIs that speak the Agent Client Protocol themselves (no adapter).

Such a CLI's ACP launch names its own install dependency (``AcpLaunch.cli_dep``)
so acp.create finds its executable the way a terminal pane does, and reports a
missing CLI for the install flow. The dependency belongs to the CLI's terminal
declaration: the ACP switch never adds it to or takes it out of the install
wizard. The turn runs the fake agent (tests/fake_acp_agent.py); no real CLI is
started and no key is used.
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import acp_switch, acp_vendors, acp_ws, onboarding_deps, pty_registry
from agent_team_backend.acp_vendors import AcpLaunch
from agent_team_backend.cli_vendors.base import Dep

FAKE_AGENT = Path(__file__).with_name("fake_acp_agent.py")


class _Window:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, message: dict[str, Any]) -> None:
        self.sent.append(message)

    def result(self, msg_id: str) -> dict[str, Any]:
        return next(m for m in self.sent if m.get("id") == msg_id)

    def events(self, kind: str) -> list[dict[str, Any]]:
        return [m["payload"] for m in self.sent if m.get("type") == kind]


async def _until(pred: Any, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not pred():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.01)


@pytest.fixture(autouse=True)
def _switch_off_after(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(pty_registry, "register", lambda pid, argv: None)
    monkeypatch.setattr(pty_registry, "unregister", lambda pid: None)
    monkeypatch.setattr(acp_ws, "_SERVICE", None)
    monkeypatch.setattr(acp_ws, "_OWNERS", {})
    yield
    acp_switch.apply(False)


async def test_a_native_cli_is_started_from_its_own_resolved_executable(tmp_path: Path) -> None:
    # The "CLI" is this Python; argv[0] is replaced by what its dep resolves to.
    cli = Dep("fake-native", "Fake native ACP CLI", "", "agent_cli", [sys.executable, "--version"])
    acp_vendors.ACP_LAUNCHES["fake-native"] = AcpLaunch(
        argv=("fake-native-cli", str(FAKE_AGENT), "reply"), cli_dep=cli,
    )
    window = _Window()
    try:
        await acp_ws.acp_create(window, "m1", "acp.create", {"agent_key": "fake-native", "pane_id": "pane-n", "cwd": str(tmp_path)})
        reply = window.result("m1")
        assert reply["ok"] is True, reply
        sid = reply["payload"]["session"]["session_id"]
        await acp_ws.acp_prompt(window, "m2", "acp.prompt", {"session_id": sid, "text": "hi"})
        await _until(lambda: window.events("acp.turn_end"))
    finally:
        await acp_ws.shutdown()
        acp_vendors.ACP_LAUNCHES.pop("fake-native", None)


async def test_a_missing_native_cli_is_reported_with_its_own_dep_for_the_install_flow(tmp_path: Path) -> None:
    cli = Dep("fake-native", "Fake native ACP CLI", "", "agent_cli", ["navide-no-such-native-acp-cli", "--version"])
    acp_vendors.ACP_LAUNCHES["fake-native"] = AcpLaunch(argv=("navide-no-such-native-acp-cli", "acp"), cli_dep=cli)
    window = _Window()
    try:
        await acp_ws.acp_create(window, "m1", "acp.create", {"agent_key": "fake-native", "pane_id": "pane-n", "cwd": str(tmp_path)})
    finally:
        acp_vendors.ACP_LAUNCHES.pop("fake-native", None)
    reply = window.result("m1")
    assert reply["ok"] is False and reply["error"]["code"] == "ACP_ADAPTER_MISSING"
    assert reply["error"]["details"] == {"dep_id": "fake-native", "label": "Fake native ACP CLI"}
    assert acp_ws._SERVICE is None  # nothing was started


def test_the_switch_never_lists_or_unlists_a_native_clis_own_dep() -> None:
    deps_before = list(onboarding_deps.DEPS)
    by_id_before = dict(onboarding_deps.DEPS_BY_ID)
    for on in (True, False, True, False):
        acp_switch.apply(on)
        assert [d for d in onboarding_deps.DEPS if d not in deps_before] == (
            [launch.adapter for launch in acp_vendors.VERIFIED_LAUNCHES.values() if launch.adapter] if on else []
        )
        for launch in acp_vendors.VERIFIED_LAUNCHES.values():
            if launch.cli_dep is not None:
                assert launch.cli_dep in onboarding_deps.DEPS
    assert onboarding_deps.DEPS == deps_before
    assert onboarding_deps.DEPS_BY_ID == by_id_before


# ── per CLI ─────────────────────────────────────────────────────────────────


def _terminal_spec(agent_key: str) -> Any:
    from agent_team_backend.cli_vendors.registry import vendor

    return vendor(agent_key)


@pytest.mark.parametrize(("agent_key", "argv"), [
    ("opencode", ("opencode", "acp")),
    ("copilot", ("copilot", "--acp")),
])
def test_a_native_cli_has_an_acp_launch_only_while_the_switch_is_on(agent_key: str, argv: tuple[str, ...]) -> None:
    terminal_before = _terminal_spec(agent_key)
    acp_switch.apply(False)
    assert acp_vendors.acp_launch(agent_key) is None
    acp_switch.apply(True)
    launch = acp_vendors.acp_launch(agent_key)
    assert launch is not None and launch.argv == argv
    assert launch.adapter is None
    assert launch.cli_dep is terminal_before.install_dep
    assert launch.verified_version
    acp_switch.apply(False)
    assert acp_vendors.acp_launch(agent_key) is None
    # The terminal declaration is the same object, unchanged, through it all.
    assert _terminal_spec(agent_key) is terminal_before


def test_gemini_an_acp_only_cli_is_listed_for_install_only_while_the_switch_is_on() -> None:
    from agent_team_backend.cli_vendors.registry import vendor

    assert vendor("gemini") is None  # no terminal declaration: an ACP-only CLI
    acp_switch.apply(False)
    assert acp_vendors.acp_launch("gemini") is None
    assert "gemini" not in onboarding_deps.DEPS_BY_ID
    acp_switch.apply(True)
    launch = acp_vendors.acp_launch("gemini")
    assert launch is not None and launch.argv == ("gemini", "--acp")
    assert launch.adapter is acp_vendors.GEMINI_CLI and launch.cli_dep is None
    assert onboarding_deps.DEPS_BY_ID["gemini"] is acp_vendors.GEMINI_CLI
    assert acp_vendors.GEMINI_CLI.install_cmd == "npm install -g @google/gemini-cli"
    acp_switch.apply(False)
    assert acp_vendors.acp_launch("gemini") is None
    assert "gemini" not in onboarding_deps.DEPS_BY_ID
