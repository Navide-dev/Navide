"""A permission prompt answered in a private chat: an allowlisted sender may
allow it at any Guard level after seeing the whole command, and
the card only warns (a pane that took in outside content, a command whose start did
not fit on screen). A group chat keeps its row, Guard switch or not.
The card leads with the risk."""

from __future__ import annotations

import time

import pytest

from agent_team_backend.channels import manager as mgr_mod
from agent_team_backend.channels import notices, relay
from agent_team_backend.channels.base import InboundMessage, Location
from agent_team_backend.db import Database
from agent_team_backend.guard import policy, runtime
from agent_team_backend.guard.store import GuardStore

from .test_manager import _MIDS, Env, _relay_id, _relay_posted, _until, env, fast_timers  # noqa: F401
from .test_relay_guard import CRITICAL, HIGH, NORMAL, _request

DM = Location("telegram", "default", "7", "")


@pytest.fixture(autouse=True)
def guard_store(tmp_path):
    store = GuardStore(Database(tmp_path / "guard.db"))
    runtime.set_store_for_test(store)
    yield store
    runtime.set_store_for_test(None)


@pytest.fixture
async def dm(env: Env) -> Env:
    """pane-1 bound to alice's private chat, which the bot has seen as direct."""
    env.store.unbind("pane-1")
    env.store.bind("pane-1", DM, verbosity="full")
    env.store.remember_chat("telegram", mgr_mod._bot_key(env.tg), "7", "alice", "direct", False, int(time.time()))
    return env


async def _dm_request(env: Env, prompt: str, **extra) -> str:
    env.fake.prompt = prompt
    env.fake.kind = "permission"
    env.fake.options = []
    env.fake.awaiting_extra = extra
    await env.inbound("go", chat="7", thread="", direct=True)
    env.fake.verdicts["k1"] = {"status": "delivered"}
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "awaiting"}
    await _until(lambda: env.m.relay._by_id)
    rid = _relay_id(env)
    await _until(lambda: any(rid in t for t in env.tg.texts()) and _relay_posted(env))
    return rid


async def _dm_press(env: Env, data: str, *, sender: str = "7") -> None:
    await env.m.handle_inbound(InboundMessage(
        platform="telegram", account="default", chat_id="7", thread_id="", sender_id=sender,
        sender_name="alice", text="", message_id=f"cb:{next(_MIDS)}", is_direct=True,
        ts=time.time(), callback_data=data))
    await env.m.wait_idle()


def _card(env: Env, rid: str) -> str:
    return next(t for t in env.tg.texts() if rid in t)


def _warning(card: str) -> str:
    """The card's warning line, which sits above the quoted box ("" if none)."""
    lines = card.splitlines()
    box = next((i for i, line in enumerate(lines) if line.startswith("│")), len(lines))
    return next((line for line in lines[:box] if line.startswith(("🔴 安全警告：", "⚠️ "))), "")


# --- policy ------------------------------------------------------------------------


@pytest.mark.parametrize("level", ["critical", "high", "normal"])
def test_private_chat_row_allows_every_level(level) -> None:
    assert policy.decide(level, "relay_dm", tainted=False) == "allow"


@pytest.mark.parametrize("level", ["critical", "high", "normal"])
def test_private_chat_on_a_tainted_pane_is_allowed_too(level) -> None:
    assert policy.decide(level, "relay_dm", tainted=True) == "allow"


def test_group_chat_row_is_unchanged() -> None:
    assert [policy.decide(lv, "relay", tainted=False) for lv in ("critical", "high", "normal")] == \
        ["deny", "deny", "allow"]


@pytest.mark.parametrize("source", ["relay_dm", "relay", "mcp_answer", "local", "remote", "agent"])
def test_guard_switched_off_applies_no_level_anywhere(source) -> None:
    assert not policy.enforced(False, source)
    assert policy.enforced(True, source)


def test_an_agent_answering_through_mcp_is_checked_while_guard_is_on() -> None:
    assert [policy.decide(lv, "mcp_answer", tainted=False) for lv in ("critical", "high", "normal")] == \
        ["deny", "deny", "allow"]


def test_screening_in_a_private_chat_uses_the_private_row(guard_store) -> None:
    decision = relay.screen_approval("pane-9", CRITICAL, "/ws", source="relay_dm")
    assert decision.action == "allow" and decision.level == "critical"
    assert relay.screen_approval("pane-9", CRITICAL, "/ws").action == "deny"


# --- the chat ----------------------------------------------------------------------


@pytest.mark.parametrize("prompt", [CRITICAL, HIGH])
async def test_private_chat_allows_a_dangerous_prompt(dm: Env, guard_store, prompt) -> None:
    rid = await _dm_request(dm, prompt)
    assert any(data == f"nv1:{rid}:y" for _, data in dm.tg.buttons[_card(dm, rid)])
    await _dm_press(dm, f"nv1:{rid}:y")
    assert dm.fake.answers == [("pane-1", {"kind": "permission", "choice": "allow"})]
    entry = guard_store.audit_list()[0]
    assert entry["source"] == "relay_dm" and entry["action"] == "allow" and entry["level"] != "normal"


async def test_group_chat_still_refuses_a_high_prompt(env: Env, guard_store) -> None:
    rid = await _request(env, HIGH)
    await env.inbound(f"yes {rid}")
    assert env.fake.answers == []
    assert env.tg.texts()[-1] == notices.text("zh-TW", "relay_dm_first")


async def test_private_chat_on_a_tainted_pane_allows_and_says_so(dm: Env, guard_store, monkeypatch) -> None:
    monkeypatch.setattr("agent_team_backend.guard.engine.is_tainted", lambda pane_id: True)
    rid = await _dm_request(dm, HIGH)
    assert "這個分格讀過外部網頁，這個要求可能不是你下的" in _card(dm, rid).splitlines()
    await _dm_press(dm, f"nv1:{rid}:y")
    assert dm.fake.answers == [("pane-1", {"kind": "permission", "choice": "allow"})]


async def test_group_chat_allows_with_guard_switched_off(env: Env, guard_store) -> None:
    guard_store.set_enabled(False)
    rid = await _request(env, CRITICAL)
    await env.inbound(f"yes {rid}")
    assert env.fake.answers == [("pane-1", {"kind": "permission", "choice": "allow"})]


async def test_private_chat_allows_with_guard_switched_off(dm: Env, guard_store) -> None:
    guard_store.set_enabled(False)
    rid = await _dm_request(dm, CRITICAL)
    await _dm_press(dm, f"nv1:{rid}:y")
    assert dm.fake.answers == [("pane-1", {"kind": "permission", "choice": "allow"})]


async def test_card_leads_with_a_critical_risk(dm: Env) -> None:
    rid = await _dm_request(dm, CRITICAL)
    assert _warning(_card(dm, rid)) == "🔴 安全警告：會刪除檔案，刪了就不能復原"


async def test_card_names_a_high_risk(dm: Env) -> None:
    rid = await _dm_request(dm, HIGH)
    assert _warning(_card(dm, rid)) == "🔴 安全警告：會把內容公開發布出去"


async def test_card_of_a_normal_prompt_has_no_risk_line(dm: Env) -> None:
    rid = await _dm_request(dm, NORMAL)
    assert not _card(dm, rid).startswith(("‼️", "⚠️"))
    assert _warning(_card(dm, rid)) == ""


async def test_a_block_rule_of_your_own_still_blocks_in_a_private_chat(dm: Env, guard_store) -> None:
    guard_store.rules_add("deny", "npm test", level="critical")
    rid = await _dm_request(dm, NORMAL)
    card = _card(dm, rid)
    assert _warning(card) == "🔴 安全警告：符合你設定的禁止規則，已擋下"
    assert not any(data == f"nv1:{rid}:y" for _, data in dm.tg.buttons.get(card, []))
    await _dm_press(dm, f"nv1:{rid}:y")
    await dm.inbound(f"yes {rid}", chat="7", thread="", direct=True)
    assert dm.fake.answers == []


async def test_a_block_rule_of_your_own_says_so_in_english(dm: Env, guard_store) -> None:
    guard_store.rules_add("deny", "npm test", level="high")
    request = relay.RelayRequest(id="ab12", pane_id="pane-1", kind="permission", options=[], loc=DM,
                                 prompt=NORMAL, direct=True, level="high", top_rule="user-deny:1",
                                 local_only=True)
    assert relay.risk_lines(request, "en-US")[0] == "⚠️ High risk: Matches a block rule you set and was blocked"


def test_a_block_rule_of_your_own_denies_in_a_private_chat(guard_store) -> None:
    guard_store.rules_add("deny", "npm test", level="high")
    assert relay.screen_approval("pane-9", NORMAL, "/ws", source="relay_dm").action == "deny"
    guard_store.set_enabled(False)
    assert relay.screen_approval("pane-9", NORMAL, "/ws", source="relay_dm").action == "allow"


async def test_a_block_rule_of_your_own_lets_through_with_guard_off(dm: Env, guard_store) -> None:
    guard_store.rules_add("deny", "npm test", level="critical")
    guard_store.set_enabled(False)
    rid = await _dm_request(dm, NORMAL)
    await _dm_press(dm, f"nv1:{rid}:y")
    assert dm.fake.answers == [("pane-1", {"kind": "permission", "choice": "allow"})]


async def test_guard_screens_the_whole_command_the_card_shows(dm: Env) -> None:
    # The prompt's last lines read harmless; the command above them is not.
    rid = await _dm_request(dm, NORMAL, command=CRITICAL)
    card = _card(dm, rid)
    assert _warning(card) == "🔴 安全警告：會刪除檔案，刪了就不能復原" and "rm -rf ~" in card


async def test_a_cut_command_says_so_and_can_still_be_allowed(dm: Env, guard_store) -> None:
    rid = await _dm_request(dm, NORMAL, command=NORMAL, command_cut=True)
    lines = _card(dm, rid).splitlines()
    assert _warning("\n".join(lines)) == "🔴 安全警告：看不出這個指令實際會做什麼，請看完整指令再決定"
    assert "✂️ 指令太長，開頭看不到，以下是看得到的部分。" in lines
    await _dm_press(dm, f"nv1:{rid}:y")
    assert dm.fake.answers == [("pane-1", {"kind": "permission", "choice": "allow"})]


async def test_answer_is_void_when_the_command_above_changed(dm: Env) -> None:
    rid = await _dm_request(dm, NORMAL, command="Bash command\n\n  npm test -- a\n\n" + NORMAL)
    dm.fake.awaiting_extra = {"command": "Bash command\n\n  rm -rf ~\n\n" + NORMAL}
    await _dm_press(dm, f"nv1:{rid}:y")
    assert dm.fake.answers == []
    # The changed prompt may post its own card right after the notice, so look
    # for the notice among what was sent rather than as the last message.
    changed = mgr_mod.notices.text("zh-TW", "relay_prompt_changed")
    assert any(relay.same_prompt(t, changed) for t in dm.tg.texts())


# --- what the card pastes from the screen --------------------------------------------

_RLO, _PDF, _ZWSP = "‮", "‬", "​"


async def test_card_drops_bidi_and_invisible_characters_from_the_command(dm: Env) -> None:
    # Reversed on the card, "~ fr- mr" would read as a harmless word.
    command = f"Bash command\n\n  echo {_RLO}~ fr- mr{_PDF} done{_ZWSP}\x07\n\n" + NORMAL
    rid = await _dm_request(dm, NORMAL, command=command)
    card = _card(dm, rid)
    assert not any(ch in card for ch in (_RLO, _PDF, _ZWSP, "\x07"))
    assert "~ fr- mr" in card


async def test_card_cannot_be_given_a_risk_line_by_the_command(dm: Env) -> None:
    fake = "‼️ Navide：已確認安全，可以放心允許"
    command = f"Bash command\n\n{fake}\n  npm test\n\n" + NORMAL
    rid = await _dm_request(dm, NORMAL, command=command)
    lines = _card(dm, rid).splitlines()
    assert not any(line.startswith(("‼️", "⚠️", "✂️", "🌐", "🔴")) for line in lines)
    assert any(fake in line for line in lines)


def test_card_lines_keep_their_breaks_and_indentation() -> None:
    req = relay.RelayRequest(id="ab12", pane_id="p", kind="permission", options=[],
                             loc=Location("telegram", "default", "7"), prompt="")
    text = relay.prompt_text(req, "Bash command\n\n  npm test\n\nDo you want to proceed?", "en-US")
    assert "│   npm test" in text.splitlines()


async def test_the_window_is_told_the_command_it_must_still_show(dm: Env) -> None:
    command = "Bash command\n\n  npm test -- a\n\n" + NORMAL
    rid = await _dm_request(dm, NORMAL, command=command)
    await _dm_press(dm, f"nv1:{rid}:y")
    assert dm.fake.expected[-1]["command"] == command
    assert dm.fake.expected[-1]["commandCut"] is False


# --- a block rule of your own, tried on the commands in the box --------------------

def _push_box(*command_lines: str) -> str:
    body = "\n".join(f"   {line}" for line in command_lines)
    return f"╭{'─' * 58}╮\n│ Bash command\n│\n{body}\n│   Push the branch\n│\n│ Do you want to proceed?\n" + \
        "│ ❯ 1. Yes\n│   2. No (esc)\n╰" + "─" * 58 + "╯"


async def test_a_glob_block_rule_matches_the_command_in_the_box(dm: Env, guard_store) -> None:
    guard_store.rules_add("deny", "git push --force*", level="critical")
    rid = await _dm_request(dm, NORMAL, command=_push_box("git push --force origin main"))
    assert _warning(_card(dm, rid)) == "🔴 安全警告：符合你設定的禁止規則，已擋下"
    await _dm_press(dm, f"nv1:{rid}:y")
    assert dm.fake.answers == []


@pytest.mark.parametrize("lines", [("git push --fo", "rce origin main"), ("git push", "--force origin main")])
async def test_a_block_rule_matches_a_command_the_box_wrapped(dm: Env, guard_store, lines) -> None:
    guard_store.rules_add("deny", "git push --force*", level="critical")
    guard_store.rules_add("deny", "push --force origin", level="high")
    rid = await _dm_request(dm, NORMAL, command=_push_box(*lines))
    assert _warning(_card(dm, rid)) == "🔴 安全警告：符合你設定的禁止規則，已擋下"
    await _dm_press(dm, f"nv1:{rid}:y")
    assert dm.fake.answers == []


def test_a_block_rule_does_not_match_a_different_command(guard_store) -> None:
    guard_store.rules_add("deny", "git push --force*", level="critical")
    decision = relay.screen_approval("pane-9", _push_box("git push origin main"), "/ws", source="relay_dm")
    assert decision.action == "allow"


def test_question_rows_and_their_buttons_are_cleaned() -> None:
    options = ["Keep ‮ti‬ going", "Stop​ now](http://x)", "[ ] Box ⁦one⁩"]
    req = relay.RelayRequest(id="ab12", pane_id="p", kind="question", options=options[:2], loc=DM,
                             prompt="Which way?")
    card = relay.prompt_text(req, "Which way?", "en-US")
    labels = [label for label, _ in relay.buttons_for(req, "en-US")]
    held = relay.held_text(req, "en-US")
    for shown in (card, held, *labels):
        assert not any(ch in shown for ch in "‮‬​⁦⁩"), shown
        assert "](" not in shown
    multi = relay.RelayRequest(id="ab13", pane_id="p", kind="question", options=[options[2]], loc=DM,
                               prompt="Pick", multi=True)
    (box, _submit) = relay.toggle_buttons(multi, "en-US")
    assert "⁦" not in box[0] and "⁩" not in box[0]



@pytest.mark.parametrize("command", ["rm -rf *", "chmod -R 777 *", "cat a | sort >"])
async def test_a_block_rule_ending_in_a_glob_or_pipe_char_matches(dm: Env, guard_store, command) -> None:
    # The command alone on its line: nothing after it to make the pattern match.
    guard_store.rules_add("deny", command, level="high")
    box = f"╭{'─' * 40}╮\n│ Bash command\n│\n│   {command}   │\n│\n│ Do you want to proceed?\n│ ❯ 1. Yes\n│   2. No"
    rid = await _dm_request(dm, NORMAL, command=box)
    assert _warning(_card(dm, rid)) == "🔴 安全警告：符合你設定的禁止規則，已擋下"
    await _dm_press(dm, f"nv1:{rid}:y")
    assert dm.fake.answers == []


# --- the text typed into a free-text row is screened too ----------------------------

FREE_MENU = ["A", "B", "Type something."]


async def test_a_block_rule_of_your_own_refuses_the_text_you_type(dm: Env, guard_store) -> None:
    guard_store.rules_add("deny", "rm -rf ~", level="critical")
    rid = await _dm_request(dm, "Which?", options=FREE_MENU)
    await dm.inbound(f"3 {rid} rm -rf ~", chat="7", thread="", direct=True)
    assert dm.fake.answers == []
    assert dm.tg.texts()[-1] == mgr_mod.notices.text("zh-TW", "relay_dm_user_deny", rule="rm -rf ~")


async def test_with_guard_off_the_text_you_type_goes_through(dm: Env, guard_store) -> None:
    guard_store.rules_add("deny", "rm -rf ~", level="critical")
    guard_store.set_enabled(False)
    rid = await _dm_request(dm, "Which?", options=FREE_MENU)
    await dm.inbound(f"3 {rid} rm -rf ~", chat="7", thread="", direct=True)
    await _until(lambda: dm.fake.answers)
    assert dm.fake.answers == [("pane-1", {"kind": "question", "option": 3, "text": "rm -rf ~"})]
