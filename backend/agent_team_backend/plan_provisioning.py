"""Provision plan-document infrastructure into a workspace.

Called from the workspace-registration funnel (app._register_workspace_and_
backfill), which every workspace-open path passes through. Copies the bundled
``plan_assets/_spec.md`` and ``_template.html`` into
``<workspace>/.agent-team/plans/`` so any CLI agent opened in the workspace
can discover the plan rules. Idempotent: missing files are filled in, and an
existing spec is replaced only when it is byte-for-byte a spec an earlier
Navide provisioned (so it picks up a newer spec-version); a spec anyone edited
is never overwritten, nor is the template. Failures are logged and swallowed so
provisioning can never block opening a workspace.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

from .plan_index import resolve_plan_root
from .projects import ensure_workspace_data_dir

logger = logging.getLogger(__name__)

_ASSETS_DIR = Path(__file__).parent / "plan_assets"
SPEC_FILENAME = "_spec.md"
TEMPLATE_FILENAME = "_template.html"
_WORKSPACE_NAME_PLACEHOLDER = "{{WORKSPACE_NAME}}"

#: sha256 of every ``_spec.md`` an earlier Navide shipped (spec-versions 1 and
#: 2). A workspace spec matching one of these was never edited, so it is
#: upgraded to the bundled one; anything else is the user's and is left alone.
#: When the bundled spec changes, add the sha256 of the version it replaces.
_SUPERSEDED_SPEC_SHA256 = frozenset({
    "1c6b983edea8c678f83ac4ac99e0afb808f84352d582b9da0b09936dc9ceac85",
    "20b8568f56cb424b0d7752a27d1b7774343a8393e81f07671deef7be1982c2e6",
    "75805cbc4d7d0b24f69cd26d0850bc9800f1b484b342ac7403f7d1c5bd92fde3",
    "8bb3412db0a590675c772c752d33ddabf57378f455b64b032bbadc5ab781de1d",
    "9c37aeb03c06cb14c75754e48fe1862d288e383cf5a393fd8abd57a43776dda6",
    "bd15daca68c92342eab781861f461894822d9de64070659fef06709c69cfd129",
    "c97b8105c388c5471061ae5ceb57f36ca9b47d4c46e7055a623edba22ca0a543",
    "d839ed60c4b45c1a6bdf92c0c77c82ab9bb27e496eea6d699492aa100303439f",
})


#: Larger than any spec ever shipped; a bigger file is not one of them.
_SPEC_MAX_BYTES = 64 * 1024


def _superseded_spec(path: Path) -> bool:
    # Only a plain small file can be a spec we shipped: never follow a symlink
    # (the upgrade would write through it) or read an unbounded file.
    if path.is_symlink() or not path.is_file() or path.stat().st_size > _SPEC_MAX_BYTES:
        return False
    # Hashed with LF line ends, so a copy checked out with CRLF still matches.
    data = path.read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest() in _SUPERSEDED_SPEC_SHA256


def plan_spec_exists(workspace_path: str) -> bool:
    """True when the workspace's plan root has a provisioned (or hand-installed) spec.

    Resolved the same way :func:`ensure_plan_assets` provisions it, so opening a
    subdirectory of a provisioned project does not report the spec as missing.
    """
    if not workspace_path:
        return False
    try:
        return (
            Path(resolve_plan_root(workspace_path)) / ".agent-team" / "plans" / SPEC_FILENAME
        ).is_file()
    except OSError:
        return False


def ensure_plan_assets(workspace_path: str) -> bool:
    """Idempotently copy missing plan assets into the workspace's plan root.

    The assets land in the project root (:func:`resolve_plan_root`), not in
    whatever subdirectory was opened: a spec file is what tells a CLI agent
    where plans belong, so provisioning one per opened folder is what scatters
    a project's plans across several piles in the first place.

    Returns True when the spec file exists afterwards. Never raises. An existing
    file is overwritten only when it is an unedited spec an earlier Navide
    provisioned (see ``_SUPERSEDED_SPEC_SHA256``).
    """
    if not workspace_path:
        return False
    workspace_path = resolve_plan_root(workspace_path)
    try:
        if not Path(workspace_path).is_dir():
            return False
        plans_dir = ensure_workspace_data_dir(workspace_path) / "plans"
        plans_dir.mkdir(exist_ok=True)
        for name in (SPEC_FILENAME, TEMPLATE_FILENAME):
            target = plans_dir / name
            if target.exists() and not (name == SPEC_FILENAME and _superseded_spec(target)):
                continue
            content = (_ASSETS_DIR / name).read_text(encoding="utf-8")
            if name == TEMPLATE_FILENAME:
                content = content.replace(
                    _WORKSPACE_NAME_PLACEHOLDER, Path(workspace_path).name
                )
            # newline="\n": byte-for-byte the bundled file on every platform
            # (Windows text mode would write CRLF).
            target.write_text(content, encoding="utf-8", newline="\n")
        return (plans_dir / SPEC_FILENAME).is_file()
    except OSError:
        logger.warning(
            "plan asset provisioning failed for %s", workspace_path, exc_info=True
        )
        return False
