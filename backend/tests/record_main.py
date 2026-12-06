"""Records what the backend's vendor registry answers about launching and
resuming each CLI, so a change to where those facts live can be held to them.

Run from the repository root:

    uv --project backend run python backend/tests/record_main.py

It writes two files beside itself, and nothing else:

* ``cli_declarations_main.json``: the registry's order, each CLI's display
  label and launch fields, and the session id its ``resume_id_from_command``
  names for every command of a fixed corpus (``corpus``): the number of
  commands, and each command that names a session with the id. Re-rendering
  the file therefore also fails when a command that named none now names one.
  A CLI with a resume parser of which no command names a session stops the
  script (its corpus would hold the parser to nothing).
* ``native_memory_sources_main.json``: ``native_memory.MEMORY_SOURCES``, row by
  row, in order.

The files were first written by this script on main (``3f38ece98``), before
any of those facts moved. ``test_main_recording.py`` runs the same functions
in process and requires the same bytes, so the files are never edited by hand:
a change that is meant to alter one of these facts reruns this script.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agent_team_backend import native_memory
from agent_team_backend.cli_vendors import registry

HERE = Path(__file__).resolve().parent
CLI_FILE = HERE / "cli_declarations_main.json"
MEMORY_FILE = HERE / "native_memory_sources_main.json"

#: The programs each CLI is started as, where that is not its key. Input to the
#: corpus only: which words a command may start with.
PROGRAMS: dict[str, tuple[str, ...]] = {
    "antigravity": ("agy",),
    "cursor": ("agent", "cursor-agent"),
    "kiro": ("kiro-cli",),
}

_UUID = "0198f6a2-71aa-4d02-9c11-2233445566aa"
_VALUES = ("abc123", _UUID, _UUID.upper(), "-x", "--yolo", "agent:main:navide-1", "navide-abc", "navide-abc #2",
           "my title", "", "a=b", "at-pane:1", "'quoted id'", '"agent:main:x y"', "$ID", "id;rm", "(x)")
_FLAGS = ("--resume", "-r", "--session", "-s", "-S", "--session-id", "--continue", "-c", "--conversation",
          "--thread")
_SUBS = ("resume", "session", "s", "chat", "tui")
#: The flags given the separator shapes behind a subcommand too.
_SUB_FLAGS = ("--session-id", "--session")


def _separated(flag: str, value: str) -> list[str]:
    """``flag`` and ``value`` apart by more than one space or one ``=``, and
    the value quoted with whitespace around it."""
    return [
        f"{flag} = {value}",
        f"{flag} ={value}",
        f"{flag}=={value}",
        f"{flag}= {value}",
        f"{flag} '{value} '",
        f"{flag} ' {value}'",
        f"{flag}='{value} '",
    ]


def corpus(key: str) -> list[Any]:
    """Every shape a saved launch command takes, for one CLI: its programs and
    another, every resume flag any CLI has, in the spaced and ``=`` forms and
    the looser ones of ``_separated``, repeated, after ``--``, behind
    subcommands, shell-wrapped, and not a command at all. Deterministic:
    entries are compared by position."""
    programs = [*PROGRAMS.get(key, (key,)), "other-cli"]
    plain: list[str] = []
    for prog in programs:
        for value in _VALUES:
            for flag in _FLAGS:
                plain += [
                    f"{prog} {flag} {value}",
                    f"{prog} {flag}={value}",
                    f"{prog} --yolo {flag} {value} --model m",
                    f"{prog} {flag} first {flag} {value}",
                    f"{prog} {flag}=first {flag}={value}",
                    f"{prog} -- {flag} {value}",
                    f"{prog} {flag} {value} -- tail",
                    f"{prog} chat {flag} {value}",
                    f"{prog} tui --local {flag} {value}",
                    *(f"{prog} {shape}" for shape in _separated(flag, value)),
                ]
            for sub in _SUBS:
                plain += [
                    f"{prog} {sub} {value}",
                    f"{prog} {sub} -r --session-id {value}",
                    f"{prog} {sub} --session-id={value} -r",
                    f"{prog} {sub} --continue {value}",
                    f"{prog} {sub} --session={value}",
                    *(f"{prog} {sub} -r {shape}" for flag in _SUB_FLAGS for shape in _separated(flag, value)),
                ]
        plain += [prog, f"{prog} ", f"  {prog}   --resume   spaced  ", f"FOO=1 {prog} --resume abc", f"{prog}\t-r\tabc"]
    wrapped: list[Any] = []
    for command in plain[::5]:
        wrapped += [
            ["/bin/zsh", "-ilc", command],
            ["bash", "-c", command],
            ["cmd.exe", "/d", "/s", "/c", command],
            ["pwsh", "-NoLogo", "-NoExit", "-Command", command],
            ["python", "-c", command],
            [command],
        ]
    odd: list[Any] = [None, 42, "", [], ["zsh", "-ilc"], [programs[0], "--resume", "abc"]]
    return [*plain, *wrapped, *odd]


def _launch(key: str) -> dict[str, Any]:
    spec = registry.VENDORS[key]
    return {
        "supports_model": spec.supports_model,
        "supports_effort": spec.supports_effort,
        "known_efforts": list(spec.known_efforts),
        "spawn_env_defaults": [list(pair) for pair in spec.spawn_env_defaults],
        "home_env_vars": list(spec.home_env_vars),
        "interrupt_key": None if spec.interrupt_key is None else list(spec.interrupt_key),
        "supports_session_resume": spec.supports_session_resume,
        "names_a_session": spec.resume_id_from_command is not None,
    }


def _resume(key: str) -> dict[str, Any]:
    parse = registry.VENDORS[key].resume_id_from_command
    commands = corpus(key)
    named: list[list[Any]] = []
    for command in commands:
        found = parse(command) if parse else ""
        if found:
            named.append([command, found])
    if parse and not named:
        # A corpus whose commands never start with the CLI's program would
        # hold the parser to nothing: add the program to PROGRAMS.
        raise SystemExit(f"{key}: has a resume parser, but no corpus command names a session")
    return {"commands": len(commands), "named": named}


def _render(value: Any, depth: int = 0) -> str:
    """JSON with one object member or list item per line, and each list item
    on a single line, so a changed id or row is a one-line diff."""
    pad, inner = " " * depth, " " * (depth + 1)
    if isinstance(value, dict):
        if not value:
            return "{}"
        members = [f"{inner}{json.dumps(name)}: {_render(item, depth + 1)}" for name, item in value.items()]
        return "{\n" + ",\n".join(members) + "\n" + pad + "}"
    if isinstance(value, list):
        if not value:
            return "[]"
        return "[\n" + ",\n".join(f"{inner}{json.dumps(item)}" for item in value) + "\n" + pad + "]"
    return json.dumps(value)


def cli_declarations() -> str:
    """The text of ``cli_declarations_main.json``."""
    keys = sorted(registry.VENDORS)
    recording = {
        "registry_order": list(registry.VENDORS),
        "labels": {key: registry.VENDORS[key].label for key in keys},
        "launch": {key: _launch(key) for key in keys},
        "resume_ids": {key: _resume(key) for key in keys},
    }
    return _render(recording) + "\n"


def memory_sources() -> str:
    """The text of ``native_memory_sources_main.json``: [agent, scope,
    relative, canonical, glob] per row."""
    rows = [[s.agent, s.scope, list(s.relative), s.canonical, s.glob] for s in native_memory.MEMORY_SOURCES]
    return _render(rows) + "\n"


def main() -> None:
    CLI_FILE.write_text(cli_declarations(), encoding="utf-8")
    MEMORY_FILE.write_text(memory_sources(), encoding="utf-8")


if __name__ == "__main__":
    main()
