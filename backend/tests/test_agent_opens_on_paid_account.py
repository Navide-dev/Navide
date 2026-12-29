"""An agent opens panes by another way than cli_open_agent while the account they
would start on is an API key: refused unless the user lets agents use it.

Real here: the tools, the accounts file and the pipelines file. The window only
records what it was asked. Logins and key are made up and no CLI runs."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, api_key_accounts, app, arena_estimate, pane_cli_switch
from agent_team_backend import pipeline_graph as pg
from agent_team_backend.mcp_server import arena_tools, open_agent_account, pane_cli_tool, server
from agent_team_backend.stages_store import StagesStore
from tests.test_automatic_switch_and_api_keys import _Accounts, accounts  # noqa: F401 — pytest fixture
from tests.test_mcp_account_switch import _clean_registry, _ctx  # noqa: F401 — pytest fixture

WS = "/ws"
#: Every pipeline action that opens panes, by its tool and through ui_invoke.
RUN_TOOLS = {
    "ui.pipeline.start": lambda pid: server.pipeline_start(_ctx(), task="t", pipeline_id=pid, workspace_path=WS),
    "ui.pipeline.next": lambda _: server.pipeline_next(_ctx(), workspace_path=WS),
    "ui.pipeline.resume": lambda _: server.pipeline_resume(_ctx(), workspace_path=WS),
    "ui.pipeline.restart": lambda _: server.pipeline_restart(_ctx(), workspace_path=WS),
    "ui.pipeline.restart_from": lambda _: server.pipeline_restart_from(_ctx(), "n", workspace_path=WS),
    "ui.pipeline.gate_pass": lambda _: server.pipeline_gate(_ctx(), "pass", workspace_path=WS),
    "ui.pipeline.gate_reject": lambda _: server.pipeline_gate(_ctx(), "reject", workspace_path=WS),
}


def _stage(sid: str, *agents: str) -> dict[str, Any]:
    return {"id": sid, "title": sid, "slots": [
        {"agent_key": agent, "role_key": "", "label": f"{sid}-{i}", "kickoff_body": "x"} for i, agent in enumerate(agents)]}


@pytest.fixture
def world(accounts: _Accounts, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:  # noqa: F811
    """A key chosen for new claude panes; ``last`` uses claude in its last stage only,
    ``parent`` in the pipeline it calls, ``other`` nowhere."""
    store = StagesStore(tmp_path / "pipelines.json")
    ids = {}
    for name, stages in {
        "last": [_stage("s1", "codex"), _stage("s2", "codex"), _stage("s3", "claude")],
        "other": [_stage("s1", "codex")],
        "parent": [_stage("s1", "codex")],
    }.items():
        ids[name] = store.create_pipeline(name)["id"]
        for stage in stages:
            store.upsert(stage, pipeline_id=ids[name])
    graph = pg.derive_graph_from_stages(store.pipeline_record(ids["parent"])["stages"])
    graph["nodes"].append({"id": "sub", "kind": "subpipeline", "label": "sub", "position": {"x": 900, "y": 0},
                           "subpipeline": {"pipelineId": ids["last"], "task": "t", "wait": True}})
    graph["edges"].append({"id": "e", "from": next(n["id"] for n in graph["nodes"] if n["kind"] == "slot"), "to": "sub",
                           "kind": "main"})
    store.set_graph(ids["parent"], graph)
    project = SimpleNamespace(pipeline_id=ids["last"], run_stack=[], state="idle")
    monkeypatch.setattr(app, "stages_store", store)
    monkeypatch.setattr(app, "project_store", SimpleNamespace(peek=lambda _ws: project))
    monkeypatch.setattr(server, "_run_is_active", lambda _ws: False)
    accounts.store.set_pane_default("claude", accounts.key)
    agent_messaging.register("pa", "builder", WS, agent_key="claude")
    asked: list[tuple[str, dict[str, Any]]] = []

    async def window(_ws: str, _op: str, *, action: str = "", args: Any = None, **_: Any) -> dict[str, Any]:
        asked.append((action, args))
        return {"ok": True, "result": {}, "error": None}

    monkeypatch.setattr(server, "_ui_request", window)
    return SimpleNamespace(ids=ids, asked=asked, project=project, store=store,
                           allow=lambda: api_key_accounts.update(accounts.key, {"allowAgents": True}))


def _refused(out: dict[str, Any], world: SimpleNamespace, key: str) -> None:
    assert (out["ok"], out["error_code"]) == (False, "agents-not-allowed") and key in out["error"]
    assert world.asked == []


@pytest.mark.parametrize("by_invoke", [False, True], ids=["tool", "ui_invoke"])
@pytest.mark.parametrize("action", RUN_TOOLS)
async def test_a_run_whose_last_stage_would_open_on_the_key_does_not_begin(
    action: str, by_invoke: bool, accounts: _Accounts, world: SimpleNamespace,  # noqa: F811
) -> None:
    def call() -> Any:
        if not by_invoke:
            return RUN_TOOLS[action](world.ids["last"])
        named = {"pipelineId": world.ids["last"]} if action == "ui.pipeline.start" else {}
        return server.ui_invoke(WS, action, _ctx(), {**named, "nodeId": "n"})

    _refused(await call(), world, accounts.key)

    world.allow()
    assert (await call())["ok"] is True
    assert [name for name, _ in world.asked] == [action]


async def test_the_pipelines_a_run_calls_count_and_those_it_does_not_do_not(
    accounts: _Accounts, world: SimpleNamespace,  # noqa: F811
) -> None:
    _refused(await RUN_TOOLS["ui.pipeline.start"](world.ids["parent"]), world, accounts.key)
    # Inside a called pipeline: the one that called it goes on afterwards.
    world.project.pipeline_id = world.ids["other"]
    world.project.run_stack = [{"run": {"pipeline_id": world.ids["last"]}}]
    _refused(await RUN_TOOLS["ui.pipeline.next"](""), world, accounts.key)

    world.project.run_stack = []
    assert (await RUN_TOOLS["ui.pipeline.next"](""))["ok"] is True
    assert (await RUN_TOOLS["ui.pipeline.start"](world.ids["other"]))["ok"] is True


async def test_naming_another_pipeline_does_not_change_which_run_is_looked_at(
    accounts: _Accounts, world: SimpleNamespace,  # noqa: F811
) -> None:
    for action in set(RUN_TOOLS) - {"ui.pipeline.start"}:
        for named in (world.ids["other"], "no-such-pipeline"):
            _refused(await server.ui_invoke(WS, action, _ctx(), {"pipelineId": named, "nodeId": "n"}), world, accounts.key)


async def test_with_no_pipeline_named_the_default_one_is_looked_at(accounts: _Accounts, world: SimpleNamespace) -> None:  # noqa: F811
    world.project.pipeline_id = world.ids["other"]  # an earlier run's
    world.store.set_active_pipeline(world.ids["last"])

    _refused(await RUN_TOOLS["ui.pipeline.start"](""), world, accounts.key)


async def test_a_pane_opened_through_ui_invoke_is_refused_as_cli_open_agent_is(
    accounts: _Accounts, world: SimpleNamespace,  # noqa: F811
) -> None:
    _refused(await server.ui_invoke(WS, "ui.pane.create", _ctx(), {"agent": "claude"}), world, accounts.key)
    assert (await server.ui_invoke(WS, "ui.pane.create", _ctx(), {"agent": "codex"}))["ok"] is True

    world.allow()
    assert (await server.ui_invoke(WS, "ui.pane.create", _ctx(), {"agent": "claude"}))["ok"] is True


async def test_without_a_key_nothing_changes(accounts: _Accounts, world: SimpleNamespace) -> None:  # noqa: F811
    accounts.store.set_pane_default("claude", None)

    for action, call in RUN_TOOLS.items():
        assert (await call(world.ids["last"]))["ok"] is True, action
    assert (await server.ui_invoke(WS, "ui.pane.create", _ctx(), {"agent": "claude"}))["ok"] is True
    assert len(world.asked) == len(RUN_TOOLS) + 1


@pytest.mark.parametrize("account", ["", "__default__", "key"])
async def test_ask_several_opens_no_pane_on_the_key(
    account: str, accounts: _Accounts, world: SimpleNamespace, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    class Estimated(Exception):
        """The question got past what is asked of the account."""

    async def estimate(*_: Any, **__: Any) -> None:
        raise Estimated

    monkeypatch.setattr(arena_estimate, "estimate", estimate)
    named = accounts.key if account == "key" else account
    ask = [{"agent": "codex"}, {"agent": "claude", "account": named}]

    _refused(await arena_tools.cli_multi_ask(_ctx(), "q", ask), world, accounts.key)
    with pytest.raises(Estimated):
        await arena_tools.cli_multi_ask(_ctx(), "q", [{"agent": "codex"}, {"agent": "claude", "account": accounts.a}])
    world.allow()
    with pytest.raises(Estimated):
        await arena_tools.cli_multi_ask(_ctx(), "q", ask)


def test_a_pane_moved_to_another_cli_goes_to_the_account_in_use(accounts: _Accounts, world: SimpleNamespace) -> None:  # noqa: F811
    """With none named it does not take the key for new panes, so only the active account counts."""
    assert pane_cli_switch.closed_key("claude") is None
    assert pane_cli_switch.closed_key("claude", accounts.a) is None
    assert pane_cli_switch.closed_key("claude", accounts.key)["error_code"] == "agents-not-allowed"
    accounts.store.set_default("claude", accounts.key)
    assert pane_cli_switch.closed_key("claude")["error_code"] == "agents-not-allowed"
    world.allow()
    assert pane_cli_switch.closed_key("claude") is None and pane_cli_switch.closed_key("claude", accounts.key) is None


async def test_cli_set_cli_asks_and_the_users_own_switch_does_not(
    accounts: _Accounts, world: SimpleNamespace, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    class Went(Exception):
        """The switch got past its checks."""

    async def passes(*_: Any, **__: Any) -> None:
        return None

    def labels() -> None:
        raise Went

    monkeypatch.setattr(pane_cli_switch, "precheck", passes)
    monkeypatch.setattr(pane_cli_switch, "_audit", lambda *_, **__: None)
    monkeypatch.setattr("agent_team_backend.commander_swap._vendor_labels", labels)
    agent_messaging.register("pb", "worker", WS, agent_key="codex")
    monkeypatch.setattr(pane_cli_tool, "_opened_by_chain_has", lambda *_: True)

    _refused(await pane_cli_tool.cli_set_cli("worker", "claude", _ctx(), account=accounts.key), world, accounts.key)
    # Switching itself waits for its turn to end: the answer comes at once all the same.
    own = await pane_cli_tool.cli_set_cli("", "claude", _ctx("pb"), pane_id="pb", account=accounts.key)
    _refused(own, world, accounts.key)
    pane = agent_messaging.get("pb")
    # Asked again when it is carried out: a pane that switches itself waits for its turn to end.
    out = await pane_cli_switch.switch_pane_cli(
        pane, "claude", account_id=accounts.key, caller=None, who="w", source="agent")
    _refused(out, world, accounts.key)
    for source in ("user", "channel"):
        with pytest.raises(Went):
            await pane_cli_switch.switch_pane_cli(
                pane, "claude", account_id=accounts.key, caller=None, who="w", source=source)


def test_codex_counts_its_active_account(accounts: _Accounts, world: SimpleNamespace) -> None:  # noqa: F811
    key = str(api_key_accounts.create("codex", "key", "sk-" + "x" * 40)["id"])
    assert open_agent_account.run_key_refusal(WS, world.ids["other"]) is None
    accounts.store.set_default("codex", key)
    assert open_agent_account.run_key_refusal(WS, world.ids["other"])["error_code"] == "agents-not-allowed"
