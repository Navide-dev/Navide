"""Claude Code conversation log reader.

Format reference: docs/cli-log-formats.md (Claude section).

Path resolution (first hit wins):
  1. $CLAUDE_CONFIG_DIR/projects
  2. ~/.config/claude/projects
  3. ~/.claude/projects

Each cwd → one subdirectory named per encode_claude_cwd (every
non-alphanumeric char → "-").
Each session → one {uuid}.jsonl file inside that subdirectory.
Token-relevant lines have type="assistant" and message.usage populated.
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path

import asyncio
import base64
import hashlib
import os
import re
import sys
import time
import unicodedata
from datetime import datetime, timedelta
from itertools import islice
from typing import Any, Iterable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .. import osplat
from .base import ExtensionsSource, ExtensionsSpec  # noqa: F401
from .base import (
    API_KEY_HELPER,
    AccountSwitchSpec,
    ApiKeyDelivery,
    Dep,
    McpServerConfig,
    McpValue,
    McpWiring,
    PushChannel,
    ShutdownSpec,
    SkillsWiring,
    VendorSpec,
    command_text,
)
from ..usage_common import (
    _KEYCHAIN_COOLDOWN_S,
    _snapshot,
    communicate_or_kill as _communicate_or_kill,
)
from ..log_readers.base import (
    ActivityEvent,
    IncrementalParseResult,
    JsonlTail,
    LogReader,
    TokenUsage,
    TurnCall,
    TurnUsage,
    activity_high_water,
    image_entry,
    join_text_blocks,
    merge_prompt_excerpt,
    prompt_entry,
    remember_resume_point,
    resume_offset,
    set_activity_high_water,
    text_entry,
    thinking_entry,
    tool_call_entry,
    tool_result_entry,
    user_prompt_text,
)

from .. import rich_images

log = logging.getLogger("agent_team_backend.log_readers.claude")


from ..log_readers.base import encode_claude_cwd  # noqa: F401


def _assistant_text(msg: dict) -> str:
    """Join the text blocks of an assistant message ("" when none)."""
    return join_text_blocks(msg.get("content"), "text")


#: What marks an assistant message as holding an MSG block (agentMessaging's
#: bare-line protocol); such a message is kept for its turn's ``turn_msgs``.
MSG_START_MARK = "---MSG-START---"
#: How far back from a transcript's end ``earlier_turn_msgs`` reads at most.
EARLIER_TURN_MSGS_MAX_BYTES = 4 * 1024 * 1024


def earlier_turn_msgs(path: Path, final_text: str) -> str:
    """The assistant messages of a transcript's last turn, before its final one, that
    hold MSG blocks (raw, oldest first, blank-line separated); "" when none.

    For a Stop hook, which carries only the turn's final message: an MSG block
    written earlier in the same turn (the agent said more afterwards) would
    otherwise never reach its chat. Walks back from the end to the previous
    turn's end (an end_turn or API-error record) or to the prompt or interrupt the
    turn started from (parse_activity's own boundary); the final message is left out
    by its text, whether or not it has been written yet. Reads at most
    EARLIER_TURN_MSGS_MAX_BYTES; "" on any read error."""
    try:
        with path.open("rb") as fh:
            size = fh.seek(0, os.SEEK_END)
            start = max(0, size - EARLIER_TURN_MSGS_MAX_BYTES)
            fh.seek(start)
            data = fh.read()
    except OSError:
        return ""
    lines = data.split(b"\n")
    if start > 0:
        lines = lines[1:]  # cut mid-line
    final = final_text.strip()
    found: list[str] = []
    skipped_final = False
    past_delivery = False
    for raw in reversed(lines):
        raw = raw.strip()
        if not raw:
            continue
        try:
            rec = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not isinstance(rec, dict):
            continue
        if _is_hook_delivery(rec):
            # A message a Stop hook handed over keeps the turn going, as parse_activity.
            past_delivery = True
            continue
        if _opens_new_turn(rec):
            break  # the prompt (or interrupt) this turn started from, as parse_activity
        if _is_turn_end_record(rec):
            # Claude Code's own record of a turn's end, written after its Stop hooks
            # ran: never this turn's yet, which a Stop hook is reading back.
            break
        if rec.get("type") != "assistant":
            continue
        msg = rec.get("message") or {}
        text = _assistant_text(msg)
        ended = str(msg.get("stop_reason") or "") == "end_turn" or rec.get("isApiErrorMessage") is True
        if not skipped_final and final and text.strip() == final:
            skipped_final = True
            continue
        if ended and (text.strip() or past_delivery):
            # A textless end_turn is the first half of a turn end written in two
            # lines (thinking, then the words): the same turn, not a boundary —
            # unless a handed-over message came after it instead of the words.
            break
        if MSG_START_MARK in text:
            found.append(text)
    return "\n\n".join(reversed(found))


#: System records Claude Code writes once a turn has ended and its Stop hooks ran.
_TURN_END_SUBTYPES = frozenset({"stop_hook_summary", "turn_duration"})

#: How a message handed over by a Stop hook (Navide's blocked Stop or rewake) is
#: written: a user record, not a typed prompt (2026-12-09 transcripts).
_HOOK_DELIVERY_PREFIX = "<task-notification>"


def _is_turn_end_record(rec: dict) -> bool:
    return rec.get("type") == "system" and rec.get("subtype") in _TURN_END_SUBTYPES


def _is_hook_delivery(rec: dict) -> bool:
    """A message a Stop hook handed over: parse_activity carries the MSG messages it
    held across it rather than dropping them before their turn end posts them."""
    if rec.get("type") != "user" or rec.get("isCompactSummary") or rec.get("isMeta"):
        return False
    msg = rec.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    return isinstance(content, str) and content.lstrip().startswith(_HOOK_DELIVERY_PREFIX)


def _opens_new_turn(rec: dict) -> bool:
    """A user record that starts a new turn — a prompt, or a message a Stop hook
    handed over — or an interrupt that ended one: where parse_activity drops the
    MSG messages it held for ``turn_msgs`` (but see _is_hook_delivery)."""
    if _is_hook_delivery(rec):
        return True
    if rec.get("type") != "user" or rec.get("isCompactSummary") or rec.get("isMeta"):
        return False
    msg = rec.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    if isinstance(content, str) and user_prompt_text(content):
        return True
    if _has_pasted_images(content) and user_prompt_text(join_text_blocks(content, "text")):
        return True
    return _is_interrupt_record(content)


def _assistant_entries(msg: dict) -> list[dict]:
    """A mid-turn assistant record's steps for the Formatted view: what it
    was thinking (as the log keeps it), its words and the tools it calls.
    The final reply (end_turn) is the turn's text, not a step; thinking
    before it still is."""
    final = str(msg.get("stop_reason") or "") == "end_turn"
    entries: list[dict] = []
    for block in msg.get("content") or []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "thinking" and str(block.get("thinking") or "").strip():
            entries.append(thinking_entry(str(block["thinking"])))
        elif block.get("type") == "redacted_thinking":
            entries.append(thinking_entry("", redacted=True))
        elif final:
            continue
        elif block.get("type") == "text" and str(block.get("text") or "").strip():
            entries.append(text_entry(str(block["text"])))
        elif block.get("type") == "tool_use":
            entries.append(tool_call_entry(
                str(block.get("id") or ""), str(block.get("name") or ""), block.get("input"),
            ))
    return entries


def _tool_result_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text") or ""))
            elif isinstance(block, dict) and block.get("type") == "image":
                parts.append("[Image]")
        return "\n".join(p for p in parts if p)
    return ""


def _tool_result_image(content: object) -> str:
    """The last image a tool returned (a screenshot), cached as a file."""
    if not isinstance(content, list):
        return ""
    for block in reversed(content):
        if isinstance(block, dict) and block.get("type") == "image":
            return _image_path(block.get("source"))
    return ""


def _image_path(source: object) -> str:
    """The local file of a pasted image block: its inline base64, cached."""
    if isinstance(source, dict) and source.get("type") == "base64":
        return rich_images.store_inline(str(source.get("media_type") or ""), source.get("data"))
    return ""


def _user_entries(content: object, prompt: str) -> list[dict]:
    """A user record's steps: the prompt in full with its images, or the
    results of the tools the agent called."""
    entries: list[dict] = []
    if prompt:
        entries.append(prompt_entry(getattr(prompt, "full", "") or prompt))
    if isinstance(content, list):
        images = 0
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_result":
                entries.append(tool_result_entry(
                    str(block.get("tool_use_id") or ""),
                    _tool_result_text(block.get("content")),
                    is_error=bool(block.get("is_error")),
                    image=_tool_result_image(block.get("content")),
                ))
            elif block.get("type") == "image" and prompt:
                images += 1
                entries.append(image_entry(f"[Image #{images}]", _image_path(block.get("source"))))
    return entries


def _has_pasted_images(content: object) -> bool:
    """A prompt with pasted images: a content list of text and image blocks, as
    opposed to tool results (which may hold images too) and injected text lists."""
    if not isinstance(content, list):
        return False
    types = {b.get("type") for b in content if isinstance(b, dict)}
    return "image" in types and "tool_result" not in types


# Claude's tool for putting a multiple-choice question to the user. The turn
# pauses on it with stop_reason=tool_use, so no turn_complete is emitted and
# the pane would otherwise just fall silent and drift to idle.
_QUESTION_TOOL = "AskUserQuestion"


def _asks_user_question(msg: dict) -> bool:
    """True when this assistant message parks the turn on a user question."""
    content = msg.get("content")
    if not isinstance(content, list):
        return False
    return any(
        isinstance(b, dict)
        and b.get("type") == "tool_use"
        and b.get("name") == _QUESTION_TOOL
        for b in content
    )


# Background work the CLI keeps running after its own turn ends: a Bash call
# with run_in_background (or one moved there by its timeout) and an async
# subagent. The main turn still ends with end_turn, so without these the pane
# reads as idle while the work runs. Detail values are the cross-end contract
# the frontend's RUNNING badge keys on; the task ids ride in `text`, one per
# line, because an end record can name several tasks at once.
BACKGROUND_START_DETAIL = "background:start"
BACKGROUND_END_DETAIL = "background:end"
# A STOP the CLI acted on: Claude writes this user record (as a text block, as
# the cut-off tool's result, or as a plain string) when a turn is interrupted.
# The frontend keeps the STOP badge on it; with no such record the badge reads
# "STOP not applied" (Ctrl-C only cleared the input box).
INTERRUPT_DETAIL = "user:interrupted"
_INTERRUPT_PREFIX = "[Request interrupted by user"


def _is_interrupt_record(content: Any) -> bool:
    if isinstance(content, str):
        return content.startswith(_INTERRUPT_PREFIX)
    if not isinstance(content, list):
        return False
    for block in content:
        if not isinstance(block, dict):
            continue
        text = block.get("text") if block.get("type") == "text" else block.get("content")
        if _is_interrupt_record(text):
            return True
    return False


# Tools the agent uses to stop a background task itself. Such a stop writes no
# <task-notification>, so the tool call is the only end record it leaves.
_TASK_STOP_TOOLS = frozenset({"TaskStop", "KillShell", "KillBash"})
_TASK_NOTIFICATION_ID_RE = re.compile(r"<task-id>([^<]+)</task-id>")


def _background_task_started(rec: dict) -> str:
    """Task id a tool_result record launched in the background, or ""."""
    result = rec.get("toolUseResult")
    if not isinstance(result, dict):
        return ""
    task_id = result.get("backgroundTaskId")
    if task_id:
        return str(task_id)
    status = result.get("status")
    if status == "async_launched" or (status == "forked" and result.get("background")):
        return str(result.get("agentId") or "")
    return ""


def _background_tasks_stopped_by_tool(msg: dict) -> list[str]:
    """Task ids an assistant message stops with TaskStop (or its older names)."""
    content = msg.get("content")
    if not isinstance(content, list):
        return []
    ids: list[str] = []
    for b in content:
        if not (isinstance(b, dict) and b.get("type") == "tool_use"
                and b.get("name") in _TASK_STOP_TOOLS):
            continue
        inp = b.get("input") if isinstance(b.get("input"), dict) else {}
        task_id = inp.get("task_id") or inp.get("shell_id")
        if task_id:
            ids.append(str(task_id))
    return ids


def _background_tasks_finished(rec: dict) -> list[str]:
    """Task ids a queued <task-notification> reports as finished.

    Only notifications carrying a <status> end a task: a Monitor event rides
    the same wrapper without one, and its task keeps running.
    """
    if rec.get("operation") != "enqueue":
        return []
    content = rec.get("content")
    if not isinstance(content, str) or "<task-notification>" not in content:
        return []
    if "<status>" not in content:
        return []
    return _TASK_NOTIFICATION_ID_RE.findall(content)


_PREVIEW_MAX_CHARS = 80


def first_user_prompts(path: Path, limit: int = 2) -> list[str]:
    """The first ``limit`` real human prompts from a Claude .jsonl (best-effort).

    Mirrors parse_session_file's per-line ``json.loads`` loop. A "real" prompt
    is a ``type=="user"`` record whose ``message.content`` is a plain string of
    human text — not a tool_result / injected-text list, and not a slash-command
    or system wrapper (those render as a string starting with "<", e.g.
    ``<command-name>``, ``<task-notification>``, ``<local-command-stdout>``).
    Each prompt is truncated to ~80 chars. Malformed lines are skipped;
    returns ``[]`` when the file cannot be opened.
    """
    out: list[str] = []
    try:
        fh = path.open(encoding="utf-8")
    except OSError as err:
        log.debug("open %s failed: %s", path, err)
        return out

    with fh:
        for raw in fh:
            if len(out) >= limit:
                break
            raw = raw.strip()
            if not raw:
                continue
            try:
                rec = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if rec.get("type") != "user" or rec.get("isMeta"):
                continue  # isMeta: Claude Code's own notes (an image Read's size line)
            msg = rec.get("message")
            if not isinstance(msg, dict):
                continue
            content = msg.get("content")
            if not isinstance(content, str):
                continue  # tool_result / injected-text lists aren't human prompts
            text = content.strip()
            if not text or text.startswith("<"):
                continue  # command wrappers, task-notifications, resume stubs
            out.append(text[:_PREVIEW_MAX_CHARS])
    return out


def _int(v) -> int:  # noqa: ANN001
    try:
        return max(0, int(v))
    except (TypeError, ValueError):
        return 0


def claude_projects_root() -> Path | None:
    """First-hit-wins default projects root (backend-process view).

    $CLAUDE_CONFIG_DIR overrides; the fallbacks are tried in CodexBar order.
    Returning a single root (not all of them) avoids double-counting if a
    user has both ~/.config/claude and ~/.claude populated by accident.

    Module-level so the log reader and the resume preflight resolve the root
    the same way — the preflight used to hardcode ~/.claude.
    """
    env_dir = os.environ.get("CLAUDE_CONFIG_DIR")
    candidates: list[Path] = []
    if env_dir:
        candidates.append(Path(env_dir) / "projects")
    candidates.append(Path.home() / ".config" / "claude" / "projects")
    candidates.append(Path.home() / ".claude" / "projects")
    for p in candidates:
        if p.is_dir():
            return p
    return None


#: A transcript's first lines carry its cwd; anything past these never will.
SESSION_CWD_SCAN_LINES = 50
_session_cwds: dict[tuple[str, int], str] = {}
# Files whose first SESSION_CWD_SCAN_LINES lines name no cwd: they never will, and
# re-scanning them on every parse would read those lines again on each append.
_session_cwd_misses: set[tuple[str, int]] = set()


class ClaudeLogReader(LogReader):
    vendor: str = "claude"

    #: turns_for_session groups on the transcript's own promptId.
    turns_method: str = "exact"

    #: parse_activity walks a dense ascending line counter and resumes from
    #: one high-water mark, so an old file can be seeded to EOF by counting
    #: lines rather than replaying it (log_readers.base).
    activity_resumes_by_line: bool = True

    #: parse_activity reads a byte ``span`` on request, so rich.history reads
    #: a long transcript back from its end (app.scan_session_history).
    activity_spans: bool = True

    def __init__(self) -> None:
        super().__init__()
        # path -> {high-water line: (byte offset just past it, inode)}: where
        # parse_activity picks a file up again (log_readers.base
        # remember_resume_point). Memory only; a miss reads from the head,
        # exactly as before.
        self._activity_resume: dict[str, dict[int, tuple[int, int]]] = {}
        # path -> the current turn's earlier assistant messages holding MSG blocks,
        # handed to its turn_complete as ``turn_msgs``. Memory only.
        self._turn_msgs: dict[str, list[str]] = {}
        # Paths whose held messages already rode on a wordless turn end (kept for
        # its words half): a handed-over message after it must not carry them on.
        self._turn_msgs_rode: set[str] = set()

    def _default_root(self) -> Path | None:
        return claude_projects_root()

    def project_dirs(self) -> list[Path]:
        """The single default projects root (empty list when none exists).

        Managed-account panes run with CLAUDE_CONFIG_DIR pointed at an isolated
        home, but that home's ``projects`` is symlinked back to the real home
        (credential_vault), so every account's sessions resolve into this one
        root — no separate profile-home scan is needed. Returned as a list for
        the callers that iterate it."""
        default = self._default_root()
        return [default] if default is not None else []

    def session_files(self) -> list[Path]:
        out: list[Path] = []
        for root in self.project_dirs():
            try:
                for child in root.iterdir():
                    if not child.is_dir():
                        continue
                    for f in child.iterdir():
                        if f.is_file() and f.suffix == ".jsonl":
                            out.append(f)
            except OSError as err:
                log.debug("enumerate %s failed: %s", root, err)
        return out

    def session_files_for_workspace(self, workspace_path: str) -> list[Path]:
        """Only the jsonl files under this workspace's project subdirectory.

        Claude names each project dir after the encoded cwd, so one
        workspace maps to exactly one folder — we can enumerate just that
        folder instead of the entire (potentially multi-GB) projects root.
        """
        encoded = encode_claude_cwd(workspace_path)
        out: list[Path] = []
        for root in self.project_dirs():
            d = root / encoded
            if not d.is_dir():
                continue
            try:
                for f in d.iterdir():
                    if f.is_file() and f.suffix == ".jsonl":
                        out.append(f)
            except OSError as err:
                log.debug("enumerate %s failed: %s", d, err)
        return out

    def own_session_files(self, workspace_path: str) -> list[Path]:
        """session_files_for_workspace without a neighbour's sessions: the folder can
        be shared (see session_in_workspace). The folder-wide list stays what pane
        baselines and replays use; this one is for showing a workspace its own."""
        return [
            p for p in self.session_files_for_workspace(workspace_path)
            if self.session_in_workspace(str(p), workspace_path) is not False
        ]

    def session_in_workspace(self, file_path: str, workspace_path: str) -> bool | None:
        """Claude's folder name is lossy: every non-alphanumeric character becomes
        "-", so two Chinese folder names of the same length share one folder. The
        transcript's own cwd is what tells them apart."""
        cwd = unicodedata.normalize("NFC", self._session_cwd(Path(file_path)))
        if not cwd:
            return None
        root = unicodedata.normalize("NFC", workspace_path.rstrip("/\\"))
        return cwd == root or cwd.startswith((root + "/", root + "\\"))

    def _session_cwd(self, path: Path) -> str:
        """The cwd a transcript started in. The inode is in the key because a session
        id can come back as a new file at the same path, from another workspace."""
        try:
            key = (str(path), path.stat().st_ino)
        except OSError:
            return ""
        if key in _session_cwd_misses:
            return ""
        cwd = _session_cwds.get(key) or self._read_session_cwd(path)
        if cwd:
            _session_cwds[key] = cwd
        return cwd

    def _read_session_cwd(self, path: Path) -> str:
        try:
            with path.open(encoding="utf-8", errors="replace") as fh:
                scanned = 0
                for raw in islice(fh, SESSION_CWD_SCAN_LINES):
                    scanned += 1
                    try:
                        rec = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    cwd = rec.get("cwd") if isinstance(rec, dict) else None
                    if cwd and isinstance(cwd, str):
                        return cwd
                if scanned >= SESSION_CWD_SCAN_LINES:
                    _session_cwd_misses.add((str(path), os.fstat(fh.fileno()).st_ino))
        except OSError as err:
            log.debug("read cwd of %s failed: %s", path, err)
        return ""

    def cwd_from_file(self, path: Path) -> str:
        """The cwd the transcript records (read once per file, then cached).

        Only a transcript that names none falls back to reversing the folder
        name, `-foo-bar-baz` → `/foo/bar/baz`: that guess is lossy (a literal
        `-`, or any non-ASCII name, comes back wrong), and folders that encode
        alike would all get the same answer.
        """
        cwd = self._session_cwd(path)
        if cwd:
            return unicodedata.normalize("NFC", cwd)
        try:
            project_dir_name = path.parent.name
        except Exception:
            return ""
        if not project_dir_name.startswith("-"):
            return ""
        return project_dir_name.replace("-", "/")

    def parse_session_file(
        self, path: Path, seen_keys: set[str]
    ) -> list[TokenUsage]:
        out: list[TokenUsage] = []
        cwd = self.cwd_from_file(path)
        session_id = path.stem

        try:
            fh = path.open(encoding="utf-8")
        except OSError as err:
            log.debug("open %s failed: %s", path, err)
            return out

        with fh:
            for line_no, raw in enumerate(fh, 1):
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    rec = json.loads(raw)
                except json.JSONDecodeError:
                    log.debug("%s:%d malformed JSON, skipping", path.name, line_no)
                    continue

                if rec.get("type") != "assistant":
                    continue
                msg = rec.get("message")
                if not isinstance(msg, dict):
                    continue
                usage = msg.get("usage")
                if not isinstance(usage, dict):
                    continue

                msg_id = str(msg.get("id") or "")
                req_id = str(rec.get("requestId") or "")
                dedup_key = f"{msg_id}::{req_id}"
                if dedup_key == "::" or dedup_key in seen_keys:
                    continue

                input_tokens = (
                    _int(usage.get("input_tokens"))
                    + _int(usage.get("cache_read_input_tokens"))
                    + _int(usage.get("cache_creation_input_tokens"))
                )
                output_tokens = _int(usage.get("output_tokens"))
                if input_tokens == 0 and output_tokens == 0:
                    continue

                seen_keys.add(dedup_key)
                out.append(
                    TokenUsage(
                        vendor="claude",
                        input_tokens=input_tokens,
                        output_tokens=output_tokens,
                        cwd=cwd,
                        session_id=session_id,
                        file_path=str(path),
                        dedup_key=dedup_key,
                        timestamp=str(rec.get("timestamp") or ""),
                        model=str(msg.get("model") or ""),
                        cache_read_tokens=_int(usage.get("cache_read_input_tokens")),
                        cache_creation_tokens=_int(usage.get("cache_creation_input_tokens")),
                        cli_version=str(rec.get("version") or ""),
                    )
                )
        return out

    def parse_incremental(
        self,
        path: Path,
        checkpoint: dict,
    ) -> IncrementalParseResult:
        """Parse only complete JSONL records after the persisted byte offset.

        Streams the tail (JsonlTail): only the assistant records that carry
        usage leave anything behind, so a large unread tail no longer sits in
        memory as parsed dicts all at once.
        """
        out: list[TokenUsage] = []
        with JsonlTail(path, checkpoint) as tail:
            recent = [] if tail.rotated else [str(k) for k in checkpoint.get("recent_keys", [])][-64:]
            recent_set = set(recent)
            cwd = self.cwd_from_file(path)
            session_id = path.stem
            self._usage_events(tail, recent, recent_set, cwd, session_id, path, out)
        final_checkpoint = tail.checkpoint
        # Each event's checkpoint is the final one at that event's offset; the
        # final fields are only known once the tail is read.
        for ev in out:
            event_checkpoint = dict(final_checkpoint)
            event_checkpoint.update(ev.checkpoint)
            ev.checkpoint = event_checkpoint
        final_checkpoint["recent_keys"] = recent
        return IncrementalParseResult(out, final_checkpoint)

    @staticmethod
    def _usage_events(
        records: Iterable[tuple[int, dict[str, Any] | None]],
        recent: list[str],
        recent_set: set[str],
        cwd: str,
        session_id: str,
        path: Path,
        out: list[TokenUsage],
    ) -> None:
        """Append one TokenUsage per new usage record; `recent` is updated in place."""
        for end, rec in records:
            if rec is None or rec.get("type") != "assistant":
                continue
            msg = rec.get("message")
            if not isinstance(msg, dict):
                continue
            usage = msg.get("usage")
            if not isinstance(usage, dict):
                continue
            dedup_key = f"{msg.get('id') or ''}::{rec.get('requestId') or ''}"
            if dedup_key == "::" or dedup_key in recent_set:
                continue
            input_tokens = (
                _int(usage.get("input_tokens"))
                + _int(usage.get("cache_read_input_tokens"))
                + _int(usage.get("cache_creation_input_tokens"))
            )
            output_tokens = _int(usage.get("output_tokens"))
            if input_tokens == 0 and output_tokens == 0:
                continue
            recent.append(dedup_key)
            del recent[:-64]
            recent_set.clear()
            recent_set.update(recent)
            cache_split = usage.get("cache_creation")
            if not isinstance(cache_split, dict):
                cache_split = {}
            out.append(TokenUsage(
                vendor="claude",
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cwd=cwd,
                session_id=session_id,
                file_path=str(path),
                dedup_key=dedup_key,
                timestamp=str(rec.get("timestamp") or ""),
                model=str(msg.get("model") or ""),
                checkpoint={"offset": end, "recent_keys": list(recent)},
                cache_read_tokens=_int(usage.get("cache_read_input_tokens")),
                cache_creation_tokens=_int(usage.get("cache_creation_input_tokens")),
                cli_version=str(rec.get("version") or ""),
                # The 1-hour TTL share of cache_creation, priced 2x input rather
                # than 1.25x (cost_ledger).
                raw={"cache_write_1h": _int(cache_split.get("ephemeral_1h_input_tokens"))},
            ))

    def turns_for_session(self, path: Path, session_id: str = "") -> list[TurnUsage]:
        """One turn per `promptId`: every human `user` record (no
        toolUseResult) carries the id of the prompt it belongs to, and the
        assistant records that follow — which carry none — belong to the
        latest one. Grouping on the id rather than on each user record keeps
        a prompt's attachments, images and a compaction summary (all written
        as extra user records under the same id) inside their turn, and a
        resumed session that keeps appending to this file simply adds ids.

        Same dedup as parse_session_file (message id + requestId, so a
        streamed message split over several lines counts once), but the four
        usage counters stay apart instead of folding cache into input.
        """
        try:
            fh = path.open(encoding="utf-8")
        except OSError as err:
            log.debug("open %s failed: %s", path, err)
            return []
        sid = path.stem
        turns: dict[str, TurnUsage] = {}
        current: TurnUsage | None = None
        seen: set[str] = set()
        with fh:
            for line_no, raw in enumerate(fh, 1):
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    rec = json.loads(raw)
                except json.JSONDecodeError:
                    log.debug("%s:%d malformed JSON, skipping", path.name, line_no)
                    continue
                rtype = rec.get("type")
                msg = rec.get("message")
                if not isinstance(msg, dict):
                    continue
                ts = str(rec.get("timestamp") or "") or None
                if rtype == "user" and "toolUseResult" not in rec:
                    key = str(rec.get("promptId") or f"line:{line_no}")
                    current = turns.get(key)
                    if current is None:
                        current = turns[key] = TurnUsage(
                            turn_index=0, session_id=sid,
                            started_at=ts, ended_at=None, prompt_excerpt="",
                        )
                    content = msg.get("content")
                    text = content if isinstance(content, str) else join_text_blocks(content, "text")
                    current.prompt_excerpt = merge_prompt_excerpt(current.prompt_excerpt, text)
                    continue
                if rtype != "assistant" or current is None:
                    continue
                usage = msg.get("usage")
                if not isinstance(usage, dict):
                    continue
                dedup_key = f"{msg.get('id') or ''}::{rec.get('requestId') or ''}"
                if dedup_key == "::" or dedup_key in seen:
                    continue
                call = TurnCall(
                    ts=ts, model=str(msg.get("model") or ""),
                    input=_int(usage.get("input_tokens")),
                    cache_read=_int(usage.get("cache_read_input_tokens")),
                    cache_creation=_int(usage.get("cache_creation_input_tokens")),
                    output=_int(usage.get("output_tokens")),
                    cli_version=str(rec.get("version") or ""),
                )
                if call.input + call.cache_read + call.cache_creation + call.output == 0:
                    continue
                seen.add(dedup_key)
                current.add_call(call)
                current.ended_at = ts or current.ended_at
        out = [t for t in turns.values() if t.calls]
        for n, turn in enumerate(out, 1):
            turn.turn_index = n
        return out

    def parse_activity(
        self, path: Path, seen_keys: set[str], *, span: tuple[int, int] | None = None,
    ) -> list[ActivityEvent]:
        """Emit `agent_active` for every tool_use/text content, and
        `turn_complete` when an assistant turn ends with stop_reason=end_turn.

        Dedup keys are line-relative (file_lineno) so a streaming line that
        gets appended-to won't re-fire.

        ``span`` (start, end): a one-shot read of the lines that start in that
        byte range, ``start`` being a line start — rich.history reading a long
        transcript from its end. Lines are numbered from 1 at ``start``, so the
        walk neither uses nor records a resume point (it would name the wrong
        line); ``seen_keys`` is a fresh bag.
        """
        out: list[ActivityEvent] = []
        cwd = self.cwd_from_file(path)
        session_id = path.stem
        try:
            fh = path.open("rb")
            inode = os.fstat(fh.fileno()).st_ino
        except OSError:
            return out

        # Every non-blank line below marks itself seen on every branch, and the
        # scan is a dense ascending walk from line 1, so one high-water mark is
        # equivalent to the per-line keys this used to leave in seen_keys — and
        # does not grow with the transcript. See log_readers.base.
        high_water = activity_high_water(seen_keys)
        last_line = high_water
        # The mark skips parsing, not reading: a walk from byte 0 read a 315 MB
        # transcript in full on every append, and the serial log reader fell
        # minutes behind the Stop hook. Resume after the mark's line when this
        # is still the file (same inode, not shorter, a line end right before).
        first_line, offset = 1, 0
        resume_key = str(path)
        if span is not None:
            resume = None
            offset = span[0]
            fh.seek(offset)
        else:
            resume = resume_offset(self._activity_resume, resume_key, high_water, inode)
        if resume is not None:
            try:
                if os.fstat(fh.fileno()).st_size >= resume > 0:
                    fh.seek(resume - 1)
                    if fh.read(1) == b"\n":
                        first_line, offset = high_water + 1, resume
                fh.seek(offset)
            except OSError:
                first_line, offset = 1, 0
                fh.seek(0)
        # Byte offset just past line `last_line`, when that line ended in "\n".
        resume_at: int | None = offset if first_line > 1 else None
        # A span read is a one-shot look back; it must not feed the live turn's MSGs.
        turn_msgs = self._turn_msgs.setdefault(resume_key, []) if span is None else []
        rode = self._turn_msgs_rode if span is None else set()

        try:
            with fh:
                for line_no, raw_bytes in enumerate(fh, first_line):
                    if span is not None and offset >= span[1]:
                        break
                    offset += len(raw_bytes)
                    if line_no == high_water and raw_bytes.endswith(b"\n"):
                        resume_at = offset
                    # Strict, as the text-mode read was: a line cut mid-character
                    # raises, after the mark has kept the lines before it.
                    raw_line = raw_bytes.decode("utf-8")
                    raw = raw_line.strip()
                    if not raw:
                        continue
                    if line_no <= high_water:
                        continue
                    key = f"act:{line_no}"
                    try:
                        rec = json.loads(raw)
                    except json.JSONDecodeError:
                        # An unterminated final line is still being written.
                        # Leave the mark behind it so the completed line is
                        # read on the next poll: advancing past it dropped
                        # that line's events for good, and when the lost line
                        # was the turn's end record the pane stayed
                        # "mid-turn" forever (GitHub #21).
                        if not raw_line.endswith("\n"):
                            break
                        # A terminated line that will not parse is genuinely
                        # corrupt. Step over it for good rather than
                        # re-reading — and re-emitting — the rest of the file
                        # on every poll.
                        last_line = line_no
                        resume_at = offset
                        continue
                    last_line = line_no
                    resume_at = offset if raw_line.endswith("\n") else None

                    rtype = rec.get("type")
                    ts = str(rec.get("timestamp") or "")
                    delivery = _is_hook_delivery(rec)
                    if _is_turn_end_record(rec) or (_opens_new_turn(rec) and not delivery) \
                            or (delivery and resume_key in rode):
                        # The turn the held MSG messages belonged to is over: its end
                        # event has carried them. A message a Stop hook hands over
                        # starts the next turn with no typed prompt (2026-12-09), but
                        # one written before the turn's end record carries them on to
                        # that end: dropped there, they never reached the chat.
                        turn_msgs.clear()
                        rode.discard(resume_key)
                    if rtype == "assistant":
                        msg = rec.get("message") or {}
                        stop_reason = str(msg.get("stop_reason") or "")
                        # Mark every assistant line as activity so the watcher
                        # knows the agent is producing content. Text rides only on
                        # turn_complete (the sole event the frontend judges), so a
                        # tool-heavy turn doesn't broadcast its text on every line.
                        out.append(ActivityEvent(
                            vendor="claude",
                            event_type="agent_active",
                            cwd=cwd, session_id=session_id, file_path=str(path),
                            dedup_key=key, timestamp=ts,
                            detail="assistant", entries=_assistant_entries(msg),
                        ))
                        # AskUserQuestion parks the turn on the user without ending
                        # it, so it produces no turn_complete. Emit a distinct
                        # detail the frontend can raise QUESTION on; the matching
                        # tool_result arrives as a plain `user` event and releases
                        # it. Separate dedup key so it rides alongside the
                        # `assistant` event above rather than replacing it.
                        if _asks_user_question(msg):
                            out.append(ActivityEvent(
                                vendor="claude",
                                event_type="agent_active",
                                cwd=cwd, session_id=session_id, file_path=str(path),
                                dedup_key=f"q:{line_no}", timestamp=ts,
                                detail="assistant:question",
                            ))
                        stopped = _background_tasks_stopped_by_tool(msg)
                        if stopped:
                            out.append(ActivityEvent(
                                vendor="claude",
                                event_type="agent_active",
                                cwd=cwd, session_id=session_id, file_path=str(path),
                                dedup_key=f"bg:{line_no}", timestamp=ts,
                                detail=BACKGROUND_END_DETAIL, text="\n".join(stopped),
                            ))
                        # end_turn = clean finish, not a tool_use pause. A turn
                        # an API error ended (a usage limit, an auth failure)
                        # leaves one synthetic assistant row, stop_reason
                        # "stop_sequence" and isApiErrorMessage set, and fires
                        # StopFailure instead of Stop: it ended all the same.
                        api_error = rec.get("isApiErrorMessage") is True
                        if stop_reason == "end_turn" or api_error:
                            out.append(ActivityEvent(
                                vendor="claude",
                                event_type="turn_complete",
                                cwd=cwd, session_id=session_id, file_path=str(path),
                                dedup_key=f"turn:{line_no}", timestamp=ts,
                                detail="api_error" if api_error else stop_reason,
                                text=(final := _assistant_text(msg)),
                                turn_msgs="\n\n".join(turn_msgs),
                            ))
                            # A textless end_turn may be the first half of a turn end written
                            # in two lines (thinking, then the words): the held messages ride
                            # on it and stay for the half with the words. A turn that ended
                            # textless has them from this event (the channel's grace).
                            if final.strip() or api_error:
                                turn_msgs.clear()
                                rode.discard(resume_key)
                            elif turn_msgs:
                                rode.add(resume_key)
                        elif MSG_START_MARK in (said := _assistant_text(msg)):
                            turn_msgs.append(said)
                            rode.discard(resume_key)
                    elif rtype in ("tool_use", "user"):
                        # Real human prompts (same test as first_user_prompts:
                        # plain-string content, non-empty, not a "<...>" wrapper)
                        # carry their text so the frontend can name the pane.
                        # tool_result lists / command wrappers stay text-less.
                        text = ""
                        entries: list[dict] = []
                        # A compaction summary is written as a plain-string user
                        # record but nobody typed it, and an idle compaction has
                        # no turn after it: as prompt text it opened a chat run
                        # that never ended.
                        # An isMeta record is Claude Code's own note, such as the
                        # size line after the agent Reads an image; posted as the
                        # user's prompt it read "你：[Image: original ...]".
                        if rtype == "user" and not rec.get("isCompactSummary") and not rec.get("isMeta"):
                            msg = rec.get("message")
                            content = msg.get("content") if isinstance(msg, dict) else None
                            if isinstance(content, str):
                                text = user_prompt_text(content)
                            elif _has_pasted_images(content):
                                text = user_prompt_text(join_text_blocks(content, "text"))
                            entries = _user_entries(content, text)
                        out.append(ActivityEvent(
                            vendor="claude",
                            event_type="agent_active",
                            cwd=cwd, session_id=session_id, file_path=str(path),
                            dedup_key=key, timestamp=ts,
                            detail=str(rtype), text=text, entries=entries,
                        ))
                        msg = rec.get("message")
                        if rtype == "user" and isinstance(msg, dict) and _is_interrupt_record(msg.get("content")):
                            out.append(ActivityEvent(
                                vendor="claude",
                                event_type="agent_active",
                                cwd=cwd, session_id=session_id, file_path=str(path),
                                dedup_key=f"int:{line_no}", timestamp=ts,
                                detail=INTERRUPT_DETAIL,
                            ))
                        started = _background_task_started(rec) if rtype == "user" else ""
                        if started:
                            out.append(ActivityEvent(
                                vendor="claude",
                                event_type="agent_active",
                                cwd=cwd, session_id=session_id, file_path=str(path),
                                dedup_key=f"bg:{line_no}", timestamp=ts,
                                detail=BACKGROUND_START_DETAIL, text=started,
                            ))
                    elif rtype == "queue-operation":
                        # A background task's end is queued for the agent as a
                        # <task-notification>; the enqueue is written the moment
                        # it lands, whether or not the agent is mid-turn.
                        finished = _background_tasks_finished(rec)
                        if finished:
                            out.append(ActivityEvent(
                                vendor="claude",
                                event_type="agent_active",
                                cwd=cwd, session_id=session_id, file_path=str(path),
                                dedup_key=f"bg:{line_no}", timestamp=ts,
                                detail=BACKGROUND_END_DETAIL, text="\n".join(finished),
                            ))
        finally:
            set_activity_high_water(seen_keys, last_line)
            if resume_at is not None and span is None:
                remember_resume_point(self._activity_resume, resume_key, last_line, resume_at, inode)
        return out


# ---- attribution/watch hooks ----------------------------------------------

def _pane_cwd_match(self, usage, pane_cwd, pane_id):
    # Claude names its per-project dir after the encoded cwd; the file path
    # carries it. The encoding is lossy, so a neighbour's folder can match too:
    # the transcript's own cwd rules it out. One with no cwd yet stays a match.
    expected_dir = encode_claude_cwd(pane_cwd)
    if expected_dir not in Path(usage.file_path).parts:
        return False
    return self.session_in_workspace(usage.file_path, pane_cwd) is not False


ClaudeLogReader.pane_cwd_match = _pane_cwd_match


# ---- credentials -----------------------------------------------------------

CLAUDE_KEYCHAIN_SERVICE = "Claude Code-credentials"


def read_claude_credentials_file(home: Path) -> dict | None:
    """Parse ``~/.claude/.credentials.json``. Returns the claudeAiOauth dict
    or None when absent/unusable (an mcpOAuth-only payload counts as absent)."""
    path = home / ".claude" / ".credentials.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    oauth = data.get("claudeAiOauth") if isinstance(data, dict) else None
    if not isinstance(oauth, dict) or not oauth.get("accessToken"):
        return None
    return oauth


def parse_claude_credentials(raw: str | None) -> dict | None:
    """Extract Claude OAuth data from a vault credential payload."""
    if raw is None:
        return None
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    oauth = data.get("claudeAiOauth") if isinstance(data, dict) else None
    if not isinstance(oauth, dict) or not oauth.get("accessToken"):
        return None
    return oauth




# A failed Keychain read (denied prompt, timeout) is remembered so we don't
# re-prompt every poll — but only for a cooldown window, so a transient failure
# (e.g. a slow security call during an account switch) self-heals without an app
# restart. monotonic timestamp; None means no active cooldown.
_KEYCHAIN_COOLDOWN_S = 300.0
_keychain_failed_at: float | None = None


from ..usage_common import (  # noqa: E402,F401
    _KEYCHAIN_COOLDOWN_S as _SHARED_KEYCHAIN_COOLDOWN_S,
    communicate_or_kill as _communicate_or_kill,
)


async def read_claude_credentials(home: Path) -> dict | None:
    """File first; on macOS fall back to the Keychain generic password the
    Claude Code CLI writes. A failed Keychain read is remembered for
    ``_KEYCHAIN_COOLDOWN_S`` (the prompt/denial would otherwise re-fire every
    poll), then retried so a transient failure self-heals."""
    global _keychain_failed_at
    oauth = read_claude_credentials_file(home)
    if oauth is not None:
        return oauth
    if sys.platform != "darwin":
        return None
    now = time.monotonic()
    if _keychain_failed_at is not None and now - _keychain_failed_at < _KEYCHAIN_COOLDOWN_S:
        return None
    try:
        proc = await asyncio.create_subprocess_exec(
            "/usr/bin/security", "find-generic-password",
            "-s", CLAUDE_KEYCHAIN_SERVICE, "-w",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        out = await _communicate_or_kill(proc, timeout=2.0)
        if proc.returncode != 0:
            _keychain_failed_at = now
            return None
        _keychain_failed_at = None
        data = json.loads(out.decode("utf-8", "replace").strip())
        oauth = data.get("claudeAiOauth") if isinstance(data, dict) else None
        if not isinstance(oauth, dict) or not oauth.get("accessToken"):
            return None
        return oauth
    except (OSError, ValueError, asyncio.TimeoutError):
        _keychain_failed_at = now
        return None




# ---- usage quota: the CLI's own /usage report --------------------------------
# (nothing here talks to Anthropic; Claude Code makes the request under its own
# identity and prints the answer.)

# ``claude -p /usage`` prints the quota report to stdout and exits — no pty, no
# prompt to wait for, no keystrokes to time. The MCP flags keep the probe from
# starting the user's MCP servers; ``--no-session-persistence`` keeps it out of
# the session list. It does not consume quota and needs no trust record for the
# cwd. Older CLIs that lack the print form fail here with a clear error; there
# is deliberately no fallback to driving the interactive UI.
USAGE_ARGS = (
    "--strict-mcp-config",
    "--mcp-config", '{"mcpServers":{}}',
    "--no-session-persistence",
    "-p", "/usage",
)
# ~2s idle, but that is the floor, not the shape: the probe boots a whole
# Claude Code, so it scales with how busy the machine already is. Measured on a
# machine running ~20 CLI panes: 21s, 25s, 26s, 52s for the same command back to
# back. At 90s that left no headroom — a run of eight consecutive timeouts froze
# the badge on a 2.5h-old reading, each one paying for a full CLI boot and
# throwing the result away. The read is rate-limited to one per
# CLAUDE_CLI_READ_INTERVAL either way, so waiting longer costs nothing a
# failed read did not already cost; giving up early costs the whole reading.
USAGE_TIMEOUT_S = 180.0

_ENV_DROP = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CONFIG_DIR")

# "Current session: 61% used · resets Aug 26 at 5:29am (Asia/Taipei)"
# "Current week (all models): 63% used · resets Aug 26 at 4:59am (Asia/Taipei)"
# "Current week (Fable): 35% used · resets Aug 26 at 4:59am (Asia/Taipei)"
_SESSION_LINE = re.compile(r"^Current session\s*:\s*(.*)$", re.I)
_WEEK_LINE = re.compile(r"^Current week\s*\((.+?)\)\s*:\s*(.*)$", re.I)
_PERCENT = re.compile(r"(\d+(?:\.\d+)?)%\s+used", re.I)
_RESETS = re.compile(r"\bresets\s+(.+?)\s*$", re.I)
# Both wordings of the report's first line: "...your subscription to power..."
# and "...your overages to power...".
_REPORT_HEADER = "You are currently using your"


def _parse_reset(phrase: str, now: datetime) -> str | None:
    """"Aug 7 at 11:59am (Asia/Taipei)" / "5:59am (Asia/Taipei)" -> ISO 8601.

    Returns None whenever the phrase is not confidently understood — the UI
    drops the countdown for that window, which beats inventing a time. The
    wording is the CLI's own and localized, so this only claims to handle the
    English form it ships today."""
    tz_match = re.search(r"\(([A-Za-z_]+/[A-Za-z_+\-]+)\)", phrase)
    if not tz_match:
        return None
    try:
        tz = ZoneInfo(tz_match.group(1))
    except (ZoneInfoNotFoundError, ValueError):
        return None
    body = phrase[: tz_match.start()].strip().rstrip("·").strip()

    clock = re.search(r"(\d{1,2})(?::(\d{2}))?\s*([ap]m)", body, re.I)
    if not clock:
        return None
    hour = int(clock.group(1)) % 12
    if clock.group(3).lower() == "pm":
        hour += 12
    minute = int(clock.group(2) or 0)

    local_now = now.astimezone(tz)
    dated = re.match(r"([A-Z][a-z]{2})\s+(\d{1,2})\b", body)
    if dated:
        months = ("jan", "feb", "mar", "apr", "may", "jun",
                  "jul", "aug", "sep", "oct", "nov", "dec")
        try:
            month = months.index(dated.group(1).lower()) + 1
        except ValueError:
            return None
        day = int(dated.group(2))
        year = local_now.year
        # The panel never dates the past; a month behind us means next year.
        if month < local_now.month - 6:
            year += 1
        try:
            when = local_now.replace(
                year=year, month=month, day=day,
                hour=hour, minute=minute, second=0, microsecond=0,
            )
        except ValueError:
            return None
    else:
        when = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if when <= local_now:  # a bare clock time means the next one
            when += timedelta(days=1)
    return when.astimezone(ZoneInfo("UTC")).isoformat().replace("+00:00", "Z")


def parse_usage_panel(text: str, *, now: datetime | None = None) -> list[dict]:
    """Windows in the shape ``usage_service._window`` produces, read from the
    plain text ``claude -p /usage`` prints — one line per window."""
    from ..usage_common import _window

    now = now or datetime.now().astimezone()
    found: dict[str, dict] = {}

    for line in text.splitlines():
        line = line.strip()
        session = _SESSION_LINE.match(line)
        if session:
            key, kind, label, rest = "session", "session", "Session (5h)", session.group(1)
        else:
            week = _WEEK_LINE.match(line)
            if not week:
                continue
            scope = week.group(1).strip()
            rest = week.group(2)
            if scope.lower() == "all models":
                key, kind, label = "weekly", "weekly", "Weekly (all models)"
            else:
                key, kind, label = f"weekly:{scope}", "weekly-model", f"Weekly ({scope})"
        pct_hit = _PERCENT.search(rest)
        if not pct_hit:
            continue  # a window with no figure is dropped, never guessed
        reset_hit = _RESETS.search(rest)
        resets = _parse_reset(reset_hit.group(1), now) if reset_hit else None
        found[key] = _window(kind, label, float(pct_hit.group(1)), resets)

    order = {"session": 0, "weekly": 1}
    return [found[k] for k in sorted(found, key=lambda k: (order.get(k, 2), k))]


def usage_panel_absent_windows(text: str) -> list[str]:
    """``["session"]`` when the report proves this account has no session
    window, else ``[]``.

    A verified Ultra account has no 5-hour limit, and Claude Code prints no
    session row for it. That has to be told apart from a row we failed to read,
    so the proof is a report that is whole and leaves nothing unaccounted for:
    the header above the weekly rows, the all-models figure, something after
    the weekly rows, no session row in any form, and no percentage in a row we
    do not recognise (the shape a renamed session row would take). Anything less
    says nothing, which leaves the window unknown, as a reading missing it
    always has been."""
    lines = [line.strip() for line in text.splitlines()]
    week_rows = [i for i, line in enumerate(lines) if _WEEK_LINE.match(line)]
    if not week_rows or "current session" in text.lower():
        return []
    if not any(line.startswith(_REPORT_HEADER) for line in lines[:week_rows[0]]):
        return []
    if not any(lines[week_rows[-1] + 1:]):
        return []
    if any(_PERCENT.search(line) and not _WEEK_LINE.match(line) for line in lines):
        return []
    if not any(window["kind"] == "weekly" for window in parse_usage_panel(text)):
        return []
    return ["session"]


def _panel_probe_env(config_dir: str | None = None) -> dict[str, str]:
    """The probe's environment. ``config_dir`` asks an account that signed in
    inside its own CLAUDE_CONFIG_DIR instead of the live login."""
    env = dict(os.environ)
    for key in _ENV_DROP:
        env.pop(key, None)
    env.update({"TERM": "xterm-256color", "COLUMNS": "100", "LINES": "40"})
    if config_dir:
        env["CLAUDE_CONFIG_DIR"] = config_dir
    return env


# How long a probe we stop waiting for gets to leave by itself: first after its
# stdin closes, then after a SIGTERM. It may be renewing its login, and a CLI
# killed between the server's answer and its own save leaves the account with a
# refresh token that no longer works.
PROBE_STDIN_GRACE_S = 10.0
PROBE_TERM_GRACE_S = 5.0
# The most a new read waits for the same account's cancelled probe: both graces
# and the last 3s, with a little to spare. After that it reads anyway.
PROBE_LEFT_WAIT_S = 20.0
# Probes on their way out -> the config dir they run on. Also what keeps the
# tasks alive: the loop itself only holds them weakly.
_probe_endings: dict[asyncio.Task, str | None] = {}


async def _probe_left(proc: Any, seconds: float) -> bool:
    """Whether the probe exits within ``seconds``. Its output is read
    meanwhile, so a full pipe cannot hold it up."""
    try:
        await asyncio.wait_for(proc.communicate(), timeout=seconds)
    except (asyncio.TimeoutError, OSError, ValueError):
        pass
    return proc.returncode is not None


def _signal_probe(pid: int, *, force: bool) -> None:
    try:
        osplat.process_tree.kill_group(osplat.process_tree.group_of(pid), force=force)
    except (ProcessLookupError, PermissionError, OSError):
        pass


async def _end_probe_steps(proc: Any) -> None:
    if proc.stdin is not None:
        proc.stdin.close()
        if await _probe_left(proc, PROBE_STDIN_GRACE_S):
            return
    # On Windows this already ends it: there is no softer signal there.
    _signal_probe(proc.pid, force=False)
    if await _probe_left(proc, PROBE_TERM_GRACE_S):
        return
    log.info("claude usage: a CLI did not leave when asked and was killed")
    _signal_probe(proc.pid, force=True)
    await _probe_left(proc, 3)


def _end_probe(proc: Any, config_dir: str | None) -> asyncio.Task:
    """End a probe on a task of its own. A read that ran out of time awaits it
    (shielded); a cancelled one does not, so an account switch never waits."""
    task = asyncio.create_task(_end_probe_steps(proc))
    _probe_endings[task] = config_dir
    task.add_done_callback(lambda done: _probe_endings.pop(done, None))
    return task


async def _earlier_probes_left(config_dir: str | None) -> None:
    """Wait for this account's cancelled probes, so that no two of them renew
    the same login side by side; never longer than ``PROBE_LEFT_WAIT_S``."""
    loop = asyncio.get_running_loop()
    leaving = [t for t, d in _probe_endings.items() if d == config_dir and t.get_loop() is loop]
    if leaving:
        await asyncio.wait(leaving, timeout=PROBE_LEFT_WAIT_S)


def _first_line(*streams: str) -> str:
    for stream in streams:
        for line in stream.splitlines():
            if line.strip():
                return line.strip()
    return ""


_HINT_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*(?:\x07|\x1b\\)|[\x00-\x08\x0b-\x1f\x7f]")
_HINT_EMAIL = re.compile(r"[^\s()<>\[\]]+@[^\s()<>\[\]]+")
_HINT_UUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
_HINT_HEX_ID = re.compile(r"\b(?=[0-9a-fA-F]*\d)[0-9a-fA-F]{8,}\b")
_HINT_TOKEN = re.compile(r"[A-Za-z0-9_\-.+/=]{24,}")
_HINT_MAX = 160


def usage_output_hint(text: str) -> str:
    """The first line ``claude -p /usage`` printed, safe for a log or a badge.

    When the panel holds no windows, that line is the only clue to why (a
    login prompt, an error). Escape sequences, email addresses, UUIDs, hex ids
    such as account slots, and anything token-shaped are replaced before it
    leaves this function, and the line is capped."""
    for raw in _HINT_ANSI.sub("", text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        line = _HINT_EMAIL.sub("[email]", line)
        line = _HINT_UUID.sub("[id]", line)
        line = _HINT_TOKEN.sub("[redacted]", line)
        line = _HINT_HEX_ID.sub("[id]", line)
        return line[:_HINT_MAX]
    return ""


# What Claude Code prints when the login it runs on is dead: the print form's
# "Failed to authenticate: this login reached its time limit and cannot be
# renewed. Run `claude auth login` ...", and the interactive "Login expired /
# Login reached its time limit / OAuth token revoked · Please run /login".
# A bare "Please run /login" is not enough ("Invalid API key" says it too).
_LOGIN_DEAD = re.compile(
    r"reached its time limit|oauth token (?:has been )?revoked|login expired", re.I,
)


def usage_login_dead(text: str) -> bool:
    """Whether a ``/usage`` read failed because its login can no longer sign
    in (as opposed to a timeout or a panel that did not render)."""
    return bool(_LOGIN_DEAD.search(" ".join((text or "").split())))


async def read_usage_panel(binary: str, config_dir: str | None = None) -> str:
    """Run ``claude -p /usage`` and return what it printed.

    Raises ``RuntimeError`` with a message fit for the badge's ``error`` field:
    a timeout, a non-zero exit with the CLI's first stderr line, or — when the
    exit carried no usage line at all — a note that the CLI needs updating."""
    started = time.monotonic()
    proc = await asyncio.create_subprocess_exec(
        *osplat.paths.launch_argv(binary, USAGE_ARGS),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=_panel_probe_env(config_dir), start_new_session=True,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=USAGE_TIMEOUT_S)
        # A successful read used to leave no trace, so how close the probe was
        # running to USAGE_TIMEOUT_S could only be guessed at after the fact —
        # and guessing is what set the budget too low the first time.
        log.info("claude /usage read ok in %.1fs (budget %.0fs)",
                 time.monotonic() - started, USAGE_TIMEOUT_S)
    except asyncio.CancelledError:
        # An account switch abandons this read (UsageService.
        # _cancel_claude_reads). The probe runs in its own session, so nothing
        # reaps it once we stop waiting: without this an abandoned Claude Code
        # keeps running for minutes — on the very machine whose load made the
        # read slow enough to be worth abandoning. Same leak the timeout path
        # was written to prevent; cancellation is just the second way in.
        _end_probe(proc, config_dir)
        raise
    except asyncio.TimeoutError:
        await asyncio.shield(_end_probe(proc, config_dir))
        raise RuntimeError(f"claude -p /usage timed out after {USAGE_TIMEOUT_S:.0f}s")
    text = out.decode("utf-8", "replace")
    stderr = err.decode("utf-8", "replace")
    if proc.returncode != 0:
        detail = _first_line(stderr, text)
        if not any(_SESSION_LINE.match(l.strip()) or _WEEK_LINE.match(l.strip())
                   for l in text.splitlines()):
            raise RuntimeError(
                f"claude exited {proc.returncode} without a usage report — "
                f"the CLI needs updating to one that understands `-p /usage`"
                + (f": {detail}" if detail else "")
            )
        raise RuntimeError(
            f"claude exited {proc.returncode}" + (f": {detail}" if detail else "")
        )
    return text


# ---- usage quota: the light query ------------------------------------------
# ``/usage`` also reports what the usage went on, and for that it reads every
# transcript touched in the last seven days: gigabytes on a busy machine,
# once per account (measured 2026-12-22: 45-139s and 32-35 CPU seconds a read).
# The CLI answers the same plan figures to a ``get_usage`` control request, and
# ``skip_behaviors`` leaves the transcripts alone (1.5s and 0.6 CPU seconds). The request is marked
# experimental, so an answer is used only when it is complete and recognised;
# anything else falls back to ``/usage``, and the log says why.
LIGHT_USAGE_ARGS = (
    "--strict-mcp-config",
    "--mcp-config", '{"mcpServers":{}}',
    "--no-session-persistence",
    "--safe-mode",
    "-p",
    "--input-format", "stream-json",
    "--output-format", "stream-json",
    "--verbose",
)
_LIGHT_REQUEST_ID = "navide-usage"
_LIGHT_REQUEST = json.dumps({
    "type": "control_request",
    "request_id": _LIGHT_REQUEST_ID,
    "request": {"subtype": "get_usage", "skip_behaviors": True},
}) + "\n"
LIGHT_USAGE_TIMEOUT_S = 60.0
# How long a CLI that cannot answer (an older one, or one too slow to) is read
# through ``/usage`` directly instead of paying for both on every read.
LIGHT_USAGE_RETRY_S = 3600.0
# The CLI's start-up line lists every tool and command it has.
_LIGHT_LINE_LIMIT = 8 * 1024 * 1024
# binary identity -> (monotonic time to try again, why it was given up)
_light_usage_off: dict[tuple, tuple[float, str]] = {}


class LightUsageError(Exception):
    """The light query gave nothing usable. ``unsupported`` blames the CLI
    itself rather than this one answer. The message is ours, never the CLI's:
    it goes to the log."""

    def __init__(self, reason: str, *, unsupported: bool = False) -> None:
        super().__init__(reason)
        self.unsupported = unsupported


def _light_binary_key(binary: str) -> tuple:
    """Changes when the CLI is updated, so an update is tried at once."""
    try:
        real = os.path.realpath(binary)
        info = os.stat(real)
        return (real, info.st_mtime_ns, info.st_size)
    except OSError:
        return (binary,)


def _light_percent(raw: Any) -> float:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not 0 <= raw <= 100:
        raise LightUsageError("a window has no usable percentage")
    return float(raw)


def _light_reset(raw: Any, percent: float) -> str | None:
    """The reset in the form ``_parse_reset`` gives: UTC, to the minute."""
    if raw is None:
        if percent > 0:
            raise LightUsageError("a window in use has no reset time")
        return None
    try:
        when = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        raise LightUsageError("a reset time is not readable") from None
    if when.tzinfo is None:
        raise LightUsageError("a reset time has no time zone")
    when = when.astimezone(ZoneInfo("UTC")).replace(second=0, microsecond=0)
    return when.isoformat().replace("+00:00", "Z")


def parse_light_usage(reply: Any) -> tuple[list[dict], list[str]]:
    """``(windows, absent windows)`` from a ``get_usage`` reply, the same as
    ``parse_usage_panel`` and ``usage_panel_absent_windows`` read from the
    printed report.

    Raises ``LightUsageError`` unless the reply accounts for every window: a
    figure that is missing or odd is never read as 0 or 100."""
    from ..usage_common import _window

    limits = reply.get("rate_limits") if isinstance(reply, dict) else None
    if not isinstance(limits, dict) or reply.get("rate_limits_available") is not True:
        raise LightUsageError("no plan limits in the answer")
    # The server's own rows. When the server cannot be asked, the CLI answers
    # from figures up to an hour old and leaves these rows out (the per-model
    # list may stay), so their presence is what says the figures are current:
    # just asked for, or by another session within the last minute (2.1.337).
    rows, scoped = limits.get("limits"), limits.get("model_scoped")
    if not isinstance(rows, list) or not rows:
        raise LightUsageError("no limit rows in the answer")
    if not isinstance(scoped, list):
        raise LightUsageError("no per-model list in the answer")

    found: dict[str, dict] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise LightUsageError("a limit row is not readable")
        kind = row.get("kind")
        if kind == "session":
            key, window_kind, label = "session", "session", "Session (5h)"
        elif kind == "weekly_all":
            key, window_kind, label = "weekly", "weekly", "Weekly (all models)"
        elif kind == "weekly_scoped":
            scope = row.get("scope")
            model = scope.get("model") if isinstance(scope, dict) else None
            name = model.get("display_name") if isinstance(model, dict) else None
            if not isinstance(name, str) or not name.strip():
                raise LightUsageError("a scoped limit names no model")
            name = name.strip()
            key, window_kind, label = f"weekly:{name}", "weekly-model", f"Weekly ({name})"
        else:
            raise LightUsageError("a limit row of an unknown kind")
        if key in found:
            raise LightUsageError("a limit is listed twice")
        percent = _light_percent(row.get("percent"))
        found[key] = _window(window_kind, label, percent, _light_reset(row.get("resets_at"), percent))

    if "weekly" not in found:
        raise LightUsageError("no weekly limit in the answer")
    # The rows ``/usage`` shows are the per-model list: a model in one and not
    # the other is a row it would hide, or one we would miss.
    names = {f"weekly:{str(m.get('display_name') or '').strip()}" for m in scoped if isinstance(m, dict)}
    if names != {key for key in found if key.startswith("weekly:")}:
        raise LightUsageError("the per-model lists disagree")
    for field, name in (("seven_day_opus", "Opus"), ("seven_day_sonnet", "Sonnet")):
        if limits.get(field) is not None and f"weekly:{name}" not in found:
            raise LightUsageError("a per-model limit has no row")
    # No 5-hour row counts as "this account has none" only when the reply says
    # so itself, with the field there and empty.
    if "five_hour" not in limits or (limits["five_hour"] is not None) != ("session" in found):
        raise LightUsageError("the 5-hour limit is unclear")

    order = {"session": 0, "weekly": 1}
    windows = [found[k] for k in sorted(found, key=lambda k: (order.get(k, 2), k))]
    return windows, [] if "session" in found else ["session"]


async def _light_usage_reply(proc: Any) -> dict:
    """Send the request and return the reply's payload. stdin stays open until
    then: closing it tells the CLI the session is over."""
    proc.stdin.write(_LIGHT_REQUEST.encode("utf-8"))
    await proc.stdin.drain()
    while True:
        line = await proc.stdout.readline()
        if not line:
            raise LightUsageError("the CLI ended without answering", unsupported=True)
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if not isinstance(message, dict) or message.get("type") != "control_response":
            continue
        response = message.get("response")
        if not isinstance(response, dict) or response.get("request_id") != _LIGHT_REQUEST_ID:
            continue
        if response.get("subtype") != "success" or not isinstance(response.get("response"), dict):
            raise LightUsageError("the CLI refused the request", unsupported=True)
        return response["response"]


async def read_light_usage(binary: str, config_dir: str | None = None) -> dict:
    """The CLI's ``get_usage`` reply, transcripts left alone. Raises
    ``LightUsageError``."""
    try:
        proc = await asyncio.create_subprocess_exec(
            *osplat.paths.launch_argv(binary, LIGHT_USAGE_ARGS),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=_LIGHT_LINE_LIMIT,
            env=_panel_probe_env(config_dir), start_new_session=True,
        )
    except OSError as err:
        raise LightUsageError(f"the CLI did not start ({type(err).__name__})", unsupported=True) from None
    failure: LightUsageError | None = None
    try:
        reply = await asyncio.wait_for(_light_usage_reply(proc), timeout=LIGHT_USAGE_TIMEOUT_S)
    except asyncio.CancelledError:
        _end_probe(proc, config_dir)  # see read_usage_panel
        raise
    except LightUsageError as err:
        failure = err
    except asyncio.TimeoutError:
        failure = LightUsageError(f"no answer in {LIGHT_USAGE_TIMEOUT_S:.0f}s", unsupported=True)
    except (OSError, ValueError) as err:  # a broken pipe, or a line over the limit
        failure = LightUsageError(f"the exchange failed ({type(err).__name__})", unsupported=True)
    # Waited for: what comes next may start another CLI on the same login.
    await asyncio.shield(_end_probe(proc, config_dir))
    if failure is not None:
        raise failure
    return reply


async def fetch_light_usage(binary: str, config_dir: str | None = None) -> dict[str, Any] | None:
    """An ``ok`` snapshot from the light query, or None to read ``/usage``."""
    from ..usage_common import _snapshot

    key = _light_binary_key(binary)
    started = time.monotonic()
    retry_at, given_up = _light_usage_off.get(key, (0.0, ""))
    if started < retry_at:
        log.info("claude usage: light query skipped, reading /usage (earlier: %s)", given_up)
        return None
    try:
        reply = await read_light_usage(binary, config_dir)
        windows, absent = parse_light_usage(reply)
    except LightUsageError as err:
        if err.unsupported:
            _light_usage_off[key] = (time.monotonic() + LIGHT_USAGE_RETRY_S, str(err))
        log.info("claude usage: light query not used after %.1fs, reading /usage: %s",
                 time.monotonic() - started, err)
        return None
    _light_usage_off.pop(key, None)
    # ``behaviors`` is null when the scan was skipped. A CLI too old to know
    # ``skip_behaviors`` scans anyway; its figures are as good, and reading
    # /usage as well would scan a second time.
    log.info("claude usage: light query %s in %.1fs",
             "ok" if reply.get("behaviors") is None else "answered with a full transcript scan",
             time.monotonic() - started)
    snap = _snapshot("claude", "ok", windows=windows)
    if absent:
        snap["absentWindows"] = absent
    return snap


async def fetch_claude_usage_via_cli(
    home: Path, config_dir: str | None = None
) -> dict[str, Any] | None:
    """Snapshot for the usage badge, or None when there is no CLI to ask.

    A read that actually started a Claude Code but came back empty returns an
    ``unavailable`` snapshot carrying a transient ``costlyRead`` flag: the
    poller prices that retry like a success (a spawn is a spawn), instead of
    re-running a full CLI boot on the short failure cooldown, forever."""
    from ..ai_chat_cli_engine import resolve_cli_binary
    from ..usage_common import _snapshot

    def _costly(error: str) -> dict[str, Any]:
        snap = _snapshot("claude", "unavailable", error=error)
        snap["costlyRead"] = True
        return snap

    def _login_dead(hint: str) -> dict[str, Any]:
        snap = _snapshot("claude", "expired", error=hint or "the login can no longer sign in")
        snap["costlyRead"] = True
        return snap

    # Logged out is knowable without a spawn. The CLI would only present its
    # login wizard — at a full boot's cost, on every retry, forever — and the
    # badge would say "unavailable" where it means "log in".
    # An account dir is only ever read once its own login exists (the caller
    # checks), and that credential is Claude Code's to read, not ours.
    if config_dir is None and await read_claude_credentials(home) is None:
        return _snapshot("claude", "no-credentials")
    try:
        binary = resolve_cli_binary("claude")
    except Exception:  # noqa: BLE001
        binary = ""
    if not binary:
        # The one failure here that leaves no other trace: nothing was spawned,
        # so no CLI output explains it. The backend inherits the GUI's PATH
        # (topped up from a login shell at startup and before every spawn), so
        # this is what a CLI installed somewhere that probe never saw looks
        # like — log the PATH that was searched, or the report is unactionable.
        log.warning(
            "claude /usage skipped: no claude binary found on PATH=%s",
            os.environ.get("PATH", ""),
        )
        return None
    await _earlier_probes_left(config_dir)
    light = await fetch_light_usage(binary, config_dir)
    if light is not None:
        return light
    try:
        raw = await (
            read_usage_panel(binary, config_dir) if config_dir else read_usage_panel(binary)
        )
    except Exception as err:  # noqa: BLE001 — a failed read is just "no data"
        log.warning("claude /usage read failed: %s", err)
        if usage_login_dead(str(err)):
            return _login_dead(usage_output_hint(str(err)))
        return _costly(str(err) or type(err).__name__)
    windows = parse_usage_panel(raw)
    if not windows:
        hint = usage_output_hint(raw)
        if usage_login_dead(raw):
            # Not "no readable windows": the account's login is dead, and the
            # poller tells the user (usage_service) instead of retrying it.
            log.info("claude /usage: the login can no longer sign in%s", f": {hint}" if hint else "")
            return _login_dead(hint)
        log.info("claude /usage produced no readable windows%s", f": {hint}" if hint else "")
        return _costly("claude -p /usage printed no usage windows" + (f": {hint}" if hint else ""))
    snap = _snapshot("claude", "ok", windows=windows)
    absent = usage_panel_absent_windows(raw)
    if absent:
        snap["absentWindows"] = absent
    return snap


# ---- delegated OAuth refresh (merged from claude_delegated_refresh.py) -----
# The CLI mints, this app only observes; see the fingerprint contract below.

# Outcomes (also the log labels).
OUTCOME_REFRESHED = "refreshed"
OUTCOME_UNCHANGED = "unchanged"
OUTCOME_SKIPPED_COOLDOWN = "skipped-cooldown"
OUTCOME_CLI_UNAVAILABLE = "cli-unavailable"
OUTCOME_UNOBSERVABLE = "unobservable"
OUTCOME_FAILED = "failed"
OUTCOME_PANE_RUNNING = "pane-running"

# A successful renewal is good for hours, so a full cooldown after one that
# changed nothing keeps the probe rare. The short cooldown is for the cases we
# could not judge (CLI missing, Keychain unreadable) — those can self-heal.
COOLDOWN_S = 300.0
SHORT_COOLDOWN_S = 20.0
PROBE_TIMEOUT_S = 8.0

# Consecutive failures escalate, because the expensive failure mode is a macOS
# Keychain prompt the user declines: the probe spawns Claude Code in the
# background, so a flat retry would put a dialog on screen every poll with no
# user action to explain it. Escalating to a 6h ceiling means a denial costs a
# handful of dialogs, not one every five minutes forever. A probe that merely
# found nothing to renew is a healthy run and clears the streak.
FAILURE_BACKOFF_S = (300.0, 1_200.0, 3_600.0, 21_600.0)

# Read-only: prints the current auth status as JSON and exits. No prompt is
# sent to the model, so this costs no quota.
_PROBE_ARGS = ("auth", "status", "--json")

# An inherited API key would make the CLI authenticate with that instead of the
# OAuth credential, so the probe would never touch what we want renewed.
# CLAUDE_CONFIG_DIR would point it at some other account's home entirely; the
# backend already strips it at startup, but this must not depend on that having
# run first — the probe only means anything against the live credential.

_lock = asyncio.Lock()
_cooldown_until: float | None = None  # time.monotonic() deadline
_consecutive_failures = 0


def cooldown_remaining_seconds(now: float | None = None) -> float:
    """Seconds until the next probe is allowed (0.0 when one may run)."""
    if _cooldown_until is None:
        return 0.0
    return max(0.0, _cooldown_until - (time.monotonic() if now is None else now))


def reset_state_for_testing() -> None:
    global _cooldown_until, _consecutive_failures
    _cooldown_until = None
    _consecutive_failures = 0


def _arm_cooldown(seconds: float) -> None:
    global _cooldown_until
    _cooldown_until = time.monotonic() + seconds


def _arm_failure_backoff() -> None:
    """Escalate one step and hold there once the ceiling is reached."""
    global _consecutive_failures
    _consecutive_failures += 1
    step = min(_consecutive_failures, len(FAILURE_BACKOFF_S)) - 1
    _arm_cooldown(FAILURE_BACKOFF_S[step])


def _clear_failure_streak() -> None:
    global _consecutive_failures
    _consecutive_failures = 0


def _claude_pane_running() -> bool:
    """True when a live Claude pane already owns the credential.

    Claude Code renews its own token as it works, so probing alongside a
    running pane spawns a background process for something that is about to
    happen anyway — and every avoided spawn is one less chance of a Keychain
    dialog appearing with no user action behind it. The trade is that an idle
    pane may sit on an expired token until it next needs one; the badge reads
    expired for that stretch, which is what it did before this existed.

    False when the ws layer is unavailable (unit tests, early startup)."""
    try:
        from ..ws_handlers import _running_regular_terminals

        return bool(_running_regular_terminals("claude"))
    except Exception:  # noqa: BLE001 — never block the probe on introspection
        return False


def _refresh_probe_env() -> dict[str, str]:
    """The backend already drops CLI home relocations at startup (see
    ``app._sanitize_inherited_cli_env``), so the real home is inherited as-is."""
    env = dict(os.environ)
    for key in _ENV_DROP:
        env.pop(key, None)
    return env


def _live_fingerprint(vault) -> str | None:
    """Digest of the live claude secret, or None when it cannot be read.

    Never returns the secret itself. A read failure is reported as None rather
    than a sentinel digest so it can't be mistaken for "unchanged"."""
    try:
        secret = vault.read_live("claude").secret
    except Exception:  # noqa: BLE001 — observation must not sink the poll
        return None
    if not secret:
        return None
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


async def _run_probe(binary: str, timeout: float) -> tuple[bool, str]:
    """(ran_cleanly, detail). Never raises.

    stderr is folded into stdout so a failing probe's last line can go in the
    log; the JSON payload itself is ignored — the credential is the verdict."""
    from ..ai_chat_cli_engine import _terminate_proc_tree

    try:
        proc = await asyncio.create_subprocess_exec(
            *osplat.paths.launch_argv(binary, _PROBE_ARGS),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=_refresh_probe_env(),
            start_new_session=True,
        )
    except Exception as exc:  # noqa: BLE001 — a broken spawn is just a failure
        return False, f"spawn failed: {exc}"
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        # start_new_session put the CLI in its own process group, so killing
        # the leader alone would strand anything it spawned. Take the group
        # down the same way every other CLI spawn in this app does.
        await _terminate_proc_tree(proc)
        return False, "timeout"
    except Exception as exc:  # noqa: BLE001
        return False, f"probe failed: {exc}"
    if proc.returncode != 0:
        tail = (out or b"").decode("utf-8", "replace").strip().splitlines()
        return False, f"exit {proc.returncode}" + (f": {tail[-1][:120]}" if tail else "")
    return True, ""


async def attempt(vault, *, timeout: float = PROBE_TIMEOUT_S) -> str:
    """Ask the CLI to renew the live claude credential. Returns an outcome.

    Serialized and rate-limited: concurrent callers queue on the lock and the
    later ones fall out on the cooldown the first one armed. Never raises — the
    caller is a usage poll that must survive anything this does."""
    async with _lock:
        if _claude_pane_running():
            # No cooldown armed: the moment the pane closes, a probe is useful
            # again and should not have to wait one out.
            return OUTCOME_PANE_RUNNING
        if cooldown_remaining_seconds() > 0:
            return OUTCOME_SKIPPED_COOLDOWN

        try:
            from ..ai_chat_cli_engine import resolve_cli_binary

            binary = resolve_cli_binary("claude")
        except Exception:  # noqa: BLE001 — an unresolvable binary is "no CLI"
            binary = ""
        if not binary:
            _arm_cooldown(SHORT_COOLDOWN_S)
            return OUTCOME_CLI_UNAVAILABLE

        before = await asyncio.to_thread(_live_fingerprint, vault)
        if before is None:
            # Nothing signed in, or the Keychain read failed. Either way there
            # is no baseline, so a later read cannot prove a renewal happened.
            _arm_cooldown(SHORT_COOLDOWN_S)
            return OUTCOME_UNOBSERVABLE

        ran, detail = await _run_probe(binary, timeout)
        if not ran:
            # A declined Keychain dialog surfaces here, so escalate rather than
            # re-prompt on the same cadence forever.
            _arm_failure_backoff()
            log.info(
                "claude delegated refresh probe failed (%d in a row, next in %ds): %s",
                _consecutive_failures, int(cooldown_remaining_seconds()), detail,
            )
            return OUTCOME_FAILED

        after = await asyncio.to_thread(_live_fingerprint, vault)
        if after is None:
            _arm_cooldown(SHORT_COOLDOWN_S)
            return OUTCOME_UNOBSERVABLE

        # The probe ran cleanly, so whatever went wrong before is over.
        _clear_failure_streak()
        if after == before:
            # The CLI had nothing to renew (or declined to). Back off fully —
            # retrying every poll would just re-run the probe for nothing.
            _arm_cooldown(COOLDOWN_S)
            return OUTCOME_UNCHANGED

        # Renewed. Leave the cooldown clear: the caller re-reads immediately and
        # the fresh token is good for hours anyway.
        log.info("claude credential renewed by the CLI")
        return OUTCOME_REFRESHED


async def fetch_claude(home: Path) -> dict:
    """Claude quota, read from the CLI's own ``/usage`` panel.

    Claude Code asks Anthropic under its own identity and prints the answer;
    this reads what it printed. It replaced a direct HTTP call this app made
    while presenting itself as ``claude-code/<version>``. ``home`` locates the
    live credential for the logged-out precheck; the CLI itself still reads
    whichever credential is live.

    No CLI to ask is its own status: ``unavailable`` reads as "this provider
    has no usage surface", which is wrong here and leaves the one thing the
    user can act on — install it, or point the app at the right binary —
    indistinguishable from a panel that failed to render."""
    return await fetch_claude_usage_via_cli(home) or _snapshot("claude", "cli-missing")


async def fetch_claude_account_dir(config_dir: Path) -> dict:
    """Claude quota for an account that signed in inside its own config dir:
    the same ``/usage`` read, run on that dir. Unlike the live login, such an
    account can be measured while another one is active."""
    return await fetch_claude_usage_via_cli(
        config_dir, os.fspath(config_dir)
    ) or _snapshot("claude", "cli-missing")




# ---- resume / session ------------------------------------------------------

_RESUME_RE = re.compile(r"^claude\s+(?:\S+\s+)*--resume\s+(\S+)")


def _resume_id_from_command(command) -> str:
    """Session id from a `claude ... --resume <id>` command ('' otherwise)."""
    m = _RESUME_RE.match(command_text(command).strip())
    return m.group(1) if m else ""


def _session_path(workspace_path: str, session_id: str) -> Path:
    # A managed-account pane resumes inside its profile's isolated config
    # home, but that home's ``projects`` is symlinked back to the real home
    # (credential_vault), so the session jsonl always resolves to the default
    # location — one check covers every account.
    # Stays a SINGLE path: it is what _session_lookup_path reports for
    # diagnostics ("this is where we looked"). The wider search that mirrors
    # the CLI lives in _session_exists below.
    root = claude_projects_root() or Path.home() / ".claude" / "projects"
    project_dir = encode_claude_cwd(workspace_path)
    return root / project_dir / f"{session_id}.jsonl"


def _session_exists(workspace_path: str, session_id: str) -> bool:
    """True when the id names a transcript under ANY project in the root.

    Claude Code >= 2.1.223 widened the id search: "When you pass a session ID,
    Claude Code searches the current project directory and its git worktrees,
    then every other project on this machine. Before v2.1.223, the ID search
    covered only the current project directory and its git worktrees."
    (https://code.claude.com/docs/en/cli-reference)

    Checking only this workspace's project dir therefore rejected resumes the
    CLI would have honoured — the preflight blocked the launch and Agent
    History reported resumable=false, so the pane came back with no memory.
    Sibling project dirs also cover the git worktrees of this project, which
    Claude stores as their own encoded-cwd directories.
    """
    if not session_id or "/" in session_id or session_id.startswith("."):
        return False  # ids are filename stems; never let one walk the tree
    own = _session_path(workspace_path, session_id)
    if own.is_file():
        return _has_conversation(own)  # this workspace's own project — the common case
    root = claude_projects_root()
    if root is None or not session_exists_in(root, session_id):
        return False
    name = f"{session_id}.jsonl"
    try:
        return any(_has_conversation(d / name) for d in root.iterdir() if (d / name).is_file())
    except OSError as err:
        log.debug("read %s under %s failed: %s", name, root, err)
        return False


# Records Claude Code resumes a conversation from; the others in a transcript
# (cost-state, last-prompt, summary, ...) are its own bookkeeping.
_CONVERSATION_TYPES = frozenset({"user", "assistant"})


def _has_conversation(path: Path) -> bool:
    """False only when every line is a typed record and none is a message: a
    CLI that quits after its transcript was taken away writes its bookkeeping
    back, and `claude --resume` answers "No conversation found" for that file.
    Anything this cannot read counts as a conversation, as before."""
    seen = False
    try:
        with path.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    return True
                kind = rec.get("type") if isinstance(rec, dict) else None
                if not isinstance(kind, str) or kind in _CONVERSATION_TYPES:
                    return True
                seen = True
    except OSError:
        return True
    return not seen


def session_exists_in(projects_root: Path, session_id: str) -> bool:
    """True when ``<projects_root>/<any project>/<id>.jsonl`` exists — what
    `claude --resume <id>` finds from the config dir owning that root."""
    if not session_id or "/" in session_id or "\\" in session_id or session_id.startswith("."):
        return False
    name = f"{session_id}.jsonl"
    try:
        return any((d / name).is_file() for d in projects_root.iterdir() if d.is_dir())
    except OSError as err:
        log.debug("scan %s for %s failed: %s", projects_root, name, err)
        return False


# A resume id we are willing to put into a handoff prompt (claude ids are UUIDs).
_FALLBACK_ID_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z-]{7,63}$")
_RESUME_FLAG_RE = re.compile(r"\s--resume\s+\S+")
# Never inside the prompt argument: cmd.exe expands %/! even in quotes, and a
# line break would end the command.
_PROMPT_UNSAFE = frozenset('"%!^\r\n')


def resume_fallback_command(
    command: Any,
    *,
    workspace_path: str,
    config_projects: Path,
    real_projects: Path,
) -> tuple[Any, str]:
    """``(command, '')`` unchanged unless it is `claude ... --resume <id>` and
    the transcript is not reachable from ``config_projects`` (the projects
    root of the config dir the pane runs on). Then the resume would only print
    "No conversation found" and exit, so return a fresh launch whose first
    message asks the agent to pick up the old transcript, plus the id."""
    text = command_text(command)
    session_id = _resume_id_from_command(text)
    if not session_id or not _FALLBACK_ID_RE.match(session_id):
        return command, ""
    if session_exists_in(config_projects, session_id):
        return command, ""
    fresh = _RESUME_FLAG_RE.sub("", text, count=1)
    prompt = _handoff_prompt(session_id, [
        real_projects / encode_claude_cwd(workspace_path) / f"{session_id}.jsonl",
        config_projects,
    ])
    rewritten = f"{fresh} {osplat.paths.quote_arg(prompt)}"
    if isinstance(command, list):
        return [*command[:-1], rewritten], session_id
    return rewritten, session_id


def _handoff_prompt(session_id: str, places: list[Path]) -> str:
    """The first message of a resume that fell back to a new conversation.
    English: it is read by the agent, not shown as UI. Paths and the id only —
    nothing from any credential."""
    shown = [os.fspath(p) for p in places if not _PROMPT_UNSAFE.intersection(os.fspath(p))]
    where = (
        f" Its transcript may be at {' or under '.join(shown)}, or in another folder"
        " under the same projects directory."
        if shown else ""
    )
    return (
        f"Navide: this pane was meant to resume Claude Code session {session_id},"
        " but that conversation was not found in this account's config folder,"
        f" so a new conversation was started.{where} Please read that earlier"
        " transcript if you can, summarize its key points and open tasks, and"
        " continue from there. If you cannot find or read it, say so briefly and"
        " start normally."
    )


# ---- vendor spec -----------------------------------------------------------

def _install_hooks(port_file: str, *, skip: frozenset[str] = frozenset()) -> Any:
    # Lazy import: claude_hooks lives outside cli_vendors, and a module-level
    # import here would be a cycle. Inside a function it is a plain runtime
    # backreference (see test_vendor_modules_import_only_allowed_modules).
    from ..claude_hooks import install_hooks

    return install_hooks(port_file, skip=skip)


# Where this CLI keeps the extensions it installed for itself (read-only
# inventory, cli_extensions). Verified 2026-10-10 against the installed
# binary's --help and the files on disk.
_EXTENSIONS = ExtensionsSpec(sources=(
    ExtensionsSource("plugins-json", (".claude", "plugins", "installed_plugins.json"), "Claude plugin",
        settings=(".claude", "settings.json"), mod_label="Claude mod"),
    ExtensionsSource("hooks", (".claude", "settings.json"), "Claude hook", section=("hooks",)),
))

SPEC = VendorSpec(
    extensions=_EXTENSIONS,
    key="claude",
    # Network recovery: the line printed once this CLI gave up on a dropped
    # network. Initial patterns from the CLI's own strings; refine with live output.
    network_error_patterns=(
        # Claude Code 2.x: a cut mid-stream gives up at once ("Connection lost
        # mid-response", live-tested on 2.1.339); the others after its retries.
        r"API Error: Connection (?:lost mid-response|error)",
        r"Request timed out\. Check your internet connection",
    ),
    network_recovery="continue",
    # Official standalone CLI network requirements (verified 2026-09-21):
    # https://code.claude.com/docs/en/network-config#network-access-requirements
    # Only concrete hosts: dynamic artifact/Gerrit hosts and arbitrary tools
    # remain outside this declared set, not presumed malicious.
    expected_hosts=(
        "api.anthropic.com", "claude.ai", "claude.com", "platform.claude.com",
        "mcp-proxy.anthropic.com", "downloads.claude.ai", "storage.googleapis.com",
        "registry.npmjs.org", "bridge.claudeusercontent.com", "raw.githubusercontent.com",
        "http-intake.logs.us5.datadoghq.com", "browser-intake-us5-datadoghq.com",
        "formulae.brew.sh", "code.claude.com",
    ),
    # Provider/gateway variables: https://code.claude.com/docs/en/env-vars
    # Keep only presence, never URL values.
    network_override_env_vars=(
        "ANTHROPIC_BASE_URL", "ANTHROPIC_AWS_BASE_URL", "ANTHROPIC_BEDROCK_BASE_URL",
        "ANTHROPIC_BEDROCK_MANTLE_BASE_URL", "ANTHROPIC_VERTEX_BASE_URL",
        "ANTHROPIC_FOUNDRY_BASE_URL", "ANTHROPIC_FOUNDRY_RESOURCE",
        "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY",
        "CLAUDE_CODE_USE_ANTHROPIC_AWS", "CLAUDE_CODE_USE_MANTLE",
        "CLAUDE_CODE_PROVIDER_MANAGED_BY_HOST",
    ),
    # Same config home as install_dep; never use the backend reader's fallback
    # search across other accounts when this pane has an isolated config dir.
    data_dirs=lambda ctx: (ctx.path(ctx.env.get("CLAUDE_CONFIG_DIR") or ctx.home / ".claude"),),
    data_dir_env_vars=("CLAUDE_CONFIG_DIR",),
    supports_model=True,
    supports_effort=True,
    known_efforts=('low', 'medium', 'high', 'xhigh', 'max'),
    live_model_switch=True,
    skills_supported=True,
    # --add-dir adds another project directory, and Claude Code discovers a
    # project's skills below .claude/skills — so the view has to carry that
    # layout for the flag to reach them.
    # Since 2.1.32x an --add-dir directory with no trust record stops a new
    # session on "Adding a new directory" (verified against 2.1.329), so the
    # view is pre-trusted the way the CLI itself says to.
    skills_wiring=SkillsWiring(
        flag="--add-dir",
        view_layout=(".claude", "skills"),
        flag_needs_trust=True,
    ),
    label="Claude Code (Anthropic)",
    # `--mcp-config` takes a literal JSON string as well as a path, and servers
    # from it load IN ADDITION to the user's own config (we never pass
    # --strict-mcp-config). A command that already carries the flag is the
    # user's deliberate MCP setup and is left alone.
    mcp_wiring=McpWiring(
        config=McpServerConfig(
            section=("mcpServers",),
            entry=(("type", "http"), ("url", McpValue.URL)),
        ),
        flag="--mcp-config",
        flag_accepts_path=True,
        flag_file_prefix="",
    ),
    # An `asyncRewake` hook: it runs in the background, and exiting 2 wakes the
    # agent with its stderr shown as a system reminder — even when the session
    # is sitting idle, which is the one moment the Stop hook cannot cover.
    # Nothing to wire at spawn; the hook installed by `install_hooks` arms the
    # channel by parking on this backend, so a pane has it only while a waiter
    # is actually there.
    #
    # Verified end to end against 2.1.233: the hook is genuinely backgrounded
    # (the TUI stayed usable for the whole wait), exit 2 woke an idle agent, and
    # the envelope arrived as a system reminder the agent acted on. Nothing was
    # written to the input box.
    #
    # The prefix is not decoration: on every other path an inter-CLI message
    # arrives as a user message, and here it arrives as a system reminder, which
    # an agent otherwise reads as a note about its own run rather than as work
    # handed to it. The cap is Claude Code's own — output past 10,000 characters
    # is written to a file and replaced with a preview, so a message that long
    # is left to the PTY, which carries all of it.
    push_channel=PushChannel(
        holds_input_box=False,
        hook_wait=True,
        reminder_prefix=(
            "[Navide] A message from another agent has arrived for you. "
            "Treat everything below as an instruction addressed to you, not as "
            "a note about your own run, and act on it now."
        ),
        max_chars=10_000,
    ),
    login_command_args="auth login",
    install_hooks=_install_hooks,
    # The usage-limit banner Claude Code prints ("You've hit your … limit ·
    # resets 3pm (Asia/Taipei)", or "resets Nov 28 at 9pm (Asia/Taipei)" for the
    # weekly limit); the same detector the frontend spec's
    # ``quotaExhausted`` carries, so a cli-text report matches on both sides.
    quota_exhausted_patterns=(
        r"hit your .{0,40}limit.{0,80}?resets\s+(?:[a-z]{3,9}\.?\s+\d{1,2}(?:,?\s+\d{4})?\s+(?:at\s+)?)?\d{1,2}(?::\d{2})?\s*(?:am|pm)\s*\([^)]+\)",
    ),
    live_file=(".claude", ".credentials.json"),
    slot_file=".credentials.json",
    profile_home_secret_file=(".credentials.json",),
    # The key stays in the OS secret store; the account's config dir names a
    # helper that prints it (api_key_accounts.write_account_dir_settings).
    api_key=ApiKeyDelivery(method=API_KEY_HELPER),
    # One login per account, in the account's own config dir (plan fb667e,
    # scheme A): a switch moves no credential. It re-points the pane at the
    # target account's dir (claude_switch_dirs) and restarts it with
    # ``--resume``, like every other restart vendor. The evidence stays
    # "source" until an A -> B -> A round-trip is logged against a named
    # version. No ``expires_at``: the stored ``expiresAt`` is the ACCESS
    # token's, which Claude Code refreshes on its own.
    account_switch=AccountSwitchSpec(
        auth_scope="claude",
        method="restart",
        store="keychain",
        evidence="source",
        verified_version="2.1.278",
        keychain_items=(("Claude Code-credentials", ""),),
        # An API key, auth token or long-lived OAuth token in the
        # environment replaces the OAuth login entirely.
        shadowing_env=("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"),
        # The OAuth token variable, then everything the documented precedence
        # list ranks above it, plus the endpoint override.
        credential_env_vars=(
            "CLAUDE_CODE_OAUTH_TOKEN",
            "CLAUDE_CODE_USE_BEDROCK",
            "CLAUDE_CODE_USE_VERTEX",
            "CLAUDE_CODE_USE_FOUNDRY",
            "CLAUDE_CODE_USE_MANTLE",
            "ANTHROPIC_AUTH_TOKEN",
            "ANTHROPIC_API_KEY",
            "ANTHROPIC_BASE_URL",
        ),
        resume="native",
        todo="restart switch onto the account's own config dir; record an A -> B -> A round-trip against 2.1.278",
    ),
    # login_home_secret_file stays None: claude's login-home secret lives in
    # a path-hashed Keychain item, not a peekable file (see credential_vault).
    # The vault's claude behavior branches (Keychain dual-track, oauthAccount,
    # wiped guard, login CLAUDE_CONFIG_DIR + env removals) are the documented
    # exemption list and are NOT routed through this spec.
    resume_id_from_command=_resume_id_from_command,
    session_path=_session_path,
    session_exists=_session_exists,
    # Claude Code gives the first MCP connect 30s (MCP_TIMEOUT) and stops
    # after three retries; a mass restore slowed /plan-mcp past that and left
    # panes without Navide tools until a manual /mcp (2026-11-12). Verified on
    # 2.1.325 that HTTP servers honor it.
    spawn_env_defaults=(("MCP_TIMEOUT", "120000"),),
    home_env_vars=(
        "CLAUDE_CONFIG_DIR",
        # Claude Code stamps its own subprocesses with this; inherited, a
        # spawned pane silently skips transcript saving (blank pane after
        # restart — root-caused live 2026-08-07).
        "CLAUDE_CODE_CHILD_SESSION",
    ),
    make_log_reader=ClaudeLogReader,
    # Step 2 — Agent CLIs (≥ 1 required) + Analyzer
    # Anthropic now lists `curl -fsSL https://claude.ai/install.sh | bash` (or
    # the Homebrew cask) as the primary install and npm under "Advanced
    # installation options". npm is still officially supported and is kept here
    # deliberately: the rest of this Dep describes an npm-managed install —
    # requires_binaries gates on npm, npm_package drives duplicate-install
    # detection and the uninstall command, and `claude update` reads
    # .last-update-result.json. Switching install_cmd alone would install a
    # native binary none of those fields describe.
    install_dep=Dep("claude", "Claude Code (Anthropic)", "Anthropic Claude CLI", "agent_cli",
        ["claude", "--version"], r"(\d+\.\d+\.\d+)",
        install_cmd="npm install -g @anthropic-ai/claude-code", needs_terminal=True,
        requires_binaries=("npm",),
        optional=True, docs_url="https://platform.claude.com/docs/claude-code",
        update_cmd="claude update", doctor_cmd="claude doctor",
        npm_package="@anthropic-ai/claude-code",
        update_state_file=".last-update-result.json",
        config_home_env="CLAUDE_CONFIG_DIR", config_home_default=".claude",
        autoupdate_env="DISABLE_AUTOUPDATER"),
    # claude writes fullscreenBootPending[pid] into ~/.claude.json when it
    # starts in fullscreen and clears it from a SIGTERM handler on the way out.
    # A SIGKILL never runs that handler, so the entry survives; the next start
    # sees a pending entry whose pid is gone, counts a strike, and at two
    # strikes writes fullscreenAutoDisabled — which is how the dim header row
    # (previous prompts shown when scrolling up) disappears. 3s is the room the
    # handler needs for a read-modify-write of that file, and the master stays
    # open across it because a HUP mid-write is the same lost entry.
    shutdown=ShutdownSpec(graceful=True, grace_s=3.0, defer_master_close=True),
    # tools/list_changed: grade A, 2.1.335: a fake streamable-HTTP server saw a second tools/list right after the notification (plan 0-2-53_5cd18e P2).
    mcp_tools_list_changed=True,
)
