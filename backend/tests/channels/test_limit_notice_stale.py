"""The "out of quota" chat notice only for a pane that is on the limit menu now (12-22).

After the account was switched and the panes were working again, a chat kept getting
"Claude is out of quota … The pane is stopped at the limit menu". The probe matched the
menu's words anywhere in the pane's last 8000 characters of scrollback, a menu long
answered or a screen replayed after a window reload included, and each new run (every
new chat message, every pane rebuilt by a reload) told the chat again.

The window now says whether the pane is parked on the menu (the menu is the live thing on
screen and the pane's quota flag is still up: paneParkedOnLimitMenu) and hands over that
screen; the chat is told once per limit, not once per run.
"""

from __future__ import annotations

import asyncio

from agent_team_backend.channels import notices

from .test_manager import Env, _said, _until, env, fast_timers  # noqa: F401 — fixtures
from .test_manager import _LIMIT_SCREEN

WAIT = "額度已用完"  # the zh-TW notice's marker
UNTIL_MS = 1_800_000_000_000.0


async def _run(env: Env, key: str = "k1", text: str = "long job") -> None:
    await env.inbound(text)
    env.fake.verdicts[key] = {"status": "delivered"}
    await _until(lambda: env.m._pending.get("pane-1") is not None
                 and env.m._pending["pane-1"].armed_at is not None)


async def _probes(env: Env, n: int) -> None:
    await _until(lambda: env.fake.limit_probes >= n)
    await asyncio.sleep(0.02)


def _told(env: Env) -> int:
    return sum(WAIT in t for t in env.tg.texts())


async def test_a_menu_only_in_the_scrollback_is_not_told(env: Env) -> None:
    """The old menu is still in the buffer (an answered menu, a replay after a reload),
    but the window says the pane is not on it now."""
    await _run(env)
    later = _LIMIT_SCREEN + "\n⏺ Switched account. Carrying on.\n\n✻ Worked for 3s\n❯ "
    env.fake.limit = {"buffer": later, "menu": False}
    await _probes(env, 3)
    assert _told(env) == 0


async def test_a_menu_left_on_screen_after_the_switch_is_not_told(env: Env) -> None:
    """The switch cleared the pane's quota flag; the window does not count the menu
    still drawn there as the pane being stopped (paneParkedOnLimitMenu)."""
    await _run(env)
    env.fake.limit = {"buffer": _LIMIT_SCREEN, "menu": False, "screen": ""}
    await _probes(env, 3)
    assert _told(env) == 0


async def test_the_live_menu_is_told_with_its_reset_time(env: Env) -> None:
    await _run(env)
    env.fake.limit = {"buffer": "", "menu": True, "screen": _LIMIT_SCREEN}
    await _until(lambda: _said(env, WAIT))
    notice = next(t for t in env.tg.texts() if WAIT in t)
    assert "Oct 16 at 12pm (Asia/Taipei) 重置" in notice
    assert notices.text("zh-TW", "usage_limit_menu") in notice


async def test_the_same_limit_is_not_told_again_in_the_next_run(env: Env) -> None:
    await _run(env)
    env.fake.limit = {"until": UNTIL_MS, "buffer": "", "menu": True, "screen": _LIMIT_SCREEN}
    await _until(lambda: _said(env, WAIT))
    env.turn_complete("pane-1", "first done")
    await _until(lambda: _said(env, "first done"))
    probes = env.fake.limit_probes
    await _run(env, "k2", "next job")
    await _probes(env, probes + 1)
    assert _told(env) == 1
    assert env.m._pending["pane-1"].limit_noticed  # known already: no more probing this run


async def test_a_new_limit_after_the_pane_recovered_is_told(env: Env) -> None:
    await _run(env)
    env.fake.limit = {"until": UNTIL_MS, "buffer": "", "menu": True, "screen": _LIMIT_SCREEN}
    await _until(lambda: _said(env, WAIT))
    env.turn_complete("pane-1", "first done")
    await _until(lambda: _said(env, "first done"))
    env.fake.limit = {"buffer": "", "menu": False}
    probes = env.fake.limit_probes
    await _run(env, "k2", "next job")
    await _probes(env, probes + 1)  # the pane is working again
    env.fake.limit = {"until": UNTIL_MS, "buffer": "", "menu": True, "screen": _LIMIT_SCREEN}
    await _until(lambda: _told(env) == 2)
