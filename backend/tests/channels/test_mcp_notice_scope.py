"""A pane's MCP connection notice goes only to the chats of that pane's workspace
(2026-11-23: one pane stuck on the folder-trust prompt in Navide-Org told every
bound Telegram bot, every client's included). Fake manager, no adapters."""

from __future__ import annotations

from types import MethodType, SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging
from agent_team_backend.channels.manager import ChannelManager
from agent_team_backend import prompt_skills


async def _app_lang(ui_settings: Any) -> str:
    """The fake manager's chat language: none chosen, so the App's."""
    return prompt_skills.language(await ui_settings())

PANES = {"org-cmd": "/ws/navide-org", "org-dev": "/ws/navide-org", "client": "/ws/client",
         "nav-cmd": "/ws/agent-team", "nav-dev": "/ws/agent-team", "child": "/ws/b"}


def _binding(chat: str, pane_id: str, kind: str = "direct") -> Any:
    loc = SimpleNamespace(key=lambda: chat, name=chat)
    return SimpleNamespace(location=lambda: loc, platform="telegram", pane_id=pane_id, kind=kind)


def _manager(bindings: list[Any], sent: list[tuple[str, str]]) -> Any:
    async def send(location: Any, text: str, **_: Any) -> None:
        sent.append((location.name, text))

    async def ui_settings() -> dict[str, Any]:
        return {}

    fake = SimpleNamespace(
        store=SimpleNamespace(bindings=lambda: bindings),
        _chat_kind=lambda b: b.kind,
        _ui_settings=ui_settings, _lang=lambda: _app_lang(ui_settings),
        _seams=SimpleNamespace(resolve_pane=lambda p: p if p in PANES else "",
                               pane_workspace=lambda p: PANES.get(p, "")),
        mirror=SimpleNamespace(send=send),
    )
    for name in ("notify_mcp_never_connected", "notify_mcp_disconnected", "_notify_mcp_connection",
                 "_notify_pane_chats", "_pane_chats", "_send_notice", "notify_routing_fallback"):
        setattr(fake, name, MethodType(getattr(ChannelManager, name), fake))
    return fake


@pytest.fixture
def wired(monkeypatch: pytest.MonkeyPatch):
    from agent_team_backend import app, channels

    sent: list[tuple[str, str]] = []
    events: list[dict[str, Any]] = []

    async def broadcast(event: dict[str, Any]) -> None:
        events.append(event)

    bindings = [_binding("org-chat", "org-dev"), _binding("client-chat", "client"),
                _binding("gone-chat", "closed-pane"), _binding("nav-chat", "nav-cmd"),
                _binding("nav-dev-chat", "nav-dev")]
    monkeypatch.setattr(app, "broadcast", broadcast)
    monkeypatch.setattr(channels, "get_manager", lambda: _manager(bindings, sent))
    return app, sent, events


def _entry(pane_id: str) -> agent_messaging.RegisteredPane:
    return agent_messaging.RegisteredPane(pane_id=pane_id, name="Org指揮", workspace_path=PANES[pane_id],
                                          agent_key="claude")


async def test_never_connected_reaches_only_the_panes_workspace(wired) -> None:
    app, sent, events = wired
    await app._notify_mcp_gave_up(_entry("org-cmd"), "never-connected")

    assert [chat for chat, _ in sent] == ["org-chat"]
    assert "Org指揮" in sent[0][1]
    # The window is told when the pane is flagged, not again on giving up.
    assert events == []


async def test_disconnected_reaches_only_the_panes_workspace(wired) -> None:
    app, sent, _ = wired
    await app._notify_mcp_gave_up(_entry("client"), "disconnected")

    assert [chat for chat, _ in sent] == ["client-chat"]
    assert "/mcp reconnect navide" in sent[0][1]


async def test_no_chat_in_the_workspace_means_no_chat_notice(wired, monkeypatch) -> None:
    app, sent, events = wired
    entry = agent_messaging.RegisteredPane(pane_id="lonely", name="x", workspace_path="/ws/nobody",
                                           agent_key="claude")
    await app._notify_mcp_gave_up(entry, "never-connected")

    assert sent == []


async def test_the_pane_that_opened_it_hears_too_but_not_its_workspace(wired) -> None:
    # Org指揮 was opened by Navide指揮 from another workspace: the parent's own chat
    # hears, the parent's workspace and every other chat do not.
    app, sent, _ = wired
    entry = agent_messaging.RegisteredPane(pane_id="child", name="Org指揮", workspace_path="/ws/b",
                                           agent_key="claude", spawned_by="nav-cmd")
    await app._notify_mcp_gave_up(entry, "never-connected")

    assert [chat for chat, _ in sent] == ["nav-chat"]


async def test_a_routing_fallback_reaches_the_same_chats_and_names_the_backup(wired) -> None:
    from agent_team_backend import channels

    _, sent, _ = wired
    skipped = [{"agent": "mcode", "reason": "signed-out"}, {"agent": "mcode", "reason": "no-quota"},
               {"agent": "codex", "reason": "no-quota"}]
    await channels.get_manager().notify_routing_fallback(
        "viewer", "client", "/ws/client", "", category="Images", used="antigravity", skipped=skipped)

    assert [chat for chat, _ in sent] == ["client-chat"]
    assert "Images" in sent[0][1] and "antigravity" in sent[0][1] and "mcode, codex" in sent[0][1]
