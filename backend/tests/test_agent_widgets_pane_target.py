"""tap {pane: {workspace, paneName}}: the computer builds the navide://pane
route the phones open from its own device id and pane list."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import server_link
from agent_team_backend.agent_widgets import pane_target
from agent_team_backend.agent_widgets.schema import WidgetRefused, check_definition
from agent_team_backend.mcp_server import widget_tools

FIXTURE = Path(__file__).parent / "data" / "widget_fixtures" / "valid" / "build-status.json"
DEVICE = "3f2c8a1e-5b7d-4c9a-8e21-0d4b6f9a7c35"
# The vector the phones test against too (test_agent_widgets_route.py), from its folder name.
ROUTE = "navide://pane/3f2c8a1e-5b7d-4c9a-8e21-0d4b6f9a7c35%00Agent-Team%00%E9%96%8B%E7%99%BC%E6%8C%87%E6%8F%AE"
PANES = [("Agent-Team", "開發指揮"), ("Agent-Team", "審查"), ("Navide-Server", "開發指揮")]


def _definition(tap: Any) -> dict[str, Any]:
    definition = json.loads(FIXTURE.read_text(encoding="utf-8"))
    definition["tap"] = tap
    return definition


def _refused(tap: Any, panes=PANES, device=DEVICE) -> WidgetRefused:
    with pytest.raises(WidgetRefused) as refused:
        pane_target.resolve_tap(_definition(tap), panes, device)
    return refused.value


def test_a_named_pane_becomes_the_route_the_phones_open() -> None:
    definition = _definition({"pane": {"workspace": "Agent-Team", "paneName": "開發指揮"}})
    out = pane_target.resolve_tap(definition, PANES, DEVICE)
    assert out["tap"] == {"route": ROUTE}
    assert definition["tap"] == {"pane": {"workspace": "Agent-Team", "paneName": "開發指揮"}}  # not changed in place
    check_definition(out)


def test_every_byte_but_the_unreserved_ones_is_encoded() -> None:
    out = pane_target.resolve_tap(_definition({"pane": {"workspace": "專案 A/x", "paneName": "a~b.c_d-e"}}),
                                  [("專案 A/x", "a~b.c_d-e")], "dev-1")
    assert out["tap"]["route"] == "navide://pane/dev-1%00%E5%B0%88%E6%A1%88%20A%2Fx%00a~b.c_d-e"
    check_definition(out)


@pytest.mark.parametrize("tap", [{"route": "navide://panes"}, {"route": "nope"}])
def test_a_route_is_left_to_the_format_check(tap: Any) -> None:
    definition = _definition(tap)
    assert pane_target.resolve_tap(definition, PANES, "") is definition


def test_no_tap_is_left_as_it_is() -> None:
    definition = _definition(None)
    del definition["tap"]
    assert pane_target.resolve_tap(definition, PANES, DEVICE) is definition


def test_an_unknown_pane_is_refused_with_the_panes_there_are() -> None:
    refused = _refused({"pane": {"workspace": "Agent-Team", "paneName": "開發"}})
    assert refused.code == "unknown_pane"
    assert refused.to_dict()["panes"] == [
        {"workspace": "Agent-Team", "paneName": "審查"},
        {"workspace": "Agent-Team", "paneName": "開發指揮"},
        {"workspace": "Navide-Server", "paneName": "開發指揮"},
    ]


def test_the_list_is_capped() -> None:
    panes = [("w", f"p{i:03}") for i in range(80)]
    refused = _refused({"pane": {"workspace": "w", "paneName": "x"}}, panes=panes)
    assert len(refused.to_dict()["panes"]) == pane_target.MAX_LISTED


def test_a_full_path_is_not_a_workspace() -> None:
    assert _refused({"pane": {"workspace": "/Users/dev/Agent-Team", "paneName": "開發指揮"}}).code == "unknown_pane"


def test_without_an_authenticated_connection_there_is_no_device() -> None:
    assert _refused({"pane": {"workspace": "Agent-Team", "paneName": "開發指揮"}}, device="").code == "no_device"


@pytest.mark.parametrize("tap", [
    {"pane": {"workspace": "Agent-Team", "paneName": "開發指揮"}, "route": "navide://panes"},
    {"pane": "Agent-Team/開發指揮"},
    {"pane": {"workspace": "Agent-Team"}},
    {"pane": {"workspace": "", "paneName": "開發指揮"}},
    {"pane": {"workspace": "Agent-Team", "paneName": 3}},
    {"pane": {"workspace": "Agent-Team", "paneName": "開發指揮", "deviceId": "x"}},
])
def test_a_malformed_pane_is_a_bad_route(tap: Any) -> None:
    assert _refused(tap).code == "bad_route"


def test_a_pane_name_too_long_for_a_route_is_refused() -> None:
    long = "長" * 120
    out = pane_target.resolve_tap(_definition({"pane": {"workspace": long, "paneName": long}}),
                                  [(long, long)], DEVICE)
    with pytest.raises(WidgetRefused) as refused:
        check_definition(out)
    assert refused.value.code in {"bad_route", "too_large"}


def test_the_device_id_waits_for_authentication(monkeypatch: pytest.MonkeyPatch) -> None:
    link = SimpleNamespace(_device_id="candidate-1", _authenticated=False)
    monkeypatch.setattr(server_link, "_link", link)
    assert server_link.authenticated_device_id() == ""
    link._authenticated = True
    assert server_link.authenticated_device_id() == "candidate-1"
    monkeypatch.setattr(server_link, "_link", None)
    assert server_link.authenticated_device_id() == ""


@pytest.fixture
def published(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    seen: list[Any] = []

    async def publish(definition: Any, agent: str) -> dict[str, Any]:
        seen.append(definition)
        return {"ok": True}

    monkeypatch.setattr(widget_tools, "_agent", lambda ctx: "")
    monkeypatch.setattr(widget_tools.service, "publish", publish)
    monkeypatch.setattr(widget_tools.agent_messaging, "list_panes",
                        lambda: [SimpleNamespace(workspace_label=w, name=p) for w, p in PANES])
    monkeypatch.setattr(widget_tools.server_link, "authenticated_device_id", lambda: DEVICE)

    async def enabled() -> bool:
        return True

    monkeypatch.setattr(widget_tools.service, "publishing_enabled", enabled)
    return seen


async def test_widget_publish_stores_only_the_route(published: list[Any]) -> None:
    out = await widget_tools.widget_publish(_definition({"pane": {"workspace": "Agent-Team", "paneName": "開發指揮"}}),
                                            None)
    assert out == {"ok": True}
    assert published[0]["tap"] == {"route": ROUTE}


async def test_widget_publish_keeps_a_route_as_it_was(published: list[Any]) -> None:
    await widget_tools.widget_publish(_definition({"route": "navide://notifications"}), None)
    assert published[0]["tap"] == {"route": "navide://notifications"}


async def test_widget_publish_answers_an_unknown_pane(published: list[Any]) -> None:
    out = await widget_tools.widget_publish(_definition({"pane": {"workspace": "x", "paneName": "y"}}), None)
    assert out["error_code"] == "unknown_pane" and len(out["panes"]) == 3
    assert published == []


async def test_widget_publish_scans_the_pane_as_written(published: list[Any],
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    token = "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0" * 2
    monkeypatch.setattr(widget_tools.agent_messaging, "list_panes",
                        lambda: [SimpleNamespace(workspace_label="w", name=token)])
    out = await widget_tools.widget_publish(_definition({"pane": {"workspace": "w", "paneName": token}}), None)
    assert out["error_code"] == "secret_found"
    assert token not in json.dumps(out)
    assert published == []


async def test_turned_off_answers_disabled_before_the_pane_is_looked_up(published: list[Any],
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    async def disabled() -> bool:
        return False

    looked_up: list[bool] = []
    monkeypatch.setattr(widget_tools.service, "publishing_enabled", disabled)
    monkeypatch.setattr(widget_tools.agent_messaging, "list_panes", lambda: looked_up.append(True) or [])
    monkeypatch.setattr(widget_tools.server_link, "authenticated_device_id", lambda: "")
    out = await widget_tools.widget_publish(_definition({"pane": {"workspace": "x", "paneName": "y"}}), None)
    assert out["error_code"] == "disabled"
    assert looked_up == [] and published == []
