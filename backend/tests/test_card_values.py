"""What a confirmation card says once it leaves this computer (card_values):
every field and every kind is declared, and none of them carries a key."""

from __future__ import annotations

import ast
import json
import secrets
from pathlib import Path
from typing import Any, Iterator

import pytest

import agent_team_backend
from agent_team_backend import card_values, change_gate, change_gate_text, mobile_gate_cards

DECLARED = card_values.CUT_FIELDS | card_values.CHECKED_FIELDS
KINDS = sorted(change_gate_text._VERBS["en"])


def _key() -> str:
    """A key no pattern knows, made here and written nowhere."""
    return "".join(secrets.choice("abcdefghjkmnp") + secrets.choice("23456789") for _ in range(14))


def _keys(node: ast.AST) -> Iterator[str]:
    """The field names a ``detail`` expression writes, spread dicts included."""
    if isinstance(node, ast.Dict):
        for key, value in zip(node.keys, node.values):
            if isinstance(key, ast.Constant):
                yield str(key.value)
            elif key is None:
                yield from _keys(value)
    elif isinstance(node, ast.IfExp):
        yield from _keys(node.body)
        yield from _keys(node.orelse)


def _fields_written() -> dict[str, str]:
    """Every field name the package writes into a card's ``detail``, and where."""
    out: dict[str, str] = {}
    root = Path(agent_team_backend.__file__).parent
    for path in root.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        if path.name == "sync_approval_cards.py" or not ("change_gate" in source or "_gated(" in source):
            continue  # a synced record's own fields are one field, "sync"
        for node in ast.walk(ast.parse(source)):
            found: list[str] = []
            if isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values):
                    if isinstance(key, ast.Constant) and key.value == "detail":
                        found += _keys(value)
            elif isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
                for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                    if isinstance(target, ast.Name) and target.id == "detail":
                        found += _keys(node.value)
                    elif (isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name)
                          and target.value.id == "detail" and isinstance(target.slice, ast.Constant)):
                        found.append(str(target.slice.value))
            for name in found:
                out.setdefault(name, f"{path.relative_to(root)}:{node.lineno}")
    return out


def test_every_field_a_card_is_given_is_declared() -> None:
    written = _fields_written()
    assert {"command", "env", "new_value", "from", "to"} <= set(written)  # the scan reads what it should
    missing = {name: at for name, at in written.items() if name not in DECLARED}
    missing.update({name: "change_gate_text._FIELDS" for name in change_gate_text._FIELDS["en"] if name not in DECLARED})
    assert missing == {}, "check what the field can hold, then add it to card_values.CUT_FIELDS or CHECKED_FIELDS"
    assert not card_values.CUT_FIELDS & card_values.CHECKED_FIELDS


def test_a_field_nobody_declared_is_not_sent() -> None:
    key = _key()
    request = {"kind": "plugin.setting", "items": [{"id": "x", "label": "x", "detail": {"brand_new": {"a": [key]}}}]}
    sent = card_values.for_sending(request)
    assert sent["items"][0]["detail"] == {"brand_new": "***"}
    assert request["items"][0]["detail"] == {"brand_new": {"a": [key]}}  # the window's own copy is whole


def _stays_here(kind: str) -> bool:
    return (kind.split(".", 1)[0] in change_gate.TRUST_KINDS
            or kind in change_gate.WINDOW_ONLY_KINDS | change_gate.DM_ONLY_KINDS | change_gate.BUTTON_ONLY_KINDS)


def test_every_kind_is_either_named_for_a_phone_or_stays_here() -> None:
    undecided = [k for k in KINDS if k not in mobile_gate_cards.PHONE_KINDS and not _stays_here(k)]
    assert undecided == [], "check what the kind's card shows, then add it to mobile_gate_cards.PHONE_KINDS"
    assert sorted(mobile_gate_cards.PHONE_KINDS - set(KINDS)) == []


def test_a_kind_nobody_named_never_goes_to_a_phone() -> None:
    request = {"request_id": "r", "status": "pending", "kind": "scheduler.remove", "items": [{"id": "x", "label": "x"}]}
    assert mobile_gate_cards.phone_may_decide(request) is True
    assert mobile_gate_cards.phone_may_decide({**request, "kind": "scheduler.brand_new"}) is False


@pytest.mark.parametrize("kind", KINDS)
def test_no_kind_of_card_sends_a_key_in_a_value(kind: str) -> None:
    keys = {name: _key() for name in card_values.CUT_FIELDS}
    env = _key()
    detail: dict[str, Any] = {**keys, "env_values": {"SEAT": env}, "brand_new": _key()}
    request = {"request_id": "r", "kind": kind, "items": [{"id": "x", "label": "x", "detail": detail}]}
    sent = card_values.for_sending(request)
    texts = [change_gate_text.card_text(sent, "en"), change_gate_text.summary_text(sent, "en"),
             json.dumps(mobile_gate_cards.card_words(request, "en-US"), ensure_ascii=False)]
    leaked = [name for name, value in {**keys, "env": env, "brand_new": detail["brand_new"]}.items()
              if any(value in text for text in texts)]
    assert leaked == []


def _said(command: str) -> str:
    request = {"kind": "execution.remove", "items": [{"id": "x", "label": "x", "detail": {"command": command}}]}
    return card_values.for_sending(request)["items"][0]["detail"]["command"]


@pytest.mark.parametrize("after", ["; rm -rf ~/x", " | sh", "|sh", "&& rm -rf ~/x", "&rm -rf ~/x", "$(rm x)", "`rm x`", ">x"])
def test_a_command_after_an_address_is_never_hidden(after: str) -> None:
    said = _said(f"curl https://example.com/a?b=1&c=2{after}")
    assert said == f"curl https://example.com/\u2026{after}"


@pytest.mark.parametrize("alphabet", [
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/",
], ids=["letters", "base64"])
def test_a_random_key_of_letters_or_base64_is_hidden(alphabet: str) -> None:
    shown = 0
    for _ in range(300):
        key = "".join(secrets.choice(alphabet) for _ in range(43)) + "="
        shown += key in _said(f"run-me {key}")
    assert shown == 0


@pytest.mark.parametrize("command", [
    "npx -y @modelcontextprotocol/server-filesystem /Users/me/work/web-app-2026",
    "docker run -i --rm ghcr.io/github/github-mcp-server:v0.24.1",
    "python -m myCompanyInternalToolsServer --log-level warning",
    "/Applications/Visual Studio Code.app/Contents/MacOS/Electron --inspect",
])
def test_an_ordinary_command_reads_in_full(command: str) -> None:
    assert _said(command) == command
