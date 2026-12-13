"""The gated Navide Marketplace developer actions (marketplace_forms.py):
sign-in, the publishing key and publisher members.

Each runs at once on the user's instruction, waits for their yes without
one, and never reaches the Host when they say no. The key's fingerprint
never leaves the Host: not in the answer, the card, the summary or the audit.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from agent_team_backend import change_gate, change_gate_text
from agent_team_backend.mcp_server import marketplace_forms as forms
from agent_team_backend.plugins import agent_tools_contract as contract
from tests.gate_hooks_support import gate_hooks, receipt  # noqa: F401 — gate_hooks is a fixture
from tests.test_mcp_marketplace_forms import caller, host, windows  # noqa: F401 — fixtures

# Built at run time, so no scanner mistakes it for a real fingerprint.
FINGERPRINT = "SHA256:" + "k3y" * 12
MEMBERS = {"your_role": "owner", "items": [{"member_id": "cloud-ann", "role": "publisher", "added_at": None}]}


def _answers(kind: str) -> dict[str, Any]:
    return {
        "developer-sign-in": {"ok": True, "result": {"kind": kind, "started": True}},
        "developer-key-register": {"ok": True, "result": {"kind": kind, "registered": True, "key_exists": False,
                                                          "fingerprint": FINGERPRINT}},
        "developer-member-add": {"ok": True, "result": {"kind": kind, "members": MEMBERS}},
        "developer-member-remove": {"ok": True, "result": {"kind": kind, "members": MEMBERS}},
        "publish-yank": {"ok": True, "result": {"kind": kind, "yanked": True}},
    }[kind]


CASES = [
    ("developer-sign-in", lambda **kw: forms.marketplace_developer_sign_in(None, "publish", "acme", **kw)),
    ("developer-key-register", lambda **kw: forms.marketplace_developer_key_register(None, **kw)),
    ("developer-member-add", lambda **kw: forms.marketplace_developer_member_add("cloud-ann", None, **kw)),
    ("developer-member-remove", lambda **kw: forms.marketplace_developer_member_remove("cloud-ann", None, **kw)),
    ("publish-yank", lambda **kw: forms.marketplace_publish_yank_fill(None, "nerdtechnic", "devmap", "0.2.0",
                                                                      "broken build", **kw)),
]


def _queries(host) -> list[dict[str, Any]]:
    """The developer queries that change something: the status read a member card
    makes for its namespace is left out."""
    return [e["payload"]["query"] for e in host.events if e["type"] == contract.MARKETPLACE_DEVELOPER_REQUEST_EVENT
            and e["payload"]["query"]["kind"] != "developer-status"]


@pytest.mark.parametrize(("kind", "call"), [c for c in CASES if c[0] != "developer-member-remove"])
async def test_the_users_instruction_runs_it_at_once(host, windows, caller, gate_hooks, kind, call) -> None:
    host.answer = _answers(kind)
    out = await call(user_instruction=receipt("p-7"))
    assert out["ok"] is True and out["status"] == "executed", out
    assert [q["kind"] for q in _queries(host)] == [kind]
    assert gate_hooks["announced"] == []


async def test_removing_a_member_asks_even_on_the_users_instruction(host, windows, caller, gate_hooks) -> None:
    # A removed member cannot be put back as they were: the user sees the card first.
    kind, call = next(c for c in CASES if c[0] == "developer-member-remove")
    host.answer = _answers(kind)
    out = await call(user_instruction=receipt("p-7"))
    assert out["status"] == "pending_confirmation", out
    assert _queries(host) == []
    assert (await change_gate.decide(out["request_id"], True))["ok"] is True
    assert [q["kind"] for q in _queries(host)] == [kind]


@pytest.mark.parametrize(("kind", "call"), CASES)
async def test_without_an_instruction_it_waits_for_the_users_yes(host, windows, caller, gate_hooks, kind, call) -> None:
    host.answer = _answers(kind)
    out = await call()
    assert out["status"] == "pending_confirmation", out
    assert _queries(host) == []
    decided = await change_gate.decide(out["request_id"], True)
    assert decided["ok"] is True, decided
    assert [q["kind"] for q in _queries(host)] == [kind]


@pytest.mark.parametrize(("kind", "call"), CASES)
async def test_a_no_never_reaches_the_host(host, windows, caller, gate_hooks, kind, call) -> None:
    host.answer = _answers(kind)
    out = await call()
    await change_gate.decide(out["request_id"], False)
    assert _queries(host) == []


async def test_sign_in_only_starts_and_names_its_scope(host, windows, caller, gate_hooks) -> None:
    host.answer = _answers("developer-sign-in")
    out = await forms.marketplace_developer_sign_in(None, "publish", "acme", user_instruction=receipt("p-7"))
    assert out == {"ok": True, "started": True, "status": "executed"}
    assert _queries(host) == [{"kind": "developer-sign-in", "scope": "publish", "namespace": "acme"}]
    assert (await forms.marketplace_developer_sign_in(None, "admin"))["error_code"] == "BAD_REQUEST"
    assert (await forms.marketplace_developer_sign_in(None, "publish"))["error_code"] == "BAD_REQUEST"
    await forms.marketplace_developer_sign_in(None, "publish", "acme")
    [card] = gate_hooks["announced"]
    assert change_gate_text.card_text(card, "zh-TW").split("\n") == [
        "publisher 想開始登入 Navide 市集，要執行嗎？", "這不是你下的指令，是 publisher 自己提出的。", "\u2022 發布外掛的權限，命名空間 acme",
        "會用這台電腦上的 Navide Cloud 帳號完成登入。"]
    assert "\u2022 Rights to publish plugins, namespace acme" in change_gate_text.card_text(card, "en-US")


async def test_the_key_is_never_shown_anywhere(host, windows, caller, gate_hooks) -> None:
    host.answer = _answers("developer-key-register")
    out = await forms.marketplace_developer_key_register(None, user_instruction=receipt("p-7"))
    await change_gate.flush_all_summaries()
    assert out == {"ok": True, "status": "executed", "message": "Created; marketplace_developer_status now shows key_registered."}
    pending = await forms.marketplace_developer_key_register(None, replace=True)
    [card] = gate_hooks["announced"]
    shown = json.dumps([out, gate_hooks["summary"], card, change_gate.audit().recent(),
                        change_gate_text.card_text(card, "zh-TW"), change_gate_text.card_text(card, "en-US")],
                       ensure_ascii=False, default=str)
    assert FINGERPRINT not in shown and "k3y" not in shown
    assert pending["status"] == "pending_confirmation"


async def test_an_existing_key_is_kept_unless_replaced(host, windows, caller, gate_hooks) -> None:
    host.answer = {"ok": True, "result": {"kind": "developer-key-register", "registered": False, "key_exists": True}}
    out = await forms.marketplace_developer_key_register(None, user_instruction=receipt("p-7"))
    assert out["ok"] is False and "replace=true" in out["error"]
    assert _queries(host) == [{"kind": "developer-key-register", "replace": False}]


def test_the_key_card_says_what_the_key_can_do() -> None:
    def card(key: str, lang: str) -> str:
        return change_gate_text.card_text({"kind": "developer_key.register", "requester": {"pane_name": "lead"},
                                           "items": [{"id": "developer/key", "label": "", "label_key": key}]}, lang)

    assert card("developer_key_new", "zh-TW").split("\n") == [
        "lead 想建立並登錄發布外掛用的金鑰，要執行嗎？", "• 新的金鑰", "這把金鑰能以你的名義發布外掛。"]
    assert "• 取代目前的金鑰，舊金鑰會失效" in card("developer_key_replace", "zh-TW")
    assert card("developer_key_new", "en-US").split("\n") == [
        "lead wants to create and register a key for publishing plugins. Go ahead?", "• A new key",
        "This key can publish plugins in your name."]


async def test_member_cards_name_the_navide_cloud_account(host, windows, caller, gate_hooks) -> None:
    await forms.marketplace_developer_member_add("cloud-‮ann", None)
    await forms.marketplace_developer_member_remove("cloud-bob", None)
    add, remove = gate_hooks["announced"]
    assert change_gate_text.card_text(add, "zh-TW").split("\n") == [
        "publisher 想新增發行者成員，要執行嗎？", "這不是你下的指令，是 publisher 自己提出的。", "• Navide Cloud 帳號 cloud- ann",  # clean() turns the bidi control into a space
        "對方可以用這個發行者身分發布外掛。"]
    assert change_gate_text.card_text(remove, "en-US").split("\n") == [
        "publisher wants to remove a publisher member. Go ahead?", "You didn't ask for this \u2014 publisher did.", "• Navide Cloud account cloud-bob",
        "Once removed, their right to publish ends at once.", "These can't be undone once deleted."]
    assert (await forms.marketplace_developer_member_add("a/b", None))["error_code"] == "BAD_REQUEST"


def test_removing_a_member_counts_as_a_deletion() -> None:
    assert change_gate.is_delete_kind("developer_member.remove")
    assert not change_gate.is_delete_kind("developer_member.add")
    for kind in ("developer.sign_in", "developer_key.register", "developer_member.add", "developer_member.remove"):
        assert not change_gate.is_trust_kind(kind), kind


async def test_a_registry_refusal_reads_as_words(host, windows, caller, gate_hooks) -> None:
    host.answer = {"ok": False, "error": "the Navide Marketplace did not let this account add members",
                   "error_code": "REGISTRY_UNAVAILABLE"}
    out = await forms.marketplace_developer_member_add("cloud-ann", None, user_instruction=receipt("p-7"))
    assert out["ok"] is False and out["error"] == "the Navide Marketplace did not let this account add members"


async def test_the_registrys_own_reason_is_cleaned(host, windows, caller, gate_hooks) -> None:
    host.answer = {"ok": False, "error": "the Navide Marketplace refused this request: bad\u202e\nid",
                   "error_code": "REGISTRY_UNAVAILABLE"}
    out = await forms.marketplace_developer_member_add("cloud-ann", None, user_instruction=receipt("p-7"))
    assert out["ok"] is False and "\u202e" not in out["error"] and "\n" not in out["error"]
    assert out["error"].startswith("the Navide Marketplace refused this request: bad")


async def test_a_yank_card_names_the_version_and_what_it_does(host, windows, caller, gate_hooks) -> None:
    host.answer = _answers("publish-yank")
    out = await forms.marketplace_publish_yank_fill(None, "nerdtechnic", "devmap", "0.2.0", "broken build",
                                                    user_instruction=receipt("p-7"))
    assert out == {"ok": True, "yanked": True, "status": "executed"}
    assert _queries(host) == [{"kind": "publish-yank", "namespace": "nerdtechnic", "name": "devmap", "version": "0.2.0"}]
    await forms.marketplace_publish_yank_fill(None, "nerdtechnic", "devmap", "0.3.0")
    [card] = gate_hooks["announced"]
    assert change_gate_text.card_text(card, "zh-TW").split("\n") == [
        "publisher 想下架外掛版本，要執行嗎？", "這不是你下的指令，是 publisher 自己提出的。", "\u2022 nerdtechnic.devmap 0.3.0", "下架後，新的安裝都拿不到這個版本。"]
    assert change_gate_text.card_text(card, "en-US").split("\n")[0] == (
        "publisher wants to yank a plugin version. Go ahead?")
    assert (await forms.marketplace_publish_yank_fill(None, "nerdtechnic", "devmap", "latest"))["error_code"] == (
        "BAD_REQUEST")


DISCLOSURE = {"summary": {"clauses": [{"key": "shell", "params": {"mode": "full"}}]}, "risk": {"level": "highest"}}


def _publish_host(digest: str = "sha256:d1", checked: dict[str, Any] | None = None):
    def answer(query: dict[str, Any]) -> dict[str, Any]:
        if query["kind"] == "publish-direct":
            return {"ok": True, "result": {"kind": "publish-direct", "loopback": False}}
        if query["kind"] == "publish-inspect":
            return {"ok": True, "result": {"kind": "publish-inspect", "id": "nerdtechnic.devmap", "version": "0.3.0",
                                           "digest": digest, "target": "universal", "disclosure": DISCLOSURE}}
        return checked or {"ok": True, "result": {"kind": "publish-checked", "published": True,
                                                  "id": "nerdtechnic.devmap", "version": "0.3.0"}}
    return answer


async def test_a_publish_card_names_the_plugin_version_and_permissions(host, windows, caller, gate_hooks) -> None:
    host.answer = _publish_host()
    out = await forms.marketplace_publish_fill(None, "/tmp/devmap-0.3.0-universal.vsix")
    assert out["status"] == "pending_confirmation"
    [card] = gate_hooks["announced"]
    assert change_gate_text.card_text(card, "zh-TW").split("\n") == [
        "publisher 想發布外掛版本，要執行嗎？", "這不是你下的指令，是 publisher 自己提出的。", "\u2022 nerdtechnic.devmap 0.3.0 · universal", "  風險：最高", "  · 執行任何指令",
        "會在這台電腦簽章後上傳，Navide 市集審查通過才會公開。"]
    assert change_gate_text.card_text(card, "en-US").split("\n")[0] == (
        "publisher wants to publish a plugin version. Go ahead?")
    decided = await change_gate.decide(out["request_id"], True)
    assert decided["ok"] is True, decided
    # It publishes only the package the card showed: by its digest.
    assert _queries(host)[-1] == {"kind": "publish-checked", "path": "/tmp/devmap-0.3.0-universal.vsix",
                                  "target": "universal", "digest": "sha256:d1"}


async def test_the_users_instruction_publishes_at_once(host, windows, caller, gate_hooks) -> None:
    host.answer = _publish_host()
    out = await forms.marketplace_publish_fill(None, "/tmp/devmap-0.3.0-universal.vsix",
                                               user_instruction=receipt("p-7"))
    assert (out["ok"], out["published"], out["version"], out["status"]) == (True, True, "0.3.0", "executed")
    assert gate_hooks["announced"] == []


async def test_a_no_never_publishes(host, windows, caller, gate_hooks) -> None:
    host.answer = _publish_host()
    out = await forms.marketplace_publish_fill(None, "/tmp/devmap-0.3.0-universal.vsix")
    await change_gate.decide(out["request_id"], False)
    assert [q["kind"] for q in _queries(host)] == ["publish-direct", "publish-inspect"]


async def test_a_package_changed_since_the_card_gets_a_new_card(host, windows, caller, gate_hooks) -> None:
    digests = iter(["sha256:d1", "sha256:d2"])
    checked: list[str] = []

    def answer(query: dict[str, Any]) -> dict[str, Any]:
        if query["kind"] == "publish-inspect":
            return _publish_host(digest=next(digests))(query)
        if query["kind"] == "publish-checked":
            checked.append(query["digest"])
            if query["digest"] == "sha256:d1":
                return {"ok": True, "result": {"kind": "publish-checked", "published": False, "changed": True}}
        return _publish_host()(query)

    host.answer = answer
    out = await forms.marketplace_publish_fill(None, "/tmp/devmap-0.3.0-universal.vsix")
    decided = await change_gate.decide(out["request_id"], True)
    # The old card is settled, and says why.
    assert "the package changed; a new confirmation card was sent" in json.dumps(decided)
    cards: dict[str, Any] = {}
    for request in gate_hooks["announced"]:
        cards.setdefault(request["request_id"], request)
    old, new = cards.values()
    assert old["request_id"] == out["request_id"]
    assert change_gate_text.card_text(new, "zh-TW").split("\n")[:2] == [
        "套件在詢問之後改過了，這是新的內容。", "publisher 想發布外掛版本，要執行嗎？"]
    assert change_gate_text.card_text(new, "en-US").split("\n")[0] == (
        "The package changed after you were asked; this is the new content.")
    # The new card publishes the new package, by its own digest.
    await change_gate.decide(new["request_id"], True)
    assert checked == ["sha256:d1", "sha256:d2"]


async def test_a_refusal_comes_back_in_words(host, windows, caller, gate_hooks) -> None:
    host.answer = _publish_host(checked={"ok": False, "error": "that version is already published; raise the version "
                                         "and package it again", "error_code": "REGISTRY_UNAVAILABLE"})
    out = await forms.marketplace_publish_fill(None, "/tmp/devmap-0.3.0-universal.vsix",
                                               user_instruction=receipt("p-7"))
    assert out["ok"] is False and "already published" in out["error"]


async def test_a_package_without_a_permission_list_says_so_on_the_card(host, windows, caller, gate_hooks) -> None:
    def answer(query: dict[str, Any]) -> dict[str, Any]:
        out = _publish_host()(query)
        if query["kind"] == "publish-inspect":
            out = {"ok": True, "result": {**out["result"], "disclosure": None, "target": "darwin-arm64"}}
        return out

    host.answer = answer
    await forms.marketplace_publish_fill(None, "/tmp/devmap-0.3.0-darwin-arm64.vsix")
    [card] = gate_hooks["announced"]
    assert change_gate_text.card_text(card, "zh-TW").split("\n")[2:4] == [
        "\u2022 nerdtechnic.devmap 0.3.0 · darwin-arm64", "  · 這個套件沒有權限說明，無法列出它能做什麼"]


async def test_adding_a_member_runs_on_the_users_instruction_or_asks_with_the_namespace(
        host, windows, caller, gate_hooks) -> None:
    def answer(query: dict[str, Any]) -> dict[str, Any]:
        if query["kind"] == "developer-status":
            return {"ok": True, "result": {"kind": "developer-status", "namespace": "acme\u202e\nx"}}
        return _answers(query["kind"])

    host.answer = answer
    # User question 72 (b): their instruction adds the member at once, no card and no extra step.
    out = await forms.marketplace_developer_member_add("cloud-ann", None, user_instruction=receipt("p-7"))
    assert (out["ok"], out["status"]) == (True, "executed")
    assert gate_hooks["announced"] == []
    # Without one, the card names the account and the namespace, both cleaned.
    out = await forms.marketplace_developer_member_add("cloud-\u202eann", None)
    assert out["status"] == "pending_confirmation"
    [card] = gate_hooks["announced"]
    assert change_gate_text.card_text(card, "zh-TW").split("\n") == [
        "publisher 想新增發行者成員，要執行嗎？", "這不是你下的指令，是 publisher 自己提出的。", "\u2022 Navide Cloud 帳號 cloud- ann",
        "  命名空間：acme x",
        "對方可以用這個發行者身分發布外掛。"]
    assert change_gate_text.card_text(card, "en-US").split("\n")[3] == "  Namespace: acme x"
