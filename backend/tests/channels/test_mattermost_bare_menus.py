"""/cli, /account and /model on Mattermost, whose client takes a leading "/" for one of its
own slash commands and never posts the message: there the bare word works too and is what
the list's how-to line names. Elsewhere the bare word stays a message for the pane."""

from __future__ import annotations

from agent_team_backend.channels import account_menu, cli_menu, model_menu
from agent_team_backend.channels.base import Location

from .test_account_menu_flow import _setup as _accounts
from .test_cli_menu_flow import _setup as _clis
from .test_manager import Env, FakeClock, _make_env, _until, env, fast_timers  # noqa: F401 — fixtures
from .test_model_menu_flow import _setup as _models
from .test_wake import _real_capabilities

AT = {"platform": "mattermost", "chat": "c1", "thread": "", "direct": True}


async def _mattermost(env: Env) -> list[str]:
    assert (await env.m.configure("mattermost", {}, {"token": "tok-mm"}))["ok"]
    env.store.add_allow("mattermost", "7", "alice", 1)
    env.store.bind("pane-1", Location("mattermost", "default", "c1", "", "ops"), verbosity="full")
    env.adapters["mattermost"].capabilities = _real_capabilities("mattermost")
    return env.adapters["mattermost"].texts()


def _last(env: Env) -> str:
    return env.adapters["mattermost"].texts()[-1]


def test_the_parsers_take_the_bare_word_only_when_given_it() -> None:
    bare = {"/cli", "cli"}
    assert cli_menu.parse_command("cli", bare) == "" and cli_menu.parse_command("cli 2", bare) == "2"
    assert cli_menu.parse_command("cli") is None
    assert cli_menu.parse_command("cli is broken again", bare) is None
    assert cli_menu.parse_command("cli broken", bare) is None  # bare: a number, or nothing
    assert account_menu.parse_command("account 2", {"/account", "account"}) == 2
    assert account_menu.parse_command("account") is False
    assert model_menu.parse_command("model 1 sonnet", {"/model", "model"}) == (1, "sonnet", "")
    assert model_menu.parse_command("model") is None
    assert model_menu.parse_command("model is wrong", {"/model", "model"}) is None


async def test_bare_cli_lists_and_switches_on_mattermost(env: Env) -> None:
    calls = _clis(env)
    await _mattermost(env)
    await env.inbound("cli", **AT)
    assert env.fake.delivered == []
    assert "1. Codex" in _last(env)
    assert "cli 1" in _last(env) and "/cli" not in _last(env)
    await env.inbound("cli 2", **AT)
    await env.inbound("/cli 1", **AT)
    assert [c[1] for c in calls] == ["gemini", "codex"]
    assert env.fake.delivered == []


async def test_bare_account_lists_and_switches_on_mattermost(env: Env) -> None:
    acc = _accounts(env)
    await _mattermost(env)
    await env.inbound("account", **AT)
    assert env.fake.delivered == []
    assert "1. " in _last(env) and "Work" in _last(env)
    assert "account 2" in _last(env) and "/account" not in _last(env)
    await env.inbound("account 2", **AT)
    await env.inbound("/account 2", **AT)
    assert [c[1] for c in acc.calls] == ["p-work", "p-work"]
    assert env.fake.delivered == []


async def test_bare_model_lists_on_mattermost(env: Env) -> None:
    switches = _models(env)
    await _mattermost(env)
    await env.inbound("model", **AT)
    assert env.fake.delivered == []
    assert "1. " in _last(env)
    assert "model 1 sonnet" in _last(env) and "/model" not in _last(env)
    await env.inbound("model 1 sonnet", **AT)
    assert [c[1] for c in switches.calls] == ["sonnet"]
    assert env.fake.delivered == []


async def test_a_bare_word_that_is_not_the_command_still_reaches_the_pane_on_mattermost(env: Env) -> None:
    calls = _clis(env)
    await _mattermost(env)
    await env.inbound("cli is broken again", **AT)
    await _until(lambda: env.fake.delivered)
    assert env.fake.delivered[-1][:2] == ("pane-1", "cli is broken again") and calls == []


async def test_the_bare_words_are_ordinary_messages_on_telegram(env: Env) -> None:
    calls, acc, switches = _clis(env), _accounts(env), _models(env)
    for word in ("cli", "account", "model"):
        await env.inbound(word, direct=True)
        await _until(lambda w=word: any(d[1] == w for d in env.fake.delivered))
    assert calls == [] and acc.calls == [] and switches.calls == []
