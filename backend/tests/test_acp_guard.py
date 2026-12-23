"""Navide Guard on an ACP pane's permission requests: same rules as a terminal
pane's hook, deny answered for the person, ask shown with the reason."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import acp_guard, guard, guard_hooks, pty_registry
from agent_team_backend.acp_sessions import AcpSessionService
from agent_team_backend.guard.engine import Decision

FAKE_AGENT = Path(__file__).with_name("fake_acp_agent.py")


def test_a_shell_call_is_graded_as_the_terminal_hook_grades_bash() -> None:
    call = {"kind": "execute", "title": "rm -rf /", "rawInput": {"command": "rm -rf /", "description": "x"}}

    acp = guard_hooks.normalise("acp", acp_guard.neutral_payload(call))
    hook = guard_hooks.normalise("claude", {"tool_name": "Bash", "tool_input": {"command": "rm -rf /"}})

    assert acp == hook == [("shell", {"command": "rm -rf /"})]


def test_an_edit_is_graded_per_path_from_its_input_or_its_locations() -> None:
    by_input = {"kind": "edit", "rawInput": {"file_path": "/etc/hosts", "old_string": "a"}}
    by_location = {"kind": "delete", "rawInput": {}, "locations": [{"path": "/a"}, {"path": "/b"}]}

    assert guard_hooks.normalise("acp", acp_guard.neutral_payload(by_input)) == [("write", {"path": "/etc/hosts"})]
    assert guard_hooks.normalise("acp", acp_guard.neutral_payload(by_location)) == [
        ("write", {"path": "/a"}), ("write", {"path": "/b"}),
    ]


def test_an_unknown_kind_passes_through_under_its_title() -> None:
    payload = acp_guard.neutral_payload({"kind": "fetch", "title": "Fetch page", "rawInput": {"url": "x"}})
    assert guard_hooks.normalise("acp", payload) == [("Fetch page", {"url": "x"})]
    assert guard_hooks.normalise("acp", acp_guard.neutral_payload(None)) == [("other", {})]


def test_the_reject_option_prefers_once() -> None:
    options = [
        {"optionId": "always-no", "kind": "reject_always"},
        {"optionId": "yes", "kind": "allow_once"},
        {"optionId": "no", "kind": "reject_once"},
    ]
    assert acp_guard.reject_option(options) == "no"
    assert acp_guard.reject_option(options[:2]) == "always-no"
    assert acp_guard.reject_option([{"optionId": "yes", "kind": "allow_once"}]) is None


def _fake_evaluate(action: str, seen: list[dict[str, Any]] | None = None):
    def evaluate(**kwargs: Any) -> Decision:
        if seen is not None:
            seen.append(kwargs)
        return Decision(action, "critical" if action != "allow" else "normal", ("r",), "rm -rf on /", False)
    return evaluate


async def test_check_takes_the_strictest_verdict_with_the_panes_identity(monkeypatch) -> None:
    seen: list[dict[str, Any]] = []
    monkeypatch.setattr(guard, "evaluate", _fake_evaluate("deny", seen))

    verdict = await acp_guard.check(
        pane_id="p1", vendor="claude", cwd="/work", tool_call={"kind": "execute", "rawInput": {"command": "rm -rf /"}},
    )

    assert verdict == acp_guard.Verdict("deny", "Navide Guard: rm -rf on /", ("r",))
    assert seen == [{
        "pane_id": "p1", "vendor": "claude", "tool": "shell", "tool_input": {"command": "rm -rf /"},
        "cwd": "/work", "workspace": "/work", "source": "local",
    }]


async def test_a_failing_guard_fails_open_and_says_so(monkeypatch) -> None:
    def boom(**_: Any) -> Decision:
        raise RuntimeError("store gone")

    announced: list[tuple[str, str]] = []
    monkeypatch.setattr(guard, "evaluate", boom)
    monkeypatch.setattr(guard_hooks, "_announce_failure", lambda pane, why: announced.append((pane, why)))

    verdict = await acp_guard.check(pane_id="p1", vendor="claude", cwd="/w", tool_call={"kind": "execute"})

    assert verdict == acp_guard.ALLOW
    assert announced and announced[0][0] == "p1" and "store gone" in announced[0][1]


# -- the session's permission flow --------------------------------------------

class Events:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    async def __call__(self, event: dict[str, Any]) -> None:
        self.items.append(event)

    def of(self, kind: str) -> list[dict[str, Any]]:
        return [e["payload"] for e in self.items if e["type"] == kind]

    def texts(self) -> list[str]:
        return [
            p["update"]["content"]["text"] for p in self.of("acp.update")
            if p["update"]["sessionUpdate"] == "agent_message_chunk"
        ]


@pytest.fixture
async def service(monkeypatch) -> Any:
    monkeypatch.setattr(pty_registry, "register", lambda pid, argv: None)
    monkeypatch.setattr(pty_registry, "unregister", lambda pid: None)
    events = Events()
    svc = AcpSessionService(emit=events)
    svc.events = events  # type: ignore[attr-defined]
    yield svc
    await svc.kill_all()


async def _until(pred, timeout: float = 10.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not pred():
        if loop.time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.01)


async def _start(service, tmp_path) -> Any:
    return await service.create(
        pane_id="p1", agent_key="claude", argv=[sys.executable, str(FAKE_AGENT), "permission"], cwd=str(tmp_path),
    )


async def test_a_call_guard_denies_is_refused_without_asking(service, monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(guard, "evaluate", _fake_evaluate("deny"))
    session = await _start(service, tmp_path)

    await service.prompt(session.id, "go")
    await _until(lambda: service.events.of("acp.turn_end"))

    assert service.events.of("acp.permission") == []
    assert service.events.texts() == ['outcome={"outcome": "selected", "optionId": "no"}']
    guarded = service.events.of("acp.permission_guarded")
    assert guarded and guarded[0]["action"] == "deny" and guarded[0]["reason"] == "Navide Guard: rm -rf on /"
    assert guarded[0]["rules"] == ["r"]
    assert guarded[0]["toolCall"]["title"] == "Write notes.md"


async def test_a_call_guard_asks_about_is_shown_with_the_reason(service, monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(guard, "evaluate", _fake_evaluate("ask"))
    session = await _start(service, tmp_path)

    await service.prompt(session.id, "go")
    await _until(lambda: service.events.of("acp.permission"))
    asked = service.events.of("acp.permission")[0]
    assert asked["guard"] == {"action": "ask", "reason": "Navide Guard: rm -rf on /", "rules": ["r"]}
    assert session.snapshot()["permissions"][0]["guard"] == asked["guard"]

    service.answer_permission(session.id, asked["request_id"], "yes")
    await _until(lambda: service.events.of("acp.turn_end"))
    assert service.events.texts() == ['outcome={"outcome": "selected", "optionId": "yes"}']


async def test_a_call_guard_allows_is_still_the_persons_to_answer(service, monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(guard, "evaluate", _fake_evaluate("allow"))
    session = await _start(service, tmp_path)

    await service.prompt(session.id, "go")
    await _until(lambda: service.events.of("acp.permission"))

    asked = service.events.of("acp.permission")[0]
    assert "guard" not in asked
    assert service.events.of("acp.permission_guarded") == []
    service.answer_permission(session.id, asked["request_id"], "no")
    await _until(lambda: service.events.of("acp.turn_end"))


@pytest.mark.parametrize("command", ["rm -rf /", "git push --force origin main", "ls -la"])
def test_the_real_engine_decides_as_it_does_for_a_terminal_panes_hook(command) -> None:
    hook = guard_hooks.decide("claude", {"tool_name": "Bash", "tool_input": {"command": command}},
                              pane_id="p1", cwd="/work", workspace="/work")
    acp = acp_guard._decide("p1", "claude", acp_guard.neutral_payload(
        {"kind": "execute", "rawInput": {"command": command}}), "/work")

    assert acp.action == hook.action
    if hook.action != "allow":
        assert acp.reason == f"Navide Guard: {hook.reason}"
