"""Backend startup loads the PTY library on its own thread, not the loop.

On Windows the first `import winpty` loads native DLLs; done inside `spawn`
it ran on the event loop and stalled it 2-4s when the first pane opened.
"""

from __future__ import annotations

import threading

from agent_team_backend import app as app_module
from agent_team_backend import osplat


def test_startup_preload_runs_off_the_calling_thread(monkeypatch):
    ran_on: list[threading.Thread] = []
    monkeypatch.setattr(
        osplat.terminal_backend, "preload", lambda: ran_on.append(threading.current_thread())
    )
    thread = app_module._start_pty_preload()
    thread.join(timeout=5)
    assert len(ran_on) == 1
    assert ran_on[0] is thread
    assert ran_on[0] is not threading.current_thread()
    assert thread.daemon


def test_every_platform_backend_has_a_preload_that_does_not_raise():
    osplat.terminal_backend.preload()
