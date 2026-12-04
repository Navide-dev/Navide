"""Plan version history: record a version whenever a plan document changes.

Versions live in ``<workspace>/.agent-team/plans/.history/<plan-stem>/`` and
are named ``<YYYYMMDDTHHMMSS>_<stage><suffix>`` where the suffix follows the
source document: ``.html`` for HTML plans and ``.plan.md`` for markdown plans.
Recording, the ``index.jsonl`` beside them and retention live in
:mod:`plan_versions`, shared with the Plans backend. This module is the
filesystem-driven side (see the plans sink wired to GitWatcher in app.py): it
sees every writer, agent CLIs editing the file directly included, and records
their changes as ``external`` versions. The Plans backend records its own
writes with their author; a write both see is stored once. The first version
of a plan is its baseline, and a change of stage is always its own version.

Only ``.agent-team/plans/`` is scanned; ``.cursor/plans`` stays frozen legacy
per ``_spec.md`` and is intentionally out of scope (new plans land in
``.agent-team/plans``). Both HTML and markdown snapshots gate on "has a stage",
so stage-less legacy docs are never snapshotted regardless of location.

The ``.history`` directory starts with a dot, so ``fs_service.list_dir``
hides it from default listings and the PlansPane never shows it as a plan.

Lives in the shared SDK layer so the Plans plugin backend can bundle it and
take the filesystem-driven snapshots over (``backend.provides`` names
``plans.history``). Until a first-party Plans package does, the core backend
runs it, under the old ``agent_team_backend.plan_history`` name.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path

from . import plan_meta, plan_versions

log = logging.getLogger("agent_team_backend.plan_history")

#: The project data directory plans live under (``projects.PROJECT_DIR_NAME``).
PROJECT_DIR_NAME = ".agent-team"

_PLANS_DIR_NAME = "plans"
HISTORY_DIR_NAME = plan_versions.HISTORY_DIR_NAME

_STAGES = plan_meta.PLAN_STAGES

_HTML_SUFFIX = ".html"
_MD_SUFFIX = ".plan.md"

# Top-level `stage:` line inside YAML frontmatter. Anchored at line start
# (MULTILINE) so an indented `stage:` nested under some other key can never
# match — only the document-level stage counts.
_MD_FRONTMATTER_RE = re.compile(r"^---\r?\n(.*?)\r?\n---", re.DOTALL)
_MD_STAGE_LINE_RE = re.compile(r"^stage:[ \t]*(.+?)[ \t]*$", re.MULTILINE)


# ── Nested plan roots ───────────────────────────────────────────────────────
# A workspace is whatever folder the user opened, which is often a container
# holding the actual project(s) — the plans of a repo one level down would
# otherwise be invisible. Nested git repositories are treated as plan roots of
# their own: git already draws the project boundary the agents work against.
#
# Bounded on purpose. Depth 2 covers `<ws>/<repo>` and the usual monorepo
# `<ws>/<container>/<repo>` shape; noise directories are pruned so a scan never
# walks node_modules or a build tree.
_MAX_ROOT_DEPTH = 2

# Mirrors fs_service._NOISE_SEGMENTS (minus `.git`, which is the marker here).
_NOISE_SEGMENTS = frozenset({
    "node_modules", ".venv", "venv", "__pycache__", "dist", "build", "out",
    "target", ".next", ".nuxt", ".turbo", ".cache", ".mypy_cache",
    ".pytest_cache", ".ruff_cache", ".idea", ".gradle",
})

# Backstop for a pathological tree (thousands of sibling repos).
_MAX_NESTED_ROOTS = 50

# Maximum candidate directory entries scanned per directory level per data contract fixture.
_MAX_DIRECTORY_ENTRIES = 2000
_MAX_NESTED_CANDIDATES = 2000


def find_nested_plan_roots(root: Path) -> list[str]:
    """Relative paths of nested git repositories, breadth-first and bounded.

    Only a real clone counts — a ``.git`` *directory*. A ``.git`` file marks a
    linked worktree or a submodule: a worktree is another checkout of a
    repository already listed, so honouring it would show every one of its plans
    a second time (once per branch checked out), and a submodule's documents
    belong to a third party.

    A repository is a leaf: the walk does not descend into one, so a vendored
    checkout cannot flood the list either. Shared with plan history so snapshot
    coverage and list coverage can never drift apart.
    """
    found: list[str] = []
    frontier: list[tuple[Path, int]] = [(root, 0)]
    visited = 0
    while frontier and len(found) < _MAX_NESTED_ROOTS and visited < _MAX_NESTED_CANDIDATES:
        current, depth = frontier.pop(0)
        if depth >= _MAX_ROOT_DEPTH:
            continue
        try:
            with os.scandir(current) as it:
                candidates = [
                    de
                    for de in it
                    if de.is_dir()
                    and not de.name.startswith(".")
                    and de.name not in _NOISE_SEGMENTS
                ]
            candidates.sort(key=lambda de: de.name.encode("utf-8"))
            children = candidates[:_MAX_DIRECTORY_ENTRIES]
        except (OSError, ValueError):
            continue
        for de in children:
            if len(found) >= _MAX_NESTED_ROOTS or visited >= _MAX_NESTED_CANDIDATES:
                break
            visited += 1
            child = Path(de.path)
            if (child / ".git").is_dir():
                found.append(child.relative_to(root).as_posix())
            else:
                frontier.append((child, depth + 1))
    return found


def parse_plan_stage(content: str) -> str | None:
    """Extract the ``stage`` from a plan document's plan-meta JSON island.

    Returns ``None`` when the island is missing, the JSON is malformed, or
    the stage is not one of the spec's values — callers treat such files as
    plain docs and never snapshot them.
    """
    raw = plan_meta.parse_plan_meta(content)
    stage = raw.get("stage") if raw is not None else None
    if isinstance(stage, str) and stage in _STAGES:
        return stage
    return None


def parse_plan_stage_md(content: str) -> str | None:
    """Extract the ``stage`` from a ``.plan.md`` file's YAML frontmatter.

    Robust line parse (no yaml dependency): the frontmatter is the block
    between the leading ``---`` and the next ``---`` line, and the stage is the
    value of the top-level ``stage:`` key. Returns ``None`` when there is no
    frontmatter, no ``stage`` key, or the value is not a spec stage — the
    markdown analogue of "no stage → no snapshot", keeping legacy ``.plan.md``
    files (which carry no stage) safe.
    """
    if not content.startswith("---"):
        return None
    fm = _MD_FRONTMATTER_RE.match(content)
    if fm is None:
        return None
    line = _MD_STAGE_LINE_RE.search(fm.group(1))
    if line is None:
        return None
    stage = line.group(1).strip().strip("\"'")
    return stage if stage in _STAGES else None


def _snapshot_stage(name: str, suffix: str) -> str | None:
    """Stage encoded in a snapshot filename ``<ts>_<stage><suffix>``."""
    if not name.endswith(suffix) or "_" not in name:
        return None
    return name[: -len(suffix)].split("_", 1)[1]


def snapshot_plans(workspace_path: str) -> list[str]:
    """Scan every plans dir in the workspace; record a version of each plan
    whose bytes differ from its newest version (or that has no history yet).

    Covers the workspace's own plans dir and those of nested plan roots, matching
    what the plans list surfaces — a plan the user can see and stage must get a
    snapshot like any other.

    Returns workspace-relative POSIX paths of the snapshots created. Never
    raises: unreadable or meta-less files are skipped.
    """
    root = Path(workspace_path)
    created: list[str] = []
    for rel_root in ["", *find_nested_plan_roots(root)]:
        base = root / rel_root if rel_root else root
        created.extend(_snapshot_plans_dir(base / PROJECT_DIR_NAME / _PLANS_DIR_NAME, root))
    return created


def _snapshot_plans_dir(plans_dir: Path, workspace_root: Path) -> list[str]:
    """Snapshot every staged plan in one plans directory."""
    if not plans_dir.is_dir():
        return []
    created: list[str] = []
    # (path, suffix, stage-parser) for both plan formats, ordered by filename so
    # snapshot creation is deterministic. `.plan.md` files never match `*.html`
    # and vice-versa, so the two globs are disjoint.
    plans: list[tuple[Path, str]] = [
        (p, _HTML_SUFFIX) for p in plans_dir.glob("*.html")
    ] + [(p, _MD_SUFFIX) for p in plans_dir.glob("*.plan.md")]
    for plan, suffix in sorted(plans, key=lambda t: t[0].name):
        name = plan.name
        if name.startswith(("_", ".")) or not plan.is_file():
            continue
        try:
            data = plan.read_bytes()
        except OSError:
            continue
        content = data.decode("utf-8", errors="replace")
        stage = parse_plan_stage(content) if suffix == _HTML_SUFFIX else parse_plan_stage_md(content)
        if stage is None:
            continue
        try:
            version = plan_versions.record_version(
                plan, data, stage=stage, author={"kind": "external"}, reason="external", warn=log.warning,
            )
        except (OSError, ValueError) as err:
            log.warning("plan snapshot failed for %s: %s", plan, err)
            continue
        if version is not None:
            target = plan_versions.history_dir_for(plan) / version
            created.append(target.relative_to(workspace_root).as_posix())
    return created


def _prune(history_dir: Path, suffix: str) -> None:
    """Apply the shared retention rules to one history directory (both plan
    formats share it; ``suffix`` is kept for existing callers)."""
    plan_versions.prune_history(history_dir, warn=log.warning)
