"""How long the server link waits before it dials again, by how the last
connection ended.

Over a real socket: whether a connection ended normally is websockets' answer,
and the fake connection in test_server_link can only end normally.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging

import pytest
import websockets

from agent_team_backend import server_link
from agent_team_backend.server_link import ServerLink, ServerLinkConfig

from .test_server_link import (  # noqa: F401 - fixtures
    CONFIG,
    CONNECT_TIMEOUT_S,
    FakeConnection,
    FakeServer,
    _clean_registry,
    _fast_timers,
    _paired_peer,
    _until,
    default_responder,
)

#: ``_fast_timers`` makes the short delay this long.
BASE_S = 0.01


@pytest.fixture
def delays(monkeypatch, caplog):
    """The delays the link logged so far, with room to see them grow."""
    monkeypatch.setattr(server_link, "RECONNECT_MAX_S", 0.32)
    caplog.set_level(logging.INFO, logger="agent_team_backend.server_link")
    return lambda: [
        record.args[0]
        for record in caplog.records
        if record.msg == "navide-server link retrying in %.0fs"
    ]


@contextlib.asynccontextmanager
async def _link_whose_server_ends_it(end, *, dials_that_work: int | None = None):
    """A running link; the server calls *end* on each connection shortly after
    it published its roster. Past *dials_that_work* nothing answers."""
    server = FakeServer()

    async def handler(ws):
        conn = FakeConnection(default_responder, server)
        server.opened.append(conn)
        with contextlib.suppress(websockets.ConnectionClosed):
            async for raw in ws:
                message = json.loads(raw)
                await ws.send(json.dumps(default_responder(conn, message)))
                if message["type"] == "sessions.sync":
                    await asyncio.sleep(0.05)  # no request in flight when it ends
                    await end(ws)

    def connect(url: str):
        if dials_that_work is not None and len(server.opened) >= dials_that_work:
            raise OSError("connection refused")
        return websockets.connect(url)

    async with websockets.serve(handler, "127.0.0.1", 0) as srv:
        port = srv.sockets[0].getsockname()[1]
        config = ServerLinkConfig(url=f"ws://127.0.0.1:{port}/ws", token=CONFIG.token)
        link = ServerLink(
            connect=connect,
            config_loader=lambda: config,
            token_clearer=lambda: None,
            device_name="test-box",
        )
        await link.start()
        try:
            yield server
        finally:
            await link.stop()


async def _cut_off(ws) -> None:
    ws.transport.abort()


async def _close_normally(ws) -> None:
    await ws.close()


def _assert_short_and_spread(seen: list[float]) -> None:
    assert all(BASE_S <= delay <= 5 * BASE_S for delay in seen), seen
    assert len(set(seen)) > 1, seen


def _assert_growing_and_spread(seen: list[float], steps: list[float]) -> None:
    shares = [delay / step for delay, step in zip(seen, steps, strict=True)]
    assert all(0.5 <= share <= 1.0 for share in shares), seen
    assert len(set(shares)) > 1, seen


async def test_a_drop_after_a_working_connection_starts_the_delay_over(monkeypatch, delays):
    monkeypatch.setattr(server_link, "LINK_STABLE_S", 0.0, raising=False)
    async with _link_whose_server_ends_it(_cut_off):
        await _until(lambda: len(delays()) >= 6, timeout=CONNECT_TIMEOUT_S)
    _assert_short_and_spread(delays()[:6])


async def test_a_normal_close_is_retried_on_a_short_spread_delay(delays):
    async with _link_whose_server_ends_it(_close_normally):
        await _until(lambda: len(delays()) >= 6, timeout=CONNECT_TIMEOUT_S)
    _assert_short_and_spread(delays()[:6])


async def test_a_drop_soon_after_connecting_keeps_the_growing_delay(delays):
    async with _link_whose_server_ends_it(_cut_off) as server:
        await _until(lambda: len(delays()) >= 5, timeout=CONNECT_TIMEOUT_S)
        assert all(conn.hellos for conn in server.opened[:5])
    _assert_growing_and_spread(delays()[:5], [0.01, 0.02, 0.04, 0.08, 0.16])


async def test_the_delay_grows_again_while_the_server_stays_away(delays):
    async with _link_whose_server_ends_it(_close_normally, dials_that_work=1):
        await _until(lambda: len(delays()) >= 5, timeout=CONNECT_TIMEOUT_S)
    assert BASE_S <= delays()[0] <= 5 * BASE_S
    _assert_growing_and_spread(delays()[1:5], [0.02, 0.04, 0.08, 0.16])
