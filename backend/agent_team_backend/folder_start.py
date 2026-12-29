"""Asking the user before an AI CLI is first started in a folder.

Navide asks before the first start in a folder: a card (``change_gate``, kind
``folder.start``) names the folder and what it is known to carry, and the start
waits for the user's press. Every way a CLI is started in a folder goes through
``held``, right before its process is made: ``terminal.create``, ``acp.create``
and the AI review. A yes to a review holds for reviews only: the first pane is
still asked about. A yes to a pane holds for both.

A folder counts as used only once a CLI has started there. A yes holds only for
what its card showed: both are kept together, and until that first start no
other way in (another spelling, a folder inside it, its worktree, a relaunch)
takes the folder for a used one.

Not asked about: a folder already used on this machine (``workspace_memory``),
one a CLI was running in when Guard was switched on, an empty one, a linked Git
worktree of a used project whose settings are the project's own, and a plain folder inside a used Git project. ``ASK`` can narrow it to
folders that carry settings known here.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import functools
import hashlib
import logging
import os
import re
import stat
import threading
import time
from collections.abc import Awaitable, Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from itertools import islice
from pathlib import Path
from typing import Any, Literal

from . import change_gate, folder_settings, frozen_env
from .ipc import make_event
from .osplat import paths
from .workspace_memory import WorkspaceMemory, key_for

log = logging.getLogger("agent_team_backend.folder_start")

KIND = "folder.start"
#: The error a start that waits for the user is answered with.
HELD_CODE = "FOLDER_NEEDS_CONFIRM"
#: Broadcast when a folder's card is filed or answered: ``{path, state}``; with
#: state "guard-off" and no path when nothing has to wait any more.
CHANGED_EVENT = "folder_start.changed"
#: Broadcast when Guard's master switch was written: ``{enabled}``.
GUARD_EVENT = "guard.changed"
#: Whether the check follows Guard's master switch or always runs.
MODE: Literal["follow-guard", "always"] = "follow-guard"
#: What is asked about: every folder not used yet, or only one that carries
#: settings known here.
ASK: Literal["new-folder", "known-settings"] = "new-folder"
#: The card waits a day: a scheduled start can come while the user is away.
ASK_TTL_S = 24 * 60 * 60
#: A card nobody answered comes back in the window for as long as a pane waits;
#: a chat gets it again this many times at most.
CHAT_ASKS_AGAIN = 3
#: Whether a folder counts as used after a start nobody had to be asked about.
UNASKED_COUNTS = True
#: What a yes is for.
Purpose = Literal["pane", "review"]


@dataclass(frozen=True)
class _Names:
    """Names a CLI looks for: ``here`` in the folder and up to its repository's
    top folder, ``above`` in the folder and every folder above it."""

    here: tuple[str, ...] = ()
    above: tuple[str, ...] = ()


#: Per CLI. Claude's was measured on 2.1.339 (2026-12-24); the others are read
#: off their documentation or source, at every level. A CLI that is not listed
#: is asked about for any name in the table.
_NAMES: dict[str, _Names] = {
    "claude": _Names(here=(".claude",), above=(".mcp.json",)),
    "codex": _Names(above=(".codex", ".agents")),
    "grok": _Names(above=(".grok", ".agents", ".claude", ".cursor", ".mcp.json", ".envrc")),
    "aider": _Names(here=(".env", ".aider.conf.yml")),
    "opencode": _Names(above=("opencode.json", "opencode.jsonc", ".opencode")),
    "kilo": _Names(above=("kilo.json", "kilo.jsonc", ".kilo", ".kilocode",
                          "opencode.json", "opencode.jsonc", ".opencode")),
    "qwen": _Names(above=(".qwen", ".env")),
    "pi": _Names(above=(".pi", ".agents")),
    "droid": _Names(above=(".factory",)),
    "cursor": _Names(above=(".cursor",)),
}
#: CLIs whose places are not known for certain, and the folders some of them are
#: known to keep in a project. One of these is asked about for any name at all.
UNSURE = frozenset({"antigravity", "copilot", "devin", "goose", "hermes", "kimi", "kiro", "mcode", "muse", "openclaw"})
_MORE = (".gemini", ".github/copilot", ".copilot", ".devin", ".goose", ".goosehints", ".hermes", ".kimi",
         ".kimi-code", ".kiro", ".minimax", ".muse", ".openclaw")
_EVERY = _Names(
    here=tuple(dict.fromkeys(n for names in _NAMES.values() for n in names.here)),
    above=tuple(dict.fromkeys([*(n for names in _NAMES.values() for n in names.above), *_MORE])),
)

#: Files read for their content; past it an entry stands by its size and times.
_FILES_MAX = 5000
#: The same past this much content in all.
_READ_ALL_MAX = 64 * 1024 * 1024
#: Entries looked at in one settings folder, links followed; the rest is not.
_WALK_MAX = 20_000
#: What makes a folder inside a used one a project of its own.
_PROJECT = (".git", ".hg", ".svn", ".jj")
_READ_MAX = 1024 * 1024
_SMALL_MAX = 8192
#: How long the settings of a folder are read; what is left then stays unread.
_READ_S = 5.0
#: How long anything about a folder is waited for, a disk that does not answer
#: included. Past it the folder counts as one that could not be looked at.
_LOOK_S = 10.0


# --- off the event loop ------------------------------------------------------

#: Folders looked at at the same time. One given up on no longer counts.
_LOOKS_MAX = 4
#: The same look asked for within this long is the same look.
_SHARE_S = 1.0
#: So many folders side by side, or on one disk, that do not answer: the next one
#: there is not waited for. The same for this many in all.
_STUCK_NEAR, _STUCK_ALL = 2, 16
#: Folder -> what is being looked for in it, since when, and the look.
_running: dict[str, tuple[tuple[Any, ...], float, asyncio.Task[Any]]] = {}
#: Folder -> the look at it that has not come back.
_stuck: dict[str, asyncio.Future[Any]] = {}
_slots: tuple[asyncio.AbstractEventLoop, asyncio.Semaphore] | None = None
_OTHER_DISK = re.compile(r"/(?:Volumes|mnt)/[^/]+|/(?:run/)?media/[^/]+/[^/]+")


class Unread(Exception):
    """The folder did not answer in time, or has more to read than fits in it."""


async def _elsewhere(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Off the event loop, for what reads or writes the database alone."""
    return await asyncio.get_running_loop().run_in_executor(None, functools.partial(fn, *args, **kwargs))


def _disk(folder: str) -> str:
    """The disk a path names, by the path alone (asking could wait for it), or ''
    for the system's own."""
    drive = os.path.splitdrive(folder)[0].lower()
    if drive:
        return "" if drive == os.environ.get("SystemDrive", "c:").lower() else drive
    found = _OTHER_DISK.match(folder)
    return found[0] if found else ""


def _gave_up(folder: str, alone: bool = False) -> bool:
    """Whether the folder, or (not ``alone``) enough of those next to it, did not answer."""
    for known in [f for f, look in _stuck.items() if look.done()]:
        del _stuck[known]
    if alone:
        return folder in _stuck
    near = [f for f in _stuck if os.path.dirname(f) == os.path.dirname(folder) or _disk(f) == _disk(folder) != ""]
    return folder in _stuck or len(near) >= _STUCK_NEAR or len(_stuck) >= _STUCK_ALL


def _in_a_thread(call: Callable[[], Any]) -> asyncio.Future[Any]:
    """In one of its own: a folder that takes long to read, or never answers,
    holds nothing else up, nor the backend as it quits."""
    done: concurrent.futures.Future[Any] = concurrent.futures.Future()

    def run() -> None:
        try:
            result = call()
        except BaseException as err:  # noqa: BLE001 - told to whoever waits
            done.set_exception(err)
        else:
            done.set_result(result)

    threading.Thread(target=run, name="folder-look", daemon=True).start()
    return asyncio.wrap_future(done)


async def _look_once(folder: str, call: Callable[[], Any], alone: bool) -> Any:
    global _slots
    loop = asyncio.get_running_loop()
    if _slots is None or _slots[0] is not loop:
        _slots = (loop, asyncio.Semaphore(_LOOKS_MAX))
    slots, until = asyncio.Semaphore(1) if alone else _slots[1], time.monotonic() + _LOOK_S
    try:
        await asyncio.wait_for(slots.acquire(), _LOOK_S)
    except TimeoutError:
        raise Unread(folder) from None
    try:
        if _gave_up(folder, alone):
            raise Unread(folder)
        look = _in_a_thread(call)
        done, _ = await asyncio.wait({look}, timeout=max(0.0, until - time.monotonic()))
    finally:
        slots.release()
    if not done:
        look.add_done_callback(lambda f: f.cancelled() or f.exception())
        _stuck[folder] = look
        log.warning("a folder did not answer within %.0f s and could not be looked at", _LOOK_S)
        raise Unread(folder)
    return look.result()


async def _off_loop(folder: str, fn: Callable[..., Any], *args: Any, alone: bool = False) -> Any:
    """``fn(*args)``, which reads ``folder``. One at a time for a folder; starts
    that ask the same together share it. Raises ``Unread`` when it takes too long.
    ``alone``: whatever other folders do, this one is tried."""
    folder, what = os.path.abspath(folder), (fn, *args)
    until = time.monotonic() + _LOOK_S
    while True:
        if _gave_up(folder, alone):
            raise Unread(folder)
        other = _running.get(folder)
        if other is None:
            break
        asked, since, look = other
        shared = asked == what and time.monotonic() - since < _SHARE_S
        await asyncio.wait({look}, timeout=max(0.0, until - time.monotonic()))
        if not look.done():
            raise Unread(folder)
        if shared:
            return look.result()
    look = asyncio.ensure_future(_look_once(folder, functools.partial(fn, *args), alone))
    _running[folder] = (what, time.monotonic(), look)

    def over(done: asyncio.Task[Any]) -> None:
        if _running.get(folder, (None, 0, None))[2] is done:
            del _running[folder]
        if not done.cancelled():
            done.exception()

    look.add_done_callback(over)
    return await asyncio.shield(look)


# --- what a folder carries ---------------------------------------------------


def _upwards(folder: str) -> Iterator[str]:
    while True:
        yield folder
        parent = os.path.dirname(folder)
        if parent == folder:
            return
        folder = parent


def _there(path: str) -> bool:
    """Whether the file system has ``path``, a dangling link included. Asked of
    the disk, so a name in another case counts where the disk takes it for the
    same one. A folder that may not be looked into counts as having it."""
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except (OSError, ValueError):
        return True
    return True


def _read(path: Path) -> str:
    """One of Git's own small files."""
    if not path.is_file():
        raise ValueError(f"{path} is not a regular file")
    with path.open(encoding="utf-8", errors="replace") as fh:
        text = fh.read(_SMALL_MAX + 1)
    if len(text) > _SMALL_MAX:
        raise ValueError(f"{path} is longer than one of Git's own")
    return text.strip()


def _repository(folder: str) -> tuple[str, str]:
    """The top folder of the repository ``folder`` is in, and the main worktree
    when that one is linked to it (both sides name each other). Read off the
    files, without running Git."""
    top = next((d for d in _upwards(folder) if _there(os.path.join(d, ".git"))), "")
    if not top:
        return "", ""
    link = Path(top, ".git")
    try:
        if not link.is_file():
            return top, ""
        git_dir = Path(os.path.realpath(os.path.join(top, _read(link).partition("gitdir:")[2].strip())))
        common = Path(os.path.realpath(git_dir / _read(git_dir / "commondir")))
        back = os.path.realpath(os.path.join(git_dir, _read(git_dir / "gitdir")))
        if git_dir.parent == common / "worktrees" and _same(back, str(link)):
            return top, str(common.parent)
    except (OSError, ValueError):
        pass
    return top, ""


def _same(a: str, b: str) -> bool:
    if a == b:
        return True
    try:
        return os.path.samefile(a, b)
    except (OSError, ValueError):
        return False


def _users_own() -> list[str]:
    """The user's own settings, which no folder brings: those in the home folder
    and wherever a CLI was told to keep them."""
    home = Path.home()
    own = [str(home / name) for name in (*_EVERY.here, *_EVERY.above)]
    own += [p for v in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "GROK_HOME") if (p := os.environ.get(v))]
    return own


def _is_own(path: str, own: list[str]) -> bool:
    profiles = os.path.realpath(Path.home() / ".navide" / "cli-profiles")
    return os.path.realpath(path).startswith(profiles + os.sep) or any(_same(path, o) for o in own)


def _levels(folder: str, memory: WorkspaceMemory) -> list[str]:
    """``folder`` and the folders above it, below the nearest used one. A used
    one where unrelated things lie side by side is not where that ends."""
    levels = [folder]
    for level in _upwards(os.path.dirname(folder)):
        if level == folder or memory.is_used(level) and not _gathers(level):
            break
        levels.append(level)
    return levels


def _gathers(folder: str) -> bool:
    """Whether ``folder`` is one where unrelated things lie side by side: the
    home folder and those above it, a disk's top folder, downloads and the like."""
    home = os.path.realpath(Path.home())
    return os.path.ismount(folder) or any(_same(folder, up) for up in _upwards(home)) or any(
        _same(folder, str(p)) for p in [*paths.gathering_dirs(), *frozen_env.users_temp_dirs()])


def _part_of_a_used_project(folder: str, memory: WorkspaceMemory) -> bool:
    """Whether the project ``folder`` lies in is a used Git project. A folder
    that is a project of its own is not part of another."""
    for level in _upwards(folder):
        if any(_there(os.path.join(level, name)) for name in _PROJECT):
            return (level != folder and _there(os.path.join(level, ".git"))
                    and not _gathers(level) and memory.is_used(level))
    return False


def _empty(folder: str, besides: frozenset[str] = frozenset()) -> bool:
    """Nothing in it, or a repository without a commit and nothing else.
    ``.agent-team`` is Navide's own: it writes there before the first start."""
    try:
        names = set(os.listdir(folder)) - {".DS_Store", ".agent-team"} - besides
        return not names or names == {".git"} and _as_git_makes_it(Path(folder, ".git"))
    except (OSError, ValueError):
        return False


#: What ``git init`` puts in ``.git``: folders with nothing in them besides what
#: is named here, and files.
_GIT_FOLDERS = frozenset({
    "", "branches", "hooks", "info", "objects", "objects/info", "objects/pack", "refs", "refs/heads", "refs/tags"})
_GIT_FILES = frozenset({"HEAD", "config", "description", "info/exclude"})
#: The settings it writes there, with the values it writes.
_GIT_CONFIG = {
    "repositoryformatversion": ("0",), "bare": ("false",), "logallrefupdates": ("true",),
    **dict.fromkeys(("filemode", "ignorecase", "precomposeunicode", "symlinks"), ("true", "false")),
}


def _as_git_makes_it(git: Path) -> bool:
    """Whether ``.git`` is as ``git init`` leaves it. Anything not known is not."""
    left = [""]
    while left:
        inner = left.pop()
        for entry in os.scandir(git / inner):
            name = f"{inner}/{entry.name}".lstrip("/")
            if entry.is_symlink():
                return False
            if entry.is_dir() and name in _GIT_FOLDERS:
                left.append(name)
            elif not entry.is_file() or not (
                name in _GIT_FILES or inner == "hooks" and name.endswith(".sample")
            ):
                return False
    if git.is_symlink() or not re.fullmatch(r"ref: refs/heads/\S+", _read(git / "HEAD")):
        return False
    lines = [line.strip() for line in _read(git / "config").splitlines()]
    settings = [line.partition(" = ") for line in lines[1:] if line]
    return lines[:1] == ["[core]"] and all(value in _GIT_CONFIG.get(key, ()) for key, _, value in settings)


def _carried(folder: str, names: _Names, memory: WorkspaceMemory) -> list[str]:
    """The settings from ``folder`` up to the nearest used folder above it (not
    looked into), as paths."""
    levels = _levels(folder, memory)
    top, main = _repository(folder)
    if main and memory.is_used(main):
        main = ""
    inside = levels[:levels.index(top) + 1] if top in levels else levels if top else [folder]
    places = [(d, names.here) for d in [*inside, *([main] if main else [])]]
    places += [(d, names.above) for d in levels]
    own = _users_own()
    found = dict.fromkeys(os.path.join(d, name) for d, these in places for name in these)
    return [p for p in found if _there(p) and not _is_own(p, own)]


# --- what is in it, to tell a change by --------------------------------------


def _content(path: str, read: bool = True) -> str:
    """What stands for one entry's content. Only a regular file is opened."""
    try:
        info = os.lstat(path)
        if stat.S_ISLNK(info.st_mode):
            return f"link {os.readlink(path)}"
        if not stat.S_ISREG(info.st_mode):
            return f"other {stat.S_IFMT(info.st_mode)}"
        as_of = f"{info.st_size} {info.st_mtime_ns} {info.st_ctime_ns}"
        if not read:
            return f"unread {as_of}"
        with open(path, "rb") as fh:
            digest = hashlib.sha256(fh.read(_READ_MAX)).hexdigest()
        return f"file {digest}" if info.st_size <= _READ_MAX else f"large {digest} {as_of}"
    except OSError:
        return "unreadable"


def _size(path: str) -> int:
    try:
        return os.lstat(path).st_size
    except OSError:
        return 0


def _tree(path: str, until: float = float("inf")) -> dict[str, str]:
    """Every entry at ``path``, by its path within it ("" for a single file).
    A link counts as itself and as what it leads to, each folder once; a folder
    away from where ``path`` is is not gone into. Raises ``Unread`` past ``until``."""
    near = os.path.join(os.path.realpath(os.path.dirname(path)), "")
    out: dict[str, str] = {}
    seen: set[str] = set()
    looked = read = 0

    def add(full: str, inner: str) -> None:
        nonlocal looked, read
        looked += 1
        if time.monotonic() > until:
            raise Unread(path)
        if looked > _WALK_MAX:
            out["..."] = "more"
            return
        if os.path.islink(full):
            out[inner] = _content(full)
            full, inner = os.path.realpath(full), inner + "@"
            if not os.path.lexists(full):
                return
        if not os.path.isdir(full):
            out[inner] = _content(full, len(out) < _FILES_MAX and read < _READ_ALL_MAX)
            read += min(_size(full), _READ_MAX)
            return
        real = os.path.realpath(full)
        if not real.startswith(near):
            out[inner + "/"] = "elsewhere"
            return
        if real in seen:
            return
        seen.add(real)
        try:
            names = sorted(os.listdir(full))
        except OSError:
            out[inner + "/"] = "unreadable"
            return
        for name in names:
            if looked > _WALK_MAX:
                return
            add(os.path.join(full, name), f"{inner}/{name}")

    add(path, "")
    return out


def _digest(found: list[str], until: float) -> str:
    sums = hashlib.sha256()
    for path in found:
        for inner, content in sorted(_tree(path, until).items()):
            sums.update(f"{path}\0{inner}\0{content}\0".encode("utf-8", "surrogatepass"))
    return sums.hexdigest()


def _worktree_of_a_used_project(folder: str, found: list[str], memory: WorkspaceMemory, until: float) -> bool:
    """Whether ``folder`` is in a linked worktree of a used project and what was
    found is that project's own, file for file. What only the project has is
    read by a CLI in the worktree too, and is the used project's own. So is
    what lies above both from the nearest used folder on: a CLI in the project
    reads that already."""
    top, main = _repository(folder)
    if not main or not memory.is_used(main):
        return False
    used = next((level for level in _upwards(os.path.dirname(folder)) if memory.is_used(level)), None)
    shared = set(_upwards(used)) & set(_upwards(os.path.dirname(main))) if used else ()
    above = {os.path.join(level, name) for level in shared for name in _EVERY.above}
    for path in found:
        if os.path.commonpath([path, top]) != top:
            if path in above:
                continue
            return False
        mine, theirs = _tree(path, until), _tree(os.path.join(main, os.path.relpath(path, top)), until)
        if any(not content.startswith("file ") or theirs.get(inner) != content for inner, content in mine.items()):
            return False
    return True


# --- what Navide puts there itself --------------------------------------------


@dataclass(frozen=True)
class _Found:
    """What a folder carries, as ``_judge`` needs it."""

    settings: tuple[str, ...]
    digest: str
    empty: bool
    alike: bool  # a worktree of a used project, see _worktree_of_a_used_project


#: The digest of a folder that did not answer, and what the digest of settings
#: that took too long to read starts with: always asked about.
_UNREAD = "unread"
_UNREAD_MAX = 1000


def _unread(settings: Iterable[str]) -> str:
    """Stands for settings by what can be told without reading them."""
    seen = hashlib.sha256()
    for path in settings:
        inside = (os.path.join(base, name) for base, folders, files in os.walk(path) for name in (*folders, *files))
        parts = sorted(
            f"{entry} {_content(entry, False)}" + (f" {_content(os.path.realpath(entry), False)}" if os.path.islink(entry) else "")
            for entry in islice(inside, _UNREAD_MAX))
        seen.update("\0".join([path, _content(path, False), *parts, ""]).encode("utf-8", "surrogatepass"))
    return f"{_UNREAD} {seen.hexdigest()}"


def _as_shown(showed: str, settings: tuple[str, ...], digest: str) -> bool:
    """Whether a folder is still what its card showed. One that did not answer
    then showed no settings, so there must be none; settings that were not read
    to the end are told by what can be seen without reading them."""
    if showed == _UNREAD:
        return not settings
    return showed == (_unread(settings) if showed.startswith(_UNREAD) else digest)


#: Folder -> (its digest once Navide had written there for a start, what was
#: found before that, the names in it that are Navide's alone). As long as the
#: first still holds, the second counts; whether it is empty is looked at anew.
_wrote: dict[str, tuple[str, _Found, frozenset[str]]] = {}
#: How long starts at the same time share one ``Before``.
_WRITING_S = 30.0


def _find(folder: str, memory: WorkspaceMemory) -> _Found:
    until = time.monotonic() + _READ_S
    settings = _carried(folder, _EVERY, memory)
    try:
        digest = _digest(settings, until)
        after, before, own = _wrote.get(folder, ("", None, frozenset()))
        if before is not None and after == digest:
            return replace(before, empty=before.empty and _empty(folder, own))
        alike = _worktree_of_a_used_project(folder, settings, memory, until)
    except Unread:
        return _Found(tuple(settings), _unread(settings), False, False)
    return _Found(tuple(settings), digest, _empty(folder), alike)


def project_files(agent_key: str) -> list[str]:
    """What Navide itself writes into the project for this CLI as it starts,
    relative to the folder: its MCP config and its skills folder, if any."""
    from .cli_vendors.registry import vendor

    spec = vendor(agent_key)
    mcp = getattr(spec, "mcp_wiring", None)
    skills = getattr(spec, "skills_wiring", None)
    return [os.path.join(*rel) if rel else "" for rel in (
        mcp.project_config if mcp else (), skills.project_rel if skills else ())]


@dataclass(frozen=True)
class _Before:
    """A folder right before Navide writes there."""

    folder: str
    agent_key: str
    digest: str
    found: _Found
    entries: dict[str, str]
    config: str


@dataclass
class Writing:
    """The starts of one CLI that write into one folder at the same time."""

    cwd: str
    look: asyncio.Task[_Before | None]
    until: float
    starts: int = 1


_writing: dict[tuple[str, str], Writing] = {}


def _entries(settings: list[str], until: float) -> dict[str, str]:
    return {path + inner.replace("/", os.sep): content
            for path in settings for inner, content in _tree(path, until).items()}


def _config(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8").strip() if os.path.isfile(path) else ""
    except (OSError, ValueError):
        return ""


def _look_before(cwd: str, agent_key: str, memory: WorkspaceMemory) -> _Before | None:
    config = project_files(agent_key)[0]
    folder = key_for(cwd)
    if not folder or not os.path.isdir(folder):
        return None
    if memory.is_used(folder) or not active():
        return None
    settings = _carried(folder, _EVERY, memory)
    until = time.monotonic() + _READ_S
    return _Before(folder, agent_key, _digest(settings, until), _find(folder, memory), _entries(settings, until),
                   _config(os.path.join(folder, config)) if config else "")


def _look_after(before: _Before, memory: WorkspaceMemory) -> None:
    settings = _carried(before.folder, _EVERY, memory)
    until = time.monotonic() + _READ_S
    digest = _digest(settings, until)
    if digest != before.digest and _only_navides(before, _entries(settings, until)):
        own = {rel.split(os.sep)[0] for rel in project_files(before.agent_key) if rel}
        _wrote[before.folder] = (digest, before.found, frozenset(own))


async def before_writing(cwd: str, agent_key: str, memory: WorkspaceMemory) -> Writing | None:
    """Call right before Navide writes into the project for a start, and
    ``after_writing`` with the result right after. None when it does not matter."""
    if not any(project_files(agent_key)) or not await _asks(agent_key):
        return None
    writing = _writing.get((cwd, agent_key))
    if writing is not None and time.monotonic() < writing.until:
        writing.starts += 1
    else:
        writing = _writing[cwd, agent_key] = Writing(
            cwd, asyncio.ensure_future(_off_loop(cwd, _look_before, cwd, agent_key, memory)),
            time.monotonic() + _WRITING_S)
    await asyncio.wait({writing.look})
    return writing


async def after_writing(writing: Writing | None, memory: WorkspaceMemory) -> None:
    """What Navide wrote is not the folder's own. Only when nothing else came
    with it: every changed entry is exactly what Navide writes there."""
    if writing is None:
        return
    writing.starts -= 1
    if not writing.starts:
        for key in [k for k, v in _writing.items() if v is writing]:
            _writing.pop(key)
    try:
        before = writing.look.result()
        if before is not None:
            await _off_loop(writing.cwd, _look_after, before, memory)
    except Unread:
        pass  # so it counts as the folder's own, and is asked about


def _only_navides(before: _Before, now: dict[str, str]) -> bool:
    from .mcp_server.wiring import project_config_text
    from .skills import skills_wiring

    config, skills = (os.path.join(before.folder, rel) if rel else "" for rel in project_files(before.agent_key))
    links = skills_wiring.project_links(before.agent_key) if skills else {}
    for entry in {e for e in before.entries.keys() | now.keys() if before.entries.get(e) != now.get(e)}:
        if config and entry == config:
            meant = project_config_text(before.agent_key, before.config, Path(config))
            if meant is None or _config(config) != meant.strip():
                return False
        elif skills and entry.startswith(skills + os.sep):
            # A link of Navide's, what it leads to, or the list of them.
            name = entry[len(skills) + 1:].split("@")[0]
            link = os.path.join(skills, name)
            linked = name in links and now.get(link, "").startswith("link ") and _same(link, str(links[name]))
            if not linked and not (name == skills_wiring.MANIFEST_FILE and now.get(entry, "").startswith("file ")):
                return False
        else:
            return False
    return True


# --- the check ---------------------------------------------------------------


def active() -> bool:
    """Whether starts are asked about. Reads the switch itself when nothing has
    yet (right after launch), so a Guard that is off never counts as on for
    being unread: call it off the event loop. Only one that cannot be read does."""
    if MODE == "always":
        return True
    from .guard import runtime

    try:
        return runtime.store().master_enabled()
    except Exception:  # noqa: BLE001
        log.warning("the Guard switch could not be read; taken as on", exc_info=True)
        return True


@dataclass(frozen=True)
class Look:
    """What a start in a folder would meet. ``digest`` stands for the settings
    found; ``record``: once a CLI runs there the folder counts as used (or, for
    a review, as reviewed); ``unasked``: it is new and starts without the user
    having been asked."""

    ask: bool = False
    folder: str = ""
    found: tuple[str, ...] = ()
    digest: str = ""
    record: bool = False
    unasked: bool = False
    purpose: Purpose = "pane"


def _starts_an_ai(agent_key: str) -> bool:
    return bool(agent_key) and agent_key != "terminal"


async def _asks(agent_key: str) -> bool:
    """Whether the folder matters at all; it is not looked at before this."""
    return _starts_an_ai(agent_key) and await _elsewhere(active)


def look(
    cwd: str, agent_key: str, memory: WorkspaceMemory, purpose: Purpose = "pane", by_hand: bool = False,
) -> Look:
    """Reads the disk and the database; writes nothing."""
    if not _starts_an_ai(agent_key) or not active():
        return Look()
    folder = key_for(cwd)
    if not folder or not os.path.isdir(folder):
        return Look()
    if memory.is_used(folder):
        return Look(folder=folder)
    folder = _told(folder, memory.written_as, folder)  # what its card showed names the folder this way
    if _told(False, memory.was_running, folder):
        return Look(folder=folder, record=by_hand)  # used from here on only by the user's own doing
    if purpose == "review" and _told(False, memory.is_reviewed, folder):
        return Look(folder=folder)
    seen = replace(_judge(folder, agent_key, memory), purpose=purpose)
    allowed = _told([], _agreed, folder, purpose, memory) if seen.ask else []
    if any(_as_shown(showed, seen.found, seen.digest) for showed in allowed):
        return replace(seen, ask=False, record=True, unasked=False)
    return seen


def _told(otherwise: Any, read: Callable[..., Any], *args: Any) -> Any:
    """What the record says, or ``otherwise`` when it cannot be read: a start is
    then asked about again rather than failed."""
    try:
        return read(*args)
    except Exception as err:  # noqa: BLE001
        log.warning("workspace memory cannot be read, so nothing counts as allowed: %s", err)
        return otherwise


def _agreed(folder: str, purpose: Purpose, memory: WorkspaceMemory) -> list[str]:
    """What the cards the user said yes to showed. The press itself reads
    nothing: a start is what looks whether that still holds."""
    return [showed for p in dict.fromkeys(("pane", purpose)) if (showed := memory.agreed(folder, p))]


def _judge(folder: str, agent_key: str, memory: WorkspaceMemory) -> Look:
    """``look`` for a folder that is not used."""
    every = _find(folder, memory)
    go = Look(folder=folder, found=every.settings, digest=every.digest, record=UNASKED_COUNTS, unasked=True)
    if every.alike:
        return go
    if ASK == "known-settings":
        for_this = every.settings if agent_key not in _NAMES else [
            p for p in _carried(folder, _NAMES[agent_key], memory) if p in every.settings]
        # Another CLI may still find something here: not used yet, then.
        return replace(go, ask=bool(for_this), record=UNASKED_COUNTS and not every.settings)
    plain = every.empty or _part_of_a_used_project(folder, memory)
    return go if not every.settings and plain else replace(go, ask=True)


def started(seen: Look, memory: WorkspaceMemory, terminal_id: str = "", agent_key: str = "") -> bool:
    """A CLI runs in the folder now: it is used from here on. True when this is
    the first start recorded for it. Does not touch the folder."""
    if seen.unasked and terminal_id:
        _unasked[terminal_id] = (seen.folder, agent_key)
    if seen.record and seen.purpose == "review":
        memory.mark_reviewed(seen.folder)
        return False
    return seen.record and memory.mark_started(seen.folder, real=True)


# --- asking ------------------------------------------------------------------

_Asked = tuple[str, Purpose]
#: Folder and purpose -> the request its one card belongs to ("" while it is being filed).
_waiting: dict[_Asked, str] = {}
#: The same -> the panes known to wait behind that card.
_panes: dict[_Asked, set[str]] = {}
#: The same -> what it carried when the user said no: a start no person asked for
#: does not ask about the same again.
_declined: dict[_Asked, str] = {}
#: The same -> how many of its cards ran out in a row.
_lapses: dict[_Asked, int] = {}
#: The request a pane is being started by -> its folder, for one let through as
#: Guard is off. Until that request is done.
_starting: dict[asyncio.Task[Any], str] = {}
#: Work that goes on though nobody waits for it any more.
_kept: set[asyncio.Future[Any]] = set()
#: The last change of Guard's switch: the next one is written after it.
_switching: asyncio.Task[Any] | None = None
#: How long the switch waits for the folders CLIs run in. A window gives up on
#: its answer after 10 s.
_NOTE_S = 2.0


#: Terminal -> (folder, CLI) for a first start nobody was asked about.
_unasked: dict[str, tuple[str, str]] = {}


async def may_answer(terminal_id: str, pane_id: str) -> bool:
    """Whether Navide may answer the CLI's own question about its folder. Only a
    folder that started without a card is looked at again: once it would be
    asked about, its card comes first, and a yes to that one holds for what it
    showed."""
    from . import app

    if terminal_id not in _unasked:
        return True
    folder, agent_key = _unasked[terminal_id]
    if not await _elsewhere(active):
        await _goes(pane_id)
        return (folder, "pane") not in _declined  # their no holds with Guard off too

    memory = app.workspace_memory
    allowed = (await _elsewhere(memory.get, folder, real=True))["trusted_by"] == "user"
    agreed = await _elsewhere(_agreed, folder, "pane", memory) if allowed else []
    if allowed and not agreed:
        return True

    def again() -> Look | None:
        if agreed:
            found = _find(folder, memory)
            now = Look(not any(_as_shown(showed, found.settings, found.digest) for showed in agreed),
                       folder, found.settings, found.digest)
            if not now.ask:
                memory.mark_started(folder, real=True)  # its pane runs already
        else:
            now = _judge(folder, agent_key, memory)
        return now if now.ask else None

    try:
        now = await _off_loop(folder, again, alone=bool(agreed))
    except Unread:
        if not await _elsewhere(active):
            await _goes(pane_id)
            return (folder, "pane") not in _declined
        if agreed:
            # Cannot be compared with what the card showed, unless that was
            # nothing: the question is left to the user.
            return _UNREAD in agreed
        now = Look(True, folder, (), _UNREAD)
    if now is None:
        return True
    await _elsewhere(memory.forget, folder, real=True)
    if _pending((folder, "pane")):
        _waits((folder, "pane"), pane_id)
    elif _declined.get((folder, "pane")) != now.digest:
        await _ask(now, pane_id)
    return False


def unasked_folder(terminal_id: str) -> str:
    """The folder this terminal started in without a card, or ''."""
    return _unasked.get(terminal_id, ("", ""))[0]


def card_waits(terminal_id: str) -> bool:
    """Whether the user is being asked about that folder right now."""
    return _pending((unasked_folder(terminal_id), "pane"))


def _pending(asked: _Asked) -> bool:
    request_id = _waiting.get(asked)
    if request_id is None:
        return False
    rec = change_gate.requests.get(request_id) if request_id else None
    if request_id and (rec is None or rec.status not in ("pending", "deciding")):
        _forget(asked)
        return False
    return True


def _waits(asked: _Asked, pane_id: str) -> None:
    if pane_id:
        _panes.setdefault(asked, set()).add(pane_id)


def _forget(asked: _Asked) -> None:
    """The card and who waits behind it go in one step: another card for the
    folder can be filed at any await after that."""
    _waiting.pop(asked, None)
    _panes.pop(asked, None)


async def _goes(pane_id: str) -> None:
    """This pane need not wait. While nothing has to, a card goes with the last
    pane behind it."""
    for panes in _panes.values():
        panes.discard(pane_id)
    if _waiting and not await _elsewhere(active):
        await _take_back()


async def _take_back() -> None:
    """The cards nobody waits behind, now that nothing has to wait: those of
    reviews, which are asked for again by hand, and those whose panes have all
    started or are closed."""
    from . import agent_messaging

    for asked, request_id in list(_waiting.items()):
        panes = _panes.get(asked, set())
        # Without an id the card is still being filed.
        if not request_id or _waiting.get(asked) != request_id:
            continue
        if asked[1] == "pane" and any(agent_messaging.get(pane_id) for pane_id in panes):
            continue
        _forget(asked)  # first, or the time it had would still run out for its panes
        if not await change_gate.settle(request_id, "expired") and asked not in _waiting:
            # Being answered right now: that goes on.
            _waiting[asked] = request_id
            _panes[asked] = panes


async def guard_switched() -> None:
    """After Guard's master switch was written, either way: tells every window,
    and once it is off lets go of what waits. The panes start again by
    themselves, each past ``held``; what cannot be read lets nothing go."""
    from . import app
    from .guard import runtime

    try:
        on = await _elsewhere(lambda: runtime.store().master_enabled())
        await app.broadcast(make_event(GUARD_EVENT, {"enabled": on}))
        if on or await _elsewhere(active):
            return
        await app.broadcast(make_event(CHANGED_EVENT, {"path": "", "state": "guard-off"}))
        await _take_back()
    except Exception:  # noqa: BLE001 - the switch itself was written
        log.warning("what waits could not be told that Guard was switched", exc_info=True)


def _let_through(cwd: str) -> None:
    task = asyncio.current_task()
    if task is not None and task not in _starting:
        task.add_done_callback(lambda done: _starting.pop(done, None))
        _starting[task] = cwd


def _running_in() -> set[str]:
    """The folders an AI CLI runs in on this machine right now, or is just being
    started in. What runs elsewhere is only shown from here, and a sign-in or
    an install of Navide's own is no work in a folder."""
    from . import acp_ws, app, login_panes, remote_devcontainer, remote_ssh
    from .ws_handlers import ONBOARDING_RUN_AGENT_KEY

    there = set(_starting.values())
    for term in app._TERMINALS.live_sessions() if app._TERMINALS is not None else ():
        if (_starts_an_ai(term.agent_key) and term.agent_key != ONBOARDING_RUN_AGENT_KEY
                and remote_devcontainer.METADATA_KEY not in term.metadata
                and remote_ssh.METADATA_KEY not in term.metadata
                and not any(term.metadata.get(marker) for marker in login_panes._LOGIN_MARKERS)):
            there.add(term.cwd)
    for chat in acp_ws._SERVICE.list() if acp_ws._SERVICE is not None else ():
        if not chat.stopping and chat.proc.returncode is None:
            there.add(chat.cwd)
    return there


async def _note_running(cwd: str) -> None:
    """A start in this folder is not asked about later: a CLI runs there. One
    the user said no to, or is being asked about, stays theirs to answer."""
    from . import app

    memory = app.workspace_memory

    def recorded_as() -> str:
        folder = key_for(cwd)
        return "" if not folder or not os.path.isdir(folder) or memory.is_used(folder) else memory.written_as(folder)

    try:
        try:
            folder = await _off_loop(cwd, recorded_as)
        except Unread:
            folder = os.path.abspath(cwd)  # as ``held`` takes it then
        if folder and not any((folder, p) in _declined or _pending((folder, p)) for p in ("pane", "review")):
            await _elsewhere(memory.mark_running, folder)
    except Exception:  # noqa: BLE001 - it is asked about then
        log.warning("a folder a CLI runs in could not be recorded", exc_info=True)


async def switch_guard(on: bool, write: Callable[[], Awaitable[Any]]) -> Any:
    """Write Guard's master switch and tell the windows. Once it is on, a pane
    restarted by itself (another account) would wait for a user who may be away,
    though its CLI was running there: the folders with one are noted before the
    switch is written, and those that came meanwhile right after. A folder that
    does not answer is noted later, if at all; the switch does not wait for it,
    nor for whoever asked, whose window may be gone by then."""
    global _switching
    task = _switching = asyncio.create_task(_switch_guard(on, write, _switching))
    _kept.add(task)
    task.add_done_callback(_kept.discard)
    return await asyncio.shield(task)


async def _switch_guard(on: bool, write: Callable[[], Awaitable[Any]], before: asyncio.Task[Any] | None) -> Any:
    from . import auto_commit

    if before is not None and not before.done():
        await asyncio.wait({before})
    noted: set[str] = set()
    until = time.monotonic() + _NOTE_S

    async def note() -> None:
        try:
            while new := _running_in() - noted:
                noted.update(new)
                await asyncio.gather(*map(_note_running, new))
        except Exception:  # noqa: BLE001 - never at the switch's expense
            log.warning("the folders CLIs run in could not be told", exc_info=True)

    async def in_time() -> None:
        task = asyncio.ensure_future(note())
        _kept.add(task)
        task.add_done_callback(_kept.discard)
        await asyncio.wait({task}, timeout=max(0.0, until - time.monotonic()))

    goes_on = on and not await _elsewhere(active)
    if goes_on:
        await in_time()
    result = await write()
    if goes_on:
        await in_time()
    await auto_commit.changed()
    await guard_switched()
    return result


async def held(
    cwd: str, agent_key: str, *, pane_id: str = "", by_user: bool = False, purpose: Purpose = "pane",
    by_hand: bool = False, signs_in: bool = False,
) -> tuple[Look, dict[str, Any] | None]:
    """Whether a CLI may be started here now. The second value is None when it
    may, else what the caller is told: the folder and ``state``, "waiting" while
    its card is open and "declined" when the user already said no. ``by_hand``:
    the user opened this pane by a press of their own, which ``by_user`` does not
    promise; ``signs_in``: it is there for a sign-in alone."""
    from . import app

    if not await _asks(agent_key):
        if _starts_an_ai(agent_key):
            if purpose == "pane" and not signs_in:
                _let_through(cwd)
            await _goes(pane_id)
        return Look(), None
    memory = app.workspace_memory
    # One the user allowed is tried itself, whatever the folders next to it do.
    allowed = await _elsewhere(_told, [], _agreed, os.path.abspath(cwd), purpose, memory)
    try:
        seen = await _off_loop(cwd, look, cwd, agent_key, memory, purpose, by_hand, alone=bool(allowed))
    except Unread:
        # A used one is not looked into anyway. One the user allowed is, until
        # it has started: it still has to hold what the card showed, if that
        # was anything.
        folder = os.path.abspath(cwd)

        def settled() -> Look:
            if not memory.is_recorded(folder) and _told(False, memory.was_running, folder):
                return Look(folder=folder, record=by_hand)
            known = memory.is_recorded(folder) or purpose == "review" and _told(False, memory.is_reviewed, folder)
            as_then = _UNREAD in allowed
            return Look(not known and not as_then, folder, (), _UNREAD, record=as_then and not known, purpose=purpose)

        seen = await _elsewhere(settled)
    if not seen.ask:
        await _goes(pane_id)
        return seen, None
    asked = (seen.folder, purpose)
    # A yes to the pane's card is one for the review too.
    if not _pending(asked) and not _pending((seen.folder, "pane")):
        if not by_user and _declined.get(asked) == seen.digest:
            return seen, {"path": seen.folder, "state": "declined"}
        await _ask(seen, pane_id)
    elif _pending(asked):
        _waits(asked, pane_id)
    return seen, {"path": seen.folder, "state": "waiting"}


async def _tell(asked: _Asked, state: str) -> None:
    """To the panes that wait. What the user said to a review is not about them."""
    from . import app

    folder, purpose = asked
    if purpose != "pane":
        return
    await app.broadcast(make_event(CHANGED_EVENT, {"path": folder, "state": state}))


async def lapsed(request_id: str) -> None:
    """Nobody answered this card in time."""
    asked = next((a for a, r in _waiting.items() if r == request_id), None)
    if asked is not None:
        await _over(asked)


async def _over(asked: _Asked) -> None:
    _lapses[asked] = _lapses.get(asked, 0) + 1
    _forget(asked)
    await _tell(asked, "lapsed")


async def _ask(seen: Look, pane_id: str) -> None:
    from . import app

    folder = seen.folder
    asked = (folder, seen.purpose)
    _waiting[asked] = ""
    _waits(asked, pane_id)

    async def approve(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        # Not read again here, so a disk that does not answer cannot take the
        # yes away.
        await _elsewhere(app.workspace_memory.agree, folder, seen.purpose, seen.digest)
        _forget(asked)
        _declined.pop(asked, None)
        _lapses.pop(asked, None)
        await _tell(asked, "approved")
        return [{"id": folder, "ok": True}]

    async def decline() -> None:
        _forget(asked)
        _declined[asked] = seen.digest
        _lapses.pop(asked, None)
        try:
            await _elsewhere(app.workspace_memory.disagree, folder, seen.purpose)
        finally:
            await _tell(asked, "declined")

    def settings() -> list[dict[str, Any]]:
        until = time.monotonic() + _READ_S
        return [{"name": os.path.relpath(p, folder) if os.path.dirname(p) == folder else p,
                 "kinds": folder_settings.kinds(p, until)} for p in seen.found]

    try:
        try:
            if seen.digest == _UNREAD:
                raise Unread(folder)
            listed = await _off_loop(folder, settings)
        except Unread:
            listed = [{"name": p, "kinds": [folder_settings.UNSURE]} for p in seen.found or [folder]]
        decision = await change_gate.authorize(
            {"kind": "pane", "pane_id": pane_id, "workspace": folder} if pane_id else {"kind": "navide"},
            KIND, f"start a CLI in {folder}",
            [{"id": folder, "label": folder, "detail": {"settings": listed}}],
            workspace=folder, apply=approve, on_reject=decline, ttl_s=ASK_TTL_S,
            to_chat=_lapses.get(asked, 0) <= CHAT_ASKS_AGAIN,
        )
        _waiting[asked] = decision.request_id
    except BaseException:
        _forget(asked)
        raise
    log.info("a start in a new folder waits for the user (%d settings found)", len(seen.found))
    await _tell(asked, "waiting")


def _reset_for_test() -> None:
    for state in (_waiting, _panes, _declined, _unasked, _lapses, _wrote, _writing, _running, _stuck, _starting):
        state.clear()


class Held(Exception):
    """Raised right before a process would be made, when the start has to wait
    after all: something changed since it was asked for."""

    def __init__(self, waits: dict[str, Any]) -> None:
        super().__init__("waiting for the user to allow this folder")
        self.waits = waits


async def clear(
    cwd: str, agent_key: str, *, pane_id: str = "", by_user: bool = False, purpose: Purpose = "pane",
    by_hand: bool = False, signs_in: bool = False,
) -> Look:
    """``held`` for the last step before the process: raises ``Held``."""
    seen, waits = await held(
        cwd, agent_key, pane_id=pane_id, by_user=by_user, purpose=purpose, by_hand=by_hand, signs_in=signs_in)
    if waits is not None:
        raise Held(waits)
    return seen
