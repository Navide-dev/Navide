"""A long reply goes as several text messages, in order and whole: never a preview plus a file."""

from __future__ import annotations

import re

from agent_team_backend.channels.text import chunk_for

from .test_manager import Env, _armed, _said, _until, env, fast_timers  # noqa: F401 — fixtures
from .test_media_flow import Media, _msg, media_env, ws  # noqa: F401 — fixtures
from .test_mirror import NO_THREADS, _pane, _set_verbosity, _use_directory

LINES = 1200
LONG = "\n".join(f"第 {i} 行：這是一段很長的回覆內容。" for i in range(LINES))


async def test_a_long_reply_goes_as_every_chunk_in_order_without_a_file(media_env: Env) -> None:
    assert len(chunk_for("telegram", LONG)) > 3  # longer than the old preview-and-file cutoff
    media_env.tg.rate_per_min = 6000  # type: ignore[attr-defined] — about content, not pacing
    m = Media(media_env.tg)  # the platform takes files: the reply must still not use one
    await _armed(media_env)
    before = len(media_env.tg.texts())
    media_env.turn_complete("pane-1", _msg(LONG))
    await _until(lambda: _said(media_env, f"第 {LINES - 1} 行"))
    await media_env.m.wait_idle()
    posted = media_env.tg.texts()[before:]
    assert m.files == []
    assert len(posted) == len(chunk_for("telegram", LONG))
    seen = [int(n) for chunk in posted for n in re.findall(r"第 (\d+) 行", chunk)]
    assert seen == list(range(LINES))  # every line once, in the order written
    assert not any("附件" in chunk for chunk in posted)


async def test_a_childs_long_result_below_full_verbosity_goes_whole_without_a_file(env: Env) -> None:
    env.tg.capabilities = NO_THREADS
    env.tg.rate_per_min = 6000  # type: ignore[attr-defined] — about content, not pacing
    m = Media(env.tg)
    _use_directory(env, [_pane("pane-1", "main"), _pane("pane-2", "tester", "pane-1")])
    await env.m.mirror.sync_lineage()
    _set_verbosity(env, "standard")
    before = len(env.tg.texts())
    env.turn_complete("pane-2", LONG)
    await _until(lambda: _said(env, f"第 {LINES - 1} 行"))
    await env.m.wait_idle()
    posted = env.tg.texts()[before:]
    assert m.files == []
    assert len(posted) > 1  # past one message: split, not cut
    seen = [int(n) for chunk in posted for n in re.findall(r"第 (\d+) 行", chunk)]
    assert seen == list(range(LINES))
    assert not any("附件" in chunk or "Navide 查看" in chunk for chunk in posted)


async def test_a_reply_of_a_few_chunks_is_still_split_in_order(media_env: Env) -> None:
    text = "\n".join(LONG.split("\n")[:300])
    assert 1 < len(chunk_for("telegram", text)) <= 3  # the size the old cutoff left alone
    m = Media(media_env.tg)
    await _armed(media_env)
    before = len(media_env.tg.texts())
    media_env.turn_complete("pane-1", _msg(text))
    await _until(lambda: _said(media_env, "第 299 行"))
    await media_env.m.wait_idle()
    posted = media_env.tg.texts()[before:]
    assert m.files == []
    assert len(posted) == len(chunk_for("telegram", text))
    seen = [int(n) for chunk in posted for n in re.findall(r"第 (\d+) 行", chunk)]
    assert seen == list(range(300))
