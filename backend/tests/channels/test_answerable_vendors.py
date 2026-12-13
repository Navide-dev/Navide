"""Prompts the chat relay can answer, for vendors whose prompts Navide reads off the screen."""

from agent_team_backend.channels import relay


def test_antigravity_and_goose_prompts_are_answerable() -> None:
    assert {"antigravity", "goose"} <= relay.ANSWERABLE_AGENTS


def test_antigravity_asks_only_through_its_option_list() -> None:
    # A screen without the list holds nothing to answer; goose's select has no numbers.
    assert "antigravity" in relay.MENU_AGENTS
    assert "goose" not in relay.MENU_AGENTS


def test_neither_grants_for_good_on_allow() -> None:
    assert not {"antigravity", "goose"} & relay.PERMANENT_ALLOW_AGENTS


def test_copilot_and_qwen_prompts_are_answerable_numbered_menus() -> None:
    assert {"copilot", "qwen"} <= relay.ANSWERABLE_AGENTS
    assert {"copilot", "qwen"} <= relay.MENU_AGENTS


def test_opencode_and_kilo_prompts_are_answerable_without_numbers() -> None:
    assert {"opencode", "kilo"} <= relay.ANSWERABLE_AGENTS
    assert not {"opencode", "kilo"} & relay.MENU_AGENTS


def test_remembering_a_folder_is_a_permanent_allow() -> None:
    assert relay.is_permanent_allow("Yes, and remember this folder for future sessions")
    assert relay.is_permanent_allow("Always allow in this project")
    assert not relay.is_permanent_allow("Yes, allow once")


GOOSE_ROWS = ["Allow", "Always Allow", "Deny", "Cancel"]


def test_goose_approval_rows_make_a_permission_prompt() -> None:
    # Its first row reads "Allow", not "Yes": still a tool approval, so Guard screens it.
    assert relay.prompt_kind("goose", GOOSE_ROWS) == "permission"


def test_other_menus_keep_the_yes_rule() -> None:
    assert relay.prompt_kind("claude", ["Yes", "No"]) == "permission"
    assert relay.prompt_kind("claude", ["Allow lint", "Skip"]) == "question"
    assert relay.prompt_kind("goose", ["Anthropic", "OpenAI"]) == "question"


def _goose_request(direct: bool) -> relay.RelayRequest:
    request = relay.RelayRequest(
        id="g1", pane_id="p", kind="permission", options=list(GOOSE_ROWS),
        loc=relay.Location("telegram", "bot", "chat"), prompt="Do you allow this tool call?", agent_key="goose",
        scopes=relay.option_scopes(["once", "permanent", "once", "once"], GOOSE_ROWS))
    request.direct = direct
    return request


def test_goose_always_allow_is_a_button_in_a_private_chat_only() -> None:
    private = [data for _, data in relay.buttons_for(_goose_request(direct=True))]
    group = [data for _, data in relay.buttons_for(_goose_request(direct=False))]
    assert private == [f"{relay.CALLBACK_PREFIX}g1:{c}" for c in ("y", "2", "n")]
    assert not any(d.endswith(":2") for d in group)


def test_goose_always_allow_is_refused_unless_permanent_is_ok() -> None:
    request = _goose_request(direct=False)
    assert relay.refuses_permanent(request, "2")
    assert not relay.refuses_permanent(request, "2", permanent_ok=True)
    assert not relay.refuses_permanent(request, "y")
