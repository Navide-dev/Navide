from __future__ import annotations

import pytest

from registry.manifest import ManifestError, parse_manifest
from tests.fixtures import contract_manifest


def _view(raw: dict, view_id: str) -> dict:
    return next(view for view in raw["contributes"]["views"] if view["id"] == view_id)


def test_sidebar_and_launcher_are_kept_as_declared() -> None:
    raw = contract_manifest("composition-views.json")
    _view(raw, "left")["sidebar"] = {"pinned": True, "order": 12}
    _view(raw, "window")["launcher"] = {"titlebar": False}
    dumped = parse_manifest(raw).model_dump(exclude_none=True)
    views = {view["id"]: view for view in dumped["contributes"]["views"]}
    assert views["left"]["sidebar"] == {"pinned": True, "order": 12}
    assert views["window"]["launcher"] == {"titlebar": False}


@pytest.mark.parametrize(
    ("view_id", "field", "value"),
    [
        ("window", "sidebar", {"pinned": True}),
        ("left", "launcher", {"titlebar": True}),
        ("left", "sidebar", {"order": 1001}),
        ("left", "sidebar", {"order": 1.5}),
        ("left", "sidebar", {"slot": "git"}),
        ("window", "launcher", {"titlebar": "yes"}),
    ],
)
def test_invalid_placement_is_refused(view_id: str, field: str, value: object) -> None:
    raw = contract_manifest("composition-views.json")
    _view(raw, view_id)[field] = value
    with pytest.raises(ManifestError):
        parse_manifest(raw)
