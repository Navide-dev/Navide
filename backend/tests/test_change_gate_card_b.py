"""Change cards as scheme B words them: a warning box and buttons named for
what the change does, and the "confirm on your computer" notice for the kinds
only the computer answers (sent to the user's direct chat only, no buttons,
answered by nothing in a chat)."""

from __future__ import annotations

from typing import Any

import pytest

from agent_team_backend import change_gate, change_gate_text as cgt
from tests.gate_hooks_support import gate_hooks  # noqa: F401 — a fixture

DM = {"channel": "telegram", "chat_id": "7", "lang": "zh-TW"}
GROUP = {"channel": "telegram", "chat_id": "-100", "lang": "zh-TW"}


def _req(kind: str, n: int = 1, **detail: Any) -> dict[str, Any]:
    return {"kind": kind, "requester": {"pane_name": "lead"}, "summary": "",
            "items": [{"id": f"i{i}", "label": f"Item {i}", **({"detail": detail} if detail else {})}
                      for i in range(n)]}


@pytest.mark.parametrize(("kind", "tone", "approve", "reject"), [
    ("plugin.network_off", "danger", "取消限制", "保持限制"),
    ("account.delete", "danger", "刪除帳號", "不要刪除"),
    ("channel.remove", "danger", "移除", "不要移除"),
    ("channel_bot.remove", "danger", "移除", "不要移除"),
    ("pairing.approve", "danger", "允許這台裝置", "不要"),
    ("device.approve_access", "danger", "允許這台裝置", "不要"),
    ("device.rebuild_trust", "danger", "允許這台裝置", "不要"),
    ("plugin.web_credential_use", "danger", "允許代填", "不要"),
    ("mcp_server.add", "warn", "新增", "不要"),
    ("guard_allow.rules.add", "warn", "放寬", "不要"),
    ("failover.policy", "warn", "套用", "不要"),
])
def test_each_kind_has_its_warning_and_buttons(kind: str, tone: str, approve: str, reject: str) -> None:
    card = cgt.window_card(_req(kind), "zh-TW")
    assert card["warning"]["tone"] == tone and card["warning"]["text"]
    assert (card["approve_label"], card["reject_label"], card["approve_label_template"]) == (approve, reject, None)


def test_share_revoke_counts_its_links() -> None:
    card = cgt.window_card(_req("share.revoke", 2), "zh-TW")
    assert card["warning"] == {"tone": "danger", "text": "拿到連結的人會立刻打不開，撤銷後無法復原"}
    assert (card["approve_label"], card["reject_label"]) == ("撤銷 2 個連結", "不要撤銷")
    assert card["approve_label_template"] == "撤銷 {n} 個連結"
    assert card["destructive"] is True


def test_web_credential_names_the_site() -> None:
    assert cgt.window_card(_req("plugin.web_credential_use"), "zh-TW")["warning"]["text"] == "會把你存的帳號密碼填進 Item 0"


def test_any_other_kind_keeps_go_ahead_and_dont() -> None:
    card = cgt.window_card(_req("plan.rename"), "zh-TW")
    assert card["warning"] is None
    assert (card["approve_label"], card["reject_label"], card["approve_label_template"]) == ("執行", "不要", None)
    assert card["destructive"] is False


@pytest.mark.parametrize(("risk", "tone"), [("high", "danger"), ("medium", "warn")])
def test_a_plugin_action_confirmation_follows_its_declared_risk(risk: str, tone: str) -> None:
    card = cgt.window_card(_req("plugin.action_confirm", risk=risk, destination="https://x.example/a",
                                text_lines=["Click Save"]), "zh-TW")
    assert card["warning"]["tone"] == tone
    assert card["destination"] == "https://x.example/a"
    assert card["items"][0]["lines"] == ["Item 0", "Click Save"]  # risk and destination are not item lines
    assert (card["approve_label"], card["reject_label"]) == ("允許", "不要")


@pytest.mark.parametrize("risk", ["low", None])
def test_a_low_or_undeclared_risk_has_no_box(risk: str | None) -> None:
    detail = {"text_lines": ["Click Save"], **({"risk": risk} if risk else {})}
    card = cgt.window_card(_req("plugin.action_confirm", **detail), "zh-TW")
    assert card["warning"] is None and card["destination"] is None


def test_requested_by_is_cleaned() -> None:
    req = _req("plan.rename")
    req["requester"]["pane_name"] = "le‮ad\n"
    assert cgt.window_card(req, "zh-TW")["requested_by"] == "le ad 提出"
    req["requester"] = {}
    assert cgt.window_card(req, "en")["requested_by"] == ""


def test_a_plugin_cards_own_warning_moves_into_the_box() -> None:
    req = _req("plugin.update", signature="revoked")
    card = cgt.window_card(req, "zh-TW")
    assert card["warning"] == {"tone": "danger", "text": "這個發布者的簽章已被撤銷，無法確認來源"}
    assert card["lead"] == []
    # The chat card keeps it on its first line, as before, and adds no second one.
    text = cgt.card_text(req, "zh-TW")
    assert text.split("\n")[0].endswith("這個發布者的簽章已被撤銷，無法確認來源") and "安全警告" not in text


def test_the_chat_card_shows_the_warning_line() -> None:
    text = cgt.card_text(_req("account.delete"), "zh-TW")
    assert "🔴 安全警告：會刪除這個帳號和裡面的資料，無法復原" in text
    assert "⚠️ 之後同類動作不會再問你" in cgt.card_text(_req("guard_allow.rules.add"), "zh-TW")


@pytest.mark.parametrize("code", cgt.LOCALES)
def test_new_words_exist_in_every_language(code: str) -> None:
    for kind in ("plugin.network_off", "share.revoke", "mcp_server.add"):
        card = cgt.window_card(_req(kind, 2), code)
        assert card["warning"]["text"] and card["approve_label"] and card["reject_label"]
    assert cgt.s("window_notice_title", code) and cgt.s("window_notice_body", code)


def test_window_card_is_the_same_every_time() -> None:
    req = _req("share.revoke", 3)
    assert cgt.window_card(req, "ja-JP") == cgt.window_card(req, "ja-JP")


# ── the notice for what only the computer answers ──────────────────────────


@pytest.fixture
def notices(gate_hooks, monkeypatch):  # noqa: F811
    sent: list[tuple[dict, dict]] = []

    async def find(actor, prefer):
        assert prefer is None  # never the chat it came from: the user's own direct chat
        return dict(DM)

    async def notice(ref, request):
        sent.append((ref, request))

    monkeypatch.setattr(change_gate, "find_user_chat", find)
    monkeypatch.setattr(change_gate, "post_notice_to_chat", notice)
    return {"sent": sent, "seen": gate_hooks}


def _actor() -> dict[str, Any]:
    return {"kind": "pane", "pane_id": "p-41", "pane_name": "lead", "workspace": "/ws"}


async def _apply(items):
    return [{"id": i["id"], "ok": True} for i in items]


@pytest.mark.parametrize("kind", sorted(change_gate.WINDOW_ONLY_KINDS))
async def test_a_computer_only_card_sends_a_notice_without_buttons(notices, kind: str) -> None:
    out = await change_gate.authorize(_actor(), kind, "x", [{"id": "t1", "label": "thing"}], "/ws", apply=_apply,
                                      chat_ref=GROUP)
    await change_gate.cards_sent()
    [(ref, request)] = notices["sent"]
    assert ref == DM and request["kind"] == kind
    assert notices["seen"]["chat"] == []  # no card, no buttons, never the group
    rec = change_gate.requests.get(out.request_id)
    assert rec.chat_ref is None and rec.button_tokens == {}
    # Nothing in a chat answers it: no resend, no /pending.
    assert await change_gate.resend_in_chat(lambda r: True) == 0
    assert await change_gate.resend_all_to(dict(DM)) == 0


async def test_a_button_never_decides_a_computer_only_card(notices) -> None:
    out = await change_gate.authorize(_actor(), "plugin.network_off", "x", [{"id": "t1"}], "/ws", apply=_apply)
    rec = change_gate.requests.get(out.request_id)
    rec.button_tokens = {"tok": "approve"}  # as if a card had reached a chat
    rec.chat_ref = dict(DM)
    pressed = await change_gate.decide_by_button("tok", presser_is_allowed=True, pressed_in=dict(DM))
    assert pressed["error_code"] == "window-only"
    assert change_gate.requests.get(out.request_id).status == "pending"


async def test_nothing_follows_the_notice(notices) -> None:
    out = await change_gate.authorize(_actor(), "plugin.network_off", "x", [{"id": "t1"}], "/ws", apply=_apply)
    await change_gate.cards_sent()
    await change_gate.decide(out.request_id, True)
    assert len(notices["sent"]) == 1 and notices["seen"]["summary"] == [] and notices["seen"]["chat"] == []


async def test_no_direct_chat_no_notice(gate_hooks, monkeypatch) -> None:  # noqa: F811
    sent: list = []

    async def find(actor, prefer):
        return None

    async def notice(ref, request):
        sent.append(ref)

    monkeypatch.setattr(change_gate, "find_user_chat", find)
    monkeypatch.setattr(change_gate, "post_notice_to_chat", notice)
    await change_gate.authorize(_actor(), "webhook.unattended_on", "x", [{"id": "t1"}], "/ws", apply=_apply)
    await change_gate.cards_sent()
    assert sent == []


def test_the_notice_text() -> None:
    req = {"kind": "plugin.network_off", "requester": {"pane_name": "lead"},
           "items": [{"id": "n", "label": "Notes"}], "summary": ""}
    lines = cgt.window_notice_text(req, "zh-TW").split("\n")
    assert lines[0] == "💻 請到電腦上確認"
    assert lines[2] == "這類請求只能在電腦上確認。"
    assert len(lines) == 3
    # Nothing in the chat answers it: what is asked, as a statement.
    assert lines[1] == cgt.ask_line("plugin.network_off", 1, "lead", "zh-TW", statement=True)
    assert lines[1].startswith("lead 想") and lines[1].endswith("。") and "要執行嗎" not in lines[1]
    assert "Go ahead" not in cgt.window_notice_text(req, "en")


@pytest.mark.parametrize("lang", ["zh-TW", "en", "ja-JP", "zh-CN", "ko-KR", "es-ES", "fr-FR", "de-DE", "pt-BR",
                                  "ru-RU", "vi-VN"])
def test_the_notice_says_rather_than_asks_in_every_language(lang: str) -> None:
    for kind in ("plugin.network_off", "webhook.unattended_on", "plugin.action_confirm", "no.such_kind"):
        req = {"kind": kind, "requester": {"pane_name": "lead"}, "items": [{"id": "n", "label": "Notes"}]}
        said = cgt.window_notice_text(req, lang).split("\n")[1]
        asked = cgt.ask_line(kind, 1, "lead", lang)
        assert said != asked and "lead" in said and not said.endswith(("?", "？")), (kind, said)
    generic = cgt.window_notice_text({"kind": "no.such_kind", "requester": {"pane_name": "lead"}}, lang)
    assert generic.split("\n")[1] == cgt.s("window_notice_wants", lang, pane="lead")


def test_the_generic_notice_line() -> None:
    req = {"kind": "no.such_kind", "requester": {"pane_name": "lead"}}
    assert cgt.window_notice_text(req, "zh-TW").split("\n")[1] == "lead 想在電腦上做一項修改。"
