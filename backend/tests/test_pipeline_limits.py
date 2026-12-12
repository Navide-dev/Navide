"""The user's pipeline ceilings (Settings → Pipelines) and how a graph is checked against them."""

from __future__ import annotations

import pytest

from agent_team_backend import pipeline_graph as pg
from agent_team_backend import pipeline_limits as pl
from agent_team_backend.db import Database

from .test_pipeline_graph import stage


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "navide.db")


@pytest.fixture(autouse=True)
def restore_limits():
    before = dict(pg.LIMITS)
    yield
    pg.LIMITS.clear()
    pg.LIMITS.update(before)


def graph(retry=None, loops=None):
    g = pg.derive_graph_from_stages([stage("01", ["a"]), stage("02", ["b"])])
    if retry is not None:
        next(n for n in g["nodes"] if n["id"] == "n-01-0")["retry"] = retry
    if loops is not None:
        g["edges"].append({"id": "back", "from": "n-02-0", "to": "n-01-0", "kind": "reject", "maxLoops": loops})
    return g


def test_the_defaults(db):
    assert pl.read(db) == {
        "max_loops": 100, "max_tries": 20, "max_retry_wait_ms": 1_800_000, "max_subpipeline_depth": 5,
        "max_parallel_commands": 8,
    }


def test_the_new_defaults_take_what_the_old_ceilings_refused():
    assert pg.validate_graph(graph(retry={"maxTries": 20, "waitMs": 1_800_000}, loops=100)) == []
    errors = "\n".join(pg.validate_graph(graph(retry={"maxTries": 21, "waitMs": 1_800_001}, loops=101)))
    assert "maxTries must be an integer 1..20" in errors
    assert "waitMs must be an integer 0..1800000" in errors
    assert "maxLoops must be an integer 1..100" in errors


def test_a_saved_value_is_in_force_and_kept(db):
    settings = pl.save(db, {"max_loops": 3})
    assert settings["max_loops"] == 3 and pg.LIMITS["max_loops"] == 3
    assert any("1..3" in e for e in pg.validate_graph(graph(loops=4)))
    pg.LIMITS.update(pg.DEFAULT_LIMITS)
    assert pl.load(db)["max_loops"] == 3 and pg.LIMITS["max_loops"] == 3


def test_no_limit_takes_any_value_past_the_old_ceilings(db):
    pl.save(db, {"max_loops": None, "max_tries": None, "max_retry_wait_ms": None, "max_subpipeline_depth": None,
                 "max_parallel_commands": None})
    assert all(v is None for v in pl.read(db).values())
    assert pg.validate_graph(graph(retry={"maxTries": 500, "waitMs": 86_400_000}, loops=10_000)) == []
    errors = "\n".join(pg.validate_graph(graph(retry={"maxTries": 0}, loops=0)))
    assert "maxTries must be an integer 1 or more" in errors and "maxLoops must be an integer 1 or more" in errors


@pytest.mark.parametrize("bad", [{"max_loops": 0}, {"max_tries": "5"}, {"max_subpipeline_depth": True}, {"other": 1}, []])
def test_bad_values_are_refused_and_nothing_changes(db, bad):
    with pytest.raises(pl.LimitsInvalid):
        pl.save(db, bad)
    assert pl.read(db) == pg.DEFAULT_LIMITS


async def test_a_stalled_run_is_told_to_the_main_bots_chats(monkeypatch):
    from agent_team_backend import channels

    sent, told = [], []

    class Session:
        async def send_json(self, message):
            sent.append(message)

    class Manager:
        async def notify_owner(self, key, **fields):
            told.append((key, fields))

    monkeypatch.setattr(channels, "get_manager", lambda: Manager())
    await pl.stalled_notice(Session(), "m1", "pipeline.stalled_notice", {"name": "Build", "step": "review"})
    assert told == [("pipeline_stalled", {"name": "Build", "step": "review"})]
    assert sent[0]["payload"] == {"ok": True}
