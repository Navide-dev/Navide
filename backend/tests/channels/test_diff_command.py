"""/diff in a chat: the uncommitted changes in the folder the bound pane runs in (its
terminal's cwd, a worktree say), redacted; a long one as its head plus diff.txt."""

from __future__ import annotations

import subprocess
from pathlib import Path

from agent_team_backend.channels import manager as mgr_mod
from agent_team_backend.channels import redact
from agent_team_backend.channels.telegram import BOT_COMMANDS

from .test_manager import Env, env, fast_timers  # noqa: F401 — pytest fixtures


def _repo(path: Path) -> Path:
    path.mkdir()
    for args in (["init", "-q"], ["config", "user.email", "t@example.invalid"], ["config", "user.name", "t"]):
        subprocess.run(["git", *args], cwd=path, check=True)
    (path / "a.txt").write_text("one\n")
    subprocess.run(["git", "add", "a.txt"], cwd=path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=path, check=True)
    return path


async def test_diff_shows_the_panes_own_folder_not_its_workspace(env: Env, tmp_path) -> None:
    workspace, worktree = _repo(tmp_path / "ws"), _repo(tmp_path / "wt")
    (workspace / "a.txt").write_text("workspace change\n")
    (worktree / "a.txt").write_text("worktree change\n")
    env.m._seams.pane_workspace = lambda pane_id: str(workspace)  # noqa: SLF001
    env.m._seams.pane_cwd = lambda pane_id: str(worktree)  # noqa: SLF001
    await env.inbound("/diff")
    text = env.tg.sent[-1][1]
    assert "+worktree change" in text and "workspace change" not in text and "1 個檔案" in text
    assert env.fake.delivered == []


async def test_diff_without_a_cwd_uses_the_workspace_and_says_when_clean(env: Env, tmp_path) -> None:
    workspace = _repo(tmp_path / "ws")
    env.m._seams.pane_workspace = lambda pane_id: str(workspace)  # noqa: SLF001
    await env.inbound("/diff")
    assert "沒有尚未提交的變更" in env.tg.sent[-1][1]
    env.m._seams.pane_workspace = lambda pane_id: str(tmp_path)  # noqa: SLF001 — not a repository
    await env.inbound("/diff")
    assert "讀不到" in env.tg.sent[-1][1]


async def test_a_long_diff_goes_as_its_head_and_a_redacted_file(env: Env, tmp_path, monkeypatch) -> None:
    files: list[tuple[str, bytes]] = []

    async def send_file(loc, fh, filename, caption=None):
        files.append((filename, fh.read()))
        return ["f"]

    env.tg.send_file = send_file  # type: ignore[attr-defined]
    secret = "sk-" + "b" * 40
    monkeypatch.setattr(redact, "redact_outgoing", lambda text: text.replace(secret, "[redacted]"))
    workspace = _repo(tmp_path / "ws")
    (workspace / "a.txt").write_text("".join(f"line {i}\n" for i in range(2000)) + secret + "\n")
    env.m._seams.pane_workspace = lambda pane_id: str(workspace)  # noqa: SLF001
    await env.inbound("/diff")
    await env.m.wait_idle()
    assert files and files[0][0] == "diff.txt"
    body = files[0][1].decode()
    assert "+line 1999" in body and "[redacted]" in body and secret not in body
    assert "完整內容在附件" in "".join(t for _, t in env.tg.sent[-2:])
    assert all(len(t) <= mgr_mod.DIFF_TEXT_MAX + 200 for _, t in env.tg.sent[-1:])


def test_the_command_is_in_the_bot_menu() -> None:
    assert any(c["command"] == "diff" for c in BOT_COMMANDS)
