"""A pane that is not online: the notice, the startup grace for a restart's backlog, and
waking the pane back onto its own conversation from the chat."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import time
from types import SimpleNamespace
from typing import Any

import pytest

import agent_team_backend.channels as channels_pkg
from agent_team_backend import change_gate
from agent_team_backend import prompt_skills as ps
from agent_team_backend.channels import account_menu
from agent_team_backend.channels import held
from agent_team_backend.channels import inbound
from agent_team_backend.channels import manager as mgr_mod
from agent_team_backend.channels import notices
from agent_team_backend.channels import registry
from agent_team_backend.channels import store as store_mod
from agent_team_backend.channels import wake
from agent_team_backend.channels.base import Capabilities, InboundMessage, Location
from agent_team_backend.channels.manager import (
    FRESH_CALLBACK, UNLINK_CALLBACK, UNLINK_CONFIRM_CALLBACK, UNLINK_KEEP_CALLBACK, WAKE_BUTTONS, WAKE_CALLBACK,
    fresh_buttons, unlink_buttons, wake_buttons,
)
from agent_team_backend.channels.store import ChannelStore
from agent_team_backend.db import Database
from agent_team_backend.profiles_store import CliProfilesStore

from .test_manager import Env, FakeClock, _make_env, _until, env, fast_timers  # noqa: F401 — pytest fixtures


async def test_offline_notice_no_longer_points_at_another_workspace(env: Env) -> None:
    env.fake.gone.add("pane-1")
    await env.inbound("hello?")
    assert env.tg.texts()[-1] == mgr_mod.MSG_OFFLINE
    assert "workspace" not in mgr_mod.MSG_OFFLINE
    for lang in ("zh-TW", "en-US", "ja-JP"):
        notice = wake.text(lang, "offline")
        assert "workspace" not in notice.lower() and "工作區" not in notice


async def test_offline_notice_follows_the_navide_language(env: Env) -> None:
    env.fake.gone.add("pane-1")
    for lang in ("en-US", "ja-JP", "zh-TW"):
        env.fake.settings = {"agent-team:language": lang}
        await env.inbound("hello?")
        assert env.tg.texts()[-1] == wake.text(lang, "offline")


async def test_a_restarts_backlog_waits_for_its_pane_instead_of_being_dropped(env: Env, monkeypatch) -> None:
    # Right after a restart Telegram hands over what queued while Navide was down, before
    # the windows have registered their panes again.
    monkeypatch.setattr(mgr_mod, "STARTUP_GRACE_S", 5.0)
    monkeypatch.setattr(mgr_mod, "STARTUP_POLL_S", 0.01)
    env.fake.gone.add("pane-1")
    await env.inbound("sent while Navide was closed", wait=False)
    await asyncio.sleep(0.05)
    assert env.fake.delivered == []
    env.fake.gone.clear()  # the window is back
    await _until(lambda: bool(env.fake.delivered))
    assert env.fake.delivered[0][:2] == ("pane-1", "sent while Navide was closed")
    assert mgr_mod.MSG_OFFLINE not in env.tg.texts()


async def test_past_the_startup_grace_an_offline_pane_is_answered_at_once(env: Env, monkeypatch) -> None:
    monkeypatch.setattr(mgr_mod, "STARTUP_GRACE_S", 5.0)
    monkeypatch.setattr(mgr_mod, "STARTUP_POLL_S", 0.01)
    env.m._started_at -= 10.0
    env.fake.gone.add("pane-1")
    await asyncio.wait_for(env.inbound("hello?"), 1.0)
    assert env.tg.texts()[-1] == mgr_mod.MSG_OFFLINE


# --- waking ---------------------------------------------------------------------


class FakeWake:
    """The wake seams: what a woken pane comes back as, and every wake asked for."""

    def __init__(self, env: Env) -> None:
        self.env = env
        self.windows = True
        self.target = {"workspace_path": "/ws", "session_id": "sess-1"}
        self.result: dict[str, Any] = {"ok": True, "pane_id": "pane-1b"}
        self.calls: list[tuple[str, str, str]] = []
        self.gate: asyncio.Event | None = None

    async def wake(self, pane_id: str, workspace_path: str, session_id: str, *,
                   automatic: bool = False, **_confirmed: Any) -> dict[str, Any]:
        self.automatic = automatic
        self.calls.append((pane_id, workspace_path, session_id))
        if self.gate is not None:
            await self.gate.wait()
        if self.result.get("ok"):
            self.env.fake.gone.discard(self.result["pane_id"])
        return dict(self.result)

    def install(self) -> "FakeWake":
        self.env.m._seams = dataclasses.replace(
            self.env.m._seams, wake=self.wake, windows_open=lambda: self.windows,
            wake_target=lambda _pane_id: dict(self.target))
        return self


def _wakeable(env: Env) -> FakeWake:
    """pane-1 was seen online on /ws with conversation sess-1, then went offline."""
    fw = FakeWake(env).install()
    env.store.set_wake_target("pane-1", "/ws", "sess-1")
    env.fake.gone.add("pane-1")
    return fw


def _zh(key: str, **kw: Any) -> str:
    return wake.text("zh-TW", key, **kw)


async def _press_wake(env: Env, **kw: Any) -> None:
    await env.inbound("", callback=WAKE_CALLBACK, **kw)


def _no_buttons(env: Env) -> None:
    env.tg.capabilities = Capabilities(threads=True, create_location=True, edit=True, typing=True,
                                       buttons=False, text_limit=4000)


def test_v6_gives_old_bindings_no_wake_target_and_keeps_one_across_a_rename(tmp_path) -> None:
    db = Database(tmp_path / "n.db")
    for version, fn in ((1, store_mod._v1), (2, store_mod._v2), (3, store_mod._v3), (4, store_mod._v4),
                        (5, store_mod._v5)):
        db.migrate("channels", version, fn)
    with db.transaction() as cur:
        cur.execute("INSERT INTO channel_bindings (pane_id, platform, account, chat_id, thread_id, title,"
                    " created_at) VALUES ('p1', 'telegram', 'default', '-1', '5', 't', 9)")
    s = ChannelStore(db)
    assert db.schema_version("channels") == 14
    [b] = s.bindings()
    assert (b.workspace_path, b.session_id) == ("", "")
    assert s.set_wake_target("p1", "/ws", "sess-1")
    assert s.rename_pane("p1", "p2")
    [b] = s.bindings()
    assert (b.pane_id, b.workspace_path, b.session_id) == ("p2", "/ws", "sess-1")
    assert "workspace_path" not in b.public()  # the renderer's binding shape is unchanged
    db.close()


async def test_an_online_pane_records_its_workspace_and_conversation(env: Env) -> None:
    fw = FakeWake(env).install()
    await env.inbound("hello")
    await _until(lambda: (env.store.bindings()[0].workspace_path, env.store.bindings()[0].session_id)
                 == ("/ws", "sess-1"))
    fw.target = {"workspace_path": "/ws", "session_id": "sess-2"}  # a new conversation in the pane
    await env.inbound("again")
    await _until(lambda: env.store.bindings()[0].session_id == "sess-2")
    fw.target = {"workspace_path": "/ws", "session_id": ""}  # not known yet: keep the last one
    await env.inbound("and again")
    await asyncio.sleep(0.05)
    assert env.store.bindings()[0].session_id == "sess-2"


async def test_binding_a_pane_records_its_wake_target(env: Env) -> None:
    FakeWake(env).install()
    assert (await env.m.bind("pane-2", "p2", "telegram", "existing", "-100", "70"))["ok"]
    b = next(b for b in env.store.bindings() if b.pane_id == "pane-2")
    assert (b.workspace_path, b.session_id) == ("/ws", "sess-1")


async def test_a_binding_without_a_wake_target_is_only_told_as_before(env: Env) -> None:
    fw = FakeWake(env).install()
    env.fake.gone.add("pane-1")
    await env.inbound("hello?")
    assert env.tg.texts()[-1] == mgr_mod.MSG_OFFLINE
    # Nothing to wake; the chat can still let the pane go.
    assert env.tg.buttons.get(mgr_mod.MSG_OFFLINE) == unlink_buttons("zh-TW")
    await _press_wake(env)
    assert fw.calls == []


async def test_offline_pane_offers_a_wake_and_keeps_the_message(env: Env) -> None:
    fw = _wakeable(env)
    await env.inbound("please run the tests")
    notice = _zh("offline_wake", minutes=int(wake.STASH_TTL_S // 60))
    assert env.tg.texts()[-1] == notice
    assert env.tg.buttons[notice] == WAKE_BUTTONS
    assert env.fake.delivered == [] and fw.calls == []


async def test_pressing_wake_resumes_the_pane_and_sends_the_kept_message(env: Env) -> None:
    fw = _wakeable(env)
    await env.inbound("please run the tests")
    await _press_wake(env)
    assert fw.calls == [("pane-1", "/ws", "sess-1")]
    texts = env.tg.texts()
    assert _zh("waking") in texts and texts.index(_zh("waking")) < texts.index(_zh("woke_sent", count=1))
    assert env.fake.delivered[-1][:2] == ("pane-1b", "please run the tests")
    assert [b.pane_id for b in env.store.bindings()] == ["pane-1b"]
    await env.inbound("next")  # the chat drives the woken pane from now on
    assert env.fake.delivered[-1][:2] == ("pane-1b", "next")


async def test_a_buttonless_platform_wakes_with_the_typed_command(env: Env) -> None:
    fw = _wakeable(env)
    _no_buttons(env)
    await env.inbound("hello")
    assert "/wake" in env.tg.texts()[-1]
    await env.inbound("/wake")
    assert fw.calls and env.fake.delivered[-1][:2] == ("pane-1b", "hello")


async def test_no_navide_window_is_only_explained(env: Env) -> None:
    fw = _wakeable(env)
    fw.windows = False
    await env.inbound("hello")
    assert env.tg.texts()[-1] == _zh("no_window")
    await _press_wake(env)
    assert env.tg.texts()[-1] == _zh("no_window") and fw.calls == []
    fw.windows = True
    await _press_wake(env)
    assert env.fake.delivered == []  # nothing was kept while no window could wake it


async def test_stop_on_an_offline_pane_is_not_kept(env: Env) -> None:
    fw = _wakeable(env)
    await env.inbound("stop")
    assert env.tg.texts()[-1] == _zh("offline_wake_nothing_kept")
    assert env.fake.interrupts == []
    await _press_wake(env)
    assert fw.calls and env.fake.delivered == [] and env.tg.texts()[-1] == _zh("woke")


@pytest.mark.parametrize(("result", "expected"), [
    ({"ok": False, "code": "quota", "agent": "claude", "started": False}, _zh("quota_switch", agent="claude")),
    ({"ok": False, "code": "unknown-session-id", "started": False},
     _zh("unresumable", reason=_zh("reason_unavailable"))),
    ({"ok": False, "code": "fresh-refused", "started": True}, _zh("unresumable", reason=_zh("reason_fresh"))),
    ({"ok": False, "code": "window-not-ready", "started": True}, _zh("failed", reason=_zh("reason_window"))),
    ({"ok": False, "code": "session-open-elsewhere", "started": False}, _zh("open_elsewhere")),
    ({"ok": False, "code": "key-account-unclear", "started": False}, _zh("key_account")),
    # "Ask every time": the chat asks the window's question instead (test_wake_from_chat).
    ({"ok": False, "code": "ask-refused", "started": False}, _zh("ask_scope")),
])
async def test_a_refused_wake_says_why_and_sends_nothing(env: Env, result, expected) -> None:
    fw = _wakeable(env)
    fw.result = result
    await env.inbound("hello")
    await _press_wake(env)
    assert env.tg.texts()[-1] == expected
    assert env.fake.delivered == [] and [b.pane_id for b in env.store.bindings()] == ["pane-1"]


async def test_a_wake_onto_an_api_key_says_it_is_billed(env: Env) -> None:
    fw = _wakeable(env)
    fw.result = {"ok": True, "pane_id": "pane-1b", "paid": True}
    await _press_wake(env)
    assert _zh("woke_paid") in env.tg.texts()


async def test_any_other_wake_says_nothing_about_billing(env: Env) -> None:
    _wakeable(env)
    await _press_wake(env)
    assert _zh("woke") in env.tg.texts()
    assert _zh("woke_paid") not in env.tg.texts()


async def test_a_wake_refused_up_front_does_not_start_the_cooldown(env: Env) -> None:
    fw = _wakeable(env)
    fw.result = {"ok": False, "code": "quota", "agent": "claude", "started": False}
    await _press_wake(env)
    await _press_wake(env)
    assert len(fw.calls) == 2


async def test_fifteen_wakes_a_day_all_go_through_and_the_cooldown_stays(tmp_path) -> None:
    clock = FakeClock()
    env = await _make_env(tmp_path, clock)
    try:
        fw = _wakeable(env)
        # A failed wake that got as far as opening something: the short cooldown.
        fw.result = {"ok": False, "code": "window-not-ready", "started": True}
        await _press_wake(env)
        await _press_wake(env)
        assert len(fw.calls) == 1
        assert env.tg.texts()[-1] == _zh("cooldown", wait=int(wake.FAILED_COOLDOWN_S) + 1)
        fw.result = {"ok": True, "pane_id": "pane-1b"}
        # No daily cap: one binding woken fifteen times in a day, each one goes through.
        for n in range(15):
            clock.t += wake.COOLDOWN_S
            env.fake.gone.update({"pane-1", "pane-1b"})  # closed again at the computer
            await _press_wake(env)
            assert len(fw.calls) == n + 2
            assert env.tg.texts()[-1] == _zh("woke")
        # A second wake within 5 minutes of the last is still refused by the cooldown.
        env.fake.gone.update({"pane-1", "pane-1b"})
        await _press_wake(env)
        assert len(fw.calls) == 16
        assert env.tg.texts()[-1] == _zh("cooldown", wait=int(wake.COOLDOWN_S) + 1)
    finally:
        await env.m.stop()
        env.db.close()


async def test_a_failed_wake_cools_down_briefly_and_a_successful_one_fully(tmp_path) -> None:
    # The Linux VM round: a wake that failed at once ("the window did not answer") still made
    # the chat wait out the full cooldown before it could try again.
    clock = FakeClock()
    env = await _make_env(tmp_path, clock)
    env.m._wake_limits.today = lambda: "today"
    try:
        fw = _wakeable(env)
        fw.result = {"ok": False, "code": "window-timeout", "started": True}
        await _press_wake(env)
        clock.t += wake.FAILED_COOLDOWN_S - 1
        await _press_wake(env)
        assert len(fw.calls) == 1 and env.tg.texts()[-1] == _zh("cooldown", wait=2)
        clock.t += 1
        await _press_wake(env)
        assert len(fw.calls) == 2
        # Brought back: the full cooldown, as before.
        clock.t += wake.FAILED_COOLDOWN_S
        fw.result = {"ok": True, "pane_id": "pane-1b"}
        await _press_wake(env)
        assert len(fw.calls) == 3 and _zh("woke") in env.tg.texts()
        env.fake.gone.add("pane-1b")
        clock.t += wake.FAILED_COOLDOWN_S
        await _press_wake(env)
        assert len(fw.calls) == 3
        assert env.tg.texts()[-1] == _zh("cooldown", wait=int(wake.COOLDOWN_S - wake.FAILED_COOLDOWN_S) + 1)
    finally:
        await env.m.stop()
        env.db.close()


async def test_only_one_pane_wakes_at_a_time(env: Env) -> None:
    fw = _wakeable(env)
    env.store.bind("pane-2", Location("telegram", "default", "-100", "51", "other"))
    env.store.set_wake_target("pane-2", "/ws", "sess-2")
    env.fake.gone.add("pane-2")
    fw.gate = asyncio.Event()
    await _press_wake(env, wait=False)
    await _until(lambda: len(fw.calls) == 1)
    await _press_wake(env, thread="51", wait=False)  # wait_idle would wait for the gated wake too
    await _until(lambda: _zh("busy") in env.tg.texts())
    assert len(fw.calls) == 1
    fw.gate.set()
    await env.m.wait_idle()
    assert _zh("woke") in env.tg.texts()


async def test_a_wake_press_after_the_pane_came_back_sends_what_was_kept(env: Env) -> None:
    fw = _wakeable(env)
    await env.inbound("kept while offline")
    env.fake.gone.discard("pane-1")  # back on its own
    await _press_wake(env)
    assert env.tg.texts()[-1] == _zh("already_online") and fw.calls == []
    assert env.fake.delivered[-1][:2] == ("pane-1", "kept while offline")


async def test_a_typed_wake_for_an_online_pane_is_answered_not_sent_to_the_cli(env: Env) -> None:
    # A platform without buttons is told to type /wake; the pane may come back before it is sent.
    fw = FakeWake(env).install()
    for text in ("/wake", "/wake@navide_bot"):
        await env.inbound(text)
        assert env.tg.texts()[-1] == _zh("already_online")
    assert env.fake.delivered == [] and fw.calls == []


def _not_live(env: Env, fw: FakeWake) -> None:
    """pane-1 is still in the registry, but only as a restore placeholder or offline."""
    env.store.set_wake_target("pane-1", "/ws", "sess-1")
    env.m._seams = dataclasses.replace(env.m._seams, pane_live=lambda pane_id: pane_id != "pane-1")


async def test_a_wake_press_for_a_restored_placeholder_wakes_it(env: Env) -> None:
    fw = FakeWake(env).install()
    _not_live(env, fw)
    await _press_wake(env)
    assert fw.calls == [("pane-1", "/ws", "sess-1")]
    assert _zh("already_online") not in env.tg.texts()


async def test_a_typed_wake_for_a_pane_whose_window_just_closed_wakes_it(env: Env) -> None:
    fw = FakeWake(env).install()
    _not_live(env, fw)
    await env.inbound("/wake")
    assert fw.calls == [("pane-1", "/ws", "sess-1")]
    assert _zh("already_online") not in env.tg.texts()


async def test_a_wake_for_a_live_pane_is_still_answered_online(env: Env) -> None:
    fw = FakeWake(env).install()
    env.store.set_wake_target("pane-1", "/ws", "sess-1")
    env.m._seams = dataclasses.replace(env.m._seams, pane_live=lambda _pane_id: True)
    await _press_wake(env)
    assert env.tg.texts()[-1] == _zh("already_online") and fw.calls == []


async def test_a_plain_message_to_a_placeholder_opens_it_and_goes_in(env: Env) -> None:
    # A restore placeholder has no CLI behind it: delivering would leave the message queued
    # for good (2026-12-12 TG report). It is opened for the message.
    fw = FakeWake(env).install()
    _not_live(env, fw)
    env.m._seams = dataclasses.replace(env.m._seams, pane_placeholder=lambda pane_id: pane_id == "pane-1")
    await env.inbound("hello")
    assert fw.calls == [("pane-1", "/ws", "sess-1")]
    assert env.fake.delivered[-1][:2] == ("pane-1b", "hello")
    assert _zh("offline_wake", minutes=int(wake.STASH_TTL_S // 60)) not in env.tg.texts()


async def test_a_placeholder_on_a_paid_key_still_asks_first(env: Env) -> None:
    fw = FakeWake(env).install()
    _not_live(env, fw)
    env.m._seams = dataclasses.replace(env.m._seams, pane_placeholder=lambda _pane_id: True,
                                       wake_paid=lambda _ws, _sid: True)
    await env.inbound("hello")
    assert env.tg.texts()[-1] == _zh("offline_wake", minutes=int(wake.STASH_TTL_S // 60))
    assert fw.calls == [] and env.fake.delivered == []


async def test_a_placeholder_that_does_not_open_keeps_the_message_for_the_button(env: Env) -> None:
    fw = FakeWake(env).install()
    _not_live(env, fw)
    env.m._seams = dataclasses.replace(env.m._seams, pane_placeholder=lambda pane_id: pane_id == "pane-1")
    fw.result = {"ok": False, "code": "window-refused", "started": False}
    await env.inbound("hello")
    assert len(fw.calls) == 1 and env.fake.delivered == []
    # Why it did not open, and that the message is kept.
    assert env.tg.texts()[-1] == wake.outcome_text("zh-TW", fw.result) + _KEPT
    fw.result = {"ok": True, "pane_id": "pane-1b"}
    await _press_wake(env)
    assert env.fake.delivered[-1][:2] == ("pane-1b", "hello")


async def test_a_plain_message_to_a_pane_in_its_offline_grace_is_still_delivered(env: Env) -> None:
    # Its window just closed and may come back: unchanged, the message waits in its queue.
    fw = FakeWake(env).install()
    _not_live(env, fw)
    await env.inbound("hello")
    assert env.fake.delivered[-1][:2] == ("pane-1", "hello") and fw.calls == []


async def test_a_typed_wake_after_the_pane_came_back_sends_what_was_kept(env: Env) -> None:
    fw = _wakeable(env)
    await env.inbound("kept while offline")
    env.fake.gone.discard("pane-1")  # back on its own
    await env.inbound("/wake")
    assert env.tg.texts()[-1] == _zh("already_online") and fw.calls == []
    assert [d[1] for d in env.fake.delivered] == ["kept while offline"]


async def test_a_pane_back_on_its_own_gets_the_kept_messages_first(env: Env) -> None:
    _wakeable(env)
    await env.inbound("old one")
    await env.inbound("old two")
    env.fake.gone.discard("pane-1")  # the user opened the window at the computer
    await env.inbound("new")
    assert [d[1] for d in env.fake.delivered] == ["old one", "old two", "new"]


async def test_the_offline_reply_states_the_keeping_limits(env: Env) -> None:
    _wakeable(env)
    await env.inbound("hello")
    for lang in ("zh-TW", "en-US", "ja-JP"):
        notice = wake.text(lang, "offline_wake", minutes=int(wake.STASH_TTL_S // 60))
        assert str(int(wake.STASH_TTL_S // 60)) in notice
    assert env.tg.texts()[-1] == _zh("offline_wake", minutes=int(wake.STASH_TTL_S // 60))


async def test_fifty_kept_messages_all_go_in_in_order_on_a_wake(env: Env) -> None:
    _wakeable(env)
    texts = [f"kept {n}" for n in range(50)]
    for text in texts:
        await env.inbound(text)
    await _press_wake(env)
    assert [d[1] for d in env.fake.delivered] == texts


async def test_expired_kept_messages_are_reported_not_dropped_silently(tmp_path) -> None:
    clock = FakeClock()
    env = await _make_env(tmp_path, clock)
    try:
        _wakeable(env)
        await env.inbound("too old")
        clock.t += wake.STASH_TTL_S + 1
        await env.inbound("fresh")
        await _press_wake(env)
        assert [d[1] for d in env.fake.delivered] == ["fresh"]
        minutes = int(wake.STASH_TTL_S // 60)
        assert _zh("not_sent_expired", minutes=minutes, count=1, items="「too old」") in env.tg.texts()
    finally:
        await env.m.stop()
        env.db.close()


async def test_kept_messages_lost_to_a_restart_are_reported(env: Env) -> None:
    # Previews an older Navide saved for kept messages it did not keep across a restart.
    env.store.set_kept_previews({"telegram:default:-100:50": ["kept before the restart"]})
    factory = env.m._factory_for
    await env.m.stop()
    restarted = mgr_mod.ChannelManager(env.store, env.fake.seams(), factory_for=factory, clock=env.clock)
    env.m = restarted
    await restarted.start()
    await restarted.wait_idle()
    assert _zh("not_sent_restart", count=1, items="「kept before the restart」") in env.tg.texts()
    # Told once: a second restart has nothing left to report.
    await restarted.stop()
    again = mgr_mod.ChannelManager(env.store, env.fake.seams(), factory_for=factory, clock=env.clock)
    env.m = again
    await again.start()
    await again.wait_idle()
    assert env.tg.texts().count(_zh("not_sent_restart", count=1, items="「kept before the restart」")) == 0


async def test_a_turn_end_refreshes_the_wake_target(env: Env) -> None:
    # A new conversation started in the window, not through the chat, is what a later wake resumes.
    fw = FakeWake(env).install()
    env.store.set_wake_target("pane-1", "/ws", "sess-1")
    fw.target = {"workspace_path": "/ws", "session_id": "sess-9"}
    env.turn_complete("pane-1", "done")
    await _until(lambda: env.store.bindings()[0].session_id == "sess-9")


def test_wake_texts_exist_in_every_language() -> None:
    keys = set(wake.STRINGS["zh-TW"])
    for lang in ps.LANGUAGES:
        assert set(wake.STRINGS[lang]) == keys


# --- the real wake seam ---------------------------------------------------------


class _Record(SimpleNamespace):
    pass


class _Entry(SimpleNamespace):
    """A messaging-registry entry: connected unless the test says otherwise."""

    offline = False


@pytest.fixture
def seam(monkeypatch, tmp_path):
    """wake_pane against fakes for the window, the registry, the pane records and the MCP tools."""
    from agent_team_backend import agent_messaging, app, quota_failover
    from agent_team_backend.mcp_server import server as mcp

    state = SimpleNamespace(
        windows={"w1"}, records=[_Record(pane_id="old-1", agent="claude", session_id="sess-1",
                                         spawn_status="spawned", custom_name="api", auto_name="")],
        registry={}, refusal=None, exhausted=False, probe=True, opened_ws=[], placeholder_calls=[],
        placeholder={"ok": True, "reason": "opened", "launched_session_id": "sess-1"}, spawns=[],
        settings={}, spawn_answer=None, retired=[], successors=[], broadcasts=[], workspace_gone=False)
    monkeypatch.setattr(app, "live_main_window_ids", lambda: set(state.windows))
    monkeypatch.setattr(channels_pkg, "_workspace_missing", lambda _ws: state.workspace_gone)

    async def broadcast_main_windows(event):
        state.broadcasts.append(event)

    monkeypatch.setattr(app, "broadcast_main_windows", broadcast_main_windows)
    def unspawn(ws, *, pane_id, successor=""):
        state.retired.append(pane_id)
        state.successors.append(successor)
        for record in state.records:
            if record.pane_id == pane_id:
                record.spawn_status = "removed"
        return SimpleNamespace(panes=state.records), True

    monkeypatch.setattr(app, "project_store", SimpleNamespace(
        peek=lambda ws: SimpleNamespace(panes=state.records) if ws == "/ws" else None,
        record_pane_unspawn_by_id=unspawn), raising=False)
    monkeypatch.setattr(app, "ui_settings_store", SimpleNamespace(get=lambda: dict(state.settings)),
                        raising=False)
    monkeypatch.setattr(app, "cli_profiles_store", CliProfilesStore(
        path=tmp_path / "cli-profiles.json", profiles_root=tmp_path / "root"))
    monkeypatch.setattr(agent_messaging, "current", lambda pid: state.registry.get(pid))
    monkeypatch.setattr(mcp, "_refuse_unresumable_session", lambda *a: state.refusal)

    async def usage(agent_key):
        return {"agent": agent_key}

    monkeypatch.setattr(mcp, "_cached_usage_snapshot", usage)
    monkeypatch.setattr(quota_failover, "snapshot_exhausted", lambda snap, now=None: state.exhausted)

    async def probe(ws, timeout):
        return state.probe

    async def workspace_open(path, ctx):
        state.opened_ws.append(path)
        state.probe = True
        return {"ok": True, "path": path, "ready": True}

    async def open_placeholder(entry, *, require_resume=False):
        state.placeholder_calls.append((entry.pane_id, require_resume))
        if not state.placeholder["ok"]:
            return {**state.placeholder, "pane": entry}
        return {**state.placeholder, "pane": _Entry(pane_id="new-1", realized=True)}

    async def open_agent(*a, **kw):
        state.spawns.append((a, kw))
        if state.spawn_answer is not None:
            return state.spawn_answer
        # The window writes the new pane's record (the lineage hand-off waits for it).
        state.records.append(_Record(pane_id="spawned-1", agent="claude", session_id=kw.get("session_id"),
                                     spawn_status="spawned", custom_name="", auto_name=""))
        return {"ok": True, "pane_id": "spawned-1", "resumed_session_id": kw.get("session_id")}

    monkeypatch.setattr(mcp, "_probe_window", probe)
    monkeypatch.setattr(mcp, "workspace_open", workspace_open)
    monkeypatch.setattr(mcp, "_open_placeholder", open_placeholder)
    monkeypatch.setattr(mcp, "cli_open_agent", open_agent)
    monkeypatch.setattr(channels_pkg, "_host_ctx", lambda: None)
    monkeypatch.setattr(channels_pkg, "WAKE_PANE_WAIT_S", 0.05)
    monkeypatch.setattr(channels_pkg, "WAKE_HELD_GRACE_S", 0.02)
    monkeypatch.setattr(channels_pkg, "WAKE_PANE_POLL_S", 0.01)
    monkeypatch.setattr(channels_pkg, "WAKE_SUCCESSOR_WAIT_S", 0.05)
    monkeypatch.setattr(channels_pkg, "WAKE_SUCCESSOR_POLL_S", 0.01)
    return state


async def test_seam_refuses_up_front_without_opening_anything(seam) -> None:
    seam.windows = set()
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == {
        "ok": False, "code": "no-window", "started": False}
    seam.windows = {"w1"}
    # A pane with no record of its own and a conversation nobody holds (a pane's own record
    # would give its latest conversation instead: test_pane_succession_wake).
    assert (await channels_pkg.wake_pane("old-9", "/ws", "sess-other"))["code"] == "no-record"
    seam.refusal = {"ok": False, "error_code": "unknown-session-id"}
    assert (await channels_pkg.wake_pane("old-1", "/ws", "sess-1"))["code"] == "unknown-session-id"
    seam.refusal = None
    seam.exhausted = True
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == {
        "ok": False, "code": "quota", "agent": "claude", "started": False}
    assert seam.opened_ws == [] and seam.placeholder_calls == [] and seam.spawns == []


def _key(agent: str = "claude", name: str = "key") -> str:
    from agent_team_backend import app

    return app.cli_profiles_store.create_api_key(
        agent_key=agent, name=name, last4="7F2A", monthly_reminder_usd=None)["id"]


def _login(agent: str = "claude") -> str:
    from agent_team_backend import app

    return app.cli_profiles_store.create(agent_key=agent, name="Work")["id"]


def _pane_on(seam, pin: str, agent: str = "claude") -> None:
    seam.records[0].profile_id = pin
    seam.records[0].agent = agent
    seam.registry["old-1"] = _Entry(pane_id="old-1", realized=False)


def _pane_default(profile_id: str) -> None:
    from agent_team_backend import app

    app.cli_profiles_store.set_pane_default("claude", profile_id)


def _nothing_opened(seam) -> bool:
    return seam.opened_ws == [] and seam.placeholder_calls == [] and seam.spawns == []


UNCLEAR = {"ok": False, "code": "key-account-unclear", "started": False}


async def test_seam_wakes_a_key_pane_though_the_subscription_ran_out(seam) -> None:
    key = _key()
    _pane_default(key)
    _pane_on(seam, key)
    seam.exhausted = True
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == {
        "ok": True, "pane_id": "new-1", "paid": True}


async def test_seam_never_spends_a_key_for_a_wake_nobody_asked_for(seam) -> None:
    key = _key()
    _pane_default(key)
    _pane_on(seam, key)
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1", automatic=True) == {
        "ok": False, "code": "paid-confirm", "started": False}
    # Nor when the chat last learnt an older conversation (taken over: test_pane_succession_wake).
    assert (await channels_pkg.wake_pane("old-1", "/ws", "sess-0", automatic=True))["code"] == "paid-confirm"
    assert _nothing_opened(seam)


async def test_seam_says_billed_when_a_key_pane_comes_back_without_a_placeholder(seam) -> None:
    key = _key()
    _pane_default(key)
    _pane_on(seam, key)
    seam.registry.clear()
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == {
        "ok": True, "pane_id": "spawned-1", "paid": True}


async def test_seam_refuses_a_key_pane_whose_key_is_no_longer_the_pane_default(seam) -> None:
    # Pinned, it lands on the key; following, on the live login. Only the window knows which.
    _pane_on(seam, _key())
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == UNCLEAR
    _pane_default(_key(name="other"))
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == UNCLEAR
    assert _nothing_opened(seam)


@pytest.mark.parametrize("pin", ["login", "__default__", ""])
async def test_seam_never_wakes_a_subscription_pane_onto_a_key(seam, pin: str) -> None:
    _pane_default(_key())
    _pane_on(seam, _login() if pin == "login" else pin)
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == UNCLEAR
    assert _nothing_opened(seam)


async def test_seam_wakes_a_codex_pane_on_the_key_in_use(seam) -> None:
    from agent_team_backend import app

    key = _key("codex")
    app.cli_profiles_store.set_default("codex", key)
    _pane_on(seam, key, "codex")
    seam.exhausted = True  # the reading of the parked login, which nothing polls any more
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == {
        "ok": True, "pane_id": "new-1", "paid": True}


async def test_seam_never_wakes_a_codex_login_pane_onto_the_key_in_use(seam) -> None:
    from agent_team_backend import app

    app.cli_profiles_store.set_default("codex", _key("codex"))
    _pane_on(seam, _login("codex"), "codex")
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == UNCLEAR
    assert _nothing_opened(seam)


async def test_seam_refuses_a_codex_pane_while_a_stopped_switch_left_a_key_live(seam, monkeypatch) -> None:
    from agent_team_backend import api_key_accounts as ak

    _key("codex")
    monkeypatch.setattr(ak, "_live_key_is_ours", lambda agent_key, keys: True)
    _pane_on(seam, _login("codex"), "codex")
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == UNCLEAR
    assert _nothing_opened(seam)


async def test_seam_refuses_a_codex_key_pane_once_a_login_is_in_use(seam) -> None:
    _pane_on(seam, _key("codex"), "codex")
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == UNCLEAR
    assert _nothing_opened(seam)


@pytest.mark.parametrize("pin", ["login", "__default__", ""])
async def test_seam_leaves_a_pane_with_no_key_in_sight_as_it_was(seam, pin: str) -> None:
    _pane_on(seam, _login() if pin == "login" else pin)
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == {"ok": True, "pane_id": "new-1"}
    seam.exhausted = True
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == {
        "ok": False, "code": "quota", "agent": "claude", "started": False}


async def test_seam_ignores_a_login_pane_default(seam) -> None:
    login = _login()
    _pane_default(login)
    _pane_on(seam, "__default__")
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == {"ok": True, "pane_id": "new-1"}


async def test_seam_leaves_a_cli_with_no_accounts_as_it_was(seam) -> None:
    _pane_default(_key())
    _pane_on(seam, "", "gemini")
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == {"ok": True, "pane_id": "new-1"}


async def test_seam_refuses_resume_behavior_never_before_opening_the_window(seam) -> None:
    # Opening the window would restore every pane of the workspace fresh, this one included.
    seam.probe = False
    seam.settings = {"agentTeam.resumeBehavior": "never"}
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == {
        "ok": False, "code": "fresh-refused", "started": False}
    assert seam.opened_ws == [] and seam.placeholder_calls == []


async def test_seam_opens_the_workspace_and_the_placeholder_onto_its_own_conversation(seam) -> None:
    seam.probe = False
    seam.registry["old-1"] = _Entry(pane_id="old-1", realized=False)
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == {"ok": True, "pane_id": "new-1"}
    assert seam.opened_ws == ["/ws"] and seam.placeholder_calls == [("old-1", True)]


async def test_seam_does_not_take_an_already_open_pane_on_trust(seam) -> None:
    # The window's own restore may have opened it, fresh under "never" or the user's choice.
    seam.registry["old-1"] = _Entry(pane_id="old-1", realized=True)
    seam.placeholder = {"ok": True, "reason": "already-open", "launched_session_id": ""}
    result = await channels_pkg.wake_pane("old-1", "/ws", "sess-1")
    assert result == {"ok": False, "code": "session-mismatch", "started": True}
    assert seam.placeholder_calls == [("old-1", True)]
    seam.placeholder = {"ok": True, "reason": "already-open", "launched_session_id": "sess-1"}
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == {"ok": True, "pane_id": "new-1"}


async def test_seam_fails_a_fresh_open_even_when_the_window_says_ok(seam) -> None:
    seam.registry["old-1"] = _Entry(pane_id="old-1", realized=False)
    seam.placeholder = {"ok": True, "reason": "fresh", "launched_session_id": "sess-1"}
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == {
        "ok": False, "code": "fresh-refused", "started": True}
    seam.placeholder = {"ok": True, "reason": "opened", "launched_session_id": "sess-other"}
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == {
        "ok": False, "code": "session-mismatch", "started": True}


async def test_seam_finds_the_pane_by_its_conversation_after_a_rekey(seam) -> None:
    seam.records.append(_Record(pane_id="rekeyed-1", agent="claude", session_id="sess-1",
                                spawn_status="spawned", custom_name="api", auto_name=""))
    seam.registry["rekeyed-1"] = _Entry(pane_id="rekeyed-1", realized=False)
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == {"ok": True, "pane_id": "new-1"}
    assert seam.placeholder_calls == [("rekeyed-1", True)] and seam.spawns == []


async def test_seam_passes_on_a_window_that_would_not_resume(seam) -> None:
    seam.registry["old-1"] = _Entry(pane_id="old-1", realized=False)
    seam.placeholder = {"ok": False, "reason": "fresh-refused"}
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == {
        "ok": False, "code": "fresh-refused", "started": True}


async def test_seam_reopens_a_restore_placeholder_in_place(seam) -> None:
    # (a) The window holds the workspace and restored the pane as a placeholder.
    seam.registry["old-1"] = _Entry(pane_id="old-1", realized=False)
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == {"ok": True, "pane_id": "new-1"}
    assert seam.placeholder_calls == [("old-1", True)] and seam.spawns == [] and seam.opened_ws == []


async def test_seam_opens_the_conversation_when_the_window_holds_no_placeholder(seam) -> None:
    # (b) The workspace is open but the pane is not in its window (the 2026-10-27 report): the
    # wake asks the window to open it onto the same session instead of waiting it out.
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == {"ok": True, "pane_id": "spawned-1"}
    [(_, kw)] = seam.spawns
    assert kw["session_id"] == "sess-1" and kw["workspace_path"] == "/ws"
    assert kw["agent"] == "claude" and kw["name"] == "api" and kw["task"] == ""
    assert seam.placeholder_calls == [] and seam.opened_ws == []
    # The record it replaced would otherwise come back on the next restore.
    assert seam.retired == ["old-1"]
    # ...and its children follow the conversation to the new pane.
    assert seam.successors == ["spawned-1"]
    # The window is told, so its in-memory children follow without a reload.
    assert [(e["type"], e["payload"]) for e in seam.broadcasts] == [("pane.lineage_rekeyed", {
        "workspace_path": "/ws", "old_pane_id": "old-1", "new_pane_id": "spawned-1"})]


async def test_seam_opens_the_conversation_past_a_closed_windows_leftover_entry(seam) -> None:
    # (b') 0.2.38 Linux VM: a duplicate window holds the workspace with only the commander's
    # children; the commander's entry from the closed window is still registered, waiting out
    # its offline grace. Taken for a placeholder, the wake asked the window to open it and was
    # answered "unknown pane" at once. No window holds it: it is opened onto its conversation.
    seam.registry["old-1"] = _Entry(pane_id="old-1", realized=True, offline=True)
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == {"ok": True, "pane_id": "spawned-1"}
    assert seam.placeholder_calls == [] and seam.opened_ws == []
    [(_, kw)] = seam.spawns
    assert kw["session_id"] == "sess-1" and kw["workspace_path"] == "/ws"
    # The leftover does not keep the record alive either: it is retired with the hand-off.
    assert seam.retired == ["old-1"] and seam.successors == ["spawned-1"]


async def test_seam_scheduled_jobs_follow_a_pane_opened_onto_the_conversation(seam, monkeypatch) -> None:
    from agent_team_backend import scheduler

    hops = []

    async def rebind(*args):
        hops.append(args)
        return []

    monkeypatch.setattr(scheduler, "get_service", lambda: SimpleNamespace(rebind_after_rebuild=rebind))
    assert (await channels_pkg.wake_pane("old-1", "/ws", "sess-1"))["ok"] is True
    assert hops == [("old-1", "spawned-1", "sess-1", "sess-1")]


async def test_seam_a_failed_job_hand_over_does_not_fail_the_wake(seam, monkeypatch) -> None:
    from agent_team_backend import scheduler

    def boom():
        raise RuntimeError("scheduler down")

    monkeypatch.setattr(scheduler, "get_service", boom)
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == {"ok": True, "pane_id": "spawned-1"}


async def test_seam_opens_the_workspace_then_the_conversation(seam) -> None:
    # (c) No window holds the workspace and its restore brings no placeholder back either.
    seam.probe = False
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == {"ok": True, "pane_id": "spawned-1"}
    assert seam.opened_ws == ["/ws"] and len(seam.spawns) == 1


async def test_seam_never_opens_a_second_pane_onto_the_conversation(seam) -> None:
    # The conversation came back in another pane while the wake waited: nothing is opened.
    seam.records.append(_Record(pane_id="other-1", agent="claude", session_id="sess-1",
                                spawn_status="spawned", custom_name="api", auto_name=""))
    seam.registry["other-1"] = _Entry(pane_id="other-1", realized=True)
    seam.placeholder = {"ok": True, "reason": "already-open", "launched_session_id": "sess-1"}
    result = await channels_pkg.wake_pane("old-1", "/ws", "sess-1")
    assert result["code"] == "session-open-elsewhere" and seam.spawns == []


@pytest.mark.parametrize("answer, code", [
    ({"ok": False, "error": "spawn refused"}, "window-refused"),
    ({"ok": False, "error": "no answer from the window that owns your pane"}, "window-timeout"),
    ({"ok": False, "error_code": "unknown-session-id", "error": "gone"}, "unknown-session-id"),
    ({"ok": True, "pane_id": "spawned-1", "resumed_session_id": "sess-other"}, "session-mismatch"),
])
async def test_seam_says_why_the_window_did_not_open_the_conversation(seam, answer, code) -> None:
    seam.spawn_answer = answer
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == {
        "ok": False, "code": code, "started": True}
    assert seam.retired == []


async def test_seam_says_when_agents_may_not_use_the_key(seam) -> None:
    seam.spawn_answer = {"ok": False, "error_code": "agents-not-allowed", "error": "not allowed"}
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == {
        "ok": False, "code": "agents-not-allowed", "started": False}
    assert await channels_pkg.wake_fresh_pane("old-1", "/ws", "claude", "api") == {
        "ok": False, "code": "agents-not-allowed", "fresh": True, "started": False}


def test_a_window_refusal_and_timeout_have_their_own_chat_reason() -> None:
    refused = wake.outcome_text("zh-TW", {"code": "window-refused"})
    timeout = wake.outcome_text("zh-TW", {"code": "window-timeout"})
    assert wake.text("zh-TW", "reason_refused") in refused
    assert wake.text("zh-TW", "reason_window") in timeout and refused != timeout


async def test_seam_wakes_a_conversation_whose_pane_was_closed(seam) -> None:
    # Closing a pane parks its binding (unlinking is how a chat is let go): the wake opens a
    # pane onto the closed pane's conversation, without waiting for a placeholder it has none of.
    seam.records[0].spawn_status = "removed"
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == {"ok": True, "pane_id": "spawned-1"}
    [(_, kw)] = seam.spawns
    assert kw["session_id"] == "sess-1" and kw["agent"] == "claude" and kw["name"] == "api"
    assert seam.placeholder_calls == []


async def test_seam_prefers_the_live_record_of_a_conversation_over_a_closed_one(seam) -> None:
    seam.records[0].spawn_status = "removed"
    seam.records.append(_Record(pane_id="old-2", agent="claude", session_id="sess-1",
                                spawn_status="spawned", custom_name="again", auto_name=""))
    assert (await channels_pkg.wake_pane("old-1", "/ws", "sess-1"))["ok"]
    [(_, kw)] = seam.spawns
    assert kw["name"] == "again"


async def test_seam_refuses_a_workspace_gone_from_the_computer(seam) -> None:
    seam.workspace_gone = True
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == {
        "ok": False, "code": "workspace-missing", "started": False}
    assert await channels_pkg.wake_fresh_pane("old-1", "/ws", "claude", "api") == {
        "ok": False, "code": "workspace-missing", "started": False}
    assert seam.spawns == [] and seam.opened_ws == []


def test_a_missing_workspace_is_a_folder_that_is_not_there(tmp_path) -> None:
    from agent_team_backend.channels import _workspace_missing

    assert not _workspace_missing(str(tmp_path))
    assert _workspace_missing(str(tmp_path / "gone"))
    assert _workspace_missing("")


async def test_seam_opens_a_new_conversation_in_the_same_cli_and_workspace(seam) -> None:
    assert await channels_pkg.wake_fresh_pane("old-1", "/ws", "claude", "api/x") == {
        "ok": True, "pane_id": "spawned-1"}
    [(_, kw)] = seam.spawns
    assert kw["agent"] == "claude" and kw["workspace_path"] == "/ws" and kw["name"] == "api-x"
    assert "session_id" not in kw and kw["task"] == ""


async def test_seam_new_conversation_takes_the_cli_from_the_pane_record(seam) -> None:
    assert (await channels_pkg.wake_fresh_pane("old-1", "/ws", "", "api"))["ok"]
    [(_, kw)] = seam.spawns
    assert kw["agent"] == "claude"
    assert await channels_pkg.wake_fresh_pane("nobody", "/ws", "", "api") == {
        "ok": False, "code": "no-agent", "started": False}


async def test_seam_new_conversation_refuses_up_front(seam) -> None:
    seam.exhausted = True
    assert await channels_pkg.wake_fresh_pane("old-1", "/ws", "claude", "api") == {
        "ok": False, "code": "quota", "agent": "claude", "started": False}
    seam.exhausted = False
    seam.windows = set()
    assert (await channels_pkg.wake_fresh_pane("old-1", "/ws", "claude", "api"))["code"] == "no-window"
    assert seam.spawns == []


async def test_seam_new_conversation_opens_the_workspace_first(seam) -> None:
    seam.probe = False
    assert (await channels_pkg.wake_fresh_pane("old-1", "/ws", "claude", "api"))["ok"]
    assert seam.opened_ws == ["/ws"]


async def test_seam_new_conversation_says_why_the_window_did_not_open_it(seam) -> None:
    seam.spawn_answer = {"ok": False, "error": "no answer from the window"}
    assert (await channels_pkg.wake_fresh_pane("old-1", "/ws", "claude", "api"))["code"] == "window-timeout"
    seam.spawn_answer = {"ok": False, "error_code": "bad"}
    assert (await channels_pkg.wake_fresh_pane("old-1", "/ws", "claude", "api"))["code"] == "window-refused"


async def test_open_placeholder_reports_the_session_the_window_launched(monkeypatch) -> None:
    from agent_team_backend import agent_messaging
    from agent_team_backend.mcp_server import server as mcp

    sent: list[dict[str, Any]] = []

    async def ui_request(workspace, op, *, caller, action, args, **kw):
        sent.append(args)
        return {"ok": True, "result": {"realized": True, "reason": "opened", "paneId": "p2",
                                       "launchedSessionId": "sess-1"}}

    monkeypatch.setattr(mcp, "_ui_request", ui_request)
    monkeypatch.setattr(agent_messaging, "current", lambda pid: None)
    entry = _Entry(pane_id="p1", workspace_path="/ws")
    opened = await mcp._open_placeholder(entry, require_resume=True)
    assert sent == [{"paneId": "p1", "requireResume": True}]
    assert opened["ok"] and opened["launched_session_id"] == "sess-1"
    await mcp._open_placeholder(entry)
    assert sent[-1] == {"paneId": "p1"}  # every other caller asks exactly as before


async def test_kept_messages_sent_by_a_wake_get_their_reply_when_delivery_is_unconfirmed(env: Env) -> None:
    # #413: an "unconfirmed" delivery (typed and submitted, not seen taken) arms the reply like
    # "delivered". The messages a wake sends in go through that same watch.
    _wakeable(env)
    await env.inbound("first kept")
    await env.inbound("second kept")
    env.fake.verdicts["k1"] = {"status": "unconfirmed"}
    env.fake.verdicts["k2"] = {"status": "unconfirmed"}
    await _press_wake(env)
    assert [d[:2] for d in env.fake.delivered] == [("pane-1b", "first kept"), ("pane-1b", "second kept")]
    await _until(lambda: "pane-1b" in env.m._pending and env.m._pending["pane-1b"].armed_at is not None)
    env.turn_complete("pane-1b", "the woken pane answers")
    await _until(lambda: any("the woken pane answers" in t for t in env.tg.texts()))
    await env.m.wait_idle()
    assert not env.m._queued.get("pane-1b")  # both watches ended; neither is spinning


async def test_the_package_still_starts_and_stops_the_gateway(monkeypatch) -> None:
    # The app lifespan calls channels.start() / channels.stop(); losing them kept the whole
    # backend from starting (CI on bc69b68b0).
    from agent_team_backend import app

    started: list[str] = []

    async def fake_start(self) -> None:
        started.append("start")

    async def fake_stop(self) -> None:
        started.append("stop")

    monkeypatch.setattr(mgr_mod.ChannelManager, "start", fake_start)
    monkeypatch.setattr(mgr_mod.ChannelManager, "stop", fake_stop)
    monkeypatch.setattr(channels_pkg, "_manager", None)
    await channels_pkg.start()
    assert channels_pkg.get_manager() is not None
    await channels_pkg._start_task
    await channels_pkg.stop()
    assert started == ["start", "stop"] and channels_pkg.get_manager() is None



async def test_seam_refuses_a_session_another_pane_already_runs(seam) -> None:
    # Review MED-3: resuming the bound placeholder too would put two CLIs on one conversation.
    seam.records.append(_Record(pane_id="live-2", agent="claude", session_id="sess-1",
                                spawn_status="spawned", custom_name="api", auto_name=""))
    seam.registry["old-1"] = _Entry(pane_id="old-1", realized=False)
    seam.registry["live-2"] = _Entry(pane_id="live-2", realized=True)
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == {
        "ok": False, "code": "session-open-elsewhere", "started": False,
        "open_pane_id": "live-2", "open_pane_name": ""}
    assert seam.placeholder_calls == [] and seam.opened_ws == []


async def test_seam_refuses_resume_behavior_ask_without_opening_anything(seam) -> None:
    # Review LOW-9: no window and no restore dialog on the user's computer from a chat.
    seam.probe = False
    seam.settings = {"agentTeam.resumeBehavior": "ask"}
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == {
        "ok": False, "code": "ask-refused", "started": False}
    assert seam.opened_ws == [] and seam.placeholder_calls == []


async def test_kept_messages_go_in_before_the_new_one_past_the_old_queue_limit(env: Env) -> None:
    _wakeable(env)
    kept = [f"kept {n}" for n in range(25)]
    for text in kept:
        await env.inbound(text)
    env.fake.gone.discard("pane-1")
    await env.inbound("new")
    assert [d[1] for d in env.fake.delivered] == [*kept, "new"]


async def test_a_kept_message_survives_a_restart_and_goes_in_on_the_wake(env: Env) -> None:
    fw = _wakeable(env)
    await env.inbound("kept before the restart")
    factory = env.m._factory_for
    await env.m.stop()
    restarted = mgr_mod.ChannelManager(env.store, env.fake.seams(), factory_for=factory, clock=env.clock)
    env.m = restarted
    fw.install()
    await restarted.start()
    await restarted.wait_idle()
    assert _zh("not_sent_restart", count=1, items="「kept before the restart」") not in env.tg.texts()
    assert env.fake.delivered == []
    await _press_wake(env)
    assert [d[1] for d in env.fake.delivered] == ["kept before the restart"]


async def test_a_lost_list_waits_for_its_bot_and_is_then_deleted(env: Env) -> None:
    # Review LOW-8: a bot that does not start on the restart is told once it does, and the
    # previews do not stay in sqlite after that.
    # Previews an older Navide saved for its kept messages, which a restart lost.
    env.store.set_kept_previews({"telegram:default:-100:50": ["kept before the restart"]})
    factory = env.m._factory_for
    await env.m.stop()
    env.store.set_account_enabled("telegram", False)
    restarted = mgr_mod.ChannelManager(env.store, env.fake.seams(), factory_for=factory, clock=env.clock)
    env.m = restarted
    await restarted.start()
    await restarted.wait_idle()
    notice = _zh("not_sent_restart", count=1, items="「kept before the restart」")
    assert notice not in env.tg.texts()  # its bot is not running: nowhere to tell it yet
    assert (await restarted.set_enabled("telegram", True))["ok"]
    await restarted.wait_idle()
    await _until(lambda: notice in env.tg.texts())
    assert env.store.kept_previews() == {} and env.store.lost_previews() == {}


async def test_a_lost_list_is_kept_when_its_notice_fails_and_told_on_the_next_start(env: Env) -> None:
    # Review LOW-10: _notice swallows a send failure; the previews must stay until told.
    env.store.set_kept_previews({"telegram:default:-100:50": ["kept before the restart"]})
    factory = env.m._factory_for
    await env.m.stop()
    restarted = mgr_mod.ChannelManager(env.store, env.fake.seams(), factory_for=factory, clock=env.clock)
    env.m = restarted

    async def down(*_a, **_kw):
        raise RuntimeError("platform down")

    real_send = restarted.mirror.send
    restarted.mirror.send = down
    await restarted.start()
    await restarted.wait_idle()
    assert env.store.lost_previews() == {"telegram:default:-100:50": ["kept before the restart"]}
    restarted.mirror.send = real_send
    assert (await restarted.set_enabled("telegram", False))["ok"]
    assert (await restarted.set_enabled("telegram", True))["ok"]
    await restarted.wait_idle()
    notice = _zh("not_sent_restart", count=1, items="「kept before the restart」")
    await _until(lambda: notice in env.tg.texts())
    assert env.store.lost_previews() == {}


async def test_unbinding_the_chat_forgets_its_previews(env: Env) -> None:
    # Review LOW-10: previews do not outlive the binding they were kept for.
    _wakeable(env)
    await env.inbound("kept")
    env.store.set_lost_previews({"telegram:default:-100:50": ["from before"]})
    await env.m.unbind("pane-1")
    assert env.store.lost_previews() == {} and env.store.kept_previews() == {}
    await env.m.wait_idle()
    assert env.store.inbound("telegram", "default") == []  # nor do its kept messages
    assert held.text("zh-TW", "revoked", count=1, items="「kept」") in env.tg.texts()  # and the chat is told


async def test_removing_the_bot_forgets_its_previews(env: Env) -> None:
    env.store.set_lost_previews({"telegram:default:-100:50": ["from before"], "slack:default:C1:": ["other"]})
    assert (await env.m.remove("telegram"))["ok"]
    assert env.store.lost_previews() == {"slack:default:C1:": ["other"]}


async def test_seam_passes_on_the_window_finding_the_session_open_elsewhere(seam) -> None:
    # Review MED-3: the window checks, in the same tick it starts the restore, that no other
    # pane runs, restores or is queued to restore the same session.
    seam.registry["old-1"] = _Entry(pane_id="old-1", realized=False)
    seam.placeholder = {"ok": False, "reason": "session-open-elsewhere"}
    assert await channels_pkg.wake_pane("old-1", "/ws", "sess-1") == {
        "ok": False, "code": "session-open-elsewhere", "started": True}


# --- every platform ---------------------------------------------------------------


def _real_capabilities(platform: str) -> Capabilities:
    module = registry.load_module(platform)
    assert module is not None, platform
    found = [v.capabilities for v in vars(module).values()
             if isinstance(v, type) and isinstance(getattr(v, "capabilities", None), Capabilities)]
    assert len(found) == 1, platform
    return found[0]


@pytest.mark.parametrize("platform", registry.PLATFORMS)
async def test_every_platform_wakes_through_the_one_wake_path(env: Env, platform: str) -> None:
    # No adapter has wake code of its own: each offers the wake (a button where it has
    # buttons, the typed /wake where it has none), routes it to the same wake seam, says why
    # a wake failed, and moves the binding onto the woken pane with what was kept.
    if platform != "telegram":
        assert (await env.m.configure(platform, {}, {"token": f"tok-{platform}"}))["ok"]
        env.store.add_allow(platform, "7", "alice", 1)
    adapter = env.adapters[platform]
    adapter.capabilities = _real_capabilities(platform)
    env.store.bind("pane-2", Location(platform, "default", "c1", "", "ops"), verbosity="full")
    fw = FakeWake(env).install()
    env.store.set_wake_target("pane-2", "/ws", "sess-2")
    env.fake.gone.add("pane-2")
    at = {"platform": platform, "chat": "c1", "thread": ""}

    await env.inbound("hello", **at)
    offer = adapter.texts()[-1]
    if adapter.capabilities.buttons:
        assert adapter.buttons[offer] == WAKE_BUTTONS
        wake_it = {"text": "", "callback": WAKE_CALLBACK}
    else:
        word = "wake" if platform == "mattermost" else "/wake"
        assert f"{word} {_zh('button').split(' ', 1)[-1]}" in offer
        wake_it = {"text": word}

    fw.result = {"ok": False, "code": "window-refused", "started": True}
    await env.inbound(**wake_it, **at)
    assert adapter.texts()[-1].startswith(_zh("failed", reason=_zh("reason_refused")))

    env.m._wake_limits = wake.WakeLimits()  # past the cooldown the failed wake started
    fw.result = {"ok": True, "pane_id": "pane-2b"}
    await env.inbound(**wake_it, **at)
    assert fw.calls == [("pane-2", "/ws", "sess-2")] * 2
    assert env.fake.delivered[-1][:2] == ("pane-2b", "hello")
    assert "pane-2b" in [b.pane_id for b in env.store.bindings()]


# --- the Navide language, and Mattermost's bare word --------------------------------


@pytest.mark.parametrize("lang", ["zh-TW", "en-US", "ja-JP"])
async def test_every_wake_text_follows_the_navide_language(env: Env, lang: str) -> None:
    fw = _wakeable(env)
    env.fake.settings = {"agent-team:language": lang}
    await env.inbound("hello")
    offer = env.tg.texts()[-1]
    assert offer == wake.text(lang, "offline_wake", minutes=int(wake.STASH_TTL_S // 60))
    assert env.tg.buttons[offer] == [(wake.text(lang, "button"), WAKE_CALLBACK),
                                     (wake.text(lang, "unlink_button"), UNLINK_CALLBACK)]
    fw.result = {"ok": False, "code": "window-refused", "started": True}
    await _press_wake(env)
    texts = env.tg.texts()
    assert wake.text(lang, "waking") in texts
    assert texts[-1] == wake.text(lang, "failed", reason=wake.text(lang, "reason_refused"))
    env.m._wake_limits = wake.WakeLimits()
    fw.result = {"ok": True, "pane_id": "pane-1b"}
    await _press_wake(env)
    assert env.tg.texts()[-1] == wake.text(lang, "woke_sent", count=1)


@pytest.mark.parametrize("lang", ["zh-TW", "en-US", "ja-JP"])
async def test_the_typed_wake_hint_follows_the_navide_language(env: Env, lang: str) -> None:
    _wakeable(env)
    _no_buttons(env)
    env.fake.settings = {"agent-team:language": lang}
    await env.inbound("hello")
    label = wake.text(lang, "button").split(" ", 1)[-1]
    unlink = wake.text(lang, "unlink_button").split(" ", 1)[-1]
    hint = wake.text(lang, "typed_hint", commands=f"/wake {label} · /unlink {unlink}")
    assert env.tg.texts()[-1].endswith("\n" + hint)
    assert all(text not in env.tg.texts()[-1] for text in ("可直接輸入", "Type:", "次のように")
               if text not in hint)


@pytest.mark.parametrize("saved, lang", [("ko-KR", "ko-KR"), ("de-DE", "de-DE"), ("xx-XX", "zh-TW"), (None, "zh-TW")])
async def test_wake_texts_fall_back_like_every_channel_text(env: Env, saved, lang: str) -> None:
    # Every UI language reads its own text; an unknown or unset one reads the renderer's
    # fallback locale, as prompt_skills.language decides for every channel.
    _wakeable(env)
    env.fake.settings = {} if saved is None else {"agent-team:language": saved}
    await env.inbound("hello")
    offer = env.tg.texts()[-1]
    assert env.tg.buttons[offer] == wake_buttons(lang)
    assert offer == wake.text(lang, "offline_wake", minutes=int(wake.STASH_TTL_S // 60))


async def test_mattermost_wakes_with_the_bare_word_and_still_with_the_command(env: Env) -> None:
    # Mattermost's client keeps a leading "/" for its own slash commands (not verified against
    # a real server). The bare word wakes there, and so does /wake where it gets through.
    assert (await env.m.configure("mattermost", {}, {"token": "tok-mm"}))["ok"]
    env.store.add_allow("mattermost", "7", "alice", 1)
    env.store.bind("pane-2", Location("mattermost", "default", "c1", "", "ops"), verbosity="full")
    fw = FakeWake(env).install()
    env.store.set_wake_target("pane-2", "/ws", "sess-2")
    env.fake.gone.add("pane-2")
    at = {"platform": "mattermost", "chat": "c1", "thread": ""}
    env.adapters["mattermost"].capabilities = _real_capabilities("mattermost")
    await env.inbound("hello", **at)
    assert "wake 喚醒" in env.adapters["mattermost"].texts()[-1]
    assert "/wake" not in env.adapters["mattermost"].texts()[-1]
    fw.result = {"ok": False, "code": "window-refused", "started": True}
    await env.inbound("Wake", **at)
    env.m._wake_limits = wake.WakeLimits()
    fw.result = {"ok": True, "pane_id": "pane-2b"}
    await env.inbound("/wake", **at)
    assert fw.calls == [("pane-2", "/ws", "sess-2")] * 2
    assert env.fake.delivered[-1][:2] == ("pane-2b", "hello")


async def test_the_bare_word_is_only_a_wake_on_mattermost(env: Env) -> None:
    # Elsewhere "wake" is an ordinary message: kept for the pane, not a wake.
    fw = _wakeable(env)
    await env.inbound("wake")
    assert fw.calls == []
    fw.result = {"ok": True, "pane_id": "pane-1b"}
    await _press_wake(env)
    assert env.fake.delivered[-1][:2] == ("pane-1b", "wake")


# --- kept messages when the pane is opened without the chat ------------------------


def _rows(env: Env) -> int:
    return len(env.store.inbound("telegram", "default"))


async def test_a_pane_opened_at_the_computer_gets_what_was_kept_by_itself(env: Env) -> None:
    _wakeable(env)
    await env.inbound("old one")
    await env.inbound("old two")
    env.fake.gone.discard("pane-1")
    await _until(lambda: len(env.fake.delivered) == 2)
    await asyncio.sleep(0.1)  # several more looks: nothing goes in a second time
    assert [d[:2] for d in env.fake.delivered] == [("pane-1", "old one"), ("pane-1", "old two")]


async def test_a_placeholder_is_not_taken_for_an_open_pane(env: Env) -> None:
    fw = FakeWake(env).install()
    _not_live(env, fw)
    env.m._seams = dataclasses.replace(env.m._seams, pane_placeholder=lambda _pane_id: True)
    fw.result = {"ok": False, "code": "window-timeout", "started": True}
    await env.inbound("hello")
    await asyncio.sleep(0.1)
    assert env.fake.delivered == [] and _rows(env) == 1


async def test_a_message_sent_while_the_kept_ones_go_in_stays_behind_them(env: Env) -> None:
    _wakeable(env)
    await env.inbound("old one")
    await env.inbound("old two")
    gate = asyncio.Event()
    entered: list[str] = []

    async def slow(pane_id: str, text: str, from_display: str, **kw: Any) -> dict[str, Any]:
        entered.append(text)
        await gate.wait()
        return await env.fake.deliver(pane_id, text, from_display, **kw)

    env.m._seams = dataclasses.replace(env.m._seams, deliver=slow)
    env.fake.gone.discard("pane-1")
    await _until(lambda: entered == ["old one"])
    await env.inbound("new", wait=False)
    await asyncio.sleep(0.1)
    gate.set()
    await _until(lambda: len(env.fake.delivered) == 3)
    await asyncio.sleep(0.1)
    assert [d[1] for d in env.fake.delivered] == ["old one", "old two", "new"]


async def test_a_kept_message_that_expires_is_said_at_once_and_only_once(tmp_path) -> None:
    clock = FakeClock()
    env = await _make_env(tmp_path, clock)
    try:
        _wakeable(env)
        await env.inbound("too old")
        clock.t += wake.STASH_TTL_S + 1
        said = _zh("not_sent_expired", minutes=int(wake.STASH_TTL_S // 60), count=1, items="「too old」")
        await _until(lambda: said in env.tg.texts())
        await _until(lambda: _rows(env) == 0)
        env.fake.gone.discard("pane-1")
        await env.inbound("new")
        assert [d[1] for d in env.fake.delivered] == ["new"]
        assert env.tg.texts().count(said) == 1
    finally:
        await env.m.stop()
        env.db.close()


async def test_kept_messages_wait_out_a_prompt_only_for_as_long_as_was_said(tmp_path) -> None:
    clock = FakeClock()
    env = await _make_env(tmp_path, clock)
    try:
        _wakeable(env)
        await env.inbound("old")
        env.fake.kind = "question"  # how a resume menu reads: one a message would be typed into
        env.fake.states["pane-1"] = {"exists": True, "busy": False, "display_status": "awaiting"}
        env.fake.gone.discard("pane-1")
        await asyncio.sleep(0.1)
        clock.t += 60
        await env.inbound("new")
        assert env.fake.delivered == []
        assert env.tg.texts()[-1] == held.text("zh-TW", "held", n=2, minutes=int(wake.STASH_TTL_S // 60))
        clock.t += wake.STASH_TTL_S - 30  # past the first one's time, not the second's
        said = _zh("not_sent_expired", minutes=int(wake.STASH_TTL_S // 60), count=1, items="「old」")
        await _until(lambda: said in env.tg.texts())
        env.fake.states["pane-1"] = {"exists": True, "busy": False, "display_status": "idle"}
        await _until(lambda: len(env.fake.delivered) == 1)
        await asyncio.sleep(0.1)
        assert [d[1] for d in env.fake.delivered] == ["new"]
    finally:
        await env.m.stop()
        env.db.close()


async def test_a_kept_message_of_a_sender_no_longer_allowed_is_not_sent_in(env: Env) -> None:
    _wakeable(env)
    env.store.add_allow("telegram", "8", "bob", 1)
    await env.inbound("from alice")
    await env.inbound("from bob", sender="8")
    env.store.remove_allow("telegram", "7")
    env.fake.gone.discard("pane-1")
    await _until(lambda: bool(env.fake.delivered))
    assert [d[1] for d in env.fake.delivered] == ["from bob"]
    assert held.text("zh-TW", "revoked", count=1, items="「from alice」") in env.tg.texts()


async def test_what_was_kept_for_one_pane_never_goes_to_the_next_one_the_chat_drives(env: Env) -> None:
    _wakeable(env)
    await env.inbound("for pane-1")
    assert (await env.m.bind("pane-2", "pane 2", "telegram", "existing", "-100", "50"))["ok"]
    await env.inbound("for pane-2")
    await asyncio.sleep(0.1)
    assert [d[:2] for d in env.fake.delivered] == [("pane-2", "for pane-2")]
    assert held.text("zh-TW", "revoked", count=1, items="「for pane-1」") in env.tg.texts()


async def test_an_offline_notice_that_did_not_go_out_is_sent_again(env: Env) -> None:
    _wakeable(env)
    env.tg.fail_sends_after = len(env.tg.sent)
    await env.inbound("hello")
    notice = _zh("offline_wake", minutes=int(wake.STASH_TTL_S // 60))
    assert notice not in env.tg.texts()
    await env.m.outbound.run_due(everything=True)
    # No buttons on a late copy: the command is written out instead.
    assert env.tg.texts()[-1].startswith(notice) and "/wake" in env.tg.texts()[-1]


async def test_a_chat_moved_off_its_pane_does_not_hand_its_kept_messages_to_the_next(env: Env) -> None:
    _wakeable(env)
    await env.inbound("for pane-1")
    env.fake.gone.discard("pane-1")
    env.m._seams = dataclasses.replace(env.m._seams, pane_live=lambda pane_id: pane_id != "pane-1")
    assert (await env.m.bind("pane-1", "pane 1", "telegram", "existing", "-200", "60"))["ok"]
    assert (await env.m.bind("pane-2", "pane 2", "telegram", "existing", "-100", "50"))["ok"]
    await asyncio.sleep(0.1)
    assert env.fake.delivered == []
    assert env.tg.texts().count(held.text("zh-TW", "revoked", count=1, items="「for pane-1」")) == 1


async def test_nothing_kept_goes_in_while_channels_are_off(env: Env) -> None:
    _wakeable(env)
    await env.inbound("hello")
    enabled = env.store.global_enabled
    env.store.global_enabled = lambda: False  # type: ignore[method-assign]
    env.fake.gone.discard("pane-1")
    await asyncio.sleep(0.1)
    assert env.fake.delivered == []
    env.store.global_enabled = enabled  # type: ignore[method-assign]
    await _until(lambda: bool(env.fake.delivered))
    assert [d[1] for d in env.fake.delivered] == ["hello"]


# --- a chat message opens the reclaimed pane it is for ------------------------------


def _reclaimed(env: Env, agent: str = "") -> FakeWake:
    """pane-1 is a placeholder until something opens it."""
    fw = FakeWake(env).install()
    fw.result = {"ok": True, "pane_id": "pane-1"}
    fw.opened = False

    async def opening(pane_id: str, workspace_path: str, session_id: str, **kw: Any) -> dict[str, Any]:
        result = await fw.wake(pane_id, workspace_path, session_id, **kw)
        fw.opened = fw.opened or bool(result.get("ok"))
        return result

    env.store.set_wake_target("pane-1", "/ws", "sess-1", agent)
    env.m._seams = dataclasses.replace(env.m._seams, wake=opening, pane_live=lambda _pane_id: fw.opened,
                                       pane_placeholder=lambda _pane_id: not fw.opened)
    return fw


async def test_three_messages_in_a_row_open_the_pane_once_and_go_in_in_order(env: Env) -> None:
    fw = _reclaimed(env)
    fw.gate = asyncio.Event()  # a busy machine: the pane takes a while to open
    for text in ("one", "two", "three"):
        await env.inbound(text, wait=False)
    await _until(lambda: len(fw.calls) == 1)
    await asyncio.sleep(0.1)
    assert env.fake.delivered == []
    fw.gate.set()
    await _until(lambda: len(env.fake.delivered) == 3)
    await asyncio.sleep(0.1)
    assert [d[1] for d in env.fake.delivered] == ["one", "two", "three"]
    assert len(fw.calls) == 1


async def test_what_was_kept_before_goes_in_ahead_of_the_message_that_opens_the_pane(env: Env) -> None:
    fw = _reclaimed(env)
    env.m._wake_limits.waking = "another chat"  # one wake at a time: this one is only kept
    await env.inbound("earlier")
    assert fw.calls == []
    assert env.tg.texts()[-1] == _zh("offline_wake", minutes=int(wake.STASH_TTL_S // 60))
    await env.inbound("now")
    env.m._wake_limits.waking = ""
    await _until(lambda: len(env.fake.delivered) == 2)
    assert [d[1] for d in env.fake.delivered] == ["earlier", "now"] and len(fw.calls) == 1


async def test_a_pane_that_opens_after_the_wake_gave_up_still_gets_the_message(env: Env) -> None:
    fw = _reclaimed(env)
    fw.result = {"ok": False, "code": "window-timeout", "started": True}
    await env.inbound("hello")
    assert env.fake.delivered == []
    assert env.tg.texts()[-1] == _zh("failed", reason=_zh("reason_window")) + _KEPT
    fw.opened = True  # the window was only slow
    await _until(lambda: bool(env.fake.delivered))
    await asyncio.sleep(0.1)
    assert [d[1] for d in env.fake.delivered] == ["hello"] and len(fw.calls) == 1


async def test_a_pane_that_opens_onto_a_menu_gets_the_message_once_it_is_left(env: Env) -> None:
    fw = _reclaimed(env)
    env.fake.kind = "question"
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "awaiting"}
    await env.inbound("hello")
    await asyncio.sleep(0.1)
    assert fw.opened and env.fake.delivered == []
    assert _zh("woke") in env.tg.texts()  # not "sent in": it was not yet
    env.fake.states["pane-1"] = {"exists": True, "busy": False, "display_status": "idle"}
    await _until(lambda: bool(env.fake.delivered))
    assert [d[1] for d in env.fake.delivered] == ["hello"]


_KEPT = "\n" + _zh("offline_wake", minutes=int(wake.STASH_TTL_S // 60))
_FRESH = "\n" + _zh("kept_fresh", minutes=int(wake.STASH_TTL_S // 60))
_ACCOUNTS = (account_menu.text("zh-TW", "open"), account_menu.OPEN_CALLBACK)


@pytest.mark.parametrize("held_back", [False, True])
@pytest.mark.parametrize(("code", "why", "buttons"), [
    ("quota", _zh("quota_switch", agent="claude") + _KEPT, [_ACCOUNTS, *wake_buttons("zh-TW")]),
    ("window-timeout", _zh("failed", reason=_zh("reason_window")) + _KEPT, wake_buttons("zh-TW")),
    ("window-not-ready", _zh("failed", reason=_zh("reason_window")) + _KEPT, wake_buttons("zh-TW")),
    ("session-open-elsewhere", _zh("open_elsewhere") + _KEPT, unlink_buttons("zh-TW")),
    ("key-account-unclear", _zh("key_account") + _KEPT, unlink_buttons("zh-TW")),  # no card can be posted
    # No wake brings these back: what is said is that a new conversation takes the message.
    ("fresh-refused", _zh("unresumable", reason=_zh("reason_fresh")) + _FRESH, fresh_buttons("zh-TW")),
    ("unknown-session-id", _zh("unresumable", reason=_zh("reason_unavailable")) + _FRESH, fresh_buttons("zh-TW")),
    ("workspace-missing", _zh("workspace_missing"), unlink_buttons("zh-TW")),
])
async def test_a_pane_that_may_not_open_says_so_once_with_buttons_that_help(
        env: Env, code: str, why: str, buttons: list, held_back: bool) -> None:
    change_gate._reset_for_test()
    fw = _reclaimed(env, agent="claude")
    fw.result = {"ok": False, "code": code, "agent": "claude", "started": False}
    before = await _held_back(env, fw) if held_back else 0
    if not held_back:
        await env.inbound("hello")
    assert env.tg.texts()[before:] == [_zh("waking"), why]
    assert env.tg.buttons[why] == buttons
    assert env.fake.delivered == [] and _rows(env) == 1


async def _held_back(env: Env, fw: FakeWake) -> int:
    """"hello" waits for another pane's wake to end, then opens its own; how much was said before."""
    env.m._wake_limits.waking = "another chat"
    await env.inbound("hello")
    before = len(env.tg.texts())
    env.m._wake_limits.waking = ""
    await _until(lambda: len(fw.calls) == 1)
    await env.m.wait_idle()
    return before


def test_the_button_is_named_as_it_reads() -> None:
    for lang, strings in wake.STRINGS.items():
        assert strings["fresh_button"].removeprefix("🆕 ") in strings["kept_fresh"], lang


@pytest.mark.parametrize("held_back", [False, True])
@pytest.mark.parametrize(("result", "why"), [
    ({"code": "key-account-unclear"}, "key_account_confirm"),
    ({"code": "session-open-elsewhere", "open_pane_id": "live-2", "open_pane_name": "api-2"}, "elsewhere_confirm"),
])
async def test_a_pane_asked_about_on_a_card_says_how_long_the_message_is_kept(
        env: Env, result: dict[str, Any], why: str, held_back: bool) -> None:
    change_gate._reset_for_test()
    change_gate.post_request_to_chat = env.m.post_change_request
    env.store.bind("live-2", Location("telegram", "default", "-200", "", "other"))
    fw = _reclaimed(env, agent="claude")
    fw.result = {"ok": False, "started": False, **result}
    try:
        before = await _held_back(env, fw) if held_back else 0
        if not held_back:
            await env.inbound("hello")
        await _until(lambda: any(loc.chat_id == "7" for loc, _ in env.tg.sent))
        here = [t for loc, t in env.tg.sent if loc.chat_id == "-100"][before:]
        assert here == [_zh("waking"), _zh(why) + _KEPT] and here[-1] not in env.tg.buttons
        [card] = [t for loc, t in env.tg.sent if loc.chat_id == "7"]
        fw.result = {"ok": True, "pane_id": "pane-1"}
        await env.inbound("", callback=env.tg.buttons[card][0][1], direct=True, chat="7", thread="")
        await _until(lambda: bool(env.fake.delivered))
        assert [d[1] for d in env.fake.delivered] == ["hello"]
    finally:
        change_gate._reset_for_test()


@pytest.mark.parametrize("held_back", [False, True])
@pytest.mark.parametrize("direct", [False, True])
async def test_a_pane_that_asks_which_conversations_to_restore_asks_once(env: Env, direct: bool, held_back: bool) -> None:
    where = {"direct": True, "chat": "7", "thread": ""} if direct else {}
    if direct:
        env.store.unbind("pane-1")
        env.store.bind("pane-1", Location("telegram", "default", "7", "", "api"))
    fw = _reclaimed(env, agent="claude")
    fw.result = {"ok": False, "code": "ask-refused", "started": False}
    if held_back:
        env.m._wake_limits.waking = "another chat"
    await env.inbound("hello", **where)
    before = len(env.tg.sent) if held_back else 0
    env.m._wake_limits.waking = ""
    await _until(lambda: len(fw.calls) == 1)
    await env.m.wait_idle()
    card = _zh("ask_scope") + _KEPT
    said = [(loc.chat_id, t) for loc, t in env.tg.sent[before:]]
    if direct:
        assert said == [("7", _zh("waking")), ("7", card)]
    else:  # the card is the user's own to answer: the group hears where it is, and that its message is kept
        here = notices.text("zh-TW", "relay_sent_to_dm") + _KEPT
        assert said == [("-100", _zh("waking")), ("7", card), ("-100", here)] and here not in env.tg.buttons
    fw.result = {"ok": True, "pane_id": "pane-1"}
    await env.inbound("", callback=env.tg.buttons[card][0][1], direct=True, chat="7", thread="")
    await _until(lambda: bool(env.fake.delivered))
    assert [d[1] for d in env.fake.delivered] == ["hello"]


@pytest.mark.parametrize("agent", ["", "claude"])
async def test_a_restore_question_that_cannot_be_shown_offers_no_wake(env: Env, monkeypatch, agent: str) -> None:
    fw = _reclaimed(env, agent=agent)
    fw.result = {"ok": False, "code": "ask-refused", "started": False}

    async def no_card(*_args: Any, **_kw: Any) -> bool:
        return False

    monkeypatch.setattr(env.m, "_ask_wake_scope", no_card)
    await env.inbound("hello")
    why = _zh("unresumable", reason=_zh("reason_ask")) + (_FRESH if agent else "")  # no button, no word of it
    assert env.tg.texts() == [_zh("waking"), why]
    assert env.tg.buttons[why] == (fresh_buttons("zh-TW") if agent else unlink_buttons("zh-TW"))


async def test_why_a_pane_did_not_open_is_told_later_when_it_cannot_be_now(env: Env) -> None:
    fw = _reclaimed(env)
    fw.result = {"ok": False, "code": "window-timeout", "started": False}
    env.tg.fail_sends_after = len(env.tg.sent)
    await env.inbound("hello")
    await env.m.outbound.run_due(everything=True)
    assert [t for t in env.tg.texts() if t.startswith(_zh("failed", reason=_zh("reason_window")) + _KEPT)]


@pytest.mark.parametrize("command", ["/status", "/model", "/diff", "/verbosity full", "/account"])
async def test_a_command_for_navide_does_not_open_the_pane(env: Env, command: str) -> None:
    fw = _reclaimed(env)
    await env.inbound(command)
    assert fw.calls == [] and env.fake.delivered == []
    assert env.tg.texts()[-1] == _zh("offline_wake", minutes=int(wake.STASH_TTL_S // 60))


async def test_a_message_that_would_spend_a_key_asks_with_the_paid_button(env: Env) -> None:
    # Not known until the wake looks at the pane itself: what the chat last learnt says unpaid.
    fw = _reclaimed(env)
    fw.result = {"ok": False, "code": "paid-confirm", "started": False}
    await env.inbound("hello")
    notice = _zh("offline_wake", minutes=int(wake.STASH_TTL_S // 60))
    assert fw.automatic and env.fake.delivered == [] and env.tg.texts()[-1] == notice
    assert env.tg.buttons[notice][0] == (_zh("button_paid"), WAKE_CALLBACK)
    fw.result = {"ok": True, "pane_id": "pane-1", "paid": True}
    await _press_wake(env)
    assert not fw.automatic and [d[1] for d in env.fake.delivered] == ["hello"]


# --- what is said to last N minutes lasts no longer ---------------------------------


def _sent_ago(env: Env, seconds: float) -> None:
    """Every unsettled message was sent ``seconds`` ago."""
    rows = env.store.inbound("telegram", "default")
    sent = time.time() - seconds
    with env.db.transaction() as cur:
        for row_id, _created, payload in rows:
            cur.execute("UPDATE channel_inbound SET created_at = ?, payload = ? WHERE id = ?",
                        (sent, json.dumps({**payload, "ts": sent, "received_at": sent,
                                           **({"kept_at": sent} if payload.get("kept_at") else {})}), row_id))


async def _restart(env: Env, prepare: Any = None) -> Any:
    factory = env.m._factory_for
    await env.m.stop()
    env.m = mgr_mod.ChannelManager(env.store, env.fake.seams(), factory_for=factory, clock=env.clock)
    prepared = prepare(env) if prepare is not None else None
    await env.m.start()
    await env.m.wait_idle()
    return prepared


@pytest.mark.parametrize("minutes, opens", [(5, True), (31, False)])
async def test_a_restart_opens_the_pane_only_for_a_message_still_in_its_time(
        env: Env, minutes: int, opens: bool) -> None:
    _reclaimed(env)
    env.m._wake_limits.waking = "another chat"  # so it was only kept
    await env.inbound("from last night")
    _sent_ago(env, minutes * 60)
    fw = await _restart(env, _reclaimed)
    said = _zh("not_sent_expired", minutes=int(wake.STASH_TTL_S // 60), count=1, items="「from last night」")
    if opens:
        await _until(lambda: bool(env.fake.delivered))
        assert [d[1] for d in env.fake.delivered] == ["from last night"] and len(fw.calls) == 1
        assert said not in env.tg.texts()
    else:
        await _until(lambda: _rows(env) == 0)
        assert env.fake.delivered == [] and fw.calls == [] and env.tg.texts().count(said) == 1


def _stopped_with(env: Env, text: str, seconds: float) -> None:
    """Navide took ``text`` off the platform and stopped before anything was done with it."""
    env.store.add_inbound("telegram", "default", inbound.to_payload(InboundMessage(
        platform="telegram", account="default", chat_id="-100", thread_id="50", sender_id="7", sender_name="alice",
        text=text, message_id="before-the-stop", is_direct=False, ts=time.time())))
    _sent_ago(env, seconds)


@pytest.mark.parametrize("hours, reclaimed", [(2, False), (2, True), (25, False)])
async def test_a_message_never_said_to_be_kept_goes_in_after_a_restart_for_a_day(
        env: Env, hours: int, reclaimed: bool) -> None:
    _stopped_with(env, "sent just before it stopped", hours * 3600)
    fw = await _restart(env, _reclaimed if reclaimed else None)
    if hours > 24:
        await _until(lambda: _rows(env) == 0)
        assert env.fake.delivered == [] and _zh("not_sent_restart", count=1, items="「sent just before it stopped」") in env.tg.texts()
        return
    await _until(lambda: bool(env.fake.delivered))
    assert [d[1] for d in env.fake.delivered] == ["sent just before it stopped"]
    assert not reclaimed or len(fw.calls) == 1


@pytest.mark.parametrize("code", ["window-timeout", "fresh-refused", "workspace-missing"])
async def test_the_half_hour_runs_once_the_chat_was_answered(env: Env, code: str) -> None:
    def noted() -> bool:
        [(_row, _created, payload)] = env.store.inbound("telegram", "default")
        return bool(payload.get("kept_at"))

    fw = _reclaimed(env, agent="claude")
    fw.result = {"ok": False, "code": code, "started": False}
    fw.gate = asyncio.Event()
    await env.inbound("hello", wait=False)
    await _until(lambda: len(fw.calls) == 1)
    assert not noted()  # opening: a restart now would find nothing said of it
    fw.gate.set()
    await env.m.wait_idle()
    assert noted()
    _sent_ago(env, 31 * 60)
    fw = await _restart(env, _reclaimed)
    await _until(lambda: _rows(env) == 0)
    assert env.fake.delivered == [] and fw.calls == []
    assert env.tg.texts() == [_zh("not_sent_expired", minutes=int(wake.STASH_TTL_S // 60), count=1, items="「hello」")]


@pytest.mark.parametrize("carded", [False, True])
async def test_how_long_a_prompt_holds_a_message_is_told_later_when_it_cannot_be_now(env: Env, carded: bool) -> None:
    env.fake.kind = "permission"
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "awaiting"}
    if carded:
        await env.inbound("first")  # the prompt's card is posted here
    env.tg.fail_sends_after, env.tg.fail_times = len(env.tg.sent), 9
    await env.inbound("hello")
    env.tg.fail_sends_after = None
    await env.m.outbound.run_due(everything=True)
    said = held.text("zh-TW", "held", n=2 if carded else 1, minutes=int(held.HELD_TTL_S // 60))
    assert len([t for t in env.tg.texts() if t.startswith(said)]) == 1


async def test_that_a_message_is_held_is_not_told_once_it_no_longer_is(env: Env) -> None:
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "awaiting"}
    env.tg.fail_sends_after, env.tg.fail_times = len(env.tg.sent), 9  # its card and the notice
    await env.inbound("hello")
    env.tg.fail_sends_after, env.tg.fail_times = None, 1
    assert env.store.outbound_count() == 1
    env.fake.states["pane-1"] = {"exists": True, "busy": False, "display_status": "idle"}
    await _until(lambda: bool(env.fake.delivered))
    await env.m.wait_idle()
    before = env.tg.texts()
    await env.m.outbound.run_due(everything=True)
    assert env.store.outbound_count() == 0 and env.tg.texts() == before


async def test_what_a_restart_found_too_old_is_told_later_when_it_cannot_be_now(env: Env, monkeypatch) -> None:
    _stopped_with(env, "hello", 25 * 3600)

    async def fails(*_args: Any, **_kw: Any) -> list[str]:
        raise RuntimeError("send failed")

    with monkeypatch.context() as patch:
        patch.setattr(type(env.tg), "send_text", fails)
        await _restart(env)
        await _until(lambda: _rows(env) == 0)
    said = _zh("not_sent_restart", count=1, items="「hello」")
    assert said not in env.tg.texts()
    await env.m.outbound.run_due(everything=True)
    assert env.tg.texts().count(said) == 1


async def test_a_message_from_before_a_restart_is_kept_for_as_long_as_it_is_then_told(env: Env) -> None:
    _wakeable(env)
    _stopped_with(env, "hello", 2 * 3600)
    await _restart(env, _wakeable)
    await _until(lambda: env.tg.texts()[-1:] == [_zh("offline_wake", minutes=int(wake.STASH_TTL_S // 60))])
    assert _rows(env) == 1
    _sent_ago(env, 31 * 60)  # told, and half an hour went by
    await _restart(env, _wakeable)
    await _until(lambda: _rows(env) == 0)
    assert _zh("not_sent_expired", minutes=int(wake.STASH_TTL_S // 60), count=1, items="「hello」") in env.tg.texts()


async def test_a_message_kept_for_a_prompt_does_not_last_longer_for_a_restart(env: Env) -> None:
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "awaiting"}
    await env.inbound("while it asked")
    assert _rows(env) == 1 and env.fake.delivered == []
    _sent_ago(env, 31 * 60)
    env.fake.states["pane-1"] = {"exists": True, "busy": False, "display_status": "idle"}
    await _restart(env)
    await _until(lambda: _rows(env) == 0)
    assert env.fake.delivered == []
    assert _zh("not_sent_expired", minutes=int(wake.STASH_TTL_S // 60), count=1,
               items="「while it asked」") in env.tg.texts()


async def test_a_kept_message_ages_while_the_computer_sleeps(env: Env) -> None:
    _wakeable(env)
    await env.inbound("before the lid closed")
    [(_, msg)] = next(iter(env.m._wake_kept.values()))
    msg.ts = msg.received_at = msg.kept_at = time.time() - 31 * 60  # the manager's own clock stood still
    env.fake.gone.discard("pane-1")
    await _until(lambda: _rows(env) == 0)
    assert env.fake.delivered == []


async def test_a_message_told_how_long_it_lasts_is_told_what_is_left(env: Env) -> None:
    _reclaimed(env)
    env.m._wake_limits.waking = "another chat"
    await env.inbound("hello")
    _sent_ago(env, 20 * 60)

    def busy(e: Env) -> FakeWake:
        fw = _reclaimed(e)
        e.m._wake_limits.waking = "another chat"
        return fw

    await _restart(env, busy)
    await _until(lambda: env.tg.texts()[-1] == _zh("offline_wake", minutes=10))


async def test_an_expiry_that_could_not_be_told_is_told_later(env: Env) -> None:
    _wakeable(env)
    await env.inbound("hello")
    [(_, msg)] = next(iter(env.m._wake_kept.values()))
    env.tg.fail_sends_after = len(env.tg.sent)
    msg.ts = msg.received_at = msg.kept_at = time.time() - 31 * 60
    await _until(lambda: _rows(env) == 0)
    said = _zh("not_sent_expired", minutes=int(wake.STASH_TTL_S // 60), count=1, items="「hello」")
    assert said not in env.tg.texts()
    await env.m.outbound.run_due(everything=True)
    assert env.tg.texts().count(said) == 1


async def test_a_message_does_not_expire_unsaid_while_its_bot_is_off(env: Env) -> None:
    _wakeable(env)
    await env.inbound("hello")
    [(_, msg)] = next(iter(env.m._wake_kept.values()))
    bot = env.m._adapters.pop(("telegram", "default"))
    msg.ts = msg.received_at = msg.kept_at = time.time() - 31 * 60
    await asyncio.sleep(0.1)
    assert _rows(env) == 1
    env.m._adapters[("telegram", "default")] = bot
    await _until(lambda: _rows(env) == 0)
    assert _zh("not_sent_expired", minutes=int(wake.STASH_TTL_S // 60), count=1, items="「hello」") in env.tg.texts()


async def test_a_message_kept_for_a_prompt_does_not_expire_unsaid_while_its_bot_is_off(env: Env) -> None:
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "awaiting"}
    await env.inbound("hello")
    [[(_, msg, _binding)]] = env.m._prompt_held.values()
    bot = env.m._adapters.pop(("telegram", "default"))
    msg.ts = msg.received_at = msg.kept_at = time.time() - 31 * 60
    await asyncio.sleep(0.1)
    assert _rows(env) == 1
    env.m._adapters[("telegram", "default")] = bot
    await _until(lambda: _rows(env) == 0)
    said = held.text("zh-TW", "expired", minutes=int(held.HELD_TTL_S // 60), count=1, items="「hello」")
    assert env.tg.texts().count(said) == 1 and env.fake.delivered == []


async def test_what_a_prompt_held_back_when_its_bot_was_off_is_told_later(env: Env) -> None:
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "awaiting"}
    await env.inbound("hello")
    bot = env.m._adapters.pop(("telegram", "default"))
    env.fake.states["pane-1"] = {"exists": True, "busy": False, "display_status": "idle"}
    await _until(lambda: _rows(env) == 0)
    env.m._adapters[("telegram", "default")] = bot
    await env.m.outbound.run_due(everything=True)
    assert env.tg.texts().count(held.text("zh-TW", "revoked", count=1, items="「hello」")) == 1
    assert env.fake.delivered == []


async def test_that_a_pane_went_away_while_its_bot_was_off_is_told_later(env: Env) -> None:
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "awaiting"}
    await env.inbound("hello")
    bot = env.m._adapters.pop(("telegram", "default"))
    env.fake.gone.add("pane-1")
    await _until(lambda: _rows(env) == 0)
    env.m._adapters[("telegram", "default")] = bot
    await env.m.outbound.run_due(everything=True)
    assert env.tg.texts().count(held.text("zh-TW", "gone", count=1, items="「hello」")) == 1


# --- kept messages stay in order, whatever the pane does meanwhile ------------------


@pytest.mark.parametrize("paid", [False, True])
async def test_what_is_left_when_the_window_closes_stays_kept(env: Env, paid: bool) -> None:
    fw = _wakeable(env)
    env.m._seams = dataclasses.replace(env.m._seams, wake_paid=lambda _ws, _sid: paid)
    await env.inbound("one")
    await env.inbound("two")
    live = [True]
    deliver = env.m._seams.deliver

    async def closing(*a: Any, **kw: Any) -> dict[str, Any]:
        live[0] = False
        return await deliver(*a, **kw)

    env.m._seams = dataclasses.replace(env.m._seams, deliver=closing, pane_live=lambda _pane_id: live[0])
    env.fake.gone.discard("pane-1")
    await _until(lambda: len(env.fake.delivered) == 1)
    await asyncio.sleep(0.1)
    assert [d[1] for d in env.fake.delivered] == ["one"] and fw.calls == []
    assert [m.text for _, m in next(iter(env.m._wake_kept.values()))] == ["two"]
    await env.inbound("three")  # no prompt is on screen to wait for: its window is closed
    said = _zh("offline_wake", minutes=int(wake.STASH_TTL_S // 60))
    assert env.tg.texts()[-1] == said and env.tg.buttons[said][0] == (
        (_zh("button_paid"), WAKE_CALLBACK) if paid else wake_buttons("zh-TW")[0])
    env.m._seams = dataclasses.replace(env.m._seams, deliver=deliver)
    live[0] = True
    await _until(lambda: len(env.fake.delivered) == 3)
    assert [d[1] for d in env.fake.delivered] == ["one", "two", "three"]


async def test_what_waits_for_a_prompt_goes_in_before_what_was_kept_after_it(env: Env) -> None:
    _wakeable(env)
    await env.inbound("one")
    await env.inbound("two")
    asking = {"exists": True, "busy": True, "display_status": "awaiting"}
    held_by = env.m._held_by_prompt

    async def comes_to_a_prompt(*a: Any, **kw: Any) -> bool:
        env.fake.states["pane-1"] = asking  # just as the first one was about to go in
        return await held_by(*a, **kw)

    env.m._held_by_prompt = comes_to_a_prompt  # type: ignore[method-assign]
    env.fake.gone.discard("pane-1")
    await _until(lambda: bool(env.m._prompt_held.get("pane-1")))
    env.m._held_by_prompt = held_by  # type: ignore[method-assign]
    [[(_, _msg, binding)]] = env.m._prompt_held.values()
    env.fake.states["pane-1"] = {"exists": True, "busy": False, "display_status": "idle"}
    await env.m._deliver_kept(_msg, binding, "pane-1", "zh-TW")  # the one that looks first
    await _until(lambda: len(env.fake.delivered) == 2)
    assert [d[1] for d in env.fake.delivered] == ["one", "two"]


async def test_channels_turned_off_while_messages_go_in_hold_nothing_up_afterwards(env: Env) -> None:
    """The first is stuck on its way in and the second queued behind it when channels go off:
    neither still counts as ahead once they are on again."""
    _wakeable(env)
    env.fake.gone.discard("pane-1")
    env.fake.kind = "permission"
    env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "awaiting"}
    await env.inbound("one")
    await env.inbound("two")
    seams = env.m._seams

    async def stuck(*_a: Any, **_kw: Any) -> dict[str, Any]:
        await asyncio.Event().wait()
        return {}

    env.m._seams = dataclasses.replace(seams, deliver=stuck)
    env.fake.states["pane-1"] = {"exists": True, "busy": False, "display_status": "idle"}
    await _until(lambda: len(env.m._going_in.get("pane-1", [])) == 2)
    await env.m.set_global_enabled(False)
    assert env.m._going_in == {}
    env.m._seams = seams
    await env.m.set_global_enabled(True)
    await env.m.wait_idle()
    env.fake.gone.add("pane-1")
    await env.inbound("kept")  # the pane is offline: this one looks for what is ahead before it goes in
    env.fake.gone.discard("pane-1")
    await _until(lambda: "kept" in [d[1] for d in env.fake.delivered])
    await env.inbound("new")
    assert [d[1] for d in env.fake.delivered][-2:] == ["kept", "new"]


@pytest.mark.parametrize("busy", [0.0, 0.05])
@pytest.mark.parametrize("_again", range(20))
async def test_what_leaves_a_prompt_is_not_overtaken_on_its_way_in(env: Env, busy: float, _again: int) -> None:
    """Only the two watchers and the chat's own queue at work: a look at what was kept for the
    wake, already running as the prompt clears, must not send it before what waited."""
    _wakeable(env)
    await env.inbound("one")
    await env.inbound("two")
    held_by, lang = env.m._held_by_prompt, env.m._lang

    async def comes_to_a_prompt(*a: Any, **kw: Any) -> bool:
        env.fake.states["pane-1"] = {"exists": True, "busy": True, "display_status": "awaiting"}
        return await held_by(*a, **kw)

    async def slow_settings() -> str:
        await asyncio.sleep(busy)
        return await lang()

    env.m._held_by_prompt = comes_to_a_prompt  # type: ignore[method-assign]
    env.fake.gone.discard("pane-1")
    await _until(lambda: bool(env.m._prompt_held.get("pane-1")))
    env.m._held_by_prompt = held_by  # type: ignore[method-assign]
    await asyncio.sleep(0.03)  # both watchers are at work
    env.m._lang = slow_settings  # type: ignore[method-assign]
    env.fake.states["pane-1"] = {"exists": True, "busy": False, "display_status": "idle"}
    await _until(lambda: len(env.fake.delivered) == 2)
    assert [d[1] for d in env.fake.delivered] == ["one", "two"]


# --- a kept message is read as it would be with the pane open -----------------------


def _children(env: Env) -> None:
    rows = [{"pane_id": pid, "name": name, "qualified_name": f"proj/{name}", "spawned_by": parent,
             "display_status": "idle"} for pid, name, parent in (("pane-1", "main", ""), ("pane-2", "tester", "pane-1"))]
    env.m._seams = dataclasses.replace(env.m._seams, pane_directory=lambda: rows)


async def _settles(env: Env, count: int) -> None:
    """Only the ``count`` messages a pane was given are still on record, each under the key it
    was handed over with, and they go once the window says that they were delivered."""
    def handed() -> list[bool]:
        return [bool(row.get("handed_key")) for _, _, row in env.store.inbound("telegram", "default")]

    await _until(lambda: handed() == [True] * count)
    env.fake.verdicts.update({f"k{n + 1}": {"status": "delivered"} for n in range(count)})
    await _until(lambda: _rows(env) == 0)


async def test_a_message_for_a_child_pane_opens_the_pane_and_goes_to_the_child(env: Env) -> None:
    fw = _reclaimed(env)
    _children(env)
    await env.inbound("@tester run e2e again")
    await env.inbound("and you wait")
    await _until(lambda: len(env.fake.delivered) == 2)
    assert [d[:2] for d in env.fake.delivered] == [("pane-2", "run e2e again"), ("pane-1", "and you wait")]
    assert len(fw.calls) == 1
    await _settles(env, 2)


async def test_kept_messages_for_a_child_pane_are_not_rate_limited(env: Env) -> None:
    _wakeable(env)
    _children(env)
    env.store.chat_rate_max = lambda: 2  # type: ignore[method-assign]
    for n in range(4):
        await env.inbound(f"@tester step {n}")
    assert _rows(env) == 4 and env.fake.delivered == []
    env.fake.gone.discard("pane-1")  # opened at the computer
    await _until(lambda: len(env.fake.delivered) >= 4)
    assert [d[:2] for d in env.fake.delivered] == [("pane-2", f"step {n}") for n in range(4)]


async def test_a_burst_past_the_users_cap_while_the_pane_opens_is_told_message_by_message(env: Env) -> None:
    fw = _reclaimed(env)
    env.store.chat_rate_max = lambda: 2  # type: ignore[method-assign]
    fw.gate = asyncio.Event()
    for n in range(4):
        await env.inbound(f"step {n}", wait=False)  # the first is kept, the others wait behind its wake
    await _until(lambda: len(fw.calls) == 1)
    fw.gate.set()
    refusals = {notices.text("zh-TW", "chat_rate", max=2, wait=s) for s in range(int(mgr_mod.CHAT_RATE_WINDOW_S) + 1)}
    await _until(lambda: len(env.fake.delivered) + sum(t in refusals for t in env.tg.texts()) >= 4)
    assert [d[:2] for d in env.fake.delivered] == [("pane-1", "step 0"), ("pane-1", "step 1")]
    assert sum(t in refusals for t in env.tg.texts()) == 2
    await _settles(env, 2)


@pytest.mark.parametrize("command", ["/status", "/model", "/diff", "/verbosity full"])
async def test_a_kept_command_is_answered_by_navide_once_the_pane_is_open(env: Env, command: str) -> None:
    _reclaimed(env)
    await env.inbound(command)
    told = len(env.tg.sent)
    await env.inbound("hello")
    await _until(lambda: bool(env.fake.delivered))
    assert [d[1] for d in env.fake.delivered] == ["hello"]
    # Its own answer came besides what the wake says.
    said = [text for _, text in env.tg.sent[told:]]
    assert [t for t in said if t not in (_zh("waking"), _zh("woke"), _zh("woke_sent", count=1), _zh("woke_sent", count=2))]
    await _settles(env, 1)


async def test_what_follows_a_kept_command_goes_to_the_pane_that_command_opened(env: Env, monkeypatch) -> None:
    fw = _reclaimed(env)
    fw.gate = asyncio.Event()  # both are kept before the pane is open

    async def switch(*_args: Any) -> None:  # what /cli ends in: a new pane, the binding moved to it
        env.fake.aliases["pane-1"] = "pane-9"
        await env.m.rebind("pane-1", "pane-9")

    monkeypatch.setattr(env.m, "_cli_command", switch)
    await env.inbound("/cli codex", wait=False)
    await env.inbound("do it", wait=False)  # a command alone opens nothing
    await _until(lambda: len(fw.calls) == 1 and _rows(env) == 2)
    fw.gate.set()
    await _until(lambda: bool(env.fake.delivered))
    assert [d[:2] for d in env.fake.delivered] == [("pane-9", "do it")]
    assert held.text("zh-TW", "revoked", count=1, items="「do it」") not in env.tg.texts()
    await _settles(env, 1)


# --- a pane held back by another wake opens by itself -------------------------------


async def test_the_second_of_two_reclaimed_panes_opens_once_the_first_has(env: Env) -> None:
    fw = _reclaimed(env)
    env.m._wake_limits.waking = "another chat"
    await env.inbound("hello")
    await asyncio.sleep(0.1)
    assert fw.calls == [] and env.fake.delivered == []
    env.m._wake_limits.waking = ""
    await _until(lambda: bool(env.fake.delivered))
    await asyncio.sleep(0.1)
    assert [d[1] for d in env.fake.delivered] == ["hello"] and len(fw.calls) == 1 and fw.automatic


async def test_a_pane_held_back_is_tried_once(env: Env) -> None:
    fw = _reclaimed(env)
    fw.result = {"ok": False, "code": "window-timeout", "started": False}  # no cooldown either
    env.m._wake_limits.waking = "another chat"
    await env.inbound("hello")
    env.m._wake_limits.waking = ""
    await _until(lambda: len(fw.calls) == 1)
    await asyncio.sleep(0.1)
    assert len(fw.calls) == 1 and env.fake.delivered == [] and _rows(env) == 1
    assert env.tg.texts()[-1] == _zh("failed", reason=_zh("reason_window")) + _KEPT


async def test_a_pane_held_back_does_not_open_for_a_message_past_its_time(env: Env) -> None:
    fw = _reclaimed(env)
    env.m._wake_limits.waking = "another chat"
    await env.inbound("hello")
    [(_, msg)] = next(iter(env.m._wake_kept.values()))
    msg.ts = msg.received_at = msg.kept_at = time.time() - 31 * 60
    env.m._wake_limits.waking = ""
    await _until(lambda: _rows(env) == 0)
    await asyncio.sleep(0.1)
    assert fw.calls == [] and env.fake.delivered == []


async def test_a_pane_held_back_does_not_open_for_a_sender_no_longer_allowed(env: Env) -> None:
    fw = _reclaimed(env)
    env.m._wake_limits.waking = "another chat"
    await env.inbound("hello")
    env.store.remove_allow("telegram", "7")
    env.m._wake_limits.waking = ""
    await asyncio.sleep(0.1)
    assert fw.calls == [] and env.fake.delivered == []


async def test_a_pane_held_back_still_asks_before_spending_a_key(env: Env) -> None:
    fw = _reclaimed(env)
    fw.result = {"ok": False, "code": "paid-confirm", "started": False}
    env.m._wake_limits.waking = "another chat"
    await env.inbound("hello")
    env.m._wake_limits.waking = ""
    await _until(lambda: len(fw.calls) == 1)
    await env.m.wait_idle()
    await asyncio.sleep(0.1)
    notice = _zh("offline_wake", minutes=int(wake.STASH_TTL_S // 60))
    assert fw.automatic and len(fw.calls) == 1 and env.fake.delivered == []
    assert env.tg.buttons[notice][0] == (_zh("button_paid"), WAKE_CALLBACK)
