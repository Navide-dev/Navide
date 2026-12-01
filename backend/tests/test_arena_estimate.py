"""Ask several: the pre-send estimate (arena_estimate.py, plan c2c210 P2)."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from agent_team_backend import arena_estimate

NOW = 1_800_000_000.0


def _iso(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).isoformat().replace("+00:00", "Z")


def _snap(used: float) -> dict[str, Any]:
    return {
        "provider": "claude", "status": "ok", "lastSuccessAt": _iso(NOW - 30),
        "windows": [
            {"kind": "session", "usedPercent": used, "resetsAt": _iso(NOW + 3600)},
            {"kind": "weekly", "usedPercent": 10, "resetsAt": _iso(NOW + 86400)},
        ],
    }


class Ledger:
    enabled = True

    def report(self, by: str, **_: Any) -> dict[str, Any]:
        assert by == "model"
        return {"groups": [{"key": "claude-opus-5-5", "calls": 4, "output": 8000}]}


class Failover:
    def __init__(self) -> None:
        self.asked: list[str] = []

    async def candidates(self, agent: str) -> list[dict[str, Any]]:
        self.asked.append(agent)
        return [{"slotId": "spare", "excluded": None}, {"slotId": "__default__", "excluded": "current"}]


DOC = {
    "profiles": [{"id": "spare", "agentKey": "claude", "name": "Spare"}],
    "defaults": {"claude": "__default__"},
    "defaultNames": {"claude": "Main"},
}


@pytest.mark.asyncio
async def test_estimates_tokens_price_and_quota_per_answerer() -> None:
    failover = Failover()
    out = await arena_estimate.estimate(
        "x" * 400,
        [{"agent": "claude", "model": "claude-opus-5-5"}, {"agent": "claude", "model": "", "account": "spare"}],
        budget_usd=0.01, cost_ledger=Ledger(), profiles_doc=DOC,
        account_snapshots={"claude": {"__default__": _snap(85), "spare": _snap(20)}},
        failover=failover, now=NOW,
    )
    a, b = out["candidates"]
    assert a["input_tokens"] == 100 + arena_estimate.CLI_TURN_OVERHEAD_TOKENS
    assert a["output_tokens"] == 2000 and a["from_history"] is True
    assert a["usd"] == pytest.approx((a["input_tokens"] * 4.0 + 2000 * 20.0) / 1_000_000, abs=1e-4)
    assert a["quota"] == {"used_pct": 85.0, "level": "warn", "exhausted": False}
    assert a["suggest_account"] == "spare"
    assert [x["slot_id"] for x in a["accounts"]] == ["__default__", "spare"]
    assert b["output_tokens"] == arena_estimate.DEFAULT_OUTPUT_TOKENS and b["from_history"] is False
    assert b["usd"] is None and b["quota"]["level"] == "ok" and b["suggest_account"] is None
    assert out["unpriced"] == 1 and out["total_usd"] == a["usd"]
    # Over budget is reported, never enforced.
    assert out["over_budget"] is True
    assert failover.asked == ["claude"]


@pytest.mark.asyncio
async def test_exhausted_and_unknown_quota() -> None:
    out = await arena_estimate.estimate(
        "q", [{"agent": "claude", "model": ""}, {"agent": "codex", "model": ""}],
        profiles_doc=DOC, account_snapshots={"claude": {"__default__": _snap(100)}}, now=NOW,
    )
    claude, codex = out["candidates"]
    assert claude["quota"]["level"] == "danger" and claude["quota"]["exhausted"] is True
    assert codex["quota"] == {"used_pct": None, "level": "unknown", "exhausted": False}
    assert out["over_budget"] is False


def test_question_tokens_counts_cjk_per_character() -> None:
    assert arena_estimate.question_tokens("abcd" * 3) == 3
    assert arena_estimate.question_tokens("資料表怎麼設計") == 7
