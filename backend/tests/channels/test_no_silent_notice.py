"""No "the pane has reported nothing" notice reaches a chat (removed 2026-12-12).

At 15:21:21 one pane broadcast a question to 31 panes and 30 of those messages
were withdrawn; 900 s later the chat bound to their parent got 24 copies of the
notice in one second. The user had never asked for the notice, and it gave them
nothing to act on, so it was removed.
"""

from __future__ import annotations

import asyncio

from agent_team_backend.channels.manager import MSG_WORKING

from .test_manager import (  # noqa: F401 — fixtures shared with the manager suite
    Env, _until, clocked, fast_timers,
)
from .test_mirror import _pane, _row, _set_verbosity, _use_directory

FIFTEEN_MINUTES_AND_MORE = 15 * 60 + 60


async def test_the_1212_broadcast_posts_nothing_to_the_chat(clocked) -> None:
    env, clock = clocked
    _set_verbosity(env, "standard")
    _use_directory(env, [_pane("pane-1", "main"), _pane("pane-9", "planner"),
                         *[_pane(f"kid-{i}", f"kid{i:02d}", "pane-1") for i in range(31)]])
    rows = [_row(f"b{i}", "planner", f"kid{i:02d}", "anyone on the test box?") for i in range(31)]
    env.m.mirror.on_message_rows(rows)
    env.m.mirror.on_message_rows([{**r, "status": "cancelled"} for r in rows[:30]])
    await _until(lambda: all(f"kid-{i}" in env.m._pending for i in range(31)))
    clock.t += FIFTEEN_MINUTES_AND_MORE
    await asyncio.sleep(0.3)
    assert env.tg.texts() == []


async def test_a_chat_message_with_a_silent_pane_gets_no_notice(clocked) -> None:
    env, clock = clocked
    await env.inbound("are you there")
    env.fake.verdicts["k1"] = {"status": "delivered"}
    await _until(lambda: MSG_WORKING in env.tg.texts())
    posted = list(env.tg.texts())
    clock.t += FIFTEEN_MINUTES_AND_MORE
    await asyncio.sleep(0.3)
    assert env.tg.texts() == posted
    assert "pane-1" in env.m._pending  # the run stays open: a late reply still lands
    env.turn_complete("pane-1", "here after all")
    await _until(lambda: any("here after all" in t for t in env.tg.texts()))
