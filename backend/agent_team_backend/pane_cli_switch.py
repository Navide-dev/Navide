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

#: How long the old CLI gets to write its own handoff before the switch goes
#: on with Navide's summary alone.
NOTE_TIMEOUT_S = 90.0
#: A reply shorter than this is not a handoff (an error line, a refusal).
NOTE_MIN_CHARS = 40
#: After the old CLI's turn ends, the window's idle gate wants a short quiet
#: spell before it lets the restart through.
NOTE_SETTLE_S = 3.0
#: Wait outcomes that mean the old CLI finished the turn it was asked for.
_NOTE_DONE = frozenset({"turn_complete", "quiet_period", "ui_status"})
#: request_note reasons after which the request may be in what was gathered.
_NOTE_ASKED = frozenset({"", "timeout", "no-text"})

NOTE_PROMPT = (
    "Navide is about to switch this pane to {new_label}. The new CLI will not see this conversation, "
    "so write it a handoff in under 300 words: the current task, progress so far, next steps, recent "
    "decisions, the files that matter, and anything you still owe someone (messages to answer, work "
    "promised). Do not include API keys, tokens, passwords or any other credential. Reply with the "
    "handoff only; do not run tools or change files."
)


def _refusal(code: str, error: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "error": error, "error_code": code, **extra}


def _account_ok(agent_key: str, account_id: str) -> bool:
    """Whether *account_id* is a CLI account of *agent_key*."""
    from . import app

    doc = app.cli_profiles_store.list()
    return any(str(row.get("id") or "") == account_id and str(row.get("agentKey") or "") == agent_key
               for row in doc.get("profiles") or [])


#: The fixed start of NOTE_PROMPT, to find the request in what was gathered.
_NOTE_MARK = "Navide is about to switch this pane to "
#: The banner Navide's message delivery puts above a message typed into a pane.
_DELIVERY_BANNER = "[→ AGENT-MSG"


def _before_request(tail: str) -> str:
    """The terminal tail up to where the handoff request was typed in."""
    at = tail.find(_NOTE_MARK)
    if at < 0:
        return tail
    banner = tail.rfind(_DELIVERY_BANNER, 0, at)
    cut = tail.rfind("\n", 0, banner if banner >= 0 else at)
    # The rule line drawn above the banner goes too.
    if banner >= 0 and cut > 0:
        rule = tail.rfind("\n", 0, cut)
        if set(tail[rule + 1:cut].strip()) <= {"─"}:
            cut = rule
    return tail[:max(cut, 0)].rstrip()


async def request_note(pane: Any, new_label: str) -> tuple[str, str]:
    """Ask the old CLI to write its own handoff. Returns (note, reason): the
    note, or "" with why there is none — "quota" (its usage limit is hit),
    "login" (signed out), "busy" (not idle), "timeout", "no-text" or
    "unreachable". Never raises: the switch goes on with Navide's summary."""
    from .commander_swap import _host_ctx
    from .mcp_server import server as core

    try:
        reply = await core._ui_request(
            pane.workspace_path, "invoke", caller=core._Caller(kind="host"), route_pane_id=pane.pane_id,
            action="ui.pane.getStatus", args={"paneId": pane.pane_id},
        )
    except Exception:  # noqa: BLE001
        return "", "unreachable"
    status = (reply.get("result") or {}) if reply.get("ok") else {}
    if not status:
        return "", "unreachable"
    until = status.get("usageLimitUntil")
    if isinstance(until, (int, float)) and not isinstance(until, bool) and until > time.time() * 1000:
        return "", "quota"
    if status.get("loginExpired"):
        return "", "login"
    if status.get("status") != "idle":
        return "", "busy"
    try:
        waited = await core.cli_send_and_wait(
            "", NOTE_PROMPT.format(new_label=new_label), _host_ctx(), timeout_s=NOTE_TIMEOUT_S,
            pane_id=pane.pane_id,
        )
    except Exception:  # noqa: BLE001
        log.warning("set_cli: asking %s for a handoff failed", pane.pane_id, exc_info=True)
        return "", "unreachable"
    log.info("set_cli: handoff request to %s: source=%s delivery=%s", pane.pane_id, waited.get("source"),
             waited.get("delivery_status", "delivered"))
    if waited.get("source") == "not_delivered":
        # Still queued: withdraw it, or it would go to the new CLI with the
        # rest of the queue and ask that one for a handoff. Any other status
        # (typed in but unconfirmed, failed) may have reached the old CLI.
        if waited.get("delivery_status") == "queued" and waited.get("msg_key"):
            try:
                cancelled = await core.cli_cancel_message(str(waited["msg_key"]), _host_ctx())
            except Exception:  # noqa: BLE001
                log.warning("set_cli: withdrawing the handoff request to %s failed", pane.pane_id, exc_info=True)
            else:
                if not cancelled.get("ok"):
                    log.warning("set_cli: the handoff request to %s was not withdrawn: %s", pane.pane_id,
                                cancelled.get("error_code") or cancelled.get("error"))
        return "", "timeout"
    if not waited.get("ok") or waited.get("source") not in _NOTE_DONE:
        return "", "timeout"
    text = str((waited.get("last_activity") or {}).get("text") or "").strip()
    if len(text) < NOTE_MIN_CHARS:
        return "", "no-text"
    await asyncio.sleep(NOTE_SETTLE_S)
    return text, ""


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


async def precheck(pane: Any, agent_key: str, account_id: str = "") -> dict[str, Any] | None:
    """The refusal for a switch that cannot happen, or None."""
    from .commander_swap import _missing_clis, _vendor_labels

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
    if agent_key in await asyncio.to_thread(_missing_clis):
        # The new CLI could only fail to start; say so before anything stops.
        return _refusal("cli-not-installed", f"{labels[agent_key]} is not installed on this machine", target=target)
    if account_id and not await asyncio.to_thread(_account_ok, agent_key, account_id):
        return _refusal("unknown-account", f"{account_id!r} is not a {labels[agent_key]} account", target=target)
    return None


async def switch_pane_cli(
    pane: Any, agent_key: str, *, account_id: str = "", caller: Any, who: str, source: str,
    ask_old: bool = True, note: str = "",
) -> dict[str, Any]:
    """Switch *pane* (a resolved registry entry) to *agent_key*, optionally
    on *account_id* (a CLI account id, never a credential). With *ask_old*
    the old CLI is first asked for its own handoff (request_note); without
    one the switch goes on with Navide's summary alone, and `note` in the
    answer says why. A *note* given here (the old CLI wrote it itself) is
    used instead of asking. Caller-side checks (addressing, own pane) are the
    caller's. Returns {ok, target, pane_id, agent_key, handoff_path, note,
    commander?} or {ok: false, error, error_code}."""
    from .commander_swap import _vendor_labels
    from .mcp_server import server as core

    agent_key = str(agent_key or "").strip()
    account_id = str(account_id or "").strip()
    target = pane.qualified_name
    refused = await precheck(pane, agent_key, account_id)
    if refused is not None:
        await asyncio.to_thread(_audit, pane, who, agent_key, source=source, refused=refused["error_code"])
        return refused
    labels = await asyncio.to_thread(_vendor_labels)
    if pane.pane_id in _IN_FLIGHT:
        return _refusal("switch-in-progress", "a CLI switch for this pane is already running", target=target)
    _IN_FLIGHT.add(pane.pane_id)
    try:
        from . import commander_service

        old_label = labels.get(pane.agent_key, pane.agent_key or "the previous CLI")
        new_label = labels[agent_key]
        commander_id = await asyncio.to_thread(commander_service.current().store.commander_of_body, pane.pane_id)
        if note.strip():
            why = ""
        else:
            note, why = await request_note(pane, new_label) if ask_old else ("", "skipped")
        # Read now: the conversation log is found through the old pane's live
        # registration, which goes when its CLI stops.
        src = await cli_handoff.gather(
            pane_id=pane.pane_id, name=pane.name, workspace=pane.workspace_path, agent_key=pane.agent_key,
            old_label=old_label, new_label=new_label, commander_id=commander_id, note=note,
        )
        if why in _NOTE_ASKED:
            # The request (and any answer) is in the log too: the note carries
            # the answer, and the request is Navide's own, not the pane's work.
            src.turns = [t for t in src.turns if _NOTE_MARK not in str(t.get("prompt_full") or t.get("prompt") or "")]
            src.incoming = [r for r in src.incoming if _NOTE_MARK not in str(r.get("content") or "")]
            src.pty_tail = _before_request(src.pty_tail)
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
        payload = (reply.get("result") or {}) if reply.get("ok") else {}
        if not payload.get("ok"):
            # No CLI will read this handoff.
            await asyncio.to_thread(cli_handoff.discard, path)
        if not reply.get("ok"):
            code = str(reply.get("error_code") or "ui_action_failed")
            await asyncio.to_thread(_audit, pane, who, agent_key, source=source, refused=code)
            return _refusal(code, str(reply.get("error") or "the window owning this pane did not answer"), target=target)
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
                                  "handoff_path": str(path), "note": "written" if note else why}
        if payload.get("kickoffStatus"):
            # sent / failed: typed into a roleless pane here; with-role: role
            # injection sends it after the role prompt.
            answer["kickoff_status"] = str(payload["kickoffStatus"])
        if commander_id:
            answer["commander"] = commander_id
        return answer
    finally:
        _IN_FLIGHT.discard(pane.pane_id)


__all__ = ["precheck", "request_note", "switch_pane_cli"]
