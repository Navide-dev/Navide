"""Both Registry copies of the agent-tools contract reserve what the App reserves.

The App refuses a plugin tool under a reserved prefix or with a core tool name
(docs/plugin-contracts/agent-tools-fixtures/reserved-names-v1.json). If a
Registry copy lags, a package the App refuses still passes review here.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from registry import agent_tools_contract
from registry.plugin_contract import agent_tools_contract as vendored_agent_tools_contract

ROOT = Path(__file__).parents[3]
RESERVED = json.loads(
    (ROOT / "docs" / "plugin-contracts" / "agent-tools-fixtures" / "reserved-names-v1.json").read_text(encoding="utf-8")
)
COPIES = [agent_tools_contract, vendored_agent_tools_contract]


@pytest.mark.parametrize("contract", COPIES, ids=["registry", "plugin_contract"])
def test_reserved_prefixes_and_core_names_match_the_shared_fixture(contract) -> None:
    assert list(contract.RESERVED_TOOL_PREFIXES) == RESERVED["reservedPrefixes"]
    assert list(contract.CORE_TOOL_NAMES) == RESERVED["coreToolNames"]
    assert {k: list(v) for k, v in contract.FIRST_PARTY_CORE_TOOL_NAMES.items()} == RESERVED["firstPartyCoreToolNames"]


@pytest.mark.parametrize("contract", COPIES, ids=["registry", "plugin_contract"])
def test_a_commander_tool_name_is_refused(contract) -> None:
    tool = {
        "name": "commander_list",
        "method": "commander.list",
        "risk": "read",
        "title": "List",
        "description": "Lists things.",
        "inputSchema": {"type": "object"},
    }
    manifest = {"id": "dev.example.commander", "backend": {"methods": ["commander.list"], "agentTools": [tool]}}
    errors = contract.validate_agent_tools(manifest)
    assert {e["code"] for e in errors} == {"AGENT_TOOL_PREFIX_RESERVED"}
