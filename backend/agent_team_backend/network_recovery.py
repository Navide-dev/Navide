"""Continue a pane whose CLI gave up on a dropped network.

A CLI that runs out of network retries prints an error and sits at its prompt;
nothing else notices (rescue, quota failover and the stuck check all leave
network errors alone). This watch reads each agent pane's PTY output for the
line its vendor declares (``VendorSpec.network_error_patterns``), checks the
network itself with a light probe (DNS + TCP connect, no request), and once
the network is back sends the pane one message to pick up where it stopped.

It acts only when all of these hold, so a pane is never nudged by mistake:

a. the error line came from fresh PTY output (an output tap, never a replay);
b. a probe failed within ``PROBE_BEFORE_S`` before or ``PROBE_AFTER_S`` after
   the error — a line with no probe failure (an agent printing the text, a
   provider-side outage) is only logged;
c. nothing that looks like a new turn happened after the error: the pane's
   output has been idle ``IDLE_S`` at send time, it printed less than
   ``NEW_TURN_CHARS`` of text after the error settled, and no message was
   queued or delivered to it (the message log) since the error;
d. the session is still alive.

Each error is acted on once (persisted key, so a reload or restart does not
resend), at most ``MAX_SENDS`` times per pane per ``CAP_WINDOW_S``; past that
the pane is reported as needing the user instead. Everything it sends is
recorded through pane_rescue, which tells the commander and chats.
"""

from __future__ import annotations

import asyncio
import codecs
import json
import logging
import os
import re
import time
from collections import deque
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

SETTING_KEY = "agentTeam.networkRecovery.auto"
STATE_FILE = "network-recovery.json"

TICK_S = 5.0
#: Probe interval while any watched session is alive / while an error waits.
PROBE_IDLE_S = 60.0
PROBE_PENDING_S = 5.0
PROBE_TIMEOUT_S = 3.0
#: Probe targets tried at once; any one reachable counts as up.
MAX_PROBE_HOSTS = 3
#: Successes in a row before the network counts as back.
BACK_AFTER_OK = 2
#: Guard (b): a probe failure this long before / after the error.
PROBE_BEFORE_S = 120.0
PROBE_AFTER_S = 30.0
#: Guard (c).
IDLE_S = 5.0
SETTLE_S = 10.0
#: An empirical threshold, not a measured boundary: with its connection cut
#: mid-turn, claude 2.1.339 printed about 100 more characters (ANSI stripped)
#: in the 150 s it then sat idle at its prompt, while a new turn prints far
#: more than this.
NEW_TURN_CHARS = 8000
#: A pending error is dropped after this, whatever its state.
MAX_PENDING_S = 24 * 3600.0
#: Acted keys are kept this long.
ACTED_TTL_S = 24 * 3600.0
MAX_SENDS = 3
CAP_WINDOW_S = 30 * 60.0
TAIL_CHARS = 4096
#: Probe results kept (timestamps of failures are what guard (b) reads).
HISTORY = 64

#: CSI, OSC and two-byte escapes.
_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?|\x1b[@-Z\\-_]")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def strip_ansi(text: str) -> str:
    """Screen text without escapes; a carriage return starts a new line."""
    text = _ANSI_RE.sub("", text).replace("\r\n", "\n").replace("\r", "\n")
    return _CONTROL_RE.sub("", text)


_compiled_cache: dict[tuple[str, ...], tuple[re.Pattern[str], ...]] = {}


def compiled(patterns: tuple[str, ...]) -> tuple[re.Pattern[str], ...]:
    """A vendor's patterns, compiled once."""
    found = _compiled_cache.get(patterns)
    if found is None:
        found = tuple(re.compile(p) for p in patterns)
        _compiled_cache[patterns] = found
    return found


def match_line(patterns: tuple[re.Pattern[str], ...], text: str) -> tuple[str, int] | None:
    """The first matching screen line and where it ends in ``text``."""
    for pattern in patterns:
        hit = pattern.search(text)
        if hit is None:
            continue
        start = text.rfind("\n", 0, hit.start()) + 1
        end = text.find("\n", hit.end())
        end = len(text) if end < 0 else end
        return text[start:end].strip(), end
    return None


@dataclass
class Pending:
    session_id: str
    pane_id: str
    agent_key: str
    at: float      # monotonic
    wall: float    # time.time(), the key and the message-log comparison
    line: str
    chars_after: int = 0


# ── production seams ────────────────────────────────────────────────────────


def _live_sessions() -> list[Any]:
    from . import app

    return app.get_terminals().live_sessions()


def _vendor(key: str) -> Any:
    from .cli_vendors import registry

    return registry.vendor(key)


def _fallback_hosts() -> tuple[str, ...]:
    """The first host of every vendor that declares any, for a pane whose own
    vendor declares none."""
    from .cli_vendors import registry

    return tuple(sorted({spec.expected_hosts[0] for spec in registry.VENDORS.values() if spec.expected_hosts}))


def _idle_s(session_id: str) -> float | None:
    from . import app

    return app.get_terminals().output_idle_s([session_id])


def _pane_info(pane_id: str, session: Any) -> tuple[str, str]:
    """(name, workspace) of a pane, from the message registry; the session's
    own metadata when the pane is not registered."""
    from . import agent_messaging

    entry = agent_messaging.current(pane_id)
    if entry is not None:
        return entry.name, entry.workspace_path
    return "", str((getattr(session, "metadata", None) or {}).get("workspace_path") or "")


async def _messages_since(name: str, since_ms: int) -> bool:
    """Whether a message was queued or delivered to the pane since then."""
    from . import app

    if not name:
        return False
    rows = await asyncio.to_thread(app.agent_message_log.incoming, name, True, 20)
    return any(int(row.get("created_at") or 0) >= since_ms for row in rows)


async def _enabled() -> bool:
    from . import app
    from .db_executor import run_in_db_thread

    try:
        doc = await run_in_db_thread(app.ui_settings_store.get)
    except Exception:  # noqa: BLE001 — unreadable settings read as the default
        return True
    value = doc.get(SETTING_KEY, True)
    return value if isinstance(value, bool) else True


async def _language() -> str:
    from . import pane_rescue

    return await pane_rescue._language()


async def _send(pane_id: str, text: str) -> bool:
    from .mcp_server import server as mcp

    # The host send path queues until the pane is idle and nobody is typing.
    answer = await mcp._send(mcp._Caller(kind="host"), "", text, pane_id=pane_id)
    if not answer.get("ok", True):
        log.info("network recovery: message to %s not sent: %s", pane_id, answer.get("error") or answer)
        return False
    return True


async def _record(entry: dict[str, Any]) -> None:
    from . import pane_rescue

    await pane_rescue.record(entry)


def _state_path() -> Any:
    from .applog import app_data_dir

    return app_data_dir() / STATE_FILE


def _load_state() -> dict[str, Any]:
    try:
        data = json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_state(data: dict[str, Any]) -> None:
    try:
        path = _state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, path)
    except OSError as err:
        log.info("network recovery: state not written: %s", err)


OpenConnection = Callable[..., Awaitable[tuple[Any, Any]]]


def proxy_of(env: Mapping[str, str]) -> tuple[str, int, bool] | None:
    """(host, port, can_connect) of the backend's HTTPS proxy, if any.
    ``can_connect`` is False for a proxy that wants TLS or credentials: only
    its TCP port is checked then, so no credential is ever sent."""
    raw = (env.get("HTTPS_PROXY") or env.get("https_proxy") or "").strip()
    if not raw:
        return None
    parts = urlsplit(raw if "://" in raw else f"http://{raw}")
    if not parts.hostname:
        return None
    scheme = parts.scheme.lower()
    try:
        port = parts.port or (443 if scheme == "https" else 80)
    except ValueError:
        return None
    return parts.hostname, port, scheme == "http" and not parts.username and not parts.password


async def _reach(host: str, port: int, open_connection: OpenConnection, timeout: float,
                 connect_to: str = "") -> bool:
    writer = None
    try:
        reader, writer = await asyncio.wait_for(open_connection(host, port), timeout)
        if connect_to:
            writer.write(f"CONNECT {connect_to}:443 HTTP/1.1\r\nHost: {connect_to}:443\r\n\r\n".encode("ascii"))
            await asyncio.wait_for(writer.drain(), timeout)
            status = await asyncio.wait_for(reader.readline(), timeout)
            parts = status.split()
            return len(parts) >= 2 and parts[1] == b"200"
        return True
    except (OSError, asyncio.TimeoutError, ValueError):
        return False
    finally:
        if writer is not None:
            try:
                writer.close()
            except Exception:  # noqa: BLE001
                pass


async def probe_hosts(hosts: tuple[str, ...], *, env: Mapping[str, str] | None = None,
                      open_connection: OpenConnection | None = None,
                      timeout: float = PROBE_TIMEOUT_S) -> bool:
    """True when any host takes a TCP connection on 443 (resolved by name),
    or through the backend's HTTPS proxy when one is set. No HTTP request."""
    env = os.environ if env is None else env
    connect = open_connection or asyncio.open_connection
    targets = hosts[:MAX_PROBE_HOSTS]
    if not targets:
        return True
    proxy = proxy_of(env)
    if proxy is not None:
        host, port, can_connect = proxy
        return await _reach(host, port, connect, timeout, targets[0] if can_connect else "")
    results = await asyncio.gather(*(_reach(h, 443, connect, timeout) for h in targets))
    return any(results)


# ── the watch ────────────────────────────────────────────────────────────────


class NetworkRecovery:
    def __init__(
        self,
        *,
        sessions: Callable[[], list[Any]] = _live_sessions,
        vendor: Callable[[str], Any] = _vendor,
        fallback_hosts: Callable[[], tuple[str, ...]] = _fallback_hosts,
        probe: Callable[[tuple[str, ...]], Awaitable[bool]] = probe_hosts,
        idle_s: Callable[[str], float | None] = _idle_s,
        pane_info: Callable[[str, Any], tuple[str, str]] = _pane_info,
        messages_since: Callable[[str, int], Awaitable[bool]] = _messages_since,
        enabled: Callable[[], Awaitable[bool]] = _enabled,
        language: Callable[[], Awaitable[str]] = _language,
        send: Callable[[str, str], Awaitable[bool]] = _send,
        record: Callable[[dict[str, Any]], Awaitable[None]] = _record,
        load_state: Callable[[], dict[str, Any]] = _load_state,
        save_state: Callable[[dict[str, Any]], None] = _save_state,
        monotonic: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
        tick_s: float = TICK_S,
    ) -> None:
        self._sessions = sessions
        self._vendor = vendor
        self._fallback_hosts = fallback_hosts
        self._probe = probe
        self._idle_s = idle_s
        self._pane_info = pane_info
        self._messages_since = messages_since
        self._enabled = enabled
        self._language = language
        self._send = send
        self._record = record
        self._load_state = load_state
        self._save_state = save_state
        self._monotonic = monotonic
        self._wall = wall
        self._tick_s = tick_s
        #: session id -> (session, its tap), for every session being watched.
        self._attached: dict[str, tuple[Any, Callable[[bytes], None]]] = {}
        self._tails: dict[str, str] = {}
        self._decoders: dict[str, codecs.IncrementalDecoder] = {}
        self.pending: dict[str, Pending] = {}
        #: Monotonic times of failed probes, and successes in a row since.
        self._failures: deque[float] = deque(maxlen=HISTORY)
        self._ok_streak = 0
        self._last_probe: float | None = None
        self._probe_now = False
        self._state: dict[str, Any] | None = None
        self._wake: asyncio.Event | None = None
        self._task: asyncio.Task[None] | None = None

    # ── watching output (event loop, inside the PTY read path) ──

    def _spec_of(self, agent_key: str) -> Any:
        spec = self._vendor(agent_key or "")
        if spec is None or getattr(spec, "network_recovery", "none") not in ("continue", "self"):
            return None
        return spec if getattr(spec, "network_error_patterns", ()) else None

    def attach_new(self) -> None:
        """Tap every live agent session whose vendor declares network errors;
        forget the ones that ended."""
        live = {s.id: s for s in self._sessions() if not s.closed}
        for sid in [sid for sid in self._attached if sid not in live]:
            self._detach(sid)
        for sid, session in live.items():
            if sid in self._attached or self._spec_of(session.agent_key or "") is None:
                continue

            def tap(data: bytes, _session: Any = session) -> None:
                self.on_output(_session, data)

            session.output_taps.append(tap)
            self._attached[sid] = (session, tap)

    def _detach(self, sid: str) -> None:
        session, tap = self._attached.pop(sid)
        try:
            session.output_taps.remove(tap)
        except ValueError:
            pass
        self._tails.pop(sid, None)
        self._decoders.pop(sid, None)
        self.pending.pop(sid, None)

    def detach_all(self) -> None:
        for sid in list(self._attached):
            self._detach(sid)

    def on_output(self, session: Any, data: bytes) -> None:
        sid = session.id
        decoder = self._decoders.setdefault(sid, codecs.getincrementaldecoder("utf-8")(errors="replace"))
        text = strip_ansi(decoder.decode(data))
        if not text:
            return
        now = self._monotonic()
        pending = self.pending.get(sid)
        if pending is not None:
            # One error at a time per session; what follows it once it has
            # settled is what guard (c) weighs as a new turn.
            if now - pending.at >= SETTLE_S:
                pending.chars_after += len(text.strip())
            return
        tail = (self._tails.get(sid, "") + text)[-TAIL_CHARS:]
        spec = self._spec_of(session.agent_key or "")
        hit = match_line(compiled(spec.network_error_patterns), tail) if spec is not None else None
        if hit is None:
            self._tails[sid] = tail
            return
        line, end = hit
        # Keep only what came after the match, so it is never matched twice.
        self._tails[sid] = tail[end:]
        self.pending[sid] = Pending(sid, session.pane_id, session.agent_key or "", now, self._wall(), line[:300])
        log.info("network recovery: pane %s (%s) printed a network error: %s",
                 session.pane_id, session.agent_key, line[:200])
        self._probe_now = True
        if self._wake is not None:
            self._wake.set()

    # ── probing ──

    def _targets(self) -> tuple[str, ...]:
        keys = {p.agent_key for p in self.pending.values()} or {
            s.agent_key or "" for s, _tap in self._attached.values()}
        hosts: list[str] = []
        for key in sorted(keys):
            spec = self._vendor(key)
            for host in getattr(spec, "expected_hosts", ())[:1]:
                if host not in hosts:
                    hosts.append(host)
        if not hosts:
            hosts = list(self._fallback_hosts())
        return tuple(hosts[:MAX_PROBE_HOSTS])

    async def probe_once(self) -> bool:
        now = self._monotonic()
        self._last_probe = now
        self._probe_now = False
        try:
            ok = bool(await self._probe(self._targets()))
        except Exception as err:  # noqa: BLE001 — a broken probe is not a verdict
            log.info("network recovery: probe failed to run: %s", err)
            return False
        if ok:
            self._ok_streak += 1
        else:
            self._ok_streak = 0
            self._failures.append(now)
        return ok

    def _probe_due(self) -> bool:
        if self._probe_now and self.pending:
            return True
        if self.pending:
            interval = PROBE_PENDING_S
        elif self._attached:
            interval = PROBE_IDLE_S
        else:
            return False
        return self._last_probe is None or self._monotonic() - self._last_probe >= interval

    def _failed_near(self, at: float) -> bool:
        return any(at - PROBE_BEFORE_S <= t <= at + PROBE_AFTER_S for t in self._failures)

    # ── state ──

    def _state_now(self) -> dict[str, Any]:
        if self._state is None:
            raw = self._load_state()
            acted = raw.get("acted") if isinstance(raw.get("acted"), dict) else {}
            sends = raw.get("sends") if isinstance(raw.get("sends"), dict) else {}
            self._state = {"acted": dict(acted), "sends": {k: list(v) for k, v in sends.items() if isinstance(v, list)}}
        wall = self._wall()
        state = self._state
        state["acted"] = {k: at for k, at in state["acted"].items()
                          if isinstance(at, (int, float)) and wall - at < ACTED_TTL_S}
        state["sends"] = {k: kept for k, v in state["sends"].items()
                          if (kept := [at for at in v if isinstance(at, (int, float)) and wall - at < CAP_WINDOW_S])}
        return state

    # ── acting ──

    def _drop(self, sid: str, why: str) -> None:
        pending = self.pending.pop(sid, None)
        if pending is not None:
            log.info("network recovery: pane %s not continued: %s (error: %s)", pending.pane_id, why, pending.line[:200])

    async def evaluate(self) -> None:
        live = {s.id: s for s in self._sessions() if not s.closed}
        for sid, pending in list(self.pending.items()):
            try:
                await self._evaluate_one(sid, pending, live.get(sid))
            except Exception:  # noqa: BLE001 — one pane must not stop the rest
                log.warning("network recovery: pane %s failed", pending.pane_id, exc_info=True)
                self.pending.pop(sid, None)

    async def _evaluate_one(self, sid: str, pending: Pending, session: Any) -> None:
        now = self._monotonic()
        # (d) the session is still alive.
        if session is None:
            self._drop(sid, "session ended")
            return
        if now - pending.at > MAX_PENDING_S:
            self._drop(sid, "network never came back")
            return
        # (b) the network really was down around the error.
        if not self._failed_near(pending.at):
            if now - pending.at > PROBE_AFTER_S and self._last_probe is not None and self._last_probe > pending.at:
                self._drop(sid, "no probe failure near the error, logged only")
            return
        if self._ok_streak < BACK_AFTER_OK:
            return
        spec = self._vendor(pending.agent_key)
        if getattr(spec, "network_recovery", "none") != "continue":
            self._drop(sid, "the CLI resumes on its own")
            return
        if not await self._enabled():
            self._drop(sid, "automatic continue is off")
            return
        # (c) nothing that looks like a new turn since the error.
        if pending.chars_after >= NEW_TURN_CHARS:
            self._drop(sid, "the pane printed a new turn after the error")
            return
        name, workspace = self._pane_info(pending.pane_id, session)
        if await self._messages_since(name, int(pending.wall * 1000)):
            self._drop(sid, "a message reached the pane after the error")
            return
        idle = self._idle_s(sid)
        if idle is None or idle < IDLE_S:
            return  # still printing; look again next tick
        state = self._state_now()
        pane_key = f"{workspace}\u0000{name or pending.pane_id}"
        key = f"{pane_key}\u0000{int(pending.wall)}"
        if key in state["acted"]:
            self._drop(sid, "already acted on")
            return
        wall = self._wall()
        state["acted"][key] = wall
        sends = state["sends"].setdefault(pane_key, [])
        self.pending.pop(sid, None)
        entry: dict[str, Any] = {
            "at": int(wall * 1000), "trigger": "auto", "by": "navide", "pane_id": pending.pane_id,
            "name": name or None, "workspace_path": workspace or None, "agent_key": pending.agent_key,
            "problems": ["network"], "reason": "network",
        }
        if len(sends) >= MAX_SENDS:
            self._save_state(state)
            log.info("network recovery: pane %s hit %d continues in %d min; leaving it to the user",
                     pending.pane_id, MAX_SENDS, int(CAP_WINDOW_S // 60))
            await self._record({**entry, "ok": False, "needs_user": ["network"]})
            return
        sends.append(wall)
        self._save_state(state)
        from .channels import quick_menu

        text = quick_menu.text(await self._language(), "network_resume_prompt")
        ok = await self._send(pending.pane_id, text)
        log.info("network recovery: pane %s continued after a network error (sent=%s)", pending.pane_id, ok)
        await self._record({**entry, "ok": ok, "done": ["continue"] if ok else []})

    # ── loop ──

    async def run_once(self) -> None:
        self.attach_new()
        if self._probe_due():
            await self.probe_once()
        await self.evaluate()

    async def _run(self) -> None:
        self._wake = asyncio.Event()
        try:
            while True:
                try:
                    await self.run_once()
                except Exception as err:  # noqa: BLE001 — keep watching
                    log.warning("network recovery tick failed: %s", err)
                try:
                    await asyncio.wait_for(self._wake.wait(), self._tick_s)
                except asyncio.TimeoutError:
                    pass
                self._wake.clear()
        finally:
            self.detach_all()

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name="network-recovery")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


_WATCH: NetworkRecovery | None = None


async def startup() -> None:
    global _WATCH
    if _WATCH is None:
        _WATCH = NetworkRecovery()
    _WATCH.start()


async def shutdown() -> None:
    global _WATCH
    watch, _WATCH = _WATCH, None
    if watch is not None:
        await watch.stop()
