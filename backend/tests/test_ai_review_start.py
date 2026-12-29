"""ai.review.start: what the pane is told when the changes could not all be read."""

from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import app, git_read_settings, git_service, review_service
from agent_team_backend.channels import notices
from agent_team_backend.guard import runtime as guard_runtime


class FakeWebSocket:
    async def send_text(self, text: str) -> None:
        pass

    async def send_json(self, message: dict[str, Any]) -> None:
        pass


def _answer(verdict: str = "approve") -> str:
    return '```json\n{"summary":"Fine.","findings":[],"verdict":"%s"}\n```' % verdict


async def _review(monkeypatch: pytest.MonkeyPatch, diff: dict[str, Any] | None, verdict: str = "approve", **payload: str) -> tuple[list[dict[str, Any]], list[str]]:
    """The events sent, without the ids, and the diffs handed to the review.
    With no *diff* the real one is read."""
    sent: list[dict[str, Any]] = []
    asked: list[str] = []

    async def nothing(*_: Any) -> None:
        return None

    async def broadcast(event: dict[str, Any], *_: Any, **__: Any) -> None:
        sent.append({"type": event["type"], **{k: v for k, v in event["payload"].items() if k != "review_id"}})

    async def diff_branches(*_: str) -> dict[str, Any]:
        return diff

    async def stream_review(text: str, **_: Any) -> Any:
        asked.append(text)
        if text:
            yield _answer(verdict)
        else:
            async for chunk in real(text):
                yield chunk

    real = review_service.stream_review
    monkeypatch.setattr(app, "_ensure_fresh_path_for_spawn", nothing)
    monkeypatch.setattr(app, "broadcast", broadcast)
    if diff is not None:
        monkeypatch.setattr(app.git_service, "diff_branches", diff_branches)
    monkeypatch.setattr(review_service, "stream_review", stream_review)
    monkeypatch.setattr(app.ui_settings_store, "get", lambda: {"agent-team:language": "en-US"})
    session = app.Session(FakeWebSocket())  # type: ignore[arg-type]
    await app.handle_message(session, {"id": "m1", "type": "ai.review.start", "payload": {"workspace_path": "/x", **payload}})
    await asyncio.gather(*session._review_tasks)
    return sent, asked


def _result(summary: str, verdict: str = "approve") -> list[dict[str, Any]]:
    return [
        {"type": "ai.review.result", "result": {"summary": summary, "verdict": verdict, "findings": []}},
        {"type": "ai.review.end"},
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [{"mode": "working"}, {"mode": "branch", "base": "main", "compare": "other"}])
async def test_everything_read(monkeypatch: pytest.MonkeyPatch, payload: dict[str, str]) -> None:
    sent, asked = await _review(monkeypatch, {"ok": True, "diff": "+a", "truncated": False}, **payload)
    assert (sent, asked) == (_result("Fine."), ["+a"])


@pytest.mark.asyncio
async def test_nothing_changed(monkeypatch: pytest.MonkeyPatch) -> None:
    sent, _ = await _review(monkeypatch, {"ok": True, "diff": "", "truncated": False})
    assert sent == _result("No changes to review.")


FILES, INNER = {"left_out": ["b", "c"]}, {"not_looked": ["sub"]}


@pytest.mark.asyncio
@pytest.mark.parametrize("setting, not_seen, said, told, verdict", [
    # Files a partial clone does not have: as LEFT_OUT_VERDICT says.
    ("request_changes", FILES, "approve", "review_part_request_changes", "request_changes"),
    ("request_changes", FILES, "approve_with_comments", "review_part_request_changes", "request_changes"),
    ("approve_with_comments", FILES, "approve", "review_part_approve_with_comments", "approve_with_comments"),
    ("approve", FILES, "approve", "review_part_approve", "approve"),
    ("approve", FILES, "approve_with_comments", "review_part_approve", "approve_with_comments"),
    # A repository inside that was not looked into: never approved, whatever it says.
    *((setting, not_seen, said, "review_part_request_changes", "request_changes")
      for setting in ("request_changes", "approve_with_comments", "approve")
      for not_seen in (INNER, {**FILES, **INNER}) for said in ("approve", "approve_with_comments")),
    # The review found something itself: not "it does not mean the code has a problem".
    *((setting, not_seen, "request_changes", "review_part", "request_changes")
      for setting in ("request_changes", "approve_with_comments", "approve") for not_seen in (FILES, INNER)),
])
async def test_only_a_part_was_read(
    monkeypatch: pytest.MonkeyPatch, setting: str, not_seen: dict[str, list[str]], said: str, told: str, verdict: str
) -> None:
    monkeypatch.setattr(review_service, "LEFT_OUT_VERDICT", setting)
    sent, asked = await _review(monkeypatch, {"ok": True, "diff": "+a", "truncated": False, **not_seen}, said)
    names = ", ".join([*(f"{name}/" for name in not_seen.get("not_looked", [])), *not_seen.get("left_out", [])])
    assert (sent, asked) == (_result(notices.text("en-US", told, names=names) + "\nFine.", verdict), ["+a"])


def test_an_approval_of_a_part_becomes_a_request_for_changes() -> None:
    assert review_service.LEFT_OUT_VERDICT == "request_changes"


@pytest.mark.asyncio
async def test_changes_beside_an_inner_repository_that_is_not_looked_into(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The whole way, with changes both outside and inside."""
    def git(cwd: Path, *args: str) -> None:
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=cwd, check=True, capture_output=True)

    monkeypatch.setattr(guard_runtime, "master_cached", lambda: True)
    for folder in (tmp_path, tmp_path / "sub"):
        folder.mkdir(exist_ok=True)
        git(folder, "init", "-q", "-b", "main")
        (folder / "a.txt").write_text("one\n", encoding="utf-8")
        git(folder, "add", "a.txt")
        git(folder, "commit", "-q", "-m", "first")
    git(tmp_path, "add", "sub")
    git(tmp_path, "commit", "-q", "-m", "sub")
    git(tmp_path / "sub", "config", "filter.x.clean", "x")
    (tmp_path / "sub" / "a.txt").write_text("inside\n", encoding="utf-8")
    nothing_seen = await git_service.diff_branches(str(tmp_path), "", "")
    sent, asked = await _review(monkeypatch, nothing_seen)
    assert (sent, asked) == ([{"type": "ai.review.error", "message": notices.text("en-US", "inner_all_not_looked", names="sub")}], [])
    (tmp_path / "a.txt").write_text("outside\n", encoding="utf-8")
    monkeypatch.undo()
    monkeypatch.setattr(guard_runtime, "master_cached", lambda: True)
    sent, asked = await _review(monkeypatch, await git_service.diff_branches(str(tmp_path), "", ""))
    assert sent == _result(notices.text("en-US", "review_part_request_changes", names="sub/") + "\nFine.", "request_changes")
    assert "+outside" in asked[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("diff, message", [
    ({"ok": True, "diff": "", "truncated": False, "left_out": ["b", "c"]}, notices.text("en-US", "diff_all_left_out", n=2)),
    ({"ok": True, "diff": "", "truncated": False, **INNER}, notices.text("en-US", "inner_all_not_looked", names="sub")),
    ({"ok": True, "diff": "", "truncated": False, **FILES, **INNER},
     notices.text("en-US", "diff_all_left_out", n=2) + "\n" + notices.text("en-US", "inner_not_looked", names="sub")),
    ({"ok": False, "diff": "", "error": "what Git said"}, notices.text("en-US", "review_unavailable")),
])
async def test_nothing_read_is_not_a_review(monkeypatch: pytest.MonkeyPatch, diff: dict[str, Any], message: str) -> None:
    sent, asked = await _review(monkeypatch, diff)
    assert (sent, asked) == ([{"type": "ai.review.error", "message": message}], [])


@pytest.mark.asyncio
@pytest.mark.parametrize("guard", [True, False])
@pytest.mark.parametrize("payload", [{"mode": "working"}, {"mode": "branch", "base": "main"}])
async def test_every_step_of_reading_the_changes_is_the_reviews(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, payload: dict[str, str], guard: bool,
) -> None:
    """Also the steps taken only because a file is missing from a partial clone."""
    def git(*args: str) -> str:
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                              cwd=tmp_path, check=True, capture_output=True, text=True).stdout

    git("init", "-q", "-b", "main")
    for name in ("a.txt", "b.txt"):
        (tmp_path / name).write_text(f"{name}\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-q", "-m", "first")
    git("switch", "-q", "-c", "other")
    for name in ("a.txt", "b.txt"):
        (tmp_path / name).write_text(f"new {name}\n", encoding="utf-8")
    if payload["mode"] == "branch":
        git("commit", "-q", "-a", "-m", "second")
    missing = git("rev-parse", "main:a.txt").strip()
    (tmp_path / ".git" / "objects" / missing[:2] / missing[2:]).unlink()

    steps: list[tuple[str, bool]] = []
    real = git_read_settings.on

    def on() -> bool:
        steps.append((sys._getframe(1).f_code.co_name, git_read_settings._for_a_review.get()))
        return real()

    monkeypatch.setattr(guard_runtime, "master_cached", lambda: guard)
    monkeypatch.setattr(git_read_settings, "on", on)
    _, asked = await _review(monkeypatch, None, workspace_path=str(tmp_path), **payload)
    assert {marked for _, marked in steps} == {guard}
    assert {"for_reading", "without_missing"} <= {step for step, _ in steps}
    assert ("reading_env" in {step for step, _ in steps}) or not guard
    if guard:
        assert "+new b.txt" in asked[0] and "a.txt" not in asked[0]
    assert git_read_settings._for_a_review.get() is False
