"""When a group chat's commander should step in: signals Navide computes.

The commander only listens in free discussion; it is told to act when one of
these fires, and to pass otherwise. Navide computes them so the commander does
not have to re-read the thread to decide (plan_4e722c, "指揮什麼時候介入").

Pure functions over the recent thread: no I/O, no clock of their own.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

from .group_chat_store import USER_SENDER, GroupMessage, one_line

#: Two messages this similar (character bigram Jaccard) say the same thing.
REPEAT_SIMILARITY = 0.6
#: Recent member messages this far from the summary have drifted off the work.
DRIFT_SIMILARITY = 0.03
CROSSTALK_WINDOW_S = 60
CROSSTALK_BURST = 3
SAME_SENDER_WINDOW_S = 120
BUDGET_RATIO = 0.8

_DECISION_RE = re.compile(
    r"誰接|誰來|誰負責|要不要|該不該|哪一個|哪個方案|選哪|二選一|投票|決定一下|"
    r"\bwho(?:'ll| will| takes| should)\b|\bwhich one\b|\bshould we\b|\bvote\b|\bdecide\b",
    re.IGNORECASE,
)
_PROPOSAL_RE = re.compile(r"方案\s*[A-Za-z0-9一二三甲乙]|提案|proposal|option\s*[A-Z0-9]", re.IGNORECASE)
_INSTRUCTION_RE = re.compile(
    r"收斂|排(個)?順序|開始主持|主持一下|整理結論|做結論|converge|moderate|wrap (it )?up|take turns",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Signal:
    key: str  # decision / repeat / crosstalk / budget / drift / instruction
    reason: str


def _bigrams(text: str) -> set[str]:
    compact = re.sub(r"\s+", "", text.lower())
    return {compact[i:i + 2] for i in range(len(compact) - 1)}


def similarity(a: str, b: str) -> float:
    x, y = _bigrams(a), _bigrams(b)
    if not x or not y:
        return 0.0
    return len(x & y) / len(x | y)


def _member_messages(messages: Iterable[GroupMessage]) -> list[GroupMessage]:
    return [m for m in messages if m.kind == "message" and m.sender and m.sender != USER_SENDER]


def compute(
    recent: list[GroupMessage], *, summary: str, used: int, budget: int, commander_name: str,
) -> list[Signal]:
    """The signals the newest message raises. ``recent`` is the thread's tail,
    oldest first (messages since the last summary are enough)."""
    out: list[Signal] = []
    if not recent:
        return out
    last = recent[-1]
    chatter = [m for m in recent if m.kind == "message"]

    if last.sender == USER_SENDER and (
        _INSTRUCTION_RE.search(last.text)
        or (commander_name and re.search(r"@" + re.escape(commander_name) + r"(?![\w-])", last.text))
        or "指揮" in last.text
    ):
        out.append(Signal("instruction", f"你直接下了指示（#{last.seq}）"))

    if last.kind == "message" and _DECISION_RE.search(last.text):
        out.append(Signal("decision", f"#{last.seq} 需要大家表態或分工"))
    else:
        proposals = [m for m in chatter[-6:] if _PROPOSAL_RE.search(m.text)]
        if len({m.sender for m in proposals}) >= 2:
            out.append(Signal("decision", "出現兩個以上的提案，需要收斂成一個"))

    members = _member_messages(recent)
    if len(members) >= 2:
        a, b = members[-2], members[-1]
        earlier = [m.text for m in chatter if m.seq < a.seq][-10:]
        refs = ([summary] if summary else []) + earlier

        def repeats(msg: GroupMessage, others: list[str]) -> bool:
            return any(similarity(msg.text, ref) >= REPEAT_SIMILARITY for ref in others)

        if repeats(a, refs) and repeats(b, refs + [a.text]):
            out.append(Signal("repeat", f"#{a.seq}、#{b.seq} 和前文或摘要高度重疊"))

    if members:
        newest = members[-1]
        same = [m for m in members if m.sender == newest.sender
                and newest.created_at - m.created_at <= SAME_SENDER_WINDOW_S]
        burst = [m for m in members if newest.created_at - m.created_at <= CROSSTALK_WINDOW_S]
        if len(same) >= 2:
            out.append(Signal("crosstalk", f"{one_line(newest.sender_name or newest.sender)} 短時間內連續發言"))
        elif len({m.sender for m in burst}) >= CROSSTALK_BURST:
            out.append(Signal("crosstalk", f"{CROSSTALK_WINDOW_S} 秒內有 {len(burst)} 則搶著回應"))

    if budget > 0 and used >= budget * BUDGET_RATIO:
        out.append(Signal("budget", f"本小時用量已到 {used * 100 // budget}%"))

    if summary and len(members) >= 3:
        tail = members[-3:]
        if all(similarity(m.text, summary) < DRIFT_SIMILARITY for m in tail):
            out.append(Signal("drift", f"最近 {len(tail)} 則和目前的工作（摘要）關聯很低"))
    return out


def describe(signals: list[Signal]) -> str:
    return "\n".join(f"- {s.reason}" for s in signals)


__all__ = ["Signal", "compute", "describe", "similarity"]
