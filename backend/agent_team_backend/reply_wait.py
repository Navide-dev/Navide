"""Which panes are waiting on an answer to a message they sent (0.2.59 Q37).

A pane that sent another pane a message and has heard nothing back is often
idle and done by every guard auto reclaim has, and still about to go on: on
2026-12-20 17:57 two panes that had reported to their commander and were
waiting for its test-queue notice were reclaimed as the oldest idle ones.

Every way a pane sends is noted here: cli_send (mcp_server ``_dispatch_delivery``)
and the MSG block, both the one routed to another window (``agent_msg.route``)
and the one its own window queues itself (``agent_msg.sent_locally``). A pane waits on a target
from its last send to it until a message from that target reaches it, or
``WAIT_S`` passes. Acknowledgements are neither: an ack is never put into the
sender's input, so it neither asks for an answer nor gives one.

Process memory only; a backend restart forgets every wait, which only lets a
pane be reclaimed as it could before.
"""

from __future__ import annotations

import time

#: How long a send keeps its pane from being reclaimed without an answer.
WAIT_S = 2 * 60 * 60

#: sender pane id -> {target pane id: when it last sent to it (time.time())}
_WAITING: dict[str, dict[str, float]] = {}


def _resolve(pane_id: str) -> str:
    from . import agent_messaging

    return agent_messaging.resolve_alias(pane_id) or pane_id


def _follow_ids() -> None:
    """Put every wait under the ids its panes have now: a pane rebuilt or opened
    again since the send answers, and is judged, under a new one."""
    if not any(_resolve(p) != p for s, targets in _WAITING.items() for p in (s, *targets)):
        return
    old = dict(_WAITING)
    _WAITING.clear()
    for sender, targets in old.items():
        now_at = _WAITING.setdefault(_resolve(sender), {})
        for target, at in targets.items():
            target = _resolve(target)
            now_at[target] = max(at, now_at.get(target, at))


def note_sent(sender: str, target: str, now: float | None = None) -> None:
    """``sender`` sent ``target`` a message; it waits for ``target`` now, and
    ``target`` no longer waits for ``sender`` (this was its answer)."""
    if not sender or not target or sender == target:
        return
    _follow_ids()
    sender, target = _resolve(sender), _resolve(target)
    at = time.time() if now is None else now
    _WAITING.setdefault(sender, {})[target] = at
    answered = _WAITING.get(target)
    if answered is not None:
        answered.pop(sender, None)
        if not answered:
            del _WAITING[target]


def waiting_pane_ids(now: float | None = None) -> set[str]:
    """The panes with a send younger than WAIT_S that nothing answered."""
    _follow_ids()
    at = time.time() if now is None else now
    out: set[str] = set()
    for sender in list(_WAITING):
        targets = {t: s for t, s in _WAITING[sender].items() if at - s < WAIT_S}
        if targets:
            _WAITING[sender] = targets
            out.add(sender)
        else:
            del _WAITING[sender]
    return out
