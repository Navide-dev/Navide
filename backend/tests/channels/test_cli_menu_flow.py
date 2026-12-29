"""/cli end to end through the manager, on the fake adapter and fake seams (no real
switch): the numbered list, a switch by number or key in a direct chat, a group chat
that only lists, an unknown choice, and a switch that failed and was restored."""

from __future__ import annotations

from typing import Any

import pytest

from agent_team_backend.channels import cli_menu, secret_values
from agent_team_backend.channels import manager as mgr_mod
from agent_team_backend.channels.base import Location

from .test_manager import Env, FakeClock, _make_env, _said, _until, env, fast_timers  # noqa: F401 — fixtures

LABELS = {"claude": "Claude Code", "codex": "Codex", "gemini": "Gemini CLI"}


def _setup(env: Env, result: dict[str, Any] | None = None) -> list[tuple[str, str, str]]:
    calls: list[tuple[str, str, str]] = []

    async def switch(pane_id: str, agent_key: str, who: str) -> dict[str, Any]:
        calls.append((pane_id, agent_key, who))
        return result if result is not None else {"ok": True, "pane_id": "pane-2", "agent_key": agent_key}

    env.m._seams.cli_labels = lambda: dict(LABELS)
    env.m._seams.switch_cli = switch
    return calls


def test_parse_command() -> None:
    assert cli_menu.parse_command("/cli") == ""
    assert cli_menu.parse_command("/cli@navide_bot 2") == "2"
    assert cli_menu.parse_command("/cli codex") == "codex"
    assert cli_menu.parse_command("/client") is None
    assert cli_menu.parse_command("/cli a b") is None


async def test_cli_lists_the_other_clis_numbered(env: Env) -> None:
    # A direct chat with buttons gets the button menu (test_cli_buttons_flow); a group
    # chat keeps the numbered list.
    calls = _setup(env)
    await env.inbound("/cli")
    assert env.fake.delivered == []  # never typed into the CLI
    assert _said(env, "目前：Claude Code") and _said(env, "1. Codex") and _said(env, "2. Gemini CLI")
    assert not _said(env, ". Claude Code")
    assert calls == []


async def test_a_number_or_a_key_switches_in_a_direct_chat(env: Env) -> None:
    calls = _setup(env)
    await env.inbound("/cli 2", direct=True)
    await env.inbound("/cli codex", direct=True)
    assert calls == [("pane-1", "gemini", "telegram:alice"), ("pane-1", "codex", "telegram:alice")]
    assert _said(env, "正在切換到 Gemini CLI") and _said(env, "已切換到 Codex")
    assert env.fake.delivered == []


async def test_a_group_chat_only_lists(env: Env) -> None:
    calls = _setup(env)
    await env.inbound("/cli 1", direct=False)
    assert calls == [] and _said(env, "群組裡只能查看")


async def test_an_unknown_choice_lists_again(env: Env) -> None:
    calls = _setup(env)
    await env.inbound("/cli 9", direct=True)
    assert calls == [] and _said(env, "沒有這個選項") and _said(env, "1. Codex")


async def test_a_failed_switch_says_the_old_cli_is_back(env: Env) -> None:
    _setup(env, {"ok": False, "error": "the new CLI did not start", "error_code": "switch-spawn-failed",
                 "restored": True})
    await env.inbound("/cli 1", direct=True)
    assert _said(env, "已接回原本的 Claude Code") and _said(env, "新的 CLI 沒有啟動")
    assert not _said(env, "the new CLI did not start")


@pytest.mark.parametrize(("not_back", "old", "now"), [("asked", "Codex", "Claude Code"), ("itself", "Claude Code", "Codex")])
async def test_an_old_cli_that_did_not_come_back_is_named(env: Env, not_back: str, old: str, now: str) -> None:
    _setup(env, {"ok": False, "error": "x", "error_code": "switch-spawn-failed", "restored": False, "not_back": not_back})
    await env.inbound("/cli 1", direct=True)
    said = f"沒有換回成功，原本的 {old} 沒有啟動。目前還是 {now}，交接已排在最前面，等它能收訊息就會自動送。"
    assert _said(env, said) and not _said(env, "新的 CLI 沒有啟動")
    env.tg.sent.clear()
    assert await env.m.notify_switch_not_back("pane-1", "/ws", "", old, now) == 1
    assert _said(env, said)


async def test_a_handoff_that_may_be_in_already_is_not_said_to_follow(env: Env) -> None:
    _setup(env, {"ok": False, "error": "x", "error_code": "switch-spawn-failed", "restored": False,
                 "not_back": "asked", "handoff_unsure": True})
    await env.inbound("/cli 1", direct=True)
    said = ("沒有換回成功，原本的 Codex 沒有啟動。目前還是 Claude Code。"
            "交接先前送過一次，不確定有沒有送到，可以問它剛才在做什麼來確認。")
    assert _said(env, said)
    env.tg.sent.clear()
    assert await env.m.notify_switch_not_back("pane-1", "/ws", "", "Codex", "Claude Code", unsure=True) == 1
    assert _said(env, said)


async def test_a_refusal_says_why(env: Env) -> None:
    _setup(env, {"ok": False, "error": "the pane is working", "error_code": "pane-busy"})
    await env.inbound("/cli 1", direct=True)
    # The chat gets a short phrase for the error_code, never the raw error.
    assert _said(env, "沒辦法切換：分格還在忙，稍後再試") and not _said(env, "the pane is working")


async def test_an_unknown_code_gets_the_general_phrase(env: Env) -> None:
    _setup(env, {"ok": False, "error": "ui_action_failed: window gone", "error_code": "ui_action_failed"})
    await env.inbound("/cli 1", direct=True)
    assert _said(env, "沒辦法切換：切換沒有完成")


def test_every_language_has_every_string() -> None:
    keys = set(cli_menu.STRINGS["en-US"])
    assert len(cli_menu.STRINGS) == 11
    for lang, table in cli_menu.STRINGS.items():
        assert set(table) == keys, lang
        if lang != "en-US":
            assert table != cli_menu.STRINGS["en-US"], lang
    assert set(cli_menu.REASONS) == set(cli_menu.STRINGS)
    reasons = set(cli_menu.REASONS["en-US"])
    for lang, table in cli_menu.REASONS.items():
        assert set(table) == reasons, lang


def test_a_closed_pane_and_an_unknown_cli_get_their_own_phrase() -> None:
    assert cli_menu.reason("zh-TW", "pane-gone") == "分格已經關閉"
    assert cli_menu.reason("zh-TW", "switch-missing-pane") == "分格已經關閉"
    assert cli_menu.reason("zh-TW", "unknown-cli") == "沒有這個 CLI"


def test_a_handoff_that_did_not_go_in_has_its_phrase() -> None:
    assert cli_menu.reason("zh-TW", "kickoff-failed") == "已換成新的 CLI，但交接沒有送進去"



# --- 0.2.60: what became of the handoff, and a new CLI stopped on its start screen --------


async def test_the_answer_says_where_the_handoff_is(env: Env) -> None:
    for status, said in (("sent", "交接已交給新的 CLI"), ("with-role", "交接還沒送進去，等它準備好會自動送"),
                         ("waiting", "交接還沒送進去，等它準備好會自動送"), ("unverified", "不確定交接有沒有送到"),
                         ("failed", "已換成新的 CLI，但交接還沒有送進去。交接已排在最前面，等它能收訊息就會自動送。")):
        env.tg.sent.clear()
        _setup(env, {"ok": True, "pane_id": "pane-2", "agent_key": "codex", "kickoff_status": status})
        await env.inbound("/cli 1", direct=True)
        assert _said(env, said), status
        assert _said(env, "交接已交給新的 CLI") is (status == "sent"), status


async def test_going_back_says_the_old_cli_is_back(env: Env) -> None:
    _setup(env, {"ok": True, "pane_id": "pane-3", "agent_key": "codex", "resumed": True})
    await env.inbound("/cli 1", direct=True)
    assert _said(env, "已接回原本的 Codex") and not _said(env, "交接已交給")


async def _stalled(env: Env, screen: str = "Trust this folder?\n1. Yes\n2. No") -> int:
    return await env.m.notify_switch_stalled("pane-1", "worker", "/ws", "", screen=screen)


async def test_a_pane_only_starting_is_said_without_a_screen(env: Env) -> None:
    assert await _stalled(env, screen="") == 1
    assert _said(env, "分格「worker」啟動了快 1 分鐘，還沒準備好") and _said(env, "或換回原本的 CLI")


async def test_the_chat_hears_when_the_handoff_is_in_after_all(env: Env) -> None:
    assert await env.m.notify_switch_delivered("pane-1", "/ws", "", "Codex") == 1
    assert _said(env, "已切換到 Codex，交接已交給新的 CLI。")


async def test_a_launch_prompt_is_shown_without_buttons(env: Env) -> None:
    assert await _stalled(env) == 1
    assert _said(env, "請到電腦上的這個分格，照畫面選一個選項") and _said(env, "Trust this folder?")
    assert env.m.relay._by_id == {}


@pytest.mark.parametrize("guard", [True, False])
async def test_a_sign_in_is_told_without_its_text_or_buttons(env: Env, monkeypatch: pytest.MonkeyPatch, guard: bool) -> None:
    monkeypatch.setattr(secret_values, "on", lambda: guard)
    code = "-".join(["WXYZ", "2345"])
    env.fake.states["pane-1"] = {"exists": True, "busy": False, "display_status": "awaiting"}
    # The window says so, or missed it: either way nothing of the screen goes out.
    for screen, withheld in (("", True), (f"Finish in your browser\n{code}", False)):
        env.tg.sent.clear()
        assert await env.m.notify_switch_stalled("pane-1", "worker", "/ws", "", screen=screen, withheld=withheld) == 1
        assert _said(env, "分格「worker」換 CLI 後停在啟動畫面") and _said(env, "請到電腦上的這個分格處理")
        assert not _said(env, code) and not _said(env, "Finish in")
    assert env.m.relay._by_id == {}


async def test_an_approval_that_names_an_address_is_told_with_its_text(env: Env) -> None:
    ask = "Would you like to run the following command?\n $ curl " + "".join(["https", "://", "example.test"])
    env.fake.kind, env.fake.options, env.fake.prompt = "permission", ["Yes, proceed", "No"], ask
    env.fake.states["pane-1"] = {"exists": True, "busy": False, "display_status": "awaiting"}
    assert await env.m.notify_switch_stalled("pane-1", "worker", "/ws", "", screen=ask, approval=ask) == 1
    assert _said(env, "請到電腦上的這個分格，照畫面選一個選項") and _said(env, "example.test")
    assert env.m.relay._by_id == {}


async def test_a_sign_in_above_an_approval_box_goes_to_no_chat(env: Env) -> None:
    ask, code = "Would you like to run the following command?\n $ ls", "".join(["482", "913"])
    env.fake.states["pane-1"] = {"exists": True, "busy": False, "display_status": "awaiting"}
    assert await env.m.notify_switch_stalled("pane-1", "worker", "/ws", "", screen=f" {code}\n{ask}", approval=ask) == 1
    assert _said(env, "請到電腦上的這個分格處理") and not _said(env, code)
    assert env.m.relay._by_id == {}


async def test_a_launch_prompt_is_masked_whatever_guard_says(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(secret_values, "on", lambda: False)
    monkeypatch.setattr(mgr_mod.redact, "redact_always", lambda text: text.replace("folder", "[masked]"))
    assert await _stalled(env) == 1
    assert _said(env, "Trust this [masked]?")


async def test_a_menu_on_the_start_screen_is_told_without_buttons_and_any_other_keeps_them(env: Env) -> None:
    env.fake.kind, env.fake.options, env.fake.prompt = "question", ["Dark", "Light"], "Pick a theme"
    env.fake.states["pane-1"] = {"exists": True, "busy": False, "display_status": "awaiting"}
    assert await _stalled(env, screen="Pick a theme") == 1
    assert _said(env, "請到電腦上的這個分格，照畫面選一個選項") and _said(env, "Pick a theme")
    assert env.m.relay._by_id == {} and env.tg.menus == []
    # A pane that stops to ask outside a switch: its card has the buttons, as before.
    await env.m.relay_pane_menu("pane-1", env.store.bindings()[0].location())
    assert [r.options for r in env.m.relay._by_id.values()] == [["Dark", "Light"]]
    # The same prompt is not put there twice.
    assert await _stalled(env, screen="Pick a theme") == 0


async def test_a_chat_without_the_card_still_gets_the_text(env: Env) -> None:
    env.fake.kind, env.fake.options, env.fake.prompt = "question", ["Dark", "Light"], "Pick a theme"
    env.fake.states["pane-1"] = {"exists": True, "busy": False, "display_status": "awaiting"}
    env.store.unbind("pane-1")
    env.m._seams.pane_workspace = lambda _pane_id: "/ws"
    for pane, chat in (("pane-lead", "42"), ("pane-2", "43")):
        env.store.remember_chat("telegram", mgr_mod._bot_key(env.tg), chat, "me", "direct", False, 1)  # noqa: SLF001
        env.store.bind(pane, Location("telegram", "default", chat, "", "me"))
    await env.m.relay_pane_menu("pane-1", Location("telegram", "default", "42", "", "me"))
    assert [r.options for r in env.m.relay._by_id.values()] == [["Dark", "Light"]]
    env.tg.sent.clear()
    assert await env.m.notify_switch_stalled("pane-1", "worker", "/ws", "pane-lead", screen="Pick a theme") == 1
    assert [loc.chat_id for loc, _text in env.tg.sent] == ["43"] and _said(env, "Pick a theme")


async def test_a_prompt_seen_but_never_sent_is_told(env: Env) -> None:
    # One that takes only Enter: no options are read, so the relay sends nothing and only notes it.
    env.fake.kind, env.fake.options, env.fake.prompt = "question", [], "Hooks need review"
    env.fake.states["pane-1"] = {"exists": True, "busy": False, "display_status": "awaiting"}
    env.tg.sent.clear()
    await env.m.relay_pane_menu("pane-1", env.store.bindings()[0].location())
    assert env.tg.sent == [] and "pane-1" in env.m._awaiting_shown
    assert await _stalled(env, screen="Hooks need review") == 1
    assert _said(env, "Hooks need review")


async def test_a_card_of_an_earlier_prompt_does_not_keep_the_next_from_its_chat(env: Env) -> None:
    env.fake.kind, env.fake.options, env.fake.prompt = "question", ["Dark", "Light"], "Pick a theme"
    env.fake.states["pane-1"] = {"exists": True, "busy": False, "display_status": "awaiting"}
    own = env.store.bindings()[0].location()
    await env.m.relay_pane_menu("pane-1", own)
    # Chosen, and on to a screen no options are read on: the note of it still has the earlier card.
    env.fake.options, env.fake.prompt, env.fake.agent = [], "Hooks need review", "claude"
    await env.m.relay_pane_menu("pane-1", own)
    noted = env.m._awaiting_shown["pane-1"]
    assert noted.prompt == "Hooks need review" and noted.card is not None and noted.card.prompt == "Pick a theme"
    env.tg.sent.clear()
    assert await _stalled(env, screen="Hooks need review") == 1
    assert _said(env, "Hooks need review")


async def test_every_chat_gets_an_address_cut_short(env: Env) -> None:
    rows = ["Exit Claude Code", "Change login", "Copy to someone@example.com and continue"]
    ask = "Logged in as  someone@example.com\n" + "\n".join(rows)
    env.fake.kind, env.fake.options, env.fake.prompt = "permission", rows, ask
    env.fake.states["pane-1"] = {"exists": True, "busy": False, "display_status": "awaiting"}
    # The pane has no chat of its own: those of its commander and of its workspace hear of it.
    env.store.unbind("pane-1")
    env.m._seams.pane_workspace = lambda _pane_id: "/ws"
    for pane, chat in (("pane-lead", "42"), ("pane-2", "43")):
        env.store.remember_chat("telegram", mgr_mod._bot_key(env.tg), chat, "me", "direct", False, 1)  # noqa: SLF001
        env.store.bind(pane, Location("telegram", "default", chat, "", "me"))
    env.tg.sent.clear()
    assert await env.m.notify_switch_stalled("pane-1", "worker", "/ws", "pane-lead", screen=ask, approval=ask) == 2
    assert env.m.relay._by_id == {}
    told = [(loc.chat_id, text) for loc, text in env.tg.sent if "停在啟動畫面" in text and "Logged in as" in text]
    assert sorted(chat for chat, _text in told) == ["42", "43"]
    assert all("s***@example.com" in text and "someone@" not in text for _chat, text in told)


async def test_every_word_on_one_switch_goes_to_the_same_chat(env: Env) -> None:
    # The pane has no chat of its own: the direct chat of the pane that opened it hears of it.
    env.store.remember_chat("telegram", mgr_mod._bot_key(env.tg), "42", "me", "direct", False, 1)  # noqa: SLF001
    env.store.bind("pane-lead", Location("telegram", "default", "42", "", "me"))
    where = ("/elsewhere", "pane-lead")
    env.tg.sent.clear()
    counts = [
        await env.m.notify_switch_stalled("pane-new", "worker", *where, screen=""),
        await env.m.notify_switch_delivered("pane-new", *where, "Codex"),
        await env.m.notify_switch_unverified("pane-new", *where, "Codex"),
        await env.m.notify_cli_switch_failed("pane-new", "kickoff-failed", restored=False, current="Codex",
                                             workspace_path=where[0], parent_pane_id=where[1]),
        await env.m.notify_cli_switch_failed("pane-new", "switch-spawn-failed", restored=True, current="Claude Code",
                                             workspace_path=where[0], parent_pane_id=where[1]),
    ]
    assert counts == [1] * 5
    assert [loc.chat_id for loc, _text in env.tg.sent] == ["42"] * 5


async def test_a_pane_named_by_its_id_from_before_the_switch_is_told_in_its_own_chat(env: Env) -> None:
    # Its own switch failed: the old CLI is back under a new id, the notice still has the old one.
    env.store.remember_chat("telegram", mgr_mod._bot_key(env.tg), "42", "me", "direct", False, 1)  # noqa: SLF001
    env.store.bind("pane-lead", Location("telegram", "default", "42", "", "me"))
    own = next(b.chat_id for b in env.store.bindings() if b.pane_id == "pane-1")
    env.fake.aliases["pane-1"] = "pane-1b"
    env.tg.sent.clear()
    assert await env.m.notify_cli_switch_failed("pane-1", "switch-spawn-failed", restored=True, current="Claude Code",
                                                workspace_path="/ws", parent_pane_id="pane-lead") == 1
    assert [loc.chat_id for loc, _text in env.tg.sent] == [own]


async def test_the_binding_goes_with_the_pane_there_and_back(env: Env) -> None:
    # To the new CLI (pane-2), then back to the old one (pane-3): the chat still reaches it.
    assert [b.pane_id for b in env.store.bindings()] == ["pane-1"]
    for aliases, now in (({"pane-1": "pane-2"}, "pane-2"), ({"pane-1": "pane-3", "pane-2": "pane-3"}, "pane-3")):
        env.fake.aliases.update(aliases)
        await env.inbound(f"hello {now}")
        await _until(lambda now=now: env.fake.delivered and env.fake.delivered[-1][0] == now)
        env.turn_complete(now, "hi")
        await env.m.wait_idle()
        assert [b.pane_id for b in env.store.bindings()] == [now]


async def test_the_chats_hear_that_a_handoff_not_in_yet_is_first_in_line(env: Env) -> None:
    assert await env.m.notify_cli_switch_failed("pane-1", "kickoff-failed", restored=False, current="Codex") == 1
    assert _said(env, "交接還沒有送進去。交接已排在最前面，等它能收訊息就會自動送。")


async def test_the_chats_hear_that_the_handoff_did_not_go_in_and_the_old_cli_is_back(env: Env) -> None:
    assert await env.m.notify_cli_switch_failed("pane-1", "kickoff-failed", restored=True, current="Claude Code") == 1
    assert _said(env, "交接沒有送進去") and _said(env, "已接回原本的 Claude Code")
