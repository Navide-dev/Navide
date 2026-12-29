"""The Shipped Log in a chat (0.2.58): a production setting change shows only
its time and setting name, the detected deploy commands are numbered with how
to reply, and ship_log_detection confirms or ignores one through the change
gate as the Shipped Log panel does."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest

from agent_team_backend import change_gate, change_gate_text
from agent_team_backend.db import WorkspaceDatabases
from agent_team_backend.shipped_log import report as ship_report
from agent_team_backend.shipped_log import ship_log_tools, ui_api
from agent_team_backend.shipped_log.ledger import ShipLogLedger

from .test_gated_admin_tools import _chat_approve_button, _pending, _receipt, gate  # noqa: F401 - gate is a fixture

T0 = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)
AT = int(T0.timestamp())
TG = {"channel": "telegram", "chat_id": "42"}


def _fake_key() -> str:
    # Built at run time so no key-shaped literal is ever in the repository.
    return "gh" + "p_" + "Qw7" * 12


def _report(items: list[dict[str, Any]]) -> dict[str, Any]:
    pending = sum(1 for i in items if i["kind"] == "detected")
    return {"since": T0.isoformat(), "until": None, "branch": "main", "count": len(items) - pending,
            "items": items, "omitted": 0, "pending_detections": pending, "warnings": []}


def _setting(summary: str, label: str, ref: str) -> dict[str, Any]:
    return {"key": "k1", "at": AT + 5, "summary": summary, "kind": "recorded", "bases": ["agent"],
            "source_kind": "config", "hash": "", "short_hash": "", "ref": ref, "tags": [], "sensitive": True,
            "config_label": label}


def _detected(n: int, excerpt: str) -> dict[str, Any]:
    return {"key": f"detect:{n}", "at": AT + 10 * n, "summary": excerpt, "kind": "detected", "bases": ["hook"],
            "source_kind": "other", "hash": "", "short_hash": "", "tags": [], "sensitive": False,
            "detection_id": n, "rule": "deploy-script", "pane": "api"}


# ── the chat list ───────────────────────────────────────────────────────────


def test_a_setting_change_shows_only_its_time_and_masked_name_in_the_chat() -> None:
    built = _report([_setting("密碼改成 hunter2", f"Mail relay {_fake_key()}", "mail.relay")])
    chat = ship_report.render_text(built, "zh-TW", for_chat=True, now=T0)
    local = ship_report.render_text(built, "zh-TW", for_chat=False, now=T0)
    assert "hunter2" not in chat and _fake_key() not in chat and "mail.relay" not in chat
    assert "｜正式機設定變更｜Mail relay " in chat and "詳情" not in chat
    # The window keeps the summary, never the ref, as before.
    assert "密碼改成 hunter2" in local and "mail.relay" not in local


def test_detected_commands_are_numbered_masked_and_say_how_to_reply() -> None:
    built = _report([_detected(1, f"./deploy.sh --token {_fake_key()}"), _detected(2, "npm publish")])
    chat = ship_report.render_text(built, "zh-TW", for_chat=True, now=T0)
    assert _fake_key() not in chat and "請在 Navide" not in chat
    assert "• 另有 2 筆偵測到的部署指令待確認：" in chat
    lines = chat.split("\n")
    assert lines[-3].startswith("  1. ") and "./deploy.sh" in lines[-3]
    assert lines[-2].startswith("  2. ") and lines[-2].endswith("｜npm publish")
    assert lines[-1] == "回覆「記 1：修好登入」就把那筆記進上線紀錄，回覆「忽略 2」就略過那筆。"
    english = ship_report.render_text(built, "en-US", for_chat=True, now=T0)
    assert english.split("\n")[-1].startswith('Reply "add 1: fixed sign-in"')


def test_a_long_excerpt_is_cut_after_masking() -> None:
    shown = ship_report.chat_text("deploy " + "x" * 200 + " " + _fake_key())
    assert len(shown) == ship_report.CHAT_TEXT_MAX and shown.endswith("…") and _fake_key() not in shown


# ── ship_log_detection ──────────────────────────────────────────────────────


@pytest.fixture
def env(gate, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    book = ShipLogLedger(WorkspaceDatabases())
    ws = str(gate["ws"])

    async def own_workspace(_caller: Any, given: str) -> str:
        return given or ws

    monkeypatch.setattr(ship_log_tools, "caller_workspace", own_workspace)
    monkeypatch.setattr(ship_log_tools, "ledger", book)
    monkeypatch.setattr(ui_api, "_default", book)
    found = book.record_detection(ws, at=AT + 10, pane="api", vendor="claude", rule="deploy-script",
                                  excerpt=f"./deploy.sh --token {_fake_key()}", ok=True)
    return {**gate, "book": book, "wsp": ws, "found": found}


def _status(env: dict[str, Any]) -> str:
    return next(d["status"] for d in env["book"].detections(env["wsp"], 0)["detections"] if d["id"] == env["found"])


async def test_the_users_reply_confirms_it_as_the_panel_does(env) -> None:
    out = await ship_log_tools.ship_log_detection(env["found"], "confirm", None, summary="修好登入",
                                                  user_instruction=_receipt())
    assert out["ok"] is True and out["status"] == "executed", out
    [entry] = env["book"].entries(env["wsp"], 0)["entries"]
    assert (entry["summary"], entry["pane"], entry["at"]) == ("修好登入", ui_api.USER_PANE, AT + 10)
    assert _status(env) == "confirmed"
    [row] = change_gate.audit().recent()
    assert row["kind"] == "ship_log.detection_confirm" and row["actor"]["pane_id"] == "p-1"
    said = change_gate_text.summary_text({"kind": row["kind"], "items": [{"id": row["target_id"],
                                                                          "label_key": "detected_deploy"}]}, "zh-TW")
    assert said.startswith("AI 已依你的回覆記進上線紀錄")


async def test_the_card_the_window_shows_too_is_masked_while_guard_is_off(env, monkeypatch) -> None:
    from agent_team_backend.channels import secret_values

    monkeypatch.setattr(secret_values, "on", lambda: False)
    key = _fake_key()[4:20]  # a value only the strict reading masks
    found = env["book"].record_detection(env["wsp"], at=AT + 20, pane="api", vendor="claude", rule="deploy-script",
                                         excerpt=f"./deploy.sh -k {key}", ok=True)
    out = await ship_log_tools.ship_log_detection(found, "confirm", None, summary="修好登入")
    card = change_gate_text.card_text(_pending(out, env, "ship_log.detection_confirm"), "zh-TW")
    assert "./deploy.sh -k " in card and key not in card


async def test_without_a_receipt_a_masked_card_asks_and_its_button_confirms(env) -> None:
    out = await ship_log_tools.ship_log_detection(env["found"], "confirm", None, summary="修好登入")
    request = _pending(out, env, "ship_log.detection_confirm")
    card = change_gate_text.card_text(request, "zh-TW")
    assert "偵測到的部署指令" in card and "上線說明：修好登入" in card and "指令：./deploy.sh" in card
    assert "時間：" in card and _fake_key() not in card
    assert env["book"].entries(env["wsp"], 0)["entries"] == []
    token = await _chat_approve_button(out["request_id"])
    pressed = await change_gate.decide_by_button(token, presser_is_allowed=True, pressed_in=TG)
    assert pressed.get("status") == "completed", pressed
    assert _status(env) == "confirmed"


async def test_ignore_marks_it_dismissed_and_records_nothing(env) -> None:
    out = await ship_log_tools.ship_log_detection(env["found"], "dismiss", None, user_instruction=_receipt())
    assert out["ok"] is True and out["status"] == "executed", out
    assert _status(env) == "dismissed" and env["book"].entries(env["wsp"], 0)["entries"] == []


async def test_confirm_needs_the_users_line(env) -> None:
    out = await ship_log_tools.ship_log_detection(env["found"], "confirm", None, user_instruction=_receipt())
    assert out["ok"] is False and "summary" in out["error"]
    assert _status(env) == "pending" and env["seen"]["announced"] == []


async def test_one_already_handled_is_said_plainly_and_not_recorded_twice(env) -> None:
    first = await ship_log_tools.ship_log_detection(env["found"], "confirm", None, summary="修好登入",
                                                    user_instruction=_receipt())
    assert first["status"] == "executed"
    again = await ship_log_tools.ship_log_detection(env["found"], "confirm", None, summary="修好登入",
                                                    user_instruction=_receipt())
    assert again["ok"] is False and again["error_code"] == "already_handled" and "confirmed" in again["error"]
    assert len(env["book"].entries(env["wsp"], 0)["entries"]) == 1
