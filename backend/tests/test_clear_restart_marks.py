"""/clear, then Navide quit before the hook's request arrived: the pane reopens on the
new conversation, from the file the hook left before it asked. Every transcript is made up.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from agent_team_backend import agent_messaging, guard_hooks, hook_auth, session_marks
from agent_team_backend import app as app_module
from agent_team_backend.claude_hooks import _build_curl_command
from agent_team_backend.cli_vendors.claude import encode_claude_cwd
from agent_team_backend.log_readers.attribution import Attribution
from agent_team_backend.projects import PaneRecord, ProjectStore

OLD, NEW, OTHER = "6f57be14-ecda-4ef4-887d-2405724f35e6", "17733757-113e-4835-a73e-23cbe2077338", "09ac6287-9766-4a65-b631-ce1103ad0689"
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="runs the hook under a POSIX shell")
SHELLS = [s for s in ("bash", "dash", "sh") if shutil.which(s)]


def _payload(**over) -> str:
    return json.dumps({
        "session_id": NEW, "transcript_path": f"/p/客戶 \"a\"/{NEW}.jsonl", "cwd": "/p/客戶 \"a\"",
        "hook_event_name": "SessionStart", "source": "clear", **over,
    }, ensure_ascii=False, separators=(",", ":"))


# ── the hook command ─────────────────────────────────────────────────────────

@pytest.fixture()
def listener(tmp_path: Path):
    got: list[tuple[bytes, dict]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            got.append((self.rfile.read(int(self.headers["Content-Length"])), dict(self.headers)))
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = tmp_path / "port"
    port.write_text(str(server.server_port))
    yield SimpleNamespace(got=got, port=port)
    server.shutdown()
    server.server_close()


def _fire(shell: str, port: Path, payload: str, mark: Path | None, kind: str = "session_start"):
    env = {"PATH": "/usr/bin:/bin", guard_hooks.PANE_TOKEN_ENV: "tok"}
    if mark is not None:
        env[session_marks.ENV] = str(mark)
    return subprocess.run([shell, "-c", _build_curl_command(str(port), kind)], input=payload.encode(),
                          capture_output=True, env=env, timeout=30)


@posix_only
@pytest.mark.parametrize("shell", SHELLS)
def test_the_hook_leaves_only_the_new_id_and_still_reports(shell, listener, tmp_path) -> None:
    mark = tmp_path / "mark"
    done = _fire(shell, listener.port, _payload(), mark)
    assert (done.returncode, done.stdout, done.stderr) == (0, b"", b"")
    assert mark.read_text() == NEW + "\n"
    assert stat.S_IMODE(mark.stat().st_mode) == 0o600
    assert [body for body, _ in listener.got] == [_payload().encode()]  # to the byte
    assert listener.got[0][1][guard_hooks.PANE_TOKEN_HEADER] == "tok"


@posix_only
@pytest.mark.parametrize("shell", SHELLS)
def test_a_mark_that_cannot_be_written_does_not_stop_the_report(shell, listener, tmp_path) -> None:
    done = _fire(shell, listener.port, _payload(), tmp_path / "no such folder" / "mark")
    assert (done.returncode, done.stderr) == (0, b"")
    assert [body for body, _ in listener.got] == [_payload().encode()]


@posix_only
@pytest.mark.parametrize("shell", SHELLS)
def test_the_mark_is_left_with_navide_already_gone(shell, listener, tmp_path) -> None:
    mark = tmp_path / "mark"
    for port in (tmp_path / "none", listener.port):
        if port is listener.port:
            port.write_text("1")  # refused
        mark.unlink(missing_ok=True)
        assert _fire(shell, port, _payload(), mark).returncode == 0
        assert mark.read_text() == NEW + "\n"
    assert listener.got == []


@posix_only
@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("payload", [
    _payload(source="startup"), _payload(source="resume"), _payload(source="compact"),
    _payload(session_id="../../x"), _payload(session_id=""), "{}", "", 'garbage "source":"clear"',
    _payload(source="startup", cwd='/p/"source":"clear"'),
])
def test_only_a_clear_with_a_plain_id_is_noted(shell, payload, listener, tmp_path) -> None:
    mark = tmp_path / "mark"
    assert _fire(shell, listener.port, payload, mark).returncode == 0
    assert not mark.exists()
    assert [body for body, _ in listener.got] == [payload.encode()]


@posix_only
@pytest.mark.parametrize("shell", SHELLS)
def test_a_claude_outside_navide_or_opened_before_the_update_reports_as_before(shell, listener, tmp_path) -> None:
    assert _fire(shell, listener.port, _payload(), None).returncode == 0
    assert [body for body, _ in listener.got] == [_payload().encode()]
    assert {p.name for p in tmp_path.iterdir()} == {"port", "hook-auth"}


@posix_only
@pytest.mark.parametrize("shell", SHELLS)
def test_the_hook_from_before_the_update_and_the_new_one_side_by_side(shell, listener, tmp_path, monkeypatch) -> None:
    """Another copy of Navide, or an entry not rewritten yet, still has the old text."""
    from agent_team_backend import osplat

    render = osplat.scripts.hook_post_json
    with monkeypatch.context() as m:
        m.setattr(osplat, "scripts", SimpleNamespace(hook_post_json=lambda *a, **k: render(*a, **{**k, "mark_env": ""})))
        before = _build_curl_command(str(listener.port), "session_start")
    mark = tmp_path / "mark"
    env = {"PATH": "/usr/bin:/bin", guard_hooks.PANE_TOKEN_ENV: "tok", session_marks.ENV: str(mark)}
    done = subprocess.run([shell, "-c", before], input=_payload().encode(), capture_output=True, env=env, timeout=30)
    assert (done.returncode, done.stderr, mark.exists()) == (0, b"", False)
    assert _fire(shell, listener.port, _payload(), mark).returncode == 0
    assert mark.read_text() == NEW + "\n"
    assert [body for body, _ in listener.got] == [_payload().encode()] * 2


def test_only_claudes_session_start_hook_changed() -> None:
    for kind in ("stop", "pre_tool_use", "post_tool_use", "notification", "subagent_stop"):
        assert session_marks.ENV not in _build_curl_command("/p", kind)
    assert session_marks.ENV not in _build_curl_command("/p", "session_start", endpoint="qwen")
    assert session_marks.ENV in _build_curl_command("/p", "session_start")


def test_the_windows_hook_notes_before_it_asks_and_asks_either_way() -> None:
    from agent_team_backend.osplat import _windows

    asked = dict(port_file="p", header_file="h", url_path="/u", event="session_start", timeout_s=2)
    plain = _windows.scripts.hook_post_json(**asked)
    marked = _windows.scripts.hook_post_json(**asked, mark_env=session_marks.ENV)
    assert "\n" not in marked and marked.endswith("exit 0")
    assert plain.split("; exit 0")[0].split("if ($PORT) { ")[1].removesuffix(" }") in marked  # unset: as before
    assert marked.index("WriteAllText($MARK") < marked.index("curl.exe")
    for step in ("WriteAllText($MARK", "WriteAllBytes($TMP"):
        assert "catch" in marked[marked.index(step):marked.index("}", marked.index(step)) + 12]
    assert "OutputEncoding" not in marked and "New-Object" not in marked
    # An unset TEMP would put the file in the user's project (Combine gives a relative path).
    assert marked.index("if (-not $env:TEMP) { throw") < marked.index("$TMP = [IO.Path]::Combine($env:TEMP")
    # The one thing in double quotes is the address, as before: the patterns do not
    # depend on how a double quote gets through to PowerShell.
    assert marked.count('"') == 2 * marked.count("http://127.0.0.1:$PORT/u")
    source, sid = (p.replace("\\x22", '"') for p in re.findall(r"-match '([^']+)'", marked))
    assert re.search(source, _payload()) and re.search(sid, _payload())[1] == NEW
    assert re.search(source, json.dumps(json.loads(_payload())))  # spaced
    assert not re.search(source, _payload(source="startup"))


# ── the backend ──────────────────────────────────────────────────────────────

@pytest.fixture()
def world(monkeypatch, tmp_path):
    """Two claude panes of one folder and a transcript of each conversation."""
    monkeypatch.setenv("AGENT_TEAM_DATA_DIR", str(tmp_path / "data"))
    home = tmp_path / "claude-home"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))
    ws = tmp_path / "ws"
    ws.mkdir()
    folder = home / "projects" / encode_claude_cwd(str(ws))
    folder.mkdir(parents=True)
    for sid in (OLD, NEW):
        (folder / f"{sid}.jsonl").write_text(json.dumps(
            {"type": "user", "sessionId": sid, "cwd": str(ws), "message": {"role": "user", "content": sid[:4]}}) + "\n")
    events: list[dict] = []

    async def broadcast(event, **_kw):
        events.append(event)

    attribution = Attribution(list(app_module.attribution._readers.values()),
                              workspaces_path=tmp_path / "workspace-associations.json")
    monkeypatch.setattr(app_module, "broadcast", broadcast)
    monkeypatch.setattr(app_module, "attribution", attribution)
    monkeypatch.setattr(app_module, "project_store", ProjectStore())
    monkeypatch.setattr(app_module, "track_live_session", lambda **_k: None)
    running: set[str] = set()
    monkeypatch.setattr(app_module, "_pane_running", lambda pane_id: pane_id in running)
    project = app_module.project_store.load_or_create(str(ws))
    for pane_id, sid in (("pb", OLD), ("pa", OTHER)):
        project.panes.append(PaneRecord(pane_id=pane_id, agent="claude", session_id=sid, spawn_status="spawned"))
    app_module.project_store.save(project)

    def leave(pane_id: str = "pb", text: str = NEW + "\n", age_days: float = 0) -> Path:
        path = Path(session_marks.spawn_env(pane_id)[session_marks.ENV])
        path.write_text(text)
        if age_days:
            then = time.time() - age_days * 86400
            os.utime(path, (then, then))
        return path

    def on(pane_id: str = "pb") -> str:
        return next(p for p in app_module.project_store.peek(str(ws)).panes if p.pane_id == pane_id).session_id

    def files() -> dict[str, tuple[str, int]]:
        return {str(p): (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
                for p in home.rglob("*") if p.is_file()}

    yield SimpleNamespace(ws=str(ws), events=events, attribution=attribution, running=running,
                          leave=leave, on=on, files=files)
    agent_messaging._ALIASES.clear()


async def _open(w) -> None:
    await app_module.take_up_clear_marks(w.ws)


async def test_the_pane_reopens_on_the_new_conversation_once(world) -> None:
    mark = world.leave()
    await _open(world)
    assert (world.on(), world.on("pa")) == (NEW, OTHER)
    assert not mark.exists()


async def _ask(kind: str, payload: dict) -> dict:
    class Ws:
        sent: list[dict] = []

        async def send_json(self, payload) -> None:
            self.sent.append(payload)

    ws = Ws()
    await app_module.handle_message(app_module.Session(ws), {"id": "m", "type": kind, "payload": payload})
    return ws.sent[0]["payload"]


async def test_opening_a_workspace_asks_before_the_window_is_answered(world) -> None:
    world.leave()
    panes = (await _ask("project.peek", {"workspace_path": world.ws}))["project"]["panes"]
    assert {p["pane_id"]: p["session_id"] for p in panes} == {"pb": NEW, "pa": OTHER}


async def test_the_pane_that_was_guessed_to_be_on_it_lets_go(world) -> None:
    app_module.project_store.note_session_before(world.ws, pane_id="pa", session_id=NEW, heard=True)
    app_module.project_store.record_manual_pane_session(world.ws, pane_id="pa", session_id=NEW)
    world.leave()
    await _open(world)
    assert (world.on(), world.on("pa")) == (NEW, OTHER)


async def test_one_another_pane_is_really_on_is_left_to_it(world) -> None:
    app_module.project_store.record_detected_session(world.ws, pane_id="pa", session_id=NEW)
    mark = world.leave()
    await _open(world)
    assert (world.on(), world.on("pa")) == (OLD, NEW)
    assert not mark.exists()


@pytest.mark.parametrize("text", ["", "\n", "nonsense", NEW[:20], NEW + "x", "../../etc", "\x00" * 40, "客" * 40, "a" * 100_000])
async def test_a_damaged_mark_is_ignored_and_cleared(world, text) -> None:
    mark = world.leave(text=text)
    await _open(world)
    assert world.on() == OLD
    assert not mark.exists()


async def test_an_expired_mark_is_ignored_and_cleared(world) -> None:
    mark = world.leave(age_days=31)
    await _open(world)
    assert world.on() == OLD
    assert not mark.exists()


async def test_nothing_about_a_mark_can_stop_a_workspace_from_opening(world, monkeypatch) -> None:
    session_marks.spawn_env("pb")
    (session_marks.folder() / "pb").mkdir()  # not even a file
    await _open(world)
    assert world.on() == OLD
    monkeypatch.setattr(session_marks, "pending", lambda: 1 / 0)
    await _open(world)


async def test_a_running_pane_keeps_its_own_word(world) -> None:
    mark = world.leave()
    world.running.add("pb")
    await _open(world)
    assert world.on() == OLD and mark.exists()


async def test_a_window_reload_gives_the_pane_a_new_id_and_the_mark_follows(world) -> None:
    world.leave("before-reload")
    session_marks.follow("pb", ["before-reload"])
    await _open(world)
    assert world.on() == NEW
    assert list(session_marks.folder().iterdir()) == []


async def test_only_a_cli_still_running_under_a_former_id_needs_following(world, monkeypatch) -> None:
    agent_messaging.add_aliases("pb", ["running-id", "ended-id"], world.ws)
    terms = {"t1": SimpleNamespace(pane_id="running-id", closed=False), "t2": SimpleNamespace(pane_id="ended-id", closed=True)}
    monkeypatch.setattr(app_module, "_PTY_OWNERS", dict.fromkeys(terms, SimpleNamespace(terminals=terms)))
    session_marks.spawn_env("pb")
    await app_module.follow_clear_marks("pb")
    assert [p.name for p in session_marks.folder().iterdir()] == ["running-id.now"]


async def test_starting_a_pane_again_forgets_what_it_left_before(world) -> None:
    world.leave()
    session_marks.spawn_env("pb")
    await _open(world)
    assert world.on() == OLD


async def test_binding_to_a_conversation_later_overrules_the_mark(world) -> None:
    from agent_team_backend.log_readers.attribution import SessionBinding

    mark = world.leave()
    await app_module._publish_bound_session(
        SessionBinding(pane_id="pb", resume_id=OTHER, workspace_path=world.ws), "claude", OTHER, world.ws)
    assert not mark.exists()


def test_a_report_that_arrives_clears_the_mark(world, monkeypatch) -> None:
    world.attribution.register_pane("pb", vendor="claude", cwd=world.ws, workspace_path=world.ws,
                                    explicit_session_id=OLD)
    monkeypatch.setattr(app_module, "_pane_for_guard_token", lambda token: "pb" if token == "tok" else "")
    client = TestClient(app_module.app, base_url="http://127.0.0.1")
    client.headers[hook_auth.HEADER] = hook_auth.token()

    def report(source: str) -> None:
        client.post("/hooks/claude", content=_payload(source=source, cwd=world.ws).encode(), headers={
            "X-Agent-Team-Event": "session_start", guard_hooks.PANE_TOKEN_HEADER: "tok"})

    mark = world.leave()
    report("startup")  # a claude the agent runs in the pane
    assert mark.exists()
    report("clear")
    assert world.on() == NEW and not mark.exists()
    world.leave()  # the background hook had claimed it before this one wrote
    report("clear")
    assert not mark.exists()


async def test_the_conversations_themselves_are_never_touched(world) -> None:
    """The user asked whether a conversation can get lost: only what a pane is on changes."""
    before = world.files()
    assert len(before) == 2
    app_module.project_store.note_session_before(world.ws, pane_id="pa", session_id=NEW, heard=True)
    app_module.project_store.record_manual_pane_session(world.ws, pane_id="pa", session_id=NEW)
    for text, age in (("nonsense", 0), (NEW, 31), (NEW, 0)):
        world.leave(text=text, age_days=age)
        await _open(world)
        assert world.files() == before
    assert (world.on(), world.on("pa")) == (NEW, OTHER)


def test_the_folder_is_private_and_an_odd_pane_id_gets_no_mark(world) -> None:
    assert session_marks.spawn_env("../x") == {} and session_marks.spawn_env("") == {}
    session_marks.spawn_env("pb")
    if sys.platform != "win32":
        assert stat.S_IMODE(session_marks.folder().stat().st_mode) == 0o700


# ── reopening it with nothing said yet ───────────────────────────────────────

def _record(world, pane_id: str = "pb") -> dict:
    project = app_module.project_store.peek(world.ws)
    return next(p for p in project.to_dict()["panes"] if p["pane_id"] == pane_id)


@pytest.fixture()
def reporting(world, monkeypatch):
    world.attribution.register_pane("pb", vendor="claude", cwd=world.ws, workspace_path=world.ws,
                                    explicit_session_id=OLD)
    monkeypatch.setattr(app_module, "_pane_for_guard_token", lambda token: "pb" if token == "tok" else "")
    client = TestClient(app_module.app, base_url="http://127.0.0.1")
    client.headers[hook_auth.HEADER] = hook_auth.token()

    def report(kind: str, session_id: str = NEW, **over) -> None:
        client.post("/hooks/claude", content=_payload(session_id=session_id, cwd=world.ws, **over).encode(),
                    headers={"X-Agent-Team-Event": kind, guard_hooks.PANE_TOKEN_HEADER: "tok"})
    return report


def test_the_record_says_a_conversation_began_with_clear_until_something_is_said(world, reporting) -> None:
    assert "started_over" not in _record(world)
    reporting("session_start")
    assert _record(world)["started_over"] == NEW  # the id, nothing else
    reporting("notification")  # an idle prompt says nothing
    assert _record(world)["started_over"] == NEW
    reporting("stop")
    assert "started_over" not in _record(world)


@pytest.mark.parametrize("source", ["resume", "compact"])
def test_no_other_way_to_a_new_id_is_recorded_as_a_clear(world, reporting, source) -> None:
    reporting("session_start", source=source)
    assert world.on() == NEW and "started_over" not in _record(world)


async def test_the_record_holds_only_while_the_pane_is_on_that_conversation(world) -> None:
    (Path(os.environ["CLAUDE_CONFIG_DIR"]) / "projects" / encode_claude_cwd(world.ws) / f"{NEW}.jsonl").unlink()
    world.leave()
    await _open(world)
    assert _record(world)["started_over"] == NEW
    app_module.project_store.record_detected_session(world.ws, pane_id="pb", session_id=OTHER)
    assert "started_over" not in _record(world)


async def test_one_with_something_said_in_it_is_not_recorded_as_empty(world) -> None:
    world.leave()  # its transcript is there
    await _open(world)
    assert world.on() == NEW and "started_over" not in _record(world)


# ── closed and opened again with Navide running all along ────────────────────

async def _reopen(world) -> dict:
    """What a window asks before it opens a pane that is put away."""
    return await _ask("agent.session_exists", {"agent": "claude", "workspace_path": world.ws, "pane_id": "pb",
                                               "session_id": OLD})


async def test_a_pane_put_away_and_opened_again_goes_on_from_the_clear_nobody_heard(world) -> None:
    (Path(os.environ["CLAUDE_CONFIG_DIR"]) / "projects" / encode_claude_cwd(world.ws) / f"{NEW}.jsonl").unlink()
    before = world.files()
    mark = world.leave()
    world.running.add("pb")
    answer = await _reopen(world)  # still running: it is where it says
    assert (answer["session_id"], world.on(), mark.exists()) == (OLD, OLD, True)
    world.running.clear()
    answer = await _reopen(world)
    assert (answer["session_id"], answer["started_over"], answer["exists"]) == (NEW, NEW, False)
    assert (world.on(), mark.exists()) == (NEW, False)
    assert world.files() == before


async def test_a_pane_that_was_not_cleared_opens_where_it_was(world) -> None:
    answer = await _reopen(world)
    assert (answer["session_id"], answer["started_over"], world.on()) == (OLD, "", OLD)


# ── the record outlives the backend that wrote it ────────────────────────────

@pytest.fixture()
def restarted(world, reporting, monkeypatch):
    """/clear was heard, nothing said, and Navide started again: only the record knows."""
    transcript = Path(os.environ["CLAUDE_CONFIG_DIR"]) / "projects" / encode_claude_cwd(world.ws) / f"{NEW}.jsonl"
    text = transcript.read_text()
    transcript.unlink()
    reporting("session_start")
    monkeypatch.setattr(app_module, "_began_empty", {})
    assert _record(world)["started_over"] == NEW
    return SimpleNamespace(transcript=transcript, text=text, report=reporting)


async def test_after_a_restart_the_first_turn_still_ends_the_record_of_the_clear(world, restarted) -> None:
    await _open(world)  # no file was left: the hook was heard
    assert _record(world)["started_over"] == NEW
    restarted.report("stop")  # the pane reopened under the same id
    assert "started_over" not in _record(world)


async def test_after_a_restart_one_with_a_transcript_is_no_longer_recorded_as_empty(world, restarted) -> None:
    restarted.transcript.write_text(restarted.text)  # said, and quit before the turn ended
    await _open(world)
    assert world.on() == NEW and "started_over" not in _record(world)
