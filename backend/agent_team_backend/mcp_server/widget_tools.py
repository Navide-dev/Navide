"""widget_publish / widget_update_data / widget_remove / widget_list (0.2.59,
plan agent_85fa1e): an agent designs a home-screen widget for the user's
phones as data, and keeps it up to date.

Registered on the core server by the import at the end of server.py, last,
so the tools/list order before it stays unchanged.
"""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import Context

from agent_team_backend import agent_messaging, server_link
from agent_team_backend.agent_widgets import pane_target, service
from agent_team_backend.agent_widgets.schema import WidgetRefused

from . import server as core


def _agent(ctx: Context) -> str:
    """``<pane> · <cli>`` of the calling pane, filled in here so an agent can
    never set it; "" for a caller that is not a pane."""
    caller = core._resolve_caller(ctx)
    if caller.kind != "pane":
        return ""
    entry = core.agent_messaging_current(caller.pane_id)
    if entry is None:
        return ""
    name = str(getattr(entry, "name", "") or "")
    cli = str(getattr(entry, "agent_key", "") or "")
    return f"{name} · {cli}" if cli else name


async def _run(ctx: Context, call: Any) -> dict[str, Any]:
    try:
        agent = _agent(ctx)
    except core.CallerUnknown as err:
        return {"ok": False, "error": str(err)}
    try:
        return await call(agent)
    except WidgetRefused as refused:
        return refused.to_dict()


@core.server.tool()
async def widget_publish(definition: dict[str, Any], ctx: Context) -> dict[str, Any]:
    """Publish (or replace) a widget for the user's phone home screen and lock screen.

    The widget is data, never code: a JSON layout tree the phone draws with
    its own native views. The user adds it on the phone (Add widget → Navide
    → Agent widget) and can remove it there at any time. Publishing the same
    `id` again replaces it.

    `definition` = {v: 1, id, title, layouts, data?, dataRef?, timeline?, tap?}
    - `id`: 1–40 of a-z, 0-9, "-", starting with a letter or digit.
    - `title` (1–40 characters): the name the user picks it by.
    - `layouts`: at least one of `small`, `medium`, `lockRect` (lock screen),
      each one node tree.
    - `data`: a JSON object the layouts bind to (at most 16 KiB). Send new
      data later with widget_update_data.
    - `timeline`: up to 24 {at (ms), data} entries, `at` strictly increasing;
      the phone switches to each on time by itself, even while this computer
      is off (countdowns, a day's schedule).
    - `tap`: {route}, one of navide://panes, navide://pane/<paneKey>,
      navide://notifications, navide://widget/<id>. Nothing else; taps never
      run anything. paneKey is deviceId, workspace and pane name joined by
      "\0", percent-encoded as UTF-8 with every byte but A-Z a-z 0-9 - . _ ~
      encoded ("/" and "\0" too: %2F, %00), at most 1024 characters.
      To open one pane, send {pane: {workspace, paneName}} instead: the
      folder name of the pane's workspace (the `<folder>` of
      `<folder>/<pane>`) and the pane's name, as cli_list_targets shows
      them; the route is built for you.

    Nodes ({type, …}; at most 50 per layout, 6 levels deep):
    vstack / hstack / zstack {children (1–12), spacing none|s|m|l,
    align start|center|end}; spacer; divider;
    text {text | bind, style, color, lines 1–3, align};
    number {value | bind, format plain|percent|compact|duration, decimals 0–2,
    unit (≤ 8), style, color}; icon {name, size s|m|l, color};
    badge {text | bind, color}; progress {value | bind (0–1), variant
    linear|circular, color}; gauge {value | bind, min, max, label (≤ 8),
    color}; chart {kind line|bar, values | bind (2–30 numbers), min, max,
    color}; list {bind (an array), item (one node, binding rows with @),
    max 1–10}.
    `style`: title, headline, body, caption, footnote. `color` is a palette
    name, never a colour value: default, secondary, accent, success, warning,
    danger. Icons: check, cross, warning, info, clock, calendar, bolt, flame,
    star, heart, bell, chart, list, terminal, cloud, download, upload, play,
    pause, stop, person, folder, cpu, battery.
    `bind` is `$` then up to 6 steps (`.name` or `[n]`), e.g. `$.build.pct`;
    inside a list item, `@` is the row (`@.name`). No expressions.
    Strings are at most 200 characters; the definition at most 32 KiB.
    No URLs, images, HTML, colour codes or fonts.

    Never put a credential in a widget (a key, a token, a password): it is
    refused with error_code "secret_found".

    Example: {"v":1,"id":"build-status","title":"Build","layouts":{"small":
    {"type":"vstack","children":[{"type":"text","bind":"$.name",
    "style":"headline"},{"type":"progress","bind":"$.pct",
    "variant":"circular","color":"accent"}]}},"data":{"name":"Navide",
    "pct":0.6},"tap":{"route":"navide://panes"}}

    Returns {ok, id, title, sizes, agent, updated_at, rev, delivery} where
    `delivery` is "sent" (handed to the account's store and the phones) or
    "waiting" (kept on this computer and sent once it can be, with
    `waiting_reason`). A refusal is {ok: false, error_code, error, where?}:
    error_code one of bad_definition, bad_node, bad_bind, bad_icon,
    bad_color, bad_route, too_large, too_many_nodes, too_deep, secret_found,
    unknown_pane (no pane has that workspace and name; `panes` lists the
    ones there are), no_device (not connected yet: publish again once it is,
    or use tap.route), quota_full (with `which`: storage, widgets or writes), or disabled (the
    user turned off widgets made by agents: tell them, do not retry).
    """
    async def publish(agent: str) -> dict[str, Any]:
        # Turned off answers "disabled" before any pane is looked up.
        await service._require_enabled()  # noqa: SLF001
        # Scanned as written too: a pane name goes into the route percent-encoded.
        service.scan_for_secrets(definition)
        panes = [(entry.workspace_label, entry.name) for entry in agent_messaging.list_panes()]
        resolved = pane_target.resolve_tap(definition, panes, server_link.authenticated_device_id())
        return await service.publish(resolved, agent)

    return await _run(ctx, publish)


@core.server.tool()
async def widget_update_data(id: str, data: dict[str, Any], ctx: Context) -> dict[str, Any]:
    """Replace the data of a widget you published with widget_publish.

    `data` is the whole object the layouts bind to (at most 16 KiB): it
    replaces the previous data, never merges. Update as often as you like:
    only the latest data is kept, and the phone redraws as often as its
    system allows. Same answer and refusals as widget_publish, plus
    error_code "not_found" for an id with no widget.
    """
    return await _run(ctx, lambda agent: service.update_data(id, data, agent))


@core.server.tool()
async def widget_remove(id: str, ctx: Context) -> dict[str, Any]:
    """Remove a widget from the user's phones. A removal always goes through,
    whatever the quota. Returns the widget's entry with `removed: true`, or
    {ok: false, error_code: "not_found"}."""
    return await _run(ctx, lambda agent: service.remove(id, agent))


@core.server.tool()
async def widget_list(ctx: Context) -> dict[str, Any]:
    """The widgets published from this computer that are not removed:
    {ok, enabled (false while the user has turned off widgets made by
    agents), relay ("linked" or "not_linked"), widgets: [{id, title, sizes,
    agent, updated_at, rev, delivery}], quota?: {limits: {storageBytes,
    widgets, writesPerMinute}, used: {storageBytes, widgets}}}."""
    try:
        core._resolve_caller(ctx)
    except core.CallerUnknown as err:
        return {"ok": False, "error": str(err)}
    return await service.list_widgets()
