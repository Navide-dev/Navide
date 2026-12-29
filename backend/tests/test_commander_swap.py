"""Swapping a commander's CLI / account: the move lands whole or not at all,
and bindings follow the commander onto the new body."""

from __future__ import annotations

import copy
import stat
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import commander_service as cs
from agent_team_backend import commander_swap, commander_ws
from agent_team_backend import osplat
from agent_team_backend.commander_store import CommanderInvalid

from .commander_fakes import World, pane, service

LABELS = {"claude": "Claude Code", "codex": "Codex"}


class Bindings:
    """Bindings / schedules aimed at panes, as the real Migrators move them."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.rows = {
            "b1": {"target_pane": "p1", "commander_id": ""},
            "b2": {"target_pane": "other", "commander_id": ""},
        }
        self.fail_upgrade = False

    def upgrade(self, commander_id: str, pane_id: str):
        if self.fail_upgrade:
            raise RuntimeError("boom")
        moved = []
        for ref, row in self.rows.items():
            if row["target_pane"] == pane_id:
                moved.append((ref, copy.deepcopy(row)))
                row["target_pane"], row["commander_id"] = "", commander_id
        return moved

    def restore(self, commander_id: str, ref_id: str, before, pane_id: str) -> None:
        self.rows[ref_id] = dict(before, target_pane=pane_id)

    def migrator(self) -> cs.Migrator:
        return cs.Migrator(self.kind, self.upgrade, self.restore)


@pytest.fixture
def bindings():
    channel, sched = Bindings("channel_binding"), Bindings("scheduler_job")
    cs.register_migrator(channel.migrator())
    cs.register_migrator(sched.migrator())
    yield channel, sched
    cs.unregister_migrator("channel_binding")
    cs.unregister_migrator("scheduler_job")


class Panes:
    """cli_open_agent and ui.pane.* stand-ins."""

    def __init__(self, world: World, *, open_ok: bool = True) -> None:
        self.world = world
        self.open_ok = open_ok
        self.opened: list[dict[str, Any]] = []
        self.actions: list[tuple[str, str]] = []

    async def open(self, agent_key: str, name: str, task: str, workspace: str, account_id: str,
                   model: str = "") -> dict[str, Any]:
        self.opened.append({"agent_key": agent_key, "name": name, "task": task, "workspace": workspace,
                            "account_id": account_id, "model": model})
        if not self.open_ok:
            return {"ok": False, "error": "vendor-mismatch"}
        self.world.add(pane("p2", name, agent_key=agent_key))
        return {"ok": True, "pane_id": "p2", "name": name}

    async def action(self, workspace: str, action: str, pane_id: str) -> dict[str, Any]:
        self.actions.append((action, pane_id))
        if action == "ui.pane.reclaim":
            return {"ok": True, "result": {"reclaimed": [pane_id]}}
        return {"ok": True}


async def run_swap(svc, panes: Panes, commander_id: str, **kw: Any) -> dict[str, Any]:
    return await commander_swap.swap(svc, commander_id, open_pane=panes.open, pane_action=panes.action,
                                     vendors=lambda: LABELS, **kw)


def commander_on_p1(tmp_path, *, upgrade: bool = False):
    world = World()
    svc = service(tmp_path, world)
    p1 = world.add(pane("p1", "Navide指揮"))
    fields = {"name": "Navide指揮", "duty": "Run the 0.2.51 release", "workspaces": ["/ws"],
              "agent_key": "claude", "model": "opus", "skills": ["minimax-vision"]}
    c = svc.upgrade_pane(p1, fields) if upgrade else svc.create(fields, pane=p1)
    svc.store.write_memory(c.id, "learned: run typecheck before push\n")
    return world, svc, c


async def test_swap_moves_the_commander_onto_a_new_body(tmp_path, bindings):
    channel, sched = bindings
    world, svc, c = commander_on_p1(tmp_path)
    panes = Panes(world)

    result = await run_swap(svc, panes, c.id, agent_key="codex")

    assert result == {"pane_id": "p2", "name": "Navide指揮", "old_body": "kept", "handoff_truncated": False}
    after = svc.store.get(c.id)
    assert (after.agent_key, after.account_id, after.model) == ("codex", "", "")
    assert svc.body(c.id).pane_id == "p2"
    # Identity, duty and memory went in with the kickoff; no model was pinned.
    sent = panes.opened[0]
    assert sent["agent_key"] == "codex" and sent["workspace"] == "/ws" and sent["model"] == ""
    assert "Run the 0.2.51 release" in sent["task"] and "run typecheck before push" in sent["task"]
    assert "minimax-vision" in sent["task"]
    # What still aimed at the old body now follows the commander.
    for b in (channel, sched):
        assert b.rows["b1"] == {"target_pane": "", "commander_id": c.id}
        assert b.rows["b2"]["target_pane"] == "other"
    # The old body is kept: nothing was closed or reclaimed.
    assert panes.actions == []
    assert [b.pane_id for b in svc.store.bodies(c.id)] == ["p1", "p2"]


async def test_bindings_follow_an_upgraded_commander_and_downgrade_onto_the_new_body(tmp_path, bindings):
    channel, sched = bindings
    world, svc, c = commander_on_p1(tmp_path, upgrade=True)
    assert channel.rows["b1"]["commander_id"] == c.id

    await run_swap(svc, Panes(world), c.id, agent_key="codex")

    assert channel.rows["b1"] == {"target_pane": "", "commander_id": c.id}
    assert svc.commander_of("p2") == c.id and svc.commander_of("p1") == ""
    svc.downgrade(c.id)
    for b in (channel, sched):
        assert b.rows["b1"] == {"target_pane": "p2", "commander_id": ""}


async def test_retire_old_puts_the_old_body_away(tmp_path, bindings):
    world, svc, c = commander_on_p1(tmp_path)
    panes = Panes(world)

    result = await run_swap(svc, panes, c.id, agent_key="codex", retire_old=True)

    assert result["old_body"] == "put_away"
    assert panes.actions == [("ui.pane.reclaim", "p1")]
    assert "put away" in panes.opened[0]["task"]


async def test_a_pane_that_does_not_open_changes_nothing(tmp_path, bindings):
    channel, _ = bindings
    world, svc, c = commander_on_p1(tmp_path)
    before = svc.store.get(c.id)
    panes = Panes(world, open_ok=False)

    with pytest.raises(CommanderInvalid, match="did not open"):
        await run_swap(svc, panes, c.id, agent_key="codex")

    assert svc.store.get(c.id) == before
    assert svc.body(c.id).pane_id == "p1"
    assert channel.rows["b1"] == {"target_pane": "p1", "commander_id": ""}
    assert panes.actions == []


async def test_a_failed_commit_is_undone_whole_and_closes_the_new_pane(tmp_path, bindings):
    channel, sched = bindings
    world, svc, c = commander_on_p1(tmp_path)
    before = svc.store.get(c.id)
    channel_rows = copy.deepcopy(channel.rows)
    # The first Migrator moves b1, the second fails: the first must go back.
    sched.fail_upgrade = True
    panes = Panes(world)

    with pytest.raises(CommanderInvalid, match="undone"):
        await run_swap(svc, panes, c.id, agent_key="codex", account_id="acct-1")

    assert svc.store.get(c.id) == before
    assert svc.body(c.id).pane_id == "p1"
    assert channel.rows == channel_rows
    assert svc.store.pending_migrations(c.id) == []
    assert panes.actions == [("ui.pane.close", "p2")]


async def test_a_failed_attach_is_undone_too(tmp_path, bindings, monkeypatch):
    channel, _ = bindings
    world, svc, c = commander_on_p1(tmp_path)
    before = svc.store.get(c.id)

    def refuse(*a, **kw):
        raise CommanderInvalid("that pane is already another commander's body")

    real = svc.store.attach_body
    monkeypatch.setattr(svc.store, "attach_body", lambda cid, **kw: refuse() if kw["pane_id"] == "p2"
                        else real(cid, **kw))
    panes = Panes(world)

    with pytest.raises(CommanderInvalid, match="undone"):
        await run_swap(svc, panes, c.id, agent_key="codex")

    assert svc.store.get(c.id) == before
    assert svc.body(c.id).pane_id == "p1"
    assert channel.rows["b1"] == {"target_pane": "p1", "commander_id": ""}
    assert panes.actions == [("ui.pane.close", "p2")]


async def test_an_account_swap_within_the_cli_opens_on_the_commanders_model(tmp_path, bindings):
    world, svc, c = commander_on_p1(tmp_path)
    panes = Panes(world)

    await run_swap(svc, panes, c.id, agent_key="claude", account_id="a1b2c3d4")

    assert panes.opened[0]["model"] == "opus"
    assert svc.store.get(c.id).model == "opus"


async def test_the_kickoff_carries_the_task_routing_table(tmp_path, bindings, monkeypatch):
    world, svc, c = commander_on_p1(tmp_path)
    panes = Panes(world)
    seen: list[str] = []

    def fake_text(workspace: str) -> str:
        seen.append(workspace)
        return "Task routing:\n- Images: mcode"

    monkeypatch.setattr(commander_swap.cli_routing, "guidance_text", fake_text)
    await run_swap(svc, panes, c.id, agent_key="codex")
    assert seen == ["/ws"]
    assert panes.opened[0]["task"].endswith("Task routing:\n- Images: mcode")


async def test_refusals(tmp_path, bindings):
    world, svc, c = commander_on_p1(tmp_path)
    panes = Panes(world)
    with pytest.raises(CommanderInvalid, match="already"):
        await run_swap(svc, panes, c.id, agent_key="claude")
    with pytest.raises(CommanderInvalid, match="unknown CLI"):
        await run_swap(svc, panes, c.id, agent_key="terminal")
    fake_key = "sk-ant-" + "api03-" + "A" * 40
    with pytest.raises(CommanderInvalid, match="account id"):
        await run_swap(svc, panes, c.id, agent_key="codex", account_id=fake_key)
    assert panes.opened == []


async def test_long_memory_goes_to_a_private_handoff_file(tmp_path, bindings):
    world, svc, c = commander_on_p1(tmp_path)
    svc.store.write_memory(c.id, "".join(f"note {i}\n" for i in range(1000)))
    panes = Panes(world)

    result = await run_swap(svc, panes, c.id, agent_key="codex")

    assert result["handoff_truncated"] is True
    path = svc.store.memory_path(c.id).parent / commander_swap.HANDOFF_FILE
    # NTFS ignores mode bits; privacy there is the user-profile ACL.
    if osplat.paths.enforces_posix_modes():
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert "note 0\n" in path.read_text(encoding="utf-8") and str(path) in panes.opened[0]["task"]
    assert len(panes.opened[0]["task"]) < 5000


def test_preview_lists_what_carries_and_what_stays(tmp_path, bindings):
    world, svc, c = commander_on_p1(tmp_path)
    svc.note_open("p1", "child", "build it")
    # missing pinned: the default reads this machine's PATH, which reorders the list.
    answer = commander_swap.preview(svc, c.id, vendors=lambda: {"aider": "Aider", **LABELS},
                                    accounts=lambda: [{"id": "a1", "agent_key": "claude", "name": "Work"}],
                                    missing=set)
    assert answer["carry"] == {"name": "Navide指揮", "duty": True, "memory_lines": 1, "skills": ["minimax-vision"],
                               "mcp": [], "bindings": 0, "dispatches": 1}
    assert answer["left_behind"] == [{"kind": "session", "agent_key": "claude", "pane_id": "p1",
                                      "has_session": False}]
    assert answer["current"] == {"agent_key": "claude", "account_id": "", "model": "opus"}
    # The most used CLIs lead; the rest follow alphabetically.
    assert [a["agent_key"] for a in answer["agents"]] == ["claude", "codex", "aider"]
    assert answer["accounts"] == [{"id": "a1", "agent_key": "claude", "name": "Work"}]


@pytest.mark.parametrize("message", ["commander.swap_preview", "commander.swap_cli"])
async def test_swap_messages_are_main_window_only(message):
    class Session:
        navide_window = False
        ui_bus_ready = False
        sent: list[dict[str, Any]] = []

        async def send_json(self, payload):
            self.sent.append(payload)

    session = Session()
    await commander_ws.HANDLERS[message](session, "id", message, {"id": "x", "agent_key": "codex"})
    assert session.sent[-1]["error"]["code"] == "FORBIDDEN"


@pytest.mark.parametrize(("error_code", "code"), [("agents-not-allowed", "AGENTS_NOT_ALLOWED"), ("vendor-mismatch", "BAD_REQUEST")])
async def test_the_window_is_told_when_agents_may_not_use_the_key(tmp_path, monkeypatch, error_code, code):
    _, svc, c = commander_on_p1(tmp_path)
    before, sent = svc.store.get(c.id), []

    async def refuse(*_a: Any) -> dict[str, Any]:
        return {"ok": False, "error": "refused", "error_code": error_code}

    async def main_window(*_a: Any) -> bool:
        return False

    async def send_json(payload: dict[str, Any]) -> None:
        sent.append(payload)

    async def swap(service_, commander_id: str, **kw: Any) -> dict[str, Any]:
        return await real(service_, commander_id, open_pane=refuse, vendors=lambda: LABELS, **kw)

    real = commander_swap.swap
    monkeypatch.setattr(commander_swap, "swap", swap)
    monkeypatch.setattr(commander_ws, "_refuse_unless_main", main_window)
    monkeypatch.setattr(commander_ws, "_svc", lambda: svc)
    await commander_ws.commander_swap_cli(SimpleNamespace(send_json=send_json), "id", "commander.swap_cli",
                                          {"id": c.id, "agent_key": "codex"})
    assert sent[-1]["error"]["code"] == code and "refused" in sent[-1]["error"]["message"]
    assert svc.store.get(c.id) == before
