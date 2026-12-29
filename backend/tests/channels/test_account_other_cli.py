"""/account for a CLI other than claude: the menu names that CLI, a switch goes through
the same shared switch at once, and a CLI that cannot switch says so plainly. Fake
adapter and seams, no real bot and no real switch."""

from __future__ import annotations

import dataclasses
from typing import Any

from agent_team_backend.channels import account_menu as am

from .test_account_confirm_card import Accounts
from .test_account_menu_flow import _buttons, _data, _press
from .test_manager import Env, _said, env, fast_timers  # noqa: F401 — fixtures


def _codex(env: Env) -> Accounts:
    acc = Accounts()
    acc.menu["agentKey"] = "codex"
    env.m._seams = dataclasses.replace(env.m._seams, account_menu=acc.read, switch_account=acc.switch,
                                       cli_labels=lambda: {"claude": "Claude Code", "codex": "Codex"})
    return acc


async def test_the_menu_names_the_pane_s_own_cli(env: Env) -> None:
    _codex(env)
    await env.inbound("/account", direct=True)
    title = env.tg.menus[-1][1].split("\n")[0]
    assert "Codex" in title and "Claude" not in title


async def test_a_codex_switch_is_made_at_once_and_told_after(env: Env) -> None:
    acc = _codex(env)
    await env.inbound("/account", direct=True)
    await _press(env, _data(_buttons(env), "Work"))
    assert acc.calls == [{"pane": "pane-1", "to": "p-work", "from": "__default__"}]
    switching, done = env.tg.menu_edits[0][1], env.tg.menu_edits[-1][1]
    assert "Codex" in switching and "Claude" not in switching
    assert done.startswith("✅") and "Codex" in done and "Claude" not in done


async def test_a_cli_that_cannot_switch_says_so_plainly(env: Env) -> None:
    acc = _codex(env)
    acc.menu = {"status": "unsupported", "agentKey": "Shell"}
    await env.inbound("/account", direct=True)
    assert _said(env, am.text("zh-TW", "unsupported", agent="Shell"))
    for lang, strings in am.STRINGS.items():
        assert "Navide" not in strings["unsupported"], lang
        assert "{agent}" in strings["unsupported"], lang


def test_no_menu_text_names_claude_for_another_cli() -> None:
    for lang, strings in am.STRINGS.items():
        for key in ("title", "title_pane", "title_group", "no_accounts", "switching", "ok",
                    "ok_signed_out", "queued"):
            assert "Claude" not in strings[key] and "{agent}" in strings[key], (lang, key)


def test_no_title_says_every_pane_moves_with_its_next_request() -> None:
    # A busy pane moves only when its turn ends (12-25).
    old = {
        "zh-TW": "下一次請求", "en-US": "next request", "ja-JP": "次のリクエスト", "zh-CN": "下一次请求",
        "ko-KR": "다음 요청", "es-ES": "siguiente petición", "fr-FR": "prochaine requête",
        "de-DE": "nächsten Anfrage", "pt-BR": "próxima requisição", "ru-RU": "следующего запроса",
        "vi-VN": "yêu cầu kế tiếp",
    }
    assert set(old) == set(am.STRINGS)
    for lang, words in old.items():
        assert words not in am.STRINGS[lang]["title"], lang
        assert am.STRINGS[lang]["title"].count("\n") == 1, lang
