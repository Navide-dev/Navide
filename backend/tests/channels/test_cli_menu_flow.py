"""/cli end to end through the manager, on the fake adapter and fake seams (no real
switch): the numbered list, a switch by number or key in a direct chat, a group chat
that only lists, an unknown choice, and a switch that failed and was restored."""

from __future__ import annotations

from typing import Any

from agent_team_backend.channels import cli_menu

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

