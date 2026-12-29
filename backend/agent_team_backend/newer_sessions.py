"""The conversations a Claude pane could be on instead of the one it is recorded on.

One copied to another login, or branched with ``/branch``, goes on under a new
session id whose transcript names the one it came from (``forkedFrom``). Found
from the transcripts alone; nothing here moves a pane.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

_TAIL_BYTES = 4_000_000
_TEXT_CHARS = 40


def _tail_rows(path: Path) -> Iterator[dict]:
    """The last records with a time, newest first; none when it cannot be read."""
    try:
        with path.open("rb") as fh:
            fh.seek(max(0, path.stat().st_size - _TAIL_BYTES))
            lines = fh.read().splitlines()
    except OSError:
        return
    for raw in reversed(lines):
        if b'"timestamp"' not in raw:
            continue
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("type") in ("user", "assistant") and row.get("timestamp"):
            yield row


def last_message_at(path: Path) -> str:
    """When the last message was said; an owner row moves the file's own time."""
    return next((str(row["timestamp"]) for row in _tail_rows(path)), "")


def last_text(path: Path) -> str:
    """The start of the last thing Claude said, to tell conversations apart by."""
    for row in _tail_rows(path):
        content = (row.get("message") or {}).get("content") if row["type"] == "assistant" else None
        said = [str(b.get("text") or "") for b in content if isinstance(b, dict) and b.get("type") == "text"] \
            if isinstance(content, list) else []
        if said and said[-1].strip():
            return " ".join(said[-1].split())[:_TEXT_CHARS]
    return ""


def _says(path: Path | None, at: str) -> bool:
    """Whether the transcript has the message said at ``at``."""
    try:
        return path is not None and at.encode() in path.read_bytes()
    except OSError:
        return False


class Lineage:
    """Which transcript of a workspace came from which, read once for all its panes."""

    def __init__(self, reader: Any, workspace_path: str, panes: list[Any], holder: Callable[[str], str]) -> None:
        self._reader, self._ws, self._holder = reader, workspace_path, holder
        self._panes = {p.pane_id: p for p in panes}
        self.files = {f.stem: f for f in reader.session_files_for_workspace(workspace_path)
                      if not f.name.startswith("agent-")}
        self._origin = {sid: reader.forked_from(f) for sid, f in self.files.items()}
        self._copies: dict[str, list[str]] = defaultdict(list)
        for sid, origin in self._origin.items():
            if origin:
                self._copies[origin].append(sid)

    def free(self, pane_id: str, sid: str) -> bool:
        """Whether no other open pane is on the conversation, or about to be."""
        return self._holder(sid) in ("", pane_id) and not any(
            sid in (p.session_id, p.next_session) and p.pane_id != pane_id and p.spawn_status != "removed"
            for p in self._panes.values())

    def _came_from(self, pane_id: str, sid: str) -> list[str]:
        """The free conversations that came from ``sid``, however many steps away."""
        found, queue = [sid], [sid]
        while queue:
            for copy in self._copies.get(queue.pop(), ()):
                if copy not in found and self.free(pane_id, copy):
                    found.append(copy)
                    queue.append(copy)
        return found[1:]

    def _latest_first(self, sids: list[str]) -> list[str]:
        at = {s: last_message_at(self.files[s]) for s in dict.fromkeys(sids)
              if s in self.files and self._reader.session_in_workspace(str(self.files[s]), self._ws)}
        return sorted((s for s in at if at[s]), key=lambda s: at[s], reverse=True)

    def newer(self, pane_id: str, current: str) -> list[str]:
        """The conversations of ``current``'s family written to after it. Not those the
        user chose to leave (``kept_over``), and none while a choice waits for a restart."""
        pane = self._panes.get(pane_id)
        if pane and pane.next_session and pane.moved_from == current:
            return []
        kept = pane.kept_over.get(current, ()) if pane else ()
        origin = self._origin.get(current, "")
        # A copy of a copy may name the first conversation: a sibling counts too.
        family = [s for s in (*self._came_from(pane_id, current), *(self._came_from(pane_id, origin) if origin else ()))
                  if s != current and s not in kept]
        if not family:
            return []  # most panes: nothing is read
        said = last_message_at(self.files[current]) if current in self.files else ""
        return [s for s in self._latest_first(family) if last_message_at(self.files[s]) > said]

    def has_another_panes(self, pane_id: str, current: str, newest: str) -> bool:
        """Whether ``newest`` says what another pane's conversation of the same family does,
        a closed one's too, and ``current`` does not: then it went on from that pane's."""
        for p in self._panes.values():
            own = p.session_id
            if p.pane_id == pane_id or own not in self.files or self._root(own) != self._root(current):
                continue
            said = last_message_at(self.files[own])
            if said and _says(self.files[newest], said) and not _says(self.files.get(current), said):
                return True
        return False

    def _root(self, sid: str) -> str:
        seen = {sid}
        while (up := self._origin.get(sid, "")) and up not in seen:
            seen.add(up)
            sid = up
        return sid

    def related(self, pane_id: str, current: str) -> list[str]:
        """The whole family, older ones and those passed over included, by where each
        came from alone: no message is read."""
        root = current
        seen = {current}
        while (up := self._origin.get(root, "")) in self.files and up not in seen:
            seen.add(up)
            root = up
        family = [root, *self._came_from(pane_id, root), *self._came_from(pane_id, current), *self._left(pane_id, current)]
        return [s for s in dict.fromkeys(family) if s != current and s in self.files and self.free(pane_id, s)
                and self._reader.session_in_workspace(str(self.files[s]), self._ws)]

    def _left(self, pane_id: str, current: str) -> list[str]:
        pane = self._panes.get(pane_id)
        return [pane.moved_from, *pane.kept_over.get(current, ())] if pane else []

    def others(self, pane_id: str, current: str) -> list[str]:
        """Everything the user can switch the pane to: what is related and says
        something ``current`` does not."""
        left = self._left(pane_id, current)
        return [s for s in self._latest_first(self.related(pane_id, current))
                if s in left or not _says(self.files.get(current), last_message_at(self.files[s]))]

    def report(self, current: str, sids: list[str]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """``current`` and the others as the window lists them. ``current_went_on``:
        it has something the other does not, so neither has everything."""
        said = last_message_at(self.files[current]) if current in self.files else ""
        return {"session_id": current, "last_at": said}, [
            {"session_id": s, "last_at": last_message_at(self.files[s]),
             "current_went_on": bool(said) and not _says(self.files[s], said)} for s in sids]
