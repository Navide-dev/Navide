"""0.2.52: the Plans package's manifest declares the ten plan_* agent tools
(the first-party core tool names navide.plans may declare) and is the source
of their schemas, while the core keeps serving them through its forwarding
shell (plan_tools.py) and lists them once. tests/fixtures/navide-plans is the
App's copy of the package manifest."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agent_team_backend.plugins import agent_tools_contract as contract

MANIFEST = json.loads(
    (Path(__file__).parents[2] / "tests" / "fixtures" / "navide-plans" / "manifest.json").read_text(encoding="utf-8")
)
DECLARED = {tool["name"]: tool for tool in MANIFEST["backend"]["agentTools"]}


async def _shell_tools() -> dict[str, Any]:
    from mcp.server.fastmcp import FastMCP

    from agent_team_backend.plugins.builtin.navide_plans import plan_tools

    probe = FastMCP(name="plans-shell-probe")
    plan_tools.install(probe)
    return {t.name: t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in await probe.list_tools()}


def test_the_declaration_passes_the_agent_tools_contract() -> None:
    assert contract.validate_agent_tools(MANIFEST) == []


def test_the_package_declares_exactly_its_first_party_core_names() -> None:
    assert sorted(DECLARED) == sorted(contract.FIRST_PARTY_CORE_TOOL_NAMES["navide.plans"])


@pytest.mark.asyncio
async def test_the_core_shell_serves_exactly_the_declared_tools_once() -> None:
    from agent_team_backend.mcp_server import server as core

    shell = await _shell_tools()
    assert sorted(shell) == sorted(DECLARED)
    live = [tool.name for tool in await core.server.list_tools()]
    # The core server never lists them itself; plan_tools.install adds them once.
    # Whether an earlier test in this process already activated navide.plans
    # (and so installed them) depends on test order: either way, at most once.
    assert {name: live.count(name) for name in DECLARED if live.count(name) > 1} == {}


@pytest.mark.asyncio
async def test_the_core_shell_schemas_equal_the_declaration() -> None:
    shell = await _shell_tools()
    for name, tool in DECLARED.items():
        assert shell[name]["inputSchema"] == tool["inputSchema"], name
        # The one-line declared description is the first line of the shell's.
        assert shell[name]["description"].strip().splitlines()[0] == tool["description"], name
