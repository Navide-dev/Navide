"""navide://pane/<paneKey>: the paneKey percent-encoded, the same rule on the
phones, and three parts once decoded."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import quote

import pytest

from agent_team_backend.agent_widgets.schema import WidgetRefused, check_definition

FIXTURE = Path(__file__).parent / "data" / "widget_fixtures" / "valid" / "build-status.json"

# The vector the phones test against too.
VECTOR_PARTS = ("3f2c8a1e-5b7d-4c9a-8e21-0d4b6f9a7c35", "/Users/dev/專案 A/Agent-Team", "開發指揮")
VECTOR_ROUTE = ("navide://pane/3f2c8a1e-5b7d-4c9a-8e21-0d4b6f9a7c35%00%2FUsers%2Fdev%2F%E5%B0%88%E6%A1%88%20A"
                "%2FAgent-Team%00%E9%96%8B%E7%99%BC%E6%8C%87%E6%8F%AE")


def _encoded(*parts: str) -> str:
    """Every byte but A-Z a-z 0-9 - . _ ~ encoded."""
    return "navide://pane/" + quote("\0".join(parts), safe="")


def _check(route: str) -> None:
    definition = json.loads(FIXTURE.read_text(encoding="utf-8"))
    definition["tap"] = {"route": route}
    check_definition(definition)


def test_the_shared_vector_encodes_to_this_route() -> None:
    assert _encoded(*VECTOR_PARTS) == VECTOR_ROUTE
    _check(VECTOR_ROUTE)


@pytest.mark.parametrize("route", [
    VECTOR_ROUTE,
    _encoded("dev-1", "/w", "p"),
    _encoded("dev-1", "很長的資料夾名稱", "審-小工具加密-0259"),  # under the 200-character string limit
    VECTOR_ROUTE.replace("%E5", "%e5"),             # lower-case hex decodes the same
    "navide://panes", "navide://notifications", "navide://widget/build-status",
])
def test_real_routes_are_accepted(route: str) -> None:
    _check(route)


@pytest.mark.parametrize("route", [
    "navide://pane/dev-1%00/w%00p",                 # "/" not encoded
    "navide://pane/dev-1%00w%00p?x",                # "?"
    "navide://pane/dev-1%00w%00p#x",                # "#"
    "navide://pane/dev-1%00w w%00p",                # a space
    "navide://pane/dev-1%00w%00開發",               # not encoded
    "navide://pane/dev-1%00w%00p\n",                # a line break after it
    "navide://pane/dev-1%00w%00p%",                 # a broken escape
    "navide://pane/dev-1%00w%00p%G0",
    _encoded("dev-1", "w"),                         # two parts
    _encoded("dev-1", "w", "p", "q"),               # four parts
    _encoded("dev-1", "", "p"),                     # an empty part
    _encoded("", "w", "p"),
    _encoded("dev-1", "w", ""),
    _encoded("dev-1", "w\x01", "p"),                # a control character once decoded
    _encoded("dev-1", "w", "p\x7f"),
    _encoded("dev-1", "w\n", "p"),
    _encoded("dev-1", "w\x85", "p"),                # C1
    _encoded("dev-1", "w", "p\x9f"),
    "navide://pane/dev-1%00w%00%FF",                # not UTF-8
    "navide://pane/",
])
def test_malformed_pane_routes_are_refused(route: str) -> None:
    with pytest.raises(WidgetRefused) as refused:
        _check(route)
    assert refused.value.code == "bad_route"


def test_the_route_pattern_stops_at_1024_encoded_characters() -> None:
    from agent_team_backend.agent_widgets.schema import ROUTE_RE

    assert ROUTE_RE.fullmatch("navide://pane/" + "a" * 1024)
    assert not ROUTE_RE.fullmatch("navide://pane/" + "a" * 1025)
