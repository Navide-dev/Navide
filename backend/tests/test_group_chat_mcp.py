"""The group_* MCP tools act as the calling pane, in chats it belongs to only,
and deliver through the same path cli_send uses (agent_msg.deliver)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app, group_chat_ws
from agent_team_backend.db import Database
from agent_team_backend.group_chat_engine import GroupChatEngine, Seams
from agent_team_backend.group_chat_store import GroupChatInvalid, GroupChatStore
from agent_team_backend.mcp_server import group_chat_tools
from agent_team_backend.mcp_server import wiring as plan_mcp_wiring

pytestmark = pytest.mark.asyncio


@pytest.fixture
def captured(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []

    async def fake_broadcast(event: dict[str, Any], **_kwargs: Any) -> None:
        events.append(event)

    monkeypatch.setattr(app, "broadcast", fake_broadcast)
    monkeypatch.setattr(app, "broadcast_main_windows", fake_broadcast)
    return events


@pytest.fixture(autouse=True)
def eng(tmp_path: Path, captured: list[dict[str, Any]]) -> Any:
    agent_messaging._reset_for_test()
    for pane_id, name in (("p1", "alpha"), ("p2", "beta"), ("out", "outsider")):
        agent_messaging.register(pane_id, name, "/ws/alpha", agent_key="claude")

    async def delivered(_key: str, _timeout: float) -> str:
        return "queued"

    engine = GroupChatEngine(GroupChatStore(Database(tmp_path / "navide.db")), Seams(
        deliver=group_chat_ws._deliver, delivered=delivered, pane=group_chat_ws._pane_info,
        alias=group_chat_ws._alias, commander_pane=lambda _c: "", emit=group_chat_ws._emit,
    ))
    group_chat_ws.configure(engine)
    yield engine
    group_chat_ws.configure(None)
    agent_messaging._reset_for_test()


def _ctx(pane_id: str) -> Any:
    params = {"pane": pane_id, "t": plan_mcp_wiring.caller_token(pane_id)}
    return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(query_params=params)))


async def test_say_delivers_to_the_other_members_like_cli_send(eng: Any, captured: list[dict[str, Any]]) -> None:
    cid = eng.store.create(name="team", members=["p1", "p2"]).id
    got = await group_chat_tools.group_say(cid, "我來接 U2", _ctx("p1"))
    assert got["ok"] is True and got["kind"] == "message"
    deliveries = [e for e in captured if e.get("type") == "agent_msg.deliver"]
    assert [d["payload"]["target_pane_id"] for d in deliveries] == ["p2"]
    assert "我來接 U2" in deliveries[0]["payload"]["content"]
    assert any(e.get("type") == "group_chat.message" for e in captured)


async def test_a_non_member_can_neither_read_nor_speak(eng: Any) -> None:
    cid = eng.store.create(name="team", members=["p1", "p2"]).id
    assert (await group_chat_tools.group_say(cid, "hi", _ctx("out")))["error_code"] == "not-a-member"
    assert (await group_chat_tools.group_read(cid, _ctx("out")))["error_code"] == "not-a-member"
    assert (await group_chat_tools.group_list(_ctx("out")))["chats"] == []
    listed = await group_chat_tools.group_list(_ctx("p1"))
    assert [c["id"] for c in listed["chats"]] == [cid]


async def test_pass_and_read(eng: Any) -> None:
    cid = eng.store.create(name="team", members=["p1", "p2"]).id
    await group_chat_tools.group_say(cid, "plan?", _ctx("p1"))
    assert (await group_chat_tools.group_pass(cid, _ctx("p2")))["ok"] is True
    read = await group_chat_tools.group_read(cid, _ctx("p2"))
    assert [(m["sender_name"], m["kind"]) for m in read["messages"]] == [("alpha", "message"), ("beta", "pass")]


async def test_only_the_writer_updates_the_summary(eng: Any) -> None:
    cid = eng.store.create(name="team", members=["p1", "p2"]).id
    refused = await group_chat_tools.group_summary(cid, "mine", _ctx("p2"))
    assert refused["ok"] is False
    assert (await group_chat_tools.group_summary(cid, "摘要", _ctx("p1")))["ok"] is True
    assert eng.store.get(cid).summary == "摘要"


async def test_a_rebuilt_pane_keeps_speaking(eng: Any) -> None:
    cid = eng.store.create(name="team", members=["p1", "p2"]).id
    agent_messaging.register("p1b", "alpha", "/ws/alpha", agent_key="claude")
    agent_messaging.add_aliases("p1b", ["p1"], "/ws/alpha")
    got = await group_chat_tools.group_say(cid, "still here", _ctx("p1b"))
    assert got["ok"] is True
    assert [m.pane_id for m in eng.store.members(cid)] == ["p1b", "p2"]


async def test_only_the_commander_moderates(eng: Any, captured: list[dict[str, Any]]) -> None:
    cid = eng.store.create(name="team", members=["p1", "p2"], commander_kind="pane", commander_ref="p1").id
    refused = await group_chat_tools.group_moderate_start(cid, "誰接", ["alpha"], "r", _ctx("p2"))
    assert refused["ok"] is False and refused["error_code"] == "group-chat-refused"
    started = await group_chat_tools.group_moderate_start(cid, "誰接", ["beta"], "有人問", _ctx("p1"))
    assert started["ok"] is True
    deliveries = [e["payload"] for e in captured if e.get("type") == "agent_msg.deliver"]
    assert deliveries[-1]["target_pane_id"] == "p2" and "主題：誰接" in deliveries[-1]["content"]
    assert (await group_chat_tools.group_moderate_converge(cid, "夠了", _ctx("p1")))["state"] == "closing"
    ended = await group_chat_tools.group_moderate_end(cid, "beta 接", "完成", _ctx("p1"))
    assert ended["ok"] is True and eng.store.segments(cid)[0].state == "ended"
    assert (await group_chat_tools.group_intervene(cid, "請精簡", "重複", _ctx("p1")))["ok"] is True
    assert (await group_chat_tools.group_intervene(cid, "請精簡", "重複", _ctx("p2")))["ok"] is False


async def test_a_conclusion_is_saved_as_a_finished_plan(eng: Any, tmp_path: Path,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_team_backend.plugins.builtin.navide_plans import plan_tools

    async def no_host(*_args: Any, **_kwargs: Any) -> Any:
        return plan_tools._NO_HOST_ROUTE

    monkeypatch.setattr(plan_tools, "_host_agent_plan_call", no_host)
    ws = tmp_path / "ws"
    ws.mkdir()
    cid = eng.store.create(name="team", members=["p1", "p2"], commander_kind="pane", commander_ref="p1",
                           workspace=str(ws)).id
    seg = await eng.start_segment(cid, "p1", topic="誰接 U2", order=["beta"], reason="r")
    with pytest.raises(GroupChatInvalid):
        await group_chat_ws.save_conclusion_plan(cid, seg.id)
    await eng.end_segment(cid, "p1", "beta 接 U2", "完成")
    saved = await group_chat_ws.save_conclusion_plan(cid, seg.id)
    plan = ws / saved["rel_path"]
    assert plan.is_file()
    text = plan.read_text(encoding="utf-8")
    assert "beta 接 U2" in text and '"stage": "done"' in text


async def test_a_refused_plan_save_carries_the_plans_error_code(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_team_backend.fs_service import FsError

    async def allowed(*_args: Any) -> bool:
        return False

    async def no_host(*_args: Any) -> Any:
        raise FsError("Navide Host is not connected", code="host_unavailable")

    monkeypatch.setattr(group_chat_ws, "_refuse_unless_main", allowed)
    monkeypatch.setattr(group_chat_ws, "save_conclusion_plan", no_host)
    sent: list[dict[str, Any]] = []

    async def send_json(msg: dict[str, Any]) -> None:
        sent.append(msg)

    await group_chat_ws.group_chat_save_conclusion(SimpleNamespace(send_json=send_json), "m1",
                                                   "group_chat.save_conclusion", {"id": "g", "segment_id": "s"})
    assert sent[0]["error"]["code"] == "PLAN_FAILED"
    assert sent[0]["error"]["details"] == {"reason": "host_unavailable"}


# ── a reclaimed member (0.2.57) ───────────────────────────────────────────


def test_pane_info_tells_a_placeholder_from_an_offline_pane() -> None:
    agent_messaging.register("pc", "sleeper", "/ws/alpha", agent_key="claude", realized=False)
    info = group_chat_ws._pane_info("pc")
    assert info is not None and info["online"] is False and info["placeholder"] is True
    assert group_chat_ws._pane_info("p1")["placeholder"] is False  # type: ignore[index]


async def test_the_open_seam_is_a_throttled_message_open(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_team_backend.mcp_server import server as mcp

    agent_messaging.register("pc", "sleeper", "/ws/alpha", agent_key="claude", realized=False)
    calls: list[tuple[str, dict[str, Any]]] = []

    async def fake_open(entry: Any, **kwargs: Any) -> dict[str, Any]:
        calls.append((entry.pane_id, kwargs))
        return {"ok": True, "realized": True, "reason": "opened", "pane": entry}

    monkeypatch.setattr(mcp, "_open_placeholder", fake_open)
    assert await group_chat_ws._open("pc") is True
    assert calls == [("pc", {"throttle": True})]
    # The user named it: opened also while another pane runs its conversation.
    assert await group_chat_ws._open("pc", True) is True
    assert calls[1] == ("pc", {"throttle": True, "even_if_running": True})


# ── 0.2.59: private briefs and addressed notes ────────────────────────────


async def test_only_the_commander_sets_a_brief_and_no_one_reads_it(eng: Any, captured: list[dict[str, Any]]) -> None:
    cid = eng.store.create(name="team", members=["p1", "p2"], commander_kind="pane", commander_ref="p1").id
    refused = await group_chat_tools.group_brief(cid, "beta", "role", _ctx("p2"))
    assert refused["ok"] is False and refused["error_code"] == "group-chat-refused"
    assert (await group_chat_tools.group_brief(cid, "nobody", "role", _ctx("p1")))["ok"] is False
    got = await group_chat_tools.group_brief(cid, "beta", "你是 PRIVATE-PERSONA", _ctx("p1"))
    assert got == {"ok": True, "member": "p2"}
    await group_chat_tools.group_say(cid, "開始", _ctx("p1"))
    deliveries = [e["payload"] for e in captured if e.get("type") == "agent_msg.deliver"]
    assert "PRIVATE-PERSONA" in deliveries[-1]["content"] and deliveries[-1]["target_pane_id"] == "p2"
    for pane in ("p1", "p2"):
        read = await group_chat_tools.group_read(cid, _ctx(pane))
        assert "PRIVATE-PERSONA" not in repr(read)
    assert "PRIVATE-PERSONA" not in repr([e for e in captured if e.get("type") != "agent_msg.deliver"])
    assert "PRIVATE-PERSONA" not in repr(await group_chat_tools.group_list(_ctx("p2")))


async def test_get_answers_without_the_brief_and_get_brief_gives_it_to_the_window(
        eng: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    async def allowed(*_args: Any) -> bool:
        return False

    monkeypatch.setattr(group_chat_ws, "_refuse_unless_main", allowed)
    cid = eng.store.create(name="team", members=["p1", "p2"], commander_kind="pane", commander_ref="p1").id
    await eng.set_brief(cid, "p1", "p2", "WINDOW-ONLY")
    sent: list[dict[str, Any]] = []

    async def send_json(msg: dict[str, Any]) -> None:
        sent.append(msg)

    session = SimpleNamespace(send_json=send_json)
    await group_chat_ws.group_chat_get(session, "m1", "group_chat.get", {"id": cid})
    assert "WINDOW-ONLY" not in repr(sent[-1])
    assert [m["has_brief"] for m in sent[-1]["payload"]["chat"]["members"]] == [False, True]
    await group_chat_ws.group_chat_get_brief(session, "m2", "group_chat.get_brief", {"id": cid, "pane_id": "p2"})
    assert sent[-1]["payload"] == {"text": "WINDOW-ONLY"}


async def test_intervene_can_address_one_member(eng: Any, captured: list[dict[str, Any]]) -> None:
    cid = eng.store.create(name="team", members=["p1", "p2", "out"], commander_kind="pane",
                           commander_ref="p1").id
    got = await group_chat_tools.group_intervene(cid, "請先暫停", "重複", _ctx("p1"), to="beta")
    assert got["ok"] is True and got["delivered_to"] == ["p2"]
    deliveries = [e["payload"] for e in captured if e.get("type") == "agent_msg.deliver"]
    assert [d["target_pane_id"] for d in deliveries] == ["p2"]
    bad = await group_chat_tools.group_intervene(cid, "x", "y", _ctx("p1"), to="nobody")
    assert bad["ok"] is False


async def test_moderate_start_takes_the_user_in_the_order(eng: Any, captured: list[dict[str, Any]]) -> None:
    cid = eng.store.create(name="team", members=["p1", "p2"], commander_kind="pane", commander_ref="p1").id
    started = await group_chat_tools.group_moderate_start(cid, "誰接", ["user", "beta"], "r", _ctx("p1"))
    assert started["ok"] is True
    assert eng.store.segment(started["segment_id"]).order == ["user", "p2"]
    assert not [e for e in captured if e.get("type") == "agent_msg.deliver"]


async def test_a_plugins_chat_marks_the_pane_as_holding_plugin_content(eng: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_team_backend.guard import taint

    marked: list[tuple[str, str, str]] = []
    monkeypatch.setattr(taint, "safe_mark_tainted", lambda pane, source, detail="", key="": marked.append(
        (pane, source, detail)))
    assert (await group_chat_ws._deliver("p2", "hello", "群組頻道 drill", plugin="acme.rehearsal"))["ok"]
    assert (await group_chat_ws._deliver("p1", "hello", "群組頻道 team"))["ok"]
    assert marked[0][:2] == ("p2", "plugin") and "acme.rehearsal" in marked[0][2]
    assert marked[1][:2] == ("p1", "agent") and "plugin" not in marked[1][2]
