"""A pane that changes id keeps a plan-mcp-panes file under the id it has now.

A window reload, a detach or an account move re-registers a pane under a new id
with the old one in former_pane_ids. No spawn runs for a reload, so spawn
wiring never rewrote the pane's config file: it kept naming the old id, and
looking the pane's /plan-mcp URL up by its current id found nothing (VM retest
0.2.51 observation 2, 0.2.52 Windows). The register now moves the file onto the
new id; the CLI keeps the old id's URL it read at start, which still resolves
through the alias.
"""

from __future__ import annotations

import json
import re
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, app
from agent_team_backend.mcp_server import server as plan_mcp
from agent_team_backend.mcp_server import wiring as plan_mcp_wiring

PORT = 4567
WS = "/ws/alpha"
_URL_TOKEN = re.compile(r"[?&]t=([^&]+)")


class FakeWebSocket:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch) -> Any:
    agent_messaging._reset_for_test()
    plan_mcp_wiring._PANE_TOKENS.clear()
    monkeypatch.setattr(plan_mcp_wiring, "backend_port", lambda: PORT)
    yield
    agent_messaging._reset_for_test()
    plan_mcp_wiring._PANE_TOKENS.clear()


def _spawn_claude(pane_id: str) -> None:
    plan_mcp_wiring.wire_command("claude", "claude", PORT, pane_id, {}, WS)


def _urls() -> list[str]:
    directory = plan_mcp_wiring.pane_config_dir()
    return [
        json.loads(path.read_text(encoding="utf-8"))["mcpServers"]["navide"]["url"]
        for path in sorted(directory.glob("*.json"))
    ]


def _url_for(pane_id: str) -> str | None:
    return next((url for url in _urls() if f"pane={pane_id}&" in url), None)


def _caller(url: str) -> Any:
    pane = re.search(r"[?&]pane=([^&]+)", url)
    token = _URL_TOKEN.search(url)
    assert pane and token
    request = SimpleNamespace(query_params={"pane": pane.group(1), "t": token.group(1)}, headers={})
    return plan_mcp._resolve_caller(SimpleNamespace(request_context=SimpleNamespace(request=request)))


async def _register(pane_id: str, former: list[str]) -> app.Session:
    session = app.Session(FakeWebSocket())  # type: ignore[arg-type]
    await app.handle_message(session, {
        "id": "r1",
        "type": "agent_msg.register",
        "payload": {"pane_id": pane_id, "name": "m1", "workspace_path": WS,
                    "agent_key": "claude", "former_pane_ids": former},
    })
    return session


async def test_a_reloaded_panes_new_id_finds_its_mcp_url() -> None:
    _spawn_claude("old")
    old_url = _url_for("old")
    assert old_url is not None

    # The reload: the CLI keeps running, the window re-registers it as "new".
    await _register("new", ["old"])

    new_url = _url_for("new")
    assert new_url is not None, _urls()
    caller = _caller(new_url)
    assert (caller.kind, caller.pane_id) == ("pane", "new")
    # The old id's file is gone, not left beside the new one.
    assert _url_for("old") is None
    assert len(_urls()) == 1
    # The running CLI still holds the old URL, and it still reaches the pane.
    caller = _caller(old_url)
    assert (caller.kind, caller.pane_id) == ("pane", "new")


async def test_a_second_reload_moves_the_file_again() -> None:
    _spawn_claude("a")
    window = await _register("b", ["a"])
    agent_messaging.drop_owner(window)  # the second reload takes "b" offline
    await _register("c", ["b"])
    assert _url_for("c") is not None
    assert _url_for("a") is None and _url_for("b") is None


async def test_a_former_id_still_live_elsewhere_keeps_its_file() -> None:
    # A detach registers the pane in the child window before the parent lets
    # go of it: the old id is still online and its file is not taken from it.
    _spawn_claude("old")
    agent_messaging.register("old", "m1", WS, agent_key="claude")
    await _register("new", ["old"])
    assert _url_for("old") is not None
