"""An idle pane's background work keeps it from the automatic reclaims (reclaim_guard).

The process trees below are the shapes measured or expected per platform; the
process table is faked, so every platform's tree runs on any host.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from agent_team_backend import auto_reclaim as ar
from agent_team_backend import reclaim_guard as rg
from agent_team_backend.osplat.spec import ProcInfo


class FakeTree:
    """`pid -> (ppid, command)`, served the way osplat.process_tree does."""

    def __init__(self, rows: dict[int, tuple[int, str]]) -> None:
        self.rows = rows
        self.snapshots = 0

    def snapshot(self) -> dict[int, ProcInfo]:
        self.snapshots += 1
        return {pid: ProcInfo(ppid, pid, f"s{pid}") for pid, (ppid, _cmd) in self.rows.items()}

    def command_of(self, pid: int) -> str | None:
        row = self.rows.get(pid)
        return row[1] if row else ""


HOOK = "/bin/sh -c # agent-team-hook kind=rewake\nPORT=; { read -r PORT < '/x/backend-port'; }"

MAC = {
    100: (1, "/Applications/Navide.app/Contents/Resources/bin/Navide Pane.app/Contents/MacOS/navide-pane /bin/zsh -ilc claude"),
    101: (100, "claude --dangerously-skip-permissions --mcp-config /x.json"),
    102: (101, HOOK),
    103: (102, "curl -s http://127.0.0.1:4000/hooks/claude/rewake"),
    104: (101, "caffeinate -i -t 300"),
    105: (101, "/opt/homebrew/bin/python3 -I /Users/u/tools/coms-energy-mcp/server.py"),
    106: (101, "/bin/zsh -c source /Users/u/.claude/shell-snapshots/snapshot-zsh-1.sh && eval 'node perf.js'"),
    107: (106, "node perf.js"),
    108: (107, "/Users/u/Library/Caches/ms-playwright/chrome-headless-shell --headless"),
}

LINUX = {
    200: (1, "/usr/bin/bash -ilc claude"),
    201: (200, "node /usr/lib/node_modules/@anthropic-ai/claude-code/cli.js"),
    202: (201, "npm exec @modelcontextprotocol/server-filesystem /home/u"),
    203: (202, "sh -c server-filesystem /home/u"),
    204: (201, "bash -c 'pnpm test:run' < /dev/null"),
    205: (204, "node vitest"),
}

WINDOWS = {
    300: (4, "C:\\Users\\u\\.local\\bin\\claude.exe --mcp-config C:\\x.json"),
    301: (300, '"C:\\Program Files\\Git\\bin\\bash.exe" -c -l "python record.py"'),
    302: (301, "python.exe record.py"),
    303: (300, "cmd.exe /c npx -y @upstash/context7-mcp"),
    304: (303, "node.exe C:\\npm\\context7\\index.js"),
    305: (300, "powershell.exe -NoProfile -Command # agent-team-hook kind=rewake"),
    # A Codex pane in the same table: node launcher -> native binary -> shell.
    400: (4, "node.exe C:\\npm\\@openai\\codex\\bin\\codex.js"),
    401: (400, "C:\\npm\\@openai\\codex\\vendor\\codex.exe"),
    402: (401, "pwsh.exe -Command pnpm test:run"),
}


def work_of(rows: dict[int, tuple[int, str]], root: int) -> list[int]:
    tree = FakeTree(rows)
    return sorted(rg.work_pids(root, tree.snapshot(), tree.command_of))


def test_macos_background_shell_and_its_children_are_work_resident_processes_are_not() -> None:
    assert work_of(MAC, 100) == [106, 107, 108]


def test_macos_idle_claude_pane_has_no_work() -> None:
    idle = {pid: row for pid, row in MAC.items() if pid < 106}
    assert work_of(idle, 100) == []


def test_linux_login_shell_above_the_cli_and_npx_mcp_server_are_not_work() -> None:
    assert work_of(LINUX, 200) == [204, 205]


def test_windows_git_bash_is_work_cmd_npx_mcp_and_the_hook_are_not() -> None:
    assert work_of(WINDOWS, 300) == [301, 302]


def test_codex_shell_below_its_native_binary_is_work() -> None:
    assert work_of(WINDOWS, 400) == [402]


@pytest.mark.parametrize(("rows", "root", "work", "alive"), [
    (MAC, 100, 3, 8), (LINUX, 200, 2, 5), (WINDOWS, 300, 2, 5),
])
def test_probe_counts_work_and_every_live_descendant(rows, root, work, alive) -> None:
    found = rg.probe([root], process_tree=FakeTree(rows))
    assert found["probe_ok"] is True
    assert (found["work_count"], found["alive_count"]) == (work, alive)
    assert {p["pid"] for p in found["work"]} <= {p["pid"] for p in found["alive"]}


def test_probe_without_a_process_table_or_root_has_no_answer() -> None:
    assert rg.probe([100], process_tree=FakeTree({}))["probe_ok"] is False
    assert rg.probe([999], process_tree=FakeTree(MAC))["probe_ok"] is False


def test_the_report_names_ten_processes_with_secrets_masked_and_long_lines_cut() -> None:
    token = "ghp_" + "a" * 36
    rows = {
        1: (0, "claude"),
        2: (1, f"/bin/zsh -c GITHUB_TOKEN={token} ./run.sh " + "x" * 400),
        **{10 + n: (2, f"node job{n}.js") for n in range(14)},
    }
    found = rg.probe([1], process_tree=FakeTree(rows))
    assert found["work_count"] == 15 and len(found["work"]) == rg.REPORT_LIMIT
    first = found["work"][0]["command"]
    assert token not in first
    assert len(first) <= rg.COMMAND_LIMIT + 1
    assert "(+5 more)" in rg.describe(found["work"], found["work_count"])


class FakeSession:
    def __init__(self, pid: int) -> None:
        self.proc = type("P", (), {"pid": pid})()


class FakeTerminals:
    def __init__(self, panes: dict[str, int]) -> None:
        self.panes = panes

    def live_session_ids_for_pane(self, pane_id: str) -> list[str]:
        return [pane_id] if pane_id in self.panes else []

    def get(self, sid: str) -> FakeSession | None:
        return FakeSession(self.panes[sid]) if sid in self.panes else None


def test_probe_pane_reads_the_panes_live_sessions() -> None:
    terminals = FakeTerminals({"p-mac": 100})
    assert rg.probe_pane("p-mac", terminals, process_tree=FakeTree(MAC))["work_count"] == 3
    assert rg.probe_pane("gone", terminals, process_tree=FakeTree(MAC))["probe_ok"] is False


def test_memory_auto_reclaim_skips_a_pane_with_live_work_and_records_it(monkeypatch) -> None:
    from agent_team_backend import app, error_ledger, osplat

    rows = {**MAC, **{pid: row for pid, row in WINDOWS.items() if pid in (400, 401)}}
    tree = FakeTree(rows)
    monkeypatch.setattr(osplat, "process_tree", tree)
    monkeypatch.setattr(app, "_TERMINALS", FakeTerminals({"busy": 100, "idle": 400}))
    recorded: list[tuple[Any, ...]] = []
    monkeypatch.setattr(error_ledger, "record", lambda *a, **kw: recorded.append((a, kw)))

    held = asyncio.run(ar.panes_with_live_work(["busy", "idle"]))

    assert held == {"busy"}
    assert tree.snapshots == 1  # one table read for every pane
    (args, kw), = recorded
    assert args[2] == "reclaim.deferred" and kw == {"pane_id": "busy"}
    assert "node perf.js" in args[3]


def test_a_pane_held_by_live_work_is_passed_over_for_the_next_oldest() -> None:
    class FakeWindows:
        def __init__(self, rows: list[dict[str, Any]]) -> None:
            self.rows = rows
            self.reclaims: list[tuple[Any, list[str], str]] = []

        async def candidates(self, idle_minutes: int) -> list[dict[str, Any]]:
            return [dict(r) for r in self.rows]

        async def reclaim(self, window: Any, pane_ids: list[str], idle_minutes: int, reason: str) -> list[str]:
            self.reclaims.append((window, list(pane_ids), reason))
            self.rows = [r for r in self.rows if r["paneId"] not in pane_ids]
            return pane_ids

        async def any_window(self) -> Any:
            return None

    def row(pane_id: str, touched: float) -> dict[str, Any]:
        return {"paneId": pane_id, "name": pane_id, "lastTouchedAt": touched, "window": "w1"}

    asked: list[list[str]] = []

    async def live_work(ids: list[str]) -> set[str]:
        asked.append(list(ids))
        return {"old"}

    async def none() -> set[str]:
        return set()

    windows = FakeWindows([row("old", 1.0), row("mid", 2.0), row("new", 3.0)])
    r = ar.AutoReclaimer(windows, settings=lambda: {}, live_count=lambda: 0, scheduled=none, live_work=live_work)
    asyncio.run(r.run(1, ar.REASON_PRESSURE, 10))

    assert [ids for _w, ids, _r in windows.reclaims] == [["mid"]]
    assert asked == [["old", "mid", "new"]]
    # Next round it is asked about again, not forgotten.
    asyncio.run(r.run(1, ar.REASON_PRESSURE, 10))
    assert asked[-1] == ["old", "new"]
