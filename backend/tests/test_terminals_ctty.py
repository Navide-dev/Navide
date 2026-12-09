"""Regression: a pane's PTY child must own a controlling terminal.

`start_new_session=True` only calls setsid(), which leaves the child leading a
new session with NO controlling terminal. dup2'ing the pty slave onto fd 0/1/2
does not claim one — that takes an explicit TIOCSCTTY. Without it the kernel
never gives the tty a foreground process group, so it delivers neither SIGINT
(^C) nor SIGWINCH (resize), job control stays disabled, and /dev/tty is ENXIO.

That last one is what a user actually trips over: `sudo` insists on reading the
password from /dev/tty and refuses with "a terminal is required to read the
password", even though `tty` and `[ -t 0 ]` both report a healthy tty (they only
check isatty() on the fd, which was never the broken half).

Note the probes below exec a fresh interpreter. A shell would muddy the result:
on BSD/macOS a session leader acquires a ctty by merely open()ing a tty, and
bash re-opens its tty at startup (zsh does not), so a bash-hosted probe would
report a ctty that production never had.
"""

import asyncio
import os
import signal
import sys

import pytest

from agent_team_backend import terminals
from agent_team_backend.terminals import TerminalService

# Controlling tty, setsid, tcsetpgrp and fork: Windows/ConPTY has none of them.
pytestmark = pytest.mark.skipif(not hasattr(os, "setsid"), reason="POSIX controlling-terminal semantics")


def _frame_data(frame: bytes) -> bytes:
    """Raw PTY bytes of a binary terminal-output frame (skip the header)."""
    assert frame[0] == 0x01
    off = 6 + frame[5]          # past sessionId
    off += 1 + frame[off]       # past paneId
    return frame[off:]


def _collect(received: list[str]):
    async def emit(event):
        if isinstance(event, (bytes, bytearray)):
            received.append(_frame_data(bytes(event)).decode("utf-8", "replace"))
    return emit


async def _run_probe(
    svc: TerminalService, received: list[str], child: str, root: list[int] | None = None
) -> str:
    session = svc.create(
        pane_id="p1",
        agent_key=None,
        command=[sys.executable, "-u", "-c", child],
        cwd=".",
    )
    if root is not None:
        root.append(session.proc.pid)
    try:
        for _ in range(500):
            await asyncio.sleep(0.01)
            if any("PROBE:" in chunk for chunk in received):
                break
        return "".join(received)
    finally:
        await svc.kill(session.id)


async def test_child_owns_a_controlling_terminal():
    """/dev/tty must be openable in the child — the exact check sudo makes."""
    received: list[str] = []
    svc = TerminalService(_collect(received))
    child = (
        "import os, sys\n"
        "try:\n"
        "    fd = os.open('/dev/tty', os.O_RDWR)\n"
        "    os.close(fd)\n"
        "    out = 'PROBE:CTTY:OK'\n"
        "except OSError as err:\n"
        "    out = 'PROBE:CTTY:FAIL:%d' % err.errno\n"
        "sys.stdout.write(out + '\\n')\n"
        "sys.stdout.flush()\n"
    )
    combined = await _run_probe(svc, received, child)
    assert "PROBE:CTTY:OK" in combined, (
        "child has no controlling terminal — sudo/ssh password prompts and "
        f"kernel-delivered signals will not work; saw: {combined!r}"
    )


async def test_child_stays_its_own_session_and_group_leader():
    """pty_registry._classify_root treats `pgid != pid` as a dead root, so
    claiming the ctty must not disturb sid/pgid/pid all being the root's pid.

    The root is the pane's PTY child — the command itself, or on macOS the
    pane helper the command runs under (osplat._darwin); either way the probe
    must find itself in the root's session and group."""
    received: list[str] = []
    svc = TerminalService(_collect(received))
    child = (
        "import os, sys\n"
        "sys.stdout.write('PROBE:IDS:%d:%d:%d\\n' % ("
        "os.getpid(), os.getpgid(0), os.getsid(0)))\n"
        "sys.stdout.flush()\n"
    )
    root: list[int] = []
    combined = await _run_probe(svc, received, child, root)
    marker = [ln for ln in combined.splitlines() if ln.startswith("PROBE:IDS:")]
    assert marker, f"probe never reported its ids; saw: {combined!r}"
    _, _, pid, pgid, sid = marker[0].split(":")
    assert pgid == sid == str(root[0]), (
        f"the PTY child must lead its own session and group; got "
        f"root={root[0]} pid={pid} pgid={pgid} sid={sid}"
    )
    if getattr(terminals.osplat.terminal_backend, "helper", None) is None:
        assert pid == sid, (
            f"without a pane helper the command is the root; got pid={pid} sid={sid}"
        )


@pytest.mark.parametrize("parent_sigint", ["default", "ignored"])
async def test_ctrl_c_raises_sigint_in_a_line_mode_child(parent_sigint):
    """^C must reach a child that leaves ISIG on (a plain shell, `cat`, `sleep`).

    The "ignored" case is a backend started as a background job or under nohup:
    SIGINT stays SIG_IGN across exec, and a child that inherits it never sees
    ^C (Python does not even install its KeyboardInterrupt handler). It is what
    made this test fail whenever pytest itself was launched in the background.

    Raw-mode TUIs read the 0x03 byte themselves and are unaffected either way,
    which is precisely why the missing ctty went unnoticed for so long: every
    CLI Navide ships masks it.
    """
    previous = signal.getsignal(signal.SIGINT)
    if parent_sigint == "ignored":
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    received: list[str] = []
    svc = TerminalService(_collect(received))
    session = svc.create(
        pane_id="p1",
        agent_key=None,
        # Announce readiness only after the tty is in its default line mode.
        command=[
            sys.executable, "-u", "-c",
            "import sys, time; sys.stdout.write('PROBE:READY\\n');"
            " sys.stdout.flush(); time.sleep(30)",
        ],
        cwd=".",
    )
    try:
        for _ in range(500):
            await asyncio.sleep(0.01)
            if any("PROBE:READY" in chunk for chunk in received):
                break
        assert any("PROBE:READY" in c for c in received), "child never started"

        svc.interrupt(session.id)

        for _ in range(300):
            await asyncio.sleep(0.01)
            if session.proc.poll() is not None:
                break
        assert session.proc.poll() is not None, (
            "child survived ^C — the kernel had no foreground process group "
            "to deliver SIGINT to"
        )
        assert session.proc.returncode == -signal.SIGINT, (
            f"expected death by SIGINT, got returncode={session.proc.returncode}"
        )
    finally:
        signal.signal(signal.SIGINT, previous)
        await svc.kill(session.id)


# A stand-in for the real pane shape: the PTY child is a login shell, and once
# it has a ctty its job control goes live and it runs the CLI in a process
# group of its own, made foreground. Signalling only the shell's group then
# misses the CLI entirely.
_SHELL_WITH_JOB_CONTROL = """
import os, signal, sys, time
marker = sys.argv[1]
handler_delay = float(sys.argv[2]) if len(sys.argv) > 2 else 0.0
pid = os.fork()
if pid == 0:
    # tcsetpgrp from a background group would stop us with SIGTTOU; ignoring it
    # is what a real shell does here too.
    signal.signal(signal.SIGTTOU, signal.SIG_IGN)
    # Ignore the hangup so ONLY a delivered SIGTERM can produce the marker --
    # otherwise closing the master would write it either way and the test
    # could not tell the two apart.
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    os.setpgid(0, 0)
    fd = os.open('/dev/tty', os.O_RDWR)
    os.tcsetpgrp(fd, os.getpgid(0))
    def _bye(*_a):
        # A real CLI's SIGTERM handler takes time to flush its transcript.
        time.sleep(handler_delay)
        with open(marker, 'w') as fh:
            fh.write('term')
        os._exit(0)
    signal.signal(signal.SIGTERM, _bye)
    os.write(1, b'PROBE:FG\\n')
    time.sleep(30)
    os._exit(0)
else:
    time.sleep(30)
"""


async def test_kill_reaches_the_cli_in_its_own_foreground_group(tmp_path, monkeypatch):
    """A graceful kill must signal the tty's foreground group, not just the
    shell's.

    reclaimIdlePane and workspace switching send a graceful signal precisely so
    the CLI can finish writing its transcript -- the thing `--resume` reads. If
    only the shell's group is signalled, the CLI learns of the shutdown as the
    SIGHUP from the closing master and gets no such chance.
    """
    # The window below is bounded by the SIGKILL escalation, and a loaded CI
    # runner can take longer than the production 1s to run the handler. Widen
    # the grace so the assertion is about "did SIGTERM arrive", not "did it
    # arrive within a hard-coded race against SIGKILL". Only SIGTERM can write
    # the marker (the probe ignores SIGHUP and SIGKILL is untrappable), so a
    # wider window cannot weaken the check.
    monkeypatch.setattr(terminals, "_KILL_ESCALATION_GRACE_S", 10.0)
    marker = tmp_path / "sigterm-landed"
    received: list[str] = []
    svc = TerminalService(_collect(received))
    session = svc.create(
        pane_id="p1",
        agent_key=None,
        command=[sys.executable, "-u", "-c", _SHELL_WITH_JOB_CONTROL, str(marker)],
        cwd=".",
    )
    for _ in range(500):
        await asyncio.sleep(0.01)
        if any("PROBE:FG" in chunk for chunk in received):
            break
    assert any("PROBE:FG" in c for c in received), (
        f"inner process never took the foreground; saw: {''.join(received)!r}"
    )

    await svc.kill(session.id)

    # Still bounded by the (widened) escalation grace, so this stays a check
    # that SIGTERM landed before the SIGKILL that would have hidden its absence.
    # Wait the whole grace, not half of it: a loaded runner (0.2.51 CI, Linux,
    # 4 workers) took longer than 5s to run the probe's handler, and the
    # marker can only come from SIGTERM however long the wait.
    for _ in range(int(terminals._KILL_ESCALATION_GRACE_S * 100)):
        await asyncio.sleep(0.01)
        if marker.exists():
            break
    assert marker.exists(), (
        "the CLI never received SIGTERM — killpg only covered the shell's "
        "process group, so the CLI would be killed by SIGHUP/SIGKILL with no "
        "chance to flush its transcript"
    )


async def test_a_forced_kill_still_lets_the_cli_finish_its_turn(tmp_path, monkeypatch):
    """kill(force=True) — a rebuild, an in-place CLI switch — used to SIGKILL
    the CLI outright, so a pane resumed right after lost the turn the CLI was
    still writing. The first signal is SIGTERM; SIGKILL comes after the grace."""
    monkeypatch.setattr(terminals, "_KILL_ESCALATION_GRACE_S", 10.0)
    marker = tmp_path / "sigterm-landed"
    received: list[str] = []
    svc = TerminalService(_collect(received))
    session = svc.create(
        pane_id="p1",
        agent_key=None,
        command=[sys.executable, "-u", "-c", _SHELL_WITH_JOB_CONTROL, str(marker), "0.2"],
        cwd=".",
    )
    for _ in range(500):
        await asyncio.sleep(0.01)
        if any("PROBE:FG" in chunk for chunk in received):
            break
    assert any("PROBE:FG" in c for c in received), (
        f"inner process never took the foreground; saw: {''.join(received)!r}"
    )

    await svc.kill(session.id, force=True)

    for _ in range(500):
        await asyncio.sleep(0.01)
        if marker.exists():
            break
    assert marker.exists(), "a forced kill SIGKILLed the CLI before its SIGTERM handler finished"


async def test_kill_gives_the_cli_the_grace_after_its_shell_is_gone(tmp_path, monkeypatch, caplog):
    """The SIGKILL escalation must wait for the CLI's foreground group, not
    only for the shell.

    The shell dies at once (here on SIGTERM; in production on the SIGHUP from
    the closing master), and the grace used to end with it: the CLI's group
    and its breakaway snapshot were SIGKILLed about 50ms after the SIGTERM,
    however long the grace. A handler that needs 0.2s to flush its transcript
    never finished. Once the CLI exits, the escalation must also stop waiting
    rather than sit out the rest of the grace.
    """
    monkeypatch.setattr(terminals, "_KILL_ESCALATION_GRACE_S", 10.0)
    caplog.set_level("INFO", logger=terminals.log.name)
    marker = tmp_path / "sigterm-landed"
    received: list[str] = []
    svc = TerminalService(_collect(received))
    session = svc.create(
        pane_id="p1",
        agent_key=None,
        command=[sys.executable, "-u", "-c", _SHELL_WITH_JOB_CONTROL, str(marker), "0.2"],
        cwd=".",
    )
    for _ in range(500):
        await asyncio.sleep(0.01)
        if any("PROBE:FG" in chunk for chunk in received):
            break
    assert any("PROBE:FG" in c for c in received), (
        f"inner process never took the foreground; saw: {''.join(received)!r}"
    )

    await svc.kill(session.id)

    escalation = ""
    for _ in range(int(terminals._KILL_ESCALATION_GRACE_S * 100) + 500):
        await asyncio.sleep(0.01)
        escalation = next(
            (r.getMessage() for r in caplog.records if "terminal kill: escalation" in r.getMessage()),
            "",
        )
        if escalation:
            break
    assert marker.exists(), (
        "the CLI was SIGKILLed before its SIGTERM handler finished — the "
        "escalation grace ended with the shell instead of the CLI"
    )
    assert escalation, "the escalation never ran"
    waited_ms = int(escalation.split("waited=")[1].split("ms")[0])
    assert waited_ms < 5000, (
        f"the escalation sat out the grace after the CLI had exited: {escalation}"
    )


async def test_kill_all_gives_the_cli_the_grace_after_its_shell_is_gone(tmp_path):
    """The app-quit sweep must wait for the CLI's foreground group too, and
    still finish early once that CLI is done.

    Same race as the single-pane kill: the shell exits on SIGTERM, the shared
    wait used to end with it, and the CLI's group was SIGKILLed while its
    handler was still flushing.
    """
    marker = tmp_path / "sigterm-landed"
    received: list[str] = []
    svc = TerminalService(_collect(received))
    svc.create(
        pane_id="p1",
        agent_key=None,
        command=[sys.executable, "-u", "-c", _SHELL_WITH_JOB_CONTROL, str(marker), "0.2"],
        cwd=".",
    )
    for _ in range(500):
        await asyncio.sleep(0.01)
        if any("PROBE:FG" in chunk for chunk in received):
            break
    assert any("PROBE:FG" in c for c in received), (
        f"inner process never took the foreground; saw: {''.join(received)!r}"
    )

    grace = 5.0
    loop = asyncio.get_running_loop()
    started = loop.time()
    await svc.kill_all(grace=grace)
    elapsed = loop.time() - started

    assert marker.exists(), (
        "kill_all SIGKILLed the CLI before its SIGTERM handler finished — the "
        "shutdown grace ended with the shell instead of the CLI"
    )
    assert elapsed < grace / 2, (
        f"kill_all sat out the grace after the CLI had exited: {elapsed:.2f}s"
    )
