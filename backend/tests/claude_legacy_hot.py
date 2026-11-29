"""Put claude back on the pre-0.2.51 hot credential swap, for one test.

Plan fb667e (scheme A) moved claude to a restart switch that moves no
credential. The generic hot-swap and credential-swap machinery (live drift,
vault.switch, budget, partial swap, audit, settle, rebind_hot_panes) is still
there for any vendor that declares it; these tests keep using claude as the
vendor that exercises it, so this helper restores claude's old declaration.
"""

from __future__ import annotations

import dataclasses

import pytest


def restore_claude_hot_swap(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_team_backend import quota_failover, ws_handlers
    from agent_team_backend.cli_vendors import registry

    spec = registry.VENDORS["claude"]
    hot = dataclasses.replace(spec, account_switch=dataclasses.replace(spec.account_switch, method="hot"))
    monkeypatch.setitem(registry.VENDORS, "claude", hot)
    monkeypatch.setattr(quota_failover, "CONFIG_DIR_SWITCH_AGENTS", frozenset())
    monkeypatch.setattr(ws_handlers, "HOT_SWAP_AGENTS", frozenset({"claude"}))


@pytest.fixture()
def claude_hot(monkeypatch: pytest.MonkeyPatch) -> None:
    restore_claude_hot_swap(monkeypatch)
