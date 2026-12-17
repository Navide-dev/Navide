"""/account shows each account's quota in the message body (12-14): the current account
too, with the five-hour window's reset as a relative time, the weekly window's as a local
date and time, and per-model weekly windows only when the reading has them. No reading
says the quota is unknown; a stale reading keeps the "~" the buttons use; a long list is
cut to Telegram's message limit with a "N more accounts" line."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from agent_team_backend.channels import account_menu as am

from .test_manager import Env, env, fast_timers  # noqa: F401 — fixtures

TZ = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 14, 8, 0, tzinfo=TZ)  # Monday 08:00 local, 00:00Z


def _full() -> list[dict[str, Any]]:
    return [
        {"kind": "session", "remaining": 72, "resetsAt": "2026-12-14T02:10:00.000Z"},
        {"kind": "weekly", "remaining": 40, "resetsAt": "2026-12-18T01:00:00.000Z"},
        {"kind": "weekly-model", "remaining": 30, "resetsAt": None, "label": "Fable"},
    ]


def _rows() -> list[dict[str, Any]]:
    return [
        {"id": "p-work", "label": "Work", "remaining": 72, "stale": False, "signedOut": False,
         "active": True, "windows": _full()},
        {"id": "p-old", "label": "second.user", "remaining": 97, "stale": True, "signedOut": False,
         "active": False, "windows": [
             {"kind": "session", "remaining": 97, "resetsAt": "2026-12-14T00:45:00.000Z"},
             {"kind": "weekly", "remaining": 81, "resetsAt": "2026-12-20T13:30:00.000Z"}]},
        {"id": "p-none", "label": "Account 3", "remaining": None, "stale": False, "signedOut": False,
         "active": False, "windows": []},
    ]


def _menu(lang: str = "zh-TW", rows: list[dict[str, Any]] | None = None) -> tuple[am.AccountMenus, am.Menu]:
    menus = am.AccountMenus()
    parsed = [am.AccountRow.from_window(r) for r in (rows if rows is not None else _rows())]
    active = next((r.id for r in parsed if r.active), am.DEFAULT_ID)
    return menus, menus.create(location_key="k", sender_id="7", lang=lang, agent_key="claude",
                               active_id=active, rows=parsed)


def test_the_current_account_shows_its_quota_and_reset_times() -> None:
    menus, menu = _menu()
    body = menus.body(menu, now=NOW)
    assert "✓ Work · 5 小時剩 72%（2 小時 10 分後重置）・每週剩 40%（12/18（週五）09:00 重置）・Fable 每週剩 30%" in body


def test_english_words_the_reset_times_its_own_way() -> None:
    menus, menu = _menu("en-US")
    body = menus.body(menu, now=NOW)
    assert ("✓ Work · 5-hour 72% left (resets in 2 h 10 min) · weekly 40% left (resets Fri 12/18, 9:00 AM)"
            " · Fable weekly 30% left") in body


def test_no_reading_says_the_quota_is_unknown() -> None:
    menus, menu = _menu()
    assert "Account 3 · 額度未知" in menus.body(menu, now=NOW)
    menus, menu = _menu("en-US")
    assert "Account 3 · quota unknown" in menus.body(menu, now=NOW)


def test_a_stale_reading_is_marked_as_the_buttons_mark_it() -> None:
    menus, menu = _menu()
    assert "second.user · 5 小時剩 ~97%（45 分後重置）・每週剩 ~81%（12/20（週日）21:30 重置）" in menus.body(menu, now=NOW)


def _labels(menus: am.AccountMenus, menu: am.Menu, now: datetime = NOW) -> list[str]:
    _body, rows = menus.render(menu, now=now)
    return [label for row in rows for label, _ in row]


def test_a_button_shows_when_the_deciding_window_resets() -> None:
    # 12-17: the user asked to see on the buttons when each account's quota comes back.
    # second.user: five-hour 97%, weekly 81% -> the weekly window decides, reset another day.
    menus, menu = _menu()
    assert _labels(menus, menu)[:2] == ["second.user · ~81% · 12/20 21:30 重置", "Account 3 · —"]


def test_a_reset_later_today_shows_the_clock_alone() -> None:
    rows = [{"id": "a", "label": "Work", "remaining": 72, "active": True, "windows": []},
            {"id": "b", "label": "neil", "remaining": 32, "windows": [
                {"kind": "session", "remaining": 32, "resetsAt": "2026-12-14T10:40:00Z"},
                {"kind": "weekly", "remaining": 80, "resetsAt": "2026-12-18T01:00:00Z"}]}]
    menus, menu = _menu(rows=rows)
    assert _labels(menus, menu)[0] == "neil · 32% · 18:40 重置"
    menus, menu = _menu("en-US", rows=rows)
    assert _labels(menus, menu)[0] == "neil · 32% · resets 6:40 PM"


def test_the_weekly_window_alone_shows_its_date() -> None:
    # The 12-17 reading: weekly used up, no five-hour window.
    rows = [{"id": "a", "label": "Work", "remaining": 72, "active": True, "windows": []},
            {"id": "b", "label": "navide.sponsor", "remaining": 0, "windows": [
                {"kind": "weekly", "remaining": 0, "resetsAt": "2026-12-18T04:00:00Z"},
                {"kind": "weekly-model", "remaining": 100, "resetsAt": "2026-12-18T04:00:00Z", "label": "Fable"}]}]
    menus, menu = _menu(rows=rows)
    assert _labels(menus, menu)[0] == "navide.sponsor · 0% · 12/18 12:00 重置"
    menus, menu = _menu("de-DE", rows=rows)
    assert _labels(menus, menu)[0] == "navide.sponsor · 0% · neu ab 18.12. 12:00"


def test_a_tie_takes_the_later_reset() -> None:
    rows = [{"id": "a", "label": "Work", "remaining": 72, "active": True, "windows": []},
            {"id": "b", "label": "neil", "remaining": 0, "windows": [
                {"kind": "session", "remaining": 0, "resetsAt": "2026-12-14T02:00:00Z"},
                {"kind": "weekly", "remaining": 0, "resetsAt": "2026-12-16T02:00:00Z"}]}]
    menus, menu = _menu(rows=rows)
    assert _labels(menus, menu)[0] == "neil · 0% · 12/16 10:00 重置"


def test_a_passed_reset_waits_for_a_fresh_reading() -> None:
    rows = [{"id": "a", "label": "Work", "remaining": 72, "active": True, "windows": []},
            {"id": "b", "label": "neil", "remaining": 0, "windows": [
                {"kind": "weekly", "remaining": 0, "resetsAt": "2026-12-13T23:00:00Z"}]}]
    menus, menu = _menu(rows=rows)
    assert _labels(menus, menu)[0] == "neil · ~0% · 已重置，待更新"


def test_no_reset_time_keeps_the_short_figure() -> None:
    rows = [{"id": "a", "label": "Work", "remaining": 72, "active": True, "windows": []},
            {"id": "b", "label": "neil", "remaining": 32, "windows": [
                {"kind": "session", "remaining": 32, "resetsAt": None}]},
            {"id": "c", "label": "gone", "remaining": 50, "signedOut": True, "windows": [
                {"kind": "session", "remaining": 50, "resetsAt": "2026-12-14T10:40:00Z"}]}]
    menus, menu = _menu(rows=rows)
    assert _labels(menus, menu)[:2] == ["neil · 32%", "gone · 尚未登入"]


def test_a_long_name_is_cut_so_the_time_stays() -> None:
    rows = [{"id": "a", "label": "Work", "remaining": 72, "active": True, "windows": []},
            {"id": "b", "label": "a-very-long-account-name-indeed", "remaining": 0, "windows": [
                {"kind": "weekly", "remaining": 0, "resetsAt": "2026-12-18T04:00:00Z"}]}]
    menus, menu = _menu(rows=rows)
    label = _labels(menus, menu)[0]
    assert label == "a-very-long-accou… · 0% · 12/18 12:00 重置" and len(label) <= am.BUTTON_MAX


@pytest.mark.parametrize("lang", sorted(am.STRINGS))
def test_every_language_words_the_button_reset(lang: str) -> None:
    assert "{when}" in am.STRINGS[lang]["b_reset"] and am.STRINGS[lang]["b_reset_due"]
    assert lang in am._BUTTON_TIME


def test_a_long_list_is_cut_to_the_message_limit() -> None:
    rows = [{"id": f"p-{i}", "label": f"account-number-{i:03d}-with-a-long-name", "remaining": 50,
             "stale": True, "signedOut": False, "active": i == 79, "windows": _full()} for i in range(80)]
    menus, menu = _menu(rows=rows)
    body = menus.body(menu, now=NOW)
    assert len(body.encode("utf-16-le")) // 2 <= am.BODY_MAX
    shown = sum(1 for line in body.splitlines() if "5 小時剩" in line)
    assert 0 < shown < 80
    assert f"還有 {80 - shown} 個帳號" in body
    assert "✓ account-number-079" in body  # the current account is never the one cut
    numbered = menus.body(menu, numbered=True, now=NOW)
    assert len(numbered.encode("utf-16-le")) // 2 <= am.BODY_MAX and "/account <編號>" in numbered


async def test_account_in_a_direct_chat_shows_every_account_s_quota(env: Env, monkeypatch) -> None:
    menu_info = {"status": "ok", "agentKey": "claude", "activeId": "p-work", "fixedCount": 0, "rows": _rows()}

    async def read(pane_id: str) -> dict[str, Any]:
        return dict(menu_info)

    env.m._seams.account_menu = read
    monkeypatch.setattr(am, "_now", lambda: NOW)
    await env.inbound("/account", direct=True)
    _, body, _buttons = env.tg.menus[-1]
    assert "目前：Work" in body
    assert "✓ Work · 5 小時剩 72%（2 小時 10 分後重置）" in body
    assert "Account 3 · 額度未知" in body
    await env.inbound("/account")  # a group chat: the numbered list carries the same detail
    assert any("3. Account 3 · 額度未知" in t for t in env.tg.texts())


@pytest.mark.parametrize("lang", sorted(am.STRINGS))
def test_every_language_formats_a_quota_line(lang: str) -> None:
    menus, menu = _menu(lang)
    body = menus.body(menu, now=NOW)
    assert "72%" in body and "30%" in body and "Fable" in body


# The App's usage badge words a reset with `usage.resets-in` / `turn-stats.quota-resets`;
# Telegram uses the same term in every language.
APP_RESET_TERM = {
    "zh-TW": "重置", "en-US": "resets", "ja-JP": "リセット", "zh-CN": "重置", "ko-KR": "초기화",
    "es-ES": "se restablece", "fr-FR": "réinitialisé", "de-DE": "zurückgesetzt",
    "pt-BR": "redefine", "ru-RU": "сброс", "vi-VN": "đặt lại",
}


@pytest.mark.parametrize("lang", sorted(am.STRINGS))
def test_reset_wording_matches_the_app(lang: str) -> None:
    term = APP_RESET_TERM[lang]
    menus, menu = _menu(lang)
    body = menus.body(menu, now=NOW)
    assert body.count(term) >= 2, body
    assert "重設" not in body
