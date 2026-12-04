"""``backend.channelAdapters`` (API 1.5.0 / Navide 0.2.53+), as the Registry
checks it: the same rules as packages/plugin-contracts/src/channelAdapters.ts."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from registry.manifest import ManifestError, parse_manifest

BASE: dict[str, Any] = {
    "schemaVersion": 2,
    "apiVersion": "^1.5.0",
    "id": "acme.chat",
    "name": "Acme Chat",
    "version": "1.0.0",
    "publisher": "acme",
    "permissions": {"network": {"hosts": ["chat.example.com"], "backend": True}},
    "marketplace": {"description": "A chat platform fixture.", "license": "MIT"},
    "backend": {
        "entry": "backend/bin/server",
        "protocolVersion": 1,
        "activation": "startup",
        "methods": ["channel.start", "channel.stop", "channel.send"],
        "events": ["channel.inbound", "channel.status"],
        "channelAdapters": [{
            "id": "acme",
            "displayName": "Acme Chat",
            "hosts": ["chat.example.com"],
            "credential": {"fields": [{"key": "token", "label": "Bot token", "secret": True}]},
        }],
    },
}


def _manifest(**adapter: Any) -> dict[str, Any]:
    raw = copy.deepcopy(BASE)
    raw["backend"]["channelAdapters"][0].update(adapter)
    return raw


def test_a_valid_declaration_is_kept() -> None:
    parsed = parse_manifest(_manifest(textLimit=2000))
    adapters = parsed.backend.channelAdapters
    assert adapters is not None and adapters[0].id == "acme" and adapters[0].textLimit == 2000


def test_it_needs_the_network_port_and_the_channel_methods_and_events() -> None:
    raw = _manifest()
    raw["permissions"]["network"].pop("backend")
    with pytest.raises(ManifestError, match="network"):
        parse_manifest(raw)
    raw = _manifest()
    raw["backend"]["methods"] = ["channel.start", "channel.stop"]
    with pytest.raises(ManifestError, match="channel.send"):
        parse_manifest(raw)
    raw = _manifest()
    raw["backend"]["events"] = ["channel.inbound"]
    with pytest.raises(ManifestError, match="channel.status"):
        parse_manifest(raw)
    with pytest.raises(ManifestError, match="channel.edit"):
        parse_manifest(_manifest(capabilities={"edit": True}))


@pytest.mark.parametrize(
    "adapter",
    [
        {"hosts": ["other.example.com"]},  # not in permissions.network.hosts
        {"hosts": ["*.example.com"]},  # a wildcard
        {"id": "Acme"},
        {"displayName": "Acme <b>"},
        {"textLimit": 10},
        {"textLimit": True},
        {"extra": 1},
        {"credential": {"fields": []}},
        {"credential": {"fields": [{"key": "account", "label": "Account"}]}},
        {"credential": {"fields": [{"key": "a", "label": "A"}, {"key": "a", "label": "B"}]}},
    ],
)
def test_malformed_adapters_are_refused(adapter: dict[str, Any]) -> None:
    with pytest.raises(ManifestError):
        parse_manifest(_manifest(**adapter))
