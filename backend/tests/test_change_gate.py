"""User-command receipts and the shared change gate (plan mcp-agent_fb0090 P1)."""

from __future__ import annotations

from typing import Any

import pytest

from agent_team_backend import agent_messaging, change_gate, change_gate_text, prompt_skills, user_commands
from agent_team_backend.db import Database


@pytest.fixture
def gate(tmp_path, monkeypatch):
    db = Database(tmp_path / "navide.db")
    change_gate._reset_for_test()
    user_commands._reset_for_test()
    change_gate._set_audit_for_test(change_gate.ChangeAudit(db))
    agent_messaging._reset_for_test()
    agent_messaging.register("p-1", "lead", str(tmp_path / "ws"), agent_key="claude")
    agent_messaging.register("p-2", "worker", str(tmp_path / "ws"), agent_key="claude")
    agent_messaging.register("p-3", "helper", str(tmp_path / "ws"), agent_key="claude")
    agent_messaging.register("p-4", "far", str(tmp_path / "ws"), agent_key="claude")
    agent_messaging.register("p-5", "farther", str(tmp_path / "ws"), agent_key="claude")
    seen: dict[str, list[Any]] = {"announced": [], "chat": [], "summary": [], "window": []}

    async def announce(req: dict) -> None:
        seen["announced"].append(req)

    async def to_chat(ref: dict, req: dict) -> None:
        seen["chat"].append((ref, req))

    async def summary(ref: dict, text: str, items: list) -> None:
        seen["summary"].append((ref, text, items))

    async def window(payload: dict) -> None:
        seen["window"].append(payload)

    change_gate.announce_request = announce
    change_gate.post_request_to_chat = to_chat
    change_gate.post_summary_to_chat = summary
    change_gate.notify_window = window
    yield {"seen": seen, "ws": str(tmp_path / "ws"), "db": db}
    change_gate._reset_for_test()
    change_gate._set_audit_for_test(None)
    user_commands._reset_for_test()
    agent_messaging._reset_for_test()


def _actor(pane: str, ws: str) -> dict[str, Any]:
    return {"kind": "pane", "pane_id": pane, "pane_name": pane, "workspace": ws}


def _applier(log: list):
    async def apply(items: list[dict]) -> list[dict]:
        log.extend(i["id"] for i in items)
        return [{"id": i["id"], "ok": True, "before": {"x": 1}, "after": None} for i in items]
    return apply


TG = {"channel": "telegram", "chat_id": "42", "lang": "zh-TW"}


# ── receipts ────────────────────────────────────────────────────────────────


def test_receipt_verifies_only_for_its_pane() -> None:
    rid = user_commands.issue("p-1", "telegram", "刪掉", TG)
    assert isinstance(user_commands.verify(rid, "p-1"), user_commands.Receipt)
    wrong = user_commands.verify(rid, "p-2")
    assert isinstance(wrong, user_commands.Refusal) and wrong.reason == user_commands.WRONG_PANE


def test_forged_and_unknown_receipts_are_refused() -> None:
    for fake in ("", "nope", "uc_" + "A" * 22):
        out = user_commands.verify(fake, "p-1")
        assert isinstance(out, user_commands.Refusal) and out.reason == user_commands.UNKNOWN


def test_receipt_expires_after_thirty_minutes(monkeypatch) -> None:
    now = [1000.0]
    monkeypatch.setattr(user_commands, "_now", lambda: now[0])
    rid = user_commands.issue("p-1", "local", "go")
    now[0] += user_commands.RECEIPT_TTL_S + 1
    out = user_commands.verify(rid, "p-1")
    assert isinstance(out, user_commands.Refusal) and out.reason in (user_commands.EXPIRED, user_commands.UNKNOWN)


def test_relay_allows_three_hops_then_refuses() -> None:
    rid = user_commands.issue("p-1", "telegram", "核准", TG)
    hop1 = user_commands.relay(rid, "p-1", "p-2")
    hop2 = user_commands.relay(hop1.receipt_id, "p-2", "p-3")
    hop3 = user_commands.relay(hop2.receipt_id, "p-3", "p-4")
    assert hop3.hops == 3 and hop3.chain == ("p-1", "p-2", "p-3", "p-4") and hop3.root_id == rid
    assert isinstance(user_commands.verify(hop3.receipt_id, "p-4"), user_commands.Receipt)
    hop4 = user_commands.relay(hop3.receipt_id, "p-4", "p-5")
    assert isinstance(hop4, user_commands.Refusal) and hop4.reason == user_commands.TOO_MANY_HOPS


def test_relay_needs_the_sender_to_hold_the_receipt() -> None:
    rid = user_commands.issue("p-1", "telegram", "核准", TG)
    out = user_commands.relay(rid, "p-2", "p-3")
    assert isinstance(out, user_commands.Refusal) and out.reason == user_commands.WRONG_PANE


def test_relayed_receipt_expires_with_its_root(monkeypatch) -> None:
    now = [1000.0]
    monkeypatch.setattr(user_commands, "_now", lambda: now[0])
    rid = user_commands.issue("p-1", "telegram", "核准", TG)
    now[0] += 20 * 60
    hop = user_commands.relay(rid, "p-1", "p-2")
    now[0] += 11 * 60
    assert isinstance(user_commands.verify(hop.receipt_id, "p-2"), user_commands.Refusal)


# ── the gate ────────────────────────────────────────────────────────────────


async def test_valid_receipt_executes_and_audits(gate) -> None:
    applied: list = []
    rid = user_commands.issue("p-1", "telegram", "把重複的排程刪掉", TG)
    targets = [{"id": f"j{i}", "label": f"job {i}"} for i in range(8)]
    out = await change_gate.run(_actor("p-1", gate["ws"]), "scheduler.remove", "delete 8 jobs",
                                targets, gate["ws"], rid, _applier(applied))
    assert out["status"] == "executed" and applied == [t["id"] for t in targets]
    rows = change_gate.audit().recent()
    assert len(rows) == 8 and all(r["instruction"]["text"] == "把重複的排程刪掉" for r in rows)
    assert gate["seen"]["announced"] == []
    await change_gate.flush_all_summaries()
    (ref, text, items), = gate["seen"]["summary"]
    assert ref == TG and len(items) == 8 and all(f"job {i}" in text for i in range(8))


async def test_one_instruction_deletes_any_number_of_schedules(gate) -> None:
    applied: list = []
    rid = user_commands.issue("p-1", "telegram", "把重複的排程都刪掉", TG)
    targets = [{"id": f"j{i}", "label": f"job {i}"} for i in range(30)]
    out = await change_gate.run(_actor("p-1", gate["ws"]), "scheduler.remove", "delete 30 jobs",
                                targets[:25], gate["ws"], rid, _applier(applied))
    assert out["status"] == "executed", out
    out = await change_gate.run(_actor("p-1", gate["ws"]), "scheduler.remove", "delete 5 more",
                                targets[25:], gate["ws"], rid, _applier(applied))
    assert out["status"] == "executed" and applied == [t["id"] for t in targets], out
    assert gate["seen"]["announced"] == []


IRREVERSIBLE_DELETES = ["channel_bot.remove", "pairing.remove", "developer_member.remove", "plugin.remove",
                    "plugin.purge", "share.purge", "plan_note.delete", "plan_todo.delete"]


@pytest.mark.parametrize("kind", IRREVERSIBLE_DELETES)
async def test_a_delete_that_cannot_be_undone_asks_even_with_a_receipt(gate, kind) -> None:
    from agent_team_backend import change_gate_text

    assert kind in change_gate_text.IRREVERSIBLE_DELETES

    applied: list = []
    rid = user_commands.issue("p-1", "telegram", "刪掉", TG)
    out = await change_gate.run(_actor("p-1", gate["ws"]), kind, "x", [{"id": "t1", "label": "thing one"}],
                                gate["ws"], rid, _applier(applied))
    assert out["status"] == "pending_confirmation" and applied == [], out
    await change_gate.cards_sent()
    (ref, req), = gate["seen"]["chat"]
    assert ref["chat_id"] == "42"
    zh, en = change_gate_text.card_text(req, "zh-TW"), change_gate_text.card_text(req, "en")
    assert "刪了就不能復原。" in zh and "thing one" in zh
    assert "Once deleted, this can't be undone." in en
    assert "刪了就不能復原。" in change_gate_text.window_card(req, "zh-TW")["notes"]


async def test_a_plan_delete_says_the_trash_and_still_asks_with_a_receipt(gate) -> None:
    from agent_team_backend import change_gate_text

    assert "plan.delete" not in change_gate_text.IRREVERSIBLE_DELETES
    applied: list = []
    rid = user_commands.issue("p-1", "telegram", "刪掉", TG)
    out = await change_gate.run(_actor("p-1", gate["ws"]), "plan.delete", "x", [{"id": "t1", "label": "Plan A"}],
                                gate["ws"], rid, _applier(applied))
    assert out["status"] == "pending_confirmation" and applied == [], out
    req = gate["seen"]["announced"][-1]
    zh, en = change_gate_text.card_text(req, "zh-TW"), change_gate_text.card_text(req, "en")
    assert "移至垃圾桶" in zh and "不能復原" not in zh
    assert "to the Trash" in en and "can't be undone" not in en
    assert change_gate_text.summary_text({"kind": "plan.delete", "items": [{"id": "t1", "label": "Plan A"}]},
                                         "zh-TW").startswith("已將計畫移至垃圾桶")


async def test_a_schedule_delete_tells_it_can_be_restored_not_that_it_cannot(gate) -> None:
    from agent_team_backend import change_gate_text

    out = await change_gate.run(_actor("p-1", gate["ws"]), "scheduler.remove", "x",
                                [{"id": "j1", "label": "job 1"}], gate["ws"], "", _applier([]))
    assert out["status"] == "pending_confirmation"
    text = change_gate_text.card_text(gate["seen"]["announced"][-1], "zh-TW")
    assert "不能復原" not in text


@pytest.mark.parametrize("case", ["forged", "other-pane", "expired", "none"])
async def test_receipts_that_do_not_hold_become_requests(gate, monkeypatch, case) -> None:
    applied: list = []
    rid = ""
    if case == "forged":
        rid = "uc_forgedforgedforgedforged"
    elif case == "other-pane":
        rid = user_commands.issue("p-2", "telegram", "刪掉", TG)
    elif case == "expired":
        now = [1000.0]
        monkeypatch.setattr(user_commands, "_now", lambda: now[0])
        rid = user_commands.issue("p-1", "telegram", "刪掉", TG)
        now[0] += user_commands.RECEIPT_TTL_S + 5
    out = await change_gate.run(_actor("p-1", gate["ws"]), "scheduler.remove", "delete",
                                [{"id": "j1", "label": "job 1"}], gate["ws"], rid, _applier(applied))
    assert out["status"] == "pending_confirmation" and out["request_id"]
    assert applied == [] and change_gate.audit().recent() == []
    assert gate["seen"]["announced"][-1]["status"] == "pending"


@pytest.mark.parametrize("kind", ["pairing.allow", "device.trust", "credential.update", "password.set",
                                  "key.rotate", "app_lock.disable", "sync.enable",
                                  "bot_credential.set"])
async def test_trust_kinds_are_refused_even_with_a_receipt(gate, kind) -> None:
    applied: list = []
    rid = user_commands.issue("p-1", "local", "do it")
    out = await change_gate.run(_actor("p-1", gate["ws"]), kind, "x", [{"id": "t"}], gate["ws"], rid,
                                _applier(applied))
    assert out["ok"] is False and out["code"] == "CHANGE_REFUSED" and applied == []
    assert gate["seen"]["announced"] == []


WIDENING_KINDS = ["webhook.unattended_on", "webhook.create_unguarded", "plugin.network_off",
                  "plugin.notify_agents_on"]


@pytest.mark.parametrize("kind", WIDENING_KINDS)
@pytest.mark.parametrize("source", ["telegram", "local"])
async def test_a_trust_widening_kind_runs_with_a_receipt(gate, kind, source) -> None:
    """What lowers a protection under Guard's master switch is refused for a
    chat's instruction, as switching Guard off is; typed here, it runs."""
    applied: list = []
    rid = user_commands.issue("p-1", source, "do it", TG if source == "telegram" else None)
    out = await change_gate.run(_actor("p-1", gate["ws"]), kind, "x", [{"id": "t"}], gate["ws"], rid,
                                _applier(applied))
    if source == "telegram" and kind in change_gate.WINDOW_ONLY_KINDS:
        assert out["code"] == "CHANGE_REFUSED" and applied == [], out
    else:
        assert out["status"] == "executed" and applied == ["t"], out


@pytest.mark.parametrize("kind", WIDENING_KINDS)
async def test_a_trust_widening_kind_is_confirmed_by_a_chat_button(gate, kind) -> None:
    applied: list = []
    out = await change_gate.run(_actor("p-1", gate["ws"]), kind, "x", [{"id": "t"}], gate["ws"], "",
                                _applier(applied))
    assert out["status"] == "pending_confirmation" and applied == []
    approve = await _chat_approve_button(out["request_id"])
    pressed = await change_gate.decide_by_button(approve, presser_is_allowed=True,
                                                 pressed_in=TG)
    assert pressed.get("status") == "completed" and applied == ["t"], pressed


@pytest.mark.parametrize("kind", ["mcp_server.command", "share.import_command"])
async def test_a_command_that_runs_here_is_an_ordinary_change(gate, kind) -> None:
    applied: list = []
    rid = user_commands.issue("p-1", "telegram", "加這個 MCP 伺服器", TG)
    out = await change_gate.run(_actor("p-1", gate["ws"]), kind, "x", [{"id": "t"}], gate["ws"],
                                rid, _applier(applied))
    assert out["status"] == "executed" and applied == ["t"]
    out = await change_gate.run(_actor("p-1", gate["ws"]), kind, "x", [{"id": "u"}], gate["ws"], "",
                                _applier(applied))
    assert out["status"] == "pending_confirmation"
    approve = await _chat_approve_button(out["request_id"])
    pressed = await change_gate.decide_by_button(approve, presser_is_allowed=True,
                                                 pressed_in=TG)
    assert pressed.get("status") == "completed" and applied == ["t", "u"], pressed


async def test_the_narrowing_direction_of_a_webhook_is_not_a_trust_kind(gate) -> None:
    applied: list = []
    rid = user_commands.issue("p-1", "local", "do it")
    out = await change_gate.run(_actor("p-1", gate["ws"]), "webhook.attended", "x", [{"id": "t"}], gate["ws"],
                                rid, _applier(applied))
    assert out["status"] == "executed" and applied == ["t"]


async def test_cross_workspace_change_asks(gate) -> None:
    applied: list = []
    rid = user_commands.issue("p-1", "local", "改")
    out = await change_gate.run(_actor("p-1", gate["ws"]), "scheduler.update", "x",
                                [{"id": "j", "workspace": "/elsewhere"}], gate["ws"], rid, _applier(applied))
    assert out["status"] == "pending_confirmation" and applied == []


async def test_user_ticks_items_and_only_those_apply(gate) -> None:
    applied: list = []
    out = await change_gate.run(_actor("p-1", gate["ws"]), "scheduler.remove", "x",
                                [{"id": "a"}, {"id": "b"}, {"id": "c"}], gate["ws"], "", _applier(applied))
    done = await change_gate.decide(out["request_id"], True, ["a", "c"])
    assert done["status"] == "completed" and applied == ["a", "c"]
    assert {r["target_id"]: r["status"] for r in change_gate.audit().recent()} == {
        "a": "confirmed", "b": "rejected", "c": "confirmed"}
    again = await change_gate.decide(out["request_id"], True)
    assert again["ok"] is False and again["error_code"] == "not-pending"


async def test_rejected_request_changes_nothing(gate) -> None:
    applied: list = []
    out = await change_gate.run(_actor("p-1", gate["ws"]), "plan.approve", "x", [{"id": "plan"}],
                                gate["ws"], "", _applier(applied))
    assert (await change_gate.decide(out["request_id"], False))["status"] == "rejected"
    assert applied == [] and (await change_gate.wait(out["request_id"], 0))["status"] == "rejected"


async def test_chat_button_is_single_use_and_allowlist_only(gate) -> None:
    applied: list = []
    rid = user_commands.issue("p-1", "telegram", "刪", TG)
    out = await change_gate.run(_actor("p-1", gate["ws"]), "plan.delete", "x",
                                [{"id": f"a{i}"} for i in range(21)], gate["ws"], rid, _applier(applied))
    await change_gate.cards_sent()  # the card goes out in the background
    buttons = gate["seen"]["chat"][-1][1]["buttons"]
    approve = next(t for t, d in buttons.items() if d == "approve")
    stranger = await change_gate.decide_by_button(approve, presser_is_allowed=False, pressed_in=TG)
    assert stranger["error_code"] == "not-allowed" and applied == []
    first = await change_gate.decide_by_button(approve, presser_is_allowed=True, pressed_in=TG)
    assert first["status"] == "completed" and len(applied) == 21
    second = await change_gate.decide_by_button(approve, presser_is_allowed=True, pressed_in=TG)
    assert second["error_code"] == "spent" and len(applied) == 21
    assert out["status"] == "pending_confirmation"


async def _handed_on(gate, key: str, where: str, kind: str = "plugin.remove") -> None:
    """A plugin's removal, approved on its card (``typed``: asked for in the pane) and handed to a main window."""
    async def apply(items: list[dict]) -> list[dict]:
        change_gate.defer(key, "acme.a")
        return [{"id": "acme.a", "ok": True, "deferred": key}]

    out = await change_gate.run(_actor("p-1", gate["ws"]), kind, "x",
                                [{"id": "acme.a", "label": "Notes"}], gate["ws"],
                                user_commands.issue("p-1", "local", "remove it") if where == "typed" else "", apply)
    button = await _chat_approve_button(out["request_id"])
    pressed = (await change_gate.decide_by_button(button, presser_is_allowed=True, pressed_in=TG) if where in ("chat", "typed")
               else await change_gate.decide(out["request_id"], True, decided_by=where))
    assert pressed["status"] == "completed"


@pytest.mark.parametrize(("where", "told"), [("chat", 1), ("typed", 1), ("desktop", 0), ("mobile:ph-1", 0)])
async def test_a_removal_that_failed_later_is_told_in_the_chat_its_card_was_pressed_in(gate, where, told) -> None:
    await _handed_on(gate, "plugin:one", where)
    await change_gate.finish_deferred("plugin:one", "failed", "no")
    await change_gate.finish_deferred("plugin:one", "failed", "no")  # reported again: not told again
    await change_gate.flush_all_summaries()
    said = gate["seen"]["summary"]
    assert len(said) == told
    assert all(ref["chat_id"] == "42" and "Notes" in text for ref, text, _items in said)


@pytest.mark.parametrize("kind", ["plugin.install", "plugin.update", "plugin.remove", "plugin.purge"])
async def test_one_that_went_well_is_not_told_there_again(gate, kind) -> None:
    await _handed_on(gate, "plugin:one", "chat", kind)
    await change_gate.finish_deferred("plugin:one", "completed")
    await change_gate.flush_all_summaries()
    assert gate["seen"]["summary"] == []


async def test_so_is_the_report_that_corrects_it(gate) -> None:
    await _handed_on(gate, "plugin:one", "chat")
    await change_gate.finish_deferred("plugin:one", "completed", recovered=True)
    await change_gate.finish_deferred("plugin:one", "failed", "no", late=True)
    (ref, text, _items), = gate["seen"]["summary"]
    assert ref["chat_id"] == "42" and "Notes" in text


@pytest.mark.parametrize(("kind", "off", "says"), [
    ("plugin.purge", True, True), ("plugin.purge", False, False), ("plugin.install", True, False)])
async def test_a_correction_says_what_cannot_be_undone(gate, monkeypatch, kind: str, off: bool, says: bool) -> None:
    await _handed_on(gate, "plugin:one", "chat", kind)

    async def is_off() -> bool:
        return off

    monkeypatch.setattr(change_gate.guard_off, "is_off", is_off)
    await change_gate.finish_deferred("plugin:one", "failed", "no", recovered=True)
    await change_gate.finish_deferred("plugin:one", "completed", late=True)
    texts = [text.splitlines() for _ref, text, _items in gate["seen"]["summary"]]
    assert [bool({"不能復原", "Can't be undone"} & set(lines)) for lines in texts] == [False, says]


async def test_summary_without_a_chat_goes_to_the_window(gate) -> None:
    rid = user_commands.issue("p-1", "local", "暫停它")
    await change_gate.run(_actor("p-1", gate["ws"]), "scheduler.disable", "x", [{"id": "j", "label": "nightly"}],
                          gate["ws"], rid, _applier([]))
    await change_gate.flush_all_summaries()
    note = gate["seen"]["window"][-1]
    assert note["items"] == [{"id": "j", "label": "nightly"}]
    assert note["instruction"] == "暫停它" and note["source"] == "local"


async def test_window_summary_carries_the_chat_summary_text(gate, monkeypatch) -> None:
    from agent_team_backend import app as app_module
    from agent_team_backend import change_gate_ws
    from agent_team_backend.change_gate_text import summary_text

    sent: list[dict] = []

    async def broadcast_main_windows(event: dict) -> None:
        sent.append(event)

    monkeypatch.setattr(app_module, "broadcast_main_windows", broadcast_main_windows)
    for hook in ("announce_request", "post_request_to_chat", "post_summary_to_chat", "notify_window",
                 "find_user_chat"):
        monkeypatch.setattr(change_gate, hook, getattr(change_gate, hook))
    change_gate_ws.install()
    rid = user_commands.issue("p-1", "local", "暫停它")
    await change_gate.run(_actor("p-1", gate["ws"]), "scheduler.disable", "x", [{"id": "j", "label": "nightly"}],
                          gate["ws"], rid, _applier([]))
    await change_gate.flush_all_summaries()
    (event,) = [e for e in sent if e.get("type") == change_gate.EXECUTED_EVENT]
    payload = event["payload"]
    bare = {k: v for k, v in payload.items() if k not in ("text",)}
    every = {lang: summary_text(bare, lang) for lang in prompt_skills.LANGUAGES}
    assert payload["text"] == {**every, "en": every["en-US"]}
    assert payload["text"]["zh-TW"] == summary_text(bare, "zh-TW") and payload["text"]["en"] == summary_text(bare, "en")
    assert payload["text"]["en"] and "disclose" not in payload


def test_window_text_keeps_the_lines_a_reload_gave() -> None:
    from agent_team_backend import change_gate_ws
    from agent_team_backend.change_gate_text import summary_text

    payload = {"kind": "plugin_dev.reload", "pane_name": "lead", "count": 1,
               "items": [{"id": "dev.tool", "label": "devtool 0.0.1",
                          "detail": {"new_permissions": True, "capabilities": [], "untrusted": True}}]}
    text = change_gate_ws.with_text(payload)["text"]
    every = {lang: summary_text(payload, lang) for lang in prompt_skills.LANGUAGES}
    assert text == {**every, "en": every["en-US"]}
    assert text["zh-TW"] == summary_text(payload, "zh-TW") and text["en"] == summary_text(payload, "en")
    assert "這次重新載入給了它新的權限：" in text["zh-TW"] and "This reload gave it new permissions:" in text["en"]
    assert "Navide has not trusted it yet." in text["en"]


async def test_local_instruction_in_a_chat_bound_pane_reaches_chat_and_window(gate) -> None:
    rid = user_commands.issue("p-1", "local", "暫停它", TG)
    await change_gate.run(_actor("p-1", gate["ws"]), "scheduler.disable", "x", [{"id": "j", "label": "nightly"}],
                          gate["ws"], rid, _applier([]))
    await change_gate.flush_all_summaries()
    assert [ref for ref, _text, _items in gate["seen"]["summary"]] == [TG]
    (note,) = gate["seen"]["window"]
    assert note["source"] == "local" and note["items"] == [{"id": "j", "label": "nightly"}]


async def test_a_failing_chat_summary_still_reaches_the_window(gate, monkeypatch) -> None:
    async def broken_chat(*_args) -> None:
        raise RuntimeError("chat down")

    monkeypatch.setattr(change_gate, "post_summary_to_chat", broken_chat)
    rid = user_commands.issue("p-1", "local", "暫停它", TG)
    await change_gate.run(_actor("p-1", gate["ws"]), "scheduler.disable", "x", [{"id": "j", "label": "nightly"}],
                          gate["ws"], rid, _applier([]))
    await change_gate.flush_all_summaries()
    (note,) = gate["seen"]["window"]
    assert note["source"] == "local" and note["items"] == [{"id": "j", "label": "nightly"}]


async def test_chat_instruction_summary_goes_to_the_chat_only(gate) -> None:
    rid = user_commands.issue("p-1", "telegram", "暫停它", TG)
    await change_gate.run(_actor("p-1", gate["ws"]), "scheduler.disable", "x", [{"id": "j", "label": "nightly"}],
                          gate["ws"], rid, _applier([]))
    await change_gate.flush_all_summaries()
    assert len(gate["seen"]["summary"]) == 1 and gate["seen"]["window"] == []


def test_local_means_the_last_line_typed_into_this_pane() -> None:
    user_commands.issue_local("p-1", "刪掉那些排程")
    got = user_commands.verify("local", "p-1")
    assert isinstance(got, user_commands.Receipt) and got.text == "刪掉那些排程" and got.source == "local"
    assert isinstance(user_commands.verify("local", "p-2"), user_commands.Refusal)


def test_anything_put_into_the_pane_voids_local() -> None:
    user_commands.issue_local("p-1", "刪掉")
    user_commands.forget_local("p-1")
    assert isinstance(user_commands.verify("local", "p-1"), user_commands.Refusal)


async def test_unknown_workspace_asks_instead_of_executing(gate) -> None:
    applied: list = []
    rid = user_commands.issue("p-1", "local", "改")
    out = await change_gate.run({"kind": "pane", "pane_id": "p-1"}, "scheduler.update", "x",
                                [{"id": "j"}], gate["ws"], rid, _applier(applied))
    assert out["status"] == "pending_confirmation" and applied == []
    out = await change_gate.run(_actor("p-1", gate["ws"]), "scheduler.update", "x", [{"id": "j"}], "", rid,
                                _applier(applied))
    assert out["status"] == "pending_confirmation" and applied == []


# ── requests mirrored from an older registry (gate_bridge, P5) ─────────────


async def test_a_mirrored_request_is_not_shown_in_the_window(gate) -> None:
    rid = user_commands.issue("p-1", "telegram", "刪", TG)
    out = await change_gate.run(_actor("p-1", gate["ws"]), "plan.delete", "x",
                                [{"id": f"a{i}"} for i in range(21)], gate["ws"], rid, _applier([]), window=False)
    assert out["status"] == "pending_confirmation"
    await change_gate.cards_sent()  # the card goes out in the background
    assert gate["seen"]["announced"] == [] and len(gate["seen"]["chat"]) == 1
    from agent_team_backend import change_gate_ws

    sent: list = []

    class _Session:
        async def send_json(self, msg: dict) -> None:
            sent.append(msg)

    import agent_team_backend.app as app_module

    orig = app_module.is_main_window
    app_module.is_main_window = lambda s: True
    try:
        await change_gate_ws.ws_request_list(_Session(), "m1", "change_gate.request.list", {})
    finally:
        app_module.is_main_window = orig
    assert sent[-1]["payload"]["requests"] == []


async def test_settle_ends_a_pending_request_and_spends_its_buttons(gate) -> None:
    applied: list = []
    rid = user_commands.issue("p-1", "telegram", "刪", TG)
    out = await change_gate.run(_actor("p-1", gate["ws"]), "plan.delete", "x",
                                [{"id": f"a{i}"} for i in range(21)], gate["ws"], rid, _applier(applied), window=False)
    await change_gate.cards_sent()  # the card goes out in the background
    buttons = gate["seen"]["chat"][-1][1]["buttons"]
    assert await change_gate.settle(out["request_id"], "completed") is True
    assert await change_gate.settle(out["request_id"], "rejected") is False
    approve = next(t for t, d in buttons.items() if d == "approve")
    assert (await change_gate.decide_by_button(approve, presser_is_allowed=True, pressed_in=TG))["error_code"] == "spent"
    assert applied == [] and change_gate.requests.get(out["request_id"]).status == "completed"
    assert {r["status"] for r in change_gate.audit().recent()} == {"confirmed"}


async def test_turning_a_request_down_runs_on_reject(gate) -> None:
    called: list = []

    async def on_reject() -> None:
        called.append(True)

    out = await change_gate.run(_actor("p-1", gate["ws"]), "scheduler.update", "x", [{"id": "j"}], gate["ws"], "",
                                _applier([]), window=False, on_reject=on_reject)
    assert (await change_gate.decide(out["request_id"], False))["status"] == "rejected" and called == [True]


async def test_a_notice_first_kind_tells_the_chat_before_it_runs(gate) -> None:
    order: list = []
    rid = user_commands.issue("p-1", "telegram", "把這個 bot 刪掉", TG)

    async def summary(ref: dict, text: str, items: list) -> None:
        order.append(("summary", text))

    async def apply(items: list[dict]) -> list[dict]:
        order.append(("apply", items[0]["id"]))
        return [{"id": i["id"], "ok": True} for i in items]

    change_gate.post_summary_to_chat = summary
    out = await change_gate.run(_actor("p-1", gate["ws"]), "channel_bot.remove", "",
                                [{"id": "telegram/default", "label": "Helper (telegram)"}], gate["ws"], rid, apply)
    # It cannot be undone, so it is asked even with the instruction; once allowed, the chat hears first.
    assert out["status"] == "pending_confirmation" and order == []
    assert (await change_gate.decide(out["request_id"], True))["status"] == "completed"
    await change_gate.flush_all_summaries()
    assert [step for step, _ in order] == ["summary", "apply"]
    assert "Helper (telegram)" in order[0][1] and "斷線" in order[0][1]


async def test_a_pending_route_approved_before_its_area_request_never_runs_directly(gate) -> None:
    from agent_team_backend import gate_bridge

    gate_bridge._reset_for_test()
    direct: list = []
    via: list = []

    async def via_area(area_id: str, items: list[dict]) -> list[dict]:
        via.append(area_id)
        return [{"id": i["id"], "ok": True} for i in items]

    async def reject_area(area_id: str) -> None:
        return None

    rid = user_commands.issue("p-1", "telegram", "刪", TG)
    routed = await gate_bridge.route(_actor("p-1", gate["ws"]), "plan.delete", "x",
                                     [{"id": f"a{i}"} for i in range(21)], gate["ws"], rid, area="plugins",
                                     direct=_applier(direct), via_area=via_area, reject_area=reject_area)
    assert routed is not None and routed.answer is None and routed.gate_id
    # Approved in the chat before the area filed (or after it failed to file) its own request.
    out = await change_gate.decide(routed.gate_id, True)
    assert direct == [] and via == []
    assert out["ok"] is False or not all(r.get("ok") for r in out.get("results") or [{}])


async def test_a_card_decided_before_it_goes_out_is_not_sent(gate) -> None:
    async def _noop_apply(items):
        return [{"id": i["id"], "ok": True} for i in items]

    d = await change_gate.authorize(_actor("p1", gate["ws"]), "scheduler.remove", "", [{"id": "j1"}], gate["ws"],
                                    apply=_noop_apply, chat_ref=TG)
    # Decided in the window before the background send ran.
    assert change_gate.requests.claim(d.request_id) is not None
    await change_gate.cards_sent()
    assert gate["seen"]["chat"] == []


# ── changes only a press on the card carries out ───────────────────────────


async def test_a_button_only_change_asks_even_with_a_valid_instruction(gate) -> None:
    for kind in ("pairing.approve", "channel.bind_group", "channel.bind_new_chat"):
        applied: list[str] = []

        async def apply(items, applied=applied):
            applied.extend(i["id"] for i in items)
            return [{"id": i["id"], "ok": True} for i in items]

        rid = user_commands.issue("p1", "telegram", "let them in", TG)
        d = await change_gate.authorize(_actor("p1", gate["ws"]), kind, "", [{"id": "a"}], gate["ws"], rid,
                                        apply=apply)
        assert d.decision == "request", kind
        assert applied == [] and change_gate.requests.get(d.request_id).status == "pending"
        assert change_gate.requests.get(d.request_id).public()["button_only"] is True


async def test_the_other_trust_changes_are_still_refused(gate) -> None:
    for kind in ("pairing.allow", "credential.set", "password.set", "key.rotate", "app_lock.set",
                 "bot_credential.set"):
        rid = user_commands.issue("p1", "telegram", "do it", TG)
        d = await change_gate.authorize(_actor("p1", gate["ws"]), kind, "", [{"id": "a"}], gate["ws"], rid)
        assert d.decision == "refuse", kind


async def test_a_button_answers_only_from_the_chat_its_card_went_to(gate) -> None:
    async def apply(items):
        return [{"id": i["id"], "ok": True} for i in items]

    d = await change_gate.authorize(_actor("p1", gate["ws"]), "scheduler.remove", "", [{"id": "j1"}], gate["ws"],
                                    apply=apply, chat_ref=TG)
    await change_gate.cards_sent()
    token = next(t for t, v in change_gate.requests.get(d.request_id).button_tokens.items() if v == "approve")
    elsewhere = {**TG, "chat_id": "43"}
    out = await change_gate.decide_by_button(token, presser_is_allowed=True, pressed_in=elsewhere)
    assert out["error_code"] == "wrong-chat" and change_gate.requests.get(d.request_id).status == "pending"
    # A press from no chat at all answers no card either.
    out = await change_gate.decide_by_button(token, presser_is_allowed=True, pressed_in=None)
    assert out["error_code"] == "wrong-chat"
    out = await change_gate.decide_by_button(token, presser_is_allowed=True, pressed_in=TG)
    assert out["ok"] and out["status"] == "completed"


# ── another machine's pairing and trust cards go to a direct chat only ─────


DM_DEVICE_KINDS = ("device.approve_access", "device.confirm_pairing", "device.unpair", "device.rebuild_trust")
GROUP = {"channel": "telegram", "chat_id": "-100", "lang": "zh-TW"}


@pytest.mark.parametrize("kind", DM_DEVICE_KINDS)
async def test_a_device_trust_card_asked_from_a_group_goes_to_a_direct_chat(gate, kind) -> None:
    asked: list[Any] = []

    async def user_chat(actor, prefer):
        asked.append(prefer)
        return TG

    change_gate.find_user_chat = user_chat
    await change_gate.authorize(_actor("p-1", gate["ws"]), kind, "", [{"id": "a"}], gate["ws"], chat_ref=GROUP)
    await change_gate.cards_sent()
    assert asked == [GROUP]  # the group is only a preference, kept when it is direct
    assert [ref["chat_id"] for ref, _ in gate["seen"]["chat"]] == ["42"]


@pytest.mark.parametrize("kind", DM_DEVICE_KINDS)
async def test_a_device_trust_card_with_no_direct_chat_is_on_the_desktop_only(gate, kind) -> None:
    async def user_chat(actor, prefer):
        return None

    change_gate.find_user_chat = user_chat
    d = await change_gate.authorize(_actor("p-1", gate["ws"]), kind, "", [{"id": "a"}], gate["ws"], chat_ref=GROUP)
    await change_gate.cards_sent()
    assert gate["seen"]["chat"] == []
    assert [r["request_id"] for r in gate["seen"]["announced"]] == [d.request_id]


@pytest.mark.parametrize("kind", ["device.block", "device.unblock", "device.defer"])
async def test_the_other_device_cards_still_go_where_they_were_asked(gate, kind) -> None:
    async def user_chat(actor, prefer):
        raise AssertionError("not looked for")

    change_gate.find_user_chat = user_chat
    await change_gate.authorize(_actor("p-1", gate["ws"]), kind, "", [{"id": "a"}], gate["ws"], chat_ref=GROUP)
    await change_gate.cards_sent()
    assert [ref["chat_id"] for ref, _ in gate["seen"]["chat"]] == ["-100"]


async def _chat_approve_button(request_id: str) -> str:
    """The approve button of the request's card in a chat. A request with no
    instruction behind it has no chat yet; it is sent there as the chat's
    "resend" sends a waiting card."""
    rec = change_gate.requests.get(request_id)
    rec.chat_ref = {"channel": "telegram", "chat_id": "42"}
    assert await change_gate.resend_in_chat(lambda ref: ref is rec.chat_ref) >= 1
    await change_gate.cards_sent()
    return next(t for t, d in rec.button_tokens.items() if d == "approve")


def test_the_permission_bypass_and_guard_loosening_are_ordinary_kinds() -> None:
    # Whether they are allowed is Guard's call and the user's press on the
    # card, not a refusal before the card.
    assert not change_gate.is_trust_kind("yolo.enable")
    assert not change_gate.is_trust_kind("guard_allow.add_pattern")
    for kind in ("credential.update", "password.set", "key.rotate", "app_lock.disable", "bot_credential.set"):
        assert change_gate.is_trust_kind(kind)


# ── what a press is answered with when the change did not go through ─────────


@pytest.mark.parametrize("lang", ["zh-TW", "en"])
def test_a_failure_the_user_can_act_on_says_why(lang) -> None:
    from agent_team_backend import change_gate_text

    update = change_gate_text.failure_text("PLUGIN_UPDATE_REQUIRED: raw text", lang, "PLUGIN_UPDATE_REQUIRED")
    off = change_gate_text.failure_text("x", lang, "PLUGIN_TOOL_UNAVAILABLE")
    assert update != change_gate_text.s("not_applied", lang) and "raw text" not in update
    assert ("Navide 外掛「Plans」" if lang == "zh-TW" else "Navide plugin Plans") in update
    assert off != update and off != change_gate_text.s("not_applied", lang)
    # Any other error is still told only as not applied, never in its own words.
    assert change_gate_text.failure_text("boom", lang, "SOMETHING_ELSE") == change_gate_text.s("not_applied", lang)
    assert change_gate_text.failure_text("boom", lang) == change_gate_text.s("not_applied", lang)


@pytest.mark.parametrize("lang", ["zh-TW", "en"])
def test_a_press_is_answered_with_the_reason(lang) -> None:
    from agent_team_backend import change_gate_text

    why = change_gate_text.failure_text("", lang, "PLUGIN_UPDATE_REQUIRED")
    failed = {"ok": True, "status": "completed",
              "results": [{"id": "a", "ok": False, "error": "PLUGIN_UPDATE_REQUIRED: x",
                           "error_code": "PLUGIN_UPDATE_REQUIRED"}]}
    assert change_gate_text.result_text(failed, lang) == why
    crashed = {"ok": False, "error_code": "apply-failed", "error": "x", "reason_code": "PLUGIN_UPDATE_REQUIRED"}
    assert change_gate_text.result_text(crashed, lang) == why
    assert change_gate_text.result_text({"ok": False, "error_code": "apply-failed", "error": "x"}, lang) == \
        change_gate_text.s("not_applied", lang)


async def test_a_crashed_change_hands_back_its_error_code(gate) -> None:
    from agent_team_backend.fs_service import FsError

    async def crash(_items: list) -> list:
        raise FsError("nope", code="PLUGIN_UPDATE_REQUIRED")

    out = await change_gate.run(_actor("p-1", gate["ws"]), "plan.rename", "x", [{"id": "t1", "label": "A"}],
                                gate["ws"], "", crash)
    decided = await change_gate.decide(out["request_id"], True)
    assert decided["error_code"] == "apply-failed" and decided["reason_code"] == "PLUGIN_UPDATE_REQUIRED", decided


def test_the_chat_and_the_desktop_card_say_the_same() -> None:
    import json
    from pathlib import Path

    from agent_team_backend import change_gate_text

    locales = Path(__file__).resolve().parents[2] / "src/renderer/src/i18n/locales"
    keys = {"PLUGIN_UPDATE_REQUIRED": "reason-plugin-update-required",
            "PLUGIN_TOOL_UNAVAILABLE": "reason-plugin-tool-unavailable"}
    assert set(keys) == change_gate_text.FAILURE_CODES
    for lang, file in (("zh-TW", "zh-TW.json"), ("en", "en-US.json")):
        card = json.loads((locales / file).read_text(encoding="utf-8"))["change-card"]
        for code, key in keys.items():
            assert card[key] == change_gate_text.failure_text("", lang, code)


@pytest.mark.parametrize("lang", ["zh-TW", "en", "ja-JP"])
def test_a_setting_set_to_a_list_still_gets_its_summary(lang: str) -> None:
    """A list value has no carried-out note to look up; the summary is still
    written and the change is not shown as a disclosure."""
    from agent_team_backend import change_gate_text

    payload = {"kind": "setting.set",
               "items": [{"id": "k", "label": "k", "detail": {"setting": "agentTeam.someList", "to": ["a", "b"]}}]}
    assert change_gate_text.summary_text(payload, lang)
    assert change_gate_text.discloses("agentTeam.someList", ["a", "b"]) is False
    assert change_gate_text.discloses("agentTeam.someMap", {"a": 1}) is False


async def test_the_pane_that_asked_is_told_when_its_request_expires(gate, monkeypatch) -> None:
    import asyncio

    told: list[tuple[str, str]] = []

    async def tell(pane_id: str, text: str) -> None:
        told.append((pane_id, text))

    monkeypatch.setattr(change_gate, "REQUEST_TTL_S", 0.05)
    change_gate.notify_requester = tell
    lapsing = await change_gate.run(_actor("p-1", gate["ws"]), "plan.approve", "x", [{"id": "plan"}],
                                    gate["ws"], "", _applier([]))
    decided = await change_gate.run(_actor("p-2", gate["ws"]), "plan.approve", "y", [{"id": "plan"}],
                                    gate["ws"], "", _applier([]))
    await change_gate.decide(decided["request_id"], False)
    await asyncio.sleep(0.3)
    assert [p for p, _ in told] == ["p-1"]
    assert lapsing["request_id"] in told[0][1] and "expired" in told[0][1]


async def test_the_chat_a_card_went_to_is_told_when_nobody_answers_it(gate, monkeypatch) -> None:
    import asyncio

    monkeypatch.setattr(change_gate, "REQUEST_TTL_S", 0.05)

    async def ask(pane: str, label: str, **over: Any) -> str:
        out = await change_gate.run(_actor(pane, gate["ws"]), "scheduler.remove", "x", [{"id": label, "label": label}],
                                    gate["ws"], "", _applier([]), **over)
        return out["request_id"]

    await ask("p-1", "nightly", chat_ref=TG)
    await change_gate.decide(await ask("p-2", "weekly", chat_ref=TG), False)
    await ask("p-3", "monthly")  # its card went to no chat
    busy = change_gate.requests.get(await ask("p-4", "yearly", chat_ref=TG))
    busy.awaiting_outcome = True  # approved there; the computer still carries it out
    # Another device's request: that device asks again, not the user.
    await change_gate.run({"kind": "device", "pane_name": "laptop"}, "device.knock", "x", [{"id": "d"}], "", "",
                          _applier([]), chat_ref=TG)
    await asyncio.sleep(0.3)
    ((ref, text, items),) = gate["seen"]["summary"]
    assert ref == TG and [i["id"] for i in items] == ["nightly"]
    question, said = text.split("\n")
    assert "p-1" in question and said == change_gate_text.s("expired", TG.get("lang", ""))


async def test_a_chat_that_cannot_be_told_does_not_keep_it_from_the_pane(gate, monkeypatch) -> None:
    import asyncio

    told: list[str] = []

    async def tell(pane_id: str, _text: str) -> None:
        told.append(pane_id)

    async def broken_chat(*_args: Any) -> None:
        raise RuntimeError("chat down")

    monkeypatch.setattr(change_gate, "REQUEST_TTL_S", 0.05)
    monkeypatch.setattr(change_gate, "post_summary_to_chat", broken_chat)
    change_gate.notify_requester = tell
    await change_gate.run(_actor("p-1", gate["ws"]), "scheduler.remove", "x", [{"id": "j"}], gate["ws"], "",
                          _applier([]), chat_ref=TG)
    await asyncio.sleep(0.3)
    assert told == ["p-1"]
