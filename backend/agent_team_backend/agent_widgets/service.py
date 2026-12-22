"""Publishing, updating, removing and listing agent widgets on this computer.

Every write is checked (format, limits, credential scan), recorded in an
owner-only file in the app data folder, and then sealed under the account's
``K`` and handed to the relay. Records hold the plain definition, not an
envelope, so a write made before the account's keys are settled (no relay
yet, a key epoch that moved on, a lost create race) is sealed under the right
``K`` once they are. Only the latest write of each kind is kept per widget, as
the relay keeps it, so frequent updates never pile up.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from pathlib import Path
from typing import Any

from agent_team_backend import device_signing
from agent_team_backend.applog import app_data_dir
from agent_team_backend.osplat import secret_files

from . import crypto, keys
from .secret_scan import holds_secret
from .relay import RelayError, WidgetRelay, current_relay
from .schema import WidgetRefused, check_data, check_definition, check_id, encoded

log = logging.getLogger(__name__)

STORE_FILENAME = "agent-widgets.json"
#: The UI settings key of "Let agents make phone widgets". Only an explicit
#: False turns publishing off: the switch is on by default.
ENABLED_SETTING = "agentTeam.agentWidgets.enabled"
#: A phone holds at most 50 widgets whatever the account's quota (protocol "Limits").
MAX_WIDGETS = 50

_file_lock = threading.Lock()
_write_lock = asyncio.Lock()


def store_path() -> Path:
    return app_data_dir() / STORE_FILENAME


def _now_ms() -> int:
    return int(time.time() * 1000)


def _load() -> dict[str, Any]:
    with _file_lock:
        try:
            doc = json.loads(secret_files.read_private(store_path()).decode("utf-8"))
        except FileNotFoundError:
            return {"widgets": {}}
        except (OSError, ValueError) as exc:
            # Never start over silently on top of a file that exists: a write
            # would replace every widget the user has.
            raise RuntimeError(f"the agent widget store is unreadable ({type(exc).__name__})") from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("widgets"), dict):
        raise RuntimeError("the agent widget store is malformed")
    return doc


def _save(doc: dict[str, Any]) -> None:
    with _file_lock:
        secret_files.write_private(store_path(), json.dumps(doc, ensure_ascii=False).encode("utf-8"))


async def publishing_enabled() -> bool:
    try:
        from agent_team_backend import app
        from agent_team_backend.db_executor import run_in_db_thread

        settings = await run_in_db_thread(app.ui_settings_store.get)
    except Exception as err:  # noqa: BLE001 - unreadable settings keep the default
        log.warning("agent widgets: reading ui settings failed: %s", type(err).__name__)
        return True
    return settings.get(ENABLED_SETTING) is not False


async def _require_enabled() -> None:
    if not await publishing_enabled():
        raise WidgetRefused("disabled", "the user turned off widgets made by agents in Navide; widgets already "
                            "on the phone stay as they are, and widget_remove still works")


def scan_for_secrets(value: Any) -> None:
    """Refuse anything that looks like a credential: a key, a token, a
    password, a private key block. Runs before the format check, so no
    refusal ever echoes a value it holds."""
    if holds_secret(value):
        raise WidgetRefused("secret_found", "it holds what looks like a credential (a key, a token or a "
                            "password); leave it out and publish again")


def _next_rev(record: dict[str, Any] | None) -> int:
    """At least this computer's clock, and never back for a widget."""
    return max(_now_ms(), int((record or {}).get("rev", 0)) + 1)


def _summary(widget_id: str, record: dict[str, Any]) -> dict[str, Any]:
    definition = record.get("definition") or {}
    return {
        "id": widget_id,
        "title": definition.get("title", ""),
        "sizes": sorted((definition.get("layouts") or {}).keys()),
        "removed": bool(record.get("removed")),
        "agent": record.get("agent", ""),
        "updated_at": record.get("updated_at"),
        "rev": record.get("rev"),
        "delivery": "waiting" if record.get("pending") else "sent",
    }


# ---- sending -----------------------------------------------------------------


def _body(kind: str, record: dict[str, Any]) -> str:
    if kind == "def":
        return encoded(record["definition"]).decode("utf-8")
    if kind == "data":
        return encoded({"data": record.get("data") or {}}).decode("utf-8")
    return "{}"


async def _send(relay: WidgetRelay, widget_id: str, record: dict[str, Any]) -> None:
    """Seal and put every pending kind of one widget; clears what went through.

    A ``RelayError`` leaves the rest pending and propagates.
    """
    account = await keys.ensure(relay)
    signer = device_signing.private_key()
    for kind in list(record.get("pending") or []):
        envelope = crypto.seal_envelope(
            k=account.k, ke=account.ke, kind=kind, rev=int(record["rev"]), widget_id=widget_id,
            body=_body(kind, record), by=relay.device_id(), agent=record.get("agent", ""), signer=signer)
        try:
            await relay.put(envelope)
        except RelayError as exc:
            if exc.code != "STALE_KEY":
                raise
            account = await keys.refresh(relay, account)
            envelope = crypto.seal_envelope(
                k=account.k, ke=account.ke, kind=kind, rev=int(record["rev"]), widget_id=widget_id,
                body=_body(kind, record), by=relay.device_id(), agent=record.get("agent", ""), signer=signer)
            await relay.put(envelope)
        record["pending"].remove(kind)


async def flush() -> dict[str, Any]:
    """Send every widget write still waiting. Safe to call at any time (a relay
    link coming up calls it); returns how many widgets still wait."""
    relay = current_relay()
    async with _write_lock:
        doc = await asyncio.to_thread(_load)
        waiting = [wid for wid, rec in doc["widgets"].items() if rec.get("pending")]
        if relay is None or not waiting:
            return {"waiting": len(waiting)}
        try:
            for widget_id in waiting:
                await _send(relay, widget_id, doc["widgets"][widget_id])
        except (RelayError, keys.NeedsRecoveryCode, ValueError) as exc:
            log.info("agent widgets: %d still waiting (%s)", len(waiting),
                     getattr(exc, "code", type(exc).__name__))
        finally:
            await asyncio.to_thread(_save, doc)
        return {"waiting": sum(1 for rec in doc["widgets"].values() if rec.get("pending"))}


async def _commit(widget_id: str, change: Any) -> dict[str, Any]:
    """Apply ``change(doc)`` to the store, then try to deliver it at once.

    A quota refusal from the relay undoes the change: nothing is stored and
    the agent is told ``quota_full`` with ``which``. Without a relay, or while
    the account's keys or a rotation are not settled, the write is kept and
    reported as waiting; it goes out with the next flush.
    """
    relay = current_relay()
    async with _write_lock:
        doc = await asyncio.to_thread(_load)
        change(doc)
        record = doc["widgets"][widget_id]
        note = ""
        if relay is not None:
            try:
                await _send(relay, widget_id, record)
            except RelayError as exc:
                if exc.code == "QUOTA_FULL":
                    which = exc.details.get("which", "")
                    raise WidgetRefused("quota_full", f"the account's widget quota is full ({which}); the user "
                                        "has been told how to get more room", which=which) from exc
                note = exc.code.lower()
            except keys.NeedsRecoveryCode:
                note = "needs_recovery_code"
            except ValueError:
                # The relay handed over keys that do not check out: nothing is
                # sealed under them; the write waits.
                note = "keys_unverified"
        else:
            note = "no_relay"
        await asyncio.to_thread(_save, doc)
        out = {"ok": True, **_summary(widget_id, record)}
        if record.get("pending"):
            out["waiting_reason"] = note
        return out


async def publish(definition: Any, agent: str) -> dict[str, Any]:
    await _require_enabled()
    scan_for_secrets(definition)
    check_definition(definition)
    widget_id = definition["id"]

    def change(doc: dict[str, Any]) -> None:
        widgets = doc["widgets"]
        record = widgets.get(widget_id)
        live = sum(1 for wid, rec in widgets.items() if not rec.get("removed") and wid != widget_id)
        if (record is None or record.get("removed")) and live >= MAX_WIDGETS:
            raise WidgetRefused("quota_full", f"at most {MAX_WIDGETS} widgets", which="widgets")
        had_data_update = bool(record and not record.get("removed") and "data" in record)
        widgets[widget_id] = {
            "definition": definition,
            "agent": agent,
            "rev": _next_rev(record),
            "updated_at": _now_ms(),
            # A data update sent before would outlive the new definition's own
            # data on the phone, so it is replaced too.
            "pending": ["def", "data"] if had_data_update else ["def"],
        }
        if had_data_update:
            widgets[widget_id]["data"] = definition.get("data") or {}

    return await _commit(widget_id, change)


async def update_data(widget_id: Any, data: Any, agent: str) -> dict[str, Any]:
    await _require_enabled()
    scan_for_secrets({"id": widget_id, "data": data})
    check_id(widget_id, "/id")
    check_data(data)

    def change(doc: dict[str, Any]) -> None:
        record = doc["widgets"].get(widget_id)
        if record is None or record.get("removed"):
            raise WidgetRefused("not_found", "no widget with this id; publish it first")
        record.update({"data": data, "agent": agent, "rev": _next_rev(record), "updated_at": _now_ms()})
        record["pending"] = sorted(set(record.get("pending") or []) | {"data"}, key=crypto.KINDS.index)

    return await _commit(widget_id, change)


async def remove(widget_id: Any, agent: str) -> dict[str, Any]:
    check_id(widget_id, "/id")

    def change(doc: dict[str, Any]) -> None:
        record = doc["widgets"].get(widget_id)
        if record is None or record.get("removed"):
            raise WidgetRefused("not_found", "no widget with this id")
        record.update({"removed": True, "agent": agent, "rev": _next_rev(record), "updated_at": _now_ms(),
                       "pending": ["removed"]})
        record.pop("data", None)

    return await _commit(widget_id, change)


async def removed_on_phone(widget_id: str, rev: int, phone_id: str) -> bool:
    """A paired phone removed this widget (its own signed ``removed``
    envelope, already on the relay): marked removed here, nothing sent. A
    write of this computer's newer than the phone's removal is kept.
    Returns whether anything changed."""
    async with _write_lock:
        doc = await asyncio.to_thread(_load)
        record = doc["widgets"].get(widget_id)
        if record is None or record.get("removed") or int(record.get("rev", 0)) >= rev:
            return False
        record.update({"removed": True, "agent": f"phone:{phone_id}", "rev": rev, "updated_at": _now_ms(),
                       "pending": []})
        record.pop("data", None)
        await asyncio.to_thread(_save, doc)
        return True


async def list_widgets() -> dict[str, Any]:
    doc = await asyncio.to_thread(_load)
    relay = current_relay()
    quota = await relay.quota() if relay is not None else None
    widgets = [_summary(wid, rec) for wid, rec in sorted(doc["widgets"].items()) if not rec.get("removed")]
    out: dict[str, Any] = {"ok": True, "enabled": await publishing_enabled(),
                           "relay": "linked" if relay is not None else "not_linked", "widgets": widgets}
    if quota is not None:
        out["quota"] = quota
    return out


def _reset_for_test() -> None:
    store_path().unlink(missing_ok=True)
