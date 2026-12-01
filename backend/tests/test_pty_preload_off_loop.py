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


# ── Pool threads are started before the preload ─────────────────────────────
# On Windows the preload's first DLL load holds the loader lock, and a new
# thread cannot start until it is released; a pool starting a thread inside
# submit then holds the loop (onboarding.status stalled it 5.3s on a VM). The
# lock is simulated: while the fake preload "loads", a starting thread waits
# for it before it counts as started, as Windows makes it wait.

import asyncio  # noqa: E402
import time  # noqa: E402
from concurrent.futures import ThreadPoolExecutor  # noqa: E402

import pytest  # noqa: E402

from agent_team_backend import ws_handlers  # noqa: E402

_LOAD_S = 1.0
_STALL_S = 0.5


@pytest.fixture
def fake_loader_lock(monkeypatch):
    loader_lock = threading.Lock()
    original = threading.Thread._bootstrap_inner

    def bootstrap_inner(self):
        with loader_lock:  # DLL_THREAD_ATTACH, before the thread runs at all
            pass
        original(self)

    monkeypatch.setattr(threading.Thread, "_bootstrap_inner", bootstrap_inner)

    def slow_preload():
        with loader_lock:
            time.sleep(_LOAD_S)

    monkeypatch.setattr(osplat.terminal_backend, "preload", slow_preload)
    monkeypatch.setattr(
        ws_handlers, "_ONBOARDING_EXECUTOR", ThreadPoolExecutor(max_workers=1, thread_name_prefix="onboarding")
    )
    yield
    ws_handlers._ONBOARDING_EXECUTOR.shutdown(wait=True)


def _longest_submit_during_preload(warm: bool) -> float:
    """The longest the loop thread spent handing work to a pool while the
    preload held the loader lock — the stretch the loop is stalled."""

    async def run() -> float:
        loop = asyncio.get_running_loop()
        if warm:
            app_module._warm_threads_for_preload(loop)
        preload = app_module._start_pty_preload()
        await asyncio.sleep(0.05)  # the preload now holds the lock
        longest = 0.0
        futures = []
        # onboarding.status, then the to_thread burst that follows a connect.
        submits = [lambda: loop.run_in_executor(ws_handlers._ONBOARDING_EXECUTOR, lambda: None)]
        submits += [
            lambda: loop.run_in_executor(None, time.sleep, 0.2)
            for _ in range(app_module._PRELOAD_WARM_DEFAULT_THREADS)
        ]
        for submit in submits:
            started = time.perf_counter()
            futures.append(submit())
            longest = max(longest, time.perf_counter() - started)
        await asyncio.gather(*futures)
        await asyncio.to_thread(preload.join, 5)
        return longest

    return asyncio.run(run())


def test_cold_pool_stalls_the_loop_while_the_preload_holds_the_loader_lock(fake_loader_lock):
    # The failure this guards against, reproduced by the simulation.
    assert _longest_submit_during_preload(warm=False) >= _STALL_S


def test_warmed_pools_keep_the_loop_free_while_the_preload_holds_the_loader_lock(fake_loader_lock):
    assert _longest_submit_during_preload(warm=True) < _STALL_S


def test_warming_runs_no_work_of_its_own_and_leaves_the_pools_usable():
    async def run() -> object:
        loop = asyncio.get_running_loop()
        app_module._warm_threads_for_preload(loop)
        return await loop.run_in_executor(ws_handlers._ONBOARDING_EXECUTOR, lambda: "ok"), await asyncio.to_thread(
            lambda: "ok"
        )

    assert asyncio.run(run()) == ("ok", "ok")
