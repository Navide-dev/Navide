"""cli_answer_prompt: an agent answering another pane's permission prompt or
option menu through MCP.

The keys themselves were already reachable (ui.pane.sendKeys, which the chat
relay uses); what these guard is the fence around that path for an agent
caller: the answer binds to the prompt the agent actually read, a permanent
allow, an unsupported CLI and a remote pane are refused with a reason, a
free-text row and a multi-select menu take text and boxes (claude only), Navide Guard vetoes approving a high/critical
prompt, and every answer is disclosed in the reply and written to the pane's
Guard audit trail. The raw key channel stays human-only.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, change_gate, guard_off
from agent_team_backend.db import Database
from agent_team_backend.guard import runtime
from agent_team_backend.guard.store import GuardStore
from agent_team_backend.mcp_server import guard_tools
from agent_team_backend.mcp_server import server as plan_mcp
from agent_team_backend.mcp_server import wiring as plan_mcp_wiring

CRITICAL = "Bash command\n\n  rm -rf ~\n  Clean up\n\nDo you want to proceed?"
NORMAL = "Bash command\n\n  npm test\n\nDo you want to proceed?"
MENU = ["Yes", "No, and tell Claude what to do differently (esc)"]
_DEVICE_UUID = "3f2a1b4c-5d6e-7f80-9a1b-2c3d4e5f6071"


@pytest.fixture(autouse=True)
def _clean(tmp_path) -> Any:
    agent_messaging._reset_for_test()
    store = GuardStore(Database(tmp_path / "guard.db"))
    runtime.set_store_for_test(store)
    yield store
    runtime.set_store_for_test(None)
    agent_messaging._reset_for_test()


def _ctx(pane_id: str = "pa") -> Any:
    params = {"pane": pane_id, "t": plan_mcp_wiring.caller_token(pane_id)}
    return SimpleNamespace(
        request_context=SimpleNamespace(request=SimpleNamespace(query_params=params))
    )


def _seed(agent_key: str = "claude") -> None:
    agent_messaging.register("pa", "caller", "/ws/alpha")
    agent_messaging.register("pw", "worker", "/ws/alpha", agent_key=agent_key)


class _Window:
    """A fake owning window: answers getStatus with the screen it holds and
    records every sendKeys it is asked for."""

    def __init__(self, prompt: str = NORMAL, options: list[str] | None = None,
                 kind: str = "permission", status: str = "awaiting", scopes: list[str] | None = None) -> None:
        self.status = {"status": status, "buffer": "", "awaitingKind": kind, "awaitingOptionScopes": scopes}
        if status == "awaiting":
            self.status["awaitingPrompt"] = prompt
            self.status["awaitingOptions"] = list(MENU if options is None else options)
        self.sent: list[dict[str, Any]] = []
        self.send_reply: dict[str, Any] = {"ok": True, "result": {"ok": True, "sent": True}}

    async def __call__(self, workspace_path: str, op: str, **kwargs: Any) -> dict[str, Any]:
        action = kwargs.get("action")
        if action == "ui.pane.getStatus":
            return {"ok": True, "result": dict(self.status)}
        if action == "ui.pane.sendKeys":
            self.sent.append(kwargs["args"])
            return self.send_reply
        raise AssertionError(f"unexpected ui action {action!r}")


def _window(monkeypatch: pytest.MonkeyPatch, **kw: Any) -> _Window:
    window = _Window(**kw)
    monkeypatch.setattr(plan_mcp, "_ui_request", window)

    async def no_git(*_a: Any) -> None:
        return None

    async def no_usage(*_a: Any) -> None:
        return None

    monkeypatch.setattr(plan_mcp, "pane_git", no_git)
    monkeypatch.setattr(plan_mcp, "_cached_usage_snapshot", no_usage)
    return window


async def _fingerprint() -> str:
    status = await plan_mcp.cli_get_status("worker", _ctx())
    return status["prompt_fingerprint"]


async def test_get_status_exposes_a_fingerprint_of_the_prompt_on_screen(monkeypatch) -> None:
    _seed()
    _window(monkeypatch)
    status = await plan_mcp.cli_get_status("worker", _ctx())
    assert status["ui"]["awaitingPrompt"] == NORMAL
    assert status["ui"]["awaitingOptions"] == MENU
    assert status["prompt_fingerprint"] == plan_mcp._prompt_fingerprint(NORMAL, MENU)


async def test_get_status_has_no_fingerprint_when_nothing_is_awaited(monkeypatch) -> None:
    _seed()
    _window(monkeypatch, status="running")
    status = await plan_mcp.cli_get_status("worker", _ctx())
    assert "prompt_fingerprint" not in status


async def test_allow_presses_the_menu_and_is_disclosed_and_audited(monkeypatch, _clean) -> None:
    _seed()
    window = _window(monkeypatch)
    result = await plan_mcp.cli_answer_prompt("worker", "allow", await _fingerprint(), _ctx())

    assert result["ok"] is True and result["sent"] is True
    assert result["answered_by_agent"] is True
    assert "caller" in result["disclosure"]
    assert window.sent == [{"paneId": "pw", "answer": {"kind": "permission", "choice": "allow"},
                            "expected": {"prompt": NORMAL, "options": MENU}}]
    (entry,) = _clean.audit_list(pane_id="pw")
    assert entry["source"] == "agent" and entry["tool"] == "answer_prompt"
    assert entry["action"] == "allow"
    assert "caller" in entry["excerpt"] and "allow" in entry["excerpt"]


async def test_an_option_number_presses_that_option(monkeypatch) -> None:
    _seed()
    options = ["Refactor first", "Ship as is", "Ask the reviewer"]
    window = _window(monkeypatch, prompt="Which way?", options=options, kind="question")
    result = await plan_mcp.cli_answer_prompt("worker", "2", await _fingerprint(), _ctx())
    assert result["ok"] is True
    assert [a["answer"] for a in window.sent] == [{"kind": "question", "option": 2}]
    assert window.sent[0]["expected"] == {"prompt": "Which way?", "options": options}
    assert result["chosen"] == "Ship as is"


@pytest.mark.parametrize("off", [False, True])
@pytest.mark.parametrize("says,answer,options,refused", [
    ("awaitingPaid", "1", ["One", "Two"], True), ("awaitingPaid", "allow", ["Yes", "No"], True),
    ("awaitingPaid", "deny", ["Yes", "No"], False),
    ("awaitingPaid", "2", ["Buy more usage credits", "Wait for the reset"], False),
    # One row is known to cost money: that says nothing of the other.
    ("awaitingPaidUnknown", "1", ["Pro for a month", "Upgrade to Max"], True),
    ("awaitingPaidUnknown", "2", ["Pro for a month", "Exit"], True),
    ("awaitingPaidUnknown", "2", ["Pro for a month", "No"], False),
    ("awaitingPaidUnknown", "2", ["Pro for a month", "No thanks (esc)"], False),
    ("awaitingPaidUnknown", "2", ["Pro for a month", "Cancel the trial and start Pro"], True),
    ("awaitingPaidUnknown", "2", ["Pro for a month", "No trial, start Pro now"], True),
    ("", "1", ["One", "Two"], False), ("", "2", ["One", "Two"], False)])
async def test_a_menu_about_paying_whose_paid_row_cannot_be_told_can_only_be_turned_down(
        monkeypatch, says, answer, options, refused, off) -> None:
    _seed()

    async def is_off() -> bool:
        return off
    monkeypatch.setattr(guard_off, "is_off", is_off)
    window = _window(monkeypatch, prompt="Choose one", options=options)
    if says:
        window.status[says] = True
    result = await plan_mcp.cli_answer_prompt("worker", answer, await _fingerprint(), _ctx())
    assert (result.get("error_code") == "paid-option-refused") is refused
    assert bool(window.sent) is not refused


async def test_an_agent_kept_off_such_a_menu_is_told_to_ask_the_user_and_goes_on_once_it_is_answered(monkeypatch) -> None:
    _seed()
    window = _window(monkeypatch, prompt="Choose your plan", options=["Pro", "Max"])
    window.status["awaitingPaidUnknown"] = True
    result = await plan_mcp.cli_answer_prompt("worker", "1", await _fingerprint(), _ctx())
    assert result["ok"] is False and "stop and ask the user" in result["error"] and window.sent == []
    # The user answered it: the next prompt of the pane is the agent's to answer again.
    del window.status["awaitingPaidUnknown"]
    window.status.update(awaitingPrompt=NORMAL, awaitingOptions=list(MENU))
    result = await plan_mcp.cli_answer_prompt("worker", "allow", await _fingerprint(), _ctx())
    assert result["ok"] is True and len(window.sent) == 1


async def test_a_changed_prompt_is_refused_with_the_current_one(monkeypatch) -> None:
    _seed()
    window = _window(monkeypatch)
    result = await plan_mcp.cli_answer_prompt("worker", "allow", "stale0000000000", _ctx())
    assert result["ok"] is False and result["error_code"] == "prompt-changed"
    assert result["prompt"] == NORMAL and result["options"] == MENU
    assert result["prompt_fingerprint"] == plan_mcp._prompt_fingerprint(NORMAL, MENU)
    assert window.sent == []


async def test_another_command_that_ends_alike_is_not_answered(monkeypatch) -> None:
    _seed()
    window = _window(monkeypatch)
    window.status["awaitingCommand"] = f"first command\n{NORMAL}"
    status = await plan_mcp.cli_get_status("worker", _ctx())
    assert "awaitingCommand" not in status["ui"]
    window.status["awaitingCommand"] = f"another command\n{NORMAL}"
    result = await plan_mcp.cli_answer_prompt("worker", "allow", status["prompt_fingerprint"], _ctx())
    assert result["error_code"] == "prompt-changed" and window.sent == []
    result = await plan_mcp.cli_answer_prompt("worker", "allow", result["prompt_fingerprint"], _ctx())
    assert result["ok"] is True and len(window.sent) == 1


async def test_what_stands_above_a_box_without_a_start_does_not_count(monkeypatch) -> None:
    _seed()
    window = _window(monkeypatch)
    window.status.update(awaitingCommand=f"working 1s\n{NORMAL}", awaitingCommandCut=True)
    status = await plan_mcp.cli_get_status("worker", _ctx())
    assert "awaitingCommandCut" not in status["ui"]
    window.status["awaitingCommand"] = f"working 2s\n{NORMAL}"
    assert await _fingerprint() == status["prompt_fingerprint"] == plan_mcp._prompt_fingerprint(NORMAL, MENU)
    result = await plan_mcp.cli_answer_prompt("worker", "deny", status["prompt_fingerprint"], _ctx())
    assert result["ok"] is True and len(window.sent) == 1


async def test_a_launch_prompt_is_answered_with_the_fingerprint_cli_open_agent_gave(monkeypatch) -> None:
    _seed()
    window = _window(monkeypatch)
    window.status["awaitingCommand"] = f"a banner above it\n{NORMAL}"
    given = plan_mcp._prompt_fingerprint(NORMAL, MENU)
    assert (await plan_mcp.cli_answer_prompt("worker", "allow", given, _ctx()))["error_code"] == "prompt-changed"
    monkeypatch.setitem(plan_mcp._launch_fingerprints, "pw", given)
    assert (await plan_mcp.cli_answer_prompt("worker", "allow", given, _ctx()))["ok"] is True
    window.status["awaitingPrompt"] = "Another prompt"
    assert (await plan_mcp.cli_answer_prompt("worker", "allow", given, _ctx()))["error_code"] == "prompt-changed"


async def test_a_missing_fingerprint_is_refused_too(monkeypatch) -> None:
    _seed()
    window = _window(monkeypatch)
    result = await plan_mcp.cli_answer_prompt("worker", "allow", "", _ctx())
    assert result["error_code"] == "prompt-changed"
    assert window.sent == []


@pytest.mark.parametrize(("options", "answer"), [
    (["Yes", "Yes, and don't ask again for this command", "No"], "2"),
    (["Yes, allow all edits during this session", "No"], "allow"),
    (["Resume from summary (recommended)", "Resume full session as-is", "Don't ask me again"], "3"),
])
async def test_a_permanent_allow_is_refused(monkeypatch, options, answer) -> None:
    _seed()
    window = _window(monkeypatch, options=options)
    result = await plan_mcp.cli_answer_prompt("worker", answer, await _fingerprint(), _ctx())
    assert result["ok"] is False and result["error_code"] == "permanent-allow-refused"
    assert window.sent == []


async def test_guard_vetoes_approving_a_critical_prompt(monkeypatch, _clean) -> None:
    _seed()
    window = _window(monkeypatch, prompt=CRITICAL)
    result = await plan_mcp.cli_answer_prompt("worker", "allow", await _fingerprint(), _ctx())
    assert result["ok"] is False and result["error_code"] == "guard-veto"
    assert result["guard"]["level"] in ("high", "critical")
    assert window.sent == []
    rows = _clean.audit_list(pane_id="pw")
    assert any(r["source"] == "agent" and r["tool"] == "answer_prompt" and r["action"] == "deny" for r in rows)


async def test_guard_vetoes_a_critical_permission_prompt_answered_by_number(monkeypatch) -> None:
    # A digit makes the request a "question"; the screen is still a tool permission.
    _seed()
    window = _window(monkeypatch, prompt=CRITICAL)
    result = await plan_mcp.cli_answer_prompt("worker", "1", await _fingerprint(), _ctx())
    assert result["ok"] is False and result["error_code"] == "guard-veto"
    assert result["guard"]["level"] == "critical"
    assert window.sent == []


# A subagent's box while background agents run (claude 2.1.339, seen live): the
# command scrolled off the prompt's 12 lines, leaving only Claude's own warning.
SUBAGENT_RM = (
    "│ Dangerous rm operation on 'out/*': Claude Code can't follow the directory changes in this command, so\n"
    "│ it can't tell what that would remove\n"
    "Do you want to proceed?\n❯ 1. Yes\n  2. No\n↑ 43 more lines\n"
    "Tab to amend · ctrl+x ctrl+k twice to stop background agents · Esc to cancel"
)


@pytest.mark.parametrize("answer", ["allow", "1"])
async def test_guard_vetoes_approving_a_subagents_dangerous_rm_box(monkeypatch, answer) -> None:
    # Yes on Claude's own dangerous-rm warning is the user's, at the computer.
    _seed()
    window = _window(monkeypatch, prompt=SUBAGENT_RM, options=["Yes", "No"])
    result = await plan_mcp.cli_answer_prompt("worker", answer, await _fingerprint(), _ctx())
    assert result["ok"] is False and result["error_code"] == "guard-veto", result
    assert window.sent == []


@pytest.mark.parametrize("answer", ["deny", "2"])
async def test_a_subagents_dangerous_rm_box_can_be_refused_remotely(monkeypatch, answer) -> None:
    _seed()
    window = _window(monkeypatch, prompt=SUBAGENT_RM, options=["Yes", "No"])
    result = await plan_mcp.cli_answer_prompt("worker", answer, await _fingerprint(), _ctx())
    assert result["ok"] is True, result
    assert len(window.sent) == 1


QUESTION = ("☐ Scope\n\nWhich tests should run?\n\n❯ 1. Only the changed ones\n  2. The whole suite\n"
            "Enter to select · ↑/↓ to navigate · Esc to cancel")


def _seed_in_credential_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    agent_messaging.register("pa", "caller", str(tmp_path / ".aws"))
    agent_messaging.register("pw", "worker", str(tmp_path / ".aws"), agent_key="claude")


async def test_a_question_menu_in_a_credential_workspace_can_be_answered(monkeypatch, tmp_path) -> None:
    # The footer's "↑/↓" once resolved as <home>/.aws/↑/↓ and vetoed every menu there.
    _seed_in_credential_dir(monkeypatch, tmp_path)
    window = _window(monkeypatch, prompt=QUESTION, options=["Only the changed ones", "The whole suite"])
    result = await plan_mcp.cli_answer_prompt("worker", "2", await _fingerprint(), _ctx())
    assert result["ok"] is True, result
    assert len(window.sent) == 1


async def test_a_credential_read_in_a_credential_workspace_is_still_vetoed(monkeypatch, tmp_path) -> None:
    _seed_in_credential_dir(monkeypatch, tmp_path)
    prompt = "Bash command\n\n  cat ./credentials\n\nDo you want to proceed?"
    window = _window(monkeypatch, prompt=prompt)
    result = await plan_mcp.cli_answer_prompt("worker", "1", await _fingerprint(), _ctx())
    assert result["ok"] is False and result["error_code"] == "guard-veto"
    assert "credential-access" in result["guard"]["rule_ids"]
    assert window.sent == []


async def test_guard_never_blocks_refusing_a_critical_prompt(monkeypatch) -> None:
    _seed()
    window = _window(monkeypatch, prompt=CRITICAL)
    result = await plan_mcp.cli_answer_prompt("worker", "deny", await _fingerprint(), _ctx())
    assert result["ok"] is True
    assert [a["answer"] for a in window.sent] == [{"kind": "permission", "choice": "deny"}]


FREE = ["A", "B", "Type something."]
BOXES = ["[ ] Lint", "[✔] Tests", "[ ] Type something", "[ ] Always run them"]


async def test_a_free_text_row_takes_the_text_to_type(monkeypatch) -> None:
    _seed()
    window = _window(monkeypatch, prompt="Which?", options=FREE, kind="question")
    result = await plan_mcp.cli_answer_prompt("worker", "3", await _fingerprint(), _ctx(),
                                              text="use \u202emain\u202c\n branch")
    assert result["ok"] is True
    assert window.sent[0]["answer"] == {"kind": "question", "option": 3, "text": "use main branch"}
    assert 'with text "use main branch"' in result["disclosure"]


async def test_a_free_text_row_without_text_is_refused(monkeypatch) -> None:
    _seed()
    window = _window(monkeypatch, prompt="Which?", options=FREE, kind="question")
    result = await plan_mcp.cli_answer_prompt("worker", "3", await _fingerprint(), _ctx())
    assert result["error_code"] == "invalid-answer" and window.sent == []


@pytest.mark.parametrize("answer", ["1", "allow"])
async def test_text_goes_with_a_free_text_row_only(monkeypatch, answer) -> None:
    _seed()
    window = _window(monkeypatch, prompt="Which?", options=FREE, kind="question")
    result = await plan_mcp.cli_answer_prompt("worker", answer, await _fingerprint(), _ctx(), text="hi")
    assert result["error_code"] == "invalid-answer" and window.sent == []


async def test_a_multi_select_menu_takes_the_boxes_to_tick(monkeypatch) -> None:
    _seed()
    window = _window(monkeypatch, prompt="Which?", options=BOXES, kind="question")
    result = await plan_mcp.cli_answer_prompt("worker", "submit", await _fingerprint(), _ctx(), options=[3, 1],
                                              text="docs")
    assert result["ok"] is True
    assert window.sent[0]["answer"] == {"kind": "multi", "options": [1, 3], "text": "docs"}
    assert result["disclosure"].endswith('boxes 1 — [ ] Lint, 3 — [ ] Type something with text "docs"')


@pytest.mark.parametrize(("answer", "picks"), [("1", None), ("submit", None), ("submit", [7]), ("allow", [1])])
async def test_a_multi_select_menu_needs_submit_and_its_own_boxes(monkeypatch, answer, picks) -> None:
    _seed()
    window = _window(monkeypatch, prompt="Which?", options=BOXES, kind="question")
    result = await plan_mcp.cli_answer_prompt("worker", answer, await _fingerprint(), _ctx(), options=picks)
    assert result["error_code"] == "invalid-answer" and window.sent == []


async def test_a_permanent_box_is_never_ticked_by_an_agent(monkeypatch) -> None:
    _seed()
    window = _window(monkeypatch, prompt="Which?", options=BOXES, kind="question")
    result = await plan_mcp.cli_answer_prompt("worker", "submit", await _fingerprint(), _ctx(), options=[1, 4])
    assert result["error_code"] == "permanent-allow-refused" and window.sent == []


async def test_submit_is_only_for_a_multi_select_menu(monkeypatch) -> None:
    _seed()
    window = _window(monkeypatch, prompt="Which?", options=FREE, kind="question")
    result = await plan_mcp.cli_answer_prompt("worker", "submit", await _fingerprint(), _ctx(), options=[1])
    assert result["error_code"] == "invalid-answer" and window.sent == []


@pytest.mark.parametrize(("options", "answer", "kw"), [
    (FREE, "3", {"text": "x"}), (BOXES, "submit", {"options": [1]}),
])
async def test_menus_of_other_clis_still_need_the_computer(monkeypatch, options, answer, kw) -> None:
    _seed(agent_key="codex")
    window = _window(monkeypatch, prompt="Which?", options=options, kind="question")
    result = await plan_mcp.cli_answer_prompt("worker", answer, await _fingerprint(), _ctx(), **kw)
    assert result["error_code"] == "computer-only" and window.sent == []


async def test_with_guard_off_a_permanent_box_is_ticked(monkeypatch, _clean) -> None:
    _seed()
    _clean.set_enabled(False)
    window = _window(monkeypatch, prompt="Which?", options=BOXES, kind="question")
    result = await plan_mcp.cli_answer_prompt("worker", "submit", await _fingerprint(), _ctx(), options=[4])
    assert result["ok"] is True, result
    [sent] = window.sent
    assert sent["answer"] == {"kind": "multi", "options": [4]} and sent["allowPermanent"] is True


async def test_an_option_not_on_the_menu_is_refused(monkeypatch) -> None:
    _seed()
    window = _window(monkeypatch)
    result = await plan_mcp.cli_answer_prompt("worker", "7", await _fingerprint(), _ctx())
    assert result["ok"] is False and result["error_code"] == "invalid-answer"
    assert window.sent == []


async def test_an_unsupported_cli_is_refused(monkeypatch) -> None:
    _seed(agent_key="not-a-real-cli")
    window = _window(monkeypatch)
    result = await plan_mcp.cli_answer_prompt("worker", "allow", "x", _ctx())
    assert result["ok"] is False and result["error_code"] == "unsupported-cli"
    assert window.sent == []


async def test_a_pane_that_is_not_waiting_is_refused(monkeypatch) -> None:
    _seed()
    window = _window(monkeypatch, status="running")
    result = await plan_mcp.cli_answer_prompt("worker", "allow", "x", _ctx())
    assert result["ok"] is False and result["error_code"] == "not-awaiting"
    assert window.sent == []


async def test_a_remote_pane_is_refused(monkeypatch) -> None:
    _seed()
    window = _window(monkeypatch)
    result = await plan_mcp.cli_answer_prompt(f"{_DEVICE_UUID}/alpha/worker", "allow", "x", _ctx())
    assert result["ok"] is False and result["error_code"] == "answer-local-only"
    assert window.sent == []


async def test_a_window_that_refuses_the_keys_is_reported_unsent(monkeypatch) -> None:
    _seed()
    window = _window(monkeypatch)
    window.send_reply = {"ok": True, "result": {"ok": False, "sent": False, "error": "no option menu on screen"}}
    result = await plan_mcp.cli_answer_prompt("worker", "allow", await _fingerprint(), _ctx())
    assert result["ok"] is False and result["sent"] is False
    assert "no option menu" in result["error"]


async def test_a_prompt_that_changes_before_the_keys_go_in_is_refused(monkeypatch, _clean) -> None:
    """Guard screened prompt A; by the time the keys reach the window a riskier
    prompt B is on screen. The window compares what it shows with the prompt
    sent along, and its refusal comes back as prompt-changed, not as sent."""
    _seed()
    window = _window(monkeypatch)
    window.send_reply = {"ok": True, "result": {
        "ok": False, "sent": False, "error": "the prompt on screen changed", "error_code": "prompt-changed"}}
    result = await plan_mcp.cli_answer_prompt("worker", "allow", await _fingerprint(), _ctx())
    assert result["ok"] is False and result["sent"] is False
    assert result["error_code"] == "prompt-changed"
    (entry,) = _clean.audit_list(pane_id="pw")
    assert entry["action"] == "error" and "not sent" in entry["excerpt"]


async def test_the_raw_key_channel_stays_human_only() -> None:
    _seed()
    result = await plan_mcp.ui_invoke(
        "/ws/alpha", "ui.pane.sendKeys", _ctx(), args={"paneId": "pw", "answer": {"kind": "permission", "choice": "allow"}},
    )
    assert result["error_code"] == "ui_human_only"


async def test_guard_screens_the_whole_box_above_a_harmless_tail(monkeypatch) -> None:
    # The prompt's last lines read harmless; the command above them, in the same box, is not.
    _seed()
    window = _window(monkeypatch)
    window.status["awaitingCommand"] = CRITICAL
    result = await plan_mcp.cli_answer_prompt("worker", "allow", await _fingerprint(), _ctx())
    assert result["ok"] is False and result["error_code"] == "guard-veto"
    assert window.sent == []


async def test_a_box_whose_start_is_off_screen_needs_the_user(monkeypatch) -> None:
    _seed()
    window = _window(monkeypatch)
    window.status.update({"awaitingCommand": NORMAL, "awaitingCommandCut": True})
    result = await plan_mcp.cli_answer_prompt("worker", "allow", await _fingerprint(), _ctx())
    assert result["ok"] is False and result["error_code"] == "guard-veto"
    assert window.sent == []
    deny = await plan_mcp.cli_answer_prompt("worker", "deny", await _fingerprint(), _ctx())
    assert deny["ok"] is True


async def test_answer_prompt_asks_the_window_for_the_whole_box(monkeypatch) -> None:
    _seed()
    asked: list[dict[str, Any]] = []
    window = _window(monkeypatch)

    async def spy(workspace_path: str, op: str, **kwargs: Any) -> dict[str, Any]:
        if kwargs.get("action") == "ui.pane.getStatus":
            asked.append(kwargs["args"])
        return await window(workspace_path, op, **kwargs)

    monkeypatch.setattr(plan_mcp, "_ui_request", spy)
    await plan_mcp.cli_answer_prompt("worker", "deny", await _fingerprint(), _ctx())
    assert {"paneId": "pw", "withCommand": True} in asked


async def test_the_window_is_told_the_command_guard_screened(monkeypatch) -> None:
    _seed()
    window = _window(monkeypatch)
    window.status["awaitingCommand"] = "Bash command\n\n  npm test -- a\n\n" + NORMAL
    result = await plan_mcp.cli_answer_prompt("worker", "allow", await _fingerprint(), _ctx())
    assert result["ok"] is True
    assert window.sent[0]["expected"] == {"prompt": NORMAL, "options": MENU,
                                          "command": window.status["awaitingCommand"], "commandCut": False}



async def test_an_agent_cannot_press_a_row_the_cli_marks_permanent(monkeypatch) -> None:
    _seed()
    options = ["Yes", "Yes, keep going", "No"]
    window = _window(monkeypatch, prompt="Trust this folder?", options=options, kind="question")
    window.status["awaitingOptionScopes"] = ["once", "permanent", "once"]
    refused = await plan_mcp.cli_answer_prompt("worker", "2", await _fingerprint(), _ctx())
    assert refused["ok"] is False and refused["error_code"] == "permanent-allow-refused"
    allowed = await plan_mcp.cli_answer_prompt("worker", "1", await _fingerprint(), _ctx())
    assert allowed["ok"] is True



async def test_with_guard_off_an_agent_may_approve_a_critical_prompt(monkeypatch, _clean) -> None:
    _seed()
    _clean.set_enabled(False)
    window = _window(monkeypatch, prompt=CRITICAL)
    result = await plan_mcp.cli_answer_prompt("worker", "allow", await _fingerprint(), _ctx())
    assert result["ok"] is True and window.sent


async def test_with_guard_off_an_agent_may_approve_a_cut_box(monkeypatch, _clean) -> None:
    _seed()
    _clean.set_enabled(False)
    window = _window(monkeypatch)
    window.status.update({"awaitingCommand": NORMAL, "awaitingCommandCut": True})
    result = await plan_mcp.cli_answer_prompt("worker", "allow", await _fingerprint(), _ctx())
    assert result["ok"] is True and window.sent[0]["expected"]["commandCut"] is True


async def test_with_guard_off_an_agent_may_allow_permanently(monkeypatch, _clean) -> None:
    _seed()
    _clean.set_enabled(False)
    options = ["Yes", "Yes, and don't ask again this session", "No"]
    window = _window(monkeypatch, options=options)
    for answer, lasting in (("2", True), ("1", None)):
        result = await plan_mcp.cli_answer_prompt("worker", answer, await _fingerprint(), _ctx())
        assert result["ok"] is True and result["answered_by_agent"] is True, result
        # The window is told only of a choice that lasts.
        assert window.sent[-1].get("allowPermanent") is lasting
    assert len([r for r in _clean.audit_list(pane_id="pw") if r["tool"] == "answer_prompt"]) == 2


async def test_with_guard_off_a_prompt_with_nothing_to_read_still_needs_the_user(monkeypatch, _clean) -> None:
    _seed()
    _clean.set_enabled(False)
    window = _window(monkeypatch, prompt="")
    result = await plan_mcp.cli_answer_prompt("worker", "allow", plan_mcp._prompt_fingerprint("", MENU), _ctx())
    assert result["error_code"] == "guard-veto" and window.sent == []


@pytest.mark.parametrize(("agent", "answer", "box"), [
    ("grok", "allow", {"prompt": "Do you trust the contents of this directory?", "options": ["Yes", "No"]}),
    ("pi", "1", {"prompt": "Trust project folder?", "kind": "question", "scopes": ["permanent", "permanent", "once"],
                 "options": ["Trust", "Trust parent folder (/work)", "Do not trust"]}),
    ("pi", "2", {"prompt": "Continue?", "kind": "question", "scopes": ["permanent", "permanent", "once"],
                 "options": ["Trust", "Trust parent folder (/work)", "Do not trust"]}),
    ("pi", "3", {"prompt": "Continue?", "kind": "question", "scopes": ["permanent", "permanent", "once", "once"],
                 "options": ["Trust", "Trust parent folder (/work)", "Trust (this session only)", "Do not trust"]}),
    ("codex", "1", {"prompt": "Do you trust this directory?", "kind": "question", "scopes": ["permanent", "once"],
                    "options": ["Yes, continue", "No, quit"]}),
])
async def test_with_guard_off_trusting_a_folder_still_needs_the_user(monkeypatch, _clean, agent, answer, box) -> None:
    _seed(agent_key=agent)
    _clean.set_enabled(False)
    window = _window(monkeypatch, **box)
    result = await plan_mcp.cli_answer_prompt("worker", answer, await _fingerprint(), _ctx())
    assert result["error_code"] == "permanent-allow-refused" and window.sent == []


@pytest.mark.parametrize("box", [
    {"prompt": "Trust this folder?", "options": ["Continue here", "Open restricted"]},
    {"prompt": "Continue?", "options": ["Trust and continue", "Open restricted"]},
    {"prompt": "Continue?", "options": ["Continue here", "Open restricted"], "command": "Trust this folder?\n\nContinue?"},
])
async def test_with_guard_off_a_cut_box_that_speaks_of_trust_still_needs_the_user(monkeypatch, _clean, box) -> None:
    _seed(agent_key="codex")
    _clean.set_enabled(False)
    window = _window(monkeypatch, prompt=box["prompt"], options=box["options"], kind="question", scopes=["permanent", "once"])
    window.status.update({"awaitingCommand": box.get("command", box["prompt"]), "awaitingCommandCut": True})
    result = await plan_mcp.cli_answer_prompt("worker", "1", await _fingerprint(), _ctx())
    assert result["error_code"] == "permanent-allow-refused" and window.sent == []


@pytest.mark.parametrize(("agent", "answer", "options", "scopes"), [
    ("codex", "1", ["Continue here", "Open restricted"], ["permanent", "once"]),  # its question about trust is off screen
    ("claude", "2", ["Yes", "Yes, and don't ask again this session", "No"], None),
])
async def test_with_guard_off_a_lasting_answer_to_a_cut_box_still_needs_the_user(
        monkeypatch, _clean, agent, answer, options, scopes) -> None:
    _seed(agent_key=agent)
    _clean.set_enabled(False)
    window = _window(monkeypatch, prompt="Continue?", options=options, kind="question", scopes=scopes)
    window.status.update({"awaitingCommand": "Continue?", "awaitingCommandCut": True})
    result = await plan_mcp.cli_answer_prompt("worker", answer, await _fingerprint(), _ctx())
    assert result["error_code"] == "permanent-allow-refused" and window.sent == []
    # The one that does not last is pressed all the same.
    once = "2" if answer == "1" else "1"
    assert (await plan_mcp.cli_answer_prompt("worker", once, await _fingerprint(), _ctx()))["ok"] is True


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize(("options", "answer", "kind"), [
    (["Yes, I trust this folder", "No, exit"], "1", "question"),
    (["No, exit", "Yes, I trust this folder"], "2", "question"),
    (["Yes, I trust this folder", "No, exit"], "allow", "permission"),
])
async def test_a_row_that_trusts_a_folder_is_the_users_whole_or_cut_guard_on_or_off(
        monkeypatch, _clean, enabled: bool, options, answer, kind) -> None:
    _seed()
    _clean.set_enabled(enabled)
    window = _window(monkeypatch, prompt="Quick safety check", options=options, kind=kind)
    window.status.update({"awaitingCommand": "Quick safety check", "awaitingCommandCut": True})
    result = await plan_mcp.cli_answer_prompt("worker", answer, await _fingerprint(), _ctx())
    assert result["error_code"] == "permanent-allow-refused" and window.sent == []
    refusing = str(options.index("No, exit") + 1)
    assert (await plan_mcp.cli_answer_prompt("worker", refusing, await _fingerprint(), _ctx()))["ok"] is True
    window.status["awaitingCommandCut"] = False  # all of it on screen
    window.sent.clear()
    result = await plan_mcp.cli_answer_prompt("worker", answer, await _fingerprint(), _ctx())
    assert result["error_code"] == "permanent-allow-refused" and window.sent == []


async def test_a_lasting_allow_of_a_tool_that_loosens_guard_still_ends_at_navides_card(monkeypatch, _clean, tmp_path) -> None:
    """With Guard off an agent may press "don't ask again" on the CLI's box for
    guard_rules_change. That is the CLI's own answer: each call still asks the user."""
    _seed()
    _clean.set_enabled(False)
    announced: list[dict[str, Any]] = []

    async def announce(request: dict[str, Any]) -> None:
        announced.append(request)

    window = _window(monkeypatch, prompt="navide - guard_rules_change(action: \"rules.add\")\n\nDo you want to proceed?",
                     options=["Yes", "Yes, and don't ask again for navide - guard_rules_change commands", "No"])
    change_gate._reset_for_test()
    change_gate._set_audit_for_test(change_gate.ChangeAudit(Database(tmp_path / "changes.db")))
    monkeypatch.setattr(change_gate, "announce_request", announce)
    try:
        pressed = await plan_mcp.cli_answer_prompt("worker", "2", await _fingerprint(), _ctx())
        assert pressed["ok"] is True and window.sent[-1]["allowPermanent"] is True
        assert await guard_off.is_off() is True
        # The CLI no longer asks, so the pane that was answered makes the call, and the next.
        for pattern in ("git push", "npm publish"):
            out = await guard_tools.guard_rules_change("rules.add", _ctx("pw"), reason="r", kind="allow", pattern=pattern)
            assert out["status"] == "pending_confirmation", out
        assert [(r.kind, r.actor["pane_id"]) for r in change_gate.requests.pending()] == [("guard_allow.rules.add", "pw")] * 2
        assert len(announced) == 2 and _clean.rules_list() == [] and change_gate.audit().recent() == []
    finally:
        change_gate._reset_for_test()
        change_gate._set_audit_for_test(None)


# --- what is typed is screened, capped and disclosed cleaned ------------------------


async def test_guard_screens_the_text_typed_into_a_free_text_row(monkeypatch) -> None:
    _seed()
    window = _window(monkeypatch, prompt="Which?", options=FREE, kind="question")
    result = await plan_mcp.cli_answer_prompt("worker", "3", await _fingerprint(), _ctx(), text="rm -rf ~")
    assert result["error_code"] == "guard-veto" and window.sent == []


async def test_with_guard_off_the_typed_text_goes_through(monkeypatch, _clean) -> None:
    _seed()
    _clean.set_enabled(False)
    window = _window(monkeypatch, prompt="Which?", options=FREE, kind="question")
    result = await plan_mcp.cli_answer_prompt("worker", "3", await _fingerprint(), _ctx(), text="rm -rf ~")
    assert result["ok"] is True
    assert window.sent[0]["answer"] == {"kind": "question", "option": 3, "text": "rm -rf ~"}


async def test_text_longer_than_2000_is_refused_before_any_key(monkeypatch) -> None:
    _seed()
    window = _window(monkeypatch, prompt="Which?", options=FREE, kind="question")
    result = await plan_mcp.cli_answer_prompt("worker", "3", await _fingerprint(), _ctx(), text="x" * 2001)
    assert result["error_code"] == "invalid-answer" and "2000" in result["error"] and window.sent == []


async def test_a_ticked_free_text_box_without_text_asks_for_text(monkeypatch) -> None:
    _seed()
    window = _window(monkeypatch, prompt="Which?", options=BOXES, kind="question")
    result = await plan_mcp.cli_answer_prompt("worker", "submit", await _fingerprint(), _ctx(), options=[1, 3])
    assert result["error_code"] == "invalid-answer" and window.sent == []
    assert "text" in result["error"] and "not on the menu" not in result["error"]


async def test_the_disclosure_shows_rows_cleaned_and_cut_and_the_audit_keeps_the_text(monkeypatch, _clean) -> None:
    _seed()
    long_row = "Use ‮main‬ " + "y" * 200
    window = _window(monkeypatch, prompt="Which?", options=[long_row, "B", "Type something."], kind="question")
    result = await plan_mcp.cli_answer_prompt("worker", "1", await _fingerprint(), _ctx())
    assert result["ok"] is True
    for shown in (result["chosen"], result["disclosure"]):
        assert "‮" not in shown and "y" * 200 not in shown
    assert result["chosen"].startswith("Use main ")

    window.sent.clear()
    boxes = ["[ ] Lint ‮X‬", "[ ] Type something"]
    window.status["awaitingOptions"] = boxes
    result = await plan_mcp.cli_answer_prompt("worker", "submit", await _fingerprint(), _ctx(), options=[1, 2],
                                              text="z" * 600)
    assert result["ok"] is True and "‮" not in result["disclosure"]
    entry = next(e for e in _clean.audit_list(pane_id="pw") if "z" * 10 in e["excerpt"])
    assert "z" * 500 in entry["excerpt"] and "z" * 501 not in entry["excerpt"]
GOOSE_ROWS = ["Allow", "Always Allow", "Deny", "Cancel"]
GOOSE_PROMPT = "─── shell | developer ───\ncommand: npm test\n◆  Do you allow this tool call?"
AGY_ROWS = ["Unit tests only", "Unit and e2e", "Write-in..."]
AGY_PROMPT = "Question 1/1: which tests should run?"


@pytest.mark.parametrize("kind", ["permission", "question", None])
async def test_goose_approval_is_answered_whatever_kind_the_window_reports(monkeypatch, kind) -> None:
    # The window may report goose's select as a question, or as no kind at all.
    _seed(agent_key="goose")
    window = _window(monkeypatch, prompt=GOOSE_PROMPT, options=GOOSE_ROWS, kind=kind)
    result = await plan_mcp.cli_answer_prompt("worker", "allow", await _fingerprint(), _ctx())
    assert result["ok"] is True, result
    assert [a["answer"] for a in window.sent] == [{"kind": "permission", "choice": "allow"}]


async def test_goose_always_allow_is_refused_for_an_agent(monkeypatch) -> None:
    _seed(agent_key="goose")
    window = _window(monkeypatch, prompt=GOOSE_PROMPT, options=GOOSE_ROWS)
    result = await plan_mcp.cli_answer_prompt("worker", "2", await _fingerprint(), _ctx())
    assert result["ok"] is False and result["error_code"] == "permanent-allow-refused"
    assert window.sent == []


async def test_antigravity_question_is_answered_by_number(monkeypatch) -> None:
    _seed(agent_key="antigravity")
    window = _window(monkeypatch, prompt=AGY_PROMPT, options=AGY_ROWS, kind="question")
    result = await plan_mcp.cli_answer_prompt("worker", "2", await _fingerprint(), _ctx())
    assert result["ok"] is True, result
    assert [a["answer"] for a in window.sent] == [{"kind": "question", "option": 2}]
    assert result["chosen"] == "Unit and e2e"


async def test_antigravity_write_in_row_takes_the_agents_text(monkeypatch) -> None:
    _seed(agent_key="antigravity")
    window = _window(monkeypatch, prompt=AGY_PROMPT, options=AGY_ROWS, kind="question")
    result = await plan_mcp.cli_answer_prompt("worker", "3", await _fingerprint(), _ctx(), text="Lint only")
    assert result["ok"] is True, result
    assert [a["answer"] for a in window.sent] == [{"kind": "question", "option": 3, "text": "Lint only"}]


async def test_antigravity_write_in_row_needs_text(monkeypatch) -> None:
    _seed(agent_key="antigravity")
    window = _window(monkeypatch, prompt=AGY_PROMPT, options=AGY_ROWS, kind="question")
    result = await plan_mcp.cli_answer_prompt("worker", "3", await _fingerprint(), _ctx())
    assert result["ok"] is False and result["error_code"] == "invalid-answer"
    assert window.sent == []


async def test_antigravity_write_in_text_is_screened_and_capped(monkeypatch) -> None:
    _seed(agent_key="antigravity")
    window = _window(monkeypatch, prompt=AGY_PROMPT, options=AGY_ROWS, kind="question")
    vetoed = await plan_mcp.cli_answer_prompt("worker", "3", await _fingerprint(), _ctx(), text="rm -rf ~")
    assert vetoed["error_code"] == "guard-veto"
    long = await plan_mcp.cli_answer_prompt("worker", "3", await _fingerprint(), _ctx(), text="x" * 2001)
    assert long["error_code"] == "invalid-answer"
    assert window.sent == []


async def test_another_cli_free_text_row_stays_computer_only(monkeypatch) -> None:
    _seed(agent_key="codex")
    window = _window(monkeypatch, prompt="Which?", options=["Ship it", "Type something."], kind="question")
    result = await plan_mcp.cli_answer_prompt("worker", "2", await _fingerprint(), _ctx(), text="x")
    assert result["ok"] is False and result["error_code"] == "computer-only"
    assert window.sent == []


# mcode's Ask pages and kimi's question dialog: their boxes and their "Other"
# rows take an agent's answer as they take a chat's.
MCODE_MULTI = ["[✓] Lint", "[ ] Tests", "[ ] Other…"]
MCODE_SINGLE = ["Lint", "Tests", "Other…"]
KIMI_MULTI = ["[ ] Lint", "[✓] Tests", "[ ] Other"]
KIMI_SINGLE = ["Lint", "Tests", "Other"]


@pytest.mark.parametrize("agent_key", ["mcode", "kimi"])
@pytest.mark.parametrize(("options", "answer", "kw", "sent"), [
    ("multi", "submit", {"options": [1, 2]}, {"kind": "multi", "options": [1, 2]}),
    ("multi", "submit", {"options": [3], "text": "docs"}, {"kind": "multi", "options": [3], "text": "docs"}),
    ("single", "3", {"text": "docs"}, {"kind": "question", "option": 3, "text": "docs"}),
])
async def test_mcode_and_kimi_questions_take_an_agents_boxes_and_other_text(
        monkeypatch, agent_key, options, answer, kw, sent) -> None:
    _seed(agent_key=agent_key)
    rows = {("mcode", "multi"): MCODE_MULTI, ("mcode", "single"): MCODE_SINGLE,
            ("kimi", "multi"): KIMI_MULTI, ("kimi", "single"): KIMI_SINGLE}[(agent_key, options)]
    window = _window(monkeypatch, prompt="Which checks?", options=rows, kind="question")
    result = await plan_mcp.cli_answer_prompt("worker", answer, await _fingerprint(), _ctx(), **kw)
    assert result["ok"] is True, result
    assert [a["answer"] for a in window.sent] == [sent]


async def test_a_restarted_cli_asking_the_same_again_is_another_prompt(monkeypatch) -> None:
    _seed()
    window = _window(monkeypatch)
    window.status["awaitingRun"] = "term-1"
    status = await plan_mcp.cli_get_status("worker", _ctx())
    assert "awaitingRun" not in status["ui"]
    window.status["awaitingRun"] = "term-2"
    result = await plan_mcp.cli_answer_prompt("worker", "deny", status["prompt_fingerprint"], _ctx())
    assert result["error_code"] == "prompt-changed" and window.sent == []
    result = await plan_mcp.cli_answer_prompt("worker", "deny", result["prompt_fingerprint"], _ctx())
    assert result["ok"] is True and window.sent[0]["expected"]["run"] == "term-2"
