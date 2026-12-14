"""Codex's update menu and Claude's resume menu answered from a chat: the
update card says it changes this computer, "Update now" can be pressed from
any chat, and a row that lasts (skip until next version, don't ask me again)
only from a private one."""

from __future__ import annotations

from agent_team_backend.channels import manager as mgr_mod
from agent_team_backend.channels import relay
from agent_team_backend.channels.base import Location

from .test_manager import Env, _until, env, fast_timers  # noqa: F401
from .test_relay_dm_approval import _card, _dm_press, _dm_request, dm, guard_store  # noqa: F401
from .test_relay_guard import _request

UPDATE_PROMPT = "Update available · 0.166.0 → 0.170.0"
UPDATE_MENU = ["Update now (runs `npm install -g @openai/codex`)", "Skip", "Skip until next version"]
UPDATE_SCOPES = ["once", "once", "permanent"]
RESUME_PROMPT = "This session is long. Resuming it in full uses more of your limit."
RESUME_MENU = ["Resume from summary (recommended)", "Resume full session as-is", "Don't ask me again"]


def _pressable(env: Env, rid: str) -> list[str]:
    return [data.rsplit(":", 1)[1] for _, data in env.tg.buttons[_card(env, rid)]]


async def _group_menu(env: Env, prompt: str, options: list[str], agent: str, scopes=None) -> str:
    env.fake.awaiting_extra = {"options": options, "agent": agent,
                               **({"option_scopes": scopes} if scopes else {})}
    return await _request(env, prompt)


async def test_the_update_card_says_it_changes_this_computer(env: Env) -> None:
    rid = await _group_menu(env, UPDATE_PROMPT, UPDATE_MENU, "codex", UPDATE_SCOPES)
    assert _card(env, rid).splitlines()[0] == "⚠️ 會更新這台電腦上的 Codex"


async def test_a_group_chat_can_update_but_not_skip_for_good(env: Env) -> None:
    rid = await _group_menu(env, UPDATE_PROMPT, UPDATE_MENU, "codex", UPDATE_SCOPES)
    assert "3" not in _pressable(env, rid)
    await env.inbound(f"3 {rid}")
    assert env.fake.answers == []
    # Chosen in a group, it goes to a private chat to be confirmed (none yet: write to the bot first).
    assert env.tg.texts()[-1] == mgr_mod.notices.text("zh-TW", "relay_dm_first")
    await env.inbound(f"1 {rid}")
    await _until(lambda: env.fake.answers)
    assert env.fake.answers == [("pane-1", {"kind": "question", "option": 1})]


async def test_a_private_chat_can_skip_until_next_version(dm: Env) -> None:
    rid = await _dm_request(dm, UPDATE_PROMPT, options=UPDATE_MENU, agent="codex", option_scopes=UPDATE_SCOPES)
    assert _card(dm, rid).splitlines()[0] == "⚠️ 會更新這台電腦上的 Codex"
    await _dm_press(dm, f"nv1:{rid}:3")
    assert dm.fake.answers == [("pane-1", {"kind": "question", "option": 3, "permanent": True})]


async def test_another_menu_has_no_update_line(env: Env) -> None:
    rid = await _group_menu(env, RESUME_PROMPT, RESUME_MENU, "claude")
    assert "Codex" not in _card(env, rid).splitlines()[0]


def test_the_update_line_exists_in_every_language() -> None:
    request = relay.RelayRequest(id="", pane_id="p", kind="question", options=UPDATE_MENU,
                                 loc=Location("telegram", "default", "7"), agent_key="codex")
    for lang in relay.STRINGS:
        assert "Codex" in relay.risk_lines(request, lang)[0]


async def test_a_group_chat_resumes_from_summary_but_never_stops_the_question(env: Env) -> None:
    rid = await _group_menu(env, RESUME_PROMPT, RESUME_MENU, "claude")
    assert "3" not in _pressable(env, rid)
    await env.inbound(f"1 {rid}")
    await _until(lambda: env.fake.answers)
    assert env.fake.answers == [("pane-1", {"kind": "question", "option": 1})]
