"""Startup phase durations reach the backend log, and nothing else does."""

from __future__ import annotations

import importlib
import logging

import pytest

from agent_team_backend import startup_timing


@pytest.fixture
def timing():
    module = importlib.reload(startup_timing)
    yield module
    importlib.reload(startup_timing)


def test_marks_before_logging_is_set_up_are_written_by_flush(timing, caplog):
    timing.mark("early imports")
    timing.mark("import app")
    with caplog.at_level(logging.INFO, logger="agent_team_backend.startup_timing"):
        assert caplog.messages == []
        timing.flush()
        timing.mark("startup hook")
    phases = [m.split(":")[0] for m in caplog.messages]
    assert phases[-3:] == [
        "startup phase early imports", "startup phase import app", "startup phase startup hook",
    ]
    # The bootloader's share comes from the process start time when psutil reads it.
    assert phases[0] == "startup phase bootloader"


def test_a_second_flush_writes_nothing_again(timing, caplog):
    timing.mark("import app")
    with caplog.at_level(logging.INFO, logger="agent_team_backend.startup_timing"):
        timing.flush()
        count = len(caplog.messages)
        timing.flush()
    assert len(caplog.messages) == count


def test_lines_carry_only_phase_names_and_seconds(timing, caplog):
    timing.mark("import app")
    with caplog.at_level(logging.INFO, logger="agent_team_backend.startup_timing"):
        timing.flush()
    for message in caplog.messages:
        assert "/" not in message and "\\" not in message
