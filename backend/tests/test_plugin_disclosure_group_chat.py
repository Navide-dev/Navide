"""The `groupChat` namespace (a plugin creating and moderating its own group
chats) is a high-risk disclosure, worded on the chat card in every language."""

from __future__ import annotations

import pytest

from agent_team_backend import change_gate_text as cgt
from agent_team_backend.plugins import disclosure_contract


def _manifest() -> dict:
    return {
        "schemaVersion": 2, "apiVersion": "^2.0.0", "id": "acme.rehearsal", "name": "Rehearsal",
        "version": "1.0.0", "publisher": "acme",
        "marketplace": {"description": "Example package", "license": "MIT"},
        "permissions": {"system": ["ui", "groupChat"]},
        "contributes": {"views": [{"id": "main", "kind": "custom", "location": "window",
                                   "title": "Rehearsal", "entry": "index.html"}]},
    }


def test_group_chat_is_a_high_risk_clause() -> None:
    disclosure = disclosure_contract.compute_disclosure(_manifest())
    assert {"key": "groupChat", "params": {}} in disclosure["summary"]["clauses"]
    assert {"key": "system.groupChat", "level": "high"} in disclosure["risk"]["reasons"]
    assert disclosure["risk"]["level"] == "high"


def test_the_card_words_group_chat_in_the_install_text() -> None:
    assert cgt._CAPS["zh-TW"]["groupChat"] == (
        "可以建立群組對話並擔任主持人：讀取這些群組裡的完整對話、替成員排發言順序、"
        "把說明和提醒送給群組裡的 AI。只能操作它自己建立的群組。"
    )
    assert cgt._CAPS["en"]["groupChat"] == (
        "Can create group chats and moderate them: read everything said in those chats, set who speaks "
        "next, and send notes and reminders to the AIs in them. Only chats it created."
    )


@pytest.mark.parametrize("code", sorted(cgt.LOCALES))
def test_every_card_language_names_group_chat(code: str) -> None:
    lines = cgt.capability_lines({"capabilities": [{"key": "groupChat", "params": {}}]}, code)
    assert lines == ["· " + cgt._CAPS[code]["groupChat"]]
    if code != "en":
        assert cgt._CAPS[code]["groupChat"] != cgt._CAPS["en"]["groupChat"]
