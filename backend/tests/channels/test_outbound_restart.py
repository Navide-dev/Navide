"""A mirrored message a chat did not take is not lost: after a restart it goes out
(public interfaces only: the mirror, the adapter and a new manager on the same database)."""

from __future__ import annotations

from agent_team_backend.channels.base import Location

from .test_manager import Env, _until, env, fast_timers  # noqa: F401 — pytest fixtures

GROUP = Location("telegram", "default", "-100", "50", "api")


async def test_a_message_that_failed_to_send_goes_out_after_a_restart(env: Env, tmp_path) -> None:
    env.tg.fail_sends_after, env.tg.fail_times = len(env.tg.sent), 1
    env.m.mirror.post(GROUP, "turn result before the restart")
    await _until(lambda: env.tg.fail_sends_after is None)  # the send was tried and failed
    await env.m.wait_idle()
    assert "turn result before the restart" not in env.tg.texts()
    await env.m.stop()

    again = Env(tmp_path)  # the same database, as after quitting and reopening Navide
    again.fake.secrets.update(env.fake.secrets)
    try:
        await again.m.start()
        await _until(lambda: "telegram" in again.adapters
                     and "turn result before the restart" in again.tg.texts(), timeout=10.0)
        assert again.tg.sent[-1][0].chat_id == "-100"
    finally:
        await again.m.stop()
        again.db.close()
