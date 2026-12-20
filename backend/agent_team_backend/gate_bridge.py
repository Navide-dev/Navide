"""The older request registries (channels, skills, plugins, settings) on the change gate.

Each of those areas files its own request and shows it in its own dialog in
the main window; the MCP status tools read those records. An agent that
passes ``user_instruction`` now goes through :mod:`change_gate` first:

* the user's own instruction (a valid receipt inside the gate's bounds): the
  change is carried out at once (``direct``), and no request of the area's
  own is filed — nothing pops up in the window;
* anything else: the gate files a request that is not shown in the window
  (``window=False``); it only carries the chat buttons when the instruction
  came from a chat. The area then files its own request as before, and the
  two are linked: whichever is decided first settles the other.

Without ``user_instruction``, or for a kind the gate refuses (what this
machine trusts), :func:`route` answers None and the area does exactly what it
did before.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from . import change_gate

#: ``<area>:<area request id>`` -> the gate request mirroring it.
_links: dict[str, str] = {}
#: ``<area>:<area request id>`` -> what the area does with the outcome first
#: (``(status, error, detail) -> handled``); True: nothing more is told.
_on_finish: dict[str, Callable[[str, str | None, Any], Awaitable[bool]]] = {}
_lock = threading.Lock()


@dataclass
class Routed:
    #: Set when the change was carried out (or refused): answer the agent with it.
    answer: dict[str, Any] | None = None
    #: Set when the user decides: the gate request, linked by :meth:`link`.
    gate_id: str = ""
    area: str = ""
    _holder: dict[str, str] = field(default_factory=dict)

    def link(self, area_id: str) -> None:
        """Tie the area's own request to the gate's: a press on the chat
        buttons then decides the area's request."""
        self._holder["id"] = area_id
        with _lock:
            _links[f"{self.area}:{area_id}"] = self.gate_id

    @property
    def in_chat(self) -> bool:
        """The gate's request goes to a chat (its chat_ref names a channel):
        the user can decide it there, so no main window is needed. The
        buttons are minted only when the card is sent, so they are not
        looked at."""
        rec = change_gate.requests.get(self.gate_id) if self.gate_id else None
        return bool(rec is not None and rec.chat_ref and rec.chat_ref.get("channel"))

    @property
    def chat_place(self) -> str:
        """Where the card goes, for the agent's note: the platform's name,
        or "the chat"; "" when it goes to no chat."""
        if not self.in_chat:
            return ""
        from agent_team_backend.mcp_server.channel_tools import _PLATFORM_NAMES

        rec = change_gate.requests.get(self.gate_id)
        return _PLATFORM_NAMES.get(str(rec.chat_ref.get("channel") or ""), "the chat")

    async def abandon(self, error: str) -> None:
        """The area could not file its own request: end the gate's too."""
        await change_gate.settle(self.gate_id, "failed", error)


async def route(actor: dict[str, Any], kind: str, summary: str, targets: list[dict[str, Any]],
                workspace: str, user_instruction: str, *, area: str,
                direct: change_gate.Apply,
                via_area: Callable[[str, list[dict[str, Any]]], Awaitable[list[dict[str, Any]]]],
                reject_area: Callable[[str], Awaitable[bool | None]],
                chat_ref: dict[str, Any] | None = None, window_only: bool = False) -> Routed | None:
    """Put one change through the gate. None: carry on as before.

    ``direct(items)`` carries the change out with no request of the area's
    own; ``via_area(area_id, items)`` approves the area's request (the user
    pressed approve in a chat); ``reject_area(area_id)`` turns it down, False
    when it could not (another decider is carrying it out).
    ``chat_ref`` asks that chat (a card sent again). With neither, the
    gate's card goes to the user's own chat as any unasked change's does.
    ``window_only``: the card is the main window's only (change_gate).
    """
    if change_gate.is_trust_kind(kind):
        return None
    routed = Routed(area=area)

    async def apply(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        area_id = routed._holder.get("id")
        if area_id is not None:
            return await via_area(area_id, items)
        if routed._holder.get("pending"):
            # Approved before the area filed its own request (or after it
            # failed to): carrying it out here would run it twice once that
            # request is decided too.
            return [{"id": i["id"], "ok": False, "error": "the request is not filed yet"} for i in items]
        return await direct(items)

    async def on_reject() -> bool | None:
        area_id = routed._holder.get("id")
        if area_id is not None:
            return await reject_area(area_id)
        return None

    answer = await change_gate.run(actor, kind, summary, targets, workspace, user_instruction, apply,
                                   window=False, on_reject=on_reject, chat_ref=chat_ref,
                                   window_only=window_only)
    if answer.get("status") != "pending_confirmation":
        routed.answer = answer
        return routed
    routed._holder["pending"] = "1"
    routed.gate_id = str(answer.get("request_id") or "")
    return routed


async def settled(area: str, area_id: str, status: str, error: str | None = None, *,
                  no_record: bool = False) -> None:
    """The area's request was decided, finished or lapsed: end the gate's.
    ``no_record``: applied, but no change record was kept."""
    with _lock:
        gate_id = _links.pop(f"{area}:{area_id}", None)
    if gate_id:
        await change_gate.settle(gate_id, status, error, no_record=no_record)


def on_finish(area: str, area_id: str, hook: Callable[[str, str | None, Any], Awaitable[bool]]) -> None:
    """Run ``hook(status, error, detail)`` when the area reports how the
    change went, before the chat is told; True: the hook took it over."""
    with _lock:
        _on_finish[f"{area}:{area_id}"] = hook


async def finished(area: str, area_id: str, status: str, error: str | None = None, detail: Any = None, *,
                   recovered: bool = False, late: bool = False) -> None:
    """The area carried out a change the gate approved (``completed`` or
    ``failed``): the chat it came from hears how it went. ``recovered``:
    another window settled it, and the one carrying it out may still
    report; ``late``: that report (change_gate.finish_deferred)."""
    key = f"{area}:{area_id}"
    with _lock:
        hook = _on_finish.pop(key, None)
    if hook is not None and await hook(status, error, detail):
        return
    await change_gate.finish_deferred(key, status, error, recovered=recovered, late=late)


def _reset_for_test() -> None:
    with _lock:
        _links.clear()
        _on_finish.clear()
