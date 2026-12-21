"""Checks a widget definition and its data before anything is sealed.

Mirrors ``widget.schema.json`` (structure) and the protocol's "Limits" (size,
node count, depth, string lengths), so the computer refuses what every phone
would leave out anyway and tells the agent why. Each refusal carries one of
the protocol's codes; ``bad_definition`` covers the top-level fields (``v``,
``id``, ``title``, ``layouts``, ``data``, ``dataRef``, ``timeline``), which
the protocol's list of node codes does not name.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any
from urllib.parse import unquote_to_bytes

FORMAT_VERSION = 1

MAX_DEFINITION_BYTES = 32 * 1024
MAX_DATA_BYTES = 16 * 1024
MAX_TIMELINE_BYTES = 32 * 1024
MAX_TIMELINE_ENTRIES = 24
MAX_NODES_PER_LAYOUT = 50
MAX_DEPTH = 6
MAX_STRING = 200
MAX_TITLE = 40
MAX_SHORT = 8  # number.unit, gauge.label
MAX_CHILDREN = 12
MAX_LIST_ROWS = 10
MIN_CHART_VALUES = 2
MAX_CHART_VALUES = 30

ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
DATA_REF_RE = re.compile(r"^kv:[a-z0-9][a-z0-9._/-]{0,63}$")
BIND_RE = re.compile(r"^[$@](\.[A-Za-z_][A-Za-z0-9_]{0,39}|\[[0-9]{1,2}\]){0,6}$")
#: navide://pane/<paneKey>: the paneKey ``deviceId \0 workspace \0 paneName``
#: percent-encoded as UTF-8, every byte but A-Z a-z 0-9 - . _ ~ encoded (the
#: same rule on the phones).
ROUTE_RE = re.compile(r"navide://(panes|notifications|pane/(?:[A-Za-z0-9._~-]|%[0-9A-Fa-f]{2}){1,1024}"
                      r"|widget/[a-z0-9][a-z0-9-]{0,39})")
PANE_ROUTE_PREFIX = "navide://pane/"
#: Unicode category Cc: C0, DEL and C1 (U+0080-U+009F), as the phones refuse them.
_PANE_KEY_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def pane_key_ok(encoded: str) -> bool:
    """The decoded paneKey is UTF-8 and exactly three parts split by "\0",
    none empty and none holding another control character."""
    try:
        parts = unquote_to_bytes(encoded).decode("utf-8").split("\0")
    except UnicodeDecodeError:
        return False
    return len(parts) == 3 and all(parts) and not any(_PANE_KEY_CONTROL_RE.search(part) for part in parts)
#: Control characters other than "\n" (U+0000–U+0009, U+000B–U+001F, U+007F),
#: and the invisible ones that can hide or reorder text: zero-width space,
#: bidi embeddings, overrides and isolates, word joiners, the BOM. Characters
#: ordinary text needs stay allowed: the zero-width joiner and non-joiner
#: (U+200C, U+200D: emoji, several scripts), the LRM and RLM marks (U+200E,
#: U+200F: mixed Arabic or Hebrew) and the soft hyphen (U+00AD). The secret
#: scan takes them all out before it looks.
_CONTROL_RE = re.compile(
    r"[\u0000-\u0009\u000B-\u001F\u007F\u180E\u200B\u202A-\u202E"
    r"\u2060-\u2064\u2066-\u206F\uFEFF]")

_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,39}$")

LAYOUT_SIZES = ("small", "medium", "lockRect")
COLORS = frozenset({"default", "secondary", "accent", "success", "warning", "danger"})
ICONS = frozenset({
    "check", "cross", "warning", "info", "clock", "calendar", "bolt", "flame", "star", "heart",
    "bell", "chart", "list", "terminal", "cloud", "download", "upload", "play", "pause", "stop",
    "person", "folder", "cpu", "battery",
})
STYLES = frozenset({"title", "headline", "body", "caption", "footnote"})
SPACINGS = frozenset({"none", "s", "m", "l"})
ALIGNS = frozenset({"start", "center", "end"})
NUMBER_FORMATS = frozenset({"plain", "percent", "compact", "duration"})
PROGRESS_VARIANTS = frozenset({"linear", "circular"})
ICON_SIZES = frozenset({"s", "m", "l"})
CHART_KINDS = frozenset({"line", "bar"})
STACKS = frozenset({"vstack", "hstack", "zstack"})
NODE_TYPES = STACKS | {"spacer", "divider", "text", "number", "icon", "badge", "progress", "gauge", "chart", "list"}


class WidgetRefused(Exception):
    """A definition or data the computer will not publish.

    ``code`` is the protocol's refusal code; ``where`` a JSON-pointer-like path
    to the offending part ("" for the whole). Never carries a value that a
    credential scan flagged.
    """

    def __init__(self, code: str, message: str, where: str = "", **details: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.where = where
        self.details = details

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"ok": False, "error_code": self.code, "error": self.message}
        if self.where:
            out["where"] = self.where
        out.update(self.details)
        return out


def encoded(value: Any) -> bytes:
    """The JSON text a definition, data or body travels as: compact, UTF-8."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _check_strings(value: Any, where: str) -> None:
    """Every string (keys included) at most 200 characters and free of control
    characters other than a newline; numbers finite."""
    if isinstance(value, str):
        if len(value) > MAX_STRING:
            raise WidgetRefused("too_large", f"a string is longer than {MAX_STRING} characters", where)
        if _CONTROL_RE.search(value):
            raise WidgetRefused("bad_node", "a string holds a control or invisible character", where)
    elif isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise WidgetRefused("bad_definition", "object keys must be strings", where)
            # A key outside the bind grammar is not echoed in where.
            step = f"{where}/{key if _KEY_RE.match(key) else '*'}"
            _check_strings(key, step)
            _check_strings(item, step)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _check_strings(item, f"{where}/{index}")
    elif isinstance(value, float) and not math.isfinite(value):
        raise WidgetRefused("bad_definition", "numbers must be finite", where)
    elif value is not None and not isinstance(value, (bool, int, float)):
        raise WidgetRefused("bad_definition", "only JSON values are allowed", where)


def _size(value: Any, limit: int, what: str, where: str) -> None:
    try:
        size = len(encoded(value))
    except (TypeError, ValueError) as exc:
        raise WidgetRefused("bad_definition", f"{what} is not plain JSON", where) from exc
    if size > limit:
        raise WidgetRefused("too_large", f"{what} is {size} bytes; at most {limit}", where, limit=limit, size=size)


def check_data(data: Any, where: str = "/data") -> None:
    """``data`` (or a timeline entry's, or an update's): an object of at most 16 KiB."""
    if not isinstance(data, dict):
        raise WidgetRefused("bad_definition", "data must be a JSON object", where)
    _check_strings(data, where)
    _size(data, MAX_DATA_BYTES, "data", where)


class _LayoutWalk:
    def __init__(self, where: str) -> None:
        self.where = where
        self.nodes = 0

    def node(self, node: Any, where: str, depth: int, in_list: bool) -> None:
        if depth > MAX_DEPTH:
            raise WidgetRefused("too_deep", f"a layout nests deeper than {MAX_DEPTH} levels", where)
        self.nodes += 1
        if self.nodes > MAX_NODES_PER_LAYOUT:
            raise WidgetRefused("too_many_nodes", f"a layout has more than {MAX_NODES_PER_LAYOUT} nodes", self.where)
        if not isinstance(node, dict):
            raise WidgetRefused("bad_node", "a node must be an object", where)
        kind = node.get("type")
        if kind not in NODE_TYPES:
            raise WidgetRefused("bad_node", "unknown node type", where,
                                allowed=sorted(NODE_TYPES))
        if "color" in node and node["color"] not in COLORS:
            raise WidgetRefused("bad_color", "color must be a palette name", f"{where}/color",
                                allowed=sorted(COLORS))
        if "bind" in node:
            _bind(node["bind"], f"{where}/bind", in_list)
        getattr(self, "_" + kind)(node, where, depth, in_list)

    # -- per type ---------------------------------------------------------

    def _stack(self, node: dict[str, Any], where: str, depth: int, in_list: bool) -> None:
        children = node.get("children")
        if not isinstance(children, list) or not 1 <= len(children) <= MAX_CHILDREN:
            raise WidgetRefused("bad_node", f"children must be 1–{MAX_CHILDREN} nodes", f"{where}/children")
        _enum(node, "spacing", SPACINGS, where)
        _enum(node, "align", ALIGNS, where)
        for index, child in enumerate(children):
            self.node(child, f"{where}/children/{index}", depth + 1, in_list)

    _vstack = _hstack = _zstack = _stack

    def _spacer(self, node: dict[str, Any], where: str, depth: int, in_list: bool) -> None:
        return None

    _divider = _spacer

    def _text(self, node: dict[str, Any], where: str, depth: int, in_list: bool) -> None:
        _one_of(node, "text", "bind", where)
        if "text" in node and not isinstance(node["text"], str):
            raise WidgetRefused("bad_node", "text must be a string", f"{where}/text")
        _enum(node, "style", STYLES, where)
        _enum(node, "align", ALIGNS, where)
        _int_range(node, "lines", 1, 3, where)

    def _number(self, node: dict[str, Any], where: str, depth: int, in_list: bool) -> None:
        _one_of(node, "value", "bind", where)
        if "value" in node and not _is_number(node["value"]):
            raise WidgetRefused("bad_node", "value must be a number", f"{where}/value")
        _enum(node, "format", NUMBER_FORMATS, where)
        _enum(node, "style", STYLES, where)
        _int_range(node, "decimals", 0, 2, where)
        _short(node, "unit", where)

    def _icon(self, node: dict[str, Any], where: str, depth: int, in_list: bool) -> None:
        if node.get("name") not in ICONS:
            raise WidgetRefused("bad_icon", "icon name is not in the icon set", f"{where}/name",
                                allowed=sorted(ICONS))
        _enum(node, "size", ICON_SIZES, where)

    def _badge(self, node: dict[str, Any], where: str, depth: int, in_list: bool) -> None:
        _one_of(node, "text", "bind", where)
        if "text" in node and not isinstance(node["text"], str):
            raise WidgetRefused("bad_node", "text must be a string", f"{where}/text")

    def _progress(self, node: dict[str, Any], where: str, depth: int, in_list: bool) -> None:
        _one_of(node, "value", "bind", where)
        if "value" in node and not _is_number(node["value"]):
            raise WidgetRefused("bad_node", "value must be a number", f"{where}/value")
        _enum(node, "variant", PROGRESS_VARIANTS, where)

    def _gauge(self, node: dict[str, Any], where: str, depth: int, in_list: bool) -> None:
        _one_of(node, "value", "bind", where)
        for field in ("value", "min", "max"):
            if field in node and not _is_number(node[field]):
                raise WidgetRefused("bad_node", f"{field} must be a number", f"{where}/{field}")
        if node.get("min", 0) >= node.get("max", 1):
            raise WidgetRefused("bad_node", "min must be below max", where)
        _short(node, "label", where)

    def _chart(self, node: dict[str, Any], where: str, depth: int, in_list: bool) -> None:
        if node.get("kind") not in CHART_KINDS:
            raise WidgetRefused("bad_node", "kind must be line or bar", f"{where}/kind")
        _one_of(node, "values", "bind", where)
        if "values" in node:
            values = node["values"]
            if (not isinstance(values, list) or not MIN_CHART_VALUES <= len(values) <= MAX_CHART_VALUES
                    or not all(_is_number(v) for v in values)):
                raise WidgetRefused("bad_node", f"values must be {MIN_CHART_VALUES}–{MAX_CHART_VALUES} numbers",
                                    f"{where}/values")
        for field in ("min", "max"):
            if field in node and not _is_number(node[field]):
                raise WidgetRefused("bad_node", f"{field} must be a number", f"{where}/{field}")

    def _list(self, node: dict[str, Any], where: str, depth: int, in_list: bool) -> None:
        if "bind" not in node:
            raise WidgetRefused("bad_bind", "a list needs bind (an array)", where)
        _int_range(node, "max", 1, MAX_LIST_ROWS, where)
        if "item" not in node:
            raise WidgetRefused("bad_node", "a list needs item (one node)", where)
        self.node(node["item"], f"{where}/item", depth + 1, True)


def _bind(value: Any, where: str, in_list: bool) -> None:
    if not isinstance(value, str) or not BIND_RE.match(value):
        raise WidgetRefused("bad_bind", "bind is $ or @ then up to 6 steps (.name or [n]); no expressions", where)
    if value.startswith("@") and not in_list:
        raise WidgetRefused("bad_bind", "@ binds to a list row and is only valid inside a list item", where)


def _enum(node: dict[str, Any], field: str, allowed: frozenset[str], where: str) -> None:
    if field in node and node[field] not in allowed:
        raise WidgetRefused("bad_node", f"{field} must be one of {', '.join(sorted(allowed))}", f"{where}/{field}")


def _int_range(node: dict[str, Any], field: str, low: int, high: int, where: str) -> None:
    if field in node and not (_is_int(node[field]) and low <= node[field] <= high):
        raise WidgetRefused("bad_node", f"{field} must be a whole number from {low} to {high}", f"{where}/{field}")


def _short(node: dict[str, Any], field: str, where: str) -> None:
    if field in node and not (isinstance(node[field], str) and len(node[field]) <= MAX_SHORT):
        raise WidgetRefused("bad_node", f"{field} is text of at most {MAX_SHORT} characters", f"{where}/{field}")


def _one_of(node: dict[str, Any], first: str, second: str, where: str) -> None:
    if (first in node) == (second in node):
        raise WidgetRefused("bad_node", f"give exactly one of {first} or {second}", where)


def check_id(widget_id: Any, where: str = "/id") -> str:
    if not isinstance(widget_id, str) or not ID_RE.match(widget_id):
        raise WidgetRefused("bad_definition", "id is 1–40 of a-z, 0-9 and '-', starting with a letter or digit",
                            where)
    return widget_id


def check_definition(definition: Any) -> dict[str, Any]:
    """Refuse a definition the protocol does not allow; return it unchanged."""
    if not isinstance(definition, dict):
        raise WidgetRefused("bad_definition", "a definition is a JSON object")
    _size(definition, MAX_DEFINITION_BYTES, "the definition", "")
    _check_strings(definition, "")
    if definition.get("v") != FORMAT_VERSION or isinstance(definition.get("v"), bool):
        raise WidgetRefused("bad_definition", f"v must be {FORMAT_VERSION}", "/v")
    check_id(definition.get("id"))
    title = definition.get("title")
    if not isinstance(title, str) or not 1 <= len(title) <= MAX_TITLE:
        raise WidgetRefused("bad_definition", f"title is 1–{MAX_TITLE} characters", "/title")
    layouts = definition.get("layouts")
    if not isinstance(layouts, dict) or not layouts:
        raise WidgetRefused("bad_definition", "layouts needs at least one of small, medium, lockRect", "/layouts")
    for size, tree in layouts.items():
        if size not in LAYOUT_SIZES:
            raise WidgetRefused("bad_definition", "a layout size is not one of small, medium, lockRect",
                                "/layouts")
        _LayoutWalk(f"/layouts/{size}").node(tree, f"/layouts/{size}", 1, False)
    if "data" in definition:
        check_data(definition["data"])
    if "dataRef" in definition:
        ref = definition["dataRef"]
        if not isinstance(ref, str) or not DATA_REF_RE.match(ref):
            raise WidgetRefused("bad_definition", "dataRef is kv:<key>", "/dataRef")
    if "timeline" in definition:
        _check_timeline(definition["timeline"])
    if "tap" in definition:
        tap = definition["tap"]
        route = tap.get("route") if isinstance(tap, dict) else None
        if not isinstance(route, str) or not ROUTE_RE.fullmatch(route) or (
                route.startswith(PANE_ROUTE_PREFIX) and not pane_key_ok(route[len(PANE_ROUTE_PREFIX):])):
            raise WidgetRefused("bad_route", "tap.route must be navide://panes, navide://pane/<paneKey>, "
                                "navide://notifications or navide://widget/<id>; paneKey is deviceId, "
                                "workspace and pane name joined by \\0, percent-encoded (only A-Z a-z 0-9 "
                                "- . _ ~ left as they are)", "/tap/route")
    return definition


def _check_timeline(timeline: Any) -> None:
    if not isinstance(timeline, list) or len(timeline) > MAX_TIMELINE_ENTRIES:
        raise WidgetRefused("bad_definition", f"timeline is a list of at most {MAX_TIMELINE_ENTRIES} entries",
                            "/timeline")
    _size(timeline, MAX_TIMELINE_BYTES, "the timeline", "/timeline")
    last = -1
    for index, entry in enumerate(timeline):
        where = f"/timeline/{index}"
        if not isinstance(entry, dict) or not _is_int(entry.get("at")) or entry["at"] < 0:
            raise WidgetRefused("bad_definition", "each timeline entry is {at (ms), data}", where)
        if entry["at"] <= last:
            raise WidgetRefused("bad_definition", "timeline at values must strictly increase", f"{where}/at")
        last = entry["at"]
        check_data(entry.get("data"), f"{where}/data")
