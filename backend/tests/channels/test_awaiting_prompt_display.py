"""The prompt a person is shown (the /status card, the phone) is the window's
awaitingPromptDisplay, read from the box's start; the prompt an answer is
checked against stays awaitingPrompt."""

from __future__ import annotations

from typing import Any

import pytest

from agent_team_backend import agent_messaging
from agent_team_backend import channels
from agent_team_backend.channels import default_seams
from agent_team_backend.mcp_server import pane_model_tool
from agent_team_backend.mcp_server import server as plan_mcp

TAIL = "[Navide MSG] from: mobile:iPhone\nWould you like to run the following command?\n› 1. Yes"
BOX = "Would you like to run the following command?\n› 1. Yes"


@pytest.fixture
def _pane() -> Any:
    agent_messaging._reset_for_test()
    agent_messaging.register("pw", "worker", "/ws/alpha", agent_key="codex")
    yield
    agent_messaging._reset_for_test()


def _window(result: dict[str, Any]) -> Any:
    async def request(workspace_path: str, op: str, **kwargs: Any) -> dict[str, Any]:
        assert kwargs.get("action") == "ui.pane.getStatus"
        return {"ok": True, "result": {"status": "awaiting", "awaitingKind": "permission",
                                       "awaitingOptions": ["Yes"], **result}}
    return request


async def test_awaiting_info_shows_the_box_and_checks_the_tail(_pane, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plan_mcp, "_ui_request", _window({"awaitingPrompt": TAIL, "awaitingPromptDisplay": BOX}))
    info = await default_seams().awaiting_info("pw")
    assert info["prompt"] == TAIL
    assert info["display"] == BOX


async def test_an_older_window_shows_the_prompt_it_sent(_pane, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plan_mcp, "_ui_request", _window({"awaitingPrompt": TAIL}))
    assert (await default_seams().awaiting_info("pw"))["display"] == TAIL


async def test_the_status_card_shows_the_box(_pane, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plan_mcp, "_ui_request", _window({"awaitingPrompt": TAIL, "awaitingPromptDisplay": BOX}))
    monkeypatch.setattr(pane_model_tool, "pane_model_info", lambda pane_id: {})
    monkeypatch.setattr(plan_mcp, "_activity_summary", lambda pane_id: None)
    monkeypatch.setattr(channels, "_card_account", lambda pane_id, agent_key: {})
    card = await default_seams().pane_card("pw")
    assert card["prompt"] == BOX


def _mobile_prompt(info: dict[str, Any]) -> Any:
    from agent_team_backend import server_link

    entry = agent_messaging.register("pw", "worker", "/ws/alpha", agent_key="codex")
    return server_link._build_mobile_prompt(entry, info, default_seams(), "en-US")


def test_the_phone_titles_the_prompt_from_the_box(_pane) -> None:
    prompt = _mobile_prompt({"prompt": TAIL, "display": BOX, "kind": "permission", "options": ["Yes"],
                             "agent": "codex"})
    assert prompt.payload["title"].startswith("Would you like to run")
    assert prompt.request.prompt == TAIL  # the answer is still checked against the whole prompt


def test_the_phone_titles_the_prompt_from_the_prompt_without_a_display(_pane) -> None:
    prompt = _mobile_prompt({"prompt": TAIL, "kind": "permission", "options": ["Yes"], "agent": "codex"})
    assert prompt.payload["title"].startswith("[Navide MSG]")
    assert prompt.request.prompt == TAIL
