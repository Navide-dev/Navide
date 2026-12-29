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
import uuid
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any

from . import cli_handoff

log = logging.getLogger(__name__)

_TERMINAL = "terminal"
#: Panes with a switch in flight; a second request is refused, not queued.
_IN_FLIGHT: set[str] = set()

#: Panes on a new CLI that has not taken its handoff yet, and the CLI each came
#: from: moving one back there resumes that CLI's conversation (_go_back).
_CAME_FROM: dict[str, str] = {}

#: CLIs Navide runs only as ACP panes (frontend lib/acpOnlyAgents.ts): not in
#: the list of CLIs to switch to, except for a pane that ran one.
_ACP_ONLY = {"gemini": "Gemini CLI"}

#: Panes that ran an ACP-only CLI before the one they are on, and which. Until
#: Navide restarts.
_RAN_ACP_ONLY: dict[str, str] = {}

#: Panes whose old CLI is being waited for: the switch's own id, and what is set
#: to stop waiting (cancel).
_ASKING: dict[str, tuple[str, asyncio.Event]] = {}
#: Work seen through on its own: the request of a cancelled switch, so one still
#: queued is withdrawn, and what the chats are told.
_LEFT: set[asyncio.Task[Any]] = set()

#: Those among them whose chats heard that the handoff is not in yet: they hear
#: once more when it is.
_HEARD_WAITING: set[str] = set()

#: How long the old CLI gets to write its own handoff before the switch goes
#: on with Navide's summary alone.
NOTE_TIMEOUT_S = 90.0
#: How much longer it gets while it is still answering, looked at every
#: NOTE_LOOK_S: the window refuses to restart a pane in the middle of a turn.
NOTE_MORE_S = 90.0
NOTE_LOOK_S = 5.0
#: A turn can end a little before its text is read: how long that is waited for.
NOTE_TEXT_S = 10.0
#: Waited for this long, the pane's chats are told: within the first minute.
NOTE_TELL_S = 55.0
#: A reply shorter than this is not a handoff (an error line, a refusal).
NOTE_MIN_CHARS = 40
#: After the old CLI's turn ends, the window's idle gate wants a short quiet
#: spell before it lets the restart through.
NOTE_SETTLE_S = 3.0
#: Wait outcomes that mean the old CLI finished the turn it was asked for.
_NOTE_DONE = frozenset({"turn_complete", "quiet_period", "ui_status"})
#: request_note reasons after which the request may be in what was gathered.
_NOTE_ASKED = frozenset({"", "timeout", "still-writing", "no-text"})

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


class _Asked:
    """A pane asked for a handoff whose turn was not read to its end yet."""

    def __init__(self, agent_key: str, text: str) -> None:
        self.agent_key, self.at = agent_key, time.time()
        self.text = text  # the request, as it was sent
        self.session = ""  # the conversation the request was read in
        self.others = False  # another prompt was read since, and not the request


#: By the pane's id when it was asked. Kept past the switch: the log's end of that
#: turn can be read after the new CLI is in.
_ASKED: dict[str, _Asked] = {}


def is_request(pane_id: str, text: str) -> bool:
    """Whether a message to a pane is the request for a handoff it was just sent: the
    whole of it, as any pane can write one that opens the same."""
    asked = _asked(pane_id)[1]
    return asked is not None and text.strip() == asked.text.strip()


def _asked(pane_id: str) -> tuple[str, _Asked | None]:
    from . import agent_messaging

    return next(((i, _ASKED[i]) for i in (pane_id, *agent_messaging.former_ids(pane_id)) if i in _ASKED), ("", None))


def asked_for_handoff(pane_id: str) -> bool:
    """Whether a turn of the pane that Claude's Stop hook says is over may be the
    handoff: the log, which holds the prompt, tells (handoff_ended)."""
    asked = _asked(pane_id)[1]
    return asked is not None and asked.agent_key == "claude" and not asked.others


def prompt_read(pane_id: str, session_id: str, text: str, wall: float | None) -> None:
    """The log's reader came to a prompt of the pane."""
    key, asked = _asked(pane_id)
    if asked is None:
        return
    if asked.session and asked.session == session_id:
        if asked.text.strip() not in text:  # else the request itself, recorded twice
            del _ASKED[key]  # that turn is over, whatever it said
    elif _NOTE_MARK in text:
        asked.session, asked.others = session_id, False
    elif wall is None or wall >= asked.at:
        asked.others = True


def handoff_ended(pane_id: str, agent_key: str, session_id: str, text: str, wall: float | None) -> bool:
    """Whether a turn end that was read is the handoff Navide asked for: no reply to
    anyone. By its prompt; a CLI whose records hold none goes by the time."""
    key, asked = _asked(pane_id)
    if asked is None:
        return False
    if asked.session:
        mine = asked.session == session_id
    else:
        mine = not asked.others and asked.agent_key == agent_key and (wall is None or wall >= asked.at)
    if mine and text.strip():  # a textless end may be followed by the words
        del _ASKED[key]
    return mine


def _forget_asked_before(pane_id: str) -> None:
    """What the pane was asked under its earlier ids is over: another CLI ran in it since."""
    from . import agent_messaging

    for former in agent_messaging.former_ids(pane_id):
        _ASKED.pop(former, None)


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


async def _pane_status(pane: Any) -> dict[str, Any]:
    """What the window says of *pane*; {} when it does not answer."""
    from .mcp_server import server as core

    try:
        reply = await core._ui_request(
            pane.workspace_path, "invoke", caller=core._Caller(kind="host"), route_pane_id=pane.pane_id,
            action="ui.pane.getStatus", args={"paneId": pane.pane_id},
        )
    except Exception:  # noqa: BLE001
        return {}
    return (reply.get("result") or {}) if reply.get("ok") else {}


def _cannot_answer(status: dict[str, Any]) -> str:
    """"quota" or "login" when that is what keeps a pane's CLI from answering."""
    until = status.get("usageLimitUntil")
    if isinstance(until, (int, float)) and not isinstance(until, bool) and until > time.time() * 1000:
        return "quota"
    return "login" if status.get("loginExpired") else ""


def _end_not_seen(pane_id: str) -> bool:
    """Whether the last thing on record of the pane is not the end of a turn."""
    from . import app

    activity = app.pane_activity(pane_id)
    return bool(activity and activity["event_type"] != "turn_complete")


def _turn_open(pane_id: str) -> bool:
    """Whether the pane is on record as in a turn, which a screen that shows
    nothing new for a while, or not yet, does not say."""
    from . import agent_messaging

    entry = agent_messaging.get(pane_id)
    return bool(entry and entry.busy) and _end_not_seen(pane_id)


async def _wait_more(pane: Any, waited: dict[str, Any], stop: asyncio.Event) -> dict[str, Any]:
    """The old CLI was still in its turn when its time was up: wait on, for up
    to NOTE_MORE_S. So is one whose screen only looks idle (_turn_open); that
    may be a turn end that got lost, so at the limit its wait ends as it would
    have, and the window decides. And so is one whose record is too old to count
    while its screen still runs: the window would let the switch through, so at the
    limit it is refused here (still_running). One stopped on its usage limit, a sign-in or anything that
    waits for the user is not answering. Never interrupts it."""
    from .commander_swap import _host_ctx
    from .mcp_server import server as core

    deadline = time.monotonic() + NOTE_MORE_S
    while not stop.is_set():
        quiet = waited.get("source") == "ui_status" and _turn_open(pane.pane_id)
        old = waited.get("source") == "quiet_period" and _end_not_seen(pane.pane_id)
        if not quiet and not old and (waited.get("source") != "timeout" or waited.get("reason") != "busy"):
            break
        left = deadline - time.monotonic()
        if left <= 0 and not old:
            return waited if quiet else {**waited, "still_writing": True}
        status = await _pane_status(pane)
        if status.get("status") not in (("running",) if old else ("running", "idle")) or _cannot_answer(status) or any(
                status.get(k) for k in ("signInOnScreen", "loginStep", "limitMenuOnScreen")):
            break
        if left <= 0:
            return {**waited, "still_running": True}
        if quiet or old:  # it would answer at once
            await asyncio.sleep(min(NOTE_LOOK_S, left))
        waited = await core.cli_wait_idle("", _host_ctx(), timeout_s=min(NOTE_LOOK_S, left), pane_id=pane.pane_id)
    if waited.get("text_pending") and not stop.is_set():
        waited = await core.cli_wait_idle("", _host_ctx(), timeout_s=NOTE_TEXT_S, pane_id=pane.pane_id)
    return waited


def cancel(pane_id: str, run: str = "") -> bool:
    """Call off the switch of *pane_id* (only the one with the id *run*, when
    given) while its old CLI is still being waited for. False once that is over:
    the new CLI is on its way, or none is."""
    asking, stop = _ASKING.get(pane_id) or ("", None)
    if stop is None or stop.is_set() or run not in ("", asking):
        return False
    stop.set()
    return True


def _in_background(work: Coroutine[Any, Any, Any]) -> asyncio.Task[Any]:
    task = asyncio.create_task(work)
    _LEFT.add(task)
    task.add_done_callback(_LEFT.discard)
    return task


async def _ask_old(pane: Any, run: str, old_label: str, new_label: str) -> tuple[str, str]:
    """request_note, until the user calls it off (cancel): then ("", "cancelled").
    The pane's chats hear of it when it takes long."""
    from . import channels

    manager = channels.get_manager()
    stop = asyncio.Event()
    _ASKING[pane.pane_id] = (run, stop)
    asked = asyncio.create_task(request_note(pane, new_label, stop))
    stopped = asyncio.create_task(stop.wait())
    try:
        done, _ = await asyncio.wait({asked, stopped}, return_when=asyncio.FIRST_COMPLETED, timeout=NOTE_TELL_S)
        if not done:
            if manager is not None:
                _in_background(manager.notify_switch_writing(run, pane.pane_id, pane.name, old_label, new_label))
            await asyncio.wait({asked, stopped}, return_when=asyncio.FIRST_COMPLETED)
        if stop.is_set():
            _LEFT.add(asked)
            asked.add_done_callback(_LEFT.discard)
            return "", "cancelled"
        return asked.result()
    finally:
        stopped.cancel()
        _ASKING.pop(pane.pane_id, None)
        if manager is not None:
            _in_background(manager.switch_written(run, cancelled=stop.is_set()))


async def request_note(pane: Any, new_label: str, stop: asyncio.Event) -> tuple[str, str]:
    """Ask the old CLI to write its own handoff. Returns (note, reason): the
    note, or "" with why there is none — "quota" (its usage limit is hit),
    "login" (signed out), "busy" (not idle), "timeout", "no-text" or
    "unreachable". Never raises: the switch goes on with Navide's summary, but
    not after "still-running"."""
    from .commander_swap import _host_ctx
    from .mcp_server import server as core

    _forget_asked_before(pane.pane_id)
    status = await _pane_status(pane)
    if not status:
        return "", "unreachable"
    if why := _cannot_answer(status):
        return "", why
    if status.get("status") != "idle":
        return "", "busy"
    prompt = NOTE_PROMPT.format(new_label=new_label)
    asked = _ASKED[pane.pane_id] = _Asked(pane.agent_key, prompt)
    waited: dict[str, Any] = {}
    try:
        waited = await core.cli_send_and_wait(
            "", prompt, _host_ctx(), timeout_s=NOTE_TIMEOUT_S,
            pane_id=pane.pane_id,
        )
        if not waited.get("ok") or waited.get("delivery_status") in ("failed", "rejected"):
            asked.others = True  # it did not arrive: a turn end is the handoff only if its prompt says so
        waited = {**waited, **await _wait_more(pane, waited, stop)}
    except Exception:  # noqa: BLE001
        asked.others = asked.others or not waited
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
                if cancelled.get("ok"):
                    _ASKED.pop(pane.pane_id, None)
                else:
                    log.warning("set_cli: the handoff request to %s was not withdrawn: %s", pane.pane_id,
                                cancelled.get("error_code") or cancelled.get("error"))
        return "", "timeout"
    if waited.get("ok") and waited.get("still_running"):
        return "", "still-running"
    if waited.get("ok") and waited.get("still_writing"):
        return "", "still-writing"
    if not waited.get("ok") or waited.get("source") not in _NOTE_DONE:
        return "", "timeout"
    text = str((waited.get("last_activity") or {}).get("text") or "").strip()
    await asyncio.sleep(NOTE_SETTLE_S)  # after an answer too short to use as well
    if len(text) < NOTE_MIN_CHARS:
        return "", "no-text"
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


def _ran_acp_only(pane_id: str) -> str:
    from . import agent_messaging

    return next((_RAN_ACP_ONLY[i] for i in (pane_id, *agent_messaging.former_ids(pane_id)) if i in _RAN_ACP_ONLY), "")


def _note_acp_only(old_id: str, old_key: str, new_id: str) -> None:
    """The pane *old_id*, on *old_key*, is *new_id* now."""
    ran = old_key if old_key in _ACP_ONLY else _ran_acp_only(old_id)
    if ran:
        _RAN_ACP_ONLY[new_id] = ran


def way_back_label(pane_id: str) -> dict[str, str]:
    """The ACP-only CLI *pane_id* ran before and can move to again, as
    {agent_key: label}; empty for every other pane."""
    from . import agent_messaging
    from .acp_vendors import acp_launch

    key = _ran_acp_only(pane_id)
    if not key and _CAME_FROM.get(pane_id) in _ACP_ONLY:  # after a restart, while its handoff waits
        key = _CAME_FROM[pane_id]
    pane = agent_messaging.current(pane_id)
    if not key or acp_launch(key) is None or (pane is not None and pane.agent_key == key):
        return {}
    return {key: _ACP_ONLY[key]}


async def precheck(pane: Any, agent_key: str, account_id: str = "") -> dict[str, Any] | None:
    """The refusal for a switch that cannot happen, or None."""
    from .commander_swap import _missing_clis, _vendor_labels

    agent_key = str(agent_key or "").strip()
    account_id = str(account_id or "").strip()
    target = pane.qualified_name
    if pane.agent_key == _TERMINAL:
        return _refusal("not-agent-pane", "a terminal pane is a plain shell — it has no CLI to switch", target=target)
    labels = {**await asyncio.to_thread(_vendor_labels), **way_back_label(pane.pane_id)}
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


async def _go_back(pane: Any, agent_key: str, *, caller: Any, who: str, source: str) -> dict[str, Any] | None:
    """Put back the CLI *pane* came from, with its conversation: the new one
    never took the handoff, so there is nothing to hand over. None when the
    window has no such switch any more; the ordinary one goes ahead then."""
    from .mcp_server import server as core

    reply = await core._ui_request(
        pane.workspace_path, "invoke", caller=caller, route_pane_id=pane.pane_id, action="ui.pane.setCli",
        args={"paneId": pane.pane_id, "agentKey": agent_key, "back": True, **({"chatsTold": True} if source == "channel" else {})},
    )
    payload = (reply.get("result") or {}) if reply.get("ok") else {}
    if payload.get("error_code") == "no-way-back":
        _CAME_FROM.pop(pane.pane_id, None)
        return None
    target = pane.qualified_name
    if not payload.get("ok"):
        code = str(payload.get("error_code") or reply.get("error_code") or "ui_action_failed")
        await asyncio.to_thread(_audit, pane, who, agent_key, source=source, refused=code)
        return _refusal(code, str(payload.get("error") or reply.get("error") or "the switch did not happen"),
                        target=target, **({"restored": payload["restored"]} if "restored" in payload else {}),
                        **({"not_back": "asked"} if payload.get("handoffQueued") else {}),
                        **({"handoff_unsure": True} if payload.get("handoffUnsure") else {}))
    new_pane_id = str(payload.get("paneId") or pane.pane_id)
    await came_back(pane.pane_id, new_pane_id, pane.workspace_path, agent_key)
    await asyncio.to_thread(_audit, pane, who, agent_key, source=source)
    return {"ok": True, "target": target, "pane_id": new_pane_id, "agent_key": agent_key, "resumed": True, "note": ""}


async def came_back(pane_id: str, new_pane_id: str, workspace: str, agent_key: str) -> None:
    """The CLI a pane was switched from is back in it, as *new_pane_id*."""
    from . import commander_service

    _CAME_FROM.pop(pane_id, None)
    _HEARD_WAITING.discard(pane_id)
    for known in (pane_id, new_pane_id):  # its earlier ids may have moved along already
        _forget_asked_before(known)
    _note_acp_only(pane_id, "", new_pane_id)
    try:
        of_body = commander_service.current().store.commander_of_body
        # It may have moved along already, when the pane registered under its new id.
        commander_id = await asyncio.to_thread(of_body, pane_id) or await asyncio.to_thread(of_body, new_pane_id)
        if commander_id:
            await asyncio.to_thread(_follow_commander, commander_id, new_pane_id, workspace, agent_key, "")
    except Exception:  # noqa: BLE001 - the pane is back; the record catches up on the next swap
        log.exception("set_cli: the commander of pane %s did not follow it back", new_pane_id)


async def handoff_state(
    pane: Any, state: str, *, screen: str = "", came_from: str = "", withheld: bool = False,
    approval: str = "",
) -> None:
    """What the window saw of a handoff after its switch answered "waiting":
    stopped / starting (still not in), sent / unverified / failed (how it
    ended), restored (the new CLI ended first, the old one is back),
    undelivered (the old one is back because the handoff could not go in any
    more after a restart) or not-back (the old one, *came_from*, did not start
    again: the new one stays, the handoff first in its queue; not-back-unsure:
    not queued, it may be in already). waiting: the pane came back with its handoff still
    to go in, from the CLI *came_from*. *withheld*: stopped on a screen whose
    text stays on this computer; *approval*: the tool's approval box it is on. What the
    user has to know goes to the pane's chats."""
    from . import agent_messaging, channels
    from .commander_swap import _vendor_labels

    old_id = pane.pane_id
    heard = pane.pane_id in _HEARD_WAITING
    if state == "waiting":
        if came_from:
            _CAME_FROM[pane.pane_id] = came_from
        for former in agent_messaging.former_ids(pane.pane_id):
            if former in _HEARD_WAITING:
                _HEARD_WAITING.discard(former)
                _HEARD_WAITING.add(pane.pane_id)
        return
    if state in ("restored", "undelivered"):
        old_id = next((i for i in (pane.pane_id, *agent_messaging.former_ids(pane.pane_id)) if i in _CAME_FROM), pane.pane_id)
        await came_back(old_id, pane.pane_id, pane.workspace_path, pane.agent_key)
    elif state in ("sent", "unverified", "failed", "not-back", "not-back-unsure"):
        _CAME_FROM.pop(pane.pane_id, None)
        _HEARD_WAITING.discard(pane.pane_id)
    manager = channels.get_manager()
    if manager is None or (state == "sent" and not heard):
        return
    if state in ("stopped", "starting"):
        _HEARD_WAITING.add(pane.pane_id)
        await manager.notify_switch_stalled(pane.pane_id, pane.name, pane.workspace_path, pane.spawned_by or "",
                                            screen=screen if state == "stopped" else "",
                                            withheld=withheld and state == "stopped", approval=approval)
        return
    labels = await asyncio.to_thread(_vendor_labels)
    label = labels.get(pane.agent_key, pane.agent_key)
    where = (pane.workspace_path, pane.spawned_by or "")
    if state == "sent":
        await manager.notify_switch_delivered(pane.pane_id, *where, label)
        return
    if state == "unverified":
        await manager.notify_switch_unverified(pane.pane_id, *where, label)
        return
    if state in ("not-back", "not-back-unsure"):
        await manager.notify_switch_not_back(pane.pane_id, *where, labels.get(came_from, came_from), label,
                                             unsure=state == "not-back-unsure")
        return
    await manager.notify_cli_switch_failed(
        pane.pane_id, "switch-spawn-failed" if state == "restored" else "kickoff-failed",
        restored=state in ("restored", "undelivered"), current=label,
        workspace_path=where[0], parent_pane_id=where[1])


def closed_key(agent_key: str, account_id: str = "") -> dict[str, Any] | None:
    """The refusal of an agent's switch that would put the pane on a key
    agents may not use, or None. With no account named the pane goes to the
    account in use, not to the one for new panes. Blocking."""
    from . import api_key_accounts, app
    from .mcp_server import open_agent_account

    agent_key, account_id = str(agent_key or "").strip(), str(account_id or "").strip()
    if not account_id:
        account_id = str((app.cli_profiles_store.list().get("defaults") or {}).get(agent_key) or "")
        if not api_key_accounts.is_api_key(app.cli_profiles_store.get(account_id)):
            return None
    refused = open_agent_account.key_refusal(agent_key, account_id)
    if refused is None:
        return None
    return _refusal("agents-not-allowed", refused["error"].removesuffix("; no pane was opened"))


async def switch_pane_cli(pane: Any, agent_key: str, **kw: Any) -> dict[str, Any]:
    """_switch, and word of how it ended where the chats heard that it takes long."""
    from . import channels

    run = uuid.uuid4().hex  # another switch of the pane, a refused one too, is not this one
    out: dict[str, Any] = {"ok": False}
    try:
        out = await _switch(pane, agent_key, run=run, **kw)
        return out
    finally:
        if (manager := channels.get_manager()) is not None:
            # Before anything is awaited: the handoff may be in before the chats' messages are changed.
            if out.get("kickoff_status") in ("waiting", "with-role") and manager.switch_heard(run):
                _HEARD_WAITING.add(out["pane_id"])  # those chats read that it is not in yet
            _in_background(manager.switch_over(run, out))


def _heard(run: str) -> bool:
    from . import channels

    manager = channels.get_manager()
    return manager is not None and manager.switch_heard(run)


async def _switch(
    pane: Any, agent_key: str, *, run: str, account_id: str = "", caller: Any, who: str, source: str,
    ask_old: bool = True, note: str = "", on_asking: Callable[[bool], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    """Switch *pane* (a resolved registry entry) to *agent_key*, optionally
    on *account_id* (a CLI account id, never a credential). With *ask_old*
    the old CLI is first asked for its own handoff (request_note); without
    one the switch goes on with Navide's summary alone, and `note` in the
    answer says why. A *note* given here (the old CLI wrote it itself) is
    used instead of asking. *on_asking* hears when the wait for the old CLI
    begins (True) and ends (False); cancel() counts in between. Caller-side
    checks (addressing, own pane) are the caller's. *run* is the switch's own id.
    Returns {ok, target, pane_id, agent_key, handoff_path, note, commander?} or {ok: false, error, error_code}."""
    from .commander_swap import _vendor_labels
    from .mcp_server import server as core

    agent_key = str(agent_key or "").strip()
    account_id = str(account_id or "").strip()
    target = pane.qualified_name
    refused = await precheck(pane, agent_key, account_id)
    if refused is None and source == "agent":
        refused = await asyncio.to_thread(closed_key, agent_key, account_id)
    if refused is not None:
        await asyncio.to_thread(_audit, pane, who, agent_key, source=source, refused=refused["error_code"])
        return refused
    # The CLI passed the check, so an ACP-only one has its label here too.
    labels = {**await asyncio.to_thread(_vendor_labels), **way_back_label(pane.pane_id)}
    if pane.pane_id in _IN_FLIGHT:
        return _refusal("switch-in-progress", "a CLI switch for this pane is already running", target=target)
    _IN_FLIGHT.add(pane.pane_id)
    try:
        from . import commander_service

        if agent_key == _CAME_FROM.get(pane.pane_id) and not account_id:
            back = await _go_back(pane, agent_key, caller=caller, who=who, source=source)
            if back is not None:
                return back

        old_label = labels.get(pane.agent_key, pane.agent_key or "the previous CLI")
        new_label = labels[agent_key]
        commander_id = await asyncio.to_thread(commander_service.current().store.commander_of_body, pane.pane_id)
        if note.strip():
            why = ""
        else:
            note, why = "", "skipped"
            if ask_old:
                if on_asking is not None:
                    await on_asking(True)
                note, why = await _ask_old(pane, run, old_label, new_label)
                if on_asking is not None:
                    await on_asking(False)
            if why == "cancelled":
                await asyncio.to_thread(_audit, pane, who, agent_key, source=source, refused="switch-cancelled")
                return _refusal("switch-cancelled", "the user called the switch off", target=target)
            if why == "still-running":
                await asyncio.to_thread(_audit, pane, who, agent_key, source=source, refused="pane-busy")
                return _refusal("pane-busy", "the pane is not idle (still writing its handoff); wait and retry",
                                target=target, hold="mid-turn", still_writing=True)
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
        if source == "agent":
            # Asking the old CLI can take NOTE_TIMEOUT_S, and the key's setting
            # or the active account may have changed. Nothing is stopped yet.
            refused = await asyncio.to_thread(closed_key, agent_key, account_id)
            if refused is not None:
                await asyncio.to_thread(_audit, pane, who, agent_key, source=source, refused=refused["error_code"])
                return {**refused, "target": target}
        path = await asyncio.to_thread(cli_handoff.write_full, src, pane.pane_id)
        head = ""
        if commander_id:
            head = await asyncio.to_thread(_commander_part, commander_id, old_label, new_label)
        budget = max(2000, cli_handoff.KICKOFF_BUDGET - len(head))
        kickoff = (head + "\n\n" if head else "") + cli_handoff.kickoff_section(src, str(path), budget)
        reply = await core._ui_request(
            pane.workspace_path, "invoke", caller=caller, route_pane_id=pane.pane_id, action="ui.pane.setCli",
            args={"paneId": pane.pane_id, "agentKey": agent_key, "profileId": account_id, "kickoff": kickoff,
                  **({"byUser": True} if source in ("user", "channel") else {}),
                  **({"acp": True} if agent_key in _ACP_ONLY else {}),
                  # Its chats read how it ended in the answer (switch_over), not from the window as well.
                  **({"chatsTold": True} if source == "channel" or _heard(run) else {})},
        )
        payload = (reply.get("result") or {}) if reply.get("ok") else {}
        if not payload.get("ok") and not payload.get("handoffQueued"):
            # No CLI will read this handoff.
            await asyncio.to_thread(cli_handoff.discard, path)
        if not reply.get("ok"):
            code = str(reply.get("error_code") or "ui_action_failed")
            await asyncio.to_thread(_audit, pane, who, agent_key, source=source, refused=code)
            return _refusal(code, str(reply.get("error") or "the window owning this pane did not answer"), target=target)
        if not payload.get("ok"):
            extra = {k: payload[k] for k in ("hold", "restored") if k in payload}
            if payload.get("handoffQueued"):
                extra["not_back"] = "itself"
                if payload.get("handoffUnsure"):
                    extra["handoff_unsure"] = True
            code = str(payload.get("error_code") or "set-cli-failed")
            if why == "still-writing" and payload.get("hold") == "mid-turn":
                extra["still_writing"] = True
            await asyncio.to_thread(_audit, pane, who, agent_key, source=source, refused=code)
            return _refusal(code, str(payload.get("error") or "the switch did not happen"), target=target, **extra)
        new_pane_id = str(payload.get("paneId") or pane.pane_id)
        if commander_id:
            try:
                await asyncio.to_thread(_follow_commander, commander_id, new_pane_id, pane.workspace_path,
                                        agent_key, account_id)
            except Exception:  # noqa: BLE001 - the pane switched; the record catches up on the next swap
                log.exception("set_cli: commander %s did not follow pane %s", commander_id, new_pane_id)
        _note_acp_only(pane.pane_id, pane.agent_key, new_pane_id)
        await asyncio.to_thread(_audit, pane, who, agent_key, source=source)
        said = "written" if note else "timeout" if why == "still-writing" else why
        answer: dict[str, Any] = {"ok": True, "target": target, "pane_id": new_pane_id, "agent_key": agent_key,
                                  "handoff_path": str(path), "note": said}
        if payload.get("kickoffStatus"):
            # sent / unverified / waiting / failed: a roleless pane's, typed by
            # the window; with-role: role injection sends it after the role prompt.
            answer["kickoff_status"] = str(payload["kickoffStatus"])
            # A role pane too: the user can still refuse the folder it starts in.
            if answer["kickoff_status"] in ("waiting", "with-role"):
                _CAME_FROM[new_pane_id] = pane.agent_key
                if source == "channel":  # the answer there says that it is not in yet
                    _HEARD_WAITING.add(new_pane_id)
        if commander_id:
            answer["commander"] = commander_id
        return answer
    finally:
        _IN_FLIGHT.discard(pane.pane_id)


__all__ = ["came_back", "cancel", "handoff_state", "precheck", "request_note", "switch_pane_cli", "way_back_label"]
