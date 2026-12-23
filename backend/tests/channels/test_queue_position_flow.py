"""A chat message sent while its pane is busy: the chat is told where it stands in the pane's
queue ("排第 N 則，前面還有 M 則"), the line follows the queue as it moves, and a long queue
of anyone's messages (agents included) is said once."""

from __future__ import annotations

from agent_team_backend.channels import manager as mgr_mod
from agent_team_backend.channels.base import ChannelSendError
from agent_team_backend.channels.manager import MSG_BACKLOG, MSG_RECEIVED_BUSY
from agent_team_backend.channels.notices import text as notice_text

from .test_manager import Env, _until, env, fast_timers  # noqa: F401 — fixtures

BUSY = {"exists": True, "busy": True, "display_status": "running"}


def _queued(hold: dict) -> dict:
    return {"status": "queued", "hold": hold}


async def test_busy_reply_says_the_position_in_the_queue(env: Env) -> None:
    env.fake.states["pane-1"] = BUSY
    env.fake.verdicts["k1"] = _queued({"key": "behind", "n": 3, "queued": 6})
    await env.inbound("while busy")
    assert notice_text("zh-TW", "queued_at", n=4, m=3) in env.tg.texts()


async def test_the_position_line_follows_the_queue_until_next(env: Env) -> None:
    env.fake.states["pane-1"] = BUSY
    env.fake.verdicts["k1"] = _queued({"key": "behind", "n": 2, "queued": 3})
    await env.inbound("while busy")
    status_id = str(len(env.tg.sent))
    env.fake.verdicts["k1"] = _queued({"key": "behind", "n": 1, "queued": 2})
    moved = notice_text("zh-TW", "queued_at", n=2, m=1)
    await _until(lambda: (status_id, moved) in env.tg.edits)
    env.fake.verdicts["k1"] = _queued({"key": "mid-turn", "queued": 1})
    nxt = notice_text("zh-TW", "queued_next")
    await _until(lambda: (status_id, nxt) in env.tg.edits)


async def test_no_position_reported_keeps_the_plain_busy_reply(env: Env) -> None:
    env.fake.states["pane-1"] = BUSY
    await env.inbound("while busy")
    assert env.tg.texts()[-1] == MSG_RECEIVED_BUSY


async def test_backlog_counts_the_whole_queue_not_only_chat_messages(env: Env) -> None:
    env.m._seams.pane_directory = lambda: [{"pane_id": "pane-1", "name": "指揮"}]
    env.fake.states["pane-1"] = BUSY
    total = mgr_mod.BACKLOG_NOTICE_AT + 2
    env.fake.verdicts["k1"] = _queued({"key": "mid-turn", "queued": total})
    await env.inbound("one chat message behind many agent ones")
    notice = MSG_BACKLOG.format(name="指揮", n=total)
    await _until(lambda: notice in env.tg.texts())
    assert env.tg.texts().count(notice) == 1


async def test_a_rate_limited_status_edit_waits_as_asked_and_goes_through(env: Env) -> None:
    env.fake.states["pane-1"] = BUSY
    env.fake.verdicts["k1"] = _queued({"key": "behind", "n": 2, "queued": 3})
    await env.inbound("while busy")
    status_id = str(len(env.tg.sent))
    real_edit = env.tg.edit_text
    tries: list[str] = []

    async def rate_limited_first(loc, message_id, text):  # noqa: ANN001
        tries.append(text)
        if len(tries) % 2:
            raise ChannelSendError("rate limited", retryable=True, retry_after=0.01)
        await real_edit(loc, message_id, text)

    env.tg.edit_text = rate_limited_first
    env.fake.verdicts["k1"] = _queued({"key": "behind", "n": 1, "queued": 2})
    moved = notice_text("zh-TW", "queued_at", n=2, m=1)
    await _until(lambda: (status_id, moved) in env.tg.edits)
    assert env.m._pending["pane-1"].status_failures == 0
