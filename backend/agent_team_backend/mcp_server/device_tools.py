"""MCP tools for the other machines' trust actions (T9).

Block, unblock, unpair, "not now" (defer) and rebuilding the trust record
were buttons in the account window only. Each is now also a tool that goes
through the change gate: with the receipt of the user's own instruction it
runs at once, as any gated change does; without one the user is asked on the
confirmation card. Unpair and rebuilding the trust record cannot be undone,
so they are always asked on the card, receipt or not. Either way the action is the window's own
(ws_handlers.block_device and the rest), so it does what the button does.

Pairing a device stays the window's (the six digits are compared on the two
machines), and so does signing in to Navide Cloud.

Registered on the core server by the import at the end of server.py.
"""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import Context

from agent_team_backend import change_gate

from . import server as core


#: The message type the window handlers' replies are labelled with here: the
#: tools call their bodies in-process, after the user's Allow or instruction,
#: and dispatch no WebSocket type (test_ws_handlers_trust).
_REPLY = "devices.gate"


class _Answer:
    """The reply a window handler sends, kept."""

    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] = []

    async def send_json(self, frame: dict[str, Any]) -> None:
        self.frames.append(frame)


def _caller(ctx: Context) -> tuple[Any, dict[str, Any] | None]:
    try:
        caller = core._resolve_caller(ctx)
    except core.CallerUnknown as err:
        return None, {"ok": False, "error": str(err), "error_code": "caller-unknown"}
    if caller.kind != "pane":
        return caller, {"ok": False, "error_code": "pane-caller-required",
                        "error": "only a CLI pane can ask for this, so the user is told which pane asked"}
    return caller, None


def _device_label(device_id: str) -> str:
    from agent_team_backend import server_link

    return server_link.device_name(device_id) or device_id[:12]


async def _gated(ctx: Context, kind: str, device_id: str, user_instruction: str, run,
                 *, detail: dict[str, Any] | None = None) -> dict[str, Any]:
    caller, failure = _caller(ctx)
    if failure is not None:
        return failure
    label = _device_label(device_id) if device_id else ""

    async def apply(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        answer = _Answer()
        await run(answer)
        frame = answer.frames[-1] if answer.frames else {}
        error = frame.get("error") if isinstance(frame.get("error"), dict) else None
        ok = error is None and frame.get("ok") is True
        return [{"id": item["id"], "ok": ok,
                 **({"error": str(error.get("message") or error.get("code"))} if error else {})} for item in items]

    target = {"id": device_id or "trust-record", "label": label,
              **({"detail": {**(detail or {}), "device_ref": device_id}} if device_id else {})}
    actor = core._scheduler_actor(caller)
    return await change_gate.run(actor, kind, label, [target], str(actor.get("workspace") or ""),
                                 user_instruction, apply)


@core.server.tool()
async def devices_block(device_id: str, ctx: Context, reason: str = "", user_instruction: str = "") -> dict[str, Any]:
    """Block another machine: it is refused ahead of every rule, and its
    waiting requests are cleared, as the account window's Block does.

    `device_id` is the machine's id (cli_list_targets' remote targets,
    p2p devices). `user_instruction`: the receipt of the user's own
    instruction to block it (see change_request_status); a valid one blocks
    at once ({ok, status: "executed", results}). Without one the user is
    asked on the confirmation card: {ok, status: "pending_confirmation",
    request_id}.
    """
    from agent_team_backend import ws_handlers

    device_id = str(device_id or "").strip()
    if not device_id:
        return {"ok": False, "error": "device_id is required", "error_code": "bad-request"}
    payload = {"deviceId": device_id, "deviceName": _device_label(device_id), "reason": str(reason or "")}
    return await _gated(ctx, "device.block", device_id, user_instruction,
                        lambda s: ws_handlers.block_device(s, "gate", _REPLY, payload))


@core.server.tool()
async def devices_unblock(device_id: str, ctx: Context, user_instruction: str = "") -> dict[str, Any]:
    """Lift a block on another machine, as the account window's Unblock does.
    It grants nothing: the machine is back to the rules, which deny by
    default. Answers as devices_block.
    """
    from agent_team_backend import ws_handlers

    device_id = str(device_id or "").strip()
    if not device_id:
        return {"ok": False, "error": "device_id is required", "error_code": "bad-request"}
    return await _gated(ctx, "device.unblock", device_id, user_instruction,
                        lambda s: ws_handlers.unblock_device(s, "gate", _REPLY, device_id, ""))


@core.server.tool()
async def devices_unpair(device_id: str, ctx: Context, user_instruction: str = "") -> dict[str, Any]:
    """Unpair another machine: forget its key and what was decided with it,
    and tell it, as the account window's Unpair does. A block stays. This
    machine cannot be unpaired from itself ("forbidden"). It cannot be
    undone, so the user is always asked on the confirmation card, even with
    the receipt of their own instruction. Answers as devices_block.
    """
    from agent_team_backend import server_link, ws_handlers

    device_id = str(device_id or "").strip()
    if not device_id:
        return {"ok": False, "error": "device_id is required", "error_code": "bad-request"}
    if device_id == server_link.local_device_id():
        return {"ok": False, "error": "this machine cannot be unpaired from itself", "error_code": "forbidden"}
    return await _gated(ctx, "device.unpair", device_id, user_instruction,
                        lambda s: ws_handlers.unpair_device(s, "gate", _REPLY, device_id))


@core.server.tool()
async def devices_defer(device_id: str, ctx: Context, user_instruction: str = "") -> dict[str, Any]:
    """"Not now" for a paired machine waiting on a decision: the account
    window stops asking until it gets in touch again. Nothing about what it
    may reach changes. Answers as devices_block.
    """
    from agent_team_backend import ws_handlers

    device_id = str(device_id or "").strip()
    if not device_id:
        return {"ok": False, "error": "device_id is required", "error_code": "bad-request"}
    return await _gated(ctx, "device.defer", device_id, user_instruction,
                        lambda s: ws_handlers.defer_device(s, "gate", _REPLY, device_id))


@core.server.tool()
async def devices_rebuild_trust(ctx: Context, user_instruction: str = "") -> dict[str, Any]:
    """Start the record of trusted machines over, when this machine can no
    longer read it. Every pairing on this machine is lost and each one is
    paired again. Refused while the record reads fine (the request then
    fails with "not locked"). It cannot be undone, so the user is always
    asked on the confirmation card, even with the receipt of their own
    instruction. Answers as devices_block.
    """
    from agent_team_backend import ws_handlers

    return await _gated(ctx, "device.rebuild_trust", "", user_instruction,
                        lambda s: ws_handlers.rebuild_trust(s, "gate", _REPLY))
