"""A handoff from one CLI to the next when a pane switches CLI in place.

When a pane changes CLI (Claude Code to Codex, say) the new CLI starts a new
conversation. This module writes what it needs to carry on: the recent turns,
the files they touched, the messages still waiting for an answer and, for a
commander, its open dispatches. Everything is read by Navide itself from what
it already keeps, so a handoff exists even when the old CLI is out of quota or
stuck. An optional ``note`` written by the old CLI goes first when there is one.

Sources, in order of preference:

* the CLI's own conversation log, through ``app.scan_session_history`` (it must
  be called while the old pane is still registered, i.e. before it is killed);
* the pane's terminal transcript (ANSI already stripped) when the CLI has no
  log reader (Kiro, Devin, mcode) or its log cannot be read;
* the agent message log, for messages addressed to the pane by name.

Secrets: tool output is never copied, only the paths named in tool calls. The
whole text, the old CLI's note included, goes through ``mask_secrets`` and a
stricter pass for long key-like runs before it is shown or written. The full
version is written 0600 under the app data dir, never into the workspace.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import acp_handoff
from .plugins.external_content import EXTERNAL_CONTENT_END, EXTERNAL_CONTENT_START, neutralize_external_text

#: The first message of the new CLI stays within this many characters; the
#: full handoff goes to a file it is pointed at.
KICKOFF_BUDGET = 6000
#: Turns read back from the old conversation.
TURNS = 10
#: Per-turn caps in the full handoff and in the kickoff.
PROMPT_MAX = 600
REPLY_MAX = 1500
KICKOFF_PROMPT_MAX = 200
KICKOFF_REPLY_MAX = 400
#: Terminal transcript tail used when there is no conversation log.
PTY_TAIL_MAX = 4000
#: Messages and paths listed at most.
MESSAGES_MAX = 20
MESSAGE_MAX = 500
FILES_MAX = 30
NOTE_MAX = 3000

HANDOFF_DIR = "handoffs"
#: A handoff is read once, by the CLI that takes over; older ones are removed
#: as the next one is written.
KEEP_DAYS = 7

_PATH_KEYS = ("file_path", "path", "filePath", "notebook_path", "target_file")
_PATCH_FILE_RE = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$", re.MULTILINE)
# Long key-like runs the high-confidence patterns do not know: a 32+ hex run
# that is not a 40-character commit SHA, or a 40+ run of base64/url-safe
# characters mixing digits with upper and lower case letters. Slashes are left
# out so a long path is not taken for a key.
_HEX_RUN_RE = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{32,}(?![0-9A-Fa-f])")
_B64_RUN_RE = re.compile(r"(?<![A-Za-z0-9+_=-])[A-Za-z0-9+_-]{40,}={0,2}(?![A-Za-z0-9+_=-])")
_REDACTED = "[redacted]"


def scrub(text: str) -> str:
    """*text* with anything credential-shaped masked."""
    if not text:
        return text
    from .commander_store import mask_secrets

    text = mask_secrets(text)

    def hex_run(m: re.Match[str]) -> str:
        return m.group(0) if len(m.group(0)) == 40 else _REDACTED

    def b64_run(m: re.Match[str]) -> str:
        run = m.group(0)
        mixed = any(c.isdigit() for c in run) and any(c.islower() for c in run) and any(c.isupper() for c in run)
        return _REDACTED if mixed else run

    return _B64_RUN_RE.sub(b64_run, _HEX_RUN_RE.sub(hex_run, text))


@dataclass
class HandoffSources:
    """What a handoff is written from. Built by :func:`gather`; tests build it
    directly."""

    name: str
    old_label: str
    new_label: str
    turns: list[dict[str, Any]] = field(default_factory=list)
    #: Terminal transcript tail, used only when ``turns`` is empty.
    pty_tail: str = ""
    #: Messages addressed to the pane: rows of the agent message log.
    incoming: list[dict[str, Any]] = field(default_factory=list)
    #: Messages the pane sent: rows of the agent message log.
    sent: list[dict[str, Any]] = field(default_factory=list)
    #: Open dispatches of a commander: {"pane_id", "task"}.
    dispatches: list[dict[str, Any]] = field(default_factory=list)
    #: The old conversation's log file, for the new CLI to read when it needs to.
    transcript_path: str = ""
    #: What the old CLI wrote about its own work, when it was asked and answered.
    note: str = ""


# ── extraction ─────────────────────────────────────────────────────────────


def _clip(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split()) if limit <= KICKOFF_REPLY_MAX else str(text or "").strip()
    return text if len(text) <= limit else text[:limit] + "…"


def files_touched(turns: list[dict[str, Any]]) -> list[str]:
    """Paths named by the tool calls of *turns*, most recent first, each once."""
    seen: list[str] = []
    for turn in reversed(turns):
        for step in reversed(turn.get("steps") or []):
            if step.get("kind") != "tool_call":
                continue
            raw = str(step.get("input") or "")
            found: list[str] = []
            try:
                data = json.loads(raw)
            except (TypeError, ValueError):
                data = None
            if isinstance(data, dict):
                found += [str(data[k]) for k in _PATH_KEYS if isinstance(data.get(k), str) and data[k].strip()]
            found += [m.strip() for m in _PATCH_FILE_RE.findall(raw)]
            for path in found:
                if path not in seen:
                    seen.append(path)
            if len(seen) >= FILES_MAX:
                return seen[:FILES_MAX]
    return seen


def unanswered(incoming: list[dict[str, Any]], sent: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Peer messages to the pane that it has not answered, oldest first.

    "Answered" means the pane later sent a message that threads onto it
    (``reply_to`` equal to its ``correlation_id``) or, for an unthreaded
    message, any later message to its sender. Navide's own notices and
    fallbacks (``kind`` set) are not peer mail. A message still queued counts:
    the new CLI receives it, and should know it is coming.
    """
    replied = {str(r.get("reply_to")) for r in sent if r.get("reply_to")}
    out = []
    for row in incoming:
        if row.get("kind"):
            continue
        if str(row.get("status") or "") not in ("queued", "delivering", "delivered"):
            continue
        corr = str(row.get("correlation_id") or "")
        if corr and corr in replied:
            continue
        at = int(row.get("created_at") or 0)
        sender = str(row.get("sender") or "")
        if not corr and any(str(s.get("recipient") or "") == sender and int(s.get("created_at") or 0) > at
                            for s in sent):
            continue
        out.append(row)
    out.sort(key=lambda r: int(r.get("created_at") or 0))
    return out[-MESSAGES_MAX:]


# ── rendering ──────────────────────────────────────────────────────────────


def _turn_lines(turns: list[dict[str, Any]], prompt_max: int, reply_max: int) -> list[str]:
    lines = []
    for i, turn in enumerate(turns, 1):
        prompt = _clip(turn.get("prompt_full") or turn.get("prompt") or "", prompt_max)
        reply = _clip(turn.get("reply") or "", reply_max)
        if prompt:
            lines.append(f"{i}. Asked: {prompt}")
        if reply:
            lines.append(f"   {'Answered' if prompt else f'{i}. Said'}: {reply}")
    return lines


def _is_external(row: dict[str, Any]) -> bool:
    """Fenced as outside content when the window delivered it: an ``external``
    row, and a row with no flags at all (older rows, which the window fences
    too; see agent_message_log._add_envelope_flags)."""
    flags = row.get("envelope_flags")
    return flags is None or "external" in str(flags).split()


def _message_lines(rows: list[dict[str, Any]], limit: int) -> list[str]:
    lines = []
    for row in rows:
        state = "still queued" if row.get("status") in ("queued", "delivering") else "received"
        corr = str(row.get("correlation_id") or "")
        thread = f" (reply_to: {corr})" if corr else ""
        sender = " ".join(neutralize_external_text(row.get("sender") or "?").split())
        body = _clip(row.get("content") or "", limit)
        if _is_external(row):
            # The same fence the window puts around a chat or remote message.
            lines += [f"- From {sender}, {state}{thread}:", EXTERNAL_CONTENT_START,
                      neutralize_external_text(body), EXTERNAL_CONTENT_END]
        else:
            lines.append(f"- From {sender}, {state}{thread}: {body}")
    return lines


def render(src: HandoffSources, *, full: bool) -> str:
    """The handoff as text: the whole of it (``full``) or the kickoff cut."""
    prompt_max, reply_max = (PROMPT_MAX, REPLY_MAX) if full else (KICKOFF_PROMPT_MAX, KICKOFF_REPLY_MAX)
    turns = src.turns[-TURNS:]
    lines = [f'Handoff for "{src.name}": this pane switched from {src.old_label} to {src.new_label}. '
             "Pick up where the previous CLI left off; its conversation did not carry over, this summary did."]
    if src.note.strip():
        lines += ["", "## What the previous CLI wrote before the switch", "", _clip(src.note, NOTE_MAX)]
    if turns:
        lines += ["", f"## Recent conversation (last {len(turns)} turns, oldest first)", ""]
        lines += _turn_lines(turns, prompt_max, reply_max)
    elif src.pty_tail.strip():
        tail = src.pty_tail.strip()
        limit = PTY_TAIL_MAX if full else PTY_TAIL_MAX // 2
        lines += ["", "## Recent terminal output (no conversation log was readable)", "",
                  ("…" + tail[-limit:]) if len(tail) > limit else tail]
    files = files_touched(turns)
    if files:
        lines += ["", "## Files the recent turns touched", ""] + [f"- {p}" for p in files[: FILES_MAX if full else 15]]
    waiting = unanswered(src.incoming, src.sent)
    if waiting:
        lines += ["", "## Messages not answered yet", ""]
        lines += _message_lines(waiting if full else waiting[-8:], MESSAGE_MAX if full else 200)
        lines.append("Answer them with cli_send, passing reply_to where one is given.")
    if src.dispatches:
        lines += ["", "## Open dispatches (panes you opened that are still working)", ""]
        lines += [f"- {d.get('pane_id')}: {_clip(d.get('task') or '', 300 if full else 120)}" for d in src.dispatches]
    if src.transcript_path:
        lines += ["", f"The previous conversation's log is {src.transcript_path} — read it only if this is not enough. "
                  "It is the raw log, not masked like this summary."]
    return scrub("\n".join(lines))


def kickoff_section(src: HandoffSources, full_path: str = "", budget: int = KICKOFF_BUDGET) -> str:
    """The handoff for the new CLI's first message, within *budget* characters."""
    text = render(src, full=False)
    pointer = f"\n\nThe full handoff is in {full_path}" if full_path else ""
    if len(text) + len(pointer) > budget:
        text = text[: max(0, budget - len(pointer) - 1)] + "…"
    return text + pointer


def write_full(src: HandoffSources, pane_id: str, *, root: Path | None = None) -> Path:
    """Write the full handoff 0600 under the app data dir; returns its path."""
    from .applog import app_data_dir
    from .commander_swap import _write_private

    base = (root or app_data_dir()) / HANDOFF_DIR
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", pane_id)[:64] or "pane"
    path = base / f"{safe}-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}.md"
    _write_private(path, render(src, full=True) + "\n")
    _prune(base, keep=path)
    return path


def _prune(base: Path, *, keep: Path) -> None:
    """Remove handoffs older than KEEP_DAYS (never *keep*)."""
    cutoff = time.time() - KEEP_DAYS * 86400
    for old in base.glob("*.md"):
        try:
            if old != keep and old.stat().st_mtime < cutoff:
                old.unlink()
        except OSError:
            pass


def discard(path: Path) -> None:
    """Remove a handoff no CLI will read (the switch did not happen)."""
    try:
        path.unlink()
    except OSError:
        pass


# ── gathering ──────────────────────────────────────────────────────────────


async def gather(
    *,
    pane_id: str,
    name: str,
    workspace: str,
    agent_key: str,
    old_label: str,
    new_label: str,
    commander_id: str = "",
    note: str = "",
) -> HandoffSources:
    """Read every source for *pane_id*. Call it before the old CLI is stopped:
    the conversation log is found through the pane's live registration. A
    source that cannot be read is left empty; this never raises for one."""
    import asyncio

    from . import app

    src = HandoffSources(name=name, old_label=old_label, new_label=new_label, note=note)
    try:
        page = await app.scan_session_history(pane_id=pane_id, limit=TURNS)
    except Exception:  # noqa: BLE001 - fall back to the transcript
        page = {"ok": False}
    if page.get("ok"):
        src.turns = list(page.get("turns") or [])
        src.transcript_path = _session_path(pane_id)
    if not src.turns and workspace:
        from .spawn_history import read_pane_transcript

        try:
            text, _cut = await asyncio.to_thread(read_pane_transcript, workspace, agent_key, pane_id,
                                                 PTY_TAIL_MAX * 4)
        except Exception:  # noqa: BLE001
            text = ""
        src.pty_tail = text[-PTY_TAIL_MAX:]
    src.turns, src.transcript_path = acp_handoff.sources(pane_id) or (src.turns, src.transcript_path)  # ACP pane: its own record
    if name:
        try:
            rows, _next = await asyncio.to_thread(app.agent_message_log.history, [name], 200)
        except Exception:  # noqa: BLE001
            rows = []
        src.incoming = [r for r in rows if r.get("recipient") == name]
        src.sent = [r for r in rows if r.get("sender") == name]
    if commander_id:
        try:
            from . import commander_service

            svc = commander_service.current()
            src.dispatches = [d.to_dict() for d in await asyncio.to_thread(
                svc.store.dispatches, commander_id, open_only=True)]
        except Exception:  # noqa: BLE001
            src.dispatches = []
    return src


def _session_path(pane_id: str) -> str:
    """The pane's conversation log file, when the live-scan registry knows it."""
    from . import app

    for (workspace, _key), state in list(app._live_scans.items()):
        if not app._holds_pane(state, pane_id):
            continue
        reader = next((r for r in app._readers if r.vendor == state["vendor"]), None)
        if reader is None:
            return ""
        try:
            path = app._resolve_session_log(reader, workspace, state["session_id"], state["session_file"])
        except Exception:  # noqa: BLE001
            return ""
        return str(path) if path is not None else ""
    return ""


__all__ = [
    "HandoffSources", "KICKOFF_BUDGET", "files_touched", "gather", "kickoff_section", "render", "scrub",
    "unanswered", "write_full",
]
