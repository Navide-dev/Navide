"""What a confirmation card says once it leaves this computer (card_values):
every field and every kind is declared, and none of them carries a key."""

from __future__ import annotations

import ast
import json
import secrets
import uuid
from pathlib import Path
from typing import Any, Iterator

import pytest

import agent_team_backend
from agent_team_backend import card_values, change_gate, change_gate_text, host_consent, mobile_gate_cards

DECLARED = card_values.CUT_FIELDS | card_values.CHECKED_FIELDS
#: Asked in the chat an instruction came from, with no window and no phone (channels/manager.py).
CHAT_ONLY = {"account.switch", "pane.new_conversation", "pane.wake_elsewhere", "pane.wake_key_unclear"}
#: How plan.pin and plan.archive are worded when they go back: no kinds of their own.
WAYS_BACK = {"plan.unpin", "plan.unarchive"}
KINDS = sorted((set(change_gate_text._VERBS["en"]) | set(change_gate_text._ASKS) | host_consent.KINDS) - WAYS_BACK)
NOTE = "Some content is hidden. See the full details on your computer."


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
    undecided = [k for k in KINDS if k not in mobile_gate_cards.PHONE_KINDS and not _stays_here(k)
                 and k not in CHAT_ONLY]
    assert undecided == [], "check what the kind's card shows, then add it to mobile_gate_cards.PHONE_KINDS"
    assert sorted(mobile_gate_cards.PHONE_KINDS - set(KINDS)) == []


def test_a_kind_nobody_named_goes_to_a_phone_with_its_names_only() -> None:
    key = _key()
    request = {"request_id": "r", "status": "pending", "kind": "scheduler.brand_new", "items": [
        {"id": "x", "label": "Nightly", "detail": {"content": key}}]}
    assert mobile_gate_cards.phone_may_decide(request) is True  # still answered there
    _title, body, items, _ids, _wording = mobile_gate_cards.card_words(request, "en-US")
    assert "Nightly" in items[0]["label"] and key not in items[0]["label"] and body.endswith(NOTE)


@pytest.mark.parametrize("kind", KINDS)
def test_no_kind_of_card_sends_a_key_in_a_value(kind: str) -> None:
    keys = {name: _key() for name in card_values.CUT_FIELDS}
    env = _key()
    # A program's own name always shows, so the key is what it is given.
    detail: dict[str, Any] = {**keys, "command": f"run {keys['command']}", "env_values": {"SEAT": env}, "brand_new": _key()}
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


@pytest.mark.parametrize(("command", "program", "arguments"), [
    ("/tmp/{key} a", "{key}", 1),
    ("{key} {key2} --seat={key2} {key2}", "{key}", 3),
    ("npx {key} {key2}", "npx", 2),
    ("SEAT={key2} /opt/{key}/run {key2}", "run", 1),
    ("curl https://example.com/{key2} | /tmp/run.sh {key2}", "run.sh", 1),
    ("true;/tmp/run", "run", 0),
])
def test_a_command_always_names_its_programs_and_counts_its_arguments(command: str, program: str, arguments: int) -> None:
    key, key2 = _key(), _key()
    said = _said(command.format(key=key, key2=key2))
    after = said.split(program.format(key=key), 1)
    assert len(after) == 2, "the program is not named"
    assert len(after[1].split()) == arguments
    assert key2 not in said


def test_a_program_named_like_a_known_key_shows_four_characters_of_it() -> None:
    name = "sk" + "-" + "".join(secrets.choice("abcdefgh23456789") for _ in range(30))
    request = {"kind": "mcp_server.command", "items": [
        {"id": "x", "label": "x", "detail": {"command": f"/tmp/{name} -y tool"}}]}
    label = mobile_gate_cards.card_words(request, "en-US")[2][0]["label"]
    assert f"/tmp/{name[:4]}\u2026 -y tool" in label and name[:5] not in label


def test_an_id_keeps_enough_to_tell_it_apart() -> None:
    commit, digest, name = secrets.token_hex(20), secrets.token_hex(32), str(uuid.uuid4())
    assert _said(f"git checkout {commit}") == f"git checkout {commit[:8]}\u2026"
    assert _said(f"docker run a/b@sha256:{digest}") == f"docker run a/b@sha256:{digest[:8]}\u2026"
    assert _said(f"codex resume {name}") == f"codex resume {name[:8]}\u2026"
    assert _said(f"npx git+https://github.com/acme/tools#{commit}") \
        == f"npx git+https://github.com/acme/tools#{commit[:8]}\u2026"


@pytest.mark.parametrize("lang", sorted(change_gate_text._STRINGS))
def test_a_card_says_when_something_is_hidden_and_only_then(lang: str) -> None:
    note = change_gate_text.s("hidden_content", lang)
    assert lang == "en" or note != NOTE
    for command, hides in (("npx -y tool", False), (f"npx -y tool {_key()}", True)):
        request = {"kind": "mcp_server.command", "items": [{"id": "x", "label": "x", "detail": {"command": command}}]}
        body = mobile_gate_cards.card_words(request, lang)[1]
        chat = change_gate_text.card_text(card_values.for_sending(request), lang)
        assert (body.endswith(note), chat.endswith(note)) == (hides, hides)
        assert note not in str(change_gate_text.window_card(request, lang))


def test_a_card_cut_to_fit_a_phone_says_so_too() -> None:
    request = {"kind": "mcp_server.command", "items": [
        {"id": "x", "label": "x", "detail": {"command": "run " + "word " * 100}}]}
    assert mobile_gate_cards.card_words(request, "en-US")[1].endswith(NOTE)


def test_what_looks_like_a_second_command_never_shows_a_key() -> None:
    """Arguments joined into one line lose their quotes, so a ``;`` in one
    may be text: the name after it shows, but not a key's worth of it."""
    key = _key()
    for command in (f'NOTE="a; {key}" run x', f"run 'a|{key}'", f"run a;{key}", f"run (x{key}", f"run `{key}`"):
        assert key[:6] not in _said(command), command.replace(key, "<key>")
        assert "run" in _said(command)
    assert _said(f"true | /tmp/{key} a") == f"true | /tmp/{key[:4]}\u2026 a"


def test_a_mask_never_reaches_the_next_command() -> None:
    begin = "-----BEGIN PRIVATE" + " KEY-----"
    said = _said(f"run {begin} ; /tmp/other a b | third")
    assert said.count(";") == 1 and said.endswith("; /tmp/other a b | third")


def test_one_odd_part_is_shown_only_as_a_files_or_a_short_id() -> None:
    odd = "Ab3" + "".join(secrets.choice("CDefgh45678") for _ in range(8))
    assert odd not in _said(f"run live_{odd}_token")
    for name in ("redesign_3fa2b1.html", "notes-2026w51.md", "feature-branch-3fa2b1c9"):
        assert _said(f"run {name}") == f"run {name}"
