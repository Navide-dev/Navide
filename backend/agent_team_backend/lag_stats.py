"""How long turn ends, windows and transcripts wait, as numbers in backend.log.

Lines hold a fixed label, counts and seconds -- for a window its connection id
and whether it is a main one -- never a path, a pane, a session id or content.
"""
from __future__ import annotations

import logging
import math
import time

log = logging.getLogger("agent_team_backend.lag_stats")

INTERVAL_S = 600.0


class LagMeter:
    """Collects samples per label and writes one line per label every
    INTERVAL_S. The first sample after the interval writes them, so there is
    no timer and nothing is written while idle."""

    def __init__(self) -> None:
        self._since = 0.0
        self._samples: dict[str, list[float]] = {}

    def note(self, label: str, value: float) -> None:
        now = time.monotonic()
        if self._samples and now - self._since >= INTERVAL_S:
            samples, self._samples = self._samples, {}
            for name, values in samples.items():
                values.sort()
                log.info(
                    "lag %s: count=%d p50=%.1f p95=%.1f max=%.1f over_1=%d over_10=%d span=%.0fs",
                    name, len(values), values[math.ceil(len(values) * 0.5) - 1],
                    values[math.ceil(len(values) * 0.95) - 1], values[-1],
                    sum(v > 1 for v in values), sum(v >= 10 for v in values), now - self._since,
                )
        if not self._samples:
            self._since = now
        self._samples.setdefault(label, []).append(value)


meter = LagMeter()
