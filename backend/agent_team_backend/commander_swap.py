"""Swap a commander's underlying CLI and account (0.2.51, second batch).

A commander keeps its name, duty, memory, skills, bindings and dispatch log;
only its body changes. The flow, all from a Navide main window:

1. ``preview`` lists what carries over and what stays behind (the old CLI's
   conversation), plus the CLIs and accounts the window can pick from.
2. ``swap`` opens a pane on the new CLI (``cli_open_agent`` as the host, on
   the chosen account id — never a credential) with the identity, duty and
   memory in its kickoff, then ``commit`` moves anything still aimed at the
   old body onto the commander through the registered Migrators, attaches the
   new body and records the new CLI and account.
3. The old body is kept, or put away with ``ui.pane.reclaim``; its
   conversation is never deleted.

Any failure after the new pane opened restores everything that changed and
closes the new pane, so a swap lands whole or not at all. Nothing here changes
a pane's own settings: the new pane runs with whatever its CLI and account
give it.
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from . import cli_routing, commander_service
from .commander_service import CommanderService
from .commander_store import Commander, CommanderBody, CommanderInvalid, _check_account_id

log = logging.getLogger(__name__)

#: Kickoff budget: a long paste into a CLI's prompt is where injection fails,
#: so the duty and the memory tail are capped and the full text goes to a file.
MAX_KICKOFF_DUTY = 1500
MAX_KICKOFF_MEMORY = 2500
HANDOFF_FILE = "handoff.md"

#: Agent keys that are not an agent CLI and can never be a commander's body.
_NOT_A_CLI = frozenset({"terminal"})

#: The most used CLIs lead the picker (the order cli_profiles ships); the rest
#: follow alphabetically, so swapping off Claude Code preselects Codex.
_AGENT_ORDER = {"claude": 0, "codex": 1}

#: Commanders with a swap in flight; a second request is refused, not queued.
_IN_FLIGHT: set[str] = set()


# ── preview ────────────────────────────────────────────────────────────────


def _vendor_labels() -> dict[str, str]:
    from .cli_vendors.registry import VENDORS

    return {k: spec.label for k, spec in VENDORS.items() if k not in _NOT_A_CLI}


def _accounts() -> list[dict[str, Any]]:
    """Accounts a body may run on, by id and name only. API-key accounts are
    left out: only the user chooses to spend one, never a swap."""
    from . import app

    doc = app.cli_profiles_store.list()
    out = []
    for row in doc.get("profiles") or []:
        if row.get("authKind") == "api-key":
            continue
        out.append({"id": str(row.get("id") or ""), "agent_key": str(row.get("agentKey") or ""),
                    "name": str(row.get("name") or "")})
    return [a for a in out if a["id"]]


def _missing_clis() -> set[str]:
    """The CLIs this machine does not have: the + menu's PATH quick pass. One
    not known either way yet ("unknown") is not missing."""
    from . import onboarding_deps

    deps = onboarding_deps.quick_status().get("deps") or []
    return {str(d.get("id")) for d in deps if d.get("group") == "agent_cli" and d.get("status") == "missing"}


def _agent_rows(labels: dict[str, str], missing: set[str]) -> list[dict[str, Any]]:
    """The CLIs to offer, installed ones first, each with ``installed``."""
    return [{"agent_key": k, "label": v, "installed": k not in missing}
            for k, v in sorted(labels.items(), key=lambda kv: (kv[0] in missing, _AGENT_ORDER.get(kv[0], 99), kv[0]))]


def preview(
    svc: CommanderService,
    commander_id: str,
    *,
    vendors: Callable[[], dict[str, str]] = _vendor_labels,
    accounts: Callable[[], list[dict[str, Any]]] = _accounts,
    missing: Callable[[], set[str]] = _missing_clis,
) -> dict[str, Any]:
    """What a swap carries over and what it leaves behind."""
    c = svc.store.get(commander_id)
    if c.archived_at:
        raise CommanderInvalid("that commander is archived")
    body = svc.body(commander_id)
    memory = svc.store.read_memory(commander_id)
    open_dispatches = svc.store.dispatches(commander_id, open_only=True)
    left_behind = []
    if body is not None:
        left_behind.append({"kind": "session", "agent_key": body.agent_key or c.agent_key,
                            "pane_id": body.pane_id, "has_session": bool(body.session_id)})
    return {
        "commander_id": c.id,
        "current": {"agent_key": c.agent_key, "account_id": c.account_id, "model": c.model},
        "carry": {
            "name": c.name,
            "duty": bool(c.duty.strip()),
            "memory_lines": len([line for line in memory.splitlines() if line.strip()]),
            "skills": list(c.skills),
            "mcp": list(c.mcp),
            "bindings": len(svc.bindings(commander_id)),
            "dispatches": len(open_dispatches),
        },
        "left_behind": left_behind,
        "body_live": body is not None and svc._pane(body.pane_id) is not None,
        "agents": _agent_rows(vendors(), missing()),
        "accounts": accounts(),
    }


# ── kickoff ────────────────────────────────────────────────────────────────


def _tail(text: str, limit: int) -> tuple[str, bool]:
    text = text.strip()
    if len(text) <= limit:
        return text, False
    return "…" + text[-limit:], True


def _head(text: str, limit: int) -> tuple[str, bool]:
    text = text.strip()
    if len(text) <= limit:
        return text, False
    return text[:limit] + "…", True


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    os.chmod(path, 0o600)


def build_kickoff(
    svc: CommanderService,
    c: Commander,
    *,
    old_body: CommanderBody | None,
    old_label: str,
    new_label: str,
    retire_old: bool,
) -> tuple[str, bool]:
    """The new body's first message: identity, duty and memory. Returns
    (text, truncated). When the duty or memory had to be cut, the full text is
    written to ``handoff.md`` (0600) next to the memory file and named here."""
    from .commander_store import mask_secrets

    memory = svc.store.read_memory(c.id)
    duty, duty_cut = _head(c.duty, MAX_KICKOFF_DUTY)
    mem, mem_cut = _tail(memory, MAX_KICKOFF_MEMORY)
    lines = [
        f'You are the commander "{c.name}" in Navide, now running on {new_label}'
        + (f" (switched from {old_label})." if old_label else "."),
        "Your name, duty, memory, skills and bindings carried over; the previous CLI's conversation did not.",
        "",
        "Duty:",
        duty or "(none set)",
        "",
        "Memory:",
        mem or "(empty)",
    ]
    if c.skills:
        lines += ["", "Skills: " + ", ".join(c.skills)]
    truncated = duty_cut or mem_cut
    if truncated:
        path = svc.store.memory_path(c.id).parent / HANDOFF_FILE
        _write_private(path, mask_secrets(f"# {c.name}\n\n## Duty\n\n{c.duty}\n\n## Memory\n\n{memory}\n"))
        lines += ["", f"The duty or memory above was shortened; the full text is in {path}"]
    if old_body is not None:
        where = "put away (its conversation is kept)" if retire_old else "still open"
        lines += ["", f"Your previous body, pane {old_body.pane_id}, is {where}."]
    lines += ["", "Chats and schedules bound to you now reach this pane. "
              "Add what you learn with commander_memory_append."]
    routing = cli_routing.guidance_text(c.workspaces[0] if c.workspaces else "")
    if routing:
        lines += ["", routing]
    return "\n".join(lines), truncated


# ── commit / rollback ──────────────────────────────────────────────────────


@dataclass
class SwapRecord:
    commander_id: str
    old_body: CommanderBody | None
    old_fields: dict[str, Any]
    #: (kind, ref_id, before) moved off the old body during this swap.
    moved: list[tuple[str, str, dict[str, Any]]] = field(default_factory=list)


def commit(
    svc: CommanderService,
    commander_id: str,
    *,
    pane_id: str,
    workspace: str,
    agent_key: str,
    account_id: str,
    old_body: CommanderBody | None,
) -> SwapRecord:
    """Move the commander onto *pane_id*. On any error everything this did is
    undone before the error propagates."""
    c = svc.store.get(commander_id)
    record = SwapRecord(commander_id, old_body,
                        {"agent_key": c.agent_key, "account_id": c.account_id, "model": c.model})
    try:
        if old_body is not None:
            for migrator in list(commander_service._MIGRATORS.values()):
                for ref_id, before in migrator.upgrade(commander_id, old_body.pane_id):
                    record.moved.append((migrator.kind, ref_id, before))
                    svc.store.record_migration(commander_id, kind=migrator.kind, ref_id=ref_id, before=before,
                                               now=svc._now())
        svc.store.attach_body(commander_id, pane_id=pane_id, workspace=workspace, agent_key=agent_key,
                              now=svc._now())
        changes: dict[str, Any] = {"agent_key": agent_key, "account_id": account_id}
        if agent_key != c.agent_key:
            # A model pinned for the old CLI means nothing to the new one.
            changes["model"] = ""
        svc.store.update(commander_id, changes, now=svc._now())
    except Exception:
        rollback(svc, record)
        raise
    return record


def rollback(svc: CommanderService, record: SwapRecord) -> None:
    """Undo :func:`commit`: bindings back on the old body, the old body
    current again, the old CLI and account back. Best effort per step."""
    cid = record.commander_id
    for kind, ref_id, before in reversed(record.moved):
        migrator = commander_service._MIGRATORS.get(kind)
        try:
            if migrator is not None and record.old_body is not None:
                migrator.restore(cid, ref_id, before, record.old_body.pane_id)
            svc.store.mark_restored(cid, kind, ref_id, now=svc._now())
        except Exception as err:  # noqa: BLE001 - restore the rest regardless
            log.warning("commander swap rollback of %s %s failed: %s", kind, ref_id, err)
    try:
        current = svc.store.current_body(cid)
        old = record.old_body
        if old is None:
            if current is not None:
                svc.store.detach_body(cid, now=svc._now())
        elif current is None or current.pane_id != old.pane_id:
            svc.store.attach_body(cid, pane_id=old.pane_id, workspace=old.workspace, agent_key=old.agent_key,
                                  session_id=old.session_id, now=svc._now())
    except Exception as err:  # noqa: BLE001
        log.warning("commander swap rollback of the body failed: %s", err)
    try:
        svc.store.update(cid, record.old_fields, now=svc._now())
    except Exception as err:  # noqa: BLE001
        log.warning("commander swap rollback of the fields failed: %s", err)


# ── the swap ───────────────────────────────────────────────────────────────

Opener = Callable[[str, str, str, str, str, str], Awaitable[dict[str, Any]]]
PaneAction = Callable[[str, str, str], Awaitable[dict[str, Any]]]


def _host_ctx() -> Any:
    from .mcp_server import auth

    params = {"client": "host", "t": auth.internal_token()}
    return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(query_params=params)))


async def _open_pane(agent_key: str, name: str, task: str, workspace: str, account_id: str,
                     model: str) -> dict[str, Any]:
    from .mcp_server import server as mcp

    # No effort: the new body runs on the CLI's default for it.
    return await mcp.cli_open_agent(agent_key, name, task, _host_ctx(), workspace_path=workspace,
                                    model=model, account=account_id)


async def _pane_action(workspace: str, action: str, pane_id: str) -> dict[str, Any]:
    from .mcp_server import server as mcp

    return await mcp._ui_request(workspace, "invoke", caller=mcp._Caller(kind="host"), route_pane_id=pane_id,
                                 action=action, args={"paneId": pane_id})


async def swap(
    svc: CommanderService,
    commander_id: str,
    *,
    agent_key: str,
    account_id: str = "",
    retire_old: bool = False,
    open_pane: Opener = _open_pane,
    pane_action: PaneAction = _pane_action,
    vendors: Callable[[], dict[str, str]] = _vendor_labels,
) -> dict[str, Any]:
    """Run the whole swap. Raises CommanderInvalid with nothing changed when
    the new pane cannot be opened or the move cannot be committed."""
    agent_key = str(agent_key or "").strip()
    account_id = _check_account_id(account_id)
    labels = await asyncio.to_thread(vendors)
    if agent_key not in labels:
        raise CommanderInvalid(f"unknown CLI {agent_key!r}")
    if commander_id in _IN_FLIGHT:
        raise CommanderInvalid("a swap for this commander is already running")
    _IN_FLIGHT.add(commander_id)
    try:
        c = await asyncio.to_thread(svc.store.get, commander_id)
        if c.archived_at:
            raise CommanderInvalid("that commander is archived")
        if agent_key == c.agent_key and account_id == c.account_id:
            raise CommanderInvalid("that is already this commander's CLI and account")
        old_body = await asyncio.to_thread(svc.body, commander_id)
        workspace = (old_body.workspace if old_body is not None and old_body.workspace else "") \
            or (c.workspaces[0] if c.workspaces else "")
        if not workspace:
            raise CommanderInvalid("that commander has no workspace to open a pane in")
        kickoff, truncated = await asyncio.to_thread(
            build_kickoff, svc, c, old_body=old_body, old_label=labels.get(c.agent_key, c.agent_key),
            new_label=labels[agent_key], retire_old=retire_old,
        )
        # The commander's model belongs to its CLI: kept on an account swap
        # within the CLI (commit() keeps it too), dropped for another CLI.
        model = c.model if agent_key == c.agent_key else ""
        opened = await open_pane(agent_key, c.name, kickoff, workspace, account_id, model)
        new_pane = str(opened.get("pane_id") or "") if opened.get("ok") else ""
        if not new_pane:
            refused = CommanderInvalid(f"the new pane did not open: {opened.get('error') or 'unknown error'}")
            refused.code = "AGENTS_NOT_ALLOWED" if opened.get("error_code") == "agents-not-allowed" else "BAD_REQUEST"
            raise refused
        try:
            await asyncio.to_thread(commit, svc, commander_id, pane_id=new_pane, workspace=workspace,
                                    agent_key=agent_key, account_id=account_id, old_body=old_body)
        except Exception as err:
            closed = await _safe_action(pane_action, workspace, "ui.pane.close", new_pane)
            if not closed:
                log.warning("commander swap: the new pane %s could not be closed after a failed commit", new_pane)
            raise CommanderInvalid(f"the swap was undone: {err}") from err
        old_state = "none"
        if old_body is not None:
            old_state = "kept"
            if retire_old:
                old_state = "put_away" if await _safe_action(
                    pane_action, old_body.workspace or workspace, "ui.pane.reclaim", old_body.pane_id
                ) else "put_away_failed"
        return {
            "pane_id": new_pane,
            "name": str(opened.get("name") or c.name),
            "old_body": old_state,
            "handoff_truncated": truncated,
        }
    finally:
        _IN_FLIGHT.discard(commander_id)


async def _safe_action(pane_action: PaneAction, workspace: str, action: str, pane_id: str) -> bool:
    try:
        reply = await pane_action(workspace, action, pane_id)
    except Exception as err:  # noqa: BLE001 - reported to the caller as a failed step
        log.warning("commander swap: %s on %s failed: %s", action, pane_id, err)
        return False
    if not reply.get("ok"):
        return False
    if action == "ui.pane.reclaim":
        result = reply.get("result") or {}
        if isinstance(result, dict) and "reclaimed" in result and pane_id not in (result.get("reclaimed") or []):
            return False
    return True


__all__ = ["SwapRecord", "build_kickoff", "commit", "preview", "rollback", "swap"]
