"""cli_set_model: switch the model a running CLI pane uses (0.2.40).
Registered on the core server from its own module, after the developer
backend tool, so the tools/list order before it stays unchanged."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import Context

# Through the module, not imported names, so a test's monkeypatch of the
# core helpers reaches this tool too.
from . import server as core


def _refusal(code: str, error: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "error": error, "error_code": code, **extra}


def _audit(
    pane: Any, who: str, model: str, effort: str, method: str, *, source: str = "agent",
    refused: str = "",
) -> None:
    """Record the switch in the pane's Navide Guard audit trail, so a model
    change can be traced to whoever asked for it: an agent over MCP, or a
    chat sender (source "channel", `who` like "telegram:alice")."""
    from agent_team_backend.guard import runtime as guard_runtime

    what = f"model={model}" + (f" effort={effort}" if effort else "")
    by = {"agent": f"by agent {who} via MCP", "user": "by the user in the window"}.get(source, f"by {who} via chat")
    try:
        guard_runtime.store().audit_add({
            "ts": time.time(), "pane_id": pane.pane_id, "vendor": pane.agent_key or "",
            "source": source, "tool": "set_model",
            "excerpt": (f"model switch {by} refused ({refused}): {what}" if refused
                        else f"model switched {by} ({method}): {what}")[:500],
            "level": "normal", "action": "allow", "rule_ids": [], "tainted": False,
        })
    except Exception:  # noqa: BLE001 — the switch itself already happened
        core._log.warning("cli_set_model: audit write failed", exc_info=True)


@core.server.tool()
async def cli_set_model(
    target: core.PaneAddress, model: str, ctx: Context, effort: str = "", pane_id: str = "",
    when_idle: bool = False,
) -> dict[str, Any]:
    """Switch the model of a CLI pane that is already running.

    `target` uses the same addressing as cli_send, and `pane_id` names one
    exact pane instead. `model` is the model id, checked the same way
    cli_open_agent checks it: a CLI that cannot be told a model, a malformed
    id, or an effort the CLI does not accept is refused before anything is
    typed. Model ids themselves are not validated — an unknown one is the
    CLI's own error to report, so read cli_read_log after the switch.

    How the switch happens depends on the CLI, and the answer says which in
    `method`:
      - "picker" (claude, with no `effort`): claude's bare `/model` picker
        is opened, the cursor moved to the model's row and `s` ("use this
        session only") pressed. Only this session switches; the default for
        new sessions (settings.json) is left alone. The conversation and
        process stay. Takes an alias (opus, sonnet, haiku, fable) or a full
        id such as claude-sonnet-5-5 that names a row on the picker's list.
      - "slash" (codex, with no `effort`): `/model <model>` is typed into the
        pane bare — no message envelope — and submitted, exactly as if the
        user typed it. With an argument it switches this session only.
      - "restart" (every other CLI that takes `--model`, or any `effort`):
        the pane is rebuilt around a new CLI launched with the new model,
        resuming the same conversation. Its pane id changes; the answer's
        `pane_id` is the new one. A pane with no transcript yet reopens fresh.
        A claude switch also lands here when the picker cannot do it (an id
        with no row on its list, one under "More models", no picker, no `s`
        key, or a screen that changed mid-way); the picker is closed first
        and `fallback` names the reason.

    Only an idle pane is switched: one that is mid-turn, starting, awaiting a
    prompt answer, being typed in, or holding a draft is refused with
    error_code "pane-busy" and `hold` naming why — wait (cli_wait_idle) and
    retry. Your own pane, terminal panes, ACP panes, sign-in panes, restore
    placeholders and panes on another device are refused too. So is a model
    claude's picker marks as drawing on extra usage or credits
    (`model-extra-usage`; the pane keeps its model): the user picks that one,
    at the computer. When that picker does not come up, twice, the pane keeps
    its model too (`picker-not-shown`): try again, or ask the user.

    `when_idle` (default false) waits instead of refusing a busy pane: the
    answer is {ok, queued: true, target, pane_id, model} and the switch is made
    once the pane's turn ends, with no time limit. One switch waits per pane;
    a newer request replaces the older. It is dropped if the pane closes, is
    rebuilt, switches CLI or its CLI stops. The Navide window shows it on the
    pane's model chip, where the user can cancel it, and tells the user how it
    ended. With `when_idle` your own pane can be named too: it switches after
    this turn.

    Afterwards cli_get_status reports the new model under `ui.model`, and a
    restore relaunches on it. The switch is written to the pane's Guard audit
    trail. Returns {ok, target, pane_id, model, effort?, method, fallback?}
    or {ok: false, error, error_code}.
    """
    from agent_team_backend import message_routing

    try:
        caller = core._resolve_caller(ctx)
    except core.CallerUnknown as err:
        return {"ok": False, "error": str(err)}
    model = (model or "").strip()
    effort = (effort or "").strip()
    if not model:
        return _refusal("model-required", "`model` is required: the model id to switch to")
    me = caller.pane_id if caller.kind == "pane" else ""
    result, failure = core._resolve_pane_target(caller, me, target, pane_id)
    if failure is not None:
        if not (pane_id or "").strip() and message_routing.route(me, target).remote is not None:
            return _refusal(
                "set-model-local-only",
                f'cannot switch "{target}": it names a pane on another device, and '
                f"only panes on this machine can be switched from here.",
            )
        return failure
    pane = result.pane
    if pane.agent_key != core._TERMINAL_AGENT and when_idle and caller.kind == "pane" \
            and pane.pane_id == caller.pane_id:
        # Its own turn is the one running: nothing to try now, wait for it to end.
        return await queue_pane_model(pane, model, effort, caller=caller, who=core._caller_label(caller),
                                      source="agent", origin="agent")
    if caller.kind == "pane" and pane.pane_id == caller.pane_id:
        return _refusal(
            "self-set-model",
            "that is your own pane — it is mid-turn while making this call, so it "
            "can never be idle to switch. Ask the user to run /model, or ask "
            "another pane to switch you after your turn ends.",
            target=pane.qualified_name,
        )
    if pane.agent_key == core._TERMINAL_AGENT:
        return _refusal("not-agent-pane", "a terminal pane is a plain shell — it has no model",
                        target=pane.qualified_name)
    answer = await switch_pane_model(
        pane, model, effort, caller=caller, who=core._caller_label(caller), source="agent",
    )
    from agent_team_backend.pane_model_queue import RETRY_CODES

    if when_idle and answer.get("error_code") in RETRY_CODES:
        return await queue_pane_model(pane, model, effort, caller=caller, who=core._caller_label(caller),
                                      source="agent", origin="agent")
    return answer


async def _no_notify(outcome: str, detail: dict[str, Any]) -> None:
    """The window hears every outcome (pane_model_queue's event) and tells the user."""


async def queue_pane_model(
    pane: Any, model: str, effort: str, *, caller: Any, who: str, source: str, origin: str,
    restart: bool = True, notify: Any = None, allowed: Any = None,
) -> dict[str, Any]:
    """Hold a switch until `pane`'s turn ends (pane_model_queue), made then by
    switch_pane_model with the same arguments. A model the pane's CLI cannot
    take is refused now rather than after the wait."""
    from agent_team_backend import agent_messaging, pane_model_queue
    from agent_team_backend.channels import model_menu

    refusal = core._refuse_unsupported_model(pane.agent_key, model, effort)
    if refusal:
        return _refusal("model-unsupported", refusal, target=pane.qualified_name)

    async def switch(pane_id: str) -> dict[str, Any]:
        live = agent_messaging.current(pane_id)
        if live is None:
            return {"ok": False, "error": "pane is gone", "error_code": "pane-gone"}
        return await switch_pane_model(live, model, effort, caller=caller, who=who, source=source,
                                       restart=restart)

    await pane_model_queue.queue(pane_model_queue.Pending(
        pane_id=pane.pane_id, agent_key=pane.agent_key or "", model=model, effort=effort,
        origin=origin, who=who, switch=switch, notify=notify or _no_notify, allowed=allowed,
        label=model_menu.model_label(pane.agent_key or "", model),
        pane_name=getattr(pane, "name", "") or "",
    ))
    answer: dict[str, Any] = {"ok": True, "queued": True, "target": pane.qualified_name,
                              "pane_id": pane.pane_id, "model": model}
    if effort:
        answer["effort"] = effort
    return answer


async def switch_pane_model(
    pane: Any, model: str, effort: str, *, caller: Any, who: str, source: str, restart: bool = True,
) -> dict[str, Any]:
    """The switch itself, shared by cli_set_model and the chat /model menu:
    check the model, ask the pane's window, persist the model on the pane id
    it answers with, and audit it. `pane` is a resolved registry entry; the
    caller-side checks (own pane, terminal, addressing) are the caller's.
    restart=False (the chat menu, which asks first) answers error_code
    "needs-restart" where the switch would restart the pane."""
    from agent_team_backend import app

    refusal = core._refuse_unsupported_model(pane.agent_key, model, effort)
    if refusal:
        return _refusal("model-unsupported", refusal, target=pane.qualified_name)

    reply = await core._ui_request(
        pane.workspace_path,
        "invoke",
        caller=caller,
        route_pane_id=pane.pane_id,
        action="ui.pane.setModel",
        # atComputer: the user's own pick in a window may use a model that draws on extra usage; nobody else's.
        args={"paneId": pane.pane_id, "model": model, "effort": effort, **({} if restart else {"restart": False}),
              **({"byUser": True} if source in ("user", "channel") else {}),
              **({"atComputer": True} if source == "user" else {})},
    )
    if not reply.get("ok"):
        return _refusal(
            str(reply.get("error_code") or "ui_action_failed"),
            str(reply.get("error") or "the window owning this pane did not answer"),
            target=pane.qualified_name,
        )
    payload = reply.get("result") or {}
    if not payload.get("ok"):
        extra = {"hold": payload["hold"]} if payload.get("hold") else {}
        return _refusal(
            str(payload.get("error_code") or "set-model-failed"),
            str(payload.get("error") or "the switch did not go in"),
            target=pane.qualified_name, **extra,
        )
    new_pane_id = str(payload.get("paneId") or pane.pane_id)
    method = str(payload.get("method") or "")
    await core.run_in_db_thread(
        app.project_store.set_pane_model, pane.workspace_path,
        pane_id=new_pane_id, model=model, effort=effort,
    )
    await core.run_in_db_thread(_audit, pane, who, model, effort, method, source=source)
    answer: dict[str, Any] = {
        "ok": True,
        "target": pane.qualified_name,
        "pane_id": new_pane_id,
        "model": model,
        "method": method,
    }
    if effort:
        answer["effort"] = effort
    if payload.get("fallback"):
        answer["fallback"] = str(payload["fallback"])
    return answer


# How far back from a session log's end running_model looks for the last answer.
_RUNNING_TAIL_BYTES = 256 * 1024


def running_model(pane_id: str) -> str:
    """The model id a claude pane last answered on: its session log's newest assistant
    message ("" before its first answer, or when its log is not tracked). What a pane
    opened on an alias or on no model actually runs; right after a switch it names the
    model before the switch until the next answer."""
    import json

    from agent_team_backend import app

    paths = [Path(str(state.get("session_file") or "")) for state in list(app._live_scans.values())
             if state.get("vendor") == "claude" and state.get("session_file")
             and app._holds_pane(state, pane_id)]
    paths = [p for p in paths if p.is_file()]
    if not paths:
        return ""
    path = max(paths, key=lambda p: p.stat().st_mtime)
    try:
        with path.open("rb") as fh:
            fh.seek(max(0, path.stat().st_size - _RUNNING_TAIL_BYTES))
            tail = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return ""
    for line in reversed(tail.splitlines()):
        if '"assistant"' not in line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        msg = rec.get("message") if isinstance(rec, dict) and rec.get("type") == "assistant" else None
        model = str(msg.get("model") or "") if isinstance(msg, dict) else ""
        if model.startswith("claude-"):
            return model
    return ""


def pane_model_info(pane_id: str) -> dict[str, Any]:
    """A pane's model as Navide knows it: its CLI, the model and effort it was
    opened or switched on, the efforts its CLI takes, and `known`, the models
    this workspace's panes of the same CLI used (most recent first), and
    `running`, the model a claude pane last answered on, and `offered`, the
    models the CLI itself lists (VendorSpec.list_models; blocking). {} for a
    pane that is gone. Shared by the chat /model menu and the window's model
    chip (pane_model_ws)."""
    from agent_team_backend import agent_messaging, app
    from agent_team_backend.cli_vendors import registry

    pane = agent_messaging.current(pane_id)
    if pane is None:
        return {}
    spec = registry.VENDORS.get(pane.agent_key or "")
    project = app.project_store.peek(pane.workspace_path)
    records = list(project.panes) if project else []
    me = next((r for r in records if r.pane_id == pane.pane_id), None)
    known: list[str] = []
    for r in reversed(records):  # newest records last: most recent first
        model = (r.model or "").strip()
        if r.agent == pane.agent_key and model and model not in known:
            known.append(model)
    return {
        "agent_key": pane.agent_key or "",
        "model": (me.model if me else "") or "",
        "effort": (me.effort if me else "") or "",
        "supports_model": bool(spec and spec.supports_model),
        "efforts": list(spec.known_efforts) if spec and spec.supports_effort else [],
        "known": known,
        "running": running_model(pane.pane_id) if pane.agent_key == "claude" else "",
        "offered": list(spec.list_models()) if spec and spec.list_models else [],
    }
