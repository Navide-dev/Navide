"""Notice cards whose buttons said the wrong thing or nothing at all (0.2.58 review):
the sign-in card's missing account, the memory card's reclaim, the switch-back offer.
Pressed through the real cards' callback data. Fake adapters and seams; no real bot."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend.channels import account_menu, quick_menu
from agent_team_backend.channels import manager as mgr_mod

from .test_manager import Env, env, fast_timers  # noqa: F401 — pytest fixtures
from .test_notice_buttons import ME, dm, fresh_registry, last, press  # noqa: F401


def _qm(key: str, **kw: Any) -> str:
    return quick_menu.text("zh-TW", key, **kw)


# ── 12: sign in again, for an account that is gone ────────────────────────


@pytest.fixture
def window(monkeypatch):
    """One open main window and the accounts Navide knows."""
    from agent_team_backend import app

    sent: list[dict[str, Any]] = []

    class Window:
        dead = False

        async def send_json(self, event: dict[str, Any]) -> None:
            sent.append(event)

    profiles = {"p-1": {"agentKey": "claude"}}
    monkeypatch.setattr(app, "_SESSIONS", {Window()})
    monkeypatch.setattr(app, "is_main_window", lambda s: True)
    monkeypatch.setattr(app, "cli_profiles_store", SimpleNamespace(get=profiles.get), raising=False)
    return sent


async def test_sign_in_again_for_an_account_that_is_gone_says_so_not_no_window(dm: Env, window) -> None:
    await press(dm, mgr_mod.RELOGIN_CALLBACK_PREFIX + "claude:p-removed")
    assert last(dm) == _qm("identity_relogin_no_account")
    assert window == []


async def test_sign_in_again_still_opens_a_known_account_and_says_no_window_when_none(dm: Env, window,
                                                                                      monkeypatch) -> None:
    from agent_team_backend import app

    await press(dm, mgr_mod.RELOGIN_CALLBACK_PREFIX + "claude:p-1")
    assert last(dm) == _qm("identity_relogin_started") and len(window) == 1
    monkeypatch.setattr(app, "_SESSIONS", set())
    await press(dm, mgr_mod.RELOGIN_CALLBACK_PREFIX + "claude:p-1")
    assert last(dm) == _qm("identity_relogin_no_window")


def test_the_missing_account_text_is_in_every_language() -> None:
    texts = {lang: quick_menu.text(lang, "identity_relogin_no_account") for lang in quick_menu.STRINGS}
    assert len(texts) == 11 and len(set(texts.values())) == 11


# ── 10: the memory card's "reclaim idle panes" ────────────────────────────


@pytest.fixture
def reclaimer(monkeypatch):
    """resource_monitor's reclaim hooks: the count the question names and each press's answer."""
    from agent_team_backend import resource_monitor as rm

    fake: dict[str, Any] = {"pressed": 0, "answer": {"ok": True, "reclaimed": 2, "names": ["甲", "乙"], "skipped": []}}

    async def count_now(_source: str = "") -> dict[str, Any]:
        return {"ok": True, "count": 2, "skipped": []}

    async def reclaim(source: str) -> dict[str, Any]:
        fake["pressed"] += 1
        return fake["answer"]

    monkeypatch.setattr(rm, "_reclaim_now_count", count_now)
    monkeypatch.setattr(rm, "_reclaim_idle", reclaim)
    return fake


async def _critical_then_ok(dm: Env) -> str:
    await dm.m.notify_resource_critical({"available_bytes": 1, "total_bytes": 2, "swap_used_bytes": 3,
                                         "load1": 4.0}, [])
    notice = last(dm)
    [(label, data)] = dm.tg.buttons[notice]
    assert data == mgr_mod.RESOURCE_RECLAIM_CALLBACK
    await press(dm, data)
    [yes, _no] = dm.tg.menu_edits[-1][2][0]
    assert yes[1] == mgr_mod.RESOURCE_RECLAIM_YES_CALLBACK
    await press(dm, yes[1])
    return notice


async def test_after_a_reclaim_the_memory_card_says_so_and_offers_it_no_more(dm: Env, reclaimer) -> None:
    notice = await _critical_then_ok(dm)
    assert reclaimer["pressed"] == 1
    _id, text, rows = dm.tg.menu_edits[-1]
    assert rows == []  # settled: no reclaim button left on the card
    assert text.startswith(notice) and _qm("resource_reclaimed", count=2, names="甲, 乙") in text


async def test_a_reclaim_that_could_not_run_says_why_in_plain_words(dm: Env, reclaimer) -> None:
    reclaimer["answer"] = {"ok": False, "reclaimed": 0, "names": [], "skipped": [], "error": "busy"}
    await _critical_then_ok(dm)
    assert last(dm) == _qm("resource_reclaim_busy")
    assert not any("busy" in t for t in dm.tg.texts())
    assert dm.tg.menu_edits[-1][2] == [[(_qm("resource_reclaim_button"), mgr_mod.RESOURCE_RECLAIM_CALLBACK)]]
    reclaimer["answer"] = {"ok": False, "reclaimed": 0, "names": [], "skipped": [], "error": "Traceback: KeyError 'x'"}
    await press(dm, mgr_mod.RESOURCE_RECLAIM_YES_CALLBACK)
    assert last(dm) == _qm("resource_reclaim_failed") and "KeyError" not in last(dm)


def test_the_reclaim_texts_carry_no_internal_reason_in_any_language() -> None:
    for lang in quick_menu.STRINGS:
        assert "{error}" not in quick_menu.STRINGS[lang]["resource_reclaim_failed"]
        assert quick_menu.text(lang, "resource_reclaim_busy")


# ── 11: "switch back" after an automatic account switch ───────────────────


async def test_switch_back_still_works_after_ten_minutes(dm: Env) -> None:
    calls: list[tuple[str, str, str]] = []

    async def switch(pane_id: str, profile_id: str, from_id: str, who: str, on_settled: Any = None) -> dict[str, Any]:
        calls.append((pane_id, profile_id, from_id))
        return {"status": "switched"}

    dm.m._seams.switch_account = switch
    now = [1000.0]
    dm.m.accounts._clock = lambda: now[0]
    assert await dm.m.notify_failover_switch(agent_key="claude", pane_ids=["pane-dm"], from_id="p-a",
                                             from_label="Work", to_id="p-b", to_label="Home") == 1
    body = account_menu.text("zh-TW", "failover_done", **{"from": "Work", "to": "Home"})
    data = dm.tg.buttons[body][0][1]
    now[0] += 6 * 3600  # hours later, nothing switched since
    await press(dm, data)
    assert calls == [("pane-dm", "p-a", "p-b")]


async def test_switch_back_ends_with_the_other_notice_buttons(dm: Env) -> None:
    from agent_team_backend.channels import notice_buttons

    now = [1000.0]
    dm.m.accounts._clock = lambda: now[0]
    await dm.m.notify_failover_switch(agent_key="claude", pane_ids=["pane-dm"], from_id="p-a",
                                      from_label="Work", to_id="p-b", to_label="Home")
    body = account_menu.text("zh-TW", "failover_done", **{"from": "Work", "to": "Home"})
    data = dm.tg.buttons[body][0][1]
    now[0] += notice_buttons.TTL_S + 1
    await press(dm, data)
    assert last(dm) == account_menu.text("zh-TW", "expired")
