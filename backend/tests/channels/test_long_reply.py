"""A long reply on a platform without files still arrives whole."""

from __future__ import annotations

from .test_manager import Env, _armed, _said, _until, env, fast_timers  # noqa: F401 — fixtures
from .test_media_flow import _msg, media_env, ws  # noqa: F401 — fixtures

LONG = "\n".join(f"第 {i} 行：這是一段很長的回覆內容。" for i in range(1200))


async def test_a_platform_without_files_gets_every_chunk(media_env: Env) -> None:
    media_env.tg.rate_per_min = 6000  # type: ignore[attr-defined] — about content, not pacing
    await _armed(media_env)
    media_env.turn_complete("pane-1", _msg(LONG))
    await _until(lambda: _said(media_env, "第 1199 行"))
    assert not _said(media_env, "完整內容見附件")
