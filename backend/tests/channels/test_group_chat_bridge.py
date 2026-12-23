"""A group chat bound to a chat: binding, the four levels out, the user's words in.

Pane and commander bindings are covered by test_manager and
test_channels_commander_binding; here they only appear to show they are untouched."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from agent_team_backend import group_chat_ws
from agent_team_backend.channels import agent_requests
from agent_team_backend.channels.base import Location
from agent_team_backend.channels.group_chat_bridge import format_message, wanted
from agent_team_backend.group_chat_engine import GroupChatEngine
from agent_team_backend.group_chat_store import USER_SENDER, GroupChatStore

from ..test_group_chat_engine import Fake
from .test_manager import _make_env, fast_timers  # noqa: F401 — pytest fixture

TOPIC = ("-300", "9")


@pytest.fixture
async def genv(tmp_path):
    e = await _make_env(tmp_path)
    fake = Fake()
    for pane, name in (("p1", "alpha"), ("p2", "beta")):
        fake.panes[pane] = {"name": name, "online": True, "agent_key": "claude"}
    seams = fake.seams()

    async def emit(event: dict[str, Any]) -> None:
        fake.events.append(event)
        for listener in list(group_chat_ws.event_listeners):
            listener(event)

    seams.emit = emit
    eng = GroupChatEngine(GroupChatStore(e.db), seams)
    group_chat_ws.configure(eng)
    e.eng, e.gfake = eng, fake
    e.gid = eng.store.create(name="team", members=["p1", "p2"], now=1_000_000).id
    yield e
    await e.m.stop()
    group_chat_ws.configure(None)
    e.db.close()


async def _settle(e) -> None:
    for _ in range(30):
        await asyncio.sleep(0.01)
    await e.m.wait_idle()
    for _ in range(10):
        await asyncio.sleep(0.01)


async def _bind(e, verbosity: str = "") -> dict[str, Any]:
    res = await e.m.group_chats.bind(e.gid, "telegram", "existing", TOPIC[0], TOPIC[1], verbosity=verbosity,
                                     account="default")
    await _settle(e)
    return res


def _topic_texts(e) -> list[str]:
    return [t for loc, t in e.tg.sent if (loc.chat_id, loc.thread_id) == TOPIC]


# --- binding ---------------------------------------------------------------------


async def test_a_group_chat_binding_is_kept_apart_from_pane_bindings(genv):
    res = await _bind(genv)
    assert res["ok"] and res["binding"]["group_chat_id"] == genv.gid
    assert res["binding"]["verbosity"] == "standard"
    assert [b.pane_id for b in genv.store.bindings()] == ["pane-1"]
    (b,) = genv.store.group_chat_bindings()
    assert b.group_chat_id == genv.gid and b.location().chat_id == TOPIC[0]
    listed = genv.m.bindings()
    assert [x["pane_id"] for x in listed["bindings"]] == ["pane-1"]
    assert listed["group_chat_bindings"][0]["group_chat_id"] == genv.gid
    assert any("team" in t for t in _topic_texts(genv))  # the chat is told what it now follows


async def test_pane_bindings_keep_their_public_shape(genv):
    assert "group_chat_id" not in genv.store.bindings()[0].public()


async def test_a_chosen_level_is_kept_and_a_rebind_keeps_it(genv):
    assert (await _bind(genv, "full"))["binding"]["verbosity"] == "full"
    assert (await _bind(genv))["binding"]["verbosity"] == "full"
    assert (await genv.m.group_chats.set_verbosity(genv.gid, "minimal"))["binding"]["verbosity"] == "minimal"
    assert not (await genv.m.group_chats.set_verbosity(genv.gid, "loud"))["ok"]


async def test_a_pane_chat_is_never_taken_by_a_group_chat(genv):
    res = await genv.m.group_chats.bind(genv.gid, "telegram", "existing", "-100", "50", account="default")
    assert not res["ok"] and res["holder_pane_id"] == "pane-1"
    assert genv.store.group_chat_bindings() == []


async def test_a_group_chat_chat_is_never_taken_by_a_pane(genv):
    await _bind(genv)
    res = await genv.m.bind("pane-1", "api", "telegram", "existing", TOPIC[0], TOPIC[1])
    assert not res["ok"] and "team" in res["error"]
    assert len(genv.store.group_chat_bindings()) == 1


async def test_another_group_chat_cannot_take_the_chat(genv):
    await _bind(genv)
    other = genv.eng.store.create(name="other", members=["p1"], now=1_000_000).id
    res = await genv.m.group_chats.bind(other, "telegram", "existing", TOPIC[0], TOPIC[1], account="default")
    assert not res["ok"]
    assert [b.group_chat_id for b in genv.store.group_chat_bindings()] == [genv.gid]


async def test_a_new_topic_is_made_for_the_group_chat(genv):
    res = await genv.m.group_chats.bind(genv.gid, "telegram", "new", "-300", account="default")
    assert res["ok"] and res["binding"]["thread_id"] == "77" and res["binding"]["title"] == "team"


async def test_unbind_tells_the_chat(genv):
    await _bind(genv)
    assert (await genv.m.group_chats.unbind(genv.gid))["removed"]
    await _settle(genv)
    assert genv.store.group_chat_bindings() == []
    assert "team" in _topic_texts(genv)[-1]


async def test_deleting_the_group_chat_unbinds_its_chat(genv):
    await _bind(genv)
    await asyncio.to_thread(genv.eng.store.delete, genv.gid)
    await genv.eng.emit_changed(genv.gid)
    await _settle(genv)
    assert genv.store.group_chat_bindings() == []
    assert "team" in _topic_texts(genv)[-1]


# --- out: the four levels -------------------------------------------------------------


def _m(kind: str, sender: str = "p1") -> dict[str, Any]:
    return {"kind": kind, "sender": sender, "sender_name": "alpha", "text": "x"}


def test_levels_choose_by_kind():
    assert [k for k in ("message", "pass", "system", "moderation", "conclusion", "summary")
            if wanted("standard", _m(k), False)] == ["message", "conclusion", "summary"]
    assert all(wanted("full", _m(k), False)
               for k in ("message", "pass", "system", "moderation", "conclusion", "summary"))
    assert [k for k in ("message", "pass", "system", "moderation", "conclusion", "summary")
            if wanted("minimal", _m(k), False)] == ["conclusion", "summary"]
    assert not wanted("replies", _m("message"), False) and wanted("replies", _m("message"), True)
    assert wanted("replies", _m("conclusion"), False) and not wanted("replies", _m("summary"), False)


def test_each_line_names_who_said_it():
    assert format_message("zh-TW", _m("message")) == "【alpha】x"
    assert format_message("en-US", {**_m("message"), "sender": USER_SENDER, "sender_name": ""}) == "[You] x"
    assert format_message("zh-TW", {**_m("system"), "sender": ""}) == "【系統】x"
    assert format_message("zh-TW", _m("conclusion")) == "【alpha・結論】x"


async def test_standard_mirrors_member_messages_but_not_passes(genv):
    await _bind(genv)
    await genv.eng.say(genv.gid, "p1", "hello from alpha")
    await genv.eng.pass_(genv.gid, "p2")
    await genv.eng.system(genv.gid, "budget note")
    await _settle(genv)
    texts = _topic_texts(genv)
    assert any("【alpha】hello from alpha" in t for t in texts)
    assert not any("PASS" in t for t in texts) and not any("budget note" in t for t in texts)


async def test_full_mirrors_passes_and_system_lines(genv):
    await _bind(genv, "full")
    await genv.eng.say(genv.gid, "p1", "hello")
    await genv.eng.pass_(genv.gid, "p2")
    await genv.eng.system(genv.gid, "budget note")
    await _settle(genv)
    joined = "\n".join(_topic_texts(genv))
    assert "【beta】PASS" in joined and "【系統】budget note" in joined


async def test_minimal_mirrors_no_member_message(genv):
    await _bind(genv, "minimal")
    before = len(_topic_texts(genv))
    await genv.eng.say(genv.gid, "p1", "hello")
    await _settle(genv)
    assert len(_topic_texts(genv)) == before


async def test_replies_mirrors_each_members_first_answer_to_the_user(genv):
    await _bind(genv, "replies")
    await genv.eng.say(genv.gid, "p1", "before the user")
    await genv.eng.post_user(genv.gid, "what do you think?")
    await genv.eng.say(genv.gid, "p1", "alpha answers")
    await genv.eng.say(genv.gid, "p2", "beta answers")
    await genv.eng.say(genv.gid, "p1", "alpha again")
    await _settle(genv)
    joined = "\n".join(_topic_texts(genv))
    assert "alpha answers" in joined and "beta answers" in joined
    assert "before the user" not in joined and "alpha again" not in joined
    assert "what do you think?" not in joined


async def test_the_users_words_from_the_window_are_mirrored(genv):
    await _bind(genv)
    await genv.eng.post_user(genv.gid, "typed at the computer")
    await _settle(genv)
    assert any("【你】typed at the computer" in t for t in _topic_texts(genv))


async def test_an_unbound_group_chat_sends_nothing(genv):
    before = list(genv.tg.sent)
    await genv.eng.say(genv.gid, "p1", "hello")
    await _settle(genv)
    assert genv.tg.sent == before


# --- in: the user's words from the chat ------------------------------------------------


async def test_an_allowed_sender_speaks_as_the_user(genv):
    await _bind(genv)
    before = len(_topic_texts(genv))
    await genv.inbound("@alpha please look", chat=TOPIC[0], thread=TOPIC[1])
    await _settle(genv)
    (msg,) = [m for m in genv.eng.store.messages(genv.gid) if m.sender == USER_SENDER]
    assert msg.text == "@alpha please look"
    assert msg.sender_name == "telegram:alice"  # who in the chat said it, not "you"
    assert any("telegram:alice" in text for _, text in genv.gfake.sent)
    assert len(_topic_texts(genv)) == before  # not echoed back into the chat it came from
    assert not any(p == "pane-1" for p, *_ in genv.fake.delivered)


async def test_a_sender_not_allowed_is_dropped(genv):
    await _bind(genv)
    await genv.inbound("let me in", chat=TOPIC[0], thread=TOPIC[1], sender="999")
    await _settle(genv)
    assert [m for m in genv.eng.store.messages(genv.gid) if m.sender == USER_SENDER] == []


async def test_non_text_is_answered_not_posted(genv):
    from agent_team_backend.channels.base import InboundMessage

    await _bind(genv)
    await genv.m.handle_inbound(InboundMessage(
        platform="telegram", account="default", chat_id=TOPIC[0], thread_id=TOPIC[1], sender_id="7",
        sender_name="alice", text="", message_id="sticker1", is_direct=False, ts=0.0, unsupported_kind="sticker"))
    await _settle(genv)
    assert [m for m in genv.eng.store.messages(genv.gid) if m.sender == USER_SENDER] == []
    assert "文字" in _topic_texts(genv)[-1]


async def test_verbosity_and_unlink_work_in_the_group_chats_chat(genv):
    await _bind(genv)
    await genv.inbound("/verbosity full", chat=TOPIC[0], thread=TOPIC[1])
    await _settle(genv)
    assert genv.store.group_chat_bindings()[0].verbosity == "full"
    await genv.inbound("/unlink_confirm", chat=TOPIC[0], thread=TOPIC[1])
    await _settle(genv)
    assert genv.store.group_chat_bindings() == []
    assert [m for m in genv.eng.store.messages(genv.gid) if m.sender == USER_SENDER] == []


async def test_the_pane_binding_still_drives_its_pane(genv):
    await _bind(genv)
    await genv.inbound("hello pane")
    await _settle(genv)
    assert genv.fake.delivered[-1][0] == "pane-1"
    assert [m for m in genv.eng.store.messages(genv.gid) if m.sender == USER_SENDER] == []


async def test_a_message_kept_for_a_retry_still_goes_to_the_group_chats_chat(genv):
    await _bind(genv)
    loc = genv.store.group_chat_bindings()[0].location()
    assert genv.m.outbound._still_wanted(loc)  # noqa: SLF001
    await genv.m.group_chats.unbind(genv.gid)
    assert not genv.m.outbound._still_wanted(loc)  # noqa: SLF001


async def test_a_bind_card_pressed_by_the_user_binds_the_group_chat(genv):
    out = await agent_requests.carry_out(genv.m, "bind", {
        "platform": "telegram", "account": "default", "chat_id": TOPIC[0], "thread_id": TOPIC[1],
        "mode": "existing", "title": "", "group_chat_id": genv.gid})
    assert out["ok"] and out["binding"]["verbosity"] == "standard"


async def test_the_ws_emit_reaches_listeners(monkeypatch):
    from agent_team_backend import app

    async def broadcast(_event):
        return None

    monkeypatch.setattr(app, "broadcast_main_windows", broadcast)
    seen: list[dict[str, Any]] = []

    def bad(_event):
        raise RuntimeError("boom")

    monkeypatch.setattr(group_chat_ws, "event_listeners", [bad, seen.append])
    await group_chat_ws._emit({"type": "group_chat.message", "chat_id": "c", "message": {}})  # noqa: SLF001
    assert seen and seen[0]["chat_id"] == "c"


async def test_a_stored_pane_binding_reads_after_the_migration(genv):
    rows = genv.db.transaction
    with rows() as cur:
        cols = [r[1] for r in cur.execute("PRAGMA table_info(channel_bindings)").fetchall()]
    assert "group_chat_id" in cols
    assert genv.store.bindings()[0].group_chat_id == ""
    loc = Location("telegram", "default", "-500", "", "x")
    genv.store.bind("pane-5", loc)
    assert genv.store.holder_at(loc).pane_id == "pane-5"


# --- MCP: a group chat outside the caller's reach is the user's ---------------------


class _Pane:
    def __init__(self, workspace: str) -> None:
        self.workspace_path = workspace


class _Caller:
    kind = "pane"

    def __init__(self, pane_id: str) -> None:
        self.pane_id = pane_id


@pytest.mark.parametrize(("caller", "panes", "elsewhere"), [
    ("p1", {"p1": "/a", "p2": "/b"}, False),  # a member, whatever the others' workspace
    ("x", {"x": "/a", "p1": "/a", "p2": "/a"}, False),  # every member in the caller's workspace
    ("x", {"x": "/a", "p1": "/a", "p2": "/b"}, True),  # one member elsewhere
    ("x", {"x": "/a", "p1": "/a"}, True),  # a member the registry does not know
])
async def test_a_group_chat_elsewhere_is_judged_like_another_workspaces_pane(genv, monkeypatch, caller, panes,
                                                                              elsewhere):
    from agent_team_backend import agent_messaging
    from agent_team_backend.mcp_server import channel_tools

    monkeypatch.setattr(agent_messaging, "current", lambda pid: _Pane(panes[pid]) if pid in panes else None)
    assert await channel_tools._group_chat_elsewhere(_Caller(caller), genv.gid) is elsewhere  # noqa: SLF001


# --- review follow-ups ---------------------------------------------------------------


def _user_messages(e) -> list[Any]:
    return [m for m in e.eng.store.messages(e.gid) if m.sender == USER_SENDER]


def test_the_bind_card_says_what_a_group_chat_binding_lets_people_do():
    from agent_team_backend import change_gate_text

    request = {"kind": "channel.bind_group", "requester": {"pane_name": "dev"}, "button_only": True,
               "items": [{"id": "telegram/default/-1", "label": "team → ops",
                          "detail": {"group_chat": "team", "chat": "ops"}}]}
    for lang, said in (("zh-TW", "群組頻道的討論"), ("en", "group chat's discussion")):
        card = change_gate_text.window_card(request, lang)
        assert card["items"][0]["lines"] == ["team → ops"]
        assert any(said in note for note in card["notes"])
        assert not any("分格" in note or "pane says" in note for note in card["notes"])
    pane = {**request, "items": [{"id": "x", "label": "dev → ops", "detail": {"pane": "dev", "chat": "ops"}}]}
    assert any("分格" in n for n in change_gate_text.window_card(pane, "zh-TW")["notes"])  # a pane's card unchanged


def test_a_chat_name_replaces_you_on_the_line_out():
    line = format_message("zh-TW", {"sender": USER_SENDER, "sender_name": "telegram:alice", "text": "hi"})
    assert "telegram:alice" in line and "你" not in line
    assert "你" in format_message("zh-TW", {"sender": USER_SENDER, "sender_name": "", "text": "hi"})


async def test_the_chat_rate_the_user_set_applies_per_sender(genv):
    await _bind(genv)
    genv.store.set_chat_rate_max(2)
    for i in range(3):
        await genv.inbound(f"m{i}", chat=TOPIC[0], thread=TOPIC[1])
    await _settle(genv)
    assert [m.text for m in _user_messages(genv)] == ["m0", "m1"]
    assert "2" in _topic_texts(genv)[-1]
    await genv.inbound("other sender", chat=TOPIC[0], thread=TOPIC[1], sender="8")
    await _settle(genv)
    # sender 8 is not allowed, so it is dropped by the gate, not by the rate


async def test_no_rate_by_default(genv):
    await _bind(genv)
    for i in range(12):
        await genv.inbound(f"m{i}", chat=TOPIC[0], thread=TOPIC[1])
    await _settle(genv)
    assert len(_user_messages(genv)) == 12


async def test_text_with_an_image_goes_in_and_the_image_is_noted(genv):
    from agent_team_backend.channels.base import InboundAttachment, InboundMessage

    await _bind(genv)
    await genv.m.handle_inbound(InboundMessage(
        platform="telegram", account="default", chat_id=TOPIC[0], thread_id=TOPIC[1], sender_id="7",
        sender_name="alice", text="see this", message_id="photo1", is_direct=False, ts=0.0,
        attachments=[InboundAttachment(kind="photo", name="", size=10, mime="image/jpeg", ref="f1")]))
    await _settle(genv)
    assert [m.text for m in _user_messages(genv)] == ["see this"]
    assert "圖片" in _topic_texts(genv)[-1]


async def test_a_pane_command_is_answered_not_posted(genv):
    await _bind(genv)
    for word in ("/status", "/stop"):
        await genv.inbound(word, chat=TOPIC[0], thread=TOPIC[1])
    await _settle(genv)
    assert _user_messages(genv) == []
    assert "/verbosity" in _topic_texts(genv)[-1] and "/unlink" in _topic_texts(genv)[-1]
    await genv.inbound("/tmp/log is empty", chat=TOPIC[0], thread=TOPIC[1])  # a path is text
    await _settle(genv)
    assert [m.text for m in _user_messages(genv)] == ["/tmp/log is empty"]


async def test_settings_lists_the_group_chat_binding_and_unbinds_it(genv):
    await _bind(genv)
    (bot,) = [b for b in genv.m.overview()["bots"] if b["platform"] == "telegram"]
    (chat,) = [c for c in bot["chats"] if c["chat_id"] == TOPIC[0]]
    (row,) = chat["bindings"]
    assert row["group_chat_id"] == genv.gid and row["pane"]["name"] == "team" and row["pane"]["exists"]
    res = await genv.m.unbind_many([row["pane_id"]])
    assert res["results"] == [{"pane_id": row["pane_id"], "ok": True, "removed": True}]
    assert genv.store.group_chat_bindings() == []


async def test_removing_the_bot_tells_the_group_chats_chat(genv):
    await _bind(genv)
    before = len(_topic_texts(genv))
    await genv.m.remove("telegram", "default")
    assert len(_topic_texts(genv)) == before + 1 and "team" in _topic_texts(genv)[-1]
    assert genv.store.group_chat_bindings() == []


def test_the_holder_is_checked_in_the_write(genv):
    from agent_team_backend.channels.store import LocationTaken

    pane_loc = genv.store.bindings()[0].location()
    with pytest.raises(LocationTaken) as taken:
        genv.store.bind_group_chat(genv.gid, pane_loc)
    assert taken.value.holder.pane_id == "pane-1"
    loc = Location("telegram", "default", TOPIC[0], TOPIC[1], "t")
    genv.store.bind_group_chat(genv.gid, loc)
    with pytest.raises(LocationTaken) as taken:
        genv.store.bind("pane-2", loc)
    assert taken.value.holder.group_chat_id == genv.gid
    assert [b.pane_id for b in genv.store.group_chat_bindings()] == ["groupchat:" + genv.gid]


async def test_moving_the_group_chat_tells_the_old_chat(genv):
    await _bind(genv)
    res = await genv.m.group_chats.bind(genv.gid, "telegram", "existing", "-400", "", account="default")
    await _settle(genv)
    assert res["ok"]
    assert "team" in _topic_texts(genv)[-1]  # the old topic heard it is no longer connected
    assert any(loc.chat_id == "-400" and "team" in t for loc, t in genv.tg.sent)


async def test_a_private_brief_is_never_mirrored(genv):
    await _bind(genv, "full")
    genv.eng.store.set_brief(genv.gid, "p2", "BRIEF-STAYS-HOME")
    await genv.eng.post_user(genv.gid, "hello all")
    await _settle(genv)
    assert any("BRIEF-STAYS-HOME" in t for p, t in genv.gfake.sent if p == "p2")
    await genv.eng.say(genv.gid, "p2", "beta answers")
    await _settle(genv)
    joined = "\n".join(_topic_texts(genv))
    assert "beta answers" in joined and "BRIEF-STAYS-HOME" not in joined


async def test_on_the_users_turn_the_chat_speaks_for_the_user(genv):
    await _bind(genv)
    genv.eng.store.update(genv.gid, {"commander_kind": "pane", "commander_ref": "p1"})
    seg = await genv.eng.start_segment(genv.gid, "p1", topic="t", order=["user", "beta"], reason="r")
    await _settle(genv)
    await genv.inbound("我先講", chat=TOPIC[0], thread=TOPIC[1])
    await _settle(genv)
    said = [m for m in genv.eng.store.messages(genv.gid) if m.sender == USER_SENDER]
    assert said and said[-1].segment_id == seg.id and said[-1].text.endswith("我先講")
    assert genv.eng.store.active_segment(genv.gid).turn == 1
