"""Resume a claude conversation on another of the user's accounts without
Claude Code's "This session belongs to another account" dialog.

Claude Code keeps ``{"type": "session-owner", "accountUuid", "organizationUuid",
"sessionId", "via"}`` rows in a conversation's transcript and, when the
conversation is resumed, compares the LAST of them with the login it runs on
(measured on 2.1.339, 12-11: a matching last row resumes straight in, an
earlier one does not; a transcript with none is claimed silently). An account
switch restarts a pane on another account's config dir with ``--resume``, so
every switch used to stop on that dialog. Before such a spawn, Navide appends
one row naming the account the pane is about to run on: the resume goes
straight in, on the same session id.

That row does what the dialog's "Copy to … and continue" does — the history
becomes the new account's to use — so whether to write it is decided in ONE
place, :func:`may_adopt`. Anything this module cannot read or decide leaves
the transcript as it was, and the renderer's answer to the dialog stays the
fallback. Reads only the display-only ``oauthAccount`` identity, never a
credential.
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any

from .cli_vendors.claude import _resume_id_from_command, command_text

log = logging.getLogger(__name__)

_OWNER_TYPE = "session-owner"
_OWNER_MARK = b'"session-owner"'
_SESSION_ID_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z-]{7,63}$")

#: Claude plans that belong to one person (their organization is that person's
#: own). Team and enterprise organizations are shared with other people.
PERSONAL_ORGANIZATION_TYPES = frozenset({"claude_free", "claude_pro", "claude_max"})


def may_adopt(started: dict, target: dict) -> bool:
    """Whether a conversation whose last owner row is ``started`` may be carried
    over to the ``target`` account (its ``oauthAccount``) without asking.

    The user's decisions (12-11), kept here and nowhere else:

    * Between the user's own accounts it is carried over: the target is on a
      personal plan, or in the same organization the conversation started in.
    * Into another team or enterprise organization it is not — that
      organization's admins may be able to read the history — so Claude Code's
      own dialog asks, as before.
    * A placeholder pane left by an earlier account reopens on the account the
      spawn chose (the current one) and is carried over by the same rule.
    """
    target_org = str(target.get("organizationUuid") or "")
    if not target.get("accountUuid") or not target_org:
        return False
    if target_org == str(started.get("organizationUuid") or ""):
        return True
    return target.get("organizationType") in PERSONAL_ORGANIZATION_TYPES


def find_transcript(projects_root: Path, session_id: str) -> Path | None:
    """``<projects_root>/<any project>/<id>.jsonl``, the one ``claude --resume
    <id>`` opens from the config dir owning that root."""
    name = f"{session_id}.jsonl"
    try:
        for project in projects_root.iterdir():
            candidate = project / name
            if candidate.is_file():
                return candidate
    except OSError as err:
        log.debug("scan %s for %s failed: %s", projects_root, name, err)
    return None


def last_owner(transcript: Path) -> dict | None:
    """The transcript's last ``session-owner`` row, or None."""
    found: dict | None = None
    with transcript.open("rb") as fh:
        for line in fh:
            if _OWNER_MARK not in line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and row.get("type") == _OWNER_TYPE:
                found = row
    return found


def _not_carried(session_id: str, why: str) -> str:
    """Leave a trace of why Claude Code may ask, or copy: nothing of any account."""
    log.info("claude session %s not carried over: %s", session_id[:8], why)
    return ""


def adopt_for_resume(command: Any, *, projects_root: Path, identity: dict | None, allowed: bool = True) -> str:
    """Before a spawn of ``command`` on the account whose ``oauthAccount`` is
    ``identity``: when it is ``claude ... --resume <id>`` of a conversation
    another account owns and :func:`may_adopt` allows it, append one owner row
    for ``identity`` and return the session id; otherwise (or when the user
    turned it off: not ``allowed``) change nothing and return ''. Never raises: a
    failure leaves the dialog to the fallback. Blocking (file I/O)."""
    session_id = _resume_id_from_command(command_text(command))
    if not session_id or not _SESSION_ID_RE.match(session_id):
        return _not_carried("", "command-not-read") if "--resume" in command_text(command) else ""
    if not allowed or not identity:
        return _not_carried(session_id, "no-account-record" if allowed else "turned-off")
    try:
        transcript = find_transcript(projects_root, session_id)
        if transcript is None:
            return _not_carried(session_id, "no-transcript")
        started = last_owner(transcript)
        if started is None or started.get("accountUuid") == identity.get("accountUuid"):
            return _not_carried(session_id, "no-owner-record" if started is None else "already-this-account")
        if not may_adopt(started, identity):
            return _not_carried(session_id, "not-allowed")
        row = {
            "type": _OWNER_TYPE,
            "accountUuid": identity["accountUuid"],
            "organizationUuid": identity["organizationUuid"],
            "sessionId": str(started.get("sessionId") or session_id),
            "via": "login",
        }
        data = (json.dumps(row, separators=(",", ":")) + "\n").encode("utf-8")
        with transcript.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            if fh.tell():
                fh.seek(-1, os.SEEK_END)
                if fh.read(1) != b"\n":
                    data = b"\n" + data
        # One O_APPEND write: lands after anything else appended meanwhile.
        fd = os.open(transcript, os.O_WRONLY | os.O_APPEND)
        try:
            os.write(fd, data)
        finally:
            os.close(fd)
    except (OSError, KeyError, TypeError) as err:
        log.warning("could not carry claude session %s over to the new account: %s", session_id, err)
        return ""
    log.info("claude session %s carried over to the account the pane resumes on", session_id)
    return session_id
