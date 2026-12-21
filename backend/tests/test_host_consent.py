"""The Host's consents on the change gate's card: only the Host may ask, the
answer comes back on its session, and no answer in time is a "no"."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from agent_team_backend import change_gate, change_gate_text, change_gate_ws, host_consent
from agent_team_backend.db import Database

KIND = "plugin.test_consent"


class _Session:
    def __init__(self, *, host: bool = False, main: bool = False) -> None:
        self.host_authenticated = host
        self.navide_window = main
        self.ui_bus_ready = main
        self.sent: list[dict] = []

    async def send_json(self, frame: dict) -> None:
        self.sent.append(frame)

    def decided(self) -> list[dict]:
        return [f["payload"] for f in self.sent if f.get("type") == host_consent.DECIDED_EVENT]

    def response(self) -> dict:
        return next(f for f in self.sent if f.get("id") == "m1")


@pytest.fixture
def env(tmp_path, monkeypatch):
    db = Database(tmp_path / "navide.db")
    change_gate._reset_for_test()
    host_consent._reset_for_test()
    change_gate._set_audit_for_test(change_gate.ChangeAudit(db))
    monkeypatch.setattr(host_consent, "KINDS", frozenset({KIND}))
    monkeypatch.setattr(host_consent, "POLL_S", 0.01)
    announced: list[dict[str, Any]] = []

    async def announce(req: dict) -> None:
        announced.append(req)

    change_gate.announce_request = announce
    yield announced
    host_consent._reset_for_test()
    change_gate._reset_for_test()
    change_gate._set_audit_for_test(None)
    db.close()


def _payload(**over: Any) -> dict[str, Any]:
    return {"kind": KIND, "plugin": {"id": "acme.tool", "name": "Acme Tool"}, "workspace": "/ws",
            "items": [{"id": "w", "label": "/ws", "lines": ["Change files here?\nSecond‮line"]}], **over}


async def _ask(session: _Session, payload: dict[str, Any]) -> dict:
    await host_consent.ws_ask(session, "m1", host_consent.ASK_EVENT, payload)
    return session.response()


async def _decided(session: _Session, timeout: float = 10.0) -> list[dict]:
    deadline = asyncio.get_running_loop().time() + timeout
    while not session.decided() and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.01)
    return session.decided()


def test_the_handler_is_registered() -> None:
    assert change_gate_ws.HANDLERS[host_consent.ASK_EVENT] is host_consent.ws_ask


@pytest.mark.parametrize("session", [_Session(), _Session(main=True)], ids=["plugin", "main-window"])
async def test_only_the_host_session_may_ask(env, session) -> None:
    frame = await _ask(session, _payload())
    assert frame["error"]["code"] == "FORBIDDEN"
    assert change_gate.requests.pending() == []
    assert env == []


async def test_an_unknown_kind_or_a_malformed_request_is_refused(env) -> None:
    for payload in (_payload(kind="plugin.other"), _payload(items=[]), _payload(plugin={}),
                    _payload(items=[{"id": "x"}])):
        session = _Session(host=True)
        frame = await _ask(session, payload)
        assert frame["payload"]["ok"] is False
    assert change_gate.requests.pending() == []


async def test_allow_on_the_card_answers_yes(env) -> None:
    session = _Session(host=True)
    frame = await _ask(session, _payload())
    rid = frame["payload"]["request_id"]
    rec = change_gate.requests.get(rid)
    assert rec.kind == KIND and rec.actor["pane_name"] == "Acme Tool"
    assert rec.expires_at - rec.created_at == pytest.approx(host_consent.ASK_TTL_S)
    assert env and env[0]["request_id"] == rid
    assert (await change_gate.decide(rid, True))["status"] == "completed"
    assert await _decided(session) == [{"request_id": rid, "answer": "allow"}]


async def test_dont_on_the_card_answers_no(env) -> None:
    session = _Session(host=True)
    rid = (await _ask(session, _payload()))["payload"]["request_id"]
    await change_gate.decide(rid, False)
    assert await _decided(session) == [{"request_id": rid, "answer": "deny"}]


async def test_no_answer_in_time_is_a_no(env, monkeypatch) -> None:
    monkeypatch.setattr(host_consent, "ASK_TTL_S", 0.05)
    session = _Session(host=True)
    rid = (await _ask(session, _payload()))["payload"]["request_id"]
    assert await _decided(session) == [{"request_id": rid, "answer": "none"}]
    assert change_gate.requests.get(rid).status == "expired"


async def test_the_answer_follows_the_reply(env) -> None:
    session = _Session(host=True)
    await _ask(session, _payload())
    assert session.sent[0].get("id") == "m1"


def test_the_card_shows_the_dialog_lines_cleaned(env) -> None:
    request = {"kind": KIND, "requester": {"pane_name": "Acme​Tool"},
               "items": [{"id": "w", "label": "/ws", "detail": {"text_lines": ["Change files here?", "Second‮line", ""]}}]}
    text = change_gate_text.card_text(request, "en")
    assert "Change files here?" in text and "Second line" in text
    assert "‮" not in text and "​" not in text


def test_the_ask_wait_is_its_own_setting() -> None:
    assert host_consent.ASK_TTL_S == 5 * 60
    assert host_consent.ASK_TTL_S != change_gate.REQUEST_TTL_S


def test_a_plugins_action_confirmation_is_a_host_kind() -> None:
    assert "plugin.action_confirm" in host_consent.KINDS


async def test_a_plugins_action_confirmation_waits_a_minute(env, monkeypatch) -> None:
    monkeypatch.setattr(host_consent, "KINDS", frozenset({KIND, "plugin.action_confirm"}))
    session = _Session(host=True)
    frame = await _ask(session, _payload(kind="plugin.action_confirm",
                                         items=[{"id": "b1", "label": "Click Save", "lines": ["In: Editor"]}]))
    rec = change_gate.requests.get(frame["payload"]["request_id"])
    assert rec.kind == "plugin.action_confirm"
    assert rec.expires_at - rec.created_at == pytest.approx(60)
    assert host_consent.KIND_TTL_S["plugin.action_confirm"] == 60


async def test_other_host_kinds_keep_the_ask_wait(env) -> None:
    session = _Session(host=True)
    rid = (await _ask(session, _payload()))["payload"]["request_id"]
    rec = change_gate.requests.get(rid)
    assert rec.expires_at - rec.created_at == pytest.approx(host_consent.ASK_TTL_S)
    assert KIND not in host_consent.KIND_TTL_S


async def test_a_declared_risk_and_destination_ride_in_the_item_detail(env) -> None:
    session = _Session(host=True)
    item = {"id": "b1", "label": "Upload 3 files", "lines": ["a.txt"], "risk": "high",
            "destination": "  https://example.com/upload  "}
    rid = (await _ask(session, _payload(items=[item])))["payload"]["request_id"]
    detail = change_gate.requests.get(rid).items[0]["detail"]
    assert detail == {"text_lines": ["a.txt"], "risk": "high", "destination": "https://example.com/upload"}


async def test_an_item_without_risk_or_destination_has_neither(env) -> None:
    session = _Session(host=True)
    rid = (await _ask(session, _payload(items=[{"id": "b1", "label": "Click Save", "destination": "  "}])))["payload"]["request_id"]
    detail = change_gate.requests.get(rid).items[0].get("detail") or {}
    assert "risk" not in detail and "destination" not in detail


@pytest.mark.parametrize("bad", [{"risk": "critical"}, {"risk": 3}, {"risk": ""}, {"destination": 5}, {"destination": ["x"]}])
async def test_a_bad_risk_or_destination_is_refused(env, bad) -> None:
    session = _Session(host=True)
    frame = await _ask(session, _payload(items=[{"id": "b1", "label": "Click Save", **bad}]))
    assert frame["payload"]["ok"] is False
    assert frame["payload"]["error_code"] == "bad-request"


async def test_every_line_reaches_the_card(env) -> None:
    session = _Session(host=True)
    lines = [f"line {n}" for n in range(1000)]
    rid = (await _ask(session, _payload(items=[{"id": "t", "label": "x", "lines": lines}])))["payload"]["request_id"]
    text = change_gate_text.card_text(change_gate.requests.get(rid).public(), "en")
    assert "line 0" in text and "line 999" in text


async def test_an_open_panes_card_shows_every_task_on_desktop_and_in_chats(env, monkeypatch) -> None:
    monkeypatch.setattr(host_consent, "KINDS", frozenset({"plugin.open_panes"}))
    session = _Session(host=True)
    tasks = ["Read the brief.\nThen argue against it.", "\n".join(f"Step {n}" for n in range(40))]
    items = [{"id": str(n), "label": f"P{n}", "lines": ["Claude Code", *task.split("\n")]} for n, task in enumerate(tasks)]
    rid = (await _ask(session, _payload(kind="plugin.open_panes", items=items)))["payload"]["request_id"]
    card = change_gate.requests.get(rid).public()
    for lang in ("zh-TW", "en"):
        text = change_gate_text.card_text(card, lang)
        window = change_gate_text.window_card(card, lang)
        for n, task in enumerate(tasks):
            assert all(line in text for line in task.split("\n"))
            assert window["items"][n]["lines"] == [f"P{n}", "Claude Code", *task.split("\n")]


def test_a_plugin_adding_panes_to_its_group_chat_is_a_host_kind() -> None:
    assert "plugin.group_members" in host_consent.KINDS


@pytest.mark.parametrize(("lang", "title", "note"), [
    ("zh-TW", "Rehearsal 想把 2 個分格加進群組對話，要執行嗎？", "加入後，外掛會在群組對話裡對這些分格發言"),
    ("en", "Rehearsal wants to add 2 panes to a group chat. Go ahead?", "Once they join, the plugin talks to these panes"),
])
def test_the_group_members_card_lists_each_pane(lang, title, note) -> None:
    request = {"kind": "plugin.group_members", "requester": {"pane_name": "Rehearsal"}, "items": [
        {"id": "p1", "label": "critic", "detail": {"text_lines": ["Claude Code", "Group chat: drill"]}},
        {"id": "p2", "label": "judge", "detail": {"text_lines": ["Codex", "Group chat: drill"]}},
    ]}
    text = change_gate_text.card_text(request, lang)
    assert text.split("\n", 1)[0] == title and note in text
    assert "critic" in text and "judge" in text and "Codex" in text and "Group chat: drill" in text
    window = change_gate_text.window_card(request, lang)
    assert window["title"] == title and [item["lines"][0] for item in window["items"]] == ["critic", "judge"]


@pytest.mark.parametrize("kind", sorted(host_consent.KINDS))
@pytest.mark.parametrize("lang", ["zh-TW", "en"])
def test_every_host_kind_has_its_own_card_wording(kind, lang) -> None:
    request = {"kind": kind, "requester": {"pane_name": "Acme"}, "items": [{"id": "x", "label": "/ws"}]}
    head = change_gate_text.card_text(request, lang).split("\n", 1)[0]
    if kind in change_gate_text.NOTICE_ONLY_KINDS:
        # The chat gets a notice; the question is the desktop card's.
        head = change_gate_text.window_card(request, lang)["title"]
    assert head == change_gate_text.ask_line(kind, 1, "Acme", lang)
    assert head != change_gate_text.s("card_title", lang, pane="Acme")


async def test_the_host_giving_up_withdraws_the_card(env) -> None:
    """The Host's own timer ran out: Allow pressed later must not be recorded
    as a change carried out, because nothing is waiting to carry it out."""
    host = _Session(host=True)
    rid = (await _ask(host, _payload()))["payload"]["request_id"]
    await host_consent.ws_withdraw(host, "m2", host_consent.WITHDRAW, {"request_id": rid})
    assert change_gate.requests.get(rid).status == "expired"
    assert (await change_gate.decide(rid, True))["ok"] is False
    assert change_gate.requests.get(rid).status == "expired"


async def test_a_dropped_host_session_withdraws_its_cards(env) -> None:
    host, other = _Session(host=True), _Session(host=True)
    mine = (await _ask(host, _payload()))["payload"]["request_id"]
    theirs = (await _ask(other, _payload()))["payload"]["request_id"]
    await host_consent.drop_owner(host)
    assert change_gate.requests.get(mine).status == "expired"
    assert change_gate.requests.get(theirs).status == "pending"


async def test_a_session_withdraws_only_its_own_cards(env) -> None:
    host, other = _Session(host=True), _Session(host=True)
    rid = (await _ask(host, _payload()))["payload"]["request_id"]
    await host_consent.ws_withdraw(other, "m2", host_consent.WITHDRAW, {"request_id": rid})
    await host_consent.ws_withdraw(_Session(), "m3", host_consent.WITHDRAW, {"request_id": rid})
    assert change_gate.requests.get(rid).status == "pending"


def test_the_withdraw_message_is_routed() -> None:
    assert change_gate_ws.HANDLERS[host_consent.WITHDRAW] is host_consent.ws_withdraw


async def test_a_host_that_gave_up_before_the_answer_came_can_still_withdraw(env) -> None:
    """The Host stopped waiting for the reply to its ask, so it never learnt
    the request id: its own reference withdraws the card."""
    host = _Session(host=True)
    rid = (await _ask(host, _payload(client_ref="ref-1")))["payload"]["request_id"]
    await host_consent.ws_withdraw(host, "m2", host_consent.WITHDRAW, {"client_ref": "ref-1"})
    assert (await change_gate.decide(rid, True))["error_code"] == "not-pending"


async def test_a_withdraw_that_overtakes_its_ask_still_withdraws_it(env) -> None:
    host = _Session(host=True)
    await host_consent.ws_withdraw(host, "m0", host_consent.WITHDRAW, {"client_ref": "ref-2"})
    rid = (await _ask(host, _payload(client_ref="ref-2")))["payload"]["request_id"]
    assert (await change_gate.decide(rid, True))["error_code"] == "not-pending"


async def test_another_session_cannot_withdraw_by_reference(env) -> None:
    host, other = _Session(host=True), _Session(host=True)
    rid = (await _ask(host, _payload(client_ref="ref-3")))["payload"]["request_id"]
    await host_consent.ws_withdraw(other, "m2", host_consent.WITHDRAW, {"client_ref": "ref-3"})
    assert change_gate.requests.get(rid).status == "pending"


async def test_the_document_an_item_is_about_rides_along_without_being_a_line(env) -> None:
    host = _Session(host=True)
    doc = {"workspace_path": "/ws", "rel_path": ".agent-team/plans/p.html"}
    payload = _payload(items=[{"id": "w", "label": "plan", "lines": ["Publish it?"], "document": doc}])
    rid = (await _ask(host, payload))["payload"]["request_id"]
    rec = change_gate.requests.get(rid)
    assert rec.items[0]["detail"]["open_document"] == doc
    plain = change_gate.requests.get((await _ask(_Session(host=True), _payload(
        items=[{"id": "w", "label": "plan", "lines": ["Publish it?"]}])))["payload"]["request_id"])
    for lang in ("zh-TW", "en"):
        assert ".agent-team/plans" not in change_gate_text.card_text(rec.public(), lang)
        # The card reads exactly as it does without one.
        assert change_gate_text.window_card(rec.public(), lang)["items"] == \
            change_gate_text.window_card(plain.public(), lang)["items"]


async def test_a_malformed_document_is_left_out(env) -> None:
    host = _Session(host=True)
    for bad in ({"workspace_path": "/ws"}, {"workspace_path": 1, "rel_path": "p"}, "p.html"):
        payload = _payload(items=[{"id": "w", "label": "plan", "document": bad}])
        rid = (await _ask(host, payload))["payload"]["request_id"]
        assert "open_document" not in (change_gate.requests.get(rid).items[0].get("detail") or {})
        host.sent.clear()


async def test_a_card_filed_after_its_host_left_is_withdrawn_at_once(env, monkeypatch) -> None:
    host = _Session(host=True)
    started, go = asyncio.Event(), asyncio.Event()
    real_ask = host_consent.ask

    async def slow_ask(payload):
        started.set()
        await go.wait()
        return await real_ask(payload)

    monkeypatch.setattr(host_consent, "ask", slow_ask)
    asking = asyncio.create_task(host_consent.ws_ask(host, "m1", host_consent.ASK_EVENT, _payload()))
    await started.wait()
    await host_consent.drop_owner(host)  # the Host's connection ends first
    go.set()
    await asking
    rid = host.response()["payload"]["request_id"]
    out = await change_gate.decide(rid, True)
    assert change_gate.requests.get(rid).status != "completed"
    assert out.get("error_code") == "not-pending"


CREDENTIAL_KINDS = ("plugin.web_credential_use", "plugin.web_credential_enter", "plugin.web_credential_use_high")


@pytest.mark.parametrize("kind", CREDENTIAL_KINDS)
async def test_a_site_credential_card_is_accepted(env, monkeypatch, kind) -> None:
    monkeypatch.setattr(host_consent, "KINDS", frozenset({kind}))
    session = _Session(host=True)
    frame = await _ask(session, _payload(kind=kind, items=[
        {"id": "c", "label": "https://example.com", "lines": ["ne***@example.com"]}]))
    assert frame["payload"]["ok"] is True
    rec = change_gate.requests.get(frame["payload"]["request_id"])
    assert rec.kind == kind


@pytest.mark.parametrize("kind", CREDENTIAL_KINDS)
def test_a_site_credential_card_is_a_host_kind_for_direct_chats_only(kind) -> None:
    assert kind in host_consent.KINDS
    assert kind in change_gate.DM_ONLY_KINDS
    assert not change_gate.is_trust_kind(kind)


@pytest.mark.parametrize("kind", CREDENTIAL_KINDS)
@pytest.mark.parametrize("lang", ["zh-TW", "en"])
def test_a_site_credential_card_has_every_wording_browser_write_has(kind, lang) -> None:
    for table in (change_gate_text._AREA_VERBS, change_gate_text._NOTES, change_gate_text._ASKS):
        assert set(table[kind]) == set(table["plugin.browser_write"])
        assert table[kind][lang]


@pytest.mark.parametrize("lang", ["zh-TW", "en"])
def test_the_enter_card_sends_the_user_to_the_computer(lang) -> None:
    request = {"kind": "plugin.web_credential_enter", "requester": {"pane_name": "Acme"},
               "items": [{"id": "c", "label": "https://example.com"}]}
    text = change_gate_text.card_text(request, lang)
    assert ("電腦" in text) if lang == "zh-TW" else ("on the computer" in text)
    done = change_gate_text.summary_text({"kind": "plugin.web_credential_enter",
                                          "items": [{"id": "c", "label": "https://example.com"}]}, lang)
    assert change_gate_text._NOTES["plugin.web_credential_enter"][lang] not in done


# ── a high-risk saved sign-in: answered on the computer only ───────────────

HIGH = "plugin.web_credential_use_high"
DM = {"channel": "telegram", "chat_id": "42", "lang": "zh-TW"}


class _MainWindow:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send_json(self, frame: dict) -> None:
        self.sent.append(frame)


@pytest.fixture
def chat(env, monkeypatch):
    """The user's direct chat, and every card that reached it."""
    from agent_team_backend import app as app_module

    monkeypatch.setattr(app_module, "is_main_window", lambda s: isinstance(s, _MainWindow))
    cards: list[tuple[dict, dict]] = []

    async def to_chat(ref: dict, req: dict) -> bool:
        cards.append((ref, req))
        return True

    async def user_chat(actor, prefer):
        return DM

    change_gate.post_request_to_chat = to_chat
    change_gate.find_user_chat = user_chat
    return cards


async def _ask_credential(monkeypatch, kind: str) -> tuple[_Session, str]:
    monkeypatch.setattr(host_consent, "KINDS", frozenset({kind}))
    session = _Session(host=True)
    frame = await _ask(session, _payload(kind=kind, items=[
        {"id": "c", "label": "https://example.com", "lines": ["ne***@example.com"]}]))
    assert frame["payload"]["ok"] is True
    await change_gate.cards_sent()
    return session, frame["payload"]["request_id"]


def test_a_high_risk_sign_in_is_a_host_kind_for_direct_chats_only() -> None:
    assert HIGH in host_consent.KINDS
    assert HIGH in change_gate.DM_ONLY_KINDS
    assert HIGH in change_gate.NOTICE_ONLY_KINDS
    assert not change_gate.is_trust_kind(HIGH)


async def test_a_high_risk_sign_in_reaches_the_chat_as_a_notice_without_buttons(env, chat, monkeypatch) -> None:
    _, rid = await _ask_credential(monkeypatch, HIGH)
    assert [ref for ref, _ in chat] == [DM]
    card = chat[0][1]
    assert card["buttons"] == {}
    assert change_gate.requests.get(rid).button_tokens == {}
    text = change_gate_text.card_text(card, "zh-TW")
    assert text.splitlines()[0] == "代填帳密通知 — 高風險"
    assert "分格「Acme Tool」要代填 https://example.com 的 ne***@example.com（高風險）。" in text
    assert "請在電腦上用 Touch ID 或系統密碼確認。" in text
    assert "執行" not in text  # no question to answer here
    en = change_gate_text.card_text(card, "en")
    assert en.splitlines()[0] == "Sign-in fill notice — High risk"
    assert "Pane “Acme Tool” wants to fill ne***@example.com on https://example.com (high risk)." in en
    assert "Confirm on your computer with Touch ID or your system password." in en


async def test_resending_a_high_risk_card_still_has_no_buttons(env, chat, monkeypatch) -> None:
    await _ask_credential(monkeypatch, HIGH)
    assert await change_gate.resend_all_to(DM) == 1
    await change_gate.cards_sent()
    assert [req["buttons"] for _, req in chat] == [{}, {}]


async def test_a_chat_button_never_answers_a_high_risk_sign_in(env, chat, monkeypatch) -> None:
    session, rid = await _ask_credential(monkeypatch, HIGH)
    rec = change_gate.requests.get(rid)
    rec.button_tokens = {"forged": "approve"}  # however a token came to be there
    out = await change_gate.decide_by_button("forged", presser_is_allowed=True, pressed_in=DM)
    assert out["ok"] is False and out["error_code"] == "window-only"
    assert change_gate.requests.get(rid).status == "pending"
    assert session.decided() == []


async def test_the_desktop_card_approves_a_high_risk_sign_in(env, chat, monkeypatch) -> None:
    session, rid = await _ask_credential(monkeypatch, HIGH)
    window = _MainWindow()
    await change_gate_ws.ws_request_decide(window, "w1", "change_gate.request.decide",
                                           {"request_id": rid, "approve": True})
    assert window.sent[-1]["payload"]["status"] == "completed"
    assert await _decided(session) == [{"request_id": rid, "answer": "allow"}]


@pytest.mark.parametrize("lang", ["zh-TW", "en"])
def test_the_desktop_card_of_a_high_risk_sign_in_says_how_it_is_confirmed(lang) -> None:
    request = {"kind": HIGH, "requester": {"pane_name": "Acme"},
               "items": [{"id": "c", "label": "https://example.com", "detail": {"text_lines": ["ne***"]}}]}
    normal = change_gate_text.window_card({**request, "kind": "plugin.web_credential_use"}, lang)
    high = change_gate_text.window_card(request, lang)
    assert high["title"] == normal["title"]
    assert high["notes"][0].startswith(normal["notes"][0])
    assert "Touch ID" in high["notes"][0]


async def test_a_normal_sign_in_still_has_buttons_that_answer_it(env, chat, monkeypatch) -> None:
    session, rid = await _ask_credential(monkeypatch, "plugin.web_credential_use")
    buttons = chat[0][1]["buttons"]
    assert sorted(buttons.values()) == ["approve", "reject"]
    approve = next(t for t, d in buttons.items() if d == "approve")
    out = await change_gate.decide_by_button(approve, presser_is_allowed=True, pressed_in=DM)
    assert out["status"] == "completed"
    assert await _decided(session) == [{"request_id": rid, "answer": "allow"}]


@pytest.mark.parametrize("lang", change_gate_text.LOCALES)
def test_every_language_words_the_high_risk_notice(lang) -> None:
    request = {"kind": HIGH, "requester": {"pane_name": "Acme"},
               "items": [{"id": "c", "label": "https://example.com", "detail": {"text_lines": ["ne***"]}}]}
    text = change_gate_text.card_text(request, lang)
    assert "Touch ID" in text and "Acme" in text and "https://example.com" in text and "ne***" in text
    if lang != "en":
        assert text != change_gate_text.card_text(request, "en")
    note = change_gate_text.window_card(request, lang)["notes"][0]
    assert "Touch ID" in note
