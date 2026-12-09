"""Switch a running pane to another CLI in place (0.2.55).

The pane keeps its place, its name, its chat bindings, its schedules and its
queued messages; only the CLI behind it changes (Claude Code to Codex, say).
The new CLI starts a new conversation, so before the old one is stopped a
handoff is written from what Navide already keeps (cli_handoff) and given to
the new CLI as its first message. A commander also carries its identity, duty
and memory, and its record follows the new CLI.

Shared by every way in: the MCP tool, the chat /cli command and the window's
own menus. The window does the restart (ui.pane.setCli); a pane that is not
idle is refused there, and a restart that fails brings the old CLI back.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from . import cli_handoff

log = logging.getLogger(__name__)

_TERMINAL = "terminal"
#: Panes with a switch in flight; a second request is refused, not queued.
_IN_FLIGHT: set[str] = set()


def _refusal(code: str, error: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "error": error, "error_code": code, **extra}


def _account_ok(agent_key: str, account_id: str) -> bool:
    """Whether *account_id* is a CLI account of *agent_key*."""
    from . import app

    doc = app.cli_profiles_store.list()
    return any(str(row.get("id") or "") == account_id and str(row.get("agentKey") or "") == agent_key
               for row in doc.get("profiles") or [])


def _commander_part(commander_id: str, old_label: str, new_label: str) -> str:
    """A commander's identity, duty, memory and skills for the kickoff."""
    from . import commander_service
    from .commander_swap import build_kickoff

    svc = commander_service.current()
    c = svc.store.get(commander_id)
    text, _cut = build_kickoff(svc, c, old_body=None, old_label=old_label, new_label=new_label, retire_old=False)
    # build_kickoff speaks for a new pane; here the pane is the same one and
    # its conversation is summarised below.
    return text.replace(
        "Your name, duty, memory, skills and bindings carried over; the previous CLI's conversation did not.",
        "Your name, duty, memory, skills and bindings carried over; a summary of the previous conversation follows.",
    )


def _follow_commander(commander_id: str, pane_id: str, workspace: str, agent_key: str, account_id: str) -> None:
    """The commander's record now names the new CLI on the replacement pane.
    A model chosen for the old CLI means nothing to the new one."""
    from . import commander_service

    svc = commander_service.current()
    svc.store.attach_body(commander_id, pane_id=pane_id, workspace=workspace, agent_key=agent_key, now=svc._now())
    svc.store.update(commander_id, {"agent_key": agent_key, "account_id": account_id, "model": ""}, now=svc._now())


def _audit(pane: Any, who: str, agent_key: str, *, source: str, refused: str = "") -> None:
    from .guard import runtime as guard_runtime

    by = f"by agent {who} via MCP" if source == "agent" else (
        f"by {who} via chat" if source == "channel" else f"by {who}")
    what = f"{pane.agent_key or '?'} -> {agent_key}"
    try:
        guard_runtime.store().audit_add({
            "ts": time.time(), "pane_id": pane.pane_id, "vendor": pane.agent_key or "",
            "source": source, "tool": "set_cli",
            "excerpt": (f"CLI switch {by} refused ({refused}): {what}" if refused
                        else f"CLI switched {by}: {what}")[:500],
            "level": "normal", "action": "allow", "rule_ids": [], "tainted": False,
        })
    except Exception:  # noqa: BLE001 - the switch itself already happened
        log.warning("set_cli: audit write failed", exc_info=True)


async def switch_pane_cli(
    pane: Any, agent_key: str, *, account_id: str = "", caller: Any, who: str, source: str, note: str = "",
) -> dict[str, Any]:
    """Switch *pane* (a resolved registry entry) to *agent_key*, optionally
    on *account_id* (a CLI account id, never a credential). Caller-side checks
    (addressing, own pane) are the caller's. Returns {ok, target, pane_id,
    agent_key, handoff_path, commander?} or {ok: false, error, error_code}."""
    from .commander_swap import _vendor_labels
    from .mcp_server import server as core

    agent_key = str(agent_key or "").strip()
    account_id = str(account_id or "").strip()
    target = pane.qualified_name
    if pane.agent_key == _TERMINAL:
        return _refusal("not-agent-pane", "a terminal pane is a plain shell — it has no CLI to switch", target=target)
    labels = await asyncio.to_thread(_vendor_labels)
    if agent_key not in labels:
        return _refusal("unknown-cli", f"unknown CLI {agent_key!r}; one of: {', '.join(sorted(labels))}",
                        target=target)
    if agent_key == pane.agent_key and not account_id:
        return _refusal("same-cli", f"the pane already runs {labels[agent_key]}", target=target)
    if account_id and not await asyncio.to_thread(_account_ok, agent_key, account_id):
        return _refusal("unknown-account", f"{account_id!r} is not a {labels[agent_key]} account", target=target)
    if pane.pane_id in _IN_FLIGHT:
        return _refusal("switch-in-progress", "a CLI switch for this pane is already running", target=target)
    _IN_FLIGHT.add(pane.pane_id)
    try:
        from . import commander_service

        old_label = labels.get(pane.agent_key, pane.agent_key or "the previous CLI")
        new_label = labels[agent_key]
        commander_id = await asyncio.to_thread(commander_service.current().store.commander_of_body, pane.pane_id)
        # Read now: the conversation log is found through the old pane's live
        # registration, which goes when its CLI stops.
        src = await cli_handoff.gather(
            pane_id=pane.pane_id, name=pane.name, workspace=pane.workspace_path, agent_key=pane.agent_key,
            old_label=old_label, new_label=new_label, commander_id=commander_id, note=note,
        )
        path = await asyncio.to_thread(cli_handoff.write_full, src, pane.pane_id)
        head = ""
        if commander_id:
            head = await asyncio.to_thread(_commander_part, commander_id, old_label, new_label)
        budget = max(2000, cli_handoff.KICKOFF_BUDGET - len(head))
        kickoff = (head + "\n\n" if head else "") + cli_handoff.kickoff_section(src, str(path), budget)
        reply = await core._ui_request(
            pane.workspace_path, "invoke", caller=caller, route_pane_id=pane.pane_id, action="ui.pane.setCli",
            args={"paneId": pane.pane_id, "agentKey": agent_key, "profileId": account_id, "kickoff": kickoff},
        )
        if not reply.get("ok"):
            return _refusal(str(reply.get("error_code") or "ui_action_failed"),
                            str(reply.get("error") or "the window owning this pane did not answer"), target=target)
        payload = reply.get("result") or {}
        if not payload.get("ok"):
            extra = {k: payload[k] for k in ("hold", "restored") if k in payload}
            code = str(payload.get("error_code") or "set-cli-failed")
            await asyncio.to_thread(_audit, pane, who, agent_key, source=source, refused=code)
            return _refusal(code, str(payload.get("error") or "the switch did not happen"), target=target, **extra)
        new_pane_id = str(payload.get("paneId") or pane.pane_id)
        if commander_id:
            try:
                await asyncio.to_thread(_follow_commander, commander_id, new_pane_id, pane.workspace_path,
                                        agent_key, account_id)
            except Exception:  # noqa: BLE001 - the pane switched; the record catches up on the next swap
                log.exception("set_cli: commander %s did not follow pane %s", commander_id, new_pane_id)
        await asyncio.to_thread(_audit, pane, who, agent_key, source=source)
        answer: dict[str, Any] = {"ok": True, "target": target, "pane_id": new_pane_id, "agent_key": agent_key,
                                  "handoff_path": str(path)}
        if commander_id:
            answer["commander"] = commander_id
        return answer
    finally:
        _IN_FLIGHT.discard(pane.pane_id)


__all__ = ["switch_pane_cli"]
