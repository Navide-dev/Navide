"""group_chat_store: chats, members in join order, messages, deliveries,
segments, and data surviving a reopen."""

from __future__ import annotations

import pytest

from agent_team_backend.db import Database
from agent_team_backend.group_chat_store import (
    BUDGET_AUTO,
    BUDGET_UNLIMITED,
    GroupChatInvalid,
    GroupChatNotFound,
    GroupChatStore,
    effective_budget,
    estimate_tokens,
)


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "navide.db")


@pytest.fixture
def store(db):
    return GroupChatStore(db)


def test_create_keeps_members_in_join_order_and_defaults(store):
    chat = store.create(name="設計討論", members=["p2", "p1", "p2", "p3"], now=10)
    assert [m.pane_id for m in store.members(chat.id)] == ["p2", "p1", "p3"]
    # New chats start on the auto budget; three rounds stays the default.
    assert chat.budget_per_hour == BUDGET_AUTO and chat.max_rounds == 3 and chat.offline_policy == "free"
    assert chat.commander_kind == "" and store.get(chat.id) == chat
    assert [c.id for c in store.list()] == [chat.id]


def test_join_leave_and_delete(store):
    chat = store.create(name="A", members=["p1"])
    store.add_member(chat.id, "p2")
    store.add_member(chat.id, "p2")  # joining twice is a no-op
    assert [m.pane_id for m in store.members(chat.id)] == ["p1", "p2"]
    store.remove_member(chat.id, "p1")
    assert [m.pane_id for m in store.members(chat.id)] == ["p2"]
    store.add_member(chat.id, "p1")
    assert [m.pane_id for m in store.members(chat.id)] == ["p2", "p1"]
    store.append(chat.id, kind="message", sender="p1", sender_name="one", text="hi")
    store.delete(chat.id)
    with pytest.raises(GroupChatNotFound):
        store.get(chat.id)
    assert store.members(chat.id) == [] and store.messages(chat.id) == []


def test_a_new_member_starts_after_the_existing_thread(store):
    chat = store.create(name="A", members=["p1"])
    store.append(chat.id, kind="message", sender="p1", sender_name="one", text="earlier")
    store.add_member(chat.id, "p2")
    assert next(m for m in store.members(chat.id) if m.pane_id == "p2").seen_seq == 1


def test_commander_and_settings_are_validated(store):
    with pytest.raises(GroupChatInvalid):
        store.create(name="", members=["p1"])
    with pytest.raises(GroupChatInvalid):
        store.create(name="A", members=["p1"], commander_kind="pane", commander_ref="p9")
    with pytest.raises(GroupChatInvalid):
        store.create(name="A", members=["p1"], budget_per_hour=5)
    with pytest.raises(GroupChatInvalid):
        store.create(name="A", members=["p1"], offline_policy="later")
    chat = store.create(name="A", members=["p1", "p2"], commander_kind="pane", commander_ref="p1")
    with pytest.raises(GroupChatInvalid):
        store.update(chat.id, {"id": "x"})
    updated = store.update(chat.id, {"budget_per_hour": 20_000, "offline_policy": "ask"})
    assert updated.budget_per_hour == 20_000 and updated.offline_policy == "ask"


def test_messages_are_ordered_and_masked(store):
    chat = store.create(name="A", members=["p1"])
    fake_key = "sk-" + "ant-" + "api03-" + "x" * 40
    for i in range(5):
        store.append(chat.id, kind="message", sender="p1", sender_name="one", text=f"m{i}")
    leaked = store.append(chat.id, kind="message", sender="p1", sender_name="one", text=f"key {fake_key}")
    assert fake_key not in leaked.text
    assert [m.seq for m in store.messages(chat.id)] == [1, 2, 3, 4, 5, 6]
    assert [m.seq for m in store.messages(chat.id, after_seq=2, limit=2)] == [5, 6]
    assert store.last_seq(chat.id) == 6
    with pytest.raises(GroupChatInvalid):
        store.append(chat.id, kind="shout", sender="p1", sender_name="one", text="x")


def test_budget_counts_only_the_last_hour(store):
    chat = store.create(name="A", members=["p1", "p2"])
    store.record_delivery(chat.id, "p1", 100, now=1_000)
    store.record_delivery(chat.id, "p2", 50, now=4_000)
    assert store.used_last_hour(chat.id, now=4_000) == 150
    assert store.used_last_hour(chat.id, now=4_700) == 50
    assert store.used_by_member(chat.id) == {"p1": 100, "p2": 50}


def test_one_open_segment_at_a_time(store):
    chat = store.create(name="A", members=["p1", "p2"])
    seg = store.start_segment(chat.id, topic="誰接？", order=["p1", "p2"], budget_tokens=1000)
    with pytest.raises(GroupChatInvalid):
        store.start_segment(chat.id, topic="again", order=["p1"])
    store.record_delivery(chat.id, "p1", 30, segment_id=seg.id)
    assert store.active_segment(chat.id).used_tokens == 30
    store.update_segment(seg.id, state="ended", conclusion="p2 接", ended_at=5)
    assert store.active_segment(chat.id) is None
    nxt = store.start_segment(chat.id, topic="next", order=["p2"])
    assert [s.id for s in store.segments(chat.id)] == [seg.id, nxt.id]


def test_a_rebuilt_pane_keeps_its_seat(store):
    chat = store.create(name="A", members=["p1", "p2"], commander_kind="pane", commander_ref="p1")
    store.rename_member("p1", "p1b")
    assert [m.pane_id for m in store.members(chat.id)] == ["p1b", "p2"]
    assert store.get(chat.id).commander_ref == "p1b"


def test_a_rebuilt_pane_keeps_its_place_in_every_segment(store):
    chat = store.create(name="A", members=["p1", "p2"], commander_kind="pane", commander_ref="p1")
    seg = store.start_segment(chat.id, topic="t", order=["p2", "p1"])
    store.rename_member("p2", "p2b")
    assert store.segment(seg.id).order == ["p2b", "p1"]


def test_everything_survives_a_reopen(tmp_path):
    path = tmp_path / "navide.db"
    first = GroupChatStore(Database(path))
    chat = first.create(name="A", members=["p1"])
    first.append(chat.id, kind="message", sender="user", sender_name="", text="hello")
    first.set_summary(chat.id, "so far", 1)
    again = GroupChatStore(Database(path))
    assert again.get(chat.id).summary == "so far"
    assert [m.text for m in again.messages(chat.id)] == ["hello"]


def test_estimate_tokens_counts_wide_characters_one_each():
    assert estimate_tokens("") == 0
    assert estimate_tokens("你好") == 2
    assert estimate_tokens("abcdefgh") == 2


def test_budget_takes_auto_unlimited_or_a_number_and_rounds_take_no_limit(store):
    assert store.create(name="A", members=["p1"], budget_per_hour="unlimited").budget_per_hour == BUDGET_UNLIMITED
    assert store.create(name="A", members=["p1"], budget_per_hour="auto").budget_per_hour == BUDGET_AUTO
    assert store.create(name="A", members=["p1"], budget_per_hour=5_000_000).budget_per_hour == 5_000_000
    with pytest.raises(GroupChatInvalid):
        store.create(name="A", members=["p1"], budget_per_hour=-5)
    # Twenty was the ceiling: no limit (0) and any number above it are taken.
    assert store.create(name="A", members=["p1"], max_rounds=0).max_rounds == 0
    assert store.create(name="A", members=["p1"], max_rounds=50).max_rounds == 50
    with pytest.raises(GroupChatInvalid):
        store.create(name="A", members=["p1"], max_rounds=-1)


def test_the_auto_budget_grows_with_the_members():
    assert effective_budget(BUDGET_AUTO, 1) == 50_000
    assert effective_budget(BUDGET_AUTO, 3) == 75_000
    assert effective_budget(BUDGET_AUTO, 8) == 200_000
    assert effective_budget(BUDGET_UNLIMITED, 8) == 0
    assert effective_budget(30_000, 8) == 30_000


def test_a_chat_from_before_briefs_upgrades_unchanged(tmp_path):
    from agent_team_backend.group_chat_store import _create_schema, _store_limits_readably

    path = tmp_path / "navide.db"
    db = Database(path)
    db.migrate("group_chats", 1, _create_schema)
    db.migrate("group_chats", 2, _store_limits_readably)
    with db.transaction() as cur:
        cur.execute("INSERT INTO group_chats (id, name, workspace, commander_kind, commander_ref, budget_per_hour,"
                    " max_rounds, offline_policy, summary_writer, summary, summary_seq, created_at, updated_at)"
                    " VALUES ('g', 'old', '/ws', 'pane', 'p1', 50000, 3, 'ask', 'p2', 'so far', 1, 10, 20)")
        for pos, pane in enumerate(("p1", "p2")):
            cur.execute("INSERT INTO group_chat_members (chat_id, pane_id, position, mode, pass_streak, seen_seq,"
                        " joined_at) VALUES ('g', ?, ?, 'all', 1, 2, 10)", (pane, pos))
        cur.execute("INSERT INTO group_chat_messages (chat_id, seq, kind, sender, sender_name, text, tokens,"
                    " segment_id, created_at) VALUES ('g', 1, 'message', 'p1', 'alpha', 'hello', 2, 's', 11)")
        cur.execute("INSERT INTO group_chat_segments (id, chat_id, topic, speaking_order, word_limit, max_rounds,"
                    " budget_tokens, used_tokens, round, turn, state, reason, conclusion, started_at, ended_at)"
                    " VALUES ('s', 'g', 't', '[\"p2\", \"p1\"]', 150, 3, 1000, 30, 2, 1, 'active', 'r', '', 12, 0)")
    db.close()
    store = GroupChatStore(Database(path))
    chat = store.get("g")
    assert (chat.name, chat.workspace, chat.commander_kind, chat.commander_ref, chat.budget_per_hour,
            chat.max_rounds, chat.offline_policy, chat.summary_writer, chat.summary, chat.summary_seq,
            chat.created_at, chat.updated_at, chat.owner_plugin) == (
        "old", "/ws", "pane", "p1", 50_000, 3, "ask", "p2", "so far", 1, 10, 20, "")
    assert [(m.pane_id, m.position, m.pass_streak, m.seen_seq) for m in store.members("g")] == [
        ("p1", 0, 1, 2), ("p2", 1, 1, 2)]
    (msg,) = store.messages("g")
    assert (msg.seq, msg.kind, msg.sender, msg.sender_name, msg.text, msg.segment_id, msg.to_pane) == (
        1, "message", "p1", "alpha", "hello", "s", "")
    seg = store.segment("s")
    assert (seg.order, seg.round, seg.turn, seg.state, seg.used_tokens, seg.budget_tokens) == (
        ["p2", "p1"], 2, 1, "active", 30, 1000)
    assert store.brief("g", "p1") == "" and store.briefed("g") == set()


def test_briefs_are_kept_apart_and_masked(store):
    chat = store.create(name="A", members=["p1", "p2"], owner_plugin="acme.x", commander_kind="plugin",
                        commander_ref="acme.x")
    assert store.get(chat.id).owner_plugin == "acme.x"
    secret = "sk-" + "ant-" + "api03-" + "x" * 40
    store.set_brief(chat.id, "p1", f"role with {secret}")
    assert secret not in store.brief(chat.id, "p1") and store.briefed(chat.id) == {"p1"}
    assert store.messages(chat.id) == []
    with pytest.raises(GroupChatInvalid):
        store.set_brief(chat.id, "p1", "x" * 20_001)
    store.set_brief(chat.id, "p1", "   ")
    assert store.briefed(chat.id) == set()
    store.set_brief(chat.id, "p2", "b")
    store.delete(chat.id)
    with store.db.transaction() as cur:
        assert cur.execute("SELECT COUNT(*) FROM group_chat_briefs").fetchone()[0] == 0
