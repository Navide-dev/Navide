"""Filesystem watcher that fires `git.changed` when a repo's working tree or
`.git` state changes on disk — the same model VS Code / Cursor use for their
Source Control panel (event-driven, not fixed-interval polling).

Design (mirrors LogWatcher):

    GitWatcher.start(loop)
        └─ observer (watchdog Observer)
    GitWatcher.watch(ws_path)
        └─ schedule a per-root handler (recursive) on each repo root

A change anywhere in the working tree, or in the first-level git-state files
under `.git/` (index, HEAD, refs, MERGE_HEAD, …), marks that workspace dirty.
A short debounce coalesces bursts (e.g. a build writing many files, or `git
checkout` touching thousands) into a single `on_change(ws_path, paths)`
call, `paths` being the workspace-relative files the window touched.

Noise is filtered in the handler in two layers: a fixed list of build and
dependency dirs (node_modules, .venv, dist, …) plus git-internal churn
(.git/objects, .git/logs, *.lock), and then the workspace's own `.gitignore`
rules — matching VS Code's behaviour, which ignores `index.lock` and only
reacts to the first level of `.git`.

The fixed list stays underneath the .gitignore layer rather than being replaced
by it. It has to: a path git ignores is certainly uninteresting, but the
converse does not hold. Plenty of real projects never ignore `build/` or
`.venv/` (this repo is one — `build/` sits untracked and unignored), and a
workspace need not be a git repo at all. So the list is the floor and
.gitignore only ever adds to it; nothing that is filtered today stops being
filtered.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from collections.abc import Awaitable, Callable
from pathlib import Path

from watchdog.events import (
    EVENT_TYPE_CREATED,
    EVENT_TYPE_DELETED,
    EVENT_TYPE_MODIFIED,
    EVENT_TYPE_MOVED,
    FileSystemEvent,
    FileSystemEventHandler,
)
from watchdog.observers import Observer

from . import osplat
from .fs_observer import make_observer
from .gitignore import GitIgnore

log = logging.getLogger("agent_team_backend.git_watcher")

ChangeSink = Callable[[str], Awaitable[None]]
# Same debounce, one extra argument: the workspace-relative paths that made the
# window dirty, each with the watchdog event type that touched it.
PathChangeSink = Callable[[str, list[tuple[str, str]]], Awaitable[None]]

# Working-tree path segments that should never trigger a git refresh. These are
# build artefacts / dependency trees that aren't tracked but churn constantly.
_IGNORE_SEGMENTS = frozenset({
    "node_modules", ".venv", "venv", "__pycache__", "dist", "build", "out",
    "target", ".next", ".nuxt", ".turbo", ".cache", ".mypy_cache",
    ".pytest_cache", ".ruff_cache", ".idea", ".gradle",
    # Our own run artifacts: pipeline panes stream agent output into
    # .agent-team/runs/.../*.log continuously. Kept here rather than left to
    # the .gitignore layer because the plans channel depends on this filter
    # dropping .agent-team wholesale (see `on_any_event`), and because a
    # workspace may not be a git repo at all.
    ".agent-team",
})

# First-level entries under `.git/` that are pure internal churn — reacting to
# them would fire on every object write / reflog append with no UI-visible
# effect. Everything else at the first level (index, HEAD, refs, MERGE_HEAD,
# ORIG_HEAD, FETCH_HEAD, packed-refs …) is meaningful git state.
_IGNORE_GIT_FIRST_LEVEL = frozenset({"objects", "logs", "hooks", "lfs"})

# Sub-dirs of a Laravel storage/ dir that churn on every HTTP request via
# file-based session/cache drivers — same fan-out problem as .agent-team
# above. Scoped narrowly (not a bare "storage" entry in _IGNORE_SEGMENTS) so a
# tracked storage/ dir in a non-Laravel project (e.g. Rails Active Storage)
# still reports changes normally.
_IGNORE_STORAGE_SUBDIRS = frozenset({"framework", "logs"})

# Directories that are noise only outside a repository: a home-directory
# workspace sees every write the OS, browsers and tools make under AppData,
# Library and the dot-dirs (.cache, .config, .npm …), and in its dot-files
# (.zsh_history, .DS_Store), and each became a git.changed. Discovery already skips them (git_service, `d.startswith(".")`).
# Inside a repository they are content — a repo's own .github/ or a Unity
# project's Library/ — so they are dropped only above the first repo root.
_OUTSIDE_REPO_NOISE = frozenset({"AppData", "Library"})

# The watchdog event types that mean something on disk changed. `closed`
# (close after write) is left out: it always follows a `modified` for the same
# write, and inotify queues a directory `modified` beside it.
_CHANGE_EVENT_TYPES = frozenset({
    EVENT_TYPE_CREATED, EVENT_TYPE_DELETED, EVENT_TYPE_MODIFIED, EVENT_TYPE_MOVED,
})

# Windows reports a last-access or attribute change as `modified`: watchdog
# asks ReadDirectoryChangesW for both. Git reading a repo's .git files to
# answer a status therefore came back as a change to that repo, and every Git
# pane read status again — ~1078 git processes a minute under a home-folder
# workspace on Windows, none on Linux (inotify's reads are not `modified`).
# There a `modified` whose size and mtime did not move is dropped. NTFS keeps
# mtime to 100 ns, so a real write always moves it; other platforms keep every
# event, since a coarse mtime (HFS+, FAT) could hide a second same-size write.
_SKIP_UNCHANGED_MODIFIED = osplat.watch_reports_touch_as_modified
# Bound on the per-handler (mtime, size) memo; cleared, not evicted, past it.
_MAX_STAMPS = 8192

# Directories monitored for plan and report documents.
PLAN_DOC_DIRS = frozenset({
    (".agent-team", "plans"),
    (".agent-team", "reports"),
    (".claude", "loop-reports"),
    (".claude", "plans"),
    (".cursor", "plans"),
    ("docs", "plans"),
    ("docs", "reports"),
})


class _RepoHandler(FileSystemEventHandler):
    """watchdog handler bound to one repo root. Filters noise, then bridges
    meaningful events to the asyncio loop as a 'this workspace is dirty' signal."""

    def __init__(
        self,
        root: Path,
        ws_path: str,
        on_dirty: Callable[[str, list[tuple[str, str]]], None],
        on_plans_dirty: Callable[[str], None] | None = None,
        ignores: GitIgnore | None = None,
    ) -> None:
        super().__init__()
        self._root = root
        self._ws_path = ws_path
        self._on_dirty = on_dirty
        self._on_plans_dirty = on_plans_dirty
        self._ignores = ignores
        # ws_path -> (path below this root, handler) for workspaces nested in
        # this one: they share this handler's observer schedule instead of
        # adding a second recursive watch over the same tree.
        self._nested: dict[str, tuple[tuple[str, ...], _RepoHandler]] = {}
        # path -> (mtime_ns, size) at its last `modified`, for
        # _SKIP_UNCHANGED_MODIFIED. Only the observer's dispatch thread uses it.
        self._stamps: dict[str, tuple[int, int]] = {}

    def on_any_event(self, event: FileSystemEvent) -> None:
        # Only react to actual create/delete/modify/move. An allowlist, not a
        # list of what to skip: on Linux, inotify also reports reads (`opened`,
        # `closed_no_write`), and reading .gitignore to judge one of those
        # produced two more, so the handler fed itself and the queue grew with
        # every file any process read (#622). A type added by a later watchdog
        # must not reopen that.
        if event.event_type not in _CHANGE_EVENT_TYPES:
            return
        src = str(event.src_path)
        if (
            _SKIP_UNCHANGED_MODIFIED
            and event.event_type == EVENT_TYPE_MODIFIED
            and not self._stamp_moved(src)
        ):
            return
        dest = str(event.dest_path) if getattr(event, "dest_path", "") else ""
        # Editing an ignore file changes the answer for every path beneath it,
        # so its cached rules go before this event is judged — otherwise the
        # first write after someone ignores a directory is still let through,
        # and so is every write until something else evicted the entry.
        # Resolved once and passed down: `Path.resolve()` walks the path on
        # disk, and the ignore-rule, plan-document, relevance and changed-path
        # checks all need it. Resolving in each multiplied the syscalls this
        # handler makes per event on watchdog's single dispatch thread.
        src_parts = self._parts(src)
        dest_parts = self._parts(dest) if dest else ()
        self._judge(event, src_parts, dest_parts)
        for prefix, nested in list(self._nested.values()):
            n = len(prefix)
            nested_src = src_parts[n:] if src_parts[:n] == prefix else ()
            nested_dest = dest_parts[n:] if dest_parts[:n] == prefix else ()
            if nested_src or nested_dest:
                nested._judge(event, nested_src, nested_dest)

    def _stamp_moved(self, src: str) -> bool:
        """True unless `src` has the size and mtime it had at its last
        `modified` — the first one seen, and a file that cannot be stat'ed,
        count as moved."""
        try:
            st = os.stat(src)
        except OSError:
            self._stamps.pop(src, None)
            return True
        stamp = (st.st_mtime_ns, st.st_size)
        if self._stamps.get(src) == stamp:
            return False
        if len(self._stamps) >= _MAX_STAMPS:
            self._stamps.clear()
        self._stamps[src] = stamp
        return True

    def _judge(
        self,
        event: FileSystemEvent,
        src_parts: tuple[str, ...],
        dest_parts: tuple[str, ...],
    ) -> None:
        """Judge one event whose paths are already relative to this root."""
        dest = bool(dest_parts)
        self._refresh_ignore_rules(src_parts)
        if dest_parts:
            self._refresh_ignore_rules(dest_parts)
        # Plan documents live under .agent-team/, which the git filter ignores
        # wholesale — check them on a separate channel before that filter.
        if self._on_plans_dirty is not None and (
            self._is_plan_doc(src_parts) or (dest and self._is_plan_doc(dest_parts))
        ):
            self._on_plans_dirty(self._ws_path)
        src_ok = self._is_relevant(src_parts, event.is_directory)
        dest_ok = bool(dest) and self._is_relevant(dest_parts, event.is_directory)
        if src_ok or dest_ok:
            self._on_dirty(
                self._ws_path,
                self._changed_paths(event, src_parts, dest_parts, src_ok, dest_ok),
            )

    def _changed_paths(
        self,
        event: FileSystemEvent,
        src: str | tuple[str, ...],
        dest: str | tuple[str, ...],
        src_ok: bool,
        dest_ok: bool,
    ) -> list[tuple[str, str]]:
        """The (workspace-relative path, change) pairs this event contributes.

        A move is the only event naming two files — the old path is gone and
        the new one has appeared — so it splits into a deleted and a created
        entry; every other type maps to itself. Directory events carry no pair
        at all: they still mark the workspace dirty (the git refresh must fire
        exactly as before), they are just not file changes worth recording.
        """
        if event.is_directory:
            return []
        if event.event_type == "moved":
            pairs = []
            if src_ok:
                pairs.append((src, "deleted"))
            if dest_ok:
                pairs.append((dest, "created"))
        elif src_ok:
            pairs = [(src, str(event.event_type))]
        else:
            pairs = []
        out: list[tuple[str, str]] = []
        for path, change in pairs:
            rel = self._rel(path)
            if rel:
                out.append((rel, change))
        return out

    def _rel(self, src: str | tuple[str, ...]) -> str:
        """`src` as a path relative to the repo root, or "" if it is outside.

        Posix form: it goes on the wire as a preview `rel_path`, which the
        other writers (`preview.record`, the transcript ingest) already emit
        with forward slashes, and the renderer matches on the string."""
        # Accepts the `parts` tuple `on_any_event` already resolved, or a raw path.
        parts = src if isinstance(src, tuple) else self._parts(src)
        return "/".join(parts)

    def _is_plan_doc(self, src: str | tuple[str, ...]) -> bool:
        """True for a user-facing plan or report document (HTML or markdown) directly
        under one of the supported plan/report directories — infra files (`_` prefix),
        hidden files and `.history/` snapshots are excluded, so snapshot writes
        triggered by a plans event can never re-trigger it.

        The directory may sit at any depth: a nested plan root (a repository
        below the workspace) is listed by `plan_index`, so its documents have to
        push `plans.changed` too, or the list silently stops refreshing for them.
        Noise segments are still pruned — a plan-shaped path inside
        `node_modules` is a dependency's document, not the user's."""
        # Accepts the `parts` tuple `on_any_event` already resolved, or a raw path.
        parts = src if isinstance(src, tuple) else self._parts(src)
        if len(parts) < 3:
            return False
        if (parts[-3], parts[-2]) not in PLAN_DOC_DIRS:
            return False
        # `.agent-team` is itself an ignored segment (run-log churn), so the
        # prefix check stops before the plan directory's own two segments.
        if any(seg in _IGNORE_SEGMENTS for seg in parts[:-3]):
            return False
        name = parts[-1]
        return name.endswith((".html", ".plan.md", ".md")) and not name.startswith(("_", "."))

    def _refresh_ignore_rules(self, parts: tuple[str, ...]) -> None:
        """Drop the cached rules for a directory whose ignore file just changed."""
        if self._ignores is None or not parts:
            return
        if parts[-1] == "exclude":
            # Only this repo's own `.git/info/exclude` — matched exactly, so a
            # submodule's copy (which is never read, since only the root's is)
            # does not evict the root's rules for nothing.
            if parts == (".git", "info", "exclude"):
                self._ignores.invalidate(())
            return
        if parts[-1] == ".gitignore":
            self._ignores.invalidate(parts[:-1])

    def _parts(self, src: str) -> tuple[str, ...]:
        """`src` relative to the repo root, as parts, or () if it is outside."""
        try:
            return Path(src).resolve().relative_to(self._root).parts
        except (ValueError, OSError):
            return ()

    def _is_relevant(self, src: str | tuple[str, ...], is_dir: bool = False) -> bool:
        # Accepts an already-resolved `parts` tuple from `on_any_event`, or a
        # raw path (tests, and any future caller that has only the string).
        parts = src if isinstance(src, tuple) else self._parts(src)
        if not parts:
            return False
        name = parts[-1]
        if name.endswith(".lock"):
            return False  # index.lock, ref locks — transient, ignore.
        if self._is_outside_repo_noise(parts):
            return False
        if ".git" in parts:
            gi = parts.index(".git")
            sub = parts[gi + 1:]
            if not sub:
                return False
            return sub[0] not in _IGNORE_GIT_FIRST_LEVEL
        if "storage" in parts:
            si = parts.index("storage")
            sub = parts[si + 1:]
            if sub and sub[0] in _IGNORE_STORAGE_SUBDIRS:
                return False
        # Working tree: drop anything under a known build/dependency dir …
        if any(seg in _IGNORE_SEGMENTS for seg in parts):
            return False
        # … then anything the workspace itself ignores. This is what catches
        # the dirs the fixed list misses because it compares whole segments:
        # `dist-release`, `dist-local`, `dist-plugins` are not `dist`, so a
        # packaging run used to fire a refresh per file written.
        if self._ignores is not None and self._ignores.ignored(parts, is_dir):
            return False
        return True

    def _is_outside_repo_noise(self, parts: tuple[str, ...]) -> bool:
        """True when a segment of *parts* is AppData, Library or starts with a
        dot (a dot-dir or dot-file, other than .git) and no repository root
        lies at or above it.

        Only paths that contain such a segment pay for the `.git` stats."""
        stop = parts.index(".git") if ".git" in parts else len(parts)
        for i, seg in enumerate(parts[:stop]):
            if seg.startswith(".") or seg in _OUTSIDE_REPO_NOISE:
                return not any(
                    (self._root.joinpath(*parts[:j]) / ".git").exists() for j in range(i + 1)
                )
        return False


class GitWatcher:
    """One Observer, many repos. Lazily `watch()` a workspace the first time the
    GitPane looks at it; debounced `on_change(ws_path, paths)` fires on disk changes."""

    def __init__(
        self,
        on_change: PathChangeSink,
        *,
        on_plans_change: ChangeSink | None = None,
        debounce_s: float = 0.4,
        max_wait_s: float = 2.0,
    ) -> None:
        self._on_change = on_change
        self._on_plans_change = on_plans_change
        self._debounce_s = debounce_s
        # Ceiling on how long one window may stay open. Every event re-arms the
        # debounce, so a writer that never pauses for a whole debounce (a test
        # run generating output) would otherwise hold the window open forever
        # and pile every path it writes into _dirty_paths.
        self._max_wait_s = max_wait_s
        self._loop: asyncio.AbstractEventLoop | None = None
        self._observer: Observer | None = None
        self._roots: dict[str, Path] = {}  # ws_path -> resolved root
        # ws_path -> handler, for every watched workspace
        self._handlers: dict[str, _RepoHandler] = {}
        # ws_path -> observer watch, only for workspaces with their own
        # schedule; the rest ride on a watched ancestor (see `watch`).
        self._watches: dict[str, object] = {}
        self._pending: dict[str, asyncio.TimerHandle] = {}
        # ws_path -> the (rel_path, event_type) pairs seen in the open window
        self._dirty_paths: dict[str, set[tuple[str, str]]] = {}
        # ws_path -> loop time the open window started
        self._window_started: dict[str, float] = {}
        # Running change sinks, held so they are not collected mid-flight and
        # so their failures reach the log.
        self._change_tasks: set[asyncio.Task] = set()
        self._pending_plans: dict[str, asyncio.TimerHandle] = {}
        # Dirty marks from the observer thread waiting for the loop: ws_path ->
        # the pairs those events touched. One drain is queued per burst, not
        # one loop callback per event.
        self._inbox: dict[str, list[tuple[str, str]]] = {}
        self._inbox_lock = threading.Lock()
        self._drain_queued = False
        self._started = False
        # git.status calls watch() from worker threads (asyncio.to_thread), and
        # a window's panes ask together: unguarded, each passed the "already
        # watched" check and scheduled its own recursive watch on the same root.
        self._watch_lock = threading.Lock()

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        self._loop = asyncio.get_event_loop()
        # A drain queued on a loop that closed before running it would leave
        # the flag set, and a restarted watcher would then never drain again.
        with self._inbox_lock:
            self._inbox = {}
            self._drain_queued = False
        self._observer = make_observer()
        self._observer.start()
        log.info("GitWatcher started (debounce %.0fms)", self._debounce_s * 1000)

    def stop(self) -> None:
        if not self._started:
            return
        self._started = False
        for th in self._pending.values():
            th.cancel()
        self._pending.clear()
        self._dirty_paths.clear()
        self._window_started.clear()
        for th in self._pending_plans.values():
            th.cancel()
        self._pending_plans.clear()
        if self._observer:
            self._observer.stop()
            try:
                self._observer.join(timeout=2.0)
            except Exception:  # noqa: BLE001
                pass
        log.info("GitWatcher stopped")

    def watch(self, ws_path: str) -> None:
        """Register a workspace to watch. Idempotent; safe to call on every
        git.status. No-op until start() has run."""
        with self._watch_lock:
            self._watch_locked(ws_path)

    def _watch_locked(self, ws_path: str) -> None:
        if not self._started or self._observer is None or not ws_path:
            return
        if ws_path in self._roots:
            return
        try:
            root = Path(ws_path).resolve(strict=True)
        except OSError:
            return
        if not root.is_dir():
            return
        handler = _RepoHandler(
            root,
            ws_path,
            self._mark_dirty_threadsafe,
            self._mark_plans_dirty_threadsafe if self._on_plans_change else None,
            GitIgnore(root),
        )
        # A workspace inside an already-watched one (a repo under a home
        # directory workspace, registered again by its badge's git.status)
        # shares that schedule: one recursive watch per tree, not one per repo.
        for top_ws, watch in self._watches.items():
            top_root = self._roots[top_ws]
            if root == top_root or top_root in root.parents:
                prefix = root.relative_to(top_root).parts
                self._handlers[top_ws]._nested[ws_path] = (prefix, handler)
                self._roots[ws_path] = root
                self._handlers[ws_path] = handler
                log.info("GitWatcher watching %s (via %s)", root, top_root)
                return
        try:
            watch = self._observer.schedule(handler, str(root), recursive=True)
        except Exception as err:  # noqa: BLE001
            log.warning("GitWatcher schedule on %s failed: %s", root, err)
            return
        self._roots[ws_path] = root
        self._handlers[ws_path] = handler
        self._watches[ws_path] = watch
        # Watched descendants move under this schedule, so a write below them
        # is not seen by two recursive watches. Their own nested workspaces
        # move along, re-based on this root.
        for low_ws in [ws for ws in self._watches if ws != ws_path]:
            low_root = self._roots[low_ws]
            if root not in low_root.parents:
                continue
            low = self._handlers[low_ws]
            moved = {low_ws: ((), low), **low._nested}
            low._nested = {}
            base = low_root.relative_to(root).parts
            for ws, (prefix, h) in moved.items():
                handler._nested[ws] = (base + prefix, h)
            try:
                self._observer.unschedule(self._watches.pop(low_ws))
            except Exception as err:  # noqa: BLE001
                log.warning("GitWatcher unschedule on %s failed: %s", low_root, err)
        log.info("GitWatcher watching %s", root)

    # ───────────────────────── debounce (loop thread) ─────────────────────

    def _mark_dirty_threadsafe(
        self, ws_path: str, paths: list[tuple[str, str]]
    ) -> None:
        """Called from the watchdog observer thread → hop to the loop thread.

        Coalesced: a burst (a checkout, a build) used to queue one loop
        callback per event, each cancelling and re-arming the debounce timer.
        Now the marks collect here and the loop is woken once per burst."""
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        with self._inbox_lock:
            self._inbox.setdefault(ws_path, []).extend(paths)
            if self._drain_queued:
                return
            self._drain_queued = True
        try:
            loop.call_soon_threadsafe(self._drain_inbox)
        except RuntimeError:
            # Loop closed mid-flight.
            with self._inbox_lock:
                self._drain_queued = False

    def _drain_inbox(self) -> None:
        with self._inbox_lock:
            inbox, self._inbox = self._inbox, {}
            self._drain_queued = False
        for ws_path, paths in inbox.items():
            self._schedule_fire(ws_path, paths)

    def _schedule_fire(self, ws_path: str, paths: list[tuple[str, str]]) -> None:
        loop = self._loop
        if loop is None:
            return
        if paths:
            self._dirty_paths.setdefault(ws_path, set()).update(paths)
        existing = self._pending.get(ws_path)
        if existing is not None:
            existing.cancel()
        now = loop.time()
        started = self._window_started.setdefault(ws_path, now)
        delay = min(self._debounce_s, max(0.0, started + self._max_wait_s - now))
        self._pending[ws_path] = loop.call_later(delay, self._fire, ws_path)

    def _fire(self, ws_path: str) -> None:
        self._pending.pop(ws_path, None)
        self._window_started.pop(ws_path, None)
        paths = sorted(self._dirty_paths.pop(ws_path, set()))
        task = asyncio.create_task(self._on_change(ws_path, paths))
        self._change_tasks.add(task)
        task.add_done_callback(self._change_done)

    def _change_done(self, task: asyncio.Task) -> None:
        self._change_tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.warning("handling a workspace change failed: %s", task.exception())

    # ─────────────────── plans channel (same debounce model) ──────────────

    def _mark_plans_dirty_threadsafe(self, ws_path: str) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(self._schedule_fire_plans, ws_path)
        except RuntimeError:
            pass  # loop closed mid-flight

    def _schedule_fire_plans(self, ws_path: str) -> None:
        loop = self._loop
        if loop is None:
            return
        existing = self._pending_plans.get(ws_path)
        if existing is not None:
            existing.cancel()
        self._pending_plans[ws_path] = loop.call_later(
            self._debounce_s, self._fire_plans, ws_path
        )

    def _fire_plans(self, ws_path: str) -> None:
        self._pending_plans.pop(ws_path, None)
        if self._on_plans_change is not None:
            asyncio.create_task(self._on_plans_change(ws_path))
