"""12-21: right after a restart the window had not read its account list, and the
chat was told "Claude has only one account, nothing to switch to". An unread list is
"still loading"; when every other account is spent, the chat is told how many."""

from __future__ import annotations

from typing import Any

from agent_team_backend.channels import account_menu as am
from agent_team_backend.channels import notices
from agent_team_backend.channels.manager import QUEUE_SWITCH_CALLBACK

from .test_account_menu_flow import _setup
from .test_manager import Env, _said, env, fast_timers  # noqa: F401 — fixtures


def _ranked(*rows: tuple[str, str | None]) -> Any:
    async def candidates(agent_key: str) -> list[dict[str, Any]]:
        return [{"slotId": slot, "excluded": excluded} for slot, excluded in rows]
    return candidates


async def test_an_unread_account_list_is_loading_not_one_account(env: Env) -> None:
    acc = _setup(env)
    acc.menu = {"status": "loading", "agentKey": "claude"}
    await env.inbound("/account", direct=True)
    assert _said(env, am.text("zh-TW", "loading", agent=env.m._cli_label("claude")))
    assert not any("只有一個帳號" in t for t in env.tg.texts())
    assert acc.calls == []


async def test_switch_and_send_while_loading_is_loading_too(env: Env) -> None:
    acc = _setup(env)
    acc.menu = {"status": "loading", "agentKey": "claude"}
    await env.inbound("", callback=QUEUE_SWITCH_CALLBACK, direct=True)
    assert _said(env, am.text("zh-TW", "loading", agent=env.m._cli_label("claude")))
    assert not any("只有一個帳號" in t for t in env.tg.texts())
    assert acc.calls == []


async def test_every_other_account_spent_says_how_many(env: Env) -> None:
    acc = _setup(env)
    env.m._seams.failover_candidates = _ranked(
        ("__default__", "current"), ("p-work", "exhausted"), ("p-auto", "exhausted"))
    await env.inbound("", callback=QUEUE_SWITCH_CALLBACK, direct=True)
    assert acc.calls == [] and env.tg.texts()[-1] == notices.text("zh-TW", "switch_others_exhausted", n=2)


async def test_an_account_only_tried_is_not_counted_as_spent(env: Env) -> None:
    acc = _setup(env)
    env.m._seams.failover_candidates = _ranked(
        ("__default__", "current"), ("p-work", "exhausted"), ("p-auto", "tried"))
    await env.inbound("", callback=QUEUE_SWITCH_CALLBACK, direct=True)
    assert acc.calls == [] and env.tg.texts()[-1] == notices.text("zh-TW", "switch_no_headroom")


def test_the_new_strings_exist_in_every_language() -> None:
    for lang, strings in am.STRINGS.items():
        assert "{agent}" in strings["loading"], lang
    for lang in am.STRINGS:
        assert "2" in notices.text(lang, "switch_others_exhausted", n=2), lang
