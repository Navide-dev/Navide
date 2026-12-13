"""Messages a chat did not take are kept on disk and sent again (channels.outbound):
backed off, picked up after a restart, dropped after 10 tries or 24 hours with the main
bot's direct chats told how many."""

from __future__ import annotations

import pytest

from agent_team_backend import error_ledger
from agent_team_backend.channels import manager as mgr_mod
from agent_team_backend.channels import outbound
from agent_team_backend.channels.base import Location
from agent_team_backend.channels.store import ChannelStore

from .test_manager import Env, _second_bot, _until, env, fast_timers  # noqa: F401 — pytest fixtures

GROUP = Location("telegram", "default", "-100", "50", "api")


class Wall:
    def __init__(self) -> None:
        self.t = 1_000_000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def wall(env: Env) -> Wall:
    w = Wall()
    env.m.outbound._wall = w  # noqa: SLF001
    return w


def _fail_next(adapter, times: int = 1) -> None:
    adapter.fail_sends_after = len(adapter.sent)
    adapter.fail_times = times


async def test_a_mirrored_message_that_failed_is_kept_and_sent_again(env: Env, wall: Wall) -> None:
    _fail_next(env.tg)
    env.m.mirror.post(GROUP, "turn result")
    await _until(lambda: env.store.outbound_count() == 1)
    assert "turn result" not in env.tg.texts()
    assert await env.m.outbound.run_due() == 0  # not due yet
    wall.t += outbound.next_delay(1)
    assert await env.m.outbound.run_due() == 1
    assert env.tg.texts()[-1] == "turn result" and env.store.outbound_count() == 0


async def test_a_kept_message_survives_a_restart(env: Env, wall: Wall) -> None:
    _fail_next(env.tg)
    env.m.mirror.post(GROUP, "before the restart")
    await _until(lambda: env.store.outbound_count() == 1)
    again = ChannelStore(env.db)
    assert again.due_outbound(wall.t + 3600, 10)[0]["text"] == "before the restart"


async def test_a_notice_that_failed_is_kept(env: Env, wall: Wall) -> None:
    env.store.remember_chat("telegram", mgr_mod._bot_key(env.tg), "7", "me", "direct", False, 1)  # noqa: SLF001
    env.store.bind("pane-dm", Location("telegram", "default", "7", "", "me"), verbosity="replies")
    _fail_next(env.tg)
    await env.m.notify_main_bot("pending_none")
    assert env.store.outbound_count() == 1
    wall.t += outbound.next_delay(1)
    await env.m.outbound.run_due()
    assert env.tg.sent[-1][0].chat_id == "7" and env.store.outbound_count() == 0


async def test_one_that_keeps_failing_is_dropped_and_the_user_told(env: Env, wall: Wall) -> None:
    env.store.remember_chat("telegram", mgr_mod._bot_key(env.tg), "7", "me", "direct", False, 1)  # noqa: SLF001
    env.store.bind("pane-dm", Location("telegram", "default", "7", "", "me"), verbosity="replies")
    b = await _second_bot(env)
    loc = Location("telegram", "bot-b1", "-200", "", "team")
    env.store.bind("pane-team", loc, verbosity="full")
    _fail_next(b, times=100)
    env.m.mirror.post(loc, "never arrives")
    await _until(lambda: env.store.outbound_count() == 1)
    for _ in range(outbound.RETRY_MAX_TRIES):
        wall.t += outbound.RETRY_CAP_S
        await env.m.outbound.run_due()
    assert env.store.outbound_count() == 0
    assert "1 則訊息一直送不到" in env.tg.sent[-1][1] and env.tg.sent[-1][0].chat_id == "7"


async def test_the_main_bots_own_lost_messages_go_to_the_error_ledger(env: Env, wall: Wall, monkeypatch) -> None:
    recorded: list[tuple] = []
    monkeypatch.setattr(error_ledger, "record", lambda *a, **k: recorded.append(a))
    _fail_next(env.tg, times=100)
    env.m.mirror.post(GROUP, "never arrives")
    await _until(lambda: env.store.outbound_count() == 1)
    before = len(env.tg.sent)
    wall.t += outbound.RETRY_FOR_S  # a day later: dropped on the next failure
    await env.m.outbound.run_due()
    assert env.store.outbound_count() == 0 and len(env.tg.sent) == before
    assert recorded and recorded[0][2] == "channels.outbound_lost"


def test_the_delay_grows_and_is_capped() -> None:
    assert outbound.next_delay(1) == outbound.RETRY_BASE_S
    assert outbound.next_delay(2) == 2 * outbound.RETRY_BASE_S
    assert outbound.next_delay(20) == outbound.RETRY_CAP_S



# --- sent again only where a new message would go (review A) ----------------------------


async def test_a_kept_message_is_not_sent_once_its_place_is_unbound(env: Env, wall: Wall) -> None:
    _fail_next(env.tg)
    env.m.mirror.post(GROUP, "for the old binding")
    await _until(lambda: env.store.outbound_count() == 1)
    env.store.unbind("pane-1")
    assert env.store.outbound_count() == 0  # unbinding forgets it
    wall.t += outbound.RETRY_CAP_S
    await env.m.outbound.run_due(everything=True)
    assert "for the old binding" not in env.tg.texts()


async def test_a_kept_message_is_dropped_when_the_binding_went_another_way(env: Env, wall: Wall) -> None:
    _fail_next(env.tg)
    env.m.mirror.post(GROUP, "for the old binding")
    await _until(lambda: env.store.outbound_count() == 1)
    with env.db.transaction() as cur:  # gone without unbind (a pane closed, a crash)
        cur.execute("DELETE FROM channel_bindings WHERE pane_id = 'pane-1'")
    await env.m.outbound.run_due(everything=True)
    assert "for the old binding" not in env.tg.texts() and env.store.outbound_count() == 0


async def test_a_kept_direct_message_is_dropped_once_its_sender_is_no_longer_allowed(env: Env, wall: Wall) -> None:
    env.store.remember_chat("telegram", mgr_mod._bot_key(env.tg), "7", "me", "direct", False, 1)  # noqa: SLF001
    env.store.bind("pane-dm", Location("telegram", "default", "7", "", "me"), verbosity="replies")
    _fail_next(env.tg)
    await env.m.notify_main_bot("pending_none")
    assert env.store.outbound_count() == 1
    env.store.remove_allow("telegram", "7")
    before = len(env.tg.sent)
    await env.m.outbound.run_due(everything=True)
    assert len(env.tg.sent) == before and env.store.outbound_count() == 0


async def test_pausing_a_commander_or_removing_a_bot_forgets_what_was_kept(env: Env, wall: Wall) -> None:
    b = await _second_bot(env)
    loc = Location("telegram", "bot-b1", "-200", "", "team")
    env.store.bind("pane-team", loc, verbosity="full")
    _fail_next(b)
    env.m.mirror.post(loc, "for the second bot")
    await _until(lambda: env.store.outbound_count() == 1)
    env.store.remove_account("telegram", "bot-b1")
    assert env.store.outbound_count() == 0
    _fail_next(env.tg)
    env.m.mirror.post(GROUP, "for a commander's chat")
    await _until(lambda: env.store.outbound_count() == 1)
    with env.db.transaction() as cur:
        cur.execute("UPDATE channel_bindings SET commander_id = 'cmd-1' WHERE pane_id = 'pane-1'")
    env.store.set_commander_paused("cmd-1", True)
    assert env.store.outbound_count() == 0


async def test_a_message_with_buttons_is_never_kept(env: Env, wall: Wall) -> None:
    _fail_next(env.tg)
    with pytest.raises(Exception):
        await env.m.mirror.send(GROUP, "pick one", buttons=[("OK", "nv1:x:1")], keep=True)
    env.m.outbound.keep(GROUP, "pick one", buttons=[("OK", "nv1:x:1")])
    assert env.store.outbound_count() == 0
    with env.db.transaction() as cur:  # nowhere to put them either
        cols = [r[1] for r in cur.execute("PRAGMA table_info(channel_outbound)").fetchall()]
    assert "buttons" not in cols


# --- a notice only worth reading soon is given up after an hour (review 2) ----------------


def _main_dm(env: Env) -> None:
    env.store.remember_chat("telegram", mgr_mod._bot_key(env.tg), "7", "me", "direct", False, 1)  # noqa: SLF001
    env.store.bind("pane-dm", Location("telegram", "default", "7", "", "me"), verbosity="replies")


async def test_an_urgent_notice_is_given_up_after_an_hour_and_never_sent_late(env: Env, wall: Wall) -> None:
    _main_dm(env)
    _fail_next(env.tg)
    await env.m.notify_account_needs_login("work")
    assert env.store.outbound_count() == 1
    before = len(env.tg.sent)
    wall.t += 3600 + 1  # an hour (outbound.URGENT_FOR_S), written out: the red run predates it
    await env.m.outbound.run_due(everything=True)
    assert env.store.outbound_count() == 0
    assert len(env.tg.sent) == before  # not sent late (and the main bot's own loss goes to the ledger)


async def test_the_mcp_endpoint_notice_is_kept_without_its_button(env: Env, wall: Wall) -> None:
    # Only worth reading soon, so a failed one is sent again within the hour: as text that
    # does not point at a button, never with its Restart tools button.
    from agent_team_backend.channels import quick_menu

    _main_dm(env)
    _fail_next(env.tg)
    await env.m.notify_mcp_endpoint_down()
    assert env.store.outbound_count() == 1
    wall.t += 600
    assert await env.m.outbound.run_due(everything=True) == 1
    loc, text = env.tg.sent[-1]
    assert text == quick_menu.text("zh-TW", "mcp_endpoint_down_late")
    assert "按下方" not in text and not env.tg.buttons.get(text)


async def test_the_mcp_endpoint_notice_kept_without_its_button_is_given_up_after_an_hour(
    env: Env, wall: Wall,
) -> None:
    _main_dm(env)
    _fail_next(env.tg)
    await env.m.notify_mcp_endpoint_down()
    before = len(env.tg.sent)
    wall.t += 3600 + 1  # an hour (outbound.URGENT_FOR_S), written out
    await env.m.outbound.run_due(everything=True)
    assert env.store.outbound_count() == 0 and len(env.tg.sent) == before


def test_every_language_says_the_late_mcp_notice_without_a_button() -> None:
    from agent_team_backend.channels import quick_menu

    for lang, strings in quick_menu.STRINGS.items():
        late, now = strings.get("mcp_endpoint_down_late"), strings["mcp_endpoint_down"]
        assert late and late != now, lang


async def test_a_lapsed_sign_in_notice_is_given_up_after_an_hour_too(env: Env, wall: Wall) -> None:
    _main_dm(env)
    _fail_next(env.tg)
    await env.m.notify_identity("bot", "needs-login", label="Main", platform="telegram")
    assert env.store.outbound_count() == 1
    before = len(env.tg.sent)
    wall.t += 3600 + 1  # an hour (outbound.URGENT_FOR_S), written out: the red run predates it
    await env.m.outbound.run_due(everything=True)
    assert env.store.outbound_count() == 0 and len(env.tg.sent) == before


async def test_an_urgent_notice_still_goes_out_within_the_hour(env: Env, wall: Wall) -> None:
    _main_dm(env)
    _fail_next(env.tg)
    await env.m.notify_app_unresponsive(5)
    wall.t += 1800
    assert await env.m.outbound.run_due(everything=True) == 1


async def test_an_ordinary_notice_is_still_tried_hours_later(env: Env, wall: Wall) -> None:
    _main_dm(env)
    _fail_next(env.tg)
    await env.m.notify_main_bot("pending_none")
    wall.t += 2 * 3600
    assert await env.m.outbound.run_due(everything=True) == 1


# --- a notice cut part way keeps only what did not go out (review 3) -----------------------


async def test_a_notice_that_failed_part_way_keeps_only_the_pieces_not_sent(env: Env, wall: Wall) -> None:
    _main_dm(env)
    dm = Location("telegram", "default", "7", "", "me")
    long = "\n".join(c * 4000 for c in "abc")  # three Telegram messages
    env.tg.fail_sends_after, env.tg.fail_times = len(env.tg.sent) + 1, 1  # the second piece fails
    with pytest.raises(Exception):
        await env.m.mirror.send(dm, long, keep=outbound.RETRY_FOR_S)
    assert [t[0] for _, t in env.tg.sent[-1:]] == ["a"]
    (row,) = env.store.due_outbound(float("inf"), 10)
    assert "a" not in row["text"] and row["text"].startswith("b") and row["text"].endswith("c")
    await env.m.outbound.run_due(everything=True)
    assert sum(t.count("a") for _, t in env.tg.sent) == 4000  # the first piece only once
    assert [t[0] for _, t in env.tg.sent[-2:]] == ["b", "c"]


async def test_a_resend_that_fails_part_way_keeps_only_the_rest(env: Env, wall: Wall) -> None:
    _main_dm(env)
    dm = Location("telegram", "default", "7", "", "me")
    env.m.outbound.keep(dm, "\n".join(c * 4000 for c in "xyz"))
    env.tg.fail_sends_after, env.tg.fail_times = len(env.tg.sent) + 1, 1
    await env.m.outbound.run_due(everything=True)
    (row,) = env.store.due_outbound(float("inf"), 10)
    assert row["text"].startswith("y") and "x" not in row["text"] and row["tries"] == 1
