"""``backend.channelAdapters`` in the install disclosure (0.2.53). The same
case is pinned in src/shared/pluginDisclosureChannelAdapters.test.ts."""

from __future__ import annotations

import copy
from typing import Any

from agent_team_backend.plugins.disclosure_contract import compute_disclosure, disclosure_items

FIELDS = {"fields": [{"key": "token", "label": "Token", "secret": True}]}
MANIFEST: dict[str, Any] = {
    "schemaVersion": 2, "apiVersion": "^1.5.0", "id": "acme.chat", "name": "Acme Chat", "version": "1.0.0",
    "publisher": "acme",
    "permissions": {"network": {"hosts": ["chat.example.com", "b.example.com"], "backend": True}},
    "marketplace": {"description": "x", "license": "MIT"},
    "backend": {
        "entry": "backend/bin/server", "protocolVersion": 1, "activation": "startup",
        "methods": ["channel.start", "channel.stop", "channel.send"],
        "events": ["channel.inbound", "channel.status"],
        "channelAdapters": [
            {"id": "zed", "displayName": "Zed Chat", "hosts": ["chat.example.com", "b.example.com"], "credential": FIELDS},
            {"id": "acme", "displayName": "Acme Chat", "hosts": ["chat.example.com"], "credential": FIELDS},
        ],
    },
}


def test_each_platform_is_disclosed_high_risk_in_a_stable_order() -> None:
    d = compute_disclosure(MANIFEST)
    assert d["channelAdapters"] == [
        {"id": "acme", "displayName": "Acme Chat", "hosts": ["chat.example.com"]},
        {"id": "zed", "displayName": "Zed Chat", "hosts": ["b.example.com", "chat.example.com"]},
    ]
    assert {"key": "channelAdapters", "level": "high"} in d["risk"]["reasons"]
    assert {"key": "channelAdapters", "params": {"platforms": ["Acme Chat", "Zed Chat"],
                                                   "hosts": ["b.example.com", "chat.example.com"]}} in d["summary"]["clauses"]
    assert [i["key"] for i in disclosure_items(d) if i["kind"] == "channelAdapter"] == [
        "acme:chat.example.com", "zed:b.example.com,chat.example.com"]


def test_absent_when_not_declared() -> None:
    raw = copy.deepcopy(MANIFEST)
    del raw["backend"]["channelAdapters"]
    d = compute_disclosure(raw)
    assert "channelAdapters" not in d
    assert all(r["key"] != "channelAdapters" for r in d["risk"]["reasons"])
    assert all(c["key"] != "channelAdapters" for c in d["summary"]["clauses"])
