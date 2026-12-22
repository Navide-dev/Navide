"""OpenCode CLI conversation reader.

Storage: ONE shared SQLite database (WAL journal) holding all projects and
sessions — <XDG_DATA_HOME|~/.local/share>/opencode/opencode.db:

  session   id (`ses_…`), project_id, parent_id (non-NULL = subagent child
            session), directory (the session's cwd), token totals
  message   id (`msg_…`), session_id, data = message JSON. Assistant data
            carries tokens {input, output, reasoning, cache{read,write}},
            modelID and time {created, completed}; rows are UPDATEd in place
            while a turn streams, so tokens are only credited once
            time.completed lands.
  part      message content blocks; user input text is stored verbatim in
            data ({"type":"text","text":…}) — the `at-pane:` marker lives here.

Responsibilities:
  • parse_session_file()/parse_incremental(): completed assistant messages →
    TokenUsage (cache folded into input, reasoning into output). cwd is the
    session's `directory` so Attribution's workspace gate matches the pane cwd.
  • find_sessions_by_marker(): resolve `at-pane:<paneId>` kickoff markers to
    (session_id, directory) by scanning user-message text parts of top-level
    sessions (subagent child sessions are excluded) — used by Attribution to
    emit session.detected (resume id = session.id, `opencode --session <id>`).

OpenCode 2 keeps the same db file but its own tables (anomalyco/opencode,
packages/core/src/session/sql.ts): `session_v2` (1.x's `session`, renamed)
and `session_message` (id, session_id, type, seq, data = the message JSON
minus id/type). A user message's prompt is data.text; an assistant step has
data.tokens (1.x's shape), data.model.id and data.time.completed; an `idle`
message ends the turn. An upgraded db still holds the 1.x tables, frozen, so
the schema is told by which tables exist and `session_v2` wins.

Concurrency: the opencode process owns the WAL writer, so every connection
here is read-only (`file:…?mode=ro` URI), short-lived, and busy/locked-
tolerant — a busy, locked or vanished db is "no new data this cycle". Any
other sqlite error, and a db with neither schema, is a reader that cannot
work: it is logged and kept in `read_problem()` (cli_get_status shows it)
until a read succeeds again. A missing db just means the CLI isn't
installed → silently skip.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path

import re

from .base import ExtensionsSource, ExtensionsSpec  # noqa: F401
from .base import API_KEY_ENV, ApiKeyDelivery
from .base import (
    PlatformInstall,
    AccountSwitchSpec,
    Dep,
    McpServerConfig,
    McpValue,
    McpWiring,
    PushChannel,
    SkillsWiring,
    VendorSpec,
    command_text,
    provider_entry_identity,
    provider_map_extract,
    provider_map_merge,
)
from . import _protocols
from ..usage_common import HTTP_TIMEOUT, _epoch_to_iso, _num, _snapshot, _window, parse_retry_after
from ..log_readers.base import (
    ActivityEvent,
    IncrementalParseResult,
    LogReader,
    TokenUsage,
    checkpoint_identity,
    image_entry,
    text_entry,
    tool_call_entry,
    tool_result_entry,
    user_prompt_text,
)
from .. import rich_images

log = logging.getLogger("agent_team_backend.log_readers.opencode")

_DB_NAME = "opencode.db"

# Row-fetch busy wait: long enough to ride out an opencode write transaction,
# short enough not to stall the watcher's drain thread.
_BUSY_TIMEOUT_MS = 250

# In-flight (not yet completed) assistant rows re-checked on later cycles.
# Bounded so the compact checkpoint stays compact; rows abandoned mid-stream
# (CLI crash) eventually fall off the front.
_PENDING_CAP = 64

# message.id is a text key, so incremental parsing watermarks on the table's
# implicit rowid (monotonic per INSERT; UPDATEs keep it stable).
_USAGE_SQL = """
SELECT m.rowid, m.id, m.session_id, m.data, COALESCE(s.directory, '')
FROM message m
JOIN session s ON s.id = m.session_id
{where}
ORDER BY m.rowid
"""

# The watermark row's immutable columns (`data` is rewritten while an
# assistant message streams), so a replacement db can be recognised even
# when it lands on the same dev:ino (Linux reuses a freed inode number for
# the very next file created).
_ANCHOR_SQL = "SELECT id, session_id FROM message WHERE rowid = ?"


def _anchor(values: tuple) -> str:
    """Fingerprint of one message row, columns in `_ANCHOR_SQL` order."""
    return "|".join(str(v) for v in values)

# Markers are typed by the user, so they live in text parts of user messages.
# parent_id IS NULL keeps subagent child sessions out — a marker forwarded
# into a subagent prompt must not bind the child id (it can't be resumed as
# the pane's session).
_MARKER_SQL = """
SELECT p.session_id, p.data, m.data, COALESCE(s.directory, '')
FROM part p
JOIN message m ON m.id = p.message_id
JOIN session s ON s.id = p.session_id
WHERE p.data LIKE '%at-pane:%' AND s.parent_id IS NULL
ORDER BY p.time_created
"""


# Activity watermark: `part.rowid`. Unlike `message` — whose rows are updated
# in place while a reply streams, which is why the token path needs its
# `pending` list — `part` is append-only content blocks, so a rowid watermark
# can never skip one.
_ACTIVITY_PREFIX = "opencode_part::"
_MAX_PARTS_PER_PASS = 256

# parent_id comes along so a subagent's turn end can be told apart from the
# pane's own: child sessions share their parent's `directory`, so both resolve
# to the same pane and a child's "stop" would open the messaging gate while the
# parent is still working.
_ACTIVITY_SQL = """
SELECT p.rowid, p.session_id, p.message_id, p.data, m.data,
       COALESCE(s.directory, ''), s.parent_id, p.time_created
FROM part p
JOIN message m ON m.id = p.message_id
JOIN session s ON s.id = p.session_id
WHERE p.rowid > ?
ORDER BY p.rowid
LIMIT ?
"""

# Text blocks of one message, for the reply a completed turn carries.
_TURN_TEXT_SQL = "SELECT data FROM part WHERE message_id = ? ORDER BY rowid"

# ── OpenCode 2 ──────────────────────────────────────────────────────────────
# The tables that tell the two schemas apart. An upgraded db carries both
# sets; the 1.x ones are left behind and never change again. 1.x is told by
# `session` alone, as main has always read it: a 1.x table that is missing
# fails its own query and is reported there.
_V1_TABLES = frozenset({"session"})
_V2_TABLES = frozenset({"session_v2", "session_message"})
_TABLES_SQL = "SELECT name FROM sqlite_master WHERE type = 'table'"

# The 1.x row shapes, read off session_message: `role` is the row's `type`
# and `modelID` is data.model.id, so _event_from_row serves both schemas.
# Assistant rows are UPDATEd in place while a step streams, as in 1.x, so
# the rowid watermark and its `pending` list carry over unchanged.
_V2_USAGE_SQL = """
SELECT m.rowid, m.id, m.session_id,
       json_set(m.data, '$.role', m.type, '$.modelID', json_extract(m.data, '$.model.id')),
       COALESCE(s.directory, '')
FROM session_message m
JOIN session_v2 s ON s.id = m.session_id
{where}
ORDER BY m.rowid
"""
_V2_ANCHOR_SQL = "SELECT id, session_id FROM session_message WHERE rowid = ?"

# The prompt as typed is data.text of a `user` message.
_V2_MARKER_SQL = """
SELECT m.session_id, json_extract(m.data, '$.text'), json_object('role', m.type),
       COALESCE(s.directory, '')
FROM session_message m
JOIN session_v2 s ON s.id = m.session_id
WHERE m.type = 'user' AND m.data LIKE '%at-pane:%' AND s.parent_id IS NULL
ORDER BY m.time_created
"""

# One event per new message row (2.x has no append-only part table). Its
# own watermark key: a 1.x `part` rowid means nothing in `session_message`.
_V2_ACTIVITY_PREFIX = "opencode_message::"
_V2_ACTIVITY_SQL = """
SELECT m.rowid, m.session_id, m.type, m.seq, m.data,
       COALESCE(s.directory, ''), s.parent_id, m.time_created
FROM session_message m
JOIN session_v2 s ON s.id = m.session_id
WHERE m.rowid > ?
ORDER BY m.rowid
LIMIT ?
"""

# The parts of one message before a part, for the Formatted-view steps a
# `step-finish` closes: parts are UPDATEd in place while they stream (a tool
# part goes pending → running → completed), so a part's own activity event
# saw it unfinished, and only the step's end sees it whole.
_STEP_PARTS_SQL = "SELECT data FROM part WHERE message_id = ? AND rowid < ? ORDER BY rowid"
# One message's parts up to a part, to number a prompt's images.
_PROMPT_PARTS_SQL = "SELECT data FROM part WHERE message_id = ? AND rowid <= ? ORDER BY rowid"

# The row before an OpenCode 2 message in its session: when it is an
# assistant step, the step that row's arrival closed.
_V2_PREV_STEP_SQL = """
SELECT type, data FROM session_message
WHERE session_id = ? AND seq < ? AND type IN ('assistant', 'user', 'idle')
ORDER BY seq DESC
LIMIT 1
"""

# The last assistant step before a turn's `idle` marker carries its reply.
_V2_TURN_TEXT_SQL = """
SELECT data FROM session_message
WHERE session_id = ? AND type = 'assistant' AND seq < ?
ORDER BY seq DESC
LIMIT 1
"""

# Errors that pass with the next cycle: opencode holding a write lock. "unable
# to open" is transient only while the file is gone (deleted between the
# watcher's event and this read); on a file that is there it is a db this
# process may not read, and that is reported.
_TRANSIENT_SQLITE_ERRORS = ("locked", "busy")

# Newest write on each side of a db that holds both schemas. OpenCode 2's
# v1 migration copies time_updated across, so the two are equal once it has
# run, and only a 1.x binary still writing makes the 1.x side newer.
_NEWEST_WRITES_SQL = (
    "SELECT (SELECT COALESCE(MAX(time_updated), 0) FROM message),"
    " (SELECT COALESCE(MAX(time_updated), 0) FROM session_message)"
)

# vendor → {what failed → why}. One entry per failing read (a query, or the
# schema check), cleared only when that same read works again, so a problem
# that persists stays put however many other reads succeed around it. Kilo
# inherits the reader, so it keeps its own entries.
_READ_PROBLEMS: dict[str, dict[str, dict]] = {}

# Reads that run only on some passes (re-anchoring, a dropped watermark, a
# turn's reply text). Their entry also clears once a usage pass over the same
# db works, or a problem they hit once would stay open on a healthy db. The
# reads that run on every pass are left out: they clear themselves.
_CONDITIONAL_READS = frozenset({
    _ANCHOR_SQL,
    _V2_ANCHOR_SQL,
    _TURN_TEXT_SQL,
    _V2_TURN_TEXT_SQL,
    _STEP_PARTS_SQL,
    _PROMPT_PARTS_SQL,
    _V2_PREV_STEP_SQL,
    "SELECT COALESCE(MAX(rowid), 0) FROM message",
    "SELECT COALESCE(MAX(rowid), 0) FROM session_message",
})


def read_problem(vendor: str) -> dict | None:
    """Why `vendor`'s db cannot be fully read — the oldest problem still open,
    {status, reason, path, detail, since, problems} where `problems` counts
    every open one — or None while it reads fine."""
    entries = _READ_PROBLEMS.get(vendor)
    if not entries:
        return None
    return {**next(iter(entries.values())), "problems": len(entries)}


def _v2_directory(directory: str) -> str:
    """OpenCode 2 stores a Windows path with forward slashes
    (packages/core/src/database/path.ts); hand back the platform form the
    pane's cwd is compared against."""
    if os.name != "nt" or not re.match(r"^(?:[A-Za-z]:/|//)", directory):
        return directory
    return directory.replace("/", "\\")


def _int(v) -> int:  # noqa: ANN001
    try:
        return max(0, int(v))
    except (TypeError, ValueError):
        return 0


def _image_file(mime: str, url: str) -> str:
    """The local file of an image a prompt attached: a data URL cached, a
    file:// URL as its path ("" for anything else)."""
    if not str(mime or "").lower().startswith("image/"):
        return ""
    url = str(url or "")
    if url.startswith("data:"):
        return rich_images.store_data_url(url)
    if url.startswith("file://"):
        from urllib.parse import urlparse
        from urllib.request import url2pathname

        # url2pathname, not unquote: on Windows the URL path is "/C:/Users/…",
        # which only url2pathname turns back into "C:\Users\…".
        return url2pathname(urlparse(url).path)
    return ""


def _tool_part_entries(part: dict) -> list[dict]:
    """A 1.x tool part ({callID, tool, state: {status, input, output|error}})
    as its call and, once it has finished, its result."""
    state = part.get("state") if isinstance(part.get("state"), dict) else {}
    call_id = str(part.get("callID") or "")
    out = [tool_call_entry(call_id, str(part.get("tool") or ""), state.get("input"))]
    status = state.get("status")
    if status == "completed":
        out.append(tool_result_entry(call_id, str(state.get("output") or "")))
    elif status == "error":
        out.append(tool_result_entry(call_id, str(state.get("error") or ""), is_error=True))
    return out


def _v2_tool_output(content: object) -> str:
    """An OpenCode 2 tool result's content blocks as text: text blocks, and a
    file block by its name or uri."""
    parts: list[str] = []
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text":
            parts.append(str(block.get("text") or ""))
        elif block.get("type") == "file":
            parts.append(f"[{block.get('name') or block.get('uri') or 'file'}]")
    return "\n".join(p for p in parts if p)


def _v2_step_entries(data: dict) -> list[dict]:
    """An OpenCode 2 assistant step's content as Formatted-view steps: its
    words and its tools ({id, name, state: {status, input, content|error}})."""
    out: list[dict] = []
    for block in data.get("content") if isinstance(data.get("content"), list) else []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text" and str(block.get("text") or "").strip():
            out.append(text_entry(str(block["text"])))
        elif block.get("type") == "tool":
            state = block.get("state") if isinstance(block.get("state"), dict) else {}
            call_id = str(block.get("id") or "")
            out.append(tool_call_entry(call_id, str(block.get("name") or ""), state.get("input")))
            if state.get("status") == "completed":
                out.append(tool_result_entry(call_id, _v2_tool_output(state.get("content"))))
            elif state.get("status") == "error":
                error = state.get("error")
                message = error.get("message") if isinstance(error, dict) else error
                shown = _v2_tool_output(state.get("content")) or str(message or json.dumps(error))
                out.append(tool_result_entry(call_id, shown, is_error=True))
    return out


def _v2_prompt_images(data: dict) -> list[dict]:
    """An OpenCode 2 prompt's attached images (data.files: {data, mime})."""
    paths = [
        rich_images.store_inline(str(f.get("mime") or ""), f.get("data"))
        for f in data.get("files") or []
        if isinstance(f, dict) and str(f.get("mime") or "").lower().startswith("image/")
    ]
    return [image_entry(f"[Image #{n}]", path) for n, path in enumerate(paths, 1)]


def _json_obj(raw) -> dict:  # noqa: ANN001
    """Parsed JSON column, {} when absent or malformed."""
    try:
        parsed = json.loads(str(raw or ""))
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _data_dir(app_dir: str) -> Path:
    env = os.environ.get("XDG_DATA_HOME")
    base = Path(env) if env else Path.home() / ".local" / "share"
    return base / app_dir


def _tokens_from_data(data: dict) -> tuple[int, int]:
    """(input, output) with cache reads/writes folded into input and
    reasoning folded into output (per TokenUsage design)."""
    tokens = data.get("tokens")
    if not isinstance(tokens, dict):
        return 0, 0
    cache = tokens.get("cache")
    if not isinstance(cache, dict):
        cache = {}
    input_tokens = (
        _int(tokens.get("input")) + _int(cache.get("read")) + _int(cache.get("write"))
    )
    output_tokens = _int(tokens.get("output")) + _int(tokens.get("reasoning"))
    return input_tokens, output_tokens


def _completed_ms(data: dict) -> int:
    """time.completed (epoch ms) of an assistant message; 0 while streaming."""
    t = data.get("time")
    return _int(t.get("completed")) if isinstance(t, dict) else 0


class OpencodeLogReader(LogReader):
    vendor: str = "opencode"
    #: seen_keys that make parse_activity read the store from its first row
    #: (a fresh set skips what is there as history): rich.history's read.
    history_seed_keys: frozenset[str] = frozenset({_ACTIVITY_PREFIX + "0", _V2_ACTIVITY_PREFIX + "0"})
    # Kilo Code is an OpenCode fork with the same schema — KiloLogReader
    # subclasses this reader and overrides only these location attributes.
    _dir_name: str = "opencode"
    _db_name: str = _DB_NAME

    def _opencode_dirs(self) -> list[Path]:
        """The single shared data dir (as a list for callers that iterate it)."""
        return [_data_dir(self._dir_name)]

    def _db_paths(self) -> list[Path]:
        return [d / self._db_name for d in self._opencode_dirs()]

    def project_dirs(self) -> list[Path]:
        return [d for d in self._opencode_dirs() if d.is_dir()]

    def session_files(self) -> list[Path]:
        return [db for db in self._db_paths() if db.is_file()]

    def session_id_from_path(self, path: Path) -> str:
        """Only the shared db is a session source. Sibling files under the
        data dir (auth.json, legacy storage/*.json) must not coin bogus ids
        or trigger pointless marker scans."""
        if path.name != self._db_name:
            return ""
        return path.stem

    def has_session(self, session_id: str) -> bool:
        """True if the shared db knows this session id. The resume preflight
        uses this so a stale persisted id fails preflight instead of
        launching a doomed `opencode --session <id>`."""
        session_id = session_id.strip()
        if not session_id:
            return False
        for db in self._db_paths():
            if not db.is_file():
                continue
            if self._schema(db) is None:
                continue
            # Every session table there is: on a db holding both schemas a
            # valid id may live on either side, and refusing it would block
            # a resume that works.
            tables = self._tables(db) or set()
            for table in ("session_v2", "session"):
                if table not in tables:
                    continue
                rows = self._query(
                    db, f"SELECT 1 FROM {table} WHERE id = ?", (session_id,)
                )
                if rows:
                    return True
        return False

    def _query(
        self,
        path: Path,
        sql: str,
        params: tuple = (),
        *,
        report: bool = True,
        key: str = "",
    ) -> list[tuple] | None:
        """Short-lived read-only query. None = no rows to work with: the db is
        busy / locked / gone this cycle (callers treat it as no data), or the
        query failed outright, which is recorded as a read problem under
        `key` (the SQL itself unless the caller names it) and cleared by the
        next run of that read that works."""
        key = key or sql
        try:
            con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            try:
                con.execute(f"PRAGMA busy_timeout = {_BUSY_TIMEOUT_MS}")
                rows = con.execute(sql, params).fetchall()
            finally:
                con.close()
        except (sqlite3.Error, OSError) as err:
            message = str(err).lower()
            transient = (
                isinstance(err, OSError)
                or any(word in message for word in _TRANSIENT_SQLITE_ERRORS)
                or ("unable to open" in message and not path.exists())
            )
            if not report or transient:
                log.debug("sqlite read %s failed: %s", path, err)
            else:
                self._report_problem(key, path, "query-failed", str(err))
            return None
        if report:
            self._read_ok(key)
        return rows

    def _tables(self, path: Path) -> set[str] | None:
        rows = self._query(path, _TABLES_SQL)
        return None if rows is None else {str(name) for (name,) in rows}

    def _schema(self, path: Path) -> str | None:
        """"v2" (OpenCode 2), "v1", or None when the db cannot be read this
        cycle or holds neither schema — the latter is recorded.

        A db with both schemas is read as v2 unless its 1.x tables took the
        newest write — a downgrade, or a 1.x binary sharing the db. That is
        read as v1 and disclosed, since the 2.x side then goes unread."""
        names = self._tables(path)
        if names is None:
            return None
        if _V2_TABLES <= names:
            newest = self._query(path, _NEWEST_WRITES_SQL) if "message" in names else None
            if newest and _int(newest[0][0]) > _int(newest[0][1]):
                self._report_problem(
                    "schema", path, "mixed-schema",
                    "both OpenCode 1.x and OpenCode 2 tables are present and the 1.x "
                    "ones were written last; reading the 1.x tables, OpenCode 2 "
                    "sessions are not seen",
                    status="partial",
                )
                return "v1"
            self._read_ok("schema")
            return "v2"
        if _V1_TABLES <= names:
            partial = names & _V2_TABLES
            if partial:
                self._report_problem(
                    "schema", path, "partial-v2-schema",
                    f"OpenCode 2 table(s) {', '.join(sorted(partial))} without "
                    f"{', '.join(sorted(_V2_TABLES - names))}; reading the 1.x tables",
                    status="partial",
                )
                return "v1"
            self._read_ok("schema")
            return "v1"
        self._report_problem(
            "schema", path, "unrecognized-schema",
            "tables: " + (", ".join(sorted(names)) or "none"),
        )
        return None

    def _report_problem(
        self, key: str, path: Path, reason: str, detail: str, *, status: str = "unreadable",
    ) -> None:
        """Record why one read of this vendor's db fails; logged once per
        distinct problem rather than once per watcher cycle, and `since`
        keeps the first sighting."""
        entries = _READ_PROBLEMS.setdefault(self.vendor, {})
        current = entries.get(key)
        if current and (current["reason"], current["path"], current["detail"]) == (
            reason, str(path), detail,
        ):
            return
        log.warning("%s db %s cannot be read (%s): %s", self.vendor, path, reason, detail)
        entries[key] = {
            "status": status,
            "reason": reason,
            "path": str(path),
            "detail": detail,
            "since": current["since"] if current else _epoch_to_iso(time.time()) or "",
        }

    def _read_ok(self, key: str) -> None:
        """That read went through: its recorded problem no longer holds."""
        entries = _READ_PROBLEMS.get(self.vendor)
        if not entries or entries.pop(key, None) is None:
            return
        log.info("%s db: a read that failed works again", self.vendor)
        if not entries:
            del _READ_PROBLEMS[self.vendor]

    def _conditional_reads_ok(self, path: Path) -> None:
        """A usage pass over `path` worked: the reads that only run on some
        passes no longer hold a problem against it (review-485 NEW-1)."""
        entries = _READ_PROBLEMS.get(self.vendor) or {}
        for key in [k for k, entry in entries.items() if k in _CONDITIONAL_READS and entry["path"] == str(path)]:
            self._read_ok(key)

    def _session_versions(self, path: Path, schema: str = "v1") -> dict[str, str]:
        """session id → the CLI version that wrote it (``session.version``).
        A schema without the column (older CLIs) simply yields no versions;
        the usage query itself must not depend on it."""
        table = "session_v2" if schema == "v2" else "session"
        rows = self._query(path, f"SELECT id, version FROM {table}", report=False)
        if not rows:
            return {}
        return {str(sid): str(ver or "") for sid, ver in rows if sid}

    def _event_from_row(
        self, path: Path, row: tuple, versions: dict[str, str] | None = None
    ) -> tuple[TokenUsage | None, bool]:
        """(event, done) for one message row. done=False means the row is a
        still-streaming assistant message — retry it on a later cycle."""
        _row_id, message_id, session_id, data_json, directory = row
        try:
            data = json.loads(str(data_json or ""))
        except json.JSONDecodeError:
            data = None
        if not isinstance(data, dict) or data.get("role") != "assistant":
            return None, True
        completed = _completed_ms(data)
        if not completed:
            return None, False
        input_tokens, output_tokens = _tokens_from_data(data)
        if input_tokens == 0 and output_tokens == 0:
            return None, True
        return TokenUsage(
            vendor=self.vendor,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cwd=str(directory or ""),
            session_id=str(session_id or ""),
            file_path=str(path),
            dedup_key=f"msg:{message_id}",
            timestamp=str(completed),
            model=str(data.get("modelID") or ""),
            cli_version=(versions or {}).get(str(session_id or ""), ""),
        ), True

    def parse_session_file(
        self, path: Path, seen_keys: set[str]
    ) -> list[TokenUsage]:
        # The watcher routes every .json/.db under the data dir here (e.g.
        # auth.json, legacy storage/); only the shared db carries sessions.
        if path.name != self._db_name:
            return []
        schema = self._schema(path)
        if schema is None:
            return []
        usage_sql = _V2_USAGE_SQL if schema == "v2" else _USAGE_SQL
        rows = self._query(path, usage_sql.format(where=""), key="usage")
        if rows is None:
            return []
        if schema == "v2":
            rows = [(*row[:4], _v2_directory(row[4])) for row in rows]
        versions = self._session_versions(path, schema) if rows else {}
        out: list[TokenUsage] = []
        for row in rows:
            key = f"msg:{row[1]}"
            if key in seen_keys:
                continue
            event, done = self._event_from_row(path, row, versions)
            if not done:
                continue  # still streaming — not marked seen, retried next cycle
            seen_keys.add(key)
            if event is not None:
                out.append(event)
        return out

    def parse_incremental(
        self,
        path: Path,
        checkpoint: dict,
    ) -> IncrementalParseResult:
        if path.name != self._db_name:
            return IncrementalParseResult([], dict(checkpoint))
        try:
            stat = path.stat()
        except OSError:
            return IncrementalParseResult([], dict(checkpoint))
        schema = self._schema(path)
        if schema is None:
            return IncrementalParseResult([], dict(checkpoint))
        v2 = schema == "v2"
        usage_sql = _V2_USAGE_SQL if v2 else _USAGE_SQL
        anchor_sql = _V2_ANCHOR_SQL if v2 else _ANCHOR_SQL
        max_sql = (
            "SELECT COALESCE(MAX(rowid), 0) FROM session_message"
            if v2 else "SELECT COALESCE(MAX(rowid), 0) FROM message"
        )
        identity = checkpoint_identity(stat, str(checkpoint.get("identity") or ""))
        replaced = bool(checkpoint.get("identity") and checkpoint.get("identity") != identity)
        last_row_id = 0 if replaced else max(0, int(checkpoint.get("row_id") or 0))
        anchor = "" if replaced else str(checkpoint.get("anchor") or "")
        pending: set[int] = (
            set()
            if replaced
            else {int(r) for r in (checkpoint.get("pending") or []) if int(r) > 0}
        )
        if v2 and last_row_id and checkpoint.get("schema") != "v2":
            # A mark taken on 1.x's `message` table, and OpenCode 2 has copied
            # those conversations into `session_message`: start from its
            # newest row rather than credit the copies a second time.
            max_rows = self._query(path, max_sql)
            if max_rows is None:
                return IncrementalParseResult([], dict(checkpoint))
            last_row_id = int(max_rows[0][0])
            pending = set()
            current = self._query(path, anchor_sql, (last_row_id,))
            anchor = _anchor(current[0]) if current else ""
        if last_row_id and anchor:
            # Same dev:ino is not proof of the same db. A row standing under
            # the watermark rowid that is not the message the mark was taken
            # from was never credited — the db was replaced, or the newest
            # rows were deleted and the rowid handed out again. Re-anchor just
            # below it; anything further down is left alone, as for a drop,
            # so a stale mark can never re-credit history. A missing row is
            # left to the drop check below.
            current = self._query(path, anchor_sql, (last_row_id,))
            if current and _anchor(current[0]) != anchor:
                last_row_id -= 1
                anchor = ""
                pending = set()

        def _where(watermark: int, pend: set[int]) -> str:
            clause = f"WHERE m.rowid > {watermark}"
            if pend:
                clause += f" OR m.rowid IN ({','.join(str(r) for r in sorted(pend))})"
            return clause

        rows = self._query(path, usage_sql.format(where=_where(last_row_id, pending)), key="usage")
        if rows is None:
            return IncrementalParseResult([], dict(checkpoint))
        self._conditional_reads_ok(path)
        if v2:
            rows = [(*row[:4], _v2_directory(row[4])) for row in rows]
        if not rows and last_row_id:
            max_rows = self._query(path, max_sql)
            max_row_id = int(max_rows[0][0]) if max_rows else last_row_id
            if max_row_id < last_row_id:
                # Watermark dropped (session deleted with ON DELETE CASCADE, or
                # a Drizzle table rebuild on upgrade): re-anchor, never rescan —
                # everything at or below the new max was already credited under
                # the old numbering. Trade-off: a message created between the
                # drop and this poll goes uncredited (bounded, tiny), which is
                # strictly preferable to re-crediting the whole history.
                last_row_id = max_row_id
                pending = set()
                current = self._query(path, anchor_sql, (last_row_id,))
                anchor = _anchor(current[0]) if current else ""

        out: list[TokenUsage] = []
        next_row_id = last_row_id
        versions = self._session_versions(path, schema) if rows else {}

        def _cursor() -> dict:
            trimmed = sorted(pending)[-_PENDING_CAP:]
            cursor = {
                "kind": "sqlite",
                "row_id": next_row_id,
                "pending": trimmed,
                "identity": identity,
                "anchor": anchor,
            }
            if v2:
                cursor["schema"] = "v2"
            return cursor

        for row in rows:
            row_id = int(row[0])
            if row_id > next_row_id:
                next_row_id = row_id
                anchor = _anchor(row[1:3])
            event, done = self._event_from_row(path, row, versions)
            if not done:
                pending.add(row_id)  # streaming assistant row — recheck later
                continue
            pending.discard(row_id)
            if event is None:
                continue
            out.append(replace(event, checkpoint=_cursor()))
        return IncrementalParseResult(out, _cursor())

    # ── activity ────────────────────────────────────────────────────────────

    def parse_activity(
        self, path: Path, seen_keys: set[str]
    ) -> list[ActivityEvent]:
        """One event per new `part` row.

        This vendor records turn ends outright, which is rarer than it sounds:
        a `step-finish` part carries the LLM's own finish reason, and `"stop"`
        means the agent has finished replying (as opposed to `"tool-calls"`,
        which means it is pausing to run something). No silence window and no
        inference is needed.

        Without this, opencode and kilo emitted no activity at all, leaving the
        inter-CLI messaging gate permanently open — a message could land in the
        composer mid-turn, where the TUI leaves it unsent.

        OpenCode 2 has no `part` table: one event per new `session_message`
        row instead, and its `idle` message is the turn end.
        """
        if path.name != self._db_name:
            return []
        schema = self._schema(path)
        if schema is None:
            return []
        v2 = schema == "v2"
        prefix = _V2_ACTIVITY_PREFIX if v2 else _ACTIVITY_PREFIX
        prev = next(
            (k[len(prefix):] for k in seen_keys if k.startswith(prefix)),
            None,
        )
        def remember(row_id: int) -> None:
            seen_keys.difference_update(
                {k for k in seen_keys if k.startswith(prefix)}
            )
            seen_keys.add(prefix + str(row_id))

        # First sight of the db: everything in it is history, not activity
        # happening now. The db is shared across every session this CLI has
        # ever run, so reporting it would light up panes that are doing
        # nothing. Skip to the LAST row rather than the last row of one capped
        # page — otherwise the pages after it read as fresh activity next pass.
        if prev is None:
            newest = self._query(
                path,
                "SELECT MAX(rowid) FROM session_message" if v2 else "SELECT MAX(rowid) FROM part",
            )
            if newest and newest[0][0] is not None:
                remember(int(newest[0][0]))
            elif v2 and newest is not None:
                # An empty table is a watermark too, or the first messages
                # ever written would be skipped as history next pass.
                remember(0)
            return []
        rows = self._query(
            path, _V2_ACTIVITY_SQL if v2 else _ACTIVITY_SQL, (int(prev), _MAX_PARTS_PER_PASS)
        )
        if not rows:
            return []
        remember(int(rows[-1][0]))
        if v2:
            return [ev for row in rows for ev in self._activity_from_message(path, row)]
        return [ev for row in rows for ev in self._activity_from_part(path, row)]

    def _activity_from_message(self, path: Path, row: tuple) -> list[ActivityEvent]:
        """One OpenCode 2 `session_message` row as activity."""
        row_id, session_id, msg_type, seq, data_json, directory, parent_id, created_ms = row
        data = _json_obj(data_json)

        def make(event_type: str, detail: str, text: str = "", entries: list[dict] | None = None) -> ActivityEvent:
            return ActivityEvent(
                vendor=self.vendor,
                event_type=event_type,
                cwd=_v2_directory(str(directory or "")),
                session_id=str(session_id or ""),
                file_path=str(path),
                dedup_key=f"message:{int(row_id)}",
                timestamp=_epoch_to_iso(_int(created_ms) / 1000) or "",
                detail=detail,
                text=text,
                entries=entries or [],
            )

        if msg_type == "idle":
            if parent_id:
                # As for 1.x: a subagent's turn end is not the pane's.
                return [make("agent_active", "subagent:done")]
            return [make(
                "turn_complete", "assistant",
                self._v2_turn_reply_text(path, str(session_id or ""), _int(seq)),
            )]
        if msg_type == "user":
            return [make(
                "agent_active", "user",
                user_prompt_text(str(data.get("text") or "")),
                _v2_prompt_images(data),
            )]
        if msg_type == "assistant":
            # A new step means the one before it in this turn has finished
            # (its row is UPDATEd in place until then): its words and tools.
            # The turn's last step is its reply, which `idle` carries.
            return [make("agent_active", "assistant", entries=self._v2_closed_step(
                path, str(session_id or ""), _int(seq),
            ))]
        return [make("agent_active", str(msg_type or "message"))]

    def _v2_closed_step(self, path: Path, session_id: str, seq: int) -> list[dict]:
        """The steps of the assistant step just before `seq`, when the row
        before it in the session is one."""
        rows = self._query(path, _V2_PREV_STEP_SQL, (session_id, seq))
        if not rows or rows[0][0] != "assistant":
            return []
        return _v2_step_entries(_json_obj(rows[0][1]))

    def _v2_turn_reply_text(self, path: Path, session_id: str, idle_seq: int) -> str:
        """The text of the last assistant step before a turn's `idle`."""
        rows = self._query(path, _V2_TURN_TEXT_SQL, (session_id, idle_seq))
        if not rows:
            return ""
        content = _json_obj(rows[0][0]).get("content")
        chunks: list[str] = []
        for block in content if isinstance(content, list) else []:
            if isinstance(block, dict) and block.get("type") == "text":
                text = str(block.get("text") or "").strip()
                if text:
                    chunks.append(text)
        return "\n".join(chunks)

    def _turn_reply_text(self, path: Path, message_id: str) -> str:
        """The assistant text of one message, joined across its text parts."""
        rows = self._query(path, _TURN_TEXT_SQL, (message_id,))
        if not rows:
            return ""
        chunks: list[str] = []
        for (data_json,) in rows:
            part = _json_obj(data_json)
            if part.get("type") == "text":
                text = str(part.get("text") or "").strip()
                if text:
                    chunks.append(text)
        return "\n".join(chunks)

    def _activity_from_part(self, path: Path, row: tuple) -> list[ActivityEvent]:
        row_id, session_id, message_id, part_json, msg_json, directory, parent_id, created_ms = row
        part = _json_obj(part_json)
        part_type = str(part.get("type") or "")
        role = str(_json_obj(msg_json).get("role") or "")

        def make(event_type: str, detail: str, text: str = "", entries: list[dict] | None = None) -> ActivityEvent:
            return ActivityEvent(
                vendor=self.vendor,  # kilo inherits this reader unchanged
                event_type=event_type,
                cwd=str(directory or ""),
                session_id=str(session_id or ""),
                file_path=str(path),
                dedup_key=f"part:{int(row_id)}",
                timestamp=_epoch_to_iso(_int(created_ms) / 1000) or "",
                detail=detail,
                text=text,
                entries=entries or [],
            )

        if part_type == "step-finish":
            reason = str(part.get("reason") or "")
            # "tool-calls" is a pause to run something, not the end of a turn.
            # It carries the step's words and tools: only now are they whole.
            if reason != "stop":
                return [make(
                    "agent_active", f"step-finish:{reason or 'unknown'}",
                    entries=self._step_entries(path, str(message_id or ""), int(row_id)),
                )]
            if parent_id:
                # A subagent finished. Its parent is still working, and both
                # share a directory, so calling this a turn end would hand the
                # pane's gate to the wrong session.
                return [make("agent_active", "subagent:done")]
            return [make(
                "turn_complete", "assistant",
                self._turn_reply_text(path, str(message_id or "")),
            )]
        if part_type == "tool":
            return [make("agent_active", f"tool:{part.get('tool') or 'unknown'}")]
        if part_type == "text" and role == "user":
            # "user" is the cross-end contract detail panes are named from.
            return [make(
                "agent_active", "user",
                user_prompt_text(str(part.get("text") or "")),
            )]
        if part_type == "file" and role == "user":
            # An attached file rides after the prompt's text part.
            return [make("agent_active", "file", entries=self._prompt_image(
                path, str(message_id or ""), int(row_id),
            ))]
        if part_type == "reasoning":
            return [make("agent_active", "assistant:thinking")]
        if part_type == "text":
            return [make("agent_active", "assistant")]
        return [make("agent_active", part_type or "part")]

    def _step_entries(self, path: Path, message_id: str, row_id: int) -> list[dict]:
        """The words and tools of the step a `step-finish` part closes: the
        message's parts after its previous step-finish."""
        parts = [_json_obj(d) for (d,) in self._query(path, _STEP_PARTS_SQL, (message_id, row_id)) or []]
        starts = [i for i, p in enumerate(parts) if p.get("type") == "step-finish"]
        out: list[dict] = []
        for part in parts[starts[-1] + 1 if starts else 0:]:
            if part.get("type") == "text" and str(part.get("text") or "").strip() and not part.get("synthetic"):
                out.append(text_entry(str(part["text"])))
            elif part.get("type") == "tool":
                out += _tool_part_entries(part)
        return out

    def _prompt_image(self, path: Path, message_id: str, row_id: int) -> list[dict]:
        """A user file part as its image step, numbered within its prompt."""
        parts = [_json_obj(d) for (d,) in self._query(path, _PROMPT_PARTS_SQL, (message_id, row_id)) or []]
        images = [p for p in parts if p.get("type") == "file" and str(p.get("mime") or "").lower().startswith("image/")]
        if not parts or not images or images[-1] is not parts[-1]:
            return []
        last = images[-1]
        return [image_entry(f"[Image #{len(images)}]", _image_file(str(last.get("mime") or ""), str(last.get("url") or "")))]

    def find_sessions_by_marker(
        self, markers: Iterable[str]
    ) -> dict[str, tuple[str, str]]:
        """marker → (session_id, session directory) for kickoff markers found
        in user-message text parts of top-level sessions. Earliest match wins
        per marker. Empty dict when nothing matches or the db is unreadable
        this cycle."""
        wanted = [m for m in markers if m]
        if not wanted:
            return {}
        found: dict[str, tuple[str, str]] = {}
        for db in self._db_paths():
            if not db.is_file():
                continue
            schema = self._schema(db)
            if schema is None:
                continue
            rows = self._query(db, _V2_MARKER_SQL if schema == "v2" else _MARKER_SQL)
            if rows is None:
                continue
            if schema == "v2":
                rows = [(*row[:3], _v2_directory(str(row[3] or ""))) for row in rows]
            for session_id, part_json, message_json, directory in rows:
                try:
                    message = json.loads(str(message_json or ""))
                except json.JSONDecodeError:
                    continue
                if not isinstance(message, dict) or message.get("role") != "user":
                    continue
                text = str(part_json or "")
                for marker in wanted:
                    if marker not in found and marker in text:
                        found[marker] = (str(session_id or ""), str(directory or ""))
        return found


# ---- attribution/watch hooks ----------------------------------------------

def _workspace_match(self, usage, ws_path, owner_workspace=None):
    # Reader emits cwd = session.directory (the cwd the session started in).
    return bool(usage.cwd and usage.cwd == ws_path)


def _pane_cwd_match(self, usage, pane_cwd, pane_id):
    return usage.cwd == pane_cwd


OpencodeLogReader.binds_shared_db_by_marker = True
OpencodeLogReader.emits_session_sink = True
OpencodeLogReader.workspace_match = _workspace_match
OpencodeLogReader.pane_cwd_match = _pane_cwd_match


# ---- usage quota -----------------------------------------------------------
# Aggregator: auth.json entries route to their own providers. The Anthropic
# OAuth grant goes through the shared protocol (cli_vendors/_protocols);
# minimax-coding-plan hits MiniMax's own endpoint; Zen / plain BYOK keys
# have no readable quota and map to unavailable.

OPENCODE_AUTH_FILE_REL = (".local", "share", "opencode", "auth.json")
# Providers whose ``auth.json`` entry is an account of its own — the ids the
# CLI's ``auth login`` offers (its ordering map in 1.15.12 lists opencode,
# openai, github-copilot, google, anthropic, openrouter, vercel; the ChatGPT
# OAuth is stored under "openai") plus the MiniMax coding-plan key the quota
# reader already understands. Any other provider id stays untouched by a
# switch: it is not a scope a profile can bind to.
#: The providers an API key account can be for: the account scopes that take
#: a plain API key (github-copilot signs in with OAuth).
OPENCODE_API_KEY_SCOPES = (
    "anthropic", "openai", "google", "openrouter", "opencode", "vercel", "minimax-coding-plan",
)
OPENCODE_ACCOUNT_SCOPES = (
    "anthropic",
    "openai",
    "github-copilot",
    "google",
    "opencode",
    "openrouter",
    "vercel",
    "minimax-coding-plan",
)


def _opencode_auth_file(home: Path, env: dict | None = None) -> Path:
    """The CLI's own rule (1.15.12): ``$XDG_DATA_HOME/opencode/auth.json``
    when the variable is set, else ``~/.local/share/opencode/auth.json``."""
    env = os.environ if env is None else env
    xdg = env.get("XDG_DATA_HOME")
    return Path(xdg) / "opencode" / "auth.json" if xdg else home.joinpath(*OPENCODE_AUTH_FILE_REL)
OPENCODE_MINIMAX_USAGE_URL = "https://api.minimax.io/v1/token_plan/remains"


def read_opencode_credentials(home: Path, env: dict | None = None) -> dict | None:
    """Parse ``<XDG_DATA_HOME|~/.local/share>/opencode/auth.json``: providerID ->
    credential entry ({type: "api", key} or {type: "oauth", access, refresh,
    expires}). Returns the dict-valued entries, or None when the file is
    absent/malformed/empty."""
    path = _opencode_auth_file(home, env)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    entries = {k: v for k, v in data.items() if isinstance(v, dict)}
    return entries or None


def opencode_minimax_key(auth: dict) -> str | None:
    """The MiniMax coding-plan API key from an opencode auth map, or None."""
    entry = auth.get("minimax-coding-plan")
    if not isinstance(entry, dict) or entry.get("type") != "api":
        return None
    key = entry.get("key")
    return key if isinstance(key, str) and key else None


def opencode_anthropic_oauth(auth: dict) -> dict | None:
    """Map an ``anthropic`` {type: "oauth"} entry to the claudeAiOauth shape
    (accessToken + epoch-ms expiresAt) so the existing Claude usage flow can
    be reused as-is."""
    entry = auth.get("anthropic")
    if not isinstance(entry, dict) or entry.get("type") != "oauth":
        return None
    access = entry.get("access")
    if not isinstance(access, str) or not access:
        return None
    return {"accessToken": access, "expiresAt": entry.get("expires")}




def normalize_opencode_minimax(data: dict) -> list[dict]:
    """MiniMax ``token_plan/remains``: ``model_remains[]`` per model; the
    coding plan is the ``model_name == "general"`` entry. Percents are
    remaining -> used; epoch-ms end times -> ISO resetsAt."""
    for entry in data.get("model_remains") or []:
        if not isinstance(entry, dict) or entry.get("model_name") != "general":
            continue
        windows: list[dict] = []
        interval = _num(entry.get("current_interval_remaining_percent"))
        if interval is not None:
            end = _num(entry.get("end_time"))
            windows.append(_window(
                "session", "MiniMax (5h)", 100.0 - interval,
                _epoch_to_iso(end / 1000) if end is not None else None))
        weekly = _num(entry.get("current_weekly_remaining_percent"))
        if weekly is not None:
            end = _num(entry.get("weekly_end_time"))
            windows.append(_window(
                "weekly", "MiniMax weekly", 100.0 - weekly,
                _epoch_to_iso(end / 1000) if end is not None else None))
        return windows
    return []




async def _fetch_opencode_minimax(key: str) -> dict:
    import httpx

    headers = {
        "Authorization": f"Bearer {key}",
        "Accept": "application/json",
        "User-Agent": "Navide",
    }
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        resp = await client.get(OPENCODE_MINIMAX_USAGE_URL, headers=headers)
    if resp.status_code in (401, 403):
        return _snapshot("opencode", "expired")
    if resp.status_code == 429:
        snap = _snapshot("opencode", "rate-limited")
        snap["retryAfterSec"] = parse_retry_after(resp.headers.get("Retry-After"))
        return snap
    if resp.status_code != 200:
        return _snapshot("opencode", "error", error=f"HTTP {resp.status_code}")
    payload = resp.json()
    base = payload.get("base_resp") if isinstance(payload, dict) else None
    status_code = _num((base or {}).get("status_code"))
    if status_code is not None and status_code != 0:
        msg = (base or {}).get("status_msg")
        return _snapshot("opencode", "error",
                         error=str(msg or f"MiniMax status {int(status_code)}"))
    return _snapshot("opencode", "ok", windows=normalize_opencode_minimax(payload))


async def fetch_opencode(home: Path, env: dict | None = None) -> dict:
    """opencode is an aggregator: each supported ``auth.json`` entry is asked
    its own provider's usage endpoint. Any source that answers makes the
    snapshot "ok" (windows combined); with none answering the first failure
    is surfaced; entries without a usage surface (Zen, BYOK keys) alone ->
    unavailable."""
    auth = read_opencode_credentials(home, env)
    if auth is None:
        return _snapshot("opencode", "no-credentials")
    sub_snaps: list[dict] = []
    key = opencode_minimax_key(auth)
    if key is not None:
        sub_snaps.append(await _fetch_opencode_minimax(key))
    oauth = opencode_anthropic_oauth(auth)
    if oauth is not None:
        snap = await _protocols.fetch_claude_oauth(oauth)
        snap["provider"] = "opencode"
        snap["windows"] = [dict(w, label=f"Claude — {w['label']}")
                           for w in snap["windows"]]
        sub_snaps.append(snap)
    if not sub_snaps:
        return _snapshot(
            "opencode", "unavailable",
            error="no auth.json entry has a usage API "
                  "(opencode Zen and plain API keys expose none)")
    ok = [s for s in sub_snaps if s["status"] == "ok"]
    if ok:
        return _snapshot("opencode", "ok",
                         windows=[w for s in ok for w in s["windows"]])
    return sub_snaps[0]




# ---- resume / session ------------------------------------------------------

_RESUME_RE = re.compile(r"^opencode\s+(?:\S+\s+)*(?:--session|-s)\s+([^-\s]\S*)")


def _resume_id_from_command(command) -> str:
    """Session id from an `opencode ... --session <id>` / `-s <id>` command
    ('' otherwise)."""
    m = _RESUME_RE.match(command_text(command).strip())
    return m.group(1) if m else ""


def _session_exists(workspace_path: str, session_id: str) -> bool:
    # Every session lives in one shared SQLite db; ask the reader so a stale
    # persisted id fails preflight instead of launching a doomed
    # `opencode --session <id>`.
    return OpencodeLogReader().has_session(session_id)


# ---- vendor spec -----------------------------------------------------------

# Where this CLI keeps the extensions it installed for itself (read-only
# inventory, cli_extensions). Verified 2026-10-10 against the installed
# binary's --help and the files on disk.
_EXTENSIONS = ExtensionsSpec(sources=(
    ExtensionsSource("code-files", (".config", "opencode", "plugins"), "opencode plugin"),
    ExtensionsSource("npm-list", (".config", "opencode", "opencode.json"), "opencode plugin", section=("plugin",)),
    ExtensionsSource("npm-list", (".config", "opencode", "opencode.jsonc"), "opencode plugin", section=("plugin",)),
))

SPEC = VendorSpec(
    extensions=_EXTENSIONS,
    key="opencode",
    # Resumes by itself once the network is back; nothing to send.
    network_recovery="self",
    # Arbitrary provider config; a selected quota provider is not a CLI host set.
    expected_hosts=(),
    # Same XDG database/auth root as _data_dir("opencode").
    data_dirs=lambda ctx: (ctx.path(ctx.env.get("XDG_DATA_HOME") or ctx.home / ".local" / "share") / "opencode",),
    data_dir_env_vars=("XDG_DATA_HOME",),
    supports_model=True,
    skills_supported=True,
    # skills.paths registers extra roots; opencode deep-merges this document
    # over the user's own config, so their skills keep loading.
    skills_wiring=SkillsWiring(
        config_env="OPENCODE_CONFIG_CONTENT",
        reads_shared_root=True,
        config_paths_key=("skills", "paths"),
    ),
    label="OpenCode (Anomaly)",
    # No MCP flag; instead a whole config document read out of
    # OPENCODE_CONFIG_CONTENT and deep-merged over the user's files, so nothing
    # on disk is touched and the value dies with the pane. Verified against
    # `opencode mcp list`: a remote server is type "remote", and an
    # "mcpServers" key is rejected outright as unrecognised.
    mcp_wiring=McpWiring(
        config=McpServerConfig(
            section=("mcp",),
            entry=(
                ("type", "remote"),
                ("url", McpValue.URL),
                ("enabled", True),
            ),
            document=(("$schema", "https://opencode.ai/config.json"),),
        ),
        config_env="OPENCODE_CONFIG_CONTENT",
    ),
    # The TUI is a client of a server the same process runs, and `/tui/*` drives
    # that TUI. Bare `opencode` opens no port at all, so the pane is spawned with
    # one; `--hostname` is passed explicitly rather than relied on as the default
    # so nothing in the user's setup can widen it past loopback.
    #
    # NO PASSWORD, deliberately. Verified against 1.15.12: OPENCODE_SERVER_
    # PASSWORD protects the server from us but not for us — the CLI's own TUI
    # does not authenticate against it, so every request it makes to itself
    # comes back 401 and the pane dies on startup. The port is therefore open to
    # anything running as this user, which is the cost of the channel and is
    # documented as such in docs/en-US/inter-cli-messaging.md.
    #
    # Verified end to end: append lands in the composer (repeated calls
    # concatenate), submit starts a real turn and empties it, and `?directory=`
    # is NOT a workspace gate — a wrong path is accepted just the same, so the
    # per-pane port is the only isolation there is.
    push_channel=PushChannel(
        holds_input_box=True,
        port_flag="--port",
        host_flag="--hostname",
        append_path="/tui/append-prompt",
        submit_path="/tui/submit-prompt",
        clear_path="/tui/clear-prompt",
    ),
    # `opencode auth login [url]` (verified against `opencode auth --help`,
    # 1.15.12) opens the provider picker, then the chosen provider's own
    # OAuth or key prompt — a flow a PTY pane carries.
    login_command_args="auth login",
    # Multi-account: ``auth.json`` is a provider map, so a profile binds to
    # ONE provider entry (``scopes``) and a switch rewrites that entry only.
    # The data dir follows XDG_DATA_HOME alone — no dedicated variable to
    # give a login pane its own file — so a sign-in runs against the real
    # home and is captured afterwards (as kilo). The CLI loads the file at
    # startup: restart, then ``opencode --session <id>``.
    live_file=OPENCODE_AUTH_FILE_REL,
    live_file_resolver=lambda home: _opencode_auth_file(home),
    live_file_from_context=lambda ctx: ctx.path(_opencode_auth_file(ctx.home, ctx.env)),
    credential_path_env_vars=("XDG_DATA_HOME",),
    slot_file="auth.json",
    identity_from_secret=provider_entry_identity,
    # An API key account. 1.15.12 merges a provider's key from env, then
    # auth.json, then config, later winning, and uses ``options.apiKey`` over
    # the rest: a key in env alone loses to a login in auth.json. The config
    # document names the variable, never the key ("{env:...}" is substituted
    # in OPENCODE_CONFIG_CONTENT, verified), and that document is merged over
    # every config file, the project's too.
    api_key=ApiKeyDelivery(
        method=API_KEY_ENV,
        env_vars_by_scope=tuple((scope, ("NAVIDE_OPENCODE_API_KEY",)) for scope in OPENCODE_API_KEY_SCOPES),
        config_env="OPENCODE_CONFIG_CONTENT",
        config_env_key_path=("provider", "{scope}", "options", "apiKey"),
    ),
    account_switch=AccountSwitchSpec(
        auth_scope="opencode",
        method="restart",
        store="compound-file",
        evidence="source",
        verified_version="1.15.12",
        scopes=OPENCODE_ACCOUNT_SCOPES,
        extract=provider_map_extract,
        merge=provider_map_merge,
        # Per-provider env keys from the 1.15.12 binary's provider table. The
        # loader consults env and auth.json both (source "env" / "api"); which
        # wins when both exist is not readable from the minified code, so a
        # pane carrying THIS provider's key is credential-source-unknown.
        uncertain_env_by_scope=(
            ("anthropic", ("ANTHROPIC_API_KEY",)),
            ("openai", ("OPENAI_API_KEY",)),
            ("github-copilot", ("GITHUB_TOKEN",)),
            ("google", ("GOOGLE_API_KEY", "GOOGLE_GENERATIVE_AI_API_KEY", "GEMINI_API_KEY")),
            ("opencode", ("OPENCODE_API_KEY",)),
            ("openrouter", ("OPENROUTER_API_KEY",)),
            ("vercel", ("AI_GATEWAY_API_KEY",)),
            ("minimax-coding-plan", ("MINIMAX_API_KEY",)),
        ),
        resume="native",
        todo="layout from the 1.15.12 binary; no A -> B -> A round-trip on two real accounts recorded",
    ),
    # Late-bound (module global at call time) so tests can monkeypatch.
    fetch_usage=lambda home: fetch_opencode(home),
    fetch_usage_from_context=lambda ctx: fetch_opencode(ctx.home, dict(ctx.env)),
    resume_id_from_command=_resume_id_from_command,
    session_exists=_session_exists,
    home_env_vars=("OPENCODE_CONFIG_DIR", "OPENCODE_CONFIG"),
    make_log_reader=OpencodeLogReader,
    # OpenCode ships `opencode upgrade` but no doctor subcommand.
    install_dep=Dep("opencode", "OpenCode (Anomaly)", "OpenCode terminal coding agent", "agent_cli",
        ["opencode", "--version"], r"(\d+\.\d+\.\d+)",
        install_cmd="curl -fsSL https://opencode.ai/install | bash",
        needs_terminal=True, requires_binaries=("curl",), optional=True,
        docs_url="https://opencode.ai/docs",
        # Windows: no PowerShell installer exists (install.ps1 is a 404);
        # https://opencode.ai/docs lists Scoop, Chocolatey and npm. npm is the
        # one `opencode upgrade --method` knows, and Navide already has it.
        install_cmds={"win32": PlatformInstall(
            "npm install -g opencode-ai", ("npm",), needs_terminal=True)},
        update_cmd="opencode upgrade",
        latest_source="github:sst/opencode",
        npm_package="opencode-ai",
        config_home_env="OPENCODE_CONFIG_DIR",
        autoupdate_env="OPENCODE_DISABLE_AUTOUPDATE"),
    # tools/list_changed: grade A, 1.15.12: `opencode serve` fetched tools/list again after the notification (plan 0-2-53_5cd18e P2).
    mcp_tools_list_changed=True,
)
