"""A credential split over sibling nodes or list rows is still found, and
ordinary widget content is not refused. Every fake token is built at run time."""

from __future__ import annotations

import pytest

from agent_team_backend.agent_widgets.secret_scan import holds_secret


def _token() -> str:
    return "gh" + "p_" + "".join("aB3dE6gH9jK2mN5pQ8sT1vW4yZ7cF0hJ3kL6"[i] for i in range(36))


def _aws() -> str:
    return "AK" + "IA" + "Q3VX7PLM2RT9ZK4W"


def _pieces(token: str, size: int) -> list[str]:
    return [token[i:i + size] for i in range(0, len(token), size)]


@pytest.mark.parametrize("make", [
    lambda t: {"rows": [{"t": p} for p in _pieces(t, 5)]},                       # list rows
    lambda t: {"a": {"x": t[:len(t) // 2]}, "b": {"y": t[len(t) // 2:]}},       # sibling subtrees
    lambda t: {"type": "vstack", "children": [{"type": "text", "text": p} for p in _pieces(t, 7)]},
    lambda t: {"rows": [{"label": "Status", "v": p} for p in _pieces(t, 9)]},     # labels in between
    lambda t: {"list": [["Status", p] for p in _pieces(t, 4)]},
    lambda t: {"k": [{p: 1} for p in _pieces(t, 6)]},                             # in keys
    lambda t: {t[:10]: t[10:]},                                                  # key, then its value
    lambda t: {"a": "x" * 2000 + " " + t[:6], "b": t[6:]},                       # head after a long text
    lambda t: {"a": t[:-8], "b": int("1" + "0" * 7) + 2345678},                  # tail in a number
    lambda t: {"a": t[:6] + " " * 300, "b": t[6:]},                              # head, then padding
    lambda t: {"a": "note " + "Q7" * 100 + t[:6], "b": t[6:]},                   # head in a long last word
    lambda t: {"a": t[:6] + "\u200b" * 300 + "\n" * 50, "b": t[6:]},
])
@pytest.mark.parametrize("token", [_token, _aws])
def test_a_token_split_over_siblings_is_found(make, token) -> None:
    assert holds_secret(make(token()))


@pytest.mark.parametrize("value", [
    {"rows": [{"title": "Deploy to the ASIA region", "state": "done"},
              {"title": "Pacific rollout 2026-12-20", "state": "queued"}]},
    {"commits": [{"sha": "3f2c8a1e5b7d4c9a8e210d4b6f9a7c35aa01bc2d", "msg": "fix: route"},
                 {"sha": "9e7f2a6d5c4b3a21ffee00112233445566778899", "msg": "feat: scan"}]},
    {"items": ["NAV-1234", "NAV-1235", "NAV-1236", "PR #42", "v0.2.59", "build 18"]},
    {"panes": [{"name": "開發指揮", "workspace": "/Users/dev/Agent-Team"},
               {"name": "審-小工具加密-0259", "workspace": "/Users/dev/Navide-Server"}]},
    {"values": [12, 13.5, 99, 100], "labels": ["Mon", "Tue", "Wed", "Thu"]},
    {"text": "Bearer authentication is configured in the settings page."},
    {"rows": [{"k": "task-runner", "v": "skipped"}, {"k": "sk", "v": "learn"}]},
    {"links": ["https://example.com/docs/widgets", "https://example.com/status/build"]},
    {"timeline": [{"at": 1734700000000 + i * 60000, "data": {"left": f"{60 - i} min"}} for i in range(24)]},
])
def test_ordinary_content_is_not_refused(value) -> None:
    assert not holds_secret(value)


def _bearer_value() -> str:
    return "eyJ" + "hbGciOi" + "Jl" * 6 + "Q7x" + "9Kp2"


@pytest.mark.parametrize("make", [
    lambda t: {"a": "Authorization: Bearer", "b": t},
    lambda t: {"a": "Bearer:", "b": t},
    lambda t: {"a": "Bearer " + t[:5], "b": t[5:]},
    lambda t: ["bearer", t[:8], t[8:]],
    lambda t: {"a": "x=Bearer", "b": t},
    lambda t: {"a": "x/Bearer", "b": t},
    lambda t: {"a": ".Bearer" + t[:4], "b": t[4:]},
    lambda t: {"a": "é Bearer", "b": t},
    lambda t: {"a": "認證Bearer", "b": t},
    lambda t: {"a": "éBearer" + t[:4], "b": t[4:]},
])
def test_a_bearer_token_after_its_word_is_found(make) -> None:
    assert holds_secret(make(_bearer_value()))


@pytest.mark.parametrize("value", [
    {"name": "Bearer authentication is required here", "pct": 0.1},
    {"a": "Bearer tokens expire", "b": "v2.10-Release"},
    {"a": "xBearer", "b": "Q7x9Kp2Q7x9Kp2Q7x9Kp2"},
])
def test_bearer_prose_beside_a_number_is_not_refused(value) -> None:
    assert not holds_secret(value)


def test_a_long_run_before_the_end_scans_in_linear_time() -> None:
    import time

    started = time.monotonic()
    holds_secret({"a": "x" * 200_000, "b": "y"})
    assert time.monotonic() - started < 2
