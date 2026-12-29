"""Rewake delivery: POST /hooks/claude/rewake parking a background hook.

The Stop hook covers a message that arrives while a claude pane is working. A
pane sitting idle runs no hook at all, so instead one is left waiting here and
answered when there is something to say — Claude Code wakes the agent on the
hook's exit code and shows its stderr as a system reminder, with nothing typed
into the pane.

What is worth pinning down is the shape of that answer, that a waiter is never
answered twice, and that everything which cannot produce one returns promptly:
declining is what leaves the message to the ordinary typed path, while hanging
on would hold the channel open against a pane that no longer has it.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient

from agent_team_backend import app as app_module
from agent_team_backend import claude_hooks, hook_auth, osplat, push_delivery
from agent_team_backend.app import app
from tests import hook_shell


@pytest.fixture()
def client() -> TestClient:
    # base_url pinned to loopback: the default "testserver" Host is exactly
    # what reject_foreign_host refuses.
    client = TestClient(app, base_url="http://127.0.0.1")
    # What the installed hook presents, read out of the 0600 header file when
    # it fires. Tests about a missing or wrong secret override it per request.
    client.headers[hook_auth.HEADER] = hook_auth.token()
    return client


@pytest.fixture()
def events(monkeypatch) -> list[dict]:
    captured: list[dict] = []

    async def fake_broadcast(event, **_kwargs):
        captured.append(event)

    monkeypatch.setattr(app_module, "broadcast", fake_broadcast)
    return captured


@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    push_delivery._reset_for_test()
    monkeypatch.setattr(
        app_module.attribution, "pane_for_session", lambda _sid: ("pane-1", "/ws/alpha", "")
    )
    yield
    push_delivery._reset_for_test()


def _url() -> str:
    """The endpoint as the installed hook addresses it. The secret travels in a
    header, never in the URL — see hook_auth."""
    return "/hooks/claude/rewake"


def _auth() -> dict[str, str]:
    """The header the installed hook presents; the raw httpx clients below do
    not go through the `client` fixture that carries it by default."""
    return {hook_auth.HEADER: hook_auth.token()}


def _park(client: TestClient, session_id: str = "s-1"):
    return client.post(_url(), headers=_auth(), json={"session_id": session_id})


# ── the endpoint ────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_a_parked_hook_is_answered_with_the_envelope(events) -> None:
    import httpx

    async def push_once() -> None:
        # Wait for the request to register its waiter, then hand it a message.
        for _ in range(400):
            if push_delivery.is_ready("pane-1"):
                break
            await asyncio.sleep(0.01)
        assert await push_delivery.deliver(
            "pane-1", "[Navide MSG] from: builder-1\ndo the thing"
        ) == (True, "")

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as http:
        pusher = asyncio.create_task(push_once())
        resp = await http.post(_url(), headers=_auth(), json={"session_id": "s-1"})
        await pusher
    assert resp.status_code == 200
    body = resp.text
    assert "[Navide MSG] from: builder-1" in body
    assert "do the thing" in body
    # The reminder prefix is what tells the agent this is work handed to it,
    # rather than a note about its own run.
    assert body.startswith("[Navide]")


@pytest.mark.asyncio
async def test_a_waiter_is_answered_only_once(events) -> None:
    """The envelope is consumed by the hook that took it: a second message has
    to wait for the next waiter rather than vanishing into a spent one."""
    import httpx

    async def push_twice() -> None:
        for _ in range(400):
            if push_delivery.is_ready("pane-1"):
                break
            await asyncio.sleep(0.01)
        assert await push_delivery.deliver("pane-1", "first") == (True, "")
        assert await push_delivery.deliver("pane-1", "second") == (False, "not-armed")

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as http:
        pusher = asyncio.create_task(push_twice())
        resp = await http.post(_url(), headers=_auth(), json={"session_id": "s-1"})
        await pusher
    assert "first" in resp.text
    assert "second" not in resp.text


def test_a_session_no_pane_owns_is_declined_at_once(
    client: TestClient, events, monkeypatch
) -> None:
    monkeypatch.setattr(app_module, "_REWAKE_ATTRIBUTION_WAIT_S", 0.0)
    monkeypatch.setattr(app_module.attribution, "pane_for_session", lambda _sid: ("", None, None))
    resp = _park(client)
    assert resp.status_code == 200
    assert resp.text == ""


def test_a_payload_without_a_session_is_declined_at_once(client: TestClient, events) -> None:
    resp = client.post(_url(), headers=_auth(), json={})
    assert resp.status_code == 200
    assert resp.text == ""


def test_the_wait_ends_empty_rather_than_hanging(
    client: TestClient, events, monkeypatch
) -> None:
    monkeypatch.setattr(push_delivery, "HOOK_WAIT_S", 0.05)
    resp = _park(client)
    assert resp.status_code == 200
    assert resp.text == ""
    # And the channel is announced gone, so no window keeps offering it.
    states = [e["payload"] for e in events if e["type"] == "agent_msg.push_state"]
    assert states[0]["ready"] is True
    assert states[-1]["ready"] is False


def test_the_channel_is_announced_while_a_hook_is_parked(
    client: TestClient, events, monkeypatch
) -> None:
    monkeypatch.setattr(push_delivery, "HOOK_WAIT_S", 0.05)
    _park(client)
    states = [e["payload"] for e in events if e["type"] == "agent_msg.push_state"]
    assert states[0] == {"pane_id": "pane-1", "kind": "rewake", "ready": True}


def test_a_pane_running_another_cli_is_never_parked(
    client: TestClient, events, monkeypatch
) -> None:
    """register_hook_pane consults the vendor registry, so only a CLI that
    declares the channel can hold one open."""
    monkeypatch.setattr(push_delivery, "channel_for", lambda _key: None)
    resp = _park(client)
    assert resp.status_code == 200
    assert resp.text == ""


@pytest.mark.asyncio
async def test_an_envelope_past_the_cli_cap_is_left_to_the_typed_path() -> None:
    """Claude Code writes hook output past 10,000 characters to a file and
    shows a preview instead, so half an instruction would reach the agent."""
    push_delivery.register_hook_pane("pane-1", "claude")
    assert push_delivery.arm_hook("pane-1") is not None
    assert await push_delivery.deliver("pane-1", "x" * 10_001) == (False, "too-long")
    # Just inside the cap, with the prefix counted, still goes.
    assert await push_delivery.deliver("pane-1", "ok") == (True, "")


def _no_parking(monkeypatch) -> None:
    """Make a refusal test fail closed.

    A test that says "this request is refused" must go red the moment the gate
    is missing — not wait on whatever the request does next. Without this, an
    unauthenticated request that slipped through would park a waiter for
    HOOK_WAIT_S (thirty minutes) and the test would hang: no result at all,
    which every runner reads as "still going" rather than "broken". So the
    first thing past the gate that changes state is replaced with an immediate
    failure; a refused request never reaches it."""
    def reached(*_args, **_kwargs):
        raise AssertionError("the gate is missing: an unauthenticated request reached the waiter")

    monkeypatch.setattr(push_delivery, "register_hook_pane", reached)
    monkeypatch.setattr(push_delivery, "wait_for_hook", reached)


def test_a_request_without_the_hook_secret_is_refused(
    client: TestClient, events, monkeypatch
) -> None:
    """Anything that never went through this machine's installer — another
    local account included — must not be able to park on someone's pane."""
    _no_parking(monkeypatch)
    resp = client.post(_url(), headers={hook_auth.HEADER: ""}, json={"session_id": "s-1"})
    assert resp.status_code == 403
    assert resp.text == ""
    assert not push_delivery.is_ready("pane-1")


def test_a_request_with_the_wrong_hook_secret_is_refused(
    client: TestClient, events, monkeypatch
) -> None:
    _no_parking(monkeypatch)
    resp = client.post(_url(), headers={hook_auth.HEADER: "stale-token"}, json={"session_id": "s-1"})
    assert resp.status_code == 403
    assert resp.text == ""


def test_a_switched_off_channel_is_declined_before_the_attribution_wait(
    client: TestClient, events, monkeypatch
) -> None:
    """Every claude Stop fires this hook, whether the channel is on or not, and
    an external `claude` fires it too. Waiting 30 seconds for an attribution
    that will never be used leaves one background curl parked per turn."""
    async def never(_session_id: str) -> str:
        raise AssertionError("the attribution wait was entered")

    monkeypatch.setattr(app_module, "_rewake_pane_id", never)
    push_delivery.set_disabled_reader(lambda: {"claude"})
    try:
        resp = _park(client)
    finally:
        push_delivery.set_disabled_reader(None)
    assert resp.status_code == 200
    assert resp.text == ""


def test_a_hook_that_hangs_up_takes_its_waiter_with_it(
    client: TestClient, events, monkeypatch
) -> None:
    """The user ran `/exit` inside a pane they left open, so the curl died. The
    future the request awaits is untouched by that, and a pane left advertising
    a channel would report every message pushed to it as delivered with no
    agent anywhere near it.

    The disconnect itself is stubbed rather than staged: an ASGI transport does
    not deliver `http.disconnect` on a cancelled client call, so driving it for
    real would need a live server and would test the transport rather than what
    this endpoint does about it.
    """
    async def gone(_request):
        return None

    monkeypatch.setattr(app_module, "_hook_still_connected", gone)
    resp = _park(client)
    assert resp.status_code == 200
    assert resp.text == ""
    # The waiter is dropped, not merely unanswered: the pane stops offering the
    # channel, and a message arriving now is refused rather than swallowed.
    assert not push_delivery.is_ready("pane-1")
    assert asyncio.run(push_delivery.deliver("pane-1", "hi")) == (False, "not-armed")
    states = [e["payload"] for e in events if e["type"] == "agent_msg.push_state"]
    assert states[-1]["ready"] is False


# ── the installed hook ──────────────────────────────────────────────────────
def _installed(tmp_path) -> dict:
    settings = tmp_path / "settings.json"
    claude_hooks.install_hooks("/tmp/port", settings_file=settings)
    return json.loads(settings.read_text(encoding="utf-8"))["hooks"]


def _rewake_hooks(hooks: dict, event: str) -> list[dict]:
    return [
        h
        for entry in hooks.get(event, [])
        for h in entry.get("hooks", [])
        if h.get("asyncRewake")
    ]


def test_the_waiter_is_armed_at_session_start_and_re_armed_at_every_stop(tmp_path) -> None:
    hooks = _installed(tmp_path)
    assert len(_rewake_hooks(hooks, "SessionStart")) == 1
    assert len(_rewake_hooks(hooks, "Stop")) == 1
    # UserPromptSubmit is deliberately not armed — see claude_hooks.
    assert _rewake_hooks(hooks, "UserPromptSubmit") == []


def test_the_stop_event_keeps_both_its_hooks(tmp_path) -> None:
    """The synchronous signal hook and the parked waiter do different jobs and
    both belong on Stop."""
    hooks = _installed(tmp_path)
    commands = [h["command"] for entry in hooks["Stop"] for h in entry.get("hooks", [])]
    assert any("X-Agent-Team-Event: stop" in c for c in commands)
    assert any("X-Agent-Team-Event: rewake" in c for c in commands)


def test_the_waiter_declares_a_timeout_outside_the_backends_own(tmp_path) -> None:
    """The backend has to be the one that gives up first: a hook that timed out
    while the backend still believed in its waiter would take a message with
    it."""
    hook = _rewake_hooks(_installed(tmp_path), "Stop")[0]
    assert hook["timeout"] > claude_hooks._REWAKE_CURL_TIMEOUT_S
    assert claude_hooks._REWAKE_CURL_TIMEOUT_S > push_delivery.HOOK_WAIT_S


def test_the_waiter_names_the_secret_file_and_never_the_secret(tmp_path) -> None:
    """The command goes into a world-readable settings file; only the path of
    the 0600 header file may appear in it, and curl reads that when it fires."""
    hook = _rewake_hooks(_installed(tmp_path), "SessionStart")[0]
    # Which shell's quoting wraps that path (`-H @'/p'` under sh, `-H '@C:\p'`
    # under PowerShell) is the renderer's business, so the expected text comes
    # out of the renderer the installer used, not out of a literal here.
    reference = osplat.scripts.hook_rewake(
        port_file=str(tmp_path / "port"),
        header_file=str(hook_auth.header_file()),
        url_path="/hooks/claude/rewake",
        timeout_s=1,
    )
    named = re.search(
        r"""-H\s+['"]?@['"]?""" + re.escape(str(hook_auth.header_file())) + r"""['"]?""",
        reference,
    )
    assert named, f"the renderer stopped pointing curl at the header file: {reference!r}"
    assert named.group(0) in hook["command"]
    assert hook_auth.token() not in hook["command"]
    assert "?t=" not in hook["command"]


# A ceiling on a hung waiter, not an expected duration: once the shell is up
# the one-shot server answers in milliseconds. The shell is the whole cost —
# PowerShell 5.1 cold-starts in well under a second on x64 but takes tens of
# seconds on the emulated Windows arm64 runners, where the flat 20s cap this
# replaces timed out during the 0.2.7 release dry run with the waiter itself
# fine. Raising it only makes a genuine hang slower to report, never invisible:
# the assertions are on the exit code and the stderr, not on the elapsed time.
_WAITER_TIMEOUT_S = 120.0 if os.name == "nt" else 20.0
# The listener has to outlive that ceiling. With the shorter one it used to
# have, a slow shell reached a closed port, curl failed, and the waiter exited
# 0 with no body — which is exactly what the quiet half asserts, so the test
# would have passed for the wrong reason instead of reporting the slow start.
_WAITER_LISTEN_S = _WAITER_TIMEOUT_S + 10.0


def test_the_waiter_harness_outlives_its_client() -> None:
    """The ordering above is the whole reason the quiet half means anything."""
    assert _WAITER_LISTEN_S > _WAITER_TIMEOUT_S


def test_the_waiter_exits_zero_when_the_backend_has_nothing_to_say(tmp_path) -> None:
    """Exit 2 is the wake signal, so it must be reachable only with a body.

    Fired rather than read: the control flow that reaches exit 2 is written in
    whichever shell this box installed the hook for, and the guarantee is the
    exit code and the stderr the CLI turns into a system reminder — not the
    spelling either shell uses to get there.
    """
    quiet = _fire_waiter(tmp_path / "quiet", b"")
    assert quiet.returncode == 0, f"an empty answer woke the agent: {quiet.stderr!r}"
    assert quiet.stderr.strip() == ""

    envelope = b'{"kind":"msg","from":"builder"}'
    woken = _fire_waiter(tmp_path / "woken", envelope)
    assert woken.returncode == 2, f"a real answer did not wake the agent: {woken!r}"
    assert envelope.decode() in woken.stderr
    assert woken.stdout.strip() == ""


def _fire_waiter(home, body: bytes):
    """Install the hooks, then run the parked waiter against a one-shot server
    that answers `body`; returns the finished process."""
    home.mkdir(parents=True, exist_ok=True)
    port_file = home / "backend.port"
    settings = home / "settings.json"
    claude_hooks.install_hooks(str(port_file), settings_file=settings)
    hook = _rewake_hooks(json.loads(settings.read_text(encoding="utf-8"))["hooks"], "Stop")[0]
    # Resolved before the server thread starts, so a box with neither shell
    # skips instead of leaving one waiting out its timeout.
    argv = hook_shell.shell_argv(hook)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.timeout = _WAITER_LISTEN_S
    thread = threading.Thread(target=server.handle_request)
    thread.start()
    port_file.write_text(str(server.server_port), encoding="utf-8")
    try:
        return subprocess.run(
            argv,
            input='{"hook_event_name":"SessionStart","session_id":"session-1"}',
            text=True,
            capture_output=True,
            timeout=_WAITER_TIMEOUT_S,
            check=False,
        )
    finally:
        thread.join(timeout=_WAITER_LISTEN_S + 5)
        server.server_close()


def test_reinstalling_does_not_stack_waiters(tmp_path) -> None:
    settings = tmp_path / "settings.json"
    claude_hooks.install_hooks("/tmp/port", settings_file=settings)
    claude_hooks.install_hooks("/tmp/port", settings_file=settings)
    hooks = json.loads(settings.read_text(encoding="utf-8"))["hooks"]
    assert len(_rewake_hooks(hooks, "SessionStart")) == 1
    assert len(_rewake_hooks(hooks, "Stop")) == 1


def test_uninstall_removes_the_waiter_too(tmp_path) -> None:
    settings = tmp_path / "settings.json"
    claude_hooks.install_hooks("/tmp/port", settings_file=settings)
    claude_hooks.uninstall_hooks(settings_file=settings)
    hooks = json.loads(settings.read_text(encoding="utf-8")).get("hooks", {})
    assert _rewake_hooks(hooks, "SessionStart") == []
    assert _rewake_hooks(hooks, "Stop") == []


def _signal_hooks(hooks: dict, event: str) -> list[dict]:
    return [
        h
        for entry in hooks.get(event, [])
        for h in entry.get("hooks", [])
        if not h.get("asyncRewake")
    ]


def test_switching_the_channel_off_installs_no_waiter(tmp_path, monkeypatch) -> None:
    """The installer is the only thing that ever writes the entry, so it is
    also the only thing that can leave it out."""
    push_delivery.set_disabled_reader(lambda: {"claude"})
    try:
        hooks = _installed(tmp_path)
    finally:
        push_delivery.set_disabled_reader(None)

    assert _rewake_hooks(hooks, "Stop") == []
    # SessionStart keeps only its signal hook (a rotated session id is claimed there).
    assert _rewake_hooks(hooks, "SessionStart") == []
    assert _signal_hooks(hooks, "SessionStart")
    # The signal hooks are untouched: they feed activity detection, which has
    # nothing to do with push delivery.
    assert _signal_hooks(hooks, "Stop")
    assert _signal_hooks(hooks, "PreToolUse")
    assert _signal_hooks(hooks, "Notification")


def test_switching_the_channel_off_removes_a_waiter_already_installed(tmp_path) -> None:
    settings = tmp_path / "settings.json"
    claude_hooks.install_hooks("/tmp/port", settings_file=settings)
    push_delivery.set_disabled_reader(lambda: {"claude"})
    try:
        claude_hooks.install_hooks("/tmp/port", settings_file=settings)
    finally:
        push_delivery.set_disabled_reader(None)
    hooks = json.loads(settings.read_text(encoding="utf-8"))["hooks"]
    assert _rewake_hooks(hooks, "Stop") == []
    assert _rewake_hooks(hooks, "SessionStart") == []

    # ...and the next run puts it back, which is how switching the channel on
    # again restores it (see the ws-handler test that re-runs this installer).
    claude_hooks.install_hooks("/tmp/port", settings_file=settings)
    hooks = json.loads(settings.read_text(encoding="utf-8"))["hooks"]
    assert len(_rewake_hooks(hooks, "Stop")) == 1
    assert len(_rewake_hooks(hooks, "SessionStart")) == 1


def test_a_users_own_session_start_hook_survives_the_channel_being_off(
    tmp_path,
) -> None:
    """Dropping our own entry must not drop the event it shared."""
    settings = tmp_path / "settings.json"
    settings.write_text(
        json.dumps({"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "mine"}]}]}}),
        encoding="utf-8",
    )
    push_delivery.set_disabled_reader(lambda: {"claude"})
    try:
        claude_hooks.install_hooks("/tmp/port", settings_file=settings)
    finally:
        push_delivery.set_disabled_reader(None)
    hooks = json.loads(settings.read_text(encoding="utf-8"))["hooks"]
    commands = [h["command"] for entry in hooks["SessionStart"] for h in entry.get("hooks", [])]
    assert commands[0] == "mine"
    assert all("kind=session_start" in c for c in commands[1:])  # our signal hook only


def test_an_unreadable_switch_leaves_the_waiter_installed(tmp_path) -> None:
    """An installer must never be the thing that breaks over a setting it
    could not read; the channel is on by default."""
    def boom() -> set[str]:
        raise RuntimeError("store is down")

    push_delivery.set_disabled_reader(boom)
    try:
        hooks = _installed(tmp_path)
    finally:
        push_delivery.set_disabled_reader(None)
    assert len(_rewake_hooks(hooks, "Stop")) == 1


def test_a_users_own_session_start_hook_survives_installation(tmp_path) -> None:
    settings = tmp_path / "settings.json"
    settings.write_text(
        json.dumps({"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "mine"}]}]}}),
        encoding="utf-8",
    )
    claude_hooks.install_hooks("/tmp/port", settings_file=settings)
    hooks = json.loads(settings.read_text(encoding="utf-8"))["hooks"]
    commands = [h["command"] for entry in hooks["SessionStart"] for h in entry.get("hooks", [])]
    assert "mine" in commands




# ── a session id that changed under a live pane ─────────────────────────────


def test_the_waiter_claims_a_session_id_that_changed_under_its_pane(
    client: TestClient, events, monkeypatch, tmp_path
) -> None:
    """SessionStart fires with the new id after /clear, /login or a resume inside a
    pane: the spawn token the waiter sends names the pane, and the new id is claimed
    for it — the Stop hook, the log reader and the waiter all find it from then on."""
    from types import SimpleNamespace

    from agent_team_backend import guard_hooks
    from agent_team_backend.log_readers.attribution import Attribution

    fresh = Attribution(list(app_module.attribution._readers.values()),
                        workspaces_path=tmp_path / "workspace-associations.json")
    fresh.register_pane("pw", vendor="claude", cwd="/ws/alpha", workspace_path="/ws/alpha",
                        explicit_session_id="old-sid", defer_baseline=True)
    monkeypatch.setattr(app_module, "attribution", fresh)
    term = SimpleNamespace(pane_id="pw", closed=False, metadata={"guard_pane_token": "tok"})
    monkeypatch.setitem(app_module._PTY_OWNERS, "t-pw", SimpleNamespace(terminals={"t-pw": term}))
    monkeypatch.setattr(app_module.project_store, "record_detected_session",
                        lambda *a, **k: SimpleNamespace(ui_spawn_history=None))
    monkeypatch.setattr(app_module.spawn_history_store, "patch_entry", lambda *a, **k: None)
    monkeypatch.setattr(app_module, "track_live_session", lambda **_k: None)
    monkeypatch.setattr(app_module, "_REWAKE_ATTRIBUTION_WAIT_S", 0.0)
    monkeypatch.setattr(push_delivery, "HOOK_WAIT_S", 0.05)

    # A `claude -p` in the pane (fresh start) and a plain Stop claim nothing.
    for body in ({"hook_event_name": "SessionStart", "source": "startup"}, {"hook_event_name": "Stop"}):
        client.post(_url(), headers={**_auth(), guard_hooks.PANE_TOKEN_HEADER: "tok"},
                    json={"session_id": "new-sid", **body})
        assert fresh.pane_for_session("new-sid") == (None, None, None)

    resp = client.post(_url(), headers={**_auth(), guard_hooks.PANE_TOKEN_HEADER: "tok"},
                       json={"session_id": "new-sid", "hook_event_name": "SessionStart", "source": "clear"})

    assert resp.status_code == 200
    assert fresh.pane_for_session("new-sid")[0] == "pw"
    assert [e["payload"]["started_over"] for e in events if e["type"] == "session.detected"] == [True]
    states = [e["payload"] for e in events if e["type"] == "agent_msg.push_state"]
    assert states and states[0]["pane_id"] == "pw" and states[0]["ready"] is True


def test_the_waiter_sends_the_panes_spawn_token(tmp_path) -> None:
    from agent_team_backend import guard_hooks

    for event in ("SessionStart", "Stop"):
        hook = _rewake_hooks(_installed(tmp_path), event)[0]
        assert guard_hooks.PANE_TOKEN_HEADER in hook["command"]
        assert guard_hooks.PANE_TOKEN_ENV in hook["command"]
