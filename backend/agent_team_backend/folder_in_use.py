"""Whether the user works in a folder, asked for something that would treat the
project there as the user's own. ``workspace_memory`` keeps it; to look a folder
up reads the disk, which may not answer.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future

log = logging.getLogger("agent_team_backend.folder_in_use")

#: How long a folder is waited for: the Git panel gives up on an answer after 10 s.
WAIT_S = 3.0
#: What is being asked about which folder. One thread for each, however often
#: it is asked meanwhile: a disk that is gone may hold it for good.
_Question = tuple[Callable[[str], bool], Callable[[str], bool], str]
_asked: dict[_Question, Future[bool]] = {}
#: How long a yes that came too late is kept for whoever is told of it: asked
#: again, the folder may be as slow as before.
KEPT_S = 10.0
_came_late: dict[_Question, float] = {}
#: The questions somebody is told about once they are answered.
_told: set[Future[bool]] = set()
_changes = 0


def forget() -> None:
    """What was found, or is being looked up, may no longer be so."""
    global _changes
    _changes += 1
    _came_late.clear()


def opened(folder: str) -> bool:
    """What makes a folder one the user works in."""
    from . import app

    return app.workspace_memory.opened_here(folder)


def repository_of(folder: str) -> str:
    """The folder of the repository *folder* is part of, or "". Told from the
    disk: Git would answer what the repository's own settings say."""
    at = os.path.realpath(folder)

    def there(*names: str) -> bool:  # a link that leads nowhere counts as well
        return all(os.path.lexists(os.path.join(at, name)) for name in names)

    while True:
        # Git takes a folder with these for a repository, though it has no ".git".
        if there(".git") or there("HEAD", "commondir") or there("HEAD", "objects", "refs"):
            return at
        above = os.path.dirname(at)
        if above == at:
            return ""
        at = above


async def holds(
    known: Callable[[str], bool], folder: str, later: Callable[[], None] | None = None,
    above: Callable[[str], bool] | None = None,
) -> bool:
    """Whether *known* is true of *folder* or of the repository it is part of,
    of which *above* is asked instead where it is given.
    False when that cannot be told, or not in time; *later* is then called on
    the event loop, once however many wait, should the folder answer that it
    is. *known* runs in a thread of its own, never in the one that writes the
    database."""
    what, until = (known, above or known, folder), time.monotonic() + WAIT_S
    if _came_late.get(what, 0.0) > time.monotonic():
        return True
    _came_late.pop(what, None)
    changes = _changes
    while True:
        before = _asked.get(what)
        answer = before or _in_a_thread(what)
        waiting = asyncio.wrap_future(answer)
        done, _ = await asyncio.wait({waiting}, timeout=max(0.0, until - time.monotonic()))
        if not done:
            log.warning("a folder did not answer within %.0f s and counts as new until it does", WAIT_S)
            if later is None or answer in _told:
                waiting.add_done_callback(lambda f: f.cancelled() or f.exception())
                return False
            _told.add(answer)

            def came(late: asyncio.Future[bool]) -> None:
                _told.discard(answer)
                if not late.cancelled() and late.exception() is None and late.result():
                    if changes == _changes:
                        _came_late[what] = time.monotonic() + KEPT_S
                    later()

            waiting.add_done_callback(came)
            return False
        if before is None:
            break
        # Asked before something was changed, perhaps: ask again.
    try:
        return waiting.result()
    except Exception as exc:  # noqa: BLE001
        # Its kind only: the message may name the folder.
        log.warning("a folder counts as new, it could not be looked up: %s", type(exc).__name__)
        return False


def _in_a_thread(what: _Question) -> Future[bool]:
    known, above, folder = what
    answer: Future[bool] = Future()
    _asked[what] = answer

    def ask() -> None:
        try:
            top = repository_of(folder)
            found = known(folder) or bool(top) and above(top)
        except BaseException as exc:  # noqa: BLE001 - told to whoever waits
            _asked.pop(what, None)
            answer.set_exception(exc)
        else:
            _asked.pop(what, None)
            answer.set_result(found)

    # Not one of the pool's: the backend would wait for those as it quits.
    threading.Thread(target=ask, name="folder-in-use", daemon=True).start()
    return answer
