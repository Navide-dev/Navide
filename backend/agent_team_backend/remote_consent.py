"""Another machine's requests on the change gate's card (T9).

Two of them: a knock on a pane, and a pairing whose six digits wait on this
side's person.

A machine whose message to a pane the pane policy refused leaves a knock
(server_link). The account window lists it; the knock is now also filed as a
change gate request, so the user can answer it on the desktop card or in a
chat: Allow writes the same allow rule the window's Approve writes, "Don't"
clears the knock as Dismiss does. No answer leaves the knock in the window.

Whichever answers first settles the other: a knock approved or dismissed in
the window ends its card (:func:`knock_settled`).

A pairing card shows the six digits: Allow is "the digits match", "Don't"
withdraws, as the window's buttons do. It lasts as long as the exchange; no
answer lets the exchange time out, which pairs nothing.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from . import change_gate

log = logging.getLogger(__name__)

KNOCK_KIND = "device.approve_access"
PAIRING_KIND = "device.confirm_pairing"

#: knock key -> the gate request showing it.
_knock_requests: dict[str, str] = {}
#: device id -> the gate request showing its pairing.
_pairing_requests: dict[str, str] = {}
#: device id -> the (digits, fingerprint) its card shows.
_pairing_shown: dict[str, tuple[str, str]] = {}


class _Answer:
    """The reply ws_handlers.approve_access_request sends, kept."""

    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] = []

    async def send_json(self, frame: dict[str, Any]) -> None:
        self.frames.append(frame)


def _pending(key: str, filed: dict[str, str] | None = None) -> bool:
    rid = (_knock_requests if filed is None else filed).get(key)
    rec = change_gate.requests.get(rid) if rid else None
    return rec is not None and rec.status in ("pending", "deciding")


async def on_knock(knock: dict[str, Any], org: dict[str, str] | None = None) -> None:
    """File a card for a knock, unless one is waiting for it already. Never raises."""
    key = str(knock.get("key") or "")
    if not key or _pending(key):
        return
    device = str(knock.get("deviceName") or "") or str(knock.get("deviceId") or "")[:12]
    workspace = str(knock.get("workspace") or "")
    # The name is what the device calls itself; its id is what it cannot change.
    device_ref = str(knock.get("deviceId") or "")
    detail: dict[str, Any] = {"remote_workspace": workspace, "device_ref": device_ref,
                              "block_hint": device_ref or device}
    if org:
        detail["remote_org"] = f"{org.get('orgName', '')} ({org.get('ownerName', '')})"
    target = {"id": key, "label": str(knock.get("paneName") or ""), "detail": detail}
    actor = {"kind": "device", "pane_id": "", "pane_name": device, "workspace": workspace,
             "device_id": str(knock.get("deviceId") or "")}

    async def apply(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        from . import ws_handlers

        answer = _Answer()
        await ws_handlers.approve_access_request(answer, "gate", "p2p.access_requests.approve", key)
        frame = answer.frames[-1] if answer.frames else {}
        error = frame.get("error") if isinstance(frame.get("error"), dict) else None
        return [{"id": item["id"], "ok": error is None and frame.get("ok") is True,
                 **({"error": str(error.get("message") or error.get("code"))} if error else {})} for item in items]

    async def dismiss() -> None:
        from . import server_link, ws_handlers

        if server_link.forget_access_request(key):
            await ws_handlers._announce_requests()

    try:
        decision = await change_gate.authorize(actor, KNOCK_KIND, device, [target], workspace, "",
                                               apply=apply, on_reject=dismiss)
    except Exception as err:  # noqa: BLE001 — the window still lists the knock
        log.warning("remote_consent: could not file a card for a knock: %s", err)
        return
    if decision.request_id:
        _knock_requests[key] = decision.request_id


async def knock_settled(key: str, status: str) -> None:
    """The window answered a knock: its card stops taking answers."""
    rid = _knock_requests.pop(key, "")
    if rid:
        await change_gate.settle(rid, status)


async def on_pairing(row: dict[str, Any]) -> None:
    """File a card for a pairing waiting on this side, once. Never raises."""
    device_id = str(row.get("deviceId") or "")
    if not device_id:
        return
    shown = (str(row.get("code") or ""), str(row.get("fingerprint") or ""))
    if _pending(device_id, _pairing_requests):
        if _pairing_shown.get(device_id) == shown:
            return
        # A different exchange for the same device: the card waiting shows
        # digits and a key that are no longer the ones on the line.
        await pairing_settled(device_id, "expired")
    device = str(row.get("deviceName") or "") or device_id[:12]
    # The name is what the device calls itself; the id, the digits and the
    # key's fingerprint are what it cannot choose.
    detail: dict[str, Any] = {"pair_code": shown[0], "fingerprint": shown[1], "device_ref": device_id}
    if isinstance(row.get("org"), dict):
        detail["remote_org"] = f"{row['org'].get('orgName', '')} ({row['org'].get('ownerName', '')})"
    target = {"id": device_id, "label": device, "detail": detail}
    actor = {"kind": "device", "pane_id": "", "pane_name": device, "workspace": "", "device_id": device_id}

    async def apply(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        from . import server_link

        _pairing_requests.pop(device_id, None)
        _pairing_shown.pop(device_id, None)
        live = server_link.pairing_row(device_id)
        if live is None or (str(live.get("code") or ""), str(live.get("fingerprint") or "")) != shown:
            # Allow was pressed on what this card showed. The exchange on the
            # line now is another one (or none): confirming it would pair a key
            # the person never saw. Its own card asks about it instead.
            if live is not None and live.get("state") == "awaiting-local":
                asyncio.get_running_loop().create_task(on_pairing(live))
            return [{"id": item["id"], "ok": False, "error": "the pairing changed; answer its new card"}
                    for item in items]
        reply = await server_link.confirm_pairing(device_id, accept=True) or {}
        error = reply.get("error") if isinstance(reply.get("error"), dict) else None
        return [{"id": item["id"], "ok": reply.get("ok") is True,
                 **({"error": str(error.get("message") or error.get("code"))} if error else {})} for item in items]

    async def withdraw() -> None:
        from . import server_link

        _pairing_requests.pop(device_id, None)
        _pairing_shown.pop(device_id, None)
        await server_link.confirm_pairing(device_id, accept=False)

    ttl = max(1.0, float(row.get("expiresAt") or 0) - time.time())
    try:
        decision = await change_gate.authorize(actor, PAIRING_KIND, device, [target], "", "",
                                               apply=apply, on_reject=withdraw, ttl_s=ttl)
    except Exception as err:  # noqa: BLE001 — the window still shows the pairing
        log.warning("remote_consent: could not file a card for a pairing: %s", err)
        return
    if decision.request_id:
        _pairing_requests[device_id] = decision.request_id
        _pairing_shown[device_id] = shown


async def pairing_settled(device_id: str, status: str) -> None:
    """The pairing was answered elsewhere: its card stops taking answers."""
    _pairing_shown.pop(device_id, None)
    rid = _pairing_requests.pop(device_id, "")
    if rid:
        await change_gate.settle(rid, status)


def pairing_ended(device_id: str) -> None:
    """The exchange is gone (revoked, refused, timed out): so is its card."""
    _pairing_shown.pop(device_id, None)
    rid = _pairing_requests.pop(device_id, "")
    if not rid:
        return
    try:
        asyncio.get_running_loop().create_task(change_gate.settle(rid, "expired"))
    except RuntimeError:  # no loop: nothing could have answered the card either
        pass


def _reset_for_test() -> None:
    _knock_requests.clear()
    _pairing_requests.clear()
    _pairing_shown.clear()
