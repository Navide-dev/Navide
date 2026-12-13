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

