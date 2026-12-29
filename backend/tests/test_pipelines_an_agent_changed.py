"""A pipeline an agent was the last to change: a schedule or a webhook of the
user's starts it as an agent would, until the user changes it, saves the
schedule or turns the webhook on again. No pane of such a run opens on an API
key agents may not use."""

from __future__ import annotations

import ast
import copy
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import app, guard_off, webhook_service, webhook_ws
from agent_team_backend import scheduler as sched_mod
from agent_team_backend import stages_store as st
from agent_team_backend.mcp_server import server as mcp
from agent_team_backend.scheduler import LiveBridge
from tests.test_agent_opens_on_paid_account import world  # noqa: F401 — pytest fixture
from tests.test_automatic_switch_and_api_keys import accounts  # noqa: F401 — pytest fixture
from tests.test_webhook_service import SHA, env, settle  # noqa: F401 — pytest fixture

STAGE = {"id": "s9", "title": "s9", "slots": [{"agentKey": "codex", "label": "a"}]}


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    clock = SimpleNamespace(now=1_000.0)
    monkeypatch.setattr(st.time, "time", lambda: clock.now)
    return clock


def _agent_adds(store: st.StagesStore, pipeline_id: str, **change: Any) -> None:
    with st.agent_editing():
        store.upsert({**copy.deepcopy(STAGE), **change}, pipeline_id)


def test_it_is_an_agents_until_the_user_changes_what_it_does(world, clock) -> None:  # noqa: F811
    store, last = world.store, world.ids["last"]
    assert store.agent_edited_at(last) == 0
    _agent_adds(store, last)
    assert store.agent_edited_at(last) == 1_000_000

    clock.now += 5
    store.rename_pipeline(last, "other name")
    store.upsert(copy.deepcopy(STAGE), last)  # saved as it was
    store.upsert({**copy.deepcopy(STAGE), "id": "x"}, world.ids["other"])
    assert store.agent_edited_at(last) == 1_000_000
    with st.agent_editing():
        store.set_active_pipeline(last)
    assert store.agent_edited_at("") == 1_000_000
    # A schedule may go by the name.
    with st.agent_editing():
        store.rename_pipeline(last, "last")
    assert store.agent_edited_at(last) == 1_005_000

    store.upsert({**copy.deepcopy(STAGE), "title": "mine"}, last)
    assert store.agent_edited_at(last) == 0


def test_a_role_that_is_renamed_or_removed_is_no_change_of_the_users(world, clock) -> None:  # noqa: F811
    store, last = world.store, world.ids["last"]
    _agent_adds(store, last, slots=[{"agentKey": "codex", "label": "a", "role_key": "old"}])
    assert store.repoint_role_references("old", "new") == [last]
    assert store.clear_missing_role_references(set()) and store.agent_edited_at(last) == 1_000_000


def test_a_box_that_is_only_moved_is_no_change(world, clock) -> None:  # noqa: F811
    store, parent = world.store, world.ids["parent"]
    graph = copy.deepcopy(store.get_graph(parent)["graph"])
    with st.agent_editing():
        graph["nodes"][0]["position"] = {"x": 1, "y": 2}
        store.set_graph(parent, graph)
        assert store.agent_edited_at(parent) == 0
        graph["nodes"][-1]["subpipeline"]["task"] = "another"
        store.set_graph(parent, graph)
    graph["nodes"][0]["position"] = {"x": 3, "y": 4}
    store.set_graph(parent, graph)
    assert store.agent_edited_at(parent) == 1_000_000


def test_a_pipeline_it_runs_counts_and_so_does_a_new_one(world, clock) -> None:  # noqa: F811
    _agent_adds(world.store, world.ids["last"])
    assert world.store.agent_edited_at(world.ids["parent"]) == 1_000_000
    assert world.store.agent_edited_at(world.ids["other"]) == 0
    with st.agent_editing():
        made = world.store.create_pipeline("made")["id"]
    assert world.store.agent_edited_at(made) == 1_000_000
    world.store.delete_pipeline(made)
    assert made not in world.store._db.kv_get(st._AGENT_EDITS_KEY)


def test_an_older_version_reads_the_same_document_and_its_edits_count(world, clock) -> None:  # noqa: F811
    store, last = world.store, world.ids["last"]
    _agent_adds(store, last)
    doc = store._db.kv_get("pipelines")
    assert {key for p in doc["pipelines"] for key in p} <= {"id", "name", "builtin", "stages", "graph"}
    # 0.2.59 writes the document alone.
    next(p for p in doc["pipelines"] if p["id"] == last)["stages"][-1]["title"] = "changed there"
    store._db.kv_set("pipelines", doc, now=1)
    assert store.agent_edited_at(last) == 0
    store.rename_pipeline(last, "x")
    assert store.agent_edited_at(last) == 0


@pytest.mark.parametrize("broken", [[], "x", 7, {"last": None}, {"last": []}, {"last": {}}, {"last": {"of": 1, "at": 1}},
                                    {"last": {"of": "x"}}, {"last": {"of": "x", "at": "1"}}, {"last": {"of": "x", "at": None}}])
def test_a_note_that_cannot_be_read_counts_as_an_agents_edit(world, clock, broken: Any) -> None:  # noqa: F811
    store, last, other = world.store, world.ids["last"], world.ids["other"]
    if isinstance(broken, dict):
        broken = {last: broken["last"]}
    store._db.kv_set(st._AGENT_EDITS_KEY, broken, now=1)
    assert store.agent_edited_at(last) == 1_000_000
    assert store.agent_edited_at(other) == (0 if isinstance(broken, dict) else 1_000_000)
    clock.now += 5
    assert store.agent_edited_at(last) == 1_000_000, "a schedule saved since is later"

    store._db.kv_set(st._AGENT_EDITS_KEY, broken, now=1)
    store.upsert({**copy.deepcopy(STAGE), "id": "x"}, other)
    assert store.agent_edited_at(last) == 1_005_000 and store.agent_edited_at(other) == 0
    store.upsert({**copy.deepcopy(STAGE), "title": "mine"}, last)
    assert store.agent_edited_at(last) == 0


def test_no_notes_at_all_is_no_edit(world, clock) -> None:  # noqa: F811
    _agent_adds(world.store, world.ids["last"])
    with world.store._db.transaction() as cur:
        cur.execute("DELETE FROM kv WHERE key = ?", (st._AGENT_EDITS_KEY,))
    assert world.store.agent_edited_at(world.ids["last"]) == 0
    world.store.rename_pipeline(world.ids["last"], "x")


def test_every_tool_that_changes_a_pipeline_notes_it() -> None:
    """The writers of the store, called in the tools' module only through _agent_edit."""
    tree = ast.parse(Path(mcp.__file__).read_text(encoding="utf-8"))
    writers = {"create_pipeline", "rename_pipeline", "delete_pipeline", "set_active_pipeline", "reset_builtin", "upsert",
               "delete", "reorder", "reset", "apply_graph_ops", "set_graph", "replace_document", "create_imported_pipeline"}

    def of_store(node: ast.AST) -> str:
        on = isinstance(node, ast.Attribute) and isinstance(node.value, ast.Attribute) and node.value.attr == "stages_store"
        return node.attr if on and node.attr in writers else ""

    noted = {of_store(arg) for call in ast.walk(tree) if isinstance(call, ast.Call)
             and getattr(call.func, "id", "") == "_agent_edit" for arg in call.args} - {""}
    used = [of_store(node) for node in ast.walk(tree) if of_store(node)]
    assert sorted(used) == sorted(noted) and len(noted) == 11
    imports = [call for call in ast.walk(tree) if isinstance(call, ast.Call)
               and any(getattr(arg, "id", "") == "import_into_store" for arg in call.args)]
    assert [call.func.id for call in imports] == ["_agent_edit"]  # type: ignore[attr-defined]


async def test_a_schedule_runs_it_as_an_agents_until_the_user_saves_the_schedule(
    world, clock, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    async def held(*_: Any) -> bool:
        return True

    monkeypatch.setattr(mcp, "_probe_window", held)
    action = {"workspace": "/ws", "pipeline_id": world.ids["last"], "task": "t"}
    _agent_adds(world.store, world.ids["last"])

    refused = await LiveBridge().deliver_pipeline({**action, sched_mod.SAVED_AT_KEY: 999_999})
    assert (refused["reason"], refused["about"]["pipeline"]) == ("agents-not-allowed", "last") and world.asked == []
    assert (await LiveBridge().deliver_pipeline({**action, sched_mod.SAVED_AT_KEY: 1_000_001}))["status"] == "ok"
    assert (await LiveBridge().deliver_pipeline(action))["status"] == "ok"  # by hand
    assert [args.get("byAgent") for _, args in world.asked] == [None, None]


async def test_a_webhook_starts_it_as_an_agent_would_until_it_is_turned_on_again(
    env, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    edited, told, by_agent = [0], [], []
    trigger = env.trigger
    refusal = {"ok": False, "error_code": "agents-not-allowed", "account": "key"}
    monkeypatch.setattr(env.service, "_agent_edited_at", lambda _pid: edited[0])
    monkeypatch.setattr(app, "stages_store", SimpleNamespace(list_pipelines=lambda: [{"id": trigger["pipeline_id"], "name": "P"}]))

    async def broadcast(event: dict[str, Any]) -> None:
        told.append((event["type"], event["payload"]))

    async def start(*_: Any, **kw: Any) -> dict[str, Any]:
        by_agent.append(kw)
        return refusal if kw else {"ok": True}

    monkeypatch.setattr(app, "broadcast", broadcast)
    monkeypatch.setattr(env.window, "start", start)

    async def request() -> dict[str, Any]:
        by_agent.clear()
        assert (await env.service.accept(trigger, "hello", SHA))[0] == 202
        await settle(env)
        return by_agent[0]

    assert await request() == {}
    edited[0] = trigger["created_at"] * 1000 + 1
    assert await request() == {"by_agent": True}
    assert await request() == {"by_agent": True}
    about = {"pipeline": "P", "account": "key"}
    assert told == [("pipeline.not_started", {"name": "CI", "workspace": trigger["workspace"], "about": about})]

    async def nothing() -> None:
        return None

    monkeypatch.setattr(webhook_ws, "reconcile", nothing)
    monkeypatch.setattr("agent_team_backend.webhook_service.time.time", lambda: trigger["created_at"] + 5.0)
    monkeypatch.setattr(webhook_service, "_service", env.service)
    assert await webhook_ws.set_trigger_enabled(trigger["id"], False) is None
    assert await request() == {"by_agent": True} and len(told) == 1
    assert await webhook_ws.set_trigger_enabled(trigger["id"], True) is None
    assert await request() == {}
    edited[0] += 60_000
    assert await request() == {"by_agent": True} and len(told) == 2


async def test_a_pipeline_changed_while_the_user_is_asked_is_not_what_they_agreed_to(
    env, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    async def nothing() -> None:
        return None

    monkeypatch.setattr(webhook_ws, "reconcile", nothing)
    monkeypatch.setattr(webhook_service, "_service", env.service)
    asked = env.trigger["created_at"] * 1000 - 5_000
    monkeypatch.setattr(env.service, "_agent_edited_at", lambda _pid: asked + 1)
    assert await webhook_ws.set_trigger_enabled(env.trigger["id"], True, asked_at_ms=asked) is None
    assert env.service.changed_by_agent(env.trigger)


def test_an_agent_asks_before_it_makes_a_webhook_or_turns_one_on() -> None:
    """With Guard off too: so whoever turned one on, the user agreed to it."""
    assert all(guard_off.asks(kind, []) for kind in ("webhook.create", "webhook.create_unguarded", "webhook.enable"))


@pytest.mark.parametrize("broken", [[], "x", {"t": "soon"}, {"t": None}, {"t": {}}])
def test_a_webhook_note_that_cannot_be_read_counts_from_when_it_was_made(env, broken: Any) -> None:  # noqa: F811
    trigger, made = env.trigger, env.trigger["created_at"] * 1000
    if isinstance(broken, dict):
        broken = {trigger["id"]: broken["t"]}
    env.service._agent_edited_at = lambda _pid: made + 1
    env.service.db.kv_set(webhook_service._TURNED_ON_KEY, broken, now=1)
    assert env.service.changed_by_agent(trigger) is True
    env.service.turned_on(trigger["id"], made + 1)
    assert env.service.changed_by_agent(trigger) is False


async def test_a_run_not_begun_is_recorded_though_telling_of_it_failed(
    env, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    async def start(*_: Any, **__: Any) -> dict[str, Any]:
        return {"ok": False, "error_code": "agents-not-allowed", "account": "key"}

    tried = []

    async def tell(*args: Any) -> None:
        tried.append(args)
        raise RuntimeError("no window")

    monkeypatch.setattr(env.window, "start", start)
    monkeypatch.setattr(app, "stages_store", SimpleNamespace(list_pipelines=lambda: []))
    monkeypatch.setattr(sched_mod, "tell_not_started", tell)
    for _ in range(2):
        assert (await env.service.accept(env.trigger, "hello", SHA))[0] == 202
        await settle(env)
    assert [row["outcome"] for row in env.store.events(env.trigger["id"])[:2]] == ["start-failed"] * 2
    assert len(tried) == 2, "not told yet, so tried again"


async def test_a_webhook_used_by_an_older_version_and_back(env, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """0.2.59 knows nothing of the note: its table is as it was, and what it does there stays readable."""
    async def nothing() -> None:
        return None

    monkeypatch.setattr(webhook_ws, "reconcile", nothing)
    monkeypatch.setattr(webhook_service, "_service", env.service)
    tid, db = env.trigger["id"], env.service.db
    assert await webhook_ws.set_trigger_enabled(tid, True) is None
    noted = db.kv_get(webhook_service._TURNED_ON_KEY)[tid]
    with db.transaction() as cur:
        columns = {row[1] for row in cur.execute("PRAGMA table_info(webhook_triggers)")}
        assert not {"turned_on", "turned_on_at"} & columns
        # 0.2.59 turns it off and on again, noting nothing, and makes one of its own.
        cur.execute("UPDATE webhook_triggers SET enabled = 0 WHERE id = ?", (tid,))
        cur.execute("UPDATE webhook_triggers SET enabled = 1 WHERE id = ?", (tid,))
    theirs, _ = env.store.create(name="theirs", workspace=env.trigger["workspace"], pipeline_id=env.trigger["pipeline_id"])
    env.service._agent_edited_at = lambda _pid: noted + 1
    assert env.service.changed_by_agent(env.trigger) and env.service.changed_by_agent({**theirs, "created_at": noted // 1000})
    env.service.turned_on(tid, noted + 1)
    assert not env.service.changed_by_agent(env.trigger)
    assert (await env.service.accept(env.trigger, "hello", SHA))[0] == 202
    await settle(env)
