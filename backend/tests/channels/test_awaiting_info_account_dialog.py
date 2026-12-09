"""Claude Code's "This session belongs to another account" dialog reaches a
chat as a menu of its rows, so its copy row can be picked there; read as a
permission it offered Allow / Deny, neither of which answers it."""

from __future__ import annotations

from typing import Any

import pytest

from agent_team_backend import agent_messaging
from agent_team_backend.channels import default_seams
from agent_team_backend.mcp_server import server as plan_mcp

ROWS = ["Exit Claude Code", "Change login", "Copy to someone@example.com and continue"]


@pytest.fixture
def _pane() -> Any:
    agent_messaging._reset_for_test()
    agent_messaging.register("pw", "worker", "/ws/alpha", agent_key="claude")
    yield
    agent_messaging._reset_for_test()


def _window(kind: str) -> Any:
    async def request(workspace_path: str, op: str, **kwargs: Any) -> dict[str, Any]:
        assert kwargs.get("action") == "ui.pane.getStatus"
        return {"ok": True, "result": {
            "status": "awaiting", "awaitingKind": kind,
            "awaitingPrompt": "This session belongs to another account", "awaitingOptions": ROWS,
        }}
    return request


async def test_the_account_dialog_is_a_question_with_its_rows(_pane, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plan_mcp, "_ui_request", _window("account-mismatch"))
    info = await default_seams().awaiting_info("pw")
    assert info["kind"] == "question"
    assert info["options"] == ROWS


async def test_an_unknown_kind_still_reads_as_a_permission(_pane, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plan_mcp, "_ui_request", _window("some-future-kind"))
    assert (await default_seams().awaiting_info("pw"))["kind"] == "permission"
