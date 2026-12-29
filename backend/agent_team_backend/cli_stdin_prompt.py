"""A one-shot prompt for the Claude CLI through standard input, and whether all of it arrived.

On Windows a command line cannot carry a prompt safely: cmd.exe, which starts
a CLI that is a batch file, drops what follows a line break, and Windows allows
32,767 characters in all. So the text goes in as one line of JSON, the system
prompt in a file, and the CLI says back what it took in. An answer does not
count when that is another text.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from . import claude_spaced_args, osplat
from .applog import app_data_dir

log = logging.getLogger("agent_team_backend.cli_stdin_prompt")

SAY_BACK = "--replay-user-messages"
_SYSTEM_FILE = "--append-system-prompt-file"
_FORMAT = "--input-format"
_ARGS = ["-p", _FORMAT, "stream-json", "--output-format", "stream-json", SAY_BACK, "--verbose"]
_UNKNOWN = re.compile(rf"error: unknown option '({_FORMAT}|{SAY_BACK}|{_SYSTEM_FILE})'")


#: What surely did not arrive whole is not gone on with: the user is told
#: instead. True: always. False: only while Guard is on; with it off the answer
#: comes with a note. The one place for a review and a rewrite.
STOPS_WITHOUT_GUARD = False


def stops_incomplete() -> bool:
    """Guard's master switch alone; one that is not known yet counts as on."""
    from .guard import runtime

    return STOPS_WITHOUT_GUARD or runtime.master_cached() is not False


def sendable(text: str) -> str:
    """*text* without half characters, which the model would get as others."""
    return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


def line(text: str) -> bytes:
    message = {"type": "user", "message": {"role": "user", "content": text}}
    return json.dumps(message).encode("ascii") + b"\n"


def _folder() -> Path:
    return app_data_dir() / "cli-prompts"


#: "navide-<process that made it>-<random>.json", and what follows while it is written.
_LEFT_OVER = re.compile(r"navide-(\d+)-\w+\.\w+(?:\.\w+)?", re.ASCII)
#: Files a finished run could not remove; tried again when the next one starts.
_left: set[str] = set()


def _delete(name: str) -> None:
    try:
        os.unlink(name)
    except FileNotFoundError:
        pass
    except OSError as error:
        _left.add(name)
        log.warning("a temporary file for a CLI could not be removed (%s)", type(error).__name__)
        return
    _left.discard(name)


def remove_what_stayed() -> None:
    """Try again to remove what an earlier run of this process could not."""
    for name in list(_left):
        _delete(name)


def remove_left_over() -> None:
    """Remove the files of a run that was cut off. For the start, before the
    first one; another Navide that is still running keeps its own."""
    try:
        with os.scandir(_folder()) as found:
            entries = list(found)
    except FileNotFoundError:
        return
    for entry in entries:
        made_by = _LEFT_OVER.fullmatch(entry.name)
        if made_by is None:
            continue
        try:
            if not entry.is_file(follow_symlinks=False):
                continue
            pid = int(made_by[1])
            if pid == os.getpid() or not osplat.process_tree.is_alive(pid):
                _delete(entry.path)
        except (OSError, ValueError, OverflowError) as error:
            log.warning("a temporary file for a CLI was left (%s)", type(error).__name__)


def _for_the_cli(name: str) -> str:
    """*name* without a space, where Navide's link can give that (claude_spaced_args)."""
    data_dir = app_data_dir()
    root = claude_spaced_args.alias_root(data_dir, Path.home())
    return str(root / Path(name).relative_to(data_dir)) if root else name


@contextmanager
def private_file(suffix: str, text: str) -> Iterator[str]:
    """A file that only the user can read, gone afterwards."""
    folder = _folder()
    osplat.secret_files.make_private_dir(folder)
    handle, name = tempfile.mkstemp(prefix=f"navide-{os.getpid()}-", suffix=suffix, dir=folder)
    try:
        os.close(handle)
        osplat.secret_files.write_private_plain(Path(name), text.encode("utf-8", "replace"))
        yield _for_the_cli(name)
    finally:
        _delete(name)


@contextmanager
def arguments(system_prompt: str, *, say_back: bool = True) -> Iterator[list[str]]:
    args = [arg for arg in _ARGS if say_back or arg != SAY_BACK]
    if not system_prompt:
        yield args
        return
    with private_file(".txt", system_prompt) as name:
        yield [*args, _SYSTEM_FILE, name]


def unknown_option(stderr: str) -> str:
    """The option of ours that a CLI from before it stopped at, or ""."""
    found = _UNKNOWN.search(stderr)
    return found[1] if found else ""


def result(stdout: str) -> dict[str, Any] | None:
    """The CLI's last word: its answer, or the error it stopped with."""
    found = [message for message in _messages(stdout) if message and message.get("type") == "result"]
    return found[-1] if found else None


def arrived(stdout: str, sent: str) -> bool | None:
    """Whether the CLI took in *sent*, every character of it.

    False where what it says back is another text, or cannot be read. None where
    nothing is said back that can be told as such: the CLI updates itself, and
    may say it in another way one day.
    """
    other = -1  # characters of the first text that is not *sent*
    unread = False
    for message in _messages(stdout):
        if message is None:
            unread = True
        elif not _is_others(message):
            texts = list(_texts(message))
            if sent in texts:
                return True
            if other < 0 and (message.get("isReplay") or message.get("type") == "user"):
                other = max(map(len, texts), default=0)
    if other < 0 and not unread:
        log.warning("CLI did not say back what it took in (%d characters sent): its answer is not checked", len(sent))
        return None
    log.warning("CLI %s: %d characters sent, %d said back",
                "took in another text" if other >= 0 else "said back what cannot be read", len(sent), max(other, 0))
    return False


#: Messages that hold what the model wrote.
_OWN_WORDS = ("assistant", "result", "stream_event")


def _is_others(message: dict[str, Any]) -> bool:
    """The model's words, a tool's answer or a subagent's task: never what the CLI took in."""
    if message.get("type") in _OWN_WORDS or message.get("parent_tool_use_id"):
        return True
    said = message.get("message")
    content = said.get("content") if isinstance(said, dict) else None
    return isinstance(content, list) and any(
        isinstance(part, dict) and part.get("type") == "tool_result" for part in content)


def _texts(value: Any) -> Iterator[str]:
    """Every text in *value*, however deep it is."""
    left = [value]
    while left:
        value = left.pop()
        if isinstance(value, str):
            yield value
        elif isinstance(value, (dict, list)):
            left += value.values() if isinstance(value, dict) else value


def _messages(stdout: str) -> Iterator[dict[str, Any] | None]:
    """The CLI's messages; None for one that is cut off or damaged."""
    # Only at LF: a JSON text may hold the other characters that end a line.
    for text in map(str.strip, stdout.split("\n")):
        try:
            message = json.loads(text)
        except (ValueError, RecursionError):
            if text.startswith("{") or text.endswith("}"):
                yield None
            continue
        if isinstance(message, dict):
            yield message
