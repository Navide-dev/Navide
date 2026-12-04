"""0.2.53: the Registry applies the parser's ``agentInstructions`` rule
(packages/plugin-contracts/tests/manifestAgentInstructions.test.ts) and the
disclosure carries the text only when declared."""
from __future__ import annotations

from typing import Any

import pytest

from registry.disclosure_contract import compute_disclosure
from registry.manifest import ManifestError, parse_manifest
from registry.manifest_v2 import AGENT_INSTRUCTIONS_MAX_LENGTH


def _manifest(**extra: Any) -> dict[str, Any]:
    return {
        "schemaVersion": 2,
        "apiVersion": "^1.0.0",
        "id": "acme.notes",
        "name": "Notes",
        "version": "1.0.0",
        "publisher": "acme",
        "permissions": {"system": ["ui"]},
        "marketplace": {"description": "A fixture.", "license": "MIT"},
        "contributes": {"views": [{"id": "main", "kind": "custom", "location": "right", "title": "Notes",
                                   "entry": "frontend/main/index.html"}]},
        **extra,
    }


def test_it_is_optional_and_absent_from_the_disclosure_when_undeclared() -> None:
    parse_manifest(_manifest())
    assert "agentInstructions" not in compute_disclosure(_manifest())


def test_declared_text_is_accepted_and_disclosed() -> None:
    text = "Use notes_add to keep a note.\n\tOne note per call."
    parse_manifest(_manifest(agentInstructions=text))
    assert compute_disclosure(_manifest(agentInstructions=text))["agentInstructions"] == text


def test_the_length_is_counted_in_utf16_code_units_like_the_host() -> None:
    parse_manifest(_manifest(agentInstructions="x" * AGENT_INSTRUCTIONS_MAX_LENGTH))
    with pytest.raises(ManifestError):
        parse_manifest(_manifest(agentInstructions="x" * (AGENT_INSTRUCTIONS_MAX_LENGTH + 1)))
    # An astral character is two code units.
    with pytest.raises(ManifestError):
        parse_manifest(_manifest(agentInstructions="x" * (AGENT_INSTRUCTIONS_MAX_LENGTH - 1) + "\U0001f600"))


@pytest.mark.parametrize("value", ["", "  \n ", "a\u0007b", "a\rb", "a​b", "a b", "a\U000e0041b", 42])
def test_invalid_text_is_refused(value: Any) -> None:
    with pytest.raises(ManifestError):
        parse_manifest(_manifest(agentInstructions=value))


def test_an_extension_pack_may_not_declare_it() -> None:
    pack = _manifest(agentInstructions="hi", extensionPack=["acme.one"], permissions={})
    del pack["contributes"]
    with pytest.raises(ManifestError):
        parse_manifest(pack)
