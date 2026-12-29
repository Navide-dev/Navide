"""Shared plumbing for the Discord / Slack / Mattermost / Matrix adapters.

``ReceiveLoop`` owns an adapter's receive task: lifecycle transitions, the
reconnect backoff (``base.backoff_delay``), the stall watchdog and the
"blocked" terminal state on credential rejection. ``send_request`` is the
non-idempotent send policy: retry only when the request provably did not go
out (connect failure) or on 429 (honouring the server's retry-after, capped).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import random
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Protocol

import httpx

from . import proxy
from .base import (
    RETRY_AFTER_CAP_S,
    STALL_WATCHDOG_S,
    AdapterStatus,
    ChannelAuthError,
    ChannelSendError,
    InboundMessage,
    MediaTooLarge,
    backoff_delay,
)

log = logging.getLogger(__name__)

# Seconds between keepalive pings on websocket transports that have no
# application-level heartbeat, and how long a pong may take.
WS_PING_INTERVAL_S = 30.0
WS_PING_TIMEOUT_S = 20.0

# Max number of 429 / connect-failure retries for one request.
SEND_MAX_RETRIES = 3

# How long a connection must stay ready before its drop restarts the backoff
# series. Shorter-lived sessions (connect, then dropped at once) keep backing
# off, or a server that accepts and closes would be retried at the first step
# forever.
READY_STABLE_S = 60.0

# How long a reconnect the server asked for waits when the previous one also
# ended in such a request without a stable session in between.
RECONNECT_NOW_MIN_S = 1.0

# How long a stop waits for a cancelled receive task before cancelling it again.
CANCEL_RETRY_S = 0.5


def epoch(value: Any, per_second: int = 1) -> float:
    """A message's own time as the platform gives it, in epoch seconds. 0.0 when it is missing
    or unreadable."""
    try:
        seconds = float(value) / per_second
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return seconds if math.isfinite(seconds) and seconds > 0 else 0.0


class OrderedAdapter(Protocol):
    """Optional: an adapter whose platform itself says which of two messages of a chat came
    first, so neither this machine's clock nor a late delivery matters."""

    def written_after(self, message_id: str, msg: InboundMessage) -> bool | None:
        """Whether the user's ``msg`` came after ``message_id``, which this bot sent to the
        same chat; None when the platform's data does not say."""
        ...


def number_after(message_id: str, other: str, number: Callable[[str], Any] = int) -> bool | None:
    """``OrderedAdapter`` for a platform whose message ids grow: ``other`` after ``message_id``."""
    try:
        return bool(number(other) > number(message_id))
    except (ValueError, ArithmeticError):
        return None


class SentTimes:
    """``OrderedAdapter`` for a platform whose ids do not grow: when it says it took the
    messages this bot sent, to compare with the time it gives the user's."""

    def __init__(self) -> None:
        self._at: dict[str, float] = {}

    def remember(self, message_id: str, at: float) -> None:
        if message_id and at:
            self._at[message_id] = at
            if len(self._at) > 500:
                del self._at[next(iter(self._at))]

    def after(self, message_id: str, at: float) -> bool | None:
        sent = self._at.get(message_id)
        return at > sent if sent and at else None


async def cancel_and_wait(task: asyncio.Task[Any]) -> None:
    """Cancel ``task`` and wait until it has ended, cancelling again while it runs on.

    A single cancel can be lost: anyio's connect_tcp (under httpx) uncancels its
    host task when the cancel lands while its own happy-eyeballs task group is
    winding down, and a poll loop then carries on as if never asked to stop.
    """
    while not task.done():
        task.cancel()
        await asyncio.wait({task}, timeout=CANCEL_RETRY_S)
    if not task.cancelled():
        task.exception()  # retrieved: an error on the way out is not worth a warning


class StallError(Exception):
    """No activity for longer than the stall watchdog allows."""


class ReconnectNow(Exception):
    """The server asked for a fresh connection; reconnect without backoff."""


class ReceiveLoop:
    """Run ``connect_once`` forever with backoff until stopped or blocked.

    ``connect_once`` connects, calls ``mark_ready()`` once the platform
    confirmed the session, calls ``touch()`` on every sign of life, and
    returns or raises when the connection ends. ``ChannelAuthError`` ends the
    loop in the ``blocked`` state; ``ReconnectNow`` reconnects immediately;
    anything else reconnects after ``backoff_delay``.
    """

    def __init__(
        self,
        name: str,
        status: AdapterStatus,
        connect_once: Callable[[], Awaitable[None]],
        *,
        stall_s: float = STALL_WATCHDOG_S,
        delay: Callable[[int], float] | None = None,
        stable_s: float = READY_STABLE_S,
    ) -> None:
        self.name = name
        self.status = status
        self._connect_once = connect_once
        self.stall_s = stall_s
        self._delay = delay or (lambda attempt: backoff_delay(attempt, random.random()))
        self._task: asyncio.Task[None] | None = None
        self._stopping = False
        self.stable_s = stable_s
        self._ready_at: float | None = None
        self._last_activity = time.monotonic()

    def touch(self) -> None:
        self._last_activity = time.monotonic()

    def mark_ready(self, identity: str = "") -> None:
        if self._ready_at is None:
            self._ready_at = time.monotonic()
        self.status.lifecycle = "ready"
        self.status.connected = True
        self.status.reconnect_attempts = 0
        self.status.last_error = ""
        self.status.last_connected_at = time.time()
        if identity:
            self.status.identity = identity
        self.touch()

    def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._stopping = False
        self.status.lifecycle = "starting"
        self.status.connected = False
        self._task = asyncio.get_running_loop().create_task(self._run(), name=f"channel-{self.name}")

    async def stop(self) -> None:
        self._stopping = True
        task, self._task = self._task, None
        if task and not task.done():
            await cancel_and_wait(task)
        self.status.lifecycle = "stopped"
        self.status.connected = False

    async def _run_watched(self) -> None:
        self.touch()
        inner = asyncio.ensure_future(self._connect_once())
        try:
            while True:
                idle = time.monotonic() - self._last_activity
                remaining = self.stall_s - idle
                if remaining <= 0:
                    raise StallError(f"no activity for {int(self.stall_s)}s")
                done, _ = await asyncio.wait({inner}, timeout=remaining)
                if done:
                    inner.result()
                    return
        finally:
            if not inner.done():
                inner.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await inner

    def _was_stable(self) -> bool:
        return self._ready_at is not None and time.monotonic() - self._ready_at >= self.stable_s

    async def _run(self) -> None:
        attempt = 0
        reconnects_in_row = 0
        while not self._stopping:
            self._ready_at = None
            try:
                await self._run_watched()
                if self._stopping:
                    break
                raise ConnectionError("connection closed")
            except asyncio.CancelledError:
                raise
            except ChannelAuthError as exc:
                self.status.lifecycle = "blocked"
                self.status.connected = False
                self.status.last_error = str(exc) or "credential rejected"
                log.warning("channel %s blocked: %s", self.name, self.status.last_error)
                return
            except ReconnectNow as exc:
                # A stable session ends any backoff series, as a drop after one would.
                if self._was_stable():
                    attempt = 0
                    reconnects_in_row = 0
                reconnects_in_row += 1
                self.status.connected = False
                self.status.lifecycle = "recovering"
                log.info("channel %s reconnecting: %s", self.name, exc)
                if reconnects_in_row > 1:
                    await asyncio.sleep(RECONNECT_NOW_MIN_S)
                continue
            except Exception as exc:  # noqa: BLE001 - every drop reconnects
                if self._stopping:
                    break
                reconnects_in_row = 0
                # Only a connection that stayed ready starts a fresh backoff series.
                attempt = 1 if self._was_stable() else attempt + 1
                self.status.connected = False
                self.status.lifecycle = "recovering"
                self.status.reconnect_attempts = attempt
                self.status.last_error = f"{type(exc).__name__}: {exc}"[:500]
                wait = self._delay(attempt)
                log.info("channel %s dropped (%s); retry in %.1fs", self.name, self.status.last_error, wait)
                await asyncio.sleep(wait)


async def ws_keepalive(ws: Any, touch: Callable[[], None], interval: float = WS_PING_INTERVAL_S) -> None:
    """Ping ``ws`` every ``interval`` seconds; every pong counts as activity.

    A missing pong raises, which ends the connection and lets the receive
    loop reconnect (the stall watchdog is the backstop).
    """
    while True:
        await asyncio.sleep(interval)
        pong = await ws.ping()
        await asyncio.wait_for(pong, WS_PING_TIMEOUT_S)
        touch()


def parse_retry_after(resp: httpx.Response, body: Any = None) -> float:
    """Seconds to wait from a 429 response (body fields first, then headers)."""
    candidates: list[Any] = []
    if isinstance(body, dict):
        candidates.append(body.get("retry_after"))  # Discord (seconds, float)
        if body.get("retry_after_ms") is not None:  # Matrix (ms, deprecated)
            with contextlib.suppress(TypeError, ValueError):
                candidates.append(float(body["retry_after_ms"]) / 1000.0)
    candidates.append(resp.headers.get("retry-after"))
    candidates.append(resp.headers.get("x-ratelimit-reset-after"))
    # Mattermost: seconds until the window resets (Discord's same-named header is an
    # epoch timestamp, but Discord always sends retry_after in the body first).
    candidates.append(resp.headers.get("x-ratelimit-reset"))
    for value in candidates:
        if value is None:
            continue
        with contextlib.suppress(TypeError, ValueError):
            return max(0.0, min(float(value), RETRY_AFTER_CAP_S))
    return 1.0


def _json_or_none(resp: httpx.Response) -> Any:
    try:
        return resp.json()
    except ValueError:
        return None


async def send_request(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    idempotent: bool = False,
    auth_statuses: tuple[int, ...] = (401,),
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    **kwargs: Any,
) -> httpx.Response:
    """Perform one platform write with the shared retry policy.

    Retries on 429 (retry-after capped at ``RETRY_AFTER_CAP_S``) and on
    connect failures (the request never left). Any other transport error is
    ambiguous and raises ``ChannelSendError(retryable=False)`` unless the
    call is ``idempotent`` (e.g. Matrix txnId), which may retry it too.
    Statuses in ``auth_statuses`` raise ``ChannelAuthError``. Other non-2xx
    responses are returned for the caller to interpret. Once a try was ambiguous, no
    later one makes the call ``retryable``: the message may have gone out already. What
    that later one answered says so too: ``may_have_gone(resp)``, or the auth error's ``unsure``.
    """
    attempt = 0
    unsure = False
    while True:
        try:
            resp = await client.request(method, url, **kwargs)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            if attempt >= SEND_MAX_RETRIES:
                raise ChannelSendError(f"connect failed: {exc}", retryable=not unsure) from exc
            attempt += 1
            await sleep(min(2.0 * attempt, RETRY_AFTER_CAP_S))
            continue
        except httpx.TransportError as exc:
            unsure = True
            if idempotent and attempt < SEND_MAX_RETRIES:
                attempt += 1
                await sleep(min(2.0 * attempt, RETRY_AFTER_CAP_S))
                continue
            raise ChannelSendError(f"request may have gone out: {exc}", retryable=False) from exc
        if resp.status_code == 429:
            if attempt >= SEND_MAX_RETRIES:
                raise ChannelSendError("rate limited", retryable=not unsure,
                                       retry_after=parse_retry_after(resp, _json_or_none(resp)))
            attempt += 1
            await sleep(parse_retry_after(resp, _json_or_none(resp)))
            continue
        if resp.status_code in auth_statuses:
            body = _json_or_none(resp)
            detail = ""
            if isinstance(body, dict):
                detail = str(body.get("message") or body.get("error") or body.get("errcode") or "")
            rejected = ChannelAuthError(f"HTTP {resp.status_code} {detail}".strip())
            rejected.unsure = unsure
            raise rejected
        if unsure:
            resp.extensions["may_have_gone"] = True
        return resp


def may_have_gone(resp: httpx.Response) -> bool:
    """Whether a try before the one that ``resp`` answers may have gone out."""
    return bool(resp.extensions.get("may_have_gone"))


def refused(status: int) -> bool:
    """Whether an HTTP error says that the message was not taken. A server's own failure
    (5xx) or a timeout may come after it was."""
    return 400 <= status < 500 and status != 408


def error_text(resp: httpx.Response) -> str:
    body = _json_or_none(resp)
    if isinstance(body, dict):
        for key in ("message", "error", "errcode"):
            if body.get(key):
                return f"HTTP {resp.status_code}: {body[key]}"
    return f"HTTP {resp.status_code}: {resp.text[:200]}"


# A whole download, not one read: a server dripping bytes under the read timeout would
# otherwise hold the chat's worker for as long as it likes.
DOWNLOAD_TOTAL_S = 300.0
# A download that broke off is started over, this many times in all. A server that does not
# begin its answer in time counts as broken off; the last try waits as long as media_client
# does, for a slow network. One that is gone is given up on after about 143 s; a large file that
# keeps coming may take its time.
DOWNLOAD_RETRY_WAITS_S = (2.0, 5.0)  # between the tries
DOWNLOAD_TRIES = len(DOWNLOAD_RETRY_WAITS_S) + 1
DOWNLOAD_ANSWERS_S = (8.0, 8.0, 120.0)  # for each try
_BROKEN_OFF = (httpx.NetworkError, httpx.TimeoutException, httpx.RemoteProtocolError, httpx.ProxyError,
               TimeoutError)
_BROKEN_OFF_STATUSES = (502, 503, 504)


class DownloadError(ChannelSendError):
    """A download failed. ``kind`` names the error for the log, ``again`` says whether another
    try may mend it. Neither it nor the message holds the URL, which can carry a bot's token."""

    def __init__(self, message: str, kind: str, *, again: bool) -> None:
        super().__init__(message)
        self.kind = kind
        self.again = again


def download_error(exc: Exception) -> DownloadError:
    """``exc``, raised by httpx, as a DownloadError."""
    kind = type(exc).__name__
    if not isinstance(exc, _BROKEN_OFF):
        return DownloadError(f"download failed: {kind}", kind, again=False)
    timed_out = isinstance(exc, (httpx.TimeoutException, TimeoutError))
    return DownloadError(f"download failed: {'timed out' if timed_out else 'connection lost'}", kind, again=True)


def download_refused(status: int, message: str = "") -> DownloadError:
    """An HTTP error status, with what the platform said of it, as a DownloadError."""
    again = status in _BROKEN_OFF_STATUSES  # then it is a gateway's page, not the platform's words
    return DownloadError(message if message and not again else f"HTTP {status}", f"HTTP {status}", again=again)


async def download_to(
    client: httpx.AsyncClient, url: str, dest: Path, max_bytes: int, *,
    headers: dict[str, str] | None = None, bot: str = "",
) -> int:
    """``download_once``, in up to ``DOWNLOAD_TRIES`` tries (see ``download_in_tries``)."""
    return await download_in_tries(
        lambda answer_s: download_once(client, url, dest, max_bytes, answer_s, headers), dest, bot)


async def download_in_tries(once: Callable[[float], Awaitable[int]], dest: Path, bot: str) -> int:
    """Run ``once``, which writes the whole of ``dest`` and is given how long to wait for the
    server to begin its answer, until it returns the size: again only after a DownloadError
    another try may mend. The tries together taking past ``DOWNLOAD_TOTAL_S`` raises
    ``DownloadError``. Each failed try is logged for ``bot``."""
    try:
        return await asyncio.wait_for(_tries(once, bot), DOWNLOAD_TOTAL_S)
    except TimeoutError as exc:
        dest.unlink(missing_ok=True)
        raise DownloadError(f"download timed out after {DOWNLOAD_TOTAL_S:g}s", type(exc).__name__, again=True) from exc


async def _tries(once: Callable[[float], Awaitable[int]], bot: str) -> int:
    tried = 0
    while True:
        tried += 1
        try:
            return await once(DOWNLOAD_ANSWERS_S[tried - 1])
        except DownloadError as exc:
            log.warning("%s: downloading a file failed (try %d of %d): %s", bot, tried, DOWNLOAD_TRIES, exc.kind)
            if not exc.again or tried >= DOWNLOAD_TRIES:
                raise
        await asyncio.sleep(DOWNLOAD_RETRY_WAITS_S[tried - 1])


async def download_once(
    client: httpx.AsyncClient, url: str, dest: Path, max_bytes: int, answer_s: float,
    headers: dict[str, str] | None = None,
) -> int:
    """Stream ``url`` into ``dest`` and return its size. Past ``max_bytes`` (declared or
    counted) raise ``MediaTooLarge``; any status but 200, or the transfer breaking off,
    raises ``DownloadError``, as does no answer within ``answer_s``. A redirect is
    not followed (it could carry a credential header to another host). ``dest`` is removed
    whenever no complete file was written."""
    try:
        async with (asyncio.timeout(answer_s) as answer,
                    client.stream("GET", url, headers=headers, follow_redirects=False) as resp):
            if answer.expired():  # its cancellation can be lost while connecting
                raise TimeoutError
            answer.reschedule(None)
            if resp.status_code != 200:
                # Not the body: a proxy's error page can quote the URL.
                raise download_refused(resp.status_code)
            declared = resp.headers.get("content-length", "")
            if declared.isdigit() and int(declared) > max_bytes:
                raise MediaTooLarge(f"{declared} bytes")
            size = 0
            # Opened on the loop, not in a worker thread: a timeout landing while a thread is
            # opening would leave a handle nobody closes, and Windows then cannot delete dest.
            fh = open(dest, "wb")  # noqa: ASYNC230
            try:
                async for chunk in resp.aiter_bytes():
                    size += len(chunk)
                    if size > max_bytes:
                        raise MediaTooLarge(f"over {max_bytes} bytes")
                    await asyncio.to_thread(fh.write, chunk)
            finally:
                await asyncio.to_thread(fh.close)
        return size
    except (httpx.HTTPError, TimeoutError) as exc:
        dest.unlink(missing_ok=True)
        raise download_error(exc) from None
    except BaseException:
        dest.unlink(missing_ok=True)
        raise


def media_client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    """A bare client for file transfers: no platform auth header, long read timeout."""
    return httpx.AsyncClient(**proxy.client_options(transport), timeout=httpx.Timeout(120.0, connect=10.0))
