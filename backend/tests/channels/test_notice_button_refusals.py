"""A notice button refused for good spends its token and does not come back as the same
dead end (notice_buttons.REFUSED); one worth another press keeps it. Pressed through the
real cards' callback data. Fake adapters and seams; no real bot."""

from __future__ import annotations

from typing import Any

import pytest

from agent_team_backend.channels import notice_actions, notice_buttons, notice_text, notices, quick_menu

from .test_manager import Env, env, fast_timers  # noqa: F401 — pytest fixtures
from .test_notice_buttons import card, dm, fresh_registry, jobs, labels, last, plugin_host, press  # noqa: F401

EXPIRED = notice_text.text("zh-TW", "expired")


# ── ud / ur: an update ────────────────────────────────────────────────────


@pytest.fixture
def updates(monkeypatch):
    """app_update.request_action's answer, and what it was asked."""
    from agent_team_backend.channels import app_update

    fake: dict[str, Any] = {"asked": [], "answer": {"ok": True}}

    async def request_action(what: str) -> dict[str, Any]:
        fake["asked"].append(what)
        return fake["answer"]

    monkeypatch.setattr(app_update, "request_action", request_action)
    return fake


@pytest.mark.parametrize(("make", "what"), [
    (lambda: notice_actions.download_button("zh-TW", "1.2.3"), "download"),
    (lambda: notice_actions.retry_button("zh-TW"), "retry"),
])
async def test_an_update_button_with_nothing_left_to_do_is_spent(dm: Env, updates, make, what) -> None:
    data = make()[1]
    updates["answer"] = {"ok": False, "state": {"status": "none", "currentVersion": "1.2.3"}}
    await press(dm, data)
    assert last(dm) == notices.text("zh-TW", "update_none", version="1.2.3")
    assert labels(dm, last(dm)) == []
    await press(dm, data)
    assert updates["asked"] == [what]  # not asked again
    assert last(dm) == EXPIRED


async def test_an_update_button_answered_with_a_new_download_button_spends_the_old_one(dm: Env, updates) -> None:
    data = notice_actions.retry_button("zh-TW")[1]
    updates["answer"] = {"ok": False, "state": {"status": "available", "availableVersion": "2.0.0"}}
    await press(dm, data)
    assert labels(dm, last(dm)) == [notice_text.text("zh-TW", "download_button")]
    fresh = card(dm, last(dm))[0][1]
    await press(dm, data)
    assert updates["asked"] == ["retry"]
    updates["answer"] = {"ok": True}
    await press(dm, fresh)
    assert updates["asked"] == ["retry", "download"]
    assert last(dm) == notice_text.text("zh-TW", "download_started", version="2.0.0")


async def test_an_update_button_pressed_while_navide_is_closed_can_be_pressed_again(dm: Env, updates) -> None:
    data = notice_actions.download_button("zh-TW", "1.2.3")[1]
    updates["answer"] = {"ok": False, "error": "no-host"}
    await press(dm, data)
    assert last(dm) == notices.text("zh-TW", "update_no_app")
    updates["answer"] = {"ok": True}
    await press(dm, data)
    assert updates["asked"] == ["download", "download"]
    assert last(dm) == notice_text.text("zh-TW", "download_started", version="1.2.3")


# ── wr: a webhook ─────────────────────────────────────────────────────────


@pytest.fixture
def hooks(monkeypatch):
    from agent_team_backend import webhook_ws

    fake: dict[str, Any] = {"asked": [], "answer": None}

    async def set_trigger_enabled(trigger_id, enabled, *, weak_key_acknowledged=False):
        fake["asked"].append(trigger_id)
        return fake["answer"]

    monkeypatch.setattr(webhook_ws, "set_trigger_enabled", set_trigger_enabled)
    return fake


async def test_reopening_a_webhook_that_is_gone_is_spent(dm: Env, hooks) -> None:
    data = notice_actions.reopen_button("zh-TW", "t1", "CI")[1]
    hooks["answer"] = ("NOT_FOUND", "gone", {})
    await press(dm, data)
    assert last(dm) == notice_text.text("zh-TW", "webhook_gone", name="CI")
    assert labels(dm, last(dm)) == []
    await press(dm, data)
    assert hooks["asked"] == ["t1"] and last(dm) == EXPIRED


async def test_a_refused_reopen_offers_one_live_button_not_two(dm: Env, hooks) -> None:
    data = notice_actions.reopen_button("zh-TW", "t1", "CI")[1]
    hooks["answer"] = ("BINDING_REFUSED", "no-gate", {"reason": "no-gate"})
    await press(dm, data)
    assert labels(dm, last(dm)) == [notice_text.text("zh-TW", "reopen_button")]
    fresh = card(dm, last(dm))[0][1]
    await press(dm, data)
    assert last(dm) == EXPIRED and hooks["asked"] == ["t1"]
    hooks["answer"] = None
    await press(dm, fresh)
    assert last(dm) == notice_text.text("zh-TW", "webhook_reopened", name="CI")


# ── pu / pd: a plugin ─────────────────────────────────────────────────────


@pytest.mark.parametrize(("make", "action"), [
    (lambda: notice_actions.resume_plugin_button("zh-TW", "acme.tool"), "resume"),
    (lambda: notice_actions.disable_plugin_button("zh-TW", "acme.tool"), "stop"),
])
async def test_a_plugin_button_for_a_plugin_not_installed_is_spent(dm: Env, plugin_host, make, action) -> None:
    data = make()[1]
    plugin_host["answers"][action] = {"ok": False, "error_code": "NOT_INSTALLED"}
    await press(dm, data)
    assert last(dm) == notice_text.text("zh-TW", "plugin_not_installed", id="acme.tool")
    assert labels(dm, last(dm)) == []
    await press(dm, data)
    assert plugin_host["asked"] == [(action, "acme.tool")] and last(dm) == EXPIRED


@pytest.mark.parametrize(("make", "action", "key"), [
    (lambda: notice_actions.resume_plugin_button("zh-TW", "acme.tool"), "resume", "plugin_resume_failed"),
    (lambda: notice_actions.disable_plugin_button("zh-TW", "acme.tool"), "stop", "plugin_disable_failed"),
])
async def test_a_failed_plugin_button_offers_one_live_button_not_two(dm: Env, plugin_host, make, action,
                                                                      key) -> None:
    data = make()[1]
    plugin_host["answers"][action] = {"ok": False, "error_code": "ACTION_FAILED"}
    await press(dm, data)
    assert last(dm) == notice_text.text("zh-TW", key, id="acme.tool")
    fresh = card(dm, last(dm))[0][1]
    await press(dm, data)
    assert last(dm) == EXPIRED
    del plugin_host["answers"][action]
    await press(dm, fresh)
    assert plugin_host["asked"][-1] == (action, "acme.tool") and len(plugin_host["asked"]) == 2


async def test_stopping_a_plugin_while_navide_is_closed_says_so_once_and_can_be_pressed_again(
        dm: Env, monkeypatch) -> None:
    from agent_team_backend.plugins import plugin_stop

    answers: list[Any] = [None, {"ok": True, "changed": True}]

    async def ask_host(action, plugin_id=None, *, requester=None):
        return answers.pop(0)

    monkeypatch.setattr(plugin_stop, "ask_host", ask_host)
    data = notice_actions.disable_plugin_button("zh-TW", "acme.tool")[1]
    before = len(dm.tg.texts())
    await press(dm, data)
    assert dm.tg.texts()[before:] == [notice_text.text("zh-TW", "no_window")]
    await press(dm, data)
    assert last(dm) == quick_menu.text("zh-TW", "plugins_stopped", id="acme.tool")


# ── sx: a scheduled job's pane ────────────────────────────────────────────


async def test_picking_a_pane_for_a_job_that_is_gone_is_spent(dm: Env, jobs) -> None:
    data = notice_buttons.REGISTRY.issue("sx", job_id="nope", name="快報", pane_id="p-api", pane="api", enable=False)
    await press(dm, data)
    assert last(dm) == notice_text.text("zh-TW", "schedule_gone", name="快報")
    await press(dm, data)
    assert last(dm) == EXPIRED and jobs == []


async def test_a_picked_pane_that_closed_offers_the_picker_and_spends_the_pick(dm: Env, jobs) -> None:
    data = notice_buttons.REGISTRY.issue("sx", job_id="j1", name="快報", pane_id="closed", pane="old", enable=False)
    await press(dm, data)
    assert last(dm) == notice_text.text("zh-TW", "pick_pane_gone", pane="old")
    assert labels(dm, last(dm)) == [notice_text.text("zh-TW", "pick_pane_button")]
    await press(dm, data)
    assert last(dm) == EXPIRED and jobs == []
