"""Model arena (experimental): one task, several models, one git worktree each.

How many models a run may line up is a setting (``max_candidates``: 8 by
default, or no limit).

The window opens one CLI pane per candidate (the same spawn path
``cli_open_agent`` uses) with its cwd set to the candidate's worktree; this
module owns everything git- and record-shaped around that:

- ``arena.start`` creates ``<ws>/.agent-team/worktrees/arena-<run>/<slug>`` on
  branch ``arena/<run>/<slug>``, every candidate from the same base commit.
- ``arena.status`` reads each candidate's diff stats against the base and its
  spend from the cost ledger (read only; filtered by the worktree as cwd).
- ``arena.compare`` / ``arena.file_diff`` give the per-file view.
- ``arena.merge`` takes one candidate (squash or merge commit into the base
  branch of the main checkout), or a file-level mix built on its own branch,
  or keeps the branch only. Conflicts are reported, never resolved.
- ``arena.cleanup`` removes the run's worktrees and local branches. Nothing
  here pushes, so there is never a remote branch to delete.

Runs are recorded as JSON under ``<ws>/.agent-team/arena/`` (git-ignored with
the rest of ``.agent-team``). A record holds the task, model ids, branch
names, paths and the user's ratings -- never environment values or
credentials.

Answer mode (``mode: "answer"``, plan c2c210): the same lineup gets one
question instead of a coding task. Nothing here touches git: no worktree, no
branch, and a candidate may be a pane the user already had open. The panes
are typed into by the window; arena_answers.py takes each one's reply off its
turn end and files it here, with its tokens (from the cost ledger, against a
baseline read when the question went in) and its time.

Renderer-only: these are ws request types, not MCP tools.
"""

from __future__ import annotations

import asyncio
import fnmatch
import json
import logging
import math
import os
import re
import secrets
import shutil
import stat
import tempfile
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from . import cli_stdin_prompt, git_read_settings, resource_limits
from .host_shell import run_allowlisted_text
from .ipc import make_response
from .path_guard import FsError

if TYPE_CHECKING:
    from .ws_handlers import Session

log = logging.getLogger(__name__)

MIN_CANDIDATES = 2
DEFAULT_TIME_LIMIT_MIN = 30
DEFAULT_BUDGET_USD = 3.0


def max_candidates() -> int | None:
    """The most models a new run may line up (Settings), or None for no limit."""
    return resource_limits.arena_max_candidates(resource_limits.current())


def candidate_id(index: int) -> str:
    """A, B, …, Z, AA, AB, … — the label of the index-th candidate."""
    label = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        label = chr(ord("A") + rest) + label
    return label


def check_lineup_size(count: int, what: str) -> None:
    """A new lineup's size against MIN_CANDIDATES and the Settings maximum."""
    most = max_candidates()
    if count < MIN_CANDIDATES or (most is not None and count > most):
        span = f"{MIN_CANDIDATES}-{most}" if most is not None else f"at least {MIN_CANDIDATES}"
        raise ArenaError(f"pick {span} {what}")

MERGE_MODES = ("squash", "merge", "branch")

RECORD_DIR = (".agent-team", "arena")
WORKTREE_DIR = (".agent-team", "worktrees")
#: Optional per-project additions to PROTECTED_PATTERNS, one glob per line.
PROJECT_PROTECTED_FILE = "protected.txt"

#: Files a candidate should rarely need to touch: flagged red in the compare
#: view and left unpicked by default in a mix.
PROTECTED_PATTERNS: tuple[str, ...] = (
    "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock", "bun.lockb",
    "uv.lock", "poetry.lock", "Pipfile.lock", "Cargo.lock", "Gemfile.lock", "go.sum",
    "composer.lock", "package.json", ".env", ".env.*", ".npmrc",
    ".github/*", ".gitlab-ci.yml", ".circleci/*", "Dockerfile", "docker-compose*.yml",
    "tsconfig*.json", "*.config.js", "*.config.ts", "*.config.mjs", "*.config.cjs",
    "pyproject.toml", "setup.cfg", "setup.py",
)

_GIT_TIMEOUT = 120.0
_DIFF_CAP = 400_000
_RUN_ID_RE = re.compile(r"^[0-9a-f]{4,12}$")
_SLUG_RE = re.compile(r"[^a-z0-9.-]+")
_SLUG_OK_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{0,47}$")
_SHA_RE = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")
_STOPPED = ("", "user", "time", "budget")
MODES = ("code", "answer")
#: An answer-mode candidate: waiting for its pane / question, the question is
#: in and the pane is working, the reply is filed, or no reply will come.
ANSWER_STATUSES = ("queued", "answering", "done", "failed")
_PANE_ID_MAX = 200
#: Judges and mergers one answer run keeps (re-runs keep the earlier ones).
MAX_EXTRAS = 10
MAX_COMPARE_ROWS = 30
#: Where an adopted answer went (P4): copied, sent back to the pane the
#: question came from, a new pane carrying on, a plan, or a code arena.
ADOPT_DESTINATIONS = ("", "copy", "source", "new-pane", "plan", "code-arena")
_COMPARE_CELL_MAX = 500
#: After an answer is filed, its token count may still grow this long: the
#: ledger records a turn's calls a little after the turn ends. Then it is
#: fixed, so later work in the same pane is not counted as this answer.
TOKEN_SETTLE_GRACE_S = 120.0
#: Answer runs are read, changed and written back from several places at once
#: (the status poll, a filed answer, an arm, a stop), each in a worker thread:
#: every such read-modify-write of an answer record holds this lock.
answer_lock = threading.RLock()


class ArenaError(ValueError):
    """A request the arena refuses; the message is shown to the user."""


# ── git ──────────────────────────────────────────────────────────────────────

_hooks_dir: str | None = None


def _empty_hooks_dir() -> str:
    global _hooks_dir
    if _hooks_dir is None or not os.path.isdir(_hooks_dir):
        _hooks_dir = tempfile.mkdtemp(prefix="navide-arena-hooks-")
    return _hooks_dir


async def _git(
    args: list[str], cwd: str, timeout: float = _GIT_TIMEOUT, *, read: bool = False,
    not_looked: list[str] | None = None, env: dict[str, str] | None = None, text: str | None = None,
) -> tuple[int, str, str]:
    """git with the repo's own hook and helper commands switched off.

    Every arena call runs in a tree a model has just been working in, so the
    config and hooks it reaches may have been written by that model: no
    fsmonitor, no hooks, no external diff or textconv, no pager.

    *read* is for what the arena shows by itself: there the filters such a
    config names do not run either. What the user starts keeps them, since a
    commit without its filter would store something else."""
    hardened = [
        "git",
        "-c", "core.fsmonitor=false",
        "-c", f"core.hooksPath={_empty_hooks_dir()}",
        "-c", "diff.external=",
        "-c", "core.pager=cat",
        "-c", "core.sshCommand=",
        "-c", "credential.helper=",
        "-c", "protocol.ext.allow=never",
    ]
    if args and args[0] == "diff":
        args = ["diff", "--no-ext-diff", "--no-textconv", *args[1:]]
    elif len(args) > 2 and args[0] == "-c" and args[2] == "diff":
        args = [*args[:3], "--no-ext-diff", "--no-textconv", *args[3:]]
    argv = [*hardened, *args]
    if read:
        try:
            argv, env = await git_read_settings.for_reading(argv, cwd, run_allowlisted_text, not_looked=not_looked)
        except git_read_settings.SettingsUnreadable as exc:
            return 128, "", str(exc)
    rc, out, err = await run_allowlisted_text(argv, cwd, timeout=timeout, env=env, input_text=text)
    return rc, out, err


async def _git_commit(message: str, cwd: str) -> tuple[int, str, str]:
    (_, *args), env = await git_read_settings.for_committing(["git", "commit", "-F", "-"], cwd, run_allowlisted_text)
    return await _git(args, cwd, env=env, text=message)


async def _git_ok(args: list[str], cwd: str) -> str:
    rc, out, err = await _git(args, cwd)
    if rc != 0:
        raise ArenaError((err or out).strip() or f"git {args[0]} failed")
    return out


# ── records ──────────────────────────────────────────────────────────────────

def _norm_ws(workspace: str) -> str:
    ws = (workspace or "").strip()
    if not ws or not os.path.isabs(ws):
        raise ArenaError("workspace_path must be an absolute path")
    return ws.rstrip("/\\") or ws


def _record_dir(ws: str) -> Path:
    return Path(ws, *RECORD_DIR)


def _record_path(ws: str, run_id: str) -> Path:
    if not _RUN_ID_RE.match(run_id or ""):
        raise ArenaError("invalid run id")
    return _record_dir(ws) / f"{run_id}.json"


def _check_record(run: Any, ws: str, run_id: str) -> dict[str, Any]:
    """The record lives inside the repository, where a model could have
    rewritten it: accept it only in the exact shape start_run wrote, so no
    path or branch in it can point git anywhere else."""
    def bad(why: str) -> ArenaError:
        return ArenaError(f"arena run {run_id} record is not valid ({why})")
    if not isinstance(run, dict) or run.get("id") != run_id:
        raise bad("id")
    if run.get("workspace") != ws:
        raise bad("workspace")
    if run.get("mode", "code") == "answer":
        return _check_answer_record(run, bad)
    if run.get("mode", "code") != "code":
        raise bad("mode")
    if not isinstance(run.get("base_sha"), str) or not _SHA_RE.match(run["base_sha"]):
        raise bad("base")
    cands = run.get("candidates")
    if not isinstance(cands, list) or len(cands) < MIN_CANDIDATES:
        raise bad("candidates")
    root = Path(ws, *WORKTREE_DIR, f"arena-{run_id}")
    for index, cand in enumerate(cands):
        if not isinstance(cand, dict) or cand.get("id") != candidate_id(index):
            raise bad("candidate id")
        slug = cand.get("slug")
        if not isinstance(slug, str) or not _SLUG_OK_RE.match(slug) or slug == "mix":
            raise bad("slug")
        if cand.get("worktree") != str(root / slug) or cand.get("branch") != f"arena/{run_id}/{slug}":
            raise bad("worktree or branch")
        if cand.get("stopped", "") not in _STOPPED or not isinstance(cand.get("pane_id", ""), str):
            raise bad("candidate state")
    branch = run.get("base_branch", "")
    if not isinstance(branch, str) or branch.startswith("-"):
        raise bad("base branch")
    for key in ("created_at", "time_limit_min", "budget_usd"):
        value = run.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise bad(key)
    return run


def _check_answer_record(run: dict[str, Any], bad: Callable[[str], ArenaError]) -> dict[str, Any]:
    """An answer run names no path or branch, so there is nothing for git to
    be led by; what is checked is that every field the window acts on (a pane
    id it focuses, a status it shows) has the type start_answer_run gave it."""
    cands = run.get("candidates")
    if not isinstance(cands, list) or len(cands) < MIN_CANDIDATES:
        raise bad("candidates")
    for index, cand in enumerate(cands):
        if not isinstance(cand, dict) or cand.get("id") != candidate_id(index):
            raise bad("candidate id")
        pane = cand.get("pane_id", "")
        if not isinstance(pane, str) or len(pane) > _PANE_ID_MAX:
            raise bad("pane id")
        if cand.get("status") not in ANSWER_STATUSES or not isinstance(cand.get("answer", ""), str):
            raise bad("candidate state")
        if cand.get("stopped", "") not in _STOPPED or not isinstance(cand.get("owned"), bool):
            raise bad("candidate state")
    for key in ("created_at", "time_limit_min", "budget_usd"):
        value = run.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise bad(key)
    source = run.get("source_pane_id", "")
    if not isinstance(source, str) or len(source) > _PANE_ID_MAX:
        raise bad("source pane")
    for kind, prefix in (("judges", "J"), ("merges", "M")):
        extras = run.get(kind, [])
        if not isinstance(extras, list) or len(extras) > MAX_EXTRAS:
            raise bad(kind)
        for index, extra in enumerate(extras):
            if not isinstance(extra, dict) or extra.get("id") != f"{prefix}{index + 1}":
                raise bad(f"{kind} id")
            pane = extra.get("pane_id", "")
            if not isinstance(pane, str) or len(pane) > _PANE_ID_MAX or not isinstance(extra.get("owned"), bool):
                raise bad(f"{kind} pane")
            if extra.get("status") not in ANSWER_STATUSES or not isinstance(extra.get("answer", ""), str):
                raise bad(f"{kind} state")
            if kind == "judges" and extra.get("vote", "") not in ("", *(candidate_id(i) for i in range(len(cands)))):
                # One bad vote is not a reason to hide the whole run: that
                # vote alone is void, and says why.
                extra["vote"] = ""
                extra["vote_invalid"] = "the vote names an answer this run does not have"
    rows = run.get("compare_rows", [])
    if not isinstance(rows, list) or len(rows) > MAX_COMPARE_ROWS or not all(isinstance(r, dict) for r in rows):
        raise bad("compare rows")
    return run


def answer_slot(run: dict[str, Any], sid: str) -> dict[str, Any]:
    """An answer run's answerer (A-D), judge (J1…) or merger (M1…)."""
    pool = run["judges"] if sid.startswith("J") else run["merges"] if sid.startswith("M") else run["candidates"]
    for slot in pool if isinstance(pool, list) else []:
        if slot.get("id") == sid:
            return slot
    raise ArenaError(f"no answerer {sid}")


def is_answer_run(run: dict[str, Any]) -> bool:
    return run.get("mode") == "answer"


def _code_run(run: dict[str, Any]) -> dict[str, Any]:
    """Refuse git work on an answer run: it has no worktree to work on."""
    if is_answer_run(run):
        raise ArenaError("an answer-mode run has no code to compare or merge")
    return run


def _worktree(run: dict[str, Any], path: str) -> str | None:
    """``path`` when it is a real directory exactly where start_run put it
    (no symlink anywhere in between); None when it is gone."""
    if not os.path.lexists(path):
        return None
    expected = os.path.join(os.path.realpath(run["workspace"]), *WORKTREE_DIR, f"arena-{run['id']}", os.path.basename(path))
    if os.path.islink(path) or not os.path.isdir(path) or os.path.realpath(path) != expected:
        raise ArenaError(f"arena worktree {path} is not where this run created it")
    # And it is still this repository's linked worktree: its .git is a file
    # pointing into <repo>/.git/worktrees/, so git cannot be led to another
    # repository (or up to a parent one) from here.
    dotgit = os.path.join(path, ".git")
    try:
        if os.path.islink(dotgit) or not os.path.isfile(dotgit):
            raise OSError
        with open(dotgit, encoding="utf-8") as fh:
            line = fh.read(4096).strip()
    except OSError:
        raise ArenaError(f"arena worktree {path} is no longer a git worktree") from None
    gitdir = line[len("gitdir:"):].strip() if line.startswith("gitdir:") else ""
    repo_worktrees = os.path.join(run["workspace"], ".git", "worktrees")
    try:
        # samefile, not string equality: git may spell the path in another
        # case on a case-insensitive volume.
        real = os.path.realpath(os.path.join(path, gitdir)) if gitdir else ""
        same = (
            bool(real)
            and os.path.basename(real) not in ("", ".", "..")
            and os.path.samefile(os.path.dirname(real), repo_worktrees)
        )
        if same:
            # git's own back-pointer: the admin entry names this folder's .git.
            with open(os.path.join(real, "gitdir"), encoding="utf-8") as fh:
                back = fh.read(4096).strip()
            same = bool(back) and os.path.samefile(back, dotgit)
    except OSError:
        same = False
    if not same:
        raise ArenaError(f"arena worktree {path} does not belong to this repository")
    return path


def load_run(ws: str, run_id: str) -> dict[str, Any]:
    ws = _norm_ws(ws)
    path = _record_path(ws, run_id)
    try:
        run = json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        raise ArenaError(f"no arena run {run_id}") from None
    except ValueError:
        raise ArenaError(f"arena run {run_id} record is not valid (json)") from None
    return _check_record(run, ws, run_id)


#: Tries of the record's final rename. On Windows a rename onto a file
#: another handle has open fails with PermissionError, and readers do not
#: take answer_lock (load_run on the status poll, list_runs): a filed answer
#: saved while the window polled was dropped. The reader lets go within
#: milliseconds, so wait for it, about a second at most.
_SAVE_REPLACE_TRIES = 10


def save_run(run: dict[str, Any]) -> None:
    path = _record_path(run["workspace"], run["id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(run, ensure_ascii=False, indent=1), "utf-8")
    for attempt in range(1, _SAVE_REPLACE_TRIES + 1):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == _SAVE_REPLACE_TRIES:
                raise
            time.sleep(0.02 * attempt)


def list_runs(ws: str) -> list[dict[str, Any]]:
    folder = _record_dir(_norm_ws(ws))
    runs: list[dict[str, Any]] = []
    if folder.is_dir():
        for entry in folder.glob("*.json"):
            try:
                runs.append(load_run(ws, entry.stem))
            except (OSError, ArenaError):
                continue
    runs.sort(key=lambda r: r.get("created_at", 0), reverse=True)
    return runs


def _candidate(run: dict[str, Any], cid: str) -> dict[str, Any]:
    for cand in run["candidates"]:
        if cand["id"] == cid:
            return cand
    raise ArenaError(f"no candidate {cid}")


def model_slug(agent: str, model: str) -> str:
    """Branch- and folder-safe name for a candidate: the model id, or the CLI
    when it runs on its default model."""
    raw = (model or agent or "model").strip().lower()
    slug = _SLUG_RE.sub("-", raw).strip("-.") or "model"
    return slug[:40]


def protected_patterns(ws: str) -> tuple[str, ...]:
    extra: list[str] = []
    path = _record_dir(ws) / PROJECT_PROTECTED_FILE
    try:
        for line in path.read_text("utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                extra.append(line)
    except OSError:
        pass
    return PROTECTED_PATTERNS + tuple(extra)


def is_protected(path: str, patterns: tuple[str, ...]) -> bool:
    name = path.rsplit("/", 1)[-1]
    for pat in patterns:
        if fnmatch.fnmatchcase(path, pat) or ("/" not in pat and fnmatch.fnmatchcase(name, pat)):
            return True
    return False


# ── start ────────────────────────────────────────────────────────────────────

def _clean_candidates(raw: Any) -> list[dict[str, str]]:
    if not isinstance(raw, list):
        raise ArenaError("candidates must be a list")
    picked: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ArenaError("each candidate needs an agent")
        agent = str(item.get("agent") or "").strip()
        if not agent or agent == "terminal":
            raise ArenaError("each candidate needs a CLI agent")
        picked.append({
            "agent": agent,
            "model": str(item.get("model") or "").strip(),
            "effort": str(item.get("effort") or "").strip(),
        })
    check_lineup_size(len(picked), "models")
    return picked


async def start_run(
    workspace: str,
    task: str,
    candidates: Any,
    *,
    base: str = "",
    time_limit_min: float = DEFAULT_TIME_LIMIT_MIN,
    budget_usd: float = DEFAULT_BUDGET_USD,
    check_command: str = "",
) -> dict[str, Any]:
    ws = _norm_ws(workspace)
    task = (task or "").strip()
    if not task:
        raise ArenaError("task is required")
    picked = _clean_candidates(candidates)
    if base.strip().startswith("-"):
        raise ArenaError("invalid base")
    rc, _, err = await _git(["rev-parse", "--show-toplevel"], ws)
    if rc != 0:
        raise ArenaError(f"the workspace is not a git repository ({err.strip()[:200]})")
    base_sha = (await _git_ok(["rev-parse", "--verify", f"{base.strip() or 'HEAD'}^{{commit}}"], ws)).strip()
    _, branch_out, _ = await _git(["symbolic-ref", "--quiet", "--short", "HEAD"], ws)
    base_branch = branch_out.strip()
    unread, dirty_out, _ = await _git(["status", "--porcelain", "--untracked-files=no"], ws, read=True)

    run_id = secrets.token_hex(2)
    while _record_path(ws, run_id).exists():
        run_id = secrets.token_hex(2)
    root = Path(ws, *WORKTREE_DIR, f"arena-{run_id}")
    used: set[str] = set()
    made: list[dict[str, str]] = []
    try:
        for index, cand in enumerate(picked):
            slug = model_slug(cand["agent"], cand["model"])
            if slug == "mix":
                slug = "mix-model"
            while slug in used:
                slug = f"{slug[:44]}-{index + 1}"
            used.add(slug)
            path = str(root / slug)
            branch = f"arena/{run_id}/{slug}"
            await _git_ok(["worktree", "add", "-b", branch, path, base_sha], ws)
            made.append({**cand, "id": candidate_id(index), "slug": slug, "branch": branch, "worktree": path})
    except Exception:
        for done in made:
            await _git(["worktree", "remove", "--force", done["worktree"]], ws)
            await _git(["branch", "-D", done["branch"]], ws)
        raise

    run = {
        "id": run_id,
        "workspace": ws,
        "task": task,
        "base_sha": base_sha,
        "base_branch": base_branch,
        "check_command": (check_command or "").strip(),
        "time_limit_min": max(0.0, float(time_limit_min or 0)),
        "budget_usd": max(0.0, float(budget_usd or 0)),
        "created_at": time.time(),
        "state": "running",
        "candidates": [
            {**c, "pane_id": "", "stopped": "", "rating": 0, "adopted": False}
            for c in made
        ],
        "merge": None,
        "dirty_base": bool(unread or dirty_out.strip()),
    }
    save_run(run)
    return run


def _non_negative_int(value: Any) -> int:
    try:
        number = float(value or 0)
    except (TypeError, ValueError):
        return 0
    return int(number) if math.isfinite(number) and number > 0 else 0


def _clean_answerer(item: Any) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise ArenaError("each candidate needs an agent")
    agent = str(item.get("agent") or "").strip()
    pane = str(item.get("pane_id") or "").strip()[:_PANE_ID_MAX]
    if not agent or agent == "terminal":
        raise ArenaError("each candidate needs a CLI agent")
    return {
        "agent": agent,
        "model": str(item.get("model") or "").strip(),
        "effort": str(item.get("effort") or "").strip(),
        "account": str(item.get("account") or "").strip(),
        # The dialog's estimate when the question went out, shown beside
        # the actual count on the card.
        "est_tokens": _non_negative_int(item.get("est_tokens")),
        "pane_id": pane,
        "owned": not pane,
    }


def _clean_answer_candidates(raw: Any) -> list[dict[str, Any]]:
    """The answer lineup: a CLI (with an optional model) for a pane the window
    opens for this run, or ``pane_id`` for a pane already open, which the run
    borrows and never closes."""
    if not isinstance(raw, list):
        raise ArenaError("candidates must be a list")
    picked: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        answerer = _clean_answerer(item)
        pane = answerer["pane_id"]
        if pane:
            if pane in seen:
                raise ArenaError("the same pane is picked twice")
            seen.add(pane)
        picked.append(answerer)
    check_lineup_size(len(picked), "answerers")
    return picked


def start_answer_run(
    workspace: str,
    question: str,
    candidates: Any,
    *,
    time_limit_min: float = DEFAULT_TIME_LIMIT_MIN,
    budget_usd: float = DEFAULT_BUDGET_USD,
    source_pane_id: str = "",
) -> dict[str, Any]:
    """Record an answer run. No git: the workspace need not be a repository."""
    ws = _norm_ws(workspace)
    question = (question or "").strip()
    if not question:
        raise ArenaError("question is required")
    picked = _clean_answer_candidates(candidates)
    run_id = secrets.token_hex(2)
    while _record_path(ws, run_id).exists():
        run_id = secrets.token_hex(2)
    run = {
        "id": run_id,
        "mode": "answer",
        "workspace": ws,
        "task": question,
        "source_pane_id": str(source_pane_id or "")[:_PANE_ID_MAX],
        "time_limit_min": max(0.0, float(time_limit_min or 0)),
        "budget_usd": max(0.0, float(budget_usd or 0)),
        "created_at": time.time(),
        "state": "running",
        "candidates": [
            {
                **c, "id": candidate_id(index), "status": "queued", "answer": "", "error": "",
                "tokens_base": 0, "tokens": 0, "started_at": 0.0, "finished_at": 0.0,
                "stopped": "", "rating": 0, "adopted": False, "vote": False,
            }
            for index, c in enumerate(picked)
        ],
        "judges": [],
        "merges": [],
        "compare_rows": [],
        "merge": None,
    }
    save_run(run)
    return run


def new_answer_slot(raw: Any, sid: str, kind: str) -> dict[str, Any]:
    """A judge or merger entry: one answerer, shaped like a candidate."""
    item = _clean_answerer(raw)
    return {
        **item, "id": sid, "kind": kind, "status": "queued", "answer": "", "error": "",
        "tokens_base": 0, "tokens": 0, "started_at": 0.0, "finished_at": 0.0, "stopped": "",
    }


def save_compare_rows(workspace: str, run_id: str, rows: Any) -> dict[str, Any]:
    """The compare table's user rows: a label and one note per answer."""
    if not isinstance(rows, list) or len(rows) > MAX_COMPARE_ROWS:
        raise ArenaError(f"at most {MAX_COMPARE_ROWS} rows")
    with answer_lock:
        run = load_run(workspace, run_id)
        if not is_answer_run(run):
            raise ArenaError("not an answer-mode run")
        ids = [c["id"] for c in run["candidates"]]
        clean = []
        for row in rows:
            row = row if isinstance(row, dict) else {}
            cells = row.get("cells") if isinstance(row.get("cells"), dict) else {}
            clean.append({
                "label": str(row.get("label") or "")[:_COMPARE_CELL_MAX],
                "cells": {cid: str(cells.get(cid) or "")[:_COMPARE_CELL_MAX] for cid in ids},
            })
        run["compare_rows"] = clean
        save_run(run)
    return run


def settle_answer_state(run: dict[str, Any]) -> None:
    """A running answer run is "answered" once no candidate is still out."""
    if run.get("state") == "running" and all(c["status"] in ("done", "failed") for c in run["candidates"]):
        run["state"] = "answered"


def update_candidate(workspace: str, run_id: str, cid: str, fields: dict[str, Any]) -> dict[str, Any]:
    with answer_lock:
        return _update_candidate(workspace, run_id, cid, fields)


def _update_candidate(workspace: str, run_id: str, cid: str, fields: dict[str, Any]) -> dict[str, Any]:
    run = load_run(workspace, run_id)
    cand = answer_slot(run, cid) if is_answer_run(run) else _candidate(run, cid)
    if "pane_id" in fields:
        cand["pane_id"] = str(fields["pane_id"] or "")
    if "stopped" in fields:
        stopped = str(fields["stopped"] or "")
        if stopped not in _STOPPED:
            raise ArenaError("invalid stop reason")
        cand["stopped"] = stopped
    if "rating" in fields:
        cand["rating"] = max(0, min(5, int(fields["rating"] or 0)))
    if "vote" in fields:
        cand["vote"] = bool(fields["vote"])
    if "adopted" in fields:
        adopted = bool(fields["adopted"])
        if adopted:
            for other in [*run["candidates"], *run.get("merges", []), *run.get("judges", [])]:
                other["adopted"] = False
        cand["adopted"] = adopted
    if "adopted_to" in fields:
        dest = str(fields["adopted_to"] or "")
        if dest not in ADOPT_DESTINATIONS:
            raise ArenaError("invalid destination")
        cand["adopted_to"] = dest
    save_run(run)
    return run


# ── status / compare ─────────────────────────────────────────────────────────

async def _changed_files(
    run: dict[str, Any], cand: dict[str, Any], patterns: tuple[str, ...], not_looked: list[str],
    unread: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Every file the candidate's worktree differs from the base on:
    committed, uncommitted and untracked alike. *not_looked* takes the
    repositories inside it that were not looked into, *unread* the candidate
    when git could not list all of it."""
    base_sha = run["base_sha"]
    wt = _worktree(run, cand["worktree"])
    if wt is None:
        return []
    files: dict[str, dict[str, Any]] = {}
    failed, numstat, _ = await _git(["-c", "core.quotepath=off", "diff", "--numstat", "-z", base_sha], wt, read=True)
    _, names, _ = await _git(["-c", "core.quotepath=off", "diff", "--name-status", "-z", base_sha], wt, read=True, not_looked=not_looked)
    status_of: dict[str, str] = {}
    parts = names.split("\0")
    i = 0
    while i + 1 < len(parts):
        code = parts[i]
        if code[:1] in ("R", "C"):
            status_of[parts[i + 2] if i + 2 < len(parts) else parts[i + 1]] = "R"
            i += 3
        else:
            status_of[parts[i + 1]] = code[:1]
            i += 2
    tokens = numstat.split("\0")
    j = 0
    while j < len(tokens):
        row = tokens[j]
        if not row:
            j += 1
            continue
        cols = row.split("\t")
        if len(cols) == 3 and cols[2] == "" and j + 2 < len(tokens):
            path = tokens[j + 2]  # rename: "\0old\0new"
            j += 3
        else:
            path = cols[2] if len(cols) == 3 else ""
            j += 1
        if not path:
            continue
        added = int(cols[0]) if cols[0].isdigit() else 0
        deleted = int(cols[1]) if cols[1].isdigit() else 0
        files[path] = {"path": path, "added": added, "deleted": deleted,
                       "status": status_of.get(path, "M"), "binary": cols[0] == "-"}
    rc, untracked, _ = await _git(["-c", "core.quotepath=off", "ls-files", "--others", "--exclude-standard", "-z"], wt, read=True)
    if (failed or rc) and unread is not None:
        unread.append(cand["id"])
    for path in filter(None, untracked.split("\0")):
        added = await asyncio.to_thread(_count_lines, os.path.join(wt, path))
        files[path] = {"path": path, "added": added, "deleted": 0, "status": "A", "binary": False}
    out = sorted(files.values(), key=lambda f: f["path"])
    for f in out:
        f["protected"] = is_protected(f["path"], patterns)
    return out


def _count_lines(path: str) -> int:
    """Lines in an untracked file, reading regular files only: a FIFO or a
    symlink planted in the worktree must not block or redirect the read."""
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return 0
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb") as fh:
            return fh.read(2_000_000).count(b"\n")
    except OSError:
        return 0


def _spend(cost_ledger: Any, worktree: str) -> dict[str, Any]:
    """Tokens and dollars spent inside one worktree, read from the ledger."""
    blank = {"usd": 0.0, "tokens": 0, "unpriced_calls": 0, "available": False}
    if cost_ledger is None or not getattr(cost_ledger, "enabled", False):
        return blank
    try:
        report = cost_ledger.report("cwd", cwd=worktree)
    except ValueError:
        return blank
    usd = 0.0
    tokens = unpriced = 0
    for group in report.get("groups", []):
        usd += float(group.get("usd") or 0)
        unpriced += int(group.get("unpriced_calls") or 0)
        tokens += sum(int(group.get(k) or 0) for k in (
            "input", "output", "cache_read", "cache_write_5m", "cache_write_1h"))
    return {"usd": round(usd, 4), "tokens": tokens, "unpriced_calls": unpriced, "available": True}


def pane_tokens(cost_ledger: Any, pane_id: str) -> int | None:
    """Every token the ledger has filed under one pane; None when it cannot say."""
    if not pane_id or cost_ledger is None or not getattr(cost_ledger, "enabled", False):
        return None
    try:
        report = cost_ledger.report("pane", pane=pane_id)
    except ValueError:
        return None
    return sum(
        int(group.get(k) or 0)
        for group in report.get("groups", [])
        for k in ("input", "output", "cache_read", "cache_write_5m", "cache_write_1h")
    )


def _answer_status_locked(workspace: str, run_id: str, cost_ledger: Any) -> dict[str, Any]:
    with answer_lock:
        return _answer_status(load_run(workspace, run_id), cost_ledger)


def _answer_status(run: dict[str, Any], cost_ledger: Any) -> dict[str, Any]:
    """Per candidate: its tokens since the question went in (the ledger lags
    the turn end, so a done candidate's count can still grow on a later poll)
    and its time, finished or so far."""
    now = time.time()
    elapsed = now - float(run.get("created_at") or now)
    limit_s = float(run.get("time_limit_min") or 0) * 60
    rows = []
    changed = False
    for cand in run["candidates"]:
        started = float(cand.get("started_at") or 0)
        if _settle_tokens(cand, cost_ledger, now):
            changed = True
        end = float(cand.get("finished_at") or 0) or now
        rows.append({
            "id": cand["id"],
            "status": cand["status"],
            "tokens": int(cand.get("tokens") or 0),
            "elapsed_s": round(end - started, 1) if started else 0.0,
            "over_time": bool(limit_s) and cand["status"] in ("queued", "answering") and elapsed >= limit_s,
        })
    extras = []
    for slot in [*run.get("judges", []), *run.get("merges", [])]:
        if _settle_tokens(slot, cost_ledger, now):
            changed = True
        started = float(slot.get("started_at") or 0)
        end = float(slot.get("finished_at") or 0) or now
        extras.append({"id": slot["id"], "status": slot["status"], "tokens": int(slot.get("tokens") or 0),
                       "elapsed_s": round(end - started, 1) if started else 0.0})
    if changed:
        save_run(run)
    return {"run": run, "elapsed_s": round(elapsed, 1), "candidates": rows, "extras": extras}


def _settle_tokens(slot: dict[str, Any], cost_ledger: Any, now: float) -> bool:
    """Bring one answerer's token count up to the ledger while it may still
    move (answering, or within TOKEN_SETTLE_GRACE_S of its answer); whether
    it changed."""
    finished = float(slot.get("finished_at") or 0)
    settling = slot["status"] == "answering" or (
        slot["status"] == "done" and now - finished <= TOKEN_SETTLE_GRACE_S)
    if not settling or not slot.get("pane_id"):
        return False
    total = pane_tokens(cost_ledger, slot["pane_id"])
    if total is None:
        return False
    spent = max(0, total - int(slot.get("tokens_base") or 0))
    if spent == slot.get("tokens"):
        return False
    slot["tokens"] = spent
    return True


async def run_status(workspace: str, run_id: str, cost_ledger: Any) -> dict[str, Any]:
    run = load_run(workspace, run_id)
    if is_answer_run(run):
        return await asyncio.to_thread(_answer_status_locked, workspace, run_id, cost_ledger)
    patterns = protected_patterns(run["workspace"])
    elapsed = time.time() - float(run.get("created_at") or time.time())
    limit_s = float(run.get("time_limit_min") or 0) * 60
    budget = float(run.get("budget_usd") or 0)
    rows = []
    for cand in run["candidates"]:
        not_looked: list[str] = []
        files = await _changed_files(run, cand, patterns, not_looked)
        spend = await asyncio.to_thread(_spend, cost_ledger, cand["worktree"])
        rows.append({
            "id": cand["id"],
            "files": len(files),
            **({"not_looked": not_looked} if not_looked else {}),
            "added": sum(f["added"] for f in files),
            "deleted": sum(f["deleted"] for f in files),
            "protected": [f["path"] for f in files if f["protected"]],
            "spend": spend,
            "over_time": bool(limit_s) and elapsed >= limit_s,
            "over_budget": bool(budget) and spend["usd"] >= budget,
        })
    return {"run": run, "elapsed_s": round(elapsed, 1), "candidates": rows}


async def compare(workspace: str, run_id: str) -> dict[str, Any]:
    run = _code_run(load_run(workspace, run_id))
    patterns = protected_patterns(run["workspace"])
    per: dict[str, list[dict[str, Any]]] = {}
    not_looked: dict[str, list[str]] = {}
    unread: list[str] = []
    for cand in run["candidates"]:
        per[cand["id"]] = await _changed_files(run, cand, patterns, not_looked.setdefault(cand["id"], []), unread)
    paths = sorted({f["path"] for files in per.values() for f in files})
    table = []
    for path in paths:
        row: dict[str, Any] = {"path": path, "protected": is_protected(path, patterns), "by": {}}
        for cid, files in per.items():
            hit = next((f for f in files if f["path"] == path), None)
            if hit:
                row["by"][cid] = {k: hit[k] for k in ("added", "deleted", "status", "binary")}
        table.append(row)
    not_looked = {cid: names for cid, names in not_looked.items() if names}
    return {
        "run": run, "files": table,
        **({"not_looked": not_looked} if not_looked else {}), **({"unread": unread} if unread else {}),
    }


async def file_diff(workspace: str, run_id: str, cid: str, path: str) -> dict[str, Any]:
    run = _code_run(load_run(workspace, run_id))
    cand = _candidate(run, cid)
    wt = _worktree(run, cand["worktree"])
    if wt is None:
        return {"diff": "", "truncated": False}
    if not path or path.startswith("-") or ".." in Path(path).parts or os.path.isabs(path):
        raise ArenaError("invalid path")
    rc, out, _ = await _git(["-c", "core.quotepath=off", "diff", run["base_sha"], "--", path], wt, read=True)
    full = os.path.join(wt, path)
    if not out.strip() and os.path.lexists(full) and stat.S_ISREG(os.lstat(full).st_mode):
        # Untracked: diff it against nothing.
        rc, out, _ = await _git(["diff", "--no-index", "--", os.devnull, path], wt, read=True)
    truncated = len(out) > _DIFF_CAP
    return {"diff": out[:_DIFF_CAP], "truncated": truncated}


# ── merge / cleanup ──────────────────────────────────────────────────────────

async def _commit_worktree(wt: str, message: str) -> None:
    """Commit whatever the candidate left uncommitted, so its branch holds it."""
    rc, dirty, err = await _git(["status", "--porcelain"], wt, read=True)
    if rc != 0:
        raise ArenaError(err.strip() or "git status failed")
    if not dirty.strip():
        return
    args, refused = await git_read_settings.for_adding(["add", "-A"], wt, run_allowlisted_text)
    if refused:
        raise ArenaError(refused)
    await _git_ok(args, wt)
    rc, out, err = await _git_commit(message, wt)
    if rc != 0:
        raise ArenaError((err or out).strip() or "git commit failed")


async def merge_preview(workspace: str, run_id: str) -> dict[str, Any]:
    """What a merge would land on: the main checkout's branch and cleanliness,
    and the commits the base branch gained since the run started."""
    run = _code_run(load_run(workspace, run_id))
    ws = run["workspace"]
    _, branch_out, _ = await _git(["symbolic-ref", "--quiet", "--short", "HEAD"], ws)
    not_looked: list[str] = []
    rc, dirty, err = await _git(["status", "--porcelain", "--untracked-files=no"], ws, read=True, not_looked=not_looked)
    if rc != 0:
        raise ArenaError(err.strip() or "git status failed")
    _, ahead, _ = await _git(["log", "--oneline", f"{run['base_sha']}..HEAD"], ws, read=True)
    return {
        "branch": branch_out.strip(),
        "expected_branch": run.get("base_branch", ""),
        "dirty": bool(dirty.strip()),
        **({"not_looked": not_looked} if not_looked else {}),
        "new_commits": [line for line in ahead.splitlines() if line.strip()][:50],
    }


async def _conflict_files(ws: str) -> list[str]:
    _, out, _ = await _git(["-c", "core.quotepath=off", "diff", "--name-only", "--diff-filter=U"], ws, read=True)
    return [p for p in out.splitlines() if p.strip()]


async def _build_mix(run: dict[str, Any], picks: dict[str, str]) -> dict[str, Any]:
    """A new branch from the base with each file taken from the candidate the
    user picked for it. Returns a pseudo candidate for the merge step."""
    ws = run["workspace"]
    wt = str(Path(ws, *WORKTREE_DIR, f"arena-{run['id']}", "mix"))
    branch = f"arena/{run['id']}/mix"
    if _worktree(run, wt) is None:
        await _git_ok(["worktree", "add", "-b", branch, wt, run["base_sha"]], ws)
    for path, cid in sorted(picks.items()):
        if not cid:
            continue
        if path.startswith("-") or ".." in Path(path).parts or os.path.isabs(path):
            raise ArenaError(f"invalid path {path}")
        cand = _candidate(run, cid)
        rc, _, _ = await _git(["cat-file", "-e", f"{cand['branch']}:{path}"], ws)
        if rc == 0:
            await _git_ok(["checkout", cand["branch"], "--", path], wt)
        else:
            await _git(["rm", "-q", "--ignore-unmatch", "--", path], wt)
    await _commit_worktree(wt, f"arena({run['id']}): mix")
    return {"id": "mix", "branch": branch, "worktree": wt, "model": "mix", "agent": ""}


async def merge(
    workspace: str,
    run_id: str,
    *,
    candidate: str,
    mode: str,
    picks: dict[str, str] | None = None,
    message: str = "",
) -> dict[str, Any]:
    if mode not in MERGE_MODES:
        raise ArenaError(f"mode must be one of {', '.join(MERGE_MODES)}")
    run = _code_run(load_run(workspace, run_id))
    ws = run["workspace"]
    for cand in run["candidates"]:
        if _worktree(run, cand["worktree"]):
            await _commit_worktree(cand["worktree"], f"arena({run_id}): candidate {cand['id']} {cand['model'] or cand['agent']}")
    if candidate == "mix":
        chosen = await _build_mix(run, picks or {})
    else:
        chosen = _candidate(run, candidate)
    result: dict[str, Any] = {"ok": True, "branch": chosen["branch"], "mode": mode, "conflict_files": []}
    if mode != "branch":
        preview = await merge_preview(ws, run_id)
        if preview["dirty"]:
            raise ArenaError("the main checkout has uncommitted changes; commit or discard them first")
        if run.get("base_branch") and preview["branch"] != run["base_branch"]:
            raise ArenaError(f"the main checkout is on {preview['branch'] or 'a detached HEAD'}, not {run['base_branch']}")
        label = chosen["model"] or chosen["agent"]
        subject = (message or run["task"].splitlines()[0])[:72].strip() or f"arena {run_id}"
        body = f"{subject}\n\nModel arena run {run_id}: candidate {chosen['id']} ({label})."
        if mode == "squash":
            rc, out, err = await _git(["merge", "--squash", chosen["branch"]], ws)
            if rc == 0:
                rc, out, err = await _git_commit(body, ws)
        else:
            # git merge does not read a message from standard input.
            with cli_stdin_prompt.private_file(".txt", body) as name:
                rc, out, err = await _git(["merge", "--no-ff", "-F", name, chosen["branch"]], ws)
        if rc != 0:
            conflicts = await _conflict_files(ws)
            result.update(ok=False, conflict_files=conflicts, error=(err or out).strip())
        else:
            _, head, _ = await _git(["rev-parse", "HEAD"], ws)
            result["commit"] = head.strip()
    run["merge"] = {k: result.get(k) for k in ("mode", "branch", "commit", "ok")} | {
        "candidate": chosen["id"], "at": time.time()}
    if result["ok"]:
        run["state"] = "merged" if mode != "branch" else "kept"
    save_run(run)
    result["run"] = run
    return result


async def cleanup(workspace: str, run_id: str, *, worktrees: bool = True, branches: bool = True, keep_branch: str = "") -> dict[str, Any]:
    """Remove the run's worktrees and local branches. ``keep_branch`` survives
    (the branch a "keep branch only" merge left for later)."""
    run = load_run(workspace, run_id)
    if is_answer_run(run):
        from . import arena_answers

        # Nothing on disk but the record; closing the panes is the window's.
        # No reply is filed into a closed run.
        arena_answers.unarm_run(run["workspace"], run_id)
        with answer_lock:
            run = load_run(workspace, run_id)
            if run.get("state") in ("running", "answered"):
                run["state"] = "closed"
            run["cleaned"] = {"worktrees": False, "branches": False, "at": time.time()}
            save_run(run)
        return {"ok": True, "removed": [], "errors": [], "run": run}
    ws = run["workspace"]
    removed: list[str] = []
    errors: list[str] = []
    entries = list(run["candidates"])
    mix_wt = str(Path(ws, *WORKTREE_DIR, f"arena-{run_id}", "mix"))
    entries.append({"worktree": mix_wt, "branch": f"arena/{run_id}/mix"})
    if worktrees:
        for entry in entries:
            if _worktree(run, entry["worktree"]):
                rc, _, err = await _git(["worktree", "remove", "--force", entry["worktree"]], ws)
                if rc == 0:
                    removed.append(entry["worktree"])
                else:
                    errors.append(err.strip())
        await _git(["worktree", "prune"], ws)
        root = Path(ws, *WORKTREE_DIR, f"arena-{run_id}")
        if root.is_dir() and not any(root.iterdir()):
            shutil.rmtree(root, ignore_errors=True)
    if branches:
        for entry in entries:
            if entry["branch"] == keep_branch:
                continue
            rc, _, _ = await _git(["rev-parse", "--verify", "--quiet", f"refs/heads/{entry['branch']}"], ws)
            if rc != 0:
                continue
            rc, _, err = await _git(["branch", "-D", entry["branch"]], ws)
            if rc == 0:
                removed.append(entry["branch"])
            else:
                errors.append(err.strip())
    if worktrees and run.get("state") == "running":
        run["state"] = "closed"
    run["cleaned"] = {"worktrees": worktrees, "branches": branches, "at": time.time()}
    save_run(run)
    return {"ok": not errors, "removed": removed, "errors": errors, "run": run}


# ── ws handlers ──────────────────────────────────────────────────────────────

async def _answer(session: "Session", msg_id: str, msg_type: str, work: Callable[[], Any]) -> None:
    try:
        result = await work()
        if isinstance(result, list):
            result = {"runs": result}
        result.setdefault("ok", True)
    except ArenaError as err:
        result = {"ok": False, "error": str(err)}
    except FsError as err:
        # A refused plan write: its code (host_unavailable, ...) is what the
        # window words for the user.
        result = {"ok": False, "error": str(err), "error_code": err.code or ""}
    except Exception as err:  # noqa: BLE001
        log.exception("arena request %s failed", msg_type)
        result = {"ok": False, "error": str(err) or err.__class__.__name__}
    await session.send_json(make_response(msg_id, msg_type, result))


def _ws(payload: dict) -> str:
    return str(payload.get("workspace_path") or "")


def _rid(payload: dict) -> str:
    return str(payload.get("run_id") or "")


async def ws_start(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    async def work() -> dict[str, Any]:
        if payload.get("mode") == "answer":
            return {"run": start_answer_run(
                _ws(payload), str(payload.get("task") or ""), payload.get("candidates"),
                time_limit_min=float(payload.get("time_limit_min", DEFAULT_TIME_LIMIT_MIN) or 0),
                budget_usd=float(payload.get("budget_usd", DEFAULT_BUDGET_USD) or 0),
                source_pane_id=str(payload.get("source_pane_id") or ""),
            )}
        run = await start_run(
            _ws(payload), str(payload.get("task") or ""), payload.get("candidates"),
            base=str(payload.get("base") or ""),
            time_limit_min=float(payload.get("time_limit_min", DEFAULT_TIME_LIMIT_MIN) or 0),
            budget_usd=float(payload.get("budget_usd", DEFAULT_BUDGET_USD) or 0),
            check_command=str(payload.get("check_command") or ""),
        )
        return {"run": run}
    await _answer(session, msg_id, msg_type, work)


async def ws_list(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    async def work() -> list[dict[str, Any]]:
        return list_runs(_ws(payload))
    await _answer(session, msg_id, msg_type, work)


async def ws_update(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    async def work() -> dict[str, Any]:
        fields = {k: payload[k] for k in ("pane_id", "stopped", "rating", "adopted", "adopted_to", "vote") if k in payload}
        return {"run": update_candidate(_ws(payload), _rid(payload), str(payload.get("candidate") or ""), fields)}
    await _answer(session, msg_id, msg_type, work)


async def ws_status(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    from . import app

    async def work() -> dict[str, Any]:
        return await run_status(_ws(payload), _rid(payload), getattr(app, "cost_ledger", None))
    await _answer(session, msg_id, msg_type, work)


async def ws_compare(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    async def work() -> dict[str, Any]:
        return await compare(_ws(payload), _rid(payload))
    await _answer(session, msg_id, msg_type, work)


async def ws_file_diff(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    async def work() -> dict[str, Any]:
        return await file_diff(_ws(payload), _rid(payload), str(payload.get("candidate") or ""), str(payload.get("path") or ""))
    await _answer(session, msg_id, msg_type, work)


async def ws_merge_preview(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    async def work() -> dict[str, Any]:
        return await merge_preview(_ws(payload), _rid(payload))
    await _answer(session, msg_id, msg_type, work)


async def ws_merge(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    from . import app
    from .ipc import make_event

    async def work() -> dict[str, Any]:
        picks = payload.get("picks") if isinstance(payload.get("picks"), dict) else None
        result = await merge(
            _ws(payload), _rid(payload),
            candidate=str(payload.get("candidate") or ""),
            mode=str(payload.get("mode") or ""),
            picks={str(k): str(v or "") for k, v in (picks or {}).items()},
            message=str(payload.get("message") or ""),
        )
        asyncio.create_task(app.broadcast(make_event("git.changed", {"workspace_path": result["run"]["workspace"]})))
        return result
    await _answer(session, msg_id, msg_type, work)


async def ws_cleanup(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    async def work() -> dict[str, Any]:
        return await cleanup(
            _ws(payload), _rid(payload),
            worktrees=bool(payload.get("worktrees", True)),
            branches=bool(payload.get("branches", True)),
            keep_branch=str(payload.get("keep_branch") or ""),
        )
    await _answer(session, msg_id, msg_type, work)


async def ws_answer_arm(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    from . import app, arena_answers

    async def work() -> dict[str, Any]:
        return {"run": await arena_answers.arm_async(
            _ws(payload), _rid(payload), str(payload.get("candidate") or ""),
            str(payload.get("pane_id") or ""), getattr(app, "cost_ledger", None),
        )}
    await _answer(session, msg_id, msg_type, work)


async def ws_answer_fail(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    from . import arena_answers

    async def work() -> dict[str, Any]:
        return {"run": await asyncio.to_thread(
            arena_answers.fail, _ws(payload), _rid(payload), str(payload.get("candidate") or ""),
            str(payload.get("reason") or ""), str(payload.get("stopped") or ""),
        )}
    await _answer(session, msg_id, msg_type, work)


async def ws_estimate(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    """Ask several: tokens, price and account quota per answerer before the
    question is sent (arena_estimate.py). Read only."""
    from . import app, arena_estimate
    from .usage_service import service

    async def work() -> dict[str, Any]:
        doc = await asyncio.to_thread(app.cli_profiles_store.list)
        return await arena_estimate.estimate(
            str(payload.get("task") or ""), payload.get("candidates"),
            budget_usd=float(payload.get("budget_usd") or 0),
            cost_ledger=getattr(app, "cost_ledger", None),
            profiles_doc=doc,
            account_snapshots=service.account_snapshots,
            live_snapshots=service.snapshots,
            failover=getattr(app, "quota_failover", None),
            now=time.time(),
        )
    await _answer(session, msg_id, msg_type, work)


def _answerer(payload: dict) -> dict[str, Any]:
    return {k: payload.get(k) for k in ("agent", "model", "account", "pane_id", "est_tokens")}


async def ws_judge_start(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    """Ask several: add a judge to the run; the answer carries the prompt the
    window types into the judge's pane (then arms it like an answerer)."""
    from . import arena_review

    async def work() -> dict[str, Any]:
        return await asyncio.to_thread(arena_review.start_judge, _ws(payload), _rid(payload), _answerer(payload))
    await _answer(session, msg_id, msg_type, work)


async def ws_merge_start(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    from . import arena_review

    async def work() -> dict[str, Any]:
        return await asyncio.to_thread(
            arena_review.start_merge, _ws(payload), _rid(payload), _answerer(payload),
            str(payload.get("instruction") or ""),
        )
    await _answer(session, msg_id, msg_type, work)


async def ws_compare_save(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    async def work() -> dict[str, Any]:
        return {"run": await asyncio.to_thread(save_compare_rows, _ws(payload), _rid(payload), payload.get("rows"))}
    await _answer(session, msg_id, msg_type, work)


async def ws_save_plan(session: "Session", msg_id: str, msg_type: str, payload: dict) -> None:
    from . import arena_review

    async def work() -> dict[str, Any]:
        return await arena_review.save_answer_plan(_ws(payload), _rid(payload), str(payload.get("candidate") or ""))
    await _answer(session, msg_id, msg_type, work)


MESSAGE_HANDLERS: dict[str, Callable[..., Any]] = {
    "arena.answer_save_plan": ws_save_plan,
    "arena.judge_start": ws_judge_start,
    "arena.merge_start": ws_merge_start,
    "arena.answer_compare_save": ws_compare_save,
    "arena.estimate": ws_estimate,
    "arena.answer_arm": ws_answer_arm,
    "arena.answer_fail": ws_answer_fail,
    "arena.start": ws_start,
    "arena.list": ws_list,
    "arena.update": ws_update,
    "arena.status": ws_status,
    "arena.compare": ws_compare,
    "arena.file_diff": ws_file_diff,
    "arena.merge_preview": ws_merge_preview,
    "arena.merge": ws_merge,
    "arena.cleanup": ws_cleanup,
}
