"""Ask several: what a question will cost before it is sent (plan c2c210, P2).

``arena.estimate`` answers, per answerer and in total: input tokens (the
question plus a CLI's fixed per-turn overhead), expected output tokens (this
model's average output per call in the cost ledger, a conservative default
when the ledger has none), an approximate price (cost_pricing.json), and the
account's quota: how much of it is used, and when it is close to full, the
account the failover ranking would switch to instead.

Read only. Nothing here switches an account, refreshes a quota reading or
writes to the ledger: the suggestion is a suggestion, and taking it is the
user's click in the dialog, which only changes which account a new pane opens
under. Over the budget is reported, not enforced: the user still sends.
"""

from __future__ import annotations

import logging
import math
from typing import Any

from .cost_ledger import call_cost_usd, load_pricing

log = logging.getLogger(__name__)

#: A CLI turn carries its system prompt, tool schemas and project memory
#: besides the question. Cache-priced in practice; counted at the full input
#: price here so the estimate errs high, not low.
CLI_TURN_OVERHEAD_TOKENS = 12_000
#: Expected output when the ledger knows nothing of the model.
DEFAULT_OUTPUT_TOKENS = 1_500
#: Quota thresholds: used share the dialog colours yellow / red. Advice only:
#: nothing here or in the dialog stops a pick or a send.
WARN_USED_PCT = 80.0
DANGER_USED_PCT = 95.0
DEFAULT_SLOT_ID = "__default__"


def question_tokens(text: str) -> int:
    """A rough token count: about four ASCII characters per token, one per
    other character (CJK runs close to that)."""
    ascii_chars = sum(1 for ch in text if ord(ch) < 128)
    return math.ceil(ascii_chars / 4) + (len(text) - ascii_chars)


def _average_output(cost_ledger: Any) -> dict[str, float]:
    """Model id -> average output tokens per call, from the ledger."""
    if cost_ledger is None or not getattr(cost_ledger, "enabled", False):
        return {}
    try:
        report = cost_ledger.report("model")
    except ValueError:
        return {}
    out: dict[str, float] = {}
    for group in report.get("groups", []):
        calls = int(group.get("calls") or 0)
        if calls > 0 and group.get("key"):
            out[str(group["key"])] = int(group.get("output") or 0) / calls
    return out


def _quota(agent: str, slot_id: str, snapshots: dict[str, Any], now: float) -> dict[str, Any]:
    """Used share of the account's binding windows (the fullest one), and the
    level the dialog colours it by; ``used_pct`` None when unknown."""
    from .quota_failover import classify_candidate

    tier, headroom, _ = classify_candidate(snapshots.get(slot_id), now=now)
    if tier == "exhausted":
        return {"used_pct": 100.0, "level": "danger", "exhausted": True}
    if headroom is None:
        return {"used_pct": None, "level": "unknown", "exhausted": False}
    used = round(100.0 - headroom, 1)
    level = "danger" if used >= DANGER_USED_PCT else "warn" if used >= WARN_USED_PCT else "ok"
    return {"used_pct": used, "level": level, "exhausted": False}


def _accounts(agent: str, doc: dict[str, Any]) -> list[dict[str, str]]:
    """The agent's account slots with their names, the default slot first."""
    rows = [{"slot_id": DEFAULT_SLOT_ID, "name": str(doc.get("defaultNames", {}).get(agent) or "")}]
    for p in doc.get("profiles", []):
        if p.get("agentKey") == agent and p.get("id"):
            rows.append({"slot_id": str(p["id"]), "name": str(p.get("name") or "")})
    return rows


async def estimate(
    question: str,
    candidates: Any,
    *,
    budget_usd: float = 0.0,
    cost_ledger: Any = None,
    profiles_doc: dict[str, Any] | None = None,
    account_snapshots: dict[str, dict[str, Any]] | None = None,
    live_snapshots: dict[str, Any] | None = None,
    failover: Any = None,
    now: float,
) -> dict[str, Any]:
    if not isinstance(candidates, list):
        raise ValueError("candidates must be a list")
    pricing = load_pricing()
    averages = _average_output(cost_ledger)
    doc = profiles_doc or {"profiles": [], "defaults": {}, "defaultNames": {}}
    q_tokens = question_tokens(question or "")
    rows: list[dict[str, Any]] = []
    suggestions: dict[str, str | None] = {}
    for index, item in enumerate(candidates[:4]):
        item = item if isinstance(item, dict) else {}
        agent = str(item.get("agent") or "")
        model = str(item.get("model") or "")
        current = str(doc.get("defaults", {}).get(agent) or DEFAULT_SLOT_ID)
        slot = str(item.get("account") or "") or current
        avg = averages.get(model) if model else None
        out_tokens = int(round(avg)) if avg else DEFAULT_OUTPUT_TOKENS
        in_tokens = q_tokens + CLI_TURN_OVERHEAD_TOKENS
        usd = call_cost_usd({
            "model": model, "input": in_tokens, "output": out_tokens,
            "cache_read": 0, "cache_write_5m": 0, "cache_write_1h": 0,
        }, pricing) if model else None
        snaps = dict((account_snapshots or {}).get(agent, {}))
        if current not in snaps and agent in (live_snapshots or {}):
            snaps[current] = (live_snapshots or {})[agent]
        quota = _quota(agent, slot, snaps, now)
        suggest: str | None = None
        if quota["level"] in ("warn", "danger") and failover is not None:
            if agent not in suggestions:
                try:
                    ranked = await failover.candidates(agent)
                    suggestions[agent] = next((r["slotId"] for r in ranked if r.get("excluded") is None), None)
                except Exception as err:  # noqa: BLE001 — a suggestion is optional
                    log.info("arena estimate: no account suggestion for %s: %s", agent, err)
                    suggestions[agent] = None
            pick = suggestions[agent]
            suggest = pick if pick and pick != slot else None
        rows.append({
            "index": index,
            "agent": agent,
            "model": model,
            "account": slot,
            "input_tokens": in_tokens,
            "output_tokens": out_tokens,
            "from_history": bool(avg),
            "usd": round(usd, 4) if usd is not None else None,
            "quota": quota,
            "suggest_account": suggest,
            "accounts": _accounts(agent, doc),
        })
    priced = [r["usd"] for r in rows if r["usd"] is not None]
    total_usd = round(sum(priced), 4) if priced else None
    budget = max(0.0, float(budget_usd or 0))
    return {
        "candidates": rows,
        "total_tokens": sum(r["input_tokens"] + r["output_tokens"] for r in rows),
        "total_usd": total_usd,
        "unpriced": sum(1 for r in rows if r["usd"] is None),
        "budget_usd": budget,
        "over_budget": bool(budget) and total_usd is not None and total_usd > budget,
    }
