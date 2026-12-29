"""Temporary folders Claude Code keeps per session, grouped by project and pane.

Claude Code writes under ``<temp>/claude-<uid>/`` in two shapes:

- ``s/<12 digits>/`` — the name says nothing about its owner; the transcript of
  the session does, in ``attachment.snapshot.scratchpadDirectory``;
- ``<encoded cwd>/<session id>/`` — the name is the session.

``scan()`` reports them for the Storage section and ``clean()`` deletes the
rows the caller names. The rules both are built around:

1. **Unknown is never closed.** A folder can be deleted only when every session
   that names it belongs to panes recorded as closed, nothing was written since,
   no process uses it, and no repository in it holds work that exists nowhere
   else. Whatever cannot be read, or does not finish in time, makes the row
   ``unknown``.
2. **Links are never followed**, and a deletion walks down from the temp root
   by directory descriptor, so nothing outside it can be reached.
3. **Everything is asked again right before a deletion**; the report the user
   picked from is only a list of names.

A transcript is untrusted text: only the one field is read, and only a value of
the exact expected shape counts. It selects among folders found on disk; it is
never used as a path.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from . import git_read_settings, git_service, host_shell, storage_service
from .cli_vendors.claude import claude_projects_root
from .credential_vault import ACCOUNT_DIR_DIRNAME, LOGIN_HOME_DIRNAME
from .db import Database
from .log_readers.base import encode_claude_cwd
from .profiles_store import PROFILE_HOME_DIRNAME
from .projects import PROJECT_DIR_NAME, PROJECT_FILE, _KV_KEY as PROJECT_KV_KEY
from .spawn_history import SPAWN_HISTORY_FILE, _KV_KEY as SPAWN_HISTORY_KV_KEY, _parse_entry_timestamp

log = logging.getLogger("agent_team_backend.pane_temp")

SHORT_DIR = "s"
_FIELD = b'"scratchpadDirectory"'
_DIGITS = re.compile(r"\d{12}")
_SESSION_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_READ_BLOCK = 4 * 1024 * 1024

# One report's limits. What does not fit is carried on by the next report.
INDEX_SECONDS = 40.0
WALK_SECONDS = 30.0
GIT_SECONDS = 20.0
PROBE_TIMEOUT_S = 30.0
GIT_TIMEOUT_S = 10.0
MAX_REPOSITORIES = 200
# A whole clean request; what is left over is refused, not rushed.
CLEAN_SECONDS = 540.0
# A CLI still writes a little while it is being closed.
CLOSING_SECONDS = 300.0

IN_USE = "inUse"
UNCOMMITTED = "uncommitted"
UNPUSHED = "unpushed"
UNKNOWN = "unknown"
CLOSED = "closed"
# The state that wins when the folders of one row differ.
_ORDER = (IN_USE, UNCOMMITTED, UNPUSHED, UNKNOWN, CLOSED)

ROW_PREFIX = "paneTemp:"


class RefusedError(Exception):
    """The folder is not one this module may delete."""


def _worst(states: Iterable[str]) -> str:
    return min(states, key=_ORDER.index, default=UNKNOWN)


class _Pace:
    """A deadline for work on a thread, which also rests half of the time: a
    long walk must not hold the interpreter against the event loop."""

    def __init__(self, seconds: float) -> None:
        self.deadline = time.monotonic() + seconds
        self._slice = time.monotonic()

    def ok(self) -> bool:
        now = time.monotonic()
        if now - self._slice > 0.01:
            time.sleep(0.01)
            self._slice = time.monotonic()
        return now < self.deadline


# ── the temp root ───────────────────────────────────────────────────────────


def temp_root() -> Path | None:
    """``<temp>/claude-<uid>`` with the temp folder resolved, or None when this
    platform has none or it is not a real folder of this user."""
    getuid = getattr(os, "getuid", None)
    if getuid is None:
        return None
    # An isolated backend (dev web mode, tests) must not see the real one.
    isolated = os.environ.get("AGENT_TEAM_ISOLATED_HOME") == "1"
    try:
        root = (Path.home() / "tmp" if isolated else Path("/tmp")).resolve(strict=True) / f"claude-{getuid()}"
        st = os.lstat(root)
    except OSError:
        return None
    return root if stat.S_ISDIR(st.st_mode) and st.st_uid == getuid() else None


@dataclass(frozen=True)
class _Folder:
    """``<root>/<top>/<name>``, with the identity it had when it was listed."""

    top: str
    name: str
    ident: tuple[int, int]
    born: float | None

    @property
    def key(self) -> str:
        return f"{self.top}/{self.name}"

    @property
    def known_shape(self) -> bool:
        pattern = _DIGITS if self.top == SHORT_DIR else _SESSION_ID
        return pattern.fullmatch(self.name) is not None


def _real_dirs(path: Path) -> list[os.DirEntry[str]]:
    with os.scandir(path) as it:
        return [e for e in it if e.is_dir(follow_symlinks=False)]


def _list_folders(root: Path) -> tuple[list[_Folder], bool]:
    """Every session folder, and whether all of the root could be listed."""
    found: list[_Folder] = []
    complete = True
    try:
        tops = _real_dirs(root)
    except OSError:
        return [], False
    for top in tops:
        try:
            for entry in _real_dirs(Path(top.path)):
                st = entry.stat(follow_symlinks=False)
                found.append(
                    _Folder(top.name, entry.name, (st.st_dev, st.st_ino), getattr(st, "st_birthtime", None))
                )
        except OSError:
            complete = False
    return found, complete


# ── which session a folder belongs to ───────────────────────────────────────


def _create_index(cur: sqlite3.Cursor) -> None:
    cur.execute(
        "CREATE TABLE pane_temp_index ("
        " path TEXT PRIMARY KEY,"
        " inode INTEGER NOT NULL,"
        " offset INTEGER NOT NULL,"  # everything before it has been read
        " folders TEXT NOT NULL)"    # JSON list of "s/<digits>"
    )


def _folder_in_line(line: bytes, uid: int) -> str | None:
    """The folder one transcript record names in its field, else None. The text
    of a conversation can mention the field too, so its place decides."""
    try:
        record = json.loads(line)
    except ValueError:
        return None
    if not isinstance(record, dict) or record.get("type") != "attachment":
        return None
    attachment = record.get("attachment")
    snapshot = attachment.get("snapshot") if isinstance(attachment, dict) else None
    value = snapshot.get("scratchpadDirectory") if isinstance(snapshot, dict) else None
    if not isinstance(value, str):
        return None
    match = re.fullmatch(rf"(?:/private)?/tmp/claude-{uid}/{SHORT_DIR}/(\d{{12}})/scratchpad/?", value)
    return f"{SHORT_DIR}/{match.group(1)}" if match else None


def _transcript_roots() -> list[Path] | None:
    """Every ``projects`` folder Claude Code can have written to, each once: the
    accounts' own mostly link to the shared one, but not when a link could not
    be made. None when one of them cannot be told."""
    home = Path.home()
    configs = [home / ".claude", home / ".config" / "claude"]
    try:
        slots = _real_dirs(storage_service.profiles_root() / "claude")
    except FileNotFoundError:
        slots = []
    except OSError:
        return None
    configs += [
        Path(slot.path) / name
        for slot in slots
        for name in (ACCOUNT_DIR_DIRNAME, PROFILE_HOME_DIRNAME, LOGIN_HOME_DIRNAME)
    ]
    main = claude_projects_root()
    roots: list[Path] = []
    for path in [*([main] if main is not None else []), *(c / "projects" for c in configs)]:
        try:
            real = path.resolve(strict=True)
        except FileNotFoundError:
            if path.is_symlink():
                return None  # its target is away
            continue
        except (OSError, RuntimeError):
            return None
        if real not in roots:
            roots.append(real)
    return roots


def _read_new_lines(path: Path, offset: int, uid: int, pace: _Pace) -> tuple[set[str], int, bool]:
    """``(folders named, new offset, reached the end)`` from ``offset`` on. A
    last line still being written is left for the next read."""
    named: set[str] = set()
    tail = b""
    with open(path, "rb") as fp:
        fp.seek(offset)
        while True:
            if not pace.ok():
                return named, offset, False
            block = fp.read(_READ_BLOCK)
            if not block:
                return named, offset, True
            data = tail + block
            cut = data.rfind(b"\n") + 1
            lines, tail = data[:cut], data[cut:]
            offset += cut
            if _FIELD in lines:
                for line in lines.split(b"\n"):
                    if _FIELD in line and (folder := _folder_in_line(line, uid)):
                        named.add(folder)


@dataclass
class _Index:
    sessions: dict[str, set[str]] = field(default_factory=dict)  # folder key -> session ids
    project_dirs: dict[str, str] = field(default_factory=dict)  # session id -> encoded cwd
    written: dict[str, float] = field(default_factory=dict)  # session id -> last write
    complete: bool = False


def _update_index(db: Database, roots: list[Path] | None, oldest: float | None, pace: _Pace) -> _Index:
    """Read what the transcripts gained since the last time, newest first.

    ``oldest`` is when the oldest folder still on disk was made: a transcript
    last written before that cannot name any of them and is skipped.
    """
    db.migrate("pane_temp", 1, _create_index)
    index = _Index()
    with db.transaction() as cur:
        rows = cur.execute("SELECT path, inode, offset, folders FROM pane_temp_index").fetchall()
    stored = {str(r["path"]): (int(r["inode"]), int(r["offset"]), set(json.loads(r["folders"]))) for r in rows}
    complete = roots is not None
    files: list[tuple[float, Path, os.stat_result]] = []
    project_dirs: list[Path] = []
    for root in roots or ():
        try:
            project_dirs += [p for p in root.iterdir() if p.is_dir()]
        except OSError:
            complete = False
    for project_dir in project_dirs:
        try:
            for path in project_dir.iterdir():
                if path.suffix != ".jsonl":
                    continue
                st = path.stat()
                index.project_dirs[path.stem] = project_dir.name
                index.written[path.stem] = max(index.written.get(path.stem, 0.0), st.st_mtime)
                if stat.S_ISREG(st.st_mode) and (oldest is None or st.st_mtime >= oldest - 3600):
                    files.append((st.st_mtime, path, st))
        except OSError:
            complete = False
    files.sort(key=lambda f: f[0], reverse=True)

    changed: list[tuple[str, int, int, str]] = []
    uid = os.getuid()
    for _, path, st in files:
        inode, offset, folders = stored.get(str(path), (st.st_ino, 0, set()))
        if inode != st.st_ino or st.st_size < offset:
            offset = 0  # another file now; what the old one named still counts
        if st.st_size == offset:
            continue
        if not pace.ok():
            complete = False
            break
        try:
            named, reached, done = _read_new_lines(path, offset, uid, pace)
        except OSError:
            complete = False
            continue
        complete = complete and done
        folders = folders | named
        stored[str(path)] = (st.st_ino, reached, folders)
        changed.append((str(path), st.st_ino, reached, json.dumps(sorted(folders))))
    if changed:
        with db.transaction() as cur:
            cur.executemany(
                "INSERT INTO pane_temp_index (path, inode, offset, folders) VALUES (?, ?, ?, ?)"
                " ON CONFLICT(path) DO UPDATE SET"
                " inode = excluded.inode, offset = excluded.offset, folders = excluded.folders",
                changed,
            )
    for path_text, (_, _, folders) in stored.items():
        path = Path(path_text)
        for folder in folders:
            index.sessions.setdefault(folder, set()).add(path.stem)
            index.project_dirs.setdefault(path.stem, path.parent.name)
    index.complete = complete
    return index


# ── which pane a session belongs to ─────────────────────────────────────────


@dataclass
class _Pane:
    name: str = ""
    workspace: str = ""
    at: str = ""  # when it was last opened, to pick a session's latest pane
    open: bool = False
    closed: bool = False
    closed_at: float | None = None  # None: not known


@dataclass
class _Records:
    panes: dict[str, _Pane] = field(default_factory=dict)
    by_session: dict[str, set[str]] = field(default_factory=dict)
    workspaces: list[str] = field(default_factory=list)
    #: Known projects whose records cannot be read now (a disk that is not
    #: connected, a broken database). A pane saved there would come back.
    unreadable: list[str] = field(default_factory=list)
    #: Known projects whose folder is not there: deleted, moved or not connected.
    missing: list[str] = field(default_factory=list)
    complete: bool = False  # the list of known projects itself could be read

    def add(
        self, pane_id: Any, session_id: Any, workspace: str, name: Any, at: Any, closed: bool, closed_at: Any
    ) -> None:
        if not isinstance(pane_id, str) or not pane_id:
            return
        pane = self.panes.setdefault(pane_id, _Pane())
        pane.workspace = workspace
        pane.name = name if isinstance(name, str) and name else pane.name
        pane.at = max(pane.at, at if isinstance(at, str) else "")
        if closed:
            pane.closed = True
            when = _parse_entry_timestamp(closed_at)
            if when is not None:
                pane.closed_at = max(pane.closed_at or 0.0, when.timestamp())
        else:
            pane.open = True
        if isinstance(session_id, str) and session_id:
            self.by_session.setdefault(session_id, set()).add(pane_id)


def _read_records(workspace_paths: list[str], bindings: dict[str, set[str]]) -> _Records:
    """Every pane the known projects have on record, open and closed."""
    errors: list[dict[str, str]] = []
    records = _Records(by_session={sid: set(panes) for sid, panes in bindings.items()})
    registry, readable = storage_service._read_recent_registry(errors)
    recent = (registry or {}).get("recent")
    if not readable or not isinstance(recent, list):
        return records
    records.complete = True
    seen: set[str] = set()
    candidates = [*workspace_paths, *(e.get("path") for e in recent if isinstance(e, dict))]
    for raw in candidates:
        if not isinstance(raw, str) or not raw:
            continue
        workspace = os.path.realpath(os.path.expanduser(raw))
        if workspace in seen:
            continue
        seen.add(workspace)
        if not os.path.isdir(workspace):
            records.missing.append(workspace)
            # A deleted project has no records left and holds back no other. Its
            # own panes stay unknown: a project that was moved looks the same.
            if not storage_service._is_deleted_path(workspace):
                records.unreadable.append(workspace)
            continue
        records.workspaces.append(workspace)
        data_dir = Path(workspace) / PROJECT_DIR_NAME
        histories, readable = storage_service._kv_objects(
            data_dir, SPAWN_HISTORY_KV_KEY, SPAWN_HISTORY_FILE, errors
        )
        for history in histories:
            entries = history.get("entries")
            if not isinstance(entries, list):
                readable = False
                continue
            for e in entries:
                if isinstance(e, dict):
                    records.add(
                        e.get("paneId"), e.get("sessionId"), workspace,
                        e.get("customName") or e.get("autoName") or e.get("agentLabel"),
                        e.get("spawnedAt"), bool(e.get("removedAt") or e.get("removedTimeUnknown")),
                        e.get("removedAt"),
                    )
        projects, ok = storage_service._kv_objects(data_dir, PROJECT_KV_KEY, PROJECT_FILE, errors)
        readable = readable and ok
        for project in projects:
            for key in ("panes", "manual_panes"):
                for r in project.get(key) or []:
                    if isinstance(r, dict):
                        records.add(
                            r.get("pane_id"), r.get("session_id"), workspace,
                            r.get("custom_name") or r.get("auto_name"),
                            r.get("spawned_at"), r.get("spawn_status") == "removed", r.get("removed_at"),
                        )
        if not readable:
            records.unreadable.append(workspace)
    return records


@dataclass
class _Live:
    panes: set[str] = field(default_factory=set)
    #: The processes of the Claude Code panes: pid -> pane id. One started by
    #: hand in a terminal pane is not among them.
    claude_pids: dict[int, str] = field(default_factory=dict)
    #: Every session one of these panes moved to.
    sessions: set[str] = field(default_factory=set)


#: Pane id -> the sessions Claude Code moved to inside it (/resume, /clear). Only
#: ever added to: a ``claude -p --resume`` run in the pane reports under its name
#: too, and must not replace the one the pane is in. Memory only, event loop only.
_moved_to: dict[str, set[str]] = {}


def note_session(pane_id: str, session_id: str) -> None:
    """The Claude Code in ``pane_id`` moved to ``session_id``. The session may
    still be another pane's by the bindings."""
    _moved_to.setdefault(pane_id, set()).add(session_id)


def _live() -> _Live:
    """Every pane a window holds, started or not, and every pane whose terminal
    still runs (event loop only)."""
    from . import agent_messaging, app

    panes = agent_messaging.list_panes()
    claude = {p.pane_id for p in panes if p.agent_key == "claude"}
    groups = app.get_terminals().memory_pid_groups().values()
    live = {p.pane_id for p in panes} | {pane_id for pane_id, _ in groups}
    for pane_id in _moved_to.keys() - live:
        del _moved_to[pane_id]
    return _Live(
        live,
        {pid: pane_id for pane_id, pids in groups if pane_id in claude for pid in pids},
        set().union(*_moved_to.values()),
    )


# ── what uses a folder ──────────────────────────────────────────────────────


@dataclass
class _InUse:
    folders: set[str] = field(default_factory=set)
    sessions: set[str] = field(default_factory=set)
    #: Claude Code processes: pid -> working folder, None when it is not known.
    #: ``claude --continue`` names no session.
    claude: dict[int, str | None] = field(default_factory=dict)


# Anywhere in the line, since a path can hold spaces. Too many is the safe side.
_CLAUDE_COMMAND = re.compile(r"(?:^|[\s/])claude(?:\.exe)?(?:\s|$)|/claude/versions/|/claude-code/\S*cli\.js")


def _run_probe(argv: list[str]) -> str:
    done = subprocess.run(  # noqa: S603 - fixed argv
        argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=PROBE_TIMEOUT_S,
        # Without a locale lsof escapes every name that is not ASCII.
        env={**os.environ, "LC_ALL": "en_US.UTF-8"},
    )
    # lsof also exits with 1 when something it was asked for is in no use. Its
    # warnings are off (-w), so whatever it still says is a failure.
    if done.returncode not in ((0, 1) if argv[0] == "lsof" else (0,)) or done.stderr.strip():
        raise subprocess.SubprocessError(f"{argv[0]} failed")
    return done.stdout.decode("utf-8", errors="replace")


def _commands() -> dict[int, tuple[int, str]]:
    """Every process: pid -> its user and command line. Fails when this backend
    is not in it, because then it is not the whole list."""
    commands: dict[int, tuple[int, str]] = {}
    for line in _run_probe(["ps", "-axww", "-o", "pid=,uid=,args="]).splitlines():
        pid, uid, args = [*line.split(None, 2), ""][:3]
        commands[int(pid)] = (int(uid), args)
    if os.getpid() not in commands:
        raise subprocess.SubprocessError("incomplete list of processes")
    return commands


def _claude_pids(commands: dict[int, tuple[int, str]]) -> list[int]:
    me = os.getuid()
    return [pid for pid, (uid, args) in commands.items() if uid == me and _CLAUDE_COMMAND.search(args)]


def _folders_named(root: Path, text: str) -> set[str]:
    spelled = "|".join(re.escape(s) for s in {str(root), f"/tmp/{root.name}"})
    inside = re.compile(rf"(?:{spelled})/([^/\s\"']+)/([^/\s\"']+)")
    return {f"{top}/{name}" for top, name in inside.findall(text)}


def _has_lsof() -> bool:
    return shutil.which("lsof") is not None


def _probe_commands(root: Path) -> _InUse | None:
    """What the command lines name; None when that cannot be told. Enough for a
    list, which deletes nothing."""
    try:
        text = "\n".join(args for _, args in _commands().values())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return _InUse(folders=_folders_named(root, text), sessions=set(_SESSION_ID.findall(text)))


def _probe(root: Path, folder: _Folder | None = None) -> _InUse | None:
    """What the running processes use, or None when that cannot be told. Only
    for a cleanup. What it reads of other programs stays in memory.

    Without ``folder`` every open file of this user is listed; with it only what
    is open in that folder, and where Claude Code runs. The command lines cover
    what holds nothing open, such as ``python <folder>/watch.py``.
    """
    try:
        if folder is None:
            what = ["-u", str(os.getuid())]
        else:
            pids = [os.getpid(), *_claude_pids(_commands())]
            what = ["-p", ",".join(map(str, pids)), "+D", str(root / folder.key)]
        files = _run_probe(["lsof", "-w", "-n", "-P", "-Ffn", *what])
        # After it: a Claude Code started meanwhile is seen, in an unknown folder.
        commands = _commands()
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if f"p{os.getpid()}" not in files.splitlines():
        return None
    cwds: dict[int, str] = {}
    pid = 0
    is_cwd = False
    for line in files.splitlines():
        if line.startswith("p"):
            pid = int(line[1:])
        elif line.startswith("f"):
            is_cwd = line == "fcwd"
        elif line.startswith("n") and is_cwd:
            if not re.search(r"[\\^]", line):  # else it is escaped, not the name
                cwds[pid] = line[1:]
    text = "\n".join(args for _, args in commands.values())
    return _InUse(
        folders=_folders_named(root, files) | _folders_named(root, text),
        sessions=set(_SESSION_ID.findall(text)),
        claude={pid: cwds.get(pid) for pid in _claude_pids(commands)},
    )


# ── size and repositories ───────────────────────────────────────────────────


@dataclass
class _Tree:
    ident: tuple[int, int]
    bytes: int = 0
    files: int = 0
    last_used: float = 0.0
    repositories: list[str] = field(default_factory=list)
    bare: bool = False
    blocked: bool = False  # it holds what cannot be deleted, or cannot be judged
    complete: bool = False
    measured: float = 0.0


def _is_locked(st: os.stat_result, is_dir: bool) -> bool:
    """A file flag forbids deleting it, or a folder is someone else's, so its
    entries cannot be removed. (A missing write permission can be added.)"""
    flags = stat.UF_IMMUTABLE | stat.UF_APPEND | stat.SF_IMMUTABLE | stat.SF_APPEND
    return bool(getattr(st, "st_flags", 0) & flags) or (is_dir and st.st_uid != os.getuid())


def _walk(path: Path, ident: tuple[int, int], pace: _Pace) -> _Tree:
    """Measure a folder and find the repositories in it. Not ``complete`` when
    anything in it could not be read, or another volume is mounted in it."""
    tree = _Tree(ident, measured=time.time())
    complete = True
    stack: list[tuple[str, bool]] = [(str(path), False)]
    while stack:
        current, in_git = stack.pop()
        names: set[str] = set()
        try:
            st = os.lstat(current)
            if st.st_dev != ident[0]:
                complete = False
                continue
            tree.last_used = max(tree.last_used, st.st_mtime)
            tree.blocked = tree.blocked or _is_locked(st, True)
            with os.scandir(current) as it:
                for entry in it:
                    if not pace.ok():
                        return tree
                    names.add(entry.name)
                    if entry.is_dir(follow_symlinks=False):
                        stack.append((entry.path, in_git or entry.name == ".git"))
                        continue
                    tree.files += 1
                    info = entry.stat(follow_symlinks=False)
                    tree.blocked = tree.blocked or _is_locked(info, False)
                    if not stat.S_ISLNK(info.st_mode):
                        tree.bytes += info.st_size
                        tree.last_used = max(tree.last_used, info.st_mtime)
        except OSError:
            complete = False
            continue
        if not in_git:
            if ".git" in names:
                tree.repositories.append(current)
            if {"HEAD", "objects", "refs"} <= names:
                tree.bare = True
            if names & {".hg", ".svn", ".jj"}:
                tree.blocked = True
    tree.complete = complete
    return tree


def _worktrees_elsewhere(git_dir: Path, inside: Path) -> bool:
    """Whether a checkout outside ``inside`` depends on this repository, or may:
    one that is not there now can be on a disk that is not connected."""
    try:
        entries = _real_dirs(git_dir / "worktrees")
    except FileNotFoundError:
        return False
    for entry in entries:
        # Absolute, or relative to the folder the file is in.
        named = (Path(entry.path) / "gitdir").read_text(encoding="utf-8").strip()
        checkout = Path(os.path.realpath(Path(entry.path) / named)).parent
        if checkout.is_relative_to(os.path.realpath(inside)):
            continue
        if checkout.exists() or not storage_service._is_deleted_path(str(checkout)):
            return True
    return False


async def _repository_state(repository: str, folder: Path) -> str:
    """``closed`` when nothing in the repository would be lost with it."""
    run = git_service._run_snapshot_git
    rc, out = await run(
        ["git", "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-dir", "--git-common-dir"],
        repository,
    )
    lines = out.splitlines()
    # A broken .git makes git answer for a repository further up instead.
    if rc != 0 or len(lines) != 3 or os.path.realpath(lines[0]) != os.path.realpath(repository):
        return UNKNOWN
    git_dir, common_dir = (Path(os.path.realpath(p)) for p in lines[1:])

    not_looked: list[str] = []
    args, env = await git_read_settings.for_reading(
        ["git", "--no-optional-locks", "status", "--porcelain", "--untracked-files=normal",
         "--ignore-submodules=none"],
        repository, run, not_looked=not_looked,
    )
    # Never connects, also with Guard off: a partial clone would fetch here.
    env = {**env, **git_read_settings._NO_CONNECTION}
    rc, raw, _, capped = await host_shell.run_allowlisted_capped(
        args, repository, timeout=GIT_TIMEOUT_S, max_stdout_bytes=64 * 1024, env=env
    )
    if capped or (rc == 0 and raw.strip()):
        return UNCOMMITTED
    if rc != 0 or not_looked:
        return UNKNOWN

    if git_dir == common_dir:
        # Everything reachable here, stashes included, that no remote has.
        only_here = ["--all", "--not", "--remotes"]
        if await asyncio.to_thread(_worktrees_elsewhere, git_dir, folder):
            return UNKNOWN
    else:
        # The branches live in the main repository; only a detached HEAD does not.
        only_here = ["HEAD", "--not", "--branches", "--tags", "--remotes"]
    rc, out = await run(["git", "rev-list", "--max-count=1", *only_here], repository, env=env)
    if rc != 0:
        return UNKNOWN
    return UNPUSHED if out.strip() else CLOSED


async def _work_state(tree: _Tree, folder: Path, deadline: float) -> str:
    if not tree.complete or tree.blocked or len(tree.repositories) > MAX_REPOSITORIES:
        return UNKNOWN
    states = [UNPUSHED if tree.bare else CLOSED]
    for repository in tree.repositories:
        if time.monotonic() > deadline:
            return UNKNOWN
        try:
            states.append(await _repository_state(repository, folder))
        except (OSError, ValueError, git_read_settings.SettingsUnreadable):
            states.append(UNKNOWN)
        if states[-1] != CLOSED:
            break
    return _worst(states)


# ── rows ────────────────────────────────────────────────────────────────────


@dataclass
class _Row:
    id: str
    project: str | None  # None: no single project
    name: str
    folders: list[_Folder] = field(default_factory=list)
    sessions: set[str] = field(default_factory=set)
    panes: set[str] = field(default_factory=set)


@dataclass
class _Known:
    """What one report or one deletion decides from."""

    root: Path
    rows: list[_Row]
    index: _Index
    records: _Records
    certain: bool  # every folder and transcript, and the list of projects, was read


def _rows(folders: list[_Folder], index: _Index, records: _Records) -> list[_Row]:
    encoded: dict[str, list[str]] = {}
    for workspace in [*records.workspaces, *records.missing]:
        encoded.setdefault(encode_claude_cwd(workspace), []).append(workspace)
    rows: dict[str, _Row] = {}
    for folder in folders:
        sessions = set(index.sessions.get(folder.key, ()))
        if folder.top != SHORT_DIR and folder.known_shape:
            sessions.add(folder.name)
        bound = [records.by_session.get(s, set()) & records.panes.keys() for s in sessions]
        panes = {p for s in sessions for p in records.by_session.get(s, ())}
        if folder.known_shape and bound and all(bound):
            pane_id = max(set().union(*bound), key=lambda p: (records.panes[p].at, p))
            pane = records.panes[pane_id]
            row = rows.setdefault(
                ROW_PREFIX + pane_id, _Row(ROW_PREFIX + pane_id, pane.workspace, pane.name)
            )
        else:
            dirs = {index.project_dirs.get(s, "") for s in sessions} or {folder.top}
            matches = encoded.get(dirs.pop(), []) if len(dirs) == 1 else []
            project = matches[0] if len(matches) == 1 else None
            row_id = f"other:{project or ''}"
            row = rows.setdefault(row_id, _Row(row_id, project, ""))
        row.folders.append(folder)
        row.sessions |= sessions
        row.panes |= panes
    return list(rows.values())


def _may_belong_to_unreadable(row: _Row, known: _Known) -> bool:
    """Whether a project that cannot be read could have one of these sessions on
    record: the transcript lies under its name (or that of a folder in it), or
    where the transcript lies is not known."""
    names = [encode_claude_cwd(w) for w in known.records.unreadable]
    dirs = [known.index.project_dirs.get(s) for s in row.sessions]
    return any(d is None or d == n or d.startswith(f"{n}-") for n in names for d in dirs)


def _claude_outside(row: _Row, known: _Known, live: _Live, used: _InUse) -> bool:
    """Whether a Claude Code whose session Navide does not know works where one
    of these sessions does; it can have picked the session up without naming it."""
    bound = set().union(*known.records.by_session.values())
    dirs = {known.index.project_dirs.get(s) for s in row.sessions}
    for pid, cwd in used.claude.items():
        if live.claude_pids.get(pid) in bound:
            continue
        if cwd is None or encode_claude_cwd(cwd) in dirs:
            return True
        # One folder can be named with composed or with separate accents.
        cwd = unicodedata.normalize("NFC", cwd)
        if encode_claude_cwd(cwd) in dirs or (
            row.project and Path(cwd).is_relative_to(unicodedata.normalize("NFC", row.project))
        ):
            return True
    return False


def _written_since_closed(row: _Row, known: _Known, trees: Iterable[_Tree]) -> bool:
    """Whether a session or its folder was written to after its last pane closed
    (or it is not known when that was): someone went on elsewhere."""
    closed = [p.closed_at for p in _panes_of(row, known)]
    if None in closed:
        return True
    last = max([known.index.written.get(s, 0.0) for s in row.sessions] + [t.last_used for t in trees], default=0.0)
    return last > max((c for c in closed if c is not None), default=0.0) + CLOSING_SECONDS


def _pane_state(row: _Row, known: _Known, live: _Live, used: _InUse | None, trees: list[_Tree]) -> str:
    """``closed`` only when every pane of every session is on record as closed."""
    if row.sessions & live.sessions:
        return IN_USE
    if row.panes & live.panes or any(p.open and not p.closed for p in _panes_of(row, known)):
        return IN_USE
    if used is not None and (row.sessions & used.sessions or any(f.key in used.folders for f in row.folders)):
        return IN_USE
    if used is None or not known.certain or not row.id.startswith(ROW_PREFIX):
        return UNKNOWN
    panes = [known.records.panes.get(p) for p in row.panes]
    if not panes or not all(p is not None and p.closed and not p.open for p in panes):
        return UNKNOWN
    if (
        _may_belong_to_unreadable(row, known)
        or _claude_outside(row, known, live, used)
        or _written_since_closed(row, known, trees)
    ):
        return UNKNOWN
    return CLOSED


def _panes_of(row: _Row, known: _Known) -> list[_Pane]:
    return [known.records.panes[p] for p in row.panes if p in known.records.panes]


def _know(root: Path, workspace_paths: list[str], db: Database, bindings: dict[str, set[str]]) -> _Known:
    folders, listed = _list_folders(root)
    born = [f.born for f in folders]
    oldest = min((b for b in born if b is not None), default=None) if None not in born else None
    index = _update_index(db, _transcript_roots(), oldest, _Pace(INDEX_SECONDS))
    records = _read_records(workspace_paths, bindings)
    certain = listed and index.complete and records.complete
    return _Known(root, _rows(folders, index, records), index, records, certain)


async def _load(root: Path, workspace_paths: list[str]) -> _Known:
    from . import app

    return await asyncio.to_thread(
        _know, root, workspace_paths, app.database, app.pane_account_history.session_bindings()
    )


# ── public API ──────────────────────────────────────────────────────────────

_busy = asyncio.Lock()
#: The folder being deleted. A closed window cancels its cleanup and frees
#: ``_busy``, but not the thread that deletes, so the next one waits for it.
_deletion: asyncio.Future[None] | None = None
#: Folder key -> its last measurement, so a report that runs out of time goes on
#: with the folders it has not measured yet. Memory only.
_trees: dict[str, _Tree] = {}


def _measure(root: Path, folders: list[_Folder]) -> None:
    current = {f.key: f for f in folders}
    for key in [k for k, t in _trees.items() if k not in current or current[k].ident != t.ident]:
        del _trees[key]

    def last(folder: _Folder) -> float:
        tree = _trees.get(folder.key)
        return tree.measured if tree is not None else 0.0

    pace = _Pace(WALK_SECONDS)
    for folder in sorted(folders, key=last):
        if not pace.ok():
            break
        tree = _walk(root / folder.top / folder.name, folder.ident, pace)
        before = _trees.get(folder.key)
        if tree.complete or before is None or not before.complete:
            _trees[folder.key] = tree


async def scan(workspace_paths: list[str]) -> dict[str, Any]:
    """The report: projects with their panes, and what no project claims."""
    root = await asyncio.to_thread(temp_root)
    # Without lsof nobody can tell what is in use, so nothing is offered.
    can_judge = hasattr(os, "getuid") and _has_lsof()
    if root is None:
        return {
            "totalBytes": 0, "pending": False, "projects": [], "unassigned": None,
            "unsupported": not hasattr(os, "getuid"),
        }
    async with _busy:
        if _deletion is not None and not _deletion.done():
            await asyncio.wait([_deletion])
        known = await _load(root, workspace_paths)
        await asyncio.to_thread(_measure, root, [f for r in known.rows for f in r.folders])
        used = await asyncio.to_thread(_probe_commands, root) if can_judge else None
        live = _live()
        deadline = time.monotonic() + GIT_SECONDS
        projects: dict[str, dict[str, Any]] = {}
        unassigned: dict[str, Any] | None = None
        pending = not known.certain
        for row in known.rows:
            trees = [_trees.get(f.key) for f in row.folders]
            measured = [t for t in trees if t is not None]
            complete = len(measured) == len(trees) and all(t.complete for t in measured)
            pending = pending or not complete
            if complete and not any(t.files for t in measured):
                continue  # nothing in it
            state = _pane_state(row, known, live, used, measured)
            if state == CLOSED:
                state = _worst(
                    [await _work_state(t, root / f.key, deadline) for t, f in zip(measured, row.folders)]
                    if complete else [UNKNOWN]
                )
            payload = {
                "id": row.id,
                "kind": "pane" if row.id.startswith(ROW_PREFIX) else "other",
                "name": row.name,
                "status": state,
                "cleanable": state == CLOSED,
                "bytes": sum(t.bytes for t in measured),
                "fileCount": sum(t.files for t in measured),
                "folderCount": len(row.folders),
                "lastUsedAt": int(max((t.last_used for t in measured), default=0) * 1000),
                "complete": complete,
                "paths": [str(root / f.key) for f in row.folders[: storage_service.MAX_REPORTED_PATHS]],
            }
            if row.project is None:
                unassigned = payload
                continue
            project = projects.setdefault(
                row.project,
                {
                    "path": row.project,
                    "name": os.path.basename(row.project) or row.project,
                    "missing": row.project in known.records.missing,
                    "rows": [],
                },
            )
            project["rows"].append(payload)
    for project in projects.values():
        rows = project["rows"]
        project["bytes"] = sum(r["bytes"] for r in rows)
        project["fileCount"] = sum(r["fileCount"] for r in rows)
    return {
        "totalBytes": sum(p["bytes"] for p in projects.values()) + (unassigned or {}).get("bytes", 0),
        "pending": pending,
        "projects": list(projects.values()),
        "unassigned": unassigned,
        "unsupported": not can_judge,
    }


def _raise(err: OSError) -> None:
    raise err


def _open_dir(name: str, parent: int | None = None) -> int:
    return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)


def _delete_folder(root: Path, folder: _Folder) -> None:
    """Delete ``<root>/<top>/<name>``, reached one real folder at a time, and
    only while it is still the folder that was checked."""
    if not folder.known_shape or root != temp_root() or not shutil.rmtree.avoids_symlink_attacks:
        raise RefusedError(f"not a temporary folder of a pane: {folder.key}")
    root_fd = _open_dir(str(root))
    try:
        top_fd = _open_dir(folder.top, root_fd)
        try:
            try:
                checked = _open_dir(folder.name, top_fd)
            except OSError as err:
                raise RefusedError(f"changed since it was checked: {folder.key}") from err
            try:
                st = os.fstat(checked)
                if (st.st_dev, st.st_ino) != folder.ident:
                    raise RefusedError(f"changed since it was checked: {folder.key}")
                # Read-only folders (a Go module cache) would stop it half way.
                for _, _, _, fd in os.fwalk(".", onerror=_raise, dir_fd=checked):
                    mode = stat.S_IMODE(os.fstat(fd).st_mode)
                    if mode & 0o700 != 0o700:
                        os.fchmod(fd, mode | 0o700)
            finally:
                os.close(checked)
            shutil.rmtree(folder.name, dir_fd=top_fd)
        finally:
            os.close(top_fd)
    finally:
        os.close(root_fd)


def _result(row_id: str, reason: str | None, freed: int = 0, removed: int = 0) -> dict[str, Any]:
    """``reason`` is None, one of the states above, ``outOfTime`` or ``failed``."""
    return {
        "itemId": row_id, "ok": reason is None, "freedBytes": freed, "removedCount": removed, "error": reason,
    }


async def _clean_row(
    row_id: str, workspace_paths: list[str], deadline: float, root: Path | None, used: _InUse | None
) -> dict[str, Any]:
    """``used`` is what the whole batch saw running before its first deletion."""
    global _deletion
    if root is None or used is None or time.monotonic() > deadline:
        return _result(row_id, UNKNOWN)

    known = await _load(root, workspace_paths)
    row = next((r for r in known.rows if r.id == row_id and row_id.startswith(ROW_PREFIX)), None)
    if row is None:
        return _result(row_id, UNKNOWN)

    async def look(folder: _Folder) -> tuple[_Tree, str]:
        path = root / folder.key
        tree = await asyncio.to_thread(_walk, path, folder.ident, _Pace(deadline - time.monotonic()))
        return tree, await _work_state(tree, path, deadline)

    # All of them first: one that has to stay keeps the whole row.
    trees: dict[_Folder, _Tree] = {}
    for folder in row.folders:
        trees[folder], state = await look(folder)
        if state != CLOSED:
            return _result(row_id, state)
    state = _pane_state(row, known, _live(), used, list(trees.values()))
    if state != CLOSED:
        return _result(row_id, state)

    freed = removed = 0
    for folder in list(trees):
        # That can have taken minutes, and so can deleting the folder before this
        # one, so everything is looked at anew for each. The processes come late,
        # because reading what is new in the transcripts can take a while; the
        # records once more after them, for a pane that has just opened.
        trees[folder], state = await look(folder)
        tree = trees[folder]
        if state != CLOSED:
            return _result(row_id, state, freed, removed)
        await _load(root, workspace_paths)
        used = await asyncio.to_thread(_probe, root, folder)
        known = await _load(root, workspace_paths)
        # By folder: a session opened in a new pane gives the row another id.
        row = next((r for r in known.rows if folder in r.folders), None)
        state = _pane_state(row, known, _live(), used, list(trees.values())) if row else UNKNOWN
        if state == CLOSED and row and row.id != row_id:
            state = UNKNOWN
        if state != CLOSED:
            return _result(row_id, state, freed, removed)
        try:
            _deletion = asyncio.ensure_future(asyncio.to_thread(_delete_folder, root, folder))
            await asyncio.shield(_deletion)
        except (OSError, RefusedError) as err:
            log.warning("pane temp folder %s not deleted: %s", folder.key, err)
            left = await asyncio.to_thread(_walk, root / folder.key, folder.ident, _Pace(WALK_SECONDS))
            if left.complete:
                freed += max(0, tree.bytes - left.bytes)
                removed += max(0, tree.files - left.files)
            return _result(row_id, "failed", freed, removed)
        _trees.pop(folder.key, None)
        freed += tree.bytes
        removed += tree.files
    return _result(row_id, None, freed, removed)


async def clean(row_ids: list[str], workspace_paths: list[str]) -> dict[str, Any]:
    """Delete the named rows, each checked from scratch. A refusal is a result,
    so one row never stops the others."""
    deadline = time.monotonic() + CLEAN_SECONDS
    async with _busy:
        if _deletion is not None and not _deletion.done():
            await asyncio.wait([_deletion])
        root = await asyncio.to_thread(temp_root)
        used = await asyncio.to_thread(_probe, root) if root else None
        results = []
        for row_id in dict.fromkeys(row_ids):
            result = await _clean_row(row_id, workspace_paths, deadline, root, used)
            if result["error"] == UNKNOWN and time.monotonic() > deadline:
                result["error"] = "outOfTime"
            results.append(result)
    return {"totalFreedBytes": sum(r["freedBytes"] for r in results), "results": results}
