"""The "out of quota, wait for the reset" chat notice while an automatic quota switch can
still carry the pane on: held while the switch runs, sent when it cannot, and corrected
by one "switched, carrying on" line in every chat with an open run once it commits."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import pytest

from agent_team_backend import quota_failover as qf
from agent_team_backend.channels import account_menu as am
from agent_team_backend.channels import notices
from agent_team_backend.channels.base import Location
from agent_team_backend.channels.manager import _bot_key
from agent_team_backend.db import Database

from .test_manager import Env, _said, _until, clocked, env, fast_timers  # noqa: F401 — fixtures

ME = "7"
UNTIL_MS = 1_800_000_000_000.0  # a reset time, as the window reports usageLimitUntil
WAIT = "額度已用完"  # the zh-TW notice's marker


class Hold:
    """The quota-failover seam: whether a switch can still carry the pane on."""

    def __init__(self, answer: bool) -> None:
        self.answer = answer
        self.asked: list[str] = []

    async def __call__(self, agent_key: str) -> bool:
        self.asked.append(agent_key)
        return self.answer


def _direct(env: Env, pane_id: str = "pane-2") -> Location:
    loc = Location("telegram", "default", ME, "", "me")
    env.store.remember_chat("telegram", _bot_key(env.tg), ME, "me", "direct", False, 1)
    env.store.bind(pane_id, loc, verbosity="full")
    return loc


async def _limited_run(env: Env, lang: str = "zh-TW") -> None:
    """A group chat's run on pane-1 whose pane then reports a usage limit."""
    await env.inbound("long job")
    env.fake.verdicts["k1"] = {"status": "delivered"}
    working = notices.text(lang, "working")
    await _until(lambda: working in env.tg.texts())
    env.fake.limit = {"until": UNTIL_MS, "buffer": ""}


async def _probes(env: Env, n: int) -> None:
    await _until(lambda: env.fake.limit_probes >= n)
    await asyncio.sleep(0.02)


async def _switched(env: Env, pane_ids: list[str], **kw: Any) -> int:
    return await env.m.notify_failover_switch(
        agent_key="claude", pane_ids=pane_ids, from_id="p-a", from_label="Work",
        to_id="p-b", to_label="someone" + "@example.test", **kw)


# (a) a switch can carry the pane on: no "wait for the reset" yet

async def test_a_switchable_limit_holds_the_wait_notice(clocked) -> None:
    env, clock = clocked
    hold = Hold(True)
    env.m._seams.limit_hold = hold
    await _limited_run(env)
    clock.t += 1
    await _probes(env, 1)
    assert hold.asked and hold.asked[0] == "claude"
    assert not _said(env, WAIT)
    assert not env.m._pending["pane-1"].limit_noticed  # the probe keeps going


async def test_every_topic_is_answered_once_for_one_limit(env: Env) -> None:
    """The run's own answer, not the notice that an account ran out: a topic asked
    something, so it hears why nothing comes, and is not reminded of it."""
    env.store.bind("pane-2", Location("telegram", "default", "-100", "60", "api"), verbosity="full")
    for n, thread in enumerate(("50", "60"), 1):
        await env.inbound("long job", thread=thread)
        env.fake.verdicts[f"k{n}"] = {"status": "delivered"}
    await _until(lambda: env.tg.texts().count(notices.text("zh-TW", "working")) == 2)

    def said() -> list[str]:
        return sorted(loc.thread_id for loc, text in env.tg.sent if WAIT in text)

    env.fake.limit = {"until": UNTIL_MS, "buffer": ""}
    await _until(lambda: said() == ["50", "60"])
    env.turn_complete("pane-1", "stopped")
    await _until(lambda: "pane-1" not in env.m._pending)
    await env.inbound("again")
    env.fake.verdicts["k3"] = {"status": "delivered"}
    await _until(lambda: "pane-1" in env.m._pending and env.m._pending["pane-1"].limit_noticed)
    await asyncio.sleep(0.1)
    assert said() == ["50", "60"]


# (b) the hold is capped, and a switch that cannot happen tells the chat at once

async def test_two_held_probes_then_the_notice_goes(clocked) -> None:
    env, clock = clocked
    env.m._seams.limit_hold = Hold(True)
    await _limited_run(env)
    for n in (1, 2):
        clock.t += 1
        await _probes(env, n)
        assert not _said(env, WAIT), n
    clock.t += 1
    await _until(lambda: _said(env, WAIT))
    assert sum(WAIT in t for t in env.tg.texts()) == 1


async def test_a_switch_that_cannot_happen_sends_the_notice_at_once(env: Env) -> None:
    env.m._seams.limit_hold = Hold(False)
    await _limited_run(env)
    await _until(lambda: _said(env, WAIT))


async def test_a_broken_hold_seam_still_sends_the_notice(env: Env) -> None:
    async def broken(_agent_key: str) -> bool:
        raise RuntimeError("no window")

    env.m._seams.limit_hold = broken
    await _limited_run(env)
    await _until(lambda: _said(env, WAIT))


# (c) after the switch: one line per chat with an open run

async def test_after_the_switch_a_group_run_hears_it_carries_on(env: Env) -> None:
    env.m._seams.limit_hold = Hold(False)
    await _limited_run(env)
    await _until(lambda: _said(env, WAIT))
    pending = env.m._pending["pane-1"]
    assert pending.limit_noticed
    # The switch clears the pane's limit in the window (clearPaneUsageLimits,
    # 'account-switch'): the run loop's next probe must not read the old
    # account's limit again, or it re-flags the run before the checks below.
    env.fake.limit = {}
    assert await _switched(env, ["pane-1"]) == 1
    line = am.text("zh-TW", "failover_carry_on")
    assert _said(env, line)
    assert "someone@" not in "".join(env.tg.texts())
    # The group is not the account's owner: the line names no account, masked or not.
    assert not any("example.test" in t for loc, t in env.tg.sent if loc.chat_id == "-100")
    sent_to = [loc for loc, t in env.tg.sent if line in t]
    assert [(loc.chat_id, loc.thread_id) for loc in sent_to] == [("-100", "50")]
    # A later real limit on the new account can tell the chat again.
    assert not pending.limit_noticed and pending.limit_deferred == 0


async def test_a_direct_chat_with_an_open_run_gets_exactly_one_message(env: Env) -> None:
    _direct(env)
    await env.inbound("job", chat=ME, thread="", direct=True)
    await _until(lambda: "pane-2" in env.m._pending)
    before = len(env.tg.sent)
    assert await _switched(env, ["pane-2"]) == 1
    after = [t for _loc, t in env.tg.sent[before:]]
    assert len(after) == 1
    assert am.text("zh-TW", "failover_done", **{"from": "Work", "to": "som…@example.test"}) in after[0]


async def test_after_a_switch_to_an_api_key_a_group_run_hears_that_it_charges(env: Env) -> None:
    env.m._seams.limit_hold = Hold(False)
    await _limited_run(env)
    await _until(lambda: _said(env, WAIT))
    env.fake.limit = {}
    assert await _switched(env, ["pane-1"], on_key=True) == 1
    assert _said(env, am.text("zh-TW", "failover_on_key", agent="Claude"))
    assert not _said(env, am.text("zh-TW", "failover_carry_on"))
    # The group is told no account.
    assert not any("example.test" in t or "Work" in t for loc, t in env.tg.sent if loc.chat_id == "-100")


async def test_a_switch_that_needs_a_login_does_not_say_it_carries_on(env: Env) -> None:
    env.m._seams.limit_hold = Hold(False)
    await _limited_run(env)
    await _until(lambda: _said(env, WAIT))
    await _switched(env, ["pane-1"], needs_login=True)
    assert not _said(env, am.text("zh-TW", "failover_carry_on"))


# (d) both texts follow the chat language

@pytest.mark.parametrize("lang", ["zh-TW", "en-US"])
async def test_the_notice_and_the_switch_line_follow_the_chat_language(env: Env, lang: str) -> None:
    env.fake.settings = {"agent-team:language": "ja-JP"}  # the App's, overridden by the chat's
    await env.m.set_chat_language(lang)
    env.m._seams.limit_hold = Hold(False)
    await _limited_run(env, lang)
    wait = notices.text(lang, "usage_limit_kept")
    await _until(lambda: _said(env, wait))
    await _switched(env, ["pane-1"])
    assert _said(env, am.text(lang, "failover_carry_on"))


async def test_a_group_whose_pane_is_reopened_while_the_direct_chat_is_told_still_hears_it(
    env: Env, monkeypatch: Any,
) -> None:
    env.m._seams.limit_hold = Hold(False)
    await _limited_run(env)
    await _until(lambda: _said(env, WAIT))
    _direct(env)
    send = env.m._notice

    async def reopened_meanwhile(*args: Any, **kw: Any) -> bool:
        if "pane-1" in env.m._pending:  # what rebind does with an open run
            env.m._pending["pane-1-new"] = env.m._pending.pop("pane-1")
        return await send(*args, **kw)

    monkeypatch.setattr(env.m, "_notice", reopened_meanwhile)
    assert await _switched(env, ["pane-1", "pane-2"]) == 2
    assert _said(env, am.text("zh-TW", "failover_carry_on"))
    assert not env.m._pending["pane-1-new"].limit_noticed


# (e) a settings read that fails is logged, without the settings

async def test_a_failed_ui_settings_read_is_logged(env: Env, caplog) -> None:
    def broken() -> dict[str, Any]:
        raise OSError("disk gone")

    env.m._seams.ui_settings = broken
    with caplog.at_level(logging.WARNING, logger="agent_team_backend.channels.manager"):
        assert await env.m._ui_settings() == {}
    assert any("ui settings" in r.getMessage() and "disk gone" in r.getMessage() for r in caplog.records)


# The quota-failover side of the seam

@pytest.fixture
def service(tmp_path):
    db = Database(tmp_path / "navide.db")
    yield qf.QuotaFailoverService(db=db)
    db.close()


def _incident(service: qf.QuotaFailoverService, state: str) -> qf.Incident:
    inc = qf.Incident(agent_key="claude", auth_scope="claude", outgoing_slot_id="p-a", epoch=0,
                      now=0.0, trusted=True, attribution="pane", resets_at=None, window_kind=None,
                      auto_allowed=True)
    inc.state = state
    service.incidents[inc.id] = inc
    return inc


async def test_an_open_switch_holds_and_a_stopped_one_does_not(service) -> None:
    inc = _incident(service, "switching")
    assert await service.holds_limit_notice("claude") is True
    assert await service.holds_limit_notice("codex") is False
    inc.state = "notify-stopped"
    assert await service.holds_limit_notice("claude") is False


async def test_automatic_policy_holds_only_with_a_candidate(service, monkeypatch) -> None:
    ranked: list[dict[str, Any]] = []

    async def candidates(_agent_key: str) -> list[dict[str, Any]]:
        return ranked

    monkeypatch.setattr(service, "candidates", candidates)
    monkeypatch.setattr(qf, "capability", lambda _a: {"switchMode": "hot"})
    assert await service.holds_limit_notice("claude") is False  # policy "notify"
    service.store.set_policy("auto", now=0.0)
    assert await service.holds_limit_notice("claude") is False  # nobody to switch to
    ranked.append({"slotId": "p-b", "excluded": "exhausted"})
    assert await service.holds_limit_notice("claude") is False
    ranked.append({"slotId": "p-c", "excluded": None})
    assert await service.holds_limit_notice("claude") is True
