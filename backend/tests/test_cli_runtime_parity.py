"""The Rust CLI runtime (native/navide-cli-runtime) against main's Python readers.

Each scenario below is built from the record builders of main's own vendor
tests, written step by step into a fake CLI home, and read the way the log
watcher reads it: ``parse_incremental`` with the previous checkpoint,
``parse_activity`` with one persistent seen-keys bag and one reader, and
finally ``turns_for_session``. The runtime observes one CLI, qwen, so every
scenario is qwen's.

* The Python results are the parity fixtures the Rust crate replays
  (``native/navide-cli-runtime/tests/parity/*.json``), written by
  ``backend/tests/record_parity.py``; this test fails when a fixture is not,
  byte for byte, what main's readers produce now.
* With the ``rustCliRuntime`` switch off, a wrapped reader is main's reader.
* With it on (and a built ``navide-cli-runtime``), the wrapped reader answers
  through the Rust process and must match Python result for result.
"""

from __future__ import annotations

import base64
import dataclasses
import json
import math
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Callable

import pytest

from agent_team_backend import cli_runtime, osplat, rich_images
from agent_team_backend.cli_vendors.registry import vendor as cli_vendor
from agent_team_backend.log_readers.base import ENTRY_OUTPUT_MAX_CHARS
from agent_team_backend.log_readers.claude import encode_claude_cwd
from tests import cli_runtime_build
from tests.vendors import test_qwen_0_25_fixture as qwen_t

FIXTURES = Path(__file__).resolve().parents[2] / "native" / "navide-cli-runtime" / "tests" / "parity"
#: Fixed clock base (seconds); every step's mtime and "now" are offsets from it.
B = 1_792_000_000

USAGE_FIELDS = ("vendor", "input_tokens", "output_tokens", "cwd", "session_id", "file_path", "dedup_key",
                "timestamp", "model", "checkpoint", "raw", "cache_read_tokens", "cache_creation_tokens",
                "cli_version")
ACTIVITY_FIELDS = ("vendor", "event_type", "cwd", "session_id", "file_path", "dedup_key", "timestamp",
                   "detail", "text", "entries")
TURN_FIELDS = ("turn_index", "session_id", "started_at", "ended_at", "prompt_excerpt", "input", "cache_read",
               "cache_creation", "output", "calls", "model_calls", "cli_version")


def _lines(records: list[dict]) -> str:
    return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records)


def _step(mode: str, records: list[dict], mtime: float, now: float) -> dict:
    """One watcher poll. `mode` is "write" (truncate and write) or "append"."""
    return {"mode": mode, "text": _lines(records), "mtime": B + mtime, "now": B + now}


def _scenarios() -> dict[str, dict]:
    qwen = qwen_t._chat_0_25()

    def qwen_note(uuid: str, parent: str, second: int, task: str, status: str) -> dict:
        text = f"<task-notification>\n<task-id>{task}</task-id>\n<status>{status}</status>\n</task-notification>"
        return qwen_t._rec("user", uuid, parent, second, subtype="notification",
                           message={"role": "user", "parts": [{"text": text}]})

    # qwen's steps: prompts with images, mid-turn words, tool calls, results
    # and failed results, at the caps.
    pixel = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 8).decode("ascii")

    def qwen_parts(rtype: str, uuid: str, parent: str, second: int, *parts: dict, **extra: Any) -> dict:
        role = "model" if rtype == "assistant" else "user"
        return qwen_t._rec(rtype, uuid, parent, second, message={"role": role, "parts": list(parts)}, **extra)

    def qwen_result(uuid: str, parent: str, second: int, status: str, *responses: dict | None) -> dict:
        parts = [{"functionResponse": {"id": f"c-{uuid}-{n}", "name": "tool",
                                       **({} if response is None else {"response": response})}}
                 for n, response in enumerate(responses)]
        return qwen_parts("tool_result", uuid, parent, second, *parts,
                          toolCallResult={"callId": f"c-{uuid}-0", "status": status})

    qwen_steps = [
        qwen_parts("user", "u1", "", 1, {"text": "what is this"},
                   {"inlineData": {"mimeType": "image/png", "data": pixel}},
                   {"inlineData": {"mimeType": "text/plain", "data": "aGk="}},
                   {"inlineData": {"mimeType": "IMAGE/PNG", "data": pixel}},
                   {"inlineData": {"mimeType": "image/png", "data": "not base64"}},
                   {"inlineData": {"mimeType": "image/tiff", "data": pixel}}),
        qwen_parts("assistant", "a1", "u1", 2, {"text": "Let me look."},
                   {"functionCall": {"id": "c1", "name": "run_shell_command",
                                     "args": {"command": "ls", "path": "/tmp/é", "n": [1, 2.5, None], "deep": {}}}},
                   {"functionCall": {"id": "c2", "name": "no_args"}},
                   {"functionCall": {"id": 7, "name": "long_text", "args": "é" * 2001}}),
        # No functionResponse part: no display event.
        qwen_parts("tool_result", "t0", "a1", 3, {"text": "not a response"}),
        qwen_result("t1", "t0", 4, "success", {"output": "a.py"}, {"output": {"files": ["é", 1.0]}}, None, {"other": 1}),
        qwen_result("t2", "t1", 5, "error", {"error": "no such file"}),
    ]
    qwen_more = [
        # A response holding `error` fails even when the record says success.
        qwen_result("t3", "t2", 6, "success", {"error": None, "output": "x"}, {"error": {"code": 2}}),
        qwen_result("t4", "t3", 7, "success", {"output": "o" * (ENTRY_OUTPUT_MAX_CHARS + 1)}),
        qwen_parts("assistant", "a2", "t4", 8, {"text": "w" * 4100}),
        qwen_t._reply("a3", "a2", 9, "One file.", 900, 20, 100, 0),
        qwen_parts("user", "u2", "a3", 10, {"text": "again"}, {"inlineData": {"mimeType": "image/png", "data": pixel}}),
        qwen_parts("user", "u3", "u2", 11, {"text": "<wrapped>"}, {"inlineData": {"mimeType": "image/jpeg", "data": pixel}}),
    ]

    return {
        "qwen_0_25": {
            "vendor": "qwen", "env": {"QWEN_RUNTIME_DIR": "qwen"},
            "file": f"qwen/projects/{encode_claude_cwd(qwen_t._CWD)}/chats/{qwen_t._SID}.jsonl",
            "steps": [
                _step("write", qwen[:4], 0, 1),
                _step("append", qwen[4:], 2, 3),
                # The CLI records a background task's end (and a Monitor event, whose task goes on).
                _step("append", [qwen_t._prompt("u2", "a2", 8, "second prompt"),
                                 qwen_t._reply("a3", "u2", 9, "second reply", 1500, 30, 1200, 5),
                                 qwen_note("n1", "a3", 10, "bg-7", "completed"),
                                 qwen_note("n2", "n1", 11, "bg-8", "running")], 4, 5),
                _step("append", [], 4, 14),
                # The CLI is still writing its last record: complete JSON, no line end yet.
                {**_step("append", [], 15, 16),
                 "text": _lines([qwen_t._prompt("u3", "n2", 15, "third prompt")])
                 + json.dumps(qwen_t._reply("a4", "u3", 16, "third reply", 1700, 25, 1500, 0), ensure_ascii=False)},
            ],
        },
        "qwen_steps": {
            # The data directory under the root: the image cache's paths are recorded.
            "vendor": "qwen", "env": {"QWEN_RUNTIME_DIR": "qwen", "AGENT_TEAM_DATA_DIR": "data"},
            "file": f"qwen/projects/{encode_claude_cwd(qwen_t._CWD)}/chats/{qwen_t._SID}.jsonl",
            # A turns call over a prompt image main's store writes: Python answers it.
            "python_reads": ["turns"],
            "steps": [
                _step("write", qwen_steps, 0, 1),
                _step("append", qwen_more, 2, 3),
                # Background work: an agent and a shell started, and a result that is neither.
                _step("append", [qwen_result(
                    "t5", "u3", 12, "success",
                    {"output": "Background agent launched successfully.\ntask_id: rev-7 (internal ID)\nworking"},
                    {"output": "Background shell started.\nid: bg_4c21\npid: 4242"},
                    {"output": "Background shell started. is just file text"})], 2, 4),
                _step("append", [], 2, 20),
            ],
        },
    }


def _norm(value: Any, root: str) -> Any:
    """Paths relative to the scenario root; checkpoint `identity` (dev:inode) dropped."""
    if isinstance(value, dict):
        return {k: _norm(v, root) for k, v in value.items() if k != "identity"}
    if isinstance(value, list):
        return [_norm(v, root) for v in value]
    if isinstance(value, str):
        # A byte cursor serialised into a seen-keys bag key carries its identity too.
        return re.sub(r'"identity": "[^"]*", ', "", value.replace(root, "<root>"), count=1)
    return value


def _pick(obj: Any, fields: tuple[str, ...]) -> dict:
    data = dataclasses.asdict(obj)
    return {k: data[k] for k in fields}


def _activity_dict(event: Any) -> dict:
    data = _pick(event, ACTIVITY_FIELDS)
    full = getattr(event.text, "full", "")
    if full:
        data["full"] = full
    return data


def _turn_dict(turn: Any) -> dict:
    data = _pick(turn, TURN_FIELDS)
    data["calls"] = [dict(c) for c in data["calls"]]
    return data


def _run(scenario: dict, root: Path, make_reader: Callable[[], Any], monkeypatch: pytest.MonkeyPatch,
         before_read: Callable[[int], None] | None = None) -> dict:
    """Read the scenario the watcher's way; return every result, normalised.

    `before_read(n)` runs before the n-th read (the usage and activity calls of
    step n; `n == len(steps)` is the final turns call)."""
    home = root / "home"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv(osplat.paths.home_env_var(), str(home))
    # The data dir, where main's image store writes, is under the root too (a
    # scenario may name another), so a recorded image path is the root's.
    monkeypatch.setenv("AGENT_TEAM_DATA_DIR", str(root / "data"))
    for key, rel in scenario["env"].items():
        monkeypatch.setenv(key, str(root / rel))
    path = root / scenario["file"]
    path.parent.mkdir(parents=True, exist_ok=True)
    clock = [0.0]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    reader = make_reader()
    checkpoint: dict = {}
    seen: set[str] = set()
    steps = []
    for n, step in enumerate(scenario["steps"]):
        with path.open("w" if step["mode"] == "write" else "a", encoding="utf-8", newline="") as fh:
            fh.write(step["text"])
        os.utime(path, (step["mtime"], step["mtime"]))
        clock[0] = step["now"]
        if before_read is not None:
            before_read(n)
        parsed = reader.parse_incremental(path, checkpoint)
        checkpoint = parsed.checkpoint
        got = {"usage": {"events": [_pick(e, USAGE_FIELDS) for e in parsed.events], "checkpoint": parsed.checkpoint}}
        try:
            got["activity"] = [_activity_dict(e) for e in reader.parse_activity(path, seen)]
        except UnicodeDecodeError:
            # main's walk raises on a line that is not UTF-8, after saving its state.
            got["activity"], got["activity_error"] = [], "decode"
        got["bag"] = sorted(seen)
        steps.append(got)
    if before_read is not None:
        before_read(len(scenario["steps"]))
    try:
        turns: Any = [_turn_dict(t) for t in reader.turns_for_session(path, "")]
    except UnicodeDecodeError:
        turns = {"error": "decode"}
    return _norm({"steps": steps, "turns": turns}, str(root))


def _compared(result: dict) -> str:
    """A run's results as one comparable text."""
    return json.dumps(result)


def _same_json(a: Any, b: Any) -> bool:
    """Two parsed JSON documents are the same but for the order of an object's
    keys. Unlike ``==`` on the parsed values, a type is never conflated:
    ``1``, ``1.0`` and ``true`` differ, and so do ``0.0`` and ``-0.0``. NaN
    is the same as NaN. Non-finite values are otherwise out of scope:
    ``json.loads`` already reads ``Infinity`` and ``1e999`` as one value, and
    no fixture writer writes the latter."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_same_json(a[key], b[key]) for key in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(_same_json(x, y) for x, y in zip(a, b))
    if isinstance(a, float):
        return (math.isnan(a) and math.isnan(b)) or repr(a) == repr(b)
    return a == b


def test_the_content_comparison_ignores_key_order_and_nothing_else() -> None:
    assert _same_json(json.loads('{"a": 1, "b": [true, null, "x", 2.5]}'), json.loads('{"b": [true, null, "x", 2.5], "a": 1}'))
    assert _same_json(json.loads('{"a": {"x": 1, "y": 2}}'), json.loads('{"a": {"y": 2, "x": 1}}'))
    assert _same_json(json.loads("[NaN]"), json.loads("[NaN]"))
    for left, right in [("1", "1.0"), ("1", "true"), ("0", "false"), ("0.0", "-0.0"), ('{"a": 1}', '{"a": 1.0}'),
                        ("[1, 2]", "[2, 1]"), ('{"a": 1}', '{"a": 1, "b": 2}'), ('"1"', "1"), ("null", "false"),
                        ("NaN", "1.0"), ("Infinity", "-Infinity"), ('{"a": {"x": 1}}', '{"a": {"x": 1.0}}')]:
        assert not _same_json(json.loads(left), json.loads(right)), (left, right)


def _python_reader(vendor: str) -> Callable[[], Any]:
    return lambda: cli_vendor(vendor).make_log_reader()


def fixture_text(name: str, root: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """Parity fixture ``name`` as the recorder writes it: the scenario, and what
    main's Python readers return for it, read under ``root``."""
    scenario = _scenarios()[name]
    result = _run(scenario, root, _python_reader(scenario["vendor"]), monkeypatch)
    images = rich_images._cache_dir()
    fixture = {
        "vendor": scenario["vendor"],
        "file": scenario["file"],
        # Files beside the transcript, and `[normalised, as written]` cwd
        # pairs: the replay's format has both; qwen's scenarios need neither.
        "sidecars": {},
        "as_written": [],
        # The calls (`<op>@<step>`, or `turns`) the runtime hands to the Python
        # reader; the replay must get exactly that answer there, and take
        # Python's state on from it.
        "python_reads": scenario.get("python_reads") or [],
        # Where main's image store writes, whenever that is under the root
        # (`_run` places it there): the replay names it as the seam does.
        **({"images": images.relative_to(root).as_posix()} if images.is_relative_to(root) else {}),
        "steps": [{**step, "expect": got} for step, got in zip(scenario["steps"], result["steps"])],
        "turns": result["turns"],
    }
    return json.dumps(fixture, ensure_ascii=False, indent=1) + "\n"


#: Where ``record_parity.py`` has the recording test write (unset: nothing is written).
RECORD_DIR_ENV = "NAVIDE_PARITY_RECORD_DIR"


# The fixtures record what main's readers return on Unix, the only place the
# runtime that replays them is built. On Windows the same readers return the
# same paths with its separators.
@pytest.mark.skipif(sys.platform == "win32", reason="the parity fixtures record Unix paths; the runtime is Unix only")
@pytest.mark.parametrize("name", sorted(_scenarios()))
def test_python_readers_match_the_parity_fixtures(name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                  pytestconfig: pytest.Config) -> None:
    """Each checked-in fixture is, byte for byte, what the recorder writes now.

    Under ``tests.cli_runtime_on`` the reader classes are routed, so the
    runtime answers here: the same content is required, in the runtime's own
    key order (``_same_json``)."""
    recorded = (FIXTURES / f"{name}.json").read_bytes()
    now = fixture_text(name, tmp_path, monkeypatch).encode("utf-8")
    routed = pytestconfig.pluginmanager.has_plugin("tests.cli_runtime_on")
    if routed:
        assert _same_json(json.loads(recorded), json.loads(now)), f"{name}.json is not what the readers return now"
    else:
        assert recorded == now, f"{name}.json is not what main's readers return now"


@pytest.mark.skipif(sys.platform == "win32", reason="the parity fixtures record Unix paths; the runtime is Unix only")
@pytest.mark.skipif(bool(os.environ.get(RECORD_DIR_ENV)), reason="not inside a recording")
def test_the_recorder_command_writes_what_is_compared(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                      pytestconfig: pytest.Config) -> None:
    """``record_parity.py`` (its own pytest process) writes the same bytes the
    test above compares against, twice in a row."""
    from tests import record_parity

    if pytestconfig.pluginmanager.has_plugin("tests.cli_runtime_on"):
        pytest.skip("the readers here are routed to the runtime; the recorder records Python")

    names = sorted(_scenarios())
    for out in ("a", "b"):
        assert record_parity.main(["--out", str(tmp_path / out), *names]) == 0
    for name in names:
        written = (tmp_path / "a" / f"{name}.json").read_text(encoding="utf-8")
        assert written == (tmp_path / "b" / f"{name}.json").read_text(encoding="utf-8")
        assert written == fixture_text(name, tmp_path / f"here-{name}", monkeypatch)


@pytest.mark.skipif(not os.environ.get(RECORD_DIR_ENV), reason="only `record_parity.py` records")
@pytest.mark.parametrize("name", sorted(_scenarios()))
def test_record_parity_fixture(name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                               pytestconfig: pytest.Config) -> None:
    """The recorder's writer: one fixture into the directory it names."""
    assert not pytestconfig.pluginmanager.has_plugin("tests.cli_runtime_on"), "fixtures are recorded from Python only"
    target = Path(os.environ[RECORD_DIR_ENV]) / f"{name}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(fixture_text(name, tmp_path, monkeypatch), encoding="utf-8", newline="\n")


@pytest.fixture
def runtime_switch():
    before = cli_runtime.enabled()
    yield cli_runtime
    cli_runtime.apply(before)


def _tally(vendor: str) -> dict[str, int]:
    """The process-wide outcome counts of one CLI now (a copy)."""
    return dict(cli_runtime.status()["calls"].get(vendor, {}))


def _since(before: dict[str, int], vendor: str) -> dict[str, int]:
    """What was counted for ``vendor`` after ``before`` was taken. A test never
    resets the global counts: ``tests.cli_runtime_on`` reads them at the end of
    the session to gate on every fault fallback."""
    now = _tally(vendor)
    return {key: now.get(key, 0) - before.get(key, 0) for key in set(now) | set(before)}


def test_switch_off_is_mains_reader(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, runtime_switch) -> None:
    scenario = _scenarios()["qwen_0_25"]
    runtime_switch.apply(False)
    started: list[Any] = []
    monkeypatch.setattr(cli_runtime, "_Client", lambda exe: started.append(exe))
    expected = _run(scenario, tmp_path / "py", _python_reader(scenario["vendor"]), monkeypatch)
    wrapped = _run(scenario, tmp_path / "rt", lambda: cli_runtime.wrap(cli_vendor(scenario["vendor"]).make_log_reader()),
                   monkeypatch)
    assert _compared(wrapped).replace("/rt", "/py") == _compared(expected)
    assert started == []


def test_settings_turn_the_switch_on_and_off(runtime_switch) -> None:
    runtime_switch.apply_settings({})
    assert not runtime_switch.enabled()
    runtime_switch.apply_settings({cli_runtime.SETTING_KEY: True})
    assert runtime_switch.enabled()
    runtime_switch.apply_settings({cli_runtime.SETTING_KEY: "yes"})
    assert not runtime_switch.enabled()


def test_switch_on_without_a_binary_falls_back_to_python(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                         runtime_switch) -> None:
    scenario = _scenarios()["qwen_0_25"]
    monkeypatch.setenv(cli_runtime.BINARY_ENV, str(tmp_path / "missing"))
    runtime_switch.apply(True)
    expected = _run(scenario, tmp_path / "py", _python_reader("qwen"), monkeypatch)
    wrapped = _run(scenario, tmp_path / "rt", lambda: cli_runtime.wrap(cli_vendor("qwen").make_log_reader()), monkeypatch)
    assert json.dumps(wrapped).replace("/rt", "/py") == json.dumps(expected)


def test_flipping_the_switch_mid_session_changes_no_checkpoint_bag_or_event(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, runtime_switch) -> None:
    """The two readers share their state: a session read by Rust, then by
    Python, then by Rust again over the same growing transcript gives exactly
    the events, checkpoints and seen-keys bag of an all-Python run."""
    cli_runtime_build.binary()
    scenario = _scenarios()["qwen_0_25"]
    vendor = scenario["vendor"]
    reads = len(scenario["steps"]) + 1  # the steps, then the turns call
    assert reads >= 4, "enough reads to flip twice"
    first, second = max(1, reads // 3), max(2, 2 * reads // 3)
    on = [not first <= n < second for n in range(reads)]  # Rust, Python, Rust
    runtime_switch.apply(False)
    expected = json.loads(_compared(_run(scenario, tmp_path / "py", _python_reader(vendor), monkeypatch)))

    answered: list[int] = []

    def flip(n: int) -> None:
        runtime_switch.apply(on[n])
        answered.append(cli_runtime.status()["calls"].get(vendor, {}).get("rust", 0))

    before = _tally(vendor)
    wrapped = _run(scenario, tmp_path / "rt", lambda: cli_runtime.wrap(cli_vendor(vendor).make_log_reader()),
                   monkeypatch, before_read=flip)
    got = json.loads(_compared(wrapped).replace("/rt", "/py"))
    assert _same_json(got, expected)
    final = _tally(vendor)
    # Each phase was read by who it should be: Rust answered before and after
    # the Python phase, and nothing during it.
    assert answered[first] > answered[0], "Rust read the start of the session"
    assert answered[second] == answered[first], "Python read the middle of the session"
    assert final["rust"] > answered[second], "Rust read the end of it"
    gained = _since(before, vendor)
    assert gained["fallback"] == gained["unreadable"] == 0


def _asking(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, bool]]:
    """Every call the seam puts to the runtime from now on, as (op, answered)."""
    asked: list[tuple[str, bool]] = []
    real_call = cli_runtime._call

    def counting(vendor: str, op: str, **fields: Any):  # noqa: ANN202
        answer = real_call(vendor, op, **fields)
        asked.append((op, answer is not None))
        return answer

    monkeypatch.setattr(cli_runtime, "_call", counting)
    return asked


@pytest.mark.parametrize("name", sorted(_scenarios()))
def test_switch_on_matches_python(name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, runtime_switch,
                                  pytestconfig: pytest.Config) -> None:
    """With the switch on a wrapped reader returns what main's returns, and
    its calls are the runtime's (but those the scenario hands to Python)."""
    cli_runtime_build.binary()
    scenario = _scenarios()[name]
    # The expected run is Python's even when a plugin routes every reader class.
    runtime_switch.apply(False)
    expected = _run(scenario, tmp_path / "py", _python_reader(scenario["vendor"]), monkeypatch)
    runtime_switch.apply(True)
    before = _tally(scenario["vendor"])
    asked = _asking(monkeypatch)
    wrapped = _run(scenario, tmp_path / "rt",
                   lambda: cli_runtime.wrap(cli_vendor(scenario["vendor"]).make_log_reader()), monkeypatch)
    assert _same_json(json.loads(_compared(wrapped).replace("/rt", "/py")), json.loads(_compared(expected)))
    _answered_like_the_scenario_says(scenario, [op for op, answered in asked if answered],
                                     _since(before, scenario["vendor"]), pytestconfig)


@pytest.mark.skipif(sys.platform == "win32", reason="the parity fixtures record Unix paths; the runtime is Unix only")
@pytest.mark.parametrize("name", sorted(_scenarios()))
def test_the_runtime_answers_what_each_fixture_records(name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                       runtime_switch, pytestconfig: pytest.Config) -> None:
    """Through the seam, the runtime answers each call as the checked-in
    fixture records it, through the wire as well as in the crate's own replay
    (``tests/parity.rs``)."""
    cli_runtime_build.binary()
    scenario = _scenarios()[name]
    recorded = json.loads((FIXTURES / f"{name}.json").read_bytes())
    runtime_switch.apply(True)
    before = _tally(scenario["vendor"])
    asked = _asking(monkeypatch)
    wrapped = _run(scenario, tmp_path, lambda: cli_runtime.wrap(cli_vendor(scenario["vendor"]).make_log_reader()),
                   monkeypatch)
    want = {"steps": [step["expect"] for step in recorded["steps"]], "turns": recorded["turns"]}
    assert _same_json(json.loads(_compared(wrapped)), want)
    _answered_like_the_scenario_says(scenario, [op for op, answered in asked if answered],
                                     _since(before, scenario["vendor"]), pytestconfig)


def _answered_like_the_scenario_says(scenario: dict, calls: list[str], counts: dict[str, int],
                                     pytestconfig: pytest.Config) -> None:
    # The Rust process answered every routed call but the ones the scenario
    # names: those were Python's, and no call fell back for a fault.
    handed_over = scenario.get("python_reads") or []
    steps = len(scenario["steps"])
    # qwen's `turns_for_session` calls `parse_activity` on the wrapped reader:
    # when the turns call is Python's, that nested activity call is the
    # runtime's, once.
    nested = ["activity"] if "turns" in handed_over else []
    assert sorted(calls) == sorted(
        ["usage"] * (steps - sum(r.startswith("usage@") for r in handed_over))
        + ["activity"] * (steps - sum(r.startswith("activity@") for r in handed_over))
        + ["turns"] * ("turns" not in handed_over)
        + nested)
    # Under the plugin the reader class is routed as well as the wrapped
    # instance, so each hand-over meets two routes and is counted by both.
    routes = 2 if pytestconfig.pluginmanager.has_plugin("tests.cli_runtime_on") else 1
    assert counts["python"] == len(handed_over) * routes
    assert counts["fallback"] == counts["unreadable"] == counts["unsupported"] == 0
