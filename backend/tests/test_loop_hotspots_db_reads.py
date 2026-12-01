"""Settings and guard reads that ran sqlite on the event loop.

Each read here waited on the shared db lock from the loop thread; under load
that showed up in loop_watchdog stall stacks (kv_get under _az_settings and
analyzer_settings.get, taint_list under guard.taint.list). They now run on the
db thread and answer the same thing.
"""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from agent_team_backend import agent_messaging
from agent_team_backend import app as app_module
from agent_team_backend import ws_handlers
from agent_team_backend.guard import runtime as guard_runtime
from agent_team_backend.guard import ws_api as guard_ws_api


class _Session:
    def __init__(self) -> None:
        self.sent: list = []
        self.dead = False
        self.window_id = "win-1"

    async def send_json(self, message: dict) -> None:
        self.sent.append(message)


class _Settings:
    def __init__(self, doc: dict) -> None:
        self.doc = doc
        self.threads: list[int] = []

    def get(self) -> dict:
        self.threads.append(threading.get_ident())
        return dict(self.doc)


@pytest.fixture
def ollama_settings(monkeypatch: pytest.MonkeyPatch) -> _Settings:
    store = _Settings({"backend": "ollama", "ollama_base_url": "http://ollama:1"})
    monkeypatch.setattr(app_module, "analyzer_settings_store", store)
    return store


async def test_analyzer_settings_get_reads_off_the_loop(ollama_settings) -> None:
    session = _Session()
    await ws_handlers.lookup("analyzer.settings.get")(session, "m1", "analyzer.settings.get", {})
    assert session.sent[0]["payload"] == {"backend": "ollama", "ollama_base_url": "http://ollama:1"}
    assert ollama_settings.threads and threading.get_ident() not in ollama_settings.threads


@pytest.mark.parametrize("backend", ["ollama", "llama_cpp"])
async def test_analyzer_health_routes_on_settings_read_off_the_loop(monkeypatch, backend) -> None:
    store = _Settings({"backend": backend, "ollama_base_url": "http://ollama:1",
                       "llama_cli": " /bin/llama ", "gguf_path": ""})
    monkeypatch.setattr(app_module, "analyzer_settings_store", store)
    calls: list = []

    async def ollama_health(base_url):
        calls.append(("ollama", base_url))
        return {"ok": True}

    async def llama_health(**kwargs):
        calls.append(("llama", kwargs))
        return {"ok": True}

    monkeypatch.setattr(app_module, "_ollama_health", ollama_health)
    monkeypatch.setattr(app_module, "_llama_health", llama_health)
    session = _Session()
    await ws_handlers.lookup("analyzer.health")(session, "m1", "analyzer.health", {})

    if backend == "ollama":
        assert calls == [("ollama", "http://ollama:1")]
    else:
        assert calls == [("llama", {"llama_cli_override": "/bin/llama", "gguf_path_override": None})]
    assert session.sent[0]["payload"]["backend"] == backend
    assert store.threads and threading.get_ident() not in store.threads


async def test_analyzer_list_models_reads_off_the_loop(monkeypatch, ollama_settings) -> None:
    async def ollama_models(base_url):
        return [base_url]

    monkeypatch.setattr(app_module, "_ollama_list_models", ollama_models)
    assert await app_module.analyzer_list_models() == ["http://ollama:1"]
    assert threading.get_ident() not in ollama_settings.threads


async def test_guard_taint_list_reads_off_the_loop_and_maps_ids_on_it(monkeypatch) -> None:
    agent_messaging._reset_for_test()
    try:
        agent_messaging.register("new", "worker", "/ws/a")
        agent_messaging.add_aliases("new", ["old"], "/ws/a")
        threads: list[int] = []

        def taint_list():
            threads.append(threading.get_ident())
            return [{"pane_id": "old", "since": 2.0}, {"pane_id": "other", "since": 1.0}]

        monkeypatch.setattr(guard_runtime, "store", lambda: SimpleNamespace(taint_list=taint_list))
        session = _Session()
        await guard_ws_api.handle(session, "m1", "guard.taint.list", {})

        assert session.sent[0]["payload"] == {
            "ok": True,
            "panes": [{"pane_id": "new", "since": 2.0}, {"pane_id": "other", "since": 1.0}],
        }
        assert threads and threading.get_ident() not in threads
    finally:
        agent_messaging._reset_for_test()
