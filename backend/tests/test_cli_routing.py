"""Task routing core: table validation, three-layer merge, ordered picks,
availability (sign-in, quota, "allow agents" on API key accounts), reasons,
and storage of the global and per-project tables."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from agent_team_backend import app, cli_routing as cr
from agent_team_backend.db import WorkspaceDatabases
from agent_team_backend.ui_settings import UiSettingsStore

GLOBAL = {
    "categories": [
        {"name": "Images", "hint": "Analyse images and video", "picks": [
            {"cli": "mcode", "model": "vision-1"},
            {"cli": "antigravity", "model": "gem-2"},
        ]},
        {"name": "Code", "hint": "Implement and fix", "picks": [
            {"cli": "claude", "model": "opus", "account": "acc1"},
        ]},
    ]
}


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


def _probe(bad: dict[str, str] | None = None):
    calls: list[tuple[str, str]] = []

    async def probe(agent: str, account: str) -> str | None:
        calls.append((agent, account))
        return (bad or {}).get(agent)

    probe.calls = calls  # type: ignore[attr-defined]
    return probe


def _resolve(category: str, *, project: Any = None, command: Any = None, bad: Any = None) -> dict[str, Any]:
    return _run(cr.resolve(category, global_table=GLOBAL, project_table=project, command=command, probe=_probe(bad)))


# ── validation ───────────────────────────────────────────────────────────


def test_normalize_strips_and_drops_empty_fields() -> None:
    table = cr.normalize_table({"categories": [
        {"name": "  Images ", "picks": [{"cli": " mcode ", "model": "", "account": None}]},
    ]})
    assert table == {"categories": [{"name": "Images", "hint": "", "picks": [{"cli": "mcode"}]}]}


@pytest.mark.parametrize(("raw", "code"), [
    ([], "invalid-table"),
    ({"categories": [{"name": "", "picks": [{"cli": "x"}]}]}, "invalid-name"),
    ({"categories": [{"name": "A", "picks": []}]}, "invalid-picks"),
    ({"categories": [{"name": "A", "picks": [{"cli": "x"}] * 4}]}, "invalid-picks"),
    ({"categories": [{"name": "A", "picks": [{"model": "m"}]}]}, "invalid-pick"),
    ({"categories": [{"name": "A", "picks": [{"cli": 3}]}]}, "invalid-pick"),
    ({"categories": [{"name": "A", "picks": [{"cli": "x"}]}, {"name": " a ", "picks": [{"cli": "y"}]}]},
     "duplicate-name"),
])
def test_normalize_rejects(raw: Any, code: str) -> None:
    with pytest.raises(cr.RoutingTableError) as err:
        cr.normalize_table(raw)
    assert err.value.code == code


def test_any_cli_id_is_accepted() -> None:
    # No list of allowed CLIs: whatever cli_open_agent accepts, the table does.
    assert cr.normalize_table({"categories": [{"name": "A", "picks": [{"cli": "some-new-cli"}]}]})


# ── layers ───────────────────────────────────────────────────────────────


def test_project_row_replaces_global_row_of_same_name_and_adds_its_own() -> None:
    project = {"categories": [
        {"name": "code", "picks": [{"cli": "codex", "model": "gpt-x"}]},
        {"name": "Docs", "picks": [{"cli": "kimi"}]},
    ]}
    merged = cr.categories(GLOBAL, project)
    assert [(c["name"], c["layer"]) for c in merged] == [("Images", "global"), ("code", "project"), ("Docs", "project")]

    result = _resolve("Code", project=project)
    assert result["layer"] == "project"
    assert result["pick"] == {"agent": "codex", "model": "gpt-x", "effort": "", "account": ""}


def test_global_row_used_when_project_has_none() -> None:
    result = _resolve("code")
    assert result == {
        "ok": True, "matched": True, "category": "Code", "layer": "global", "rank": 1,
        "pick": {"agent": "claude", "model": "opus", "effort": "", "account": "acc1"},
        "skipped": [], "overridden": [],
    }


def test_command_agent_is_used_as_given_without_probing() -> None:
    probe = _probe({"codex": "signed-out"})
    result = _run(cr.resolve("Images", global_table=GLOBAL, command={"agent": "codex", "model": "m"}, probe=probe))
    assert result["layer"] == "command"
    assert result["pick"] == {"agent": "codex", "model": "m", "effort": "", "account": ""}
    assert probe.calls == []


def test_command_agent_matching_a_pick_keeps_that_picks_other_fields() -> None:
    result = _resolve("Images", command={"agent": "antigravity"})
    assert result["pick"] == {"agent": "antigravity", "model": "gem-2", "effort": "", "account": ""}
    assert result["layer"] == "command"


def test_command_model_without_agent_overrides_every_pick() -> None:
    result = _resolve("Images", command={"model": "custom"}, bad={"mcode": "no-quota"})
    assert result["rank"] == 2
    assert result["pick"]["model"] == "custom"
    assert result["overridden"] == ["model"]
    assert result["skipped"][0]["model"] == "custom"


# ── fallback and reasons ─────────────────────────────────────────────────


def test_first_unusable_pick_is_skipped_with_its_reason() -> None:
    result = _resolve("Images", bad={"mcode": "signed-out"})
    assert result["ok"] is True
    assert result["rank"] == 2
    assert result["pick"]["agent"] == "antigravity"
    assert result["skipped"] == [
        {"rank": 1, "agent": "mcode", "model": "vision-1", "effort": "", "account": "", "reason": "signed-out"},
    ]


def test_every_pick_unusable_refuses_without_substituting() -> None:
    result = _resolve("Images", bad={"mcode": "signed-out", "antigravity": "no-quota"})
    assert result["ok"] is False
    assert result["error_code"] == "no-usable-pick"
    assert [s["reason"] for s in result["skipped"]] == ["signed-out", "no-quota"]
    assert "pick" not in result


@pytest.mark.parametrize("category", ["", "   ", "Unknown"])
def test_no_or_unknown_category_leaves_behaviour_unchanged(category: str) -> None:
    probe = _probe()
    result = _run(cr.resolve(category, global_table=GLOBAL, probe=probe))
    assert result["ok"] is True and result["matched"] is False
    assert result["pick"] == {"agent": "", "model": "", "effort": "", "account": ""}
    assert result["layer"] is None and result["rank"] is None
    assert probe.calls == []


def test_invalid_stored_table_reads_as_empty() -> None:
    result = _run(cr.resolve("Images", global_table={"categories": "broken"}, probe=_probe()))
    assert result["matched"] is False


# ── availability probe ───────────────────────────────────────────────────


def _make_probe(profiles: list[dict[str, Any]], *, login: dict[tuple[str, str], str] | None = None,
                snaps: dict[tuple[str, str], Any] | None = None, defaults: dict[str, str] | None = None,
                pane_defaults: dict[str, str] | None = None):
    seen: list[tuple[str, str]] = []

    def login_state(agent: str, slot: str, profile: Any) -> str:
        seen.append((agent, slot))
        return (login or {}).get((agent, slot), "ok")

    probe = cr.make_probe(
        profiles=lambda: {"profiles": profiles, "defaults": defaults or {}, "paneDefaults": pane_defaults or {}},
        login_state=login_state,
        snapshot=lambda agent, slot, live: (snaps or {}).get((agent, slot)),
        supported_agents=("claude", "codex"),
        now=lambda: 1_000_000.0,
    )
    return probe, seen


def _exhausted() -> dict[str, Any]:
    return {
        "status": "ok",
        "fetchedAt": "1970-01-12T13:46:30Z",
        "windows": [{"kind": "five_hour", "usedPercent": 100, "resetsAt": "1970-01-13T00:00:00Z"}],
    }


def test_probe_reports_sign_in_state_of_the_live_account() -> None:
    probe, seen = _make_probe([], login={("claude", "__default__"): "signed-out"})
    assert _run(probe("claude", "")) == "signed-out"
    assert seen == [("claude", "__default__")]


def test_probe_uses_named_account_and_checks_its_cli() -> None:
    profiles = [{"id": "a1", "agentKey": "claude"}, {"id": "c1", "agentKey": "codex"}]
    probe, _ = _make_probe(profiles)
    assert _run(probe("claude", "a1")) is None
    assert _run(probe("claude", "c1")) == "account-of-another-cli"
    assert _run(probe("claude", "zz")) == "unknown-account"


def test_a_key_for_new_panes_closed_to_agents_does_not_rule_out_codex() -> None:
    """Such a codex pane opens on the active account instead (open_agent_account)."""
    off = {"id": "k1", "agentKey": "codex", "authKind": "api-key"}
    login = {"id": "c1", "agentKey": "codex"}
    probe, seen = _make_probe([off, login], defaults={"codex": "c1"}, pane_defaults={"codex": "k1"})
    assert _run(probe("codex", "")) is None
    assert seen == [("codex", "c1")], "judged on the account it opens on"
    assert _run(probe("codex", "k1")) == "agents-not-allowed"
    probe, _ = _make_probe([off, login], defaults={"codex": "k1"}, pane_defaults={"codex": "k1"})
    assert _run(probe("codex", "")) == "agents-not-allowed", "the active account is the closed key"
    claude = [{**off, "agentKey": "claude"}, {**login, "agentKey": "claude"}]
    probe, _ = _make_probe(claude, defaults={"claude": "c1"}, pane_defaults={"claude": "k1"})
    assert _run(probe("claude", "")) == "agents-not-allowed", "such a claude pane is refused"


def test_api_key_account_needs_allow_agents() -> None:
    off = {"id": "k1", "agentKey": "claude", "authKind": "api-key", "autoSwitch": True}
    on = {"id": "k2", "agentKey": "claude", "authKind": "api-key", "allowAgents": True}
    probe, seen = _make_probe([off, on])
    assert _run(probe("claude", "k1")) == "agents-not-allowed"
    assert _run(probe("claude", "k2")) is None
    assert seen == [("claude", "k2")]


def test_cli_without_account_slots_is_judged_on_quota_only() -> None:
    probe, seen = _make_probe([], snaps={("mcode", "__default__"): _exhausted()})
    assert _run(probe("mcode", "")) == "no-quota"
    assert seen == []
    probe, _ = _make_probe([])
    assert _run(probe("mcode", "")) is None


def test_exhausted_account_is_skipped() -> None:
    probe, _ = _make_probe([], snaps={("claude", "__default__"): _exhausted()})
    assert _run(probe("claude", "active")) == "no-quota"


# ── storage ──────────────────────────────────────────────────────────────


@pytest.fixture
def stores(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    ui = UiSettingsStore(path=tmp_path / "data" / "ui_settings.json")
    dbs = WorkspaceDatabases()
    monkeypatch.setattr(app, "ui_settings_store", ui)
    monkeypatch.setattr(app, "workspace_databases", dbs)
    ws = tmp_path / "ws"
    ws.mkdir()
    yield str(ws)
    dbs.close_all()


def test_global_table_round_trip_and_empty_removes_key(stores: str) -> None:
    assert cr.read_global() == {"categories": []}
    cr.save_global(GLOBAL)
    assert cr.read_global() == cr.normalize_table(GLOBAL)
    cr.save_global({"categories": []})
    assert cr.GLOBAL_SETTING_KEY not in app.ui_settings_store.get()


def test_project_table_round_trip_and_read_creates_nothing(stores: str, tmp_path: Any) -> None:
    assert cr.read_project(stores) == {"categories": []}
    assert not (tmp_path / "ws" / ".agent-team").exists()
    rows = {"categories": [{"name": "Code", "picks": [{"cli": "codex"}]}]}
    cr.save_project(stores, rows)
    assert cr.read_project(stores) == cr.normalize_table(rows)


def test_invalid_table_is_not_saved(stores: str) -> None:
    with pytest.raises(cr.RoutingTableError):
        cr.save_global({"categories": [{"name": "A", "picks": []}]})
    assert cr.read_global() == {"categories": []}


# ── guidance for commanders ──────────────────────────────────────────────


def test_guidance_is_absent_without_a_table(stores: str) -> None:
    assert cr.guidance(stores) is None
    assert cr.guidance_text(stores) == ""


def test_guidance_lists_the_merged_table_with_the_rule(stores: str) -> None:
    cr.save_global(GLOBAL)
    cr.save_project(stores, {"categories": [{"name": "Code", "hint": "fix", "picks": [{"cli": "codex"}]}]})
    doc = cr.guidance(stores)
    assert doc is not None and doc["rule"] == cr.GUIDANCE
    assert [(c["name"], c["layer"]) for c in doc["categories"]] == [("Images", "global"), ("Code", "project")]
    text = cr.guidance_text(stores)
    assert "- Images (Analyse images and video): mcode vision-1 → antigravity gem-2" in text
    assert "- Code (fix): codex" in text
    assert "report back to the pane that asked" in text


def test_resolve_for_workspace_checks_the_inherited_account_of_a_pick_without_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = {"categories": [{"name": "Code", "picks": [
        {"cli": "claude"}, {"cli": "claude", "account": "named"},
    ]}]}
    probed: list[tuple[str, str]] = []

    async def probe(agent: str, account: str) -> str | None:
        probed.append((agent, account))
        return "no-quota" if account == "acc-parent" else None

    async def inherited(agent: str) -> str:
        return "acc-parent"

    monkeypatch.setattr(cr, "read_global", lambda: table)
    monkeypatch.setattr(cr, "read_project", lambda _ws: {"categories": []})
    monkeypatch.setattr(cr, "app_probe", lambda: probe)
    result = _run(cr.resolve_for_workspace("Code", "/ws", inherited=inherited))
    # The inherited account had no quota, so the first pick is skipped even
    # though the live login might have had some.
    assert probed == [("claude", "acc-parent"), ("claude", "named")]
    assert result["rank"] == 2 and result["skipped"][0]["reason"] == "no-quota"


def test_a_pick_the_inherited_account_would_refuse_is_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    table = {"categories": [{"name": "Code", "picks": [{"cli": "codex"}, {"cli": "claude", "account": "named"}]}]}

    async def probe(agent: str, account: str) -> str | None:
        return None

    async def inherited(agent: str) -> Any:
        return {"ok": False, "error_code": "agents-not-allowed", "error": "x"}

    monkeypatch.setattr(cr, "read_global", lambda: table)
    monkeypatch.setattr(cr, "read_project", lambda _ws: {"categories": []})
    monkeypatch.setattr(cr, "app_probe", lambda: probe)
    result = _run(cr.resolve_for_workspace("Code", "/ws", inherited=inherited))
    assert result["rank"] == 2 and result["skipped"][0]["reason"] == "agents-not-allowed"
