"""T9: another machine's knock on a pane, answered on the change gate's card."""

from __future__ import annotations

from typing import Any

import pytest

from agent_team_backend import change_gate, change_gate_text, remote_consent, server_link, ws_handlers
from agent_team_backend.db import Database
from agent_team_backend.ipc import make_error, make_response

KNOCK = {"key": "dev-1\n/ws\nlead", "memberId": "m-1", "deviceId": "dev-1", "deviceName": "Studio Mac",
         "workspace": "/ws", "paneName": "lead", "attempts": 1}


@pytest.fixture
def env(tmp_path, monkeypatch):
    db = Database(tmp_path / "navide.db")
    change_gate._reset_for_test()
    remote_consent._reset_for_test()
    change_gate._set_audit_for_test(change_gate.ChangeAudit(db))
    seen: dict[str, list[Any]] = {"announced": [], "approved": [], "forgotten": []}

    async def announce(req: dict) -> None:
        seen["announced"].append(req)

    async def approve(session, msg_id, msg_type, key) -> None:
        seen["approved"].append(key)
        await session.send_json(make_response(msg_id, msg_type, {"rules": []}))

    async def announce_requests() -> None:
        pass

    monkeypatch.setattr(change_gate, "announce_request", announce)
    monkeypatch.setattr(ws_handlers, "approve_access_request", approve)
    monkeypatch.setattr(ws_handlers, "_announce_requests", announce_requests)
    monkeypatch.setattr(server_link, "forget_access_request", lambda key: seen["forgotten"].append(key) or True)
    yield seen
    remote_consent._reset_for_test()
    change_gate._reset_for_test()
    change_gate._set_audit_for_test(None)
    db.close()


def _only() -> change_gate._Request:
    [rec] = change_gate.requests.pending()
    return rec


async def test_a_knock_files_one_card_naming_the_device_pane_and_how_to_block(env) -> None:
    await remote_consent.on_knock(dict(KNOCK), {"orgName": "Acme", "ownerName": "Kim"})
    await remote_consent.on_knock(dict(KNOCK))
    rec = _only()
    assert rec.kind == "device.approve_access"
    text = change_gate_text.card_text(rec.public(), "zh-TW")
    assert text.split("\n")[0] == "Studio Mac 想操作分格，要執行嗎？"
    assert "lead" in text and "工作區：/ws" in text and "來自其他組織：Acme (Kim)" in text
    assert "要封鎖這台裝置，回覆「封鎖 dev-1」。" in text and "裝置 ID：dev-1" in text
    assert "reply “block dev-1”" in change_gate_text.card_text(rec.public(), "en")


async def test_allow_writes_the_same_rule_as_the_window(env) -> None:
    await remote_consent.on_knock(dict(KNOCK))
    result = await change_gate.decide(_only().request_id, True)
    assert result["status"] == "completed"
    assert env["approved"] == [KNOCK["key"]]


async def test_a_refused_rule_is_a_failed_card(env, monkeypatch) -> None:
    async def refuse(session, msg_id, msg_type, key) -> None:
        await session.send_json(make_error(msg_id, msg_type, "NOT_PAIRED", "no longer paired"))

    monkeypatch.setattr(ws_handlers, "approve_access_request", refuse)
    await remote_consent.on_knock(dict(KNOCK))
    rid = _only().request_id
    await change_gate.decide(rid, True)
    assert change_gate.requests.get(rid).result[0] == {"id": KNOCK["key"], "ok": False, "error": "no longer paired"}


async def test_dont_dismisses_the_knock(env) -> None:
    await remote_consent.on_knock(dict(KNOCK))
    await change_gate.decide(_only().request_id, False)
    assert env["forgotten"] == [KNOCK["key"]]
    assert env["approved"] == []


async def test_an_answer_in_the_window_ends_the_card(env) -> None:
    await remote_consent.on_knock(dict(KNOCK))
    rid = _only().request_id
    await remote_consent.knock_settled(KNOCK["key"], "rejected")
    assert change_gate.requests.get(rid).status == "rejected"
    await remote_consent.on_knock(dict(KNOCK))
    assert _only().request_id != rid


def test_the_knock_kind_is_answerable_though_device_is_a_trust_area() -> None:
    assert not change_gate.is_trust_kind("device.approve_access")
    assert change_gate.is_trust_kind("device.trust")


ROW = {"deviceId": "dev-2", "deviceName": "Laptop", "role": "responder", "state": "awaiting-local",
       "code": "482 913", "fingerprint": "AB:CD:EF", "expiresAt": 0.0}


@pytest.fixture
def pairing(env, monkeypatch):
    import time

    answers: list[tuple[str, bool]] = []

    async def confirm(device_id: str, *, accept: bool) -> dict:
        answers.append((device_id, accept))
        return {"ok": True, "payload": {"state": "confirmed" if accept else "rejected"}}

    row = dict(ROW, expiresAt=time.time() + 120)
    monkeypatch.setattr(server_link, "confirm_pairing", confirm)
    # The exchange on the line is the one the card shows.
    monkeypatch.setattr(server_link, "pairing_row", lambda device_id: dict(row, state="awaiting-local"))
    return answers, row


async def test_a_pairing_card_shows_the_six_digits_and_lasts_as_long_as_the_exchange(pairing) -> None:
    import time

    _, row = pairing
    await remote_consent.on_pairing(row)
    await remote_consent.on_pairing(row)
    rec = _only()
    assert rec.kind == "device.confirm_pairing"
    assert 100 < rec.expires_at - time.time() <= 120
    text = change_gate_text.card_text(rec.public(), "zh-TW")
    assert "配對碼：482 913（兩台裝置顯示的數字相同才允許）" in text and "金鑰指紋：AB:CD:EF" in text
    assert "Pairing code: 482 913" in change_gate_text.card_text(rec.public(), "en")


async def test_allow_confirms_the_pairing_and_dont_withdraws_it(pairing) -> None:
    answers, row = pairing
    await remote_consent.on_pairing(row)
    await change_gate.decide(_only().request_id, True)
    await remote_consent.on_pairing(row)
    await change_gate.decide(_only().request_id, False)
    assert answers == [("dev-2", True), ("dev-2", False)]


async def test_a_pairing_answered_elsewhere_ends_its_card(pairing) -> None:
    _, row = pairing
    await remote_consent.on_pairing(row)
    rid = _only().request_id
    await remote_consent.pairing_settled("dev-2", "completed")
    assert change_gate.requests.get(rid).status == "completed"


def test_the_pairing_kind_is_answerable_though_device_is_a_trust_area() -> None:
    assert not change_gate.is_trust_kind("device.confirm_pairing")
