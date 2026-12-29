"""Options and commands that spend or commit the user's money are theirs to
pick: what counts as one, and that no agent path presses or types it. The
cases are shared with src/renderer/src/lib/__tests__/paidOption.test.ts, so the
two readings cannot drift apart."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from agent_team_backend.guard import runtime
from agent_team_backend.mcp_server import server as plan_mcp
from agent_team_backend.paid_option import is_paid_command, is_paid_option, paid_menu_rows

from .test_plan_mcp_answer_prompt import _clean, _ctx, _fingerprint, _seed, _window  # noqa: F401

CASES = json.loads((Path(__file__).parent / "data" / "paid_option_cases.json").read_text(encoding="utf-8"))
LIMIT_MENU = ["Stop and wait for limit to reset", "Wait here, then continue automatically", "Switch to usage credits"]


@pytest.mark.parametrize("option", CASES["paid_options"])
def test_a_paid_option_is_recognised(option: str) -> None:
    assert is_paid_option(option)


@pytest.mark.parametrize("option", CASES["other_options"])
def test_any_other_option_is_not(option: str) -> None:
    assert not is_paid_option(option)


@pytest.mark.parametrize(("option", "below"), CASES["wrapped_options"])
def test_a_row_wrapped_by_a_narrow_pane_is_read_whole(option: str, below: str) -> None:
    assert not is_paid_option(option) and is_paid_option(option, below)


@pytest.mark.parametrize(("option", "below"), CASES["described_options"])
def test_a_line_that_only_describes_a_row_does_not_make_it_paid(option: str, below: str) -> None:
    assert not is_paid_option(option, below)


@pytest.mark.parametrize(("question", "options", "paid"), CASES["menus"])
def test_a_row_that_only_agrees_is_read_with_its_question(question: str, options: list[str], paid: list[int]) -> None:
    assert paid_menu_rows(question, [(option, "") for option in options]) == paid


def test_the_renderer_reads_the_same_wordings() -> None:
    root = Path(__file__).resolve().parents[2]
    ours = (root / "backend/agent_team_backend/paid_option.py").read_text(encoding="utf-8")
    theirs = (root / "src/renderer/src/lib/paidOption.ts").read_text(encoding="utf-8")
    patterns = [p for name, p in re.findall(r'^(?:    |(_\w+) = )r"(.*)",?$', ours, re.MULTILINE) if name != "_EDGE"]
    assert len(patterns) > 30
    assert patterns == re.findall(r"String\.raw`([^`]*)`", theirs)


@pytest.mark.parametrize("text", CASES["paid_commands"])
def test_a_paid_command_is_recognised(text: str) -> None:
    assert is_paid_command(text)


@pytest.mark.parametrize("text", CASES["other_commands"])
def test_any_other_text_is_not(text: str) -> None:
    assert not is_paid_command(text, "claude")


@pytest.mark.parametrize("text", CASES["claude_extra_commands"])
def test_a_command_only_claude_has_counts_in_its_pane_alone(text: str) -> None:
    assert is_paid_command(text, "claude")
    assert not is_paid_command(text) and not is_paid_command(text, "codex")


@pytest.mark.parametrize("guard_on", [True, False])
@pytest.mark.parametrize(("options", "answer"), [
    (LIMIT_MENU, "3"),
    (["Yes, switch to usage credits", "No"], "allow"),
    (["Yes, switch to usage credits", "No"], "1"),
])
async def test_an_agent_cannot_pick_a_paid_option(monkeypatch, guard_on, options, answer) -> None:
    runtime.store().set_enabled(guard_on)
    _seed()
    window = _window(monkeypatch, prompt="What do you want to do?", options=options)
    result = await plan_mcp.cli_answer_prompt("worker", answer, await _fingerprint(), _ctx())
    assert result["ok"] is False and result["error_code"] == "paid-option-refused"
    assert window.sent == []


@pytest.mark.parametrize("guard_on", [True, False])
@pytest.mark.parametrize("answer", ["allow", "1"])
async def test_an_agent_cannot_agree_to_a_paid_question(monkeypatch, guard_on, answer) -> None:
    runtime.store().set_enabled(guard_on)
    _seed()
    window = _window(monkeypatch, prompt="Turn on extra usage?", options=["Yes", "No"])
    result = await plan_mcp.cli_answer_prompt("worker", answer, await _fingerprint(), _ctx())
    assert result["ok"] is False and result["error_code"] == "paid-option-refused"
    assert window.sent == []


async def test_an_agent_can_still_decline_it(monkeypatch) -> None:
    _seed()
    window = _window(monkeypatch, prompt="Turn on extra usage?", options=["Yes", "No"])
    result = await plan_mcp.cli_answer_prompt("worker", "deny", await _fingerprint(), _ctx())
    assert result["ok"] is True and len(window.sent) == 1


# Out of quota, the question itself offering extra usage: only what spends is the user's.
@pytest.mark.parametrize("question", ["What do you want to do?", "Turn on extra usage?"])
@pytest.mark.parametrize(("answer", "pressed"), [("1", True), ("2", True), ("3", False), ("4", True)])
async def test_a_limit_menu_keeps_every_row_that_spends_nothing(monkeypatch, question, answer, pressed) -> None:
    _seed()
    window = _window(monkeypatch, kind="question", prompt=f"You've hit your weekly limit.\n{question}",
                     options=[*LIMIT_MENU, "No, keep my current plan"])
    result = await plan_mcp.cli_answer_prompt("worker", answer, await _fingerprint(), _ctx())
    assert (result["ok"], len(window.sent)) == (pressed, int(pressed))


async def test_an_agent_cannot_tick_a_paid_box(monkeypatch) -> None:
    _seed()
    window = _window(monkeypatch, prompt="Pick", options=["[ ] Wait", "[ ] Buy more credits"], kind="question")
    result = await plan_mcp.cli_answer_prompt("worker", "submit", await _fingerprint(), _ctx(), options=[1, 2])
    assert result["error_code"] == "paid-option-refused"
    assert window.sent == []


@pytest.mark.parametrize(("options", "answer"), [
    (LIMIT_MENU, "1"),
    (["Yes, switch to usage credits", "No"], "deny"),
    (["Update now", "Skip"], "1"),
    (["Upgrade packages", "Leave them"], "1"),
    (["升級版本", "先不要"], "1"),
])
async def test_the_other_options_are_still_pressed(monkeypatch, options, answer) -> None:
    _seed()
    window = _window(monkeypatch, prompt="What do you want to do?", options=options, kind="question")
    result = await plan_mcp.cli_answer_prompt("worker", answer, await _fingerprint(), _ctx())
    assert result["ok"] is True
    assert len(window.sent) == 1


@pytest.mark.parametrize("task", CASES["paid_commands"] + CASES["claude_extra_commands"])
async def test_a_pane_is_not_opened_on_a_paid_command(monkeypatch, task: str) -> None:
    _seed()

    async def no_window(*_a, **_kw):
        raise AssertionError("no pane may be asked for")

    monkeypatch.setattr(plan_mcp, "_wait_window_ready", no_window)
    result = await plan_mcp.cli_open_agent("claude", "helper", task, _ctx())
    assert result["ok"] is False and result["error_code"] == "paid-command-refused"
