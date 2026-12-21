"""A widget's tap that names a pane by {workspace, paneName}, turned into the
navide://pane/<paneKey> route the phones open.

The phones key a pane by the deviceId, workspace and pane name of their
roster (protocol.md, mobile.roster): the deviceId this computer's hello
carries, the workspace's folder name and the pane's name, which are what
this computer reports for each pane. An agent knows its workspace and pane
names but not the deviceId, nor how the key is encoded, so it names the
pane and the key is built here. A definition stored or sent only ever holds
the route.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any
from urllib.parse import quote

from .schema import PANE_ROUTE_PREFIX, WidgetRefused

#: How many panes an unknown_pane refusal lists.
MAX_LISTED = 50


def resolve_tap(definition: Any, panes: Iterable[tuple[str, str]], device_id: str) -> Any:
    """``definition`` with a ``tap.pane`` replaced by its ``tap.route``; any
    other definition unchanged (the format check judges it). ``panes`` is
    every (workspace, pane name) on this computer; ``device_id`` is "" while
    no authenticated connection names this computer."""
    tap = definition.get("tap") if isinstance(definition, dict) else None
    if not isinstance(tap, dict) or "pane" not in tap:
        return definition
    if "route" in tap or len(tap) != 1:
        raise WidgetRefused("bad_route", "tap is either {route} or {pane}, not both", "/tap")
    pane = tap["pane"]
    workspace = pane.get("workspace") if isinstance(pane, dict) else None
    name = pane.get("paneName") if isinstance(pane, dict) else None
    if (not isinstance(workspace, str) or not isinstance(name, str) or not workspace or not name
            or set(pane) != {"workspace", "paneName"}):
        raise WidgetRefused("bad_route", "tap.pane is {workspace, paneName}: the folder name of the "
                            "pane's workspace and the pane's name, both non-empty", "/tap/pane")
    known = sorted(set(panes))
    if (workspace, name) not in known:
        listed = [{"workspace": w, "paneName": p} for w, p in known[:MAX_LISTED]]
        raise WidgetRefused("unknown_pane", "no pane on this computer has that workspace and name; "
                            "use one of `panes`", "/tap/pane", panes=listed)
    if not device_id:
        raise WidgetRefused("no_device", "this computer is not connected to Navide Cloud yet, so the "
                            "phones cannot be told which computer the pane is on; publish again once "
                            "it is connected, or use tap.route", "/tap/pane")
    key = "\0".join((device_id, workspace, name))
    return {**definition, "tap": {"route": PANE_ROUTE_PREFIX + quote(key.encode("utf-8"), safe="")}}
