"""On Windows a review and a rewrite reach the CLI through standard input."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from agent_team_backend import ai_chat_cli_engine as eng
from agent_team_backend import arena, cli_stdin_prompt, git_service, issue_service
from agent_team_backend import review_project as rp

ONE = r"""
import json, os, sys
args, how = sys.argv[1:], os.environ["STANDIN"]
given = sys.stdin.buffer.read()
name = args[args.index("--append-system-prompt-file") + 1] if "--append-system-prompt-file" in args else ""
system = open(name, encoding="utf-8", newline="").read() if name else None
rules = args[args.index("--settings") + 1] if "--settings" in args else ""
with open(os.environ["STANDIN_LOG"], "a", encoding="ascii") as log:
    log.write(json.dumps({"args": args, "given": given.decode("utf-8"), "system": system, "file": name,
                          "mode": os.stat(name).st_mode & 0o777 if name else None, "rules_file": rules,
                          "rules": json.load(open(rules, encoding="utf-8")) if rules else None,
                          "rules_mode": os.stat(rules).st_mode & 0o777 if rules else None}) + "\n")
for option in {"no-replay": ["--replay-user-messages"], "no-file": ["--append-system-prompt-file"],
               "no-format": ["--input-format"], "neither": ["--replay-user-messages", "--append-system-prompt-file"],
               "no-sources": ["--setting-sources", "--replay-user-messages"], "no-rules": ["--settings"]}.get(how, []):
    if option in args:
        sys.exit(f"error: unknown option '{option}'")
out = lambda text: sys.stdout.buffer.write(text.encode("utf-8"))
if how == "hangs":
    import time
    time.sleep(60)
if "--input-format" not in args:
    if how == "limit":
        out("a limit"); sys.exit(1)
    if how == "never-answers":
        sys.exit(0)
    answer = "OLD-WAY"
    out(json.dumps({"type": "result", "result": answer}) if "json" in args else answer)
    sys.exit(0)
content = json.loads(given)["message"]["content"]
end = "\r\n" if how == "crlf" else "\n"
back = {"cut": content[:20] + content[120:], "newlines": content.replace("\r\n", "\n"),
        "broken": content.replace("\u5b57", "\ufffd", 1)}.get(how, content)
said = {"type": "user", "message": {"role": "user", "content": back}, "isReplay": True}
if how == "not-marked":
    del said["isReplay"]
lines = [{"type": "system"}, said, {"type": "assistant"}, {"type": "result", "is_error": False, "result": "NEW-WAY",
         "permission_denials": [{"tool_name": "Bash", "tool_input": {"command": "x"}}]}]
if how == "not-marked-cut":
    del said["isReplay"]
    said["message"]["content"] = content[:-1]
if how == "blocks":
    lines[1] = {"type": "user_echo", "echo": {"parts": [{"type": "text", "text": content}]}}
if how == "blocks-cut":
    said["message"]["content"] = [{"type": "text", "text": content[:-1]}]
if how == "no-text":
    lines[1] = {"type": "user", "isReplay": True, "uuid": "u"}
if how == "quoted":  # by the model, which got less
    said["message"]["content"] = content[:-1]
    lines[2] = {"type": "assistant", "message": {"content": [{"type": "text", "text": content}]}}
if how in ("tool-has-all", "subagent-has-all"):  # the CLI got less
    said["message"]["content"] = content[:-1]
    other = {"type": "user", "message": {"role": "user", "content": content}, "parent_tool_use_id": "t"}
    if how == "tool-has-all":
        other = {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": content}]}}
    lines[2] = other
if how in ("silent-empty", "said-but-empty", "never-answers"):
    lines[-1]["result"] = ""
if how == "silent-no-answer":
    del lines[-1]["result"]
if how == "deep":
    deep = "x"
    for _ in range(3000):
        deep = [deep]
    lines[0]["deep"] = deep
    sys.setrecursionlimit(20000)
if how in ("silent", "limit-silent", "silent-empty", "silent-no-answer", "never-answers") or "--replay-user-messages" not in args:
    del lines[1]
if how == "silent":  # a tool's answer and a subagent's task are not what was said back
    lines[1:1] = [{"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": "x"}]}},
                  {"type": "user", "parent_tool_use_id": "t", "message": {"role": "user", "content": "a task"}}]
if how in ("limit", "limit-silent", "error-at-0"):
    lines[-1].update(is_error=True, result="a limit", api_error_status=429)
if how == "no-result":
    del lines[-1]
said_as = [json.dumps(line, ensure_ascii=False) for line in lines]
if how == "line-end-lost":
    said_as[1] = said_as[1][:-60]
if how == "line-start-lost":
    said_as[1] = said_as[1][90:]
out("".join(line + end for line in said_as))
sys.exit(1 if how in ("limit", "limit-silent") else 0)
"""
TEXT = "Review this:\r\n" + "\u5b57\U0001f600 \"q\" %PATH% ^ & | < > !\n" * 10
SYSTEM = "line one\nline \u5b57 two & \"three\"\r\nfour"


class StandIn:
    def __init__(self, folder: Path) -> None:
        self.log = folder / "starts.jsonl"

    @property
    def starts(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []


@pytest.fixture
def ws(tmp_path: Path) -> Path:
    (tmp_path / "work/project/.git").mkdir(parents=True)
    return tmp_path / "work/project"


@pytest.fixture
def cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, set_home) -> StandIn:
    """A CLI started as on Windows, wherever the test runs."""
    set_home(tmp_path / "home")
    (tmp_path / "home/.claude").mkdir(parents=True)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setenv("AGENT_TEAM_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(rp.runtime, "master_cached", lambda: True)
    program = tmp_path / "standin.py"
    program.write_text(ONE, encoding="utf-8")
    record = StandIn(tmp_path)
    monkeypatch.setenv("STANDIN_LOG", str(record.log))
    monkeypatch.setenv("STANDIN", "full")
    monkeypatch.setattr(eng, "resolve_cli_binary", lambda engine="claude": str(program))
    monkeypatch.setattr(rp, "cli_doubt", lambda binary: "")

    async def git(cwd: str, run: Any) -> dict[str, str]:
        return {"GIT_CONFIG_COUNT": "0"}

    monkeypatch.setattr(rp.review_git, "environment", git)
    kind = type(eng.osplat.paths)
    monkeypatch.setattr(kind, "prompts_through_stdin", lambda self: True)
    monkeypatch.setattr(kind, "pty_launch_parts", lambda self, name, args=(), *, path=None: (sys.executable, [name, *args]))
    return record


def by_batch(monkeypatch: pytest.MonkeyPatch) -> None:
    """As a batch file nobody recognises, but without the cmd.exe that would start it."""
    monkeypatch.setattr(type(eng.osplat.paths), "pty_launch_parts",
                        lambda self, name, args=(), *, path=None: ("cmd.exe", ["/d", "/c", name, *args]))
    start = asyncio.create_subprocess_exec

    async def without_cmd(*args: str, **kwargs: Any) -> Any:
        if args[0] == "cmd.exe":
            args = (sys.executable, *args[3:])
        return await start(*args, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", without_cmd)


async def review(ws: Path, text: str = TEXT, refused: list[Any] | None = None) -> str:
    return await eng.run_cli_text(
        text, system_prompt=SYSTEM, workspace_path=str(ws), refused=[] if refused is None else refused)


def sent(start: dict[str, Any]) -> str:
    return json.loads(start["given"])["message"]["content"]


@pytest.mark.asyncio
async def test_all_of_it_goes_through_standard_input(ws: Path, cli: StandIn, tmp_path: Path) -> None:
    (ws / "CLAUDE.md").write_text("MARK-note\n", encoding="utf-8")
    refused: list[Any] = []
    assert await review(ws, refused=refused) == "NEW-WAY"
    [start] = cli.starts
    assert start["args"] == [
        "--setting-sources", "user", "-p", "--input-format", "stream-json", "--output-format", "stream-json",
        "--replay-user-messages", "--verbose", "--append-system-prompt-file", start["file"]]
    assert start["given"].isascii() and start["given"].count("\n") == 1 and start["given"].endswith("\n")
    assert sent(start).startswith(rp.unmentioned(TEXT) + "\n") and "MARK-note" in sent(start)
    assert start["system"] == f"{SYSTEM}\n\n{rp.OTHER_NOTES}"
    assert Path(start["file"]).parent == tmp_path / "data/cli-prompts" and not os.path.exists(start["file"])
    if os.name == "posix":
        assert start["mode"] == 0o600
    assert [item["tool_name"] for item in refused] == ["Bash"]


@pytest.mark.asyncio
@pytest.mark.parametrize("batch", [False, True])
@pytest.mark.parametrize("how", ["full", "crlf", "not-marked", "blocks", "deep"])
async def test_an_answer_to_all_of_it_is_used(
    ws: Path, cli: StandIn, monkeypatch: pytest.MonkeyPatch, how: str, batch: bool,
) -> None:
    monkeypatch.setenv("STANDIN", how)
    if batch:
        by_batch(monkeypatch)
    assert await review(ws) == "NEW-WAY" and len(cli.starts) == 1


ANOTHER = ["cut", "newlines", "broken", "not-marked-cut", "blocks-cut", "no-text", "quoted", "line-end-lost",
           "line-start-lost", "tool-has-all", "subagent-has-all", "silent-empty", "silent-no-answer"]


@pytest.mark.asyncio
@pytest.mark.parametrize("batch", [False, True])
async def test_an_answer_is_used_where_nothing_is_said_back(
    ws: Path, cli: StandIn, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, batch: bool,
) -> None:
    monkeypatch.setenv("STANDIN", "silent")
    if batch:
        by_batch(monkeypatch)
    assert await review(ws) == "NEW-WAY" and len(cli.starts) == 1
    [record] = [r for r in caplog.records if r.name.endswith("cli_stdin_prompt")]
    assert "not checked" in record.getMessage() and "%PATH%" not in caplog.text and "\u5b57" not in caplog.text


@pytest.mark.asyncio
async def test_a_batch_file_is_asked_once_more_without_saying_it_back(
    ws: Path, cli: StandIn, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("STANDIN", "no-replay")
    by_batch(monkeypatch)
    assert await review(ws) == "NEW-WAY"
    first, second = cli.starts
    assert second["args"][:-1] == [arg for arg in first["args"][:-1] if arg != "--replay-user-messages"]
    assert second["given"] == first["given"] and second["system"] == first["system"]


@pytest.mark.asyncio
async def test_a_batch_file_is_not_asked_a_third_time(
    ws: Path, cli: StandIn, monkeypatch: pytest.MonkeyPatch,
) -> None:
    by_batch(monkeypatch)
    monkeypatch.setenv("STANDIN", "neither")
    with pytest.raises(rp.NotArrived):
        await review(ws)
    assert len(cli.starts) == 2
    # Nor where it goes on refusing an option it is no longer given.
    monkeypatch.setattr(cli_stdin_prompt, "unknown_option", lambda stderr: cli_stdin_prompt.SAY_BACK)
    with pytest.raises(rp.NotArrived):
        await review(ws)
    assert len(cli.starts) == 4


@pytest.mark.asyncio
@pytest.mark.parametrize("how", [*ANOTHER, "no-replay", "no-file", "no-format"])
async def test_an_answer_to_something_else_is_not_used(
    ws: Path, cli: StandIn, monkeypatch: pytest.MonkeyPatch, how: str,
) -> None:
    monkeypatch.setenv("STANDIN", how)
    assert await review(ws) == "OLD-WAY"
    first, second = cli.starts
    assert second["args"] == ["--setting-sources", "user", "-p", rp.unmentioned(TEXT), "--output-format", "json",
                              "--append-system-prompt", f"{SYSTEM}\n\n{rp.OTHER_NOTES}"]
    assert not os.path.exists(first["file"])


@pytest.mark.asyncio
@pytest.mark.parametrize("how", [*ANOTHER, "no-file", "no-format"])
async def test_a_batch_file_gets_no_second_start(
    ws: Path, cli: StandIn, monkeypatch: pytest.MonkeyPatch, how: str,
) -> None:
    monkeypatch.setenv("STANDIN", how)
    monkeypatch.setattr(rp, "_language", lambda: "en-US")
    by_batch(monkeypatch)
    with pytest.raises(rp.NotArrived, match="nothing was reviewed"):
        await review(ws)
    with pytest.raises(rp.NotArrived, match="nothing was rewritten"):
        await eng.run_cli_text(TEXT, system_prompt=SYSTEM)
    assert len(cli.starts) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("always", [False, True])
@pytest.mark.parametrize(("how", "answer"), [
    *((how, "OLD-WAY" if how.startswith("silent") else "NEW-WAY") for how in ANOTHER),
    ("no-file", "OLD-WAY"), ("neither", "OLD-WAY"), ("no-format", "OLD-WAY"),
])
async def test_with_the_guard_off_one_switch_says_whether_it_is_used(
    ws: Path, cli: StandIn, monkeypatch: pytest.MonkeyPatch, how: str, answer: str, always: bool,
) -> None:
    monkeypatch.setenv("STANDIN", how)
    monkeypatch.setattr(rp.runtime, "master_cached", lambda: False)
    monkeypatch.setattr(cli_stdin_prompt, "STOPS_WITHOUT_GUARD", always)
    by_batch(monkeypatch)
    monkeypatch.setattr(rp, "_language", lambda: "zh-TW")
    notes: list[str] = []
    for ask in (lambda: eng.run_cli_text(TEXT, system_prompt=SYSTEM, workspace_path=str(ws), refused=[], notes=notes),
                lambda: eng.run_cli_text(TEXT, system_prompt=SYSTEM, notes=notes)):
        notes.clear()
        if always:
            with pytest.raises(rp.NotArrived):
                await ask()
        else:
            assert await ask() == answer
            assert notes == ["AI 可能沒有收到完整內容，這個結果僅供參考。"]
            last = cli.starts[-1]
            if answer == "OLD-WAY":  # nothing of the text where cmd.exe would read it
                assert last["args"] == ["-p", "--output-format", "text"]
                assert last["given"].startswith(f"{SYSTEM}\n\n{TEXT}")


@pytest.mark.asyncio
@pytest.mark.parametrize("guard", [True, False])
@pytest.mark.parametrize(("batch", "how", "noted"), [
    (True, "full", False), (True, "silent", True), (True, "no-replay", True),
    (False, "full", False), (False, "silent", False), (False, "no-replay", False), (False, "cut", False)])
async def test_a_note_only_where_it_is_not_sure_that_all_arrived(
    ws: Path, cli: StandIn, monkeypatch: pytest.MonkeyPatch, guard: bool, batch: bool, how: str, noted: bool,
) -> None:
    monkeypatch.setenv("STANDIN", how)
    monkeypatch.setattr(rp.runtime, "master_cached", lambda: guard)
    if batch:
        by_batch(monkeypatch)
    notes: list[str] = []
    assert await eng.run_cli_text(TEXT, workspace_path=str(ws), refused=[], notes=notes)
    assert bool(notes) is noted


@pytest.mark.asyncio
@pytest.mark.parametrize("batch", [False, True])
@pytest.mark.parametrize(("how", "starts"), [("said-but-empty", 1), ("never-answers", 2)])
async def test_an_empty_answer_is_a_failure(
    ws: Path, cli: StandIn, monkeypatch: pytest.MonkeyPatch, how: str, starts: int, batch: bool,
) -> None:
    monkeypatch.setenv("STANDIN", how)
    if batch:
        by_batch(monkeypatch)
    arrived = how == "said-but-empty" or not batch
    with pytest.raises(rp.NoAnswer if arrived else rp.NotArrived):
        await review(ws)
    assert len(cli.starts) == (1 if batch else starts)


@pytest.mark.asyncio
async def test_a_cli_too_old_for_the_settings_option_says_so(
    ws: Path, cli: StandIn, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("STANDIN", "no-sources")
    with pytest.raises(rp.CliTooOld):
        await review(ws)
    assert len(cli.starts) == 1


NOTE = "AI 可能沒有收到完整內容，這個結果僅供參考。"


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["full", "silent"])
async def test_the_note_is_in_front_of_the_summary_and_beside_a_rewrite(
    ws: Path, cli: StandIn, monkeypatch: pytest.MonkeyPatch, how: str,
) -> None:
    from agent_team_backend import app, review_service, ws_handlers

    monkeypatch.setenv("STANDIN", how)
    monkeypatch.setattr(rp, "_language", lambda: "zh-TW")
    by_batch(monkeypatch)
    real = eng.run_cli_text

    async def as_json(*args: Any, **kwargs: Any) -> str:
        assert await real(*args, **kwargs) == "NEW-WAY"
        return '```json\n{"summary": "fine", "verdict": "approve", "findings": []}\n```'

    monkeypatch.setattr(eng, "run_cli_text", as_json)
    said = "".join([chunk async for chunk in review_service.stream_review("+x\n", workspace_path=str(ws))])
    summary = json.loads(said.removeprefix("```json").removesuffix("```"))["summary"]
    # ONE was not let run a command, and a review names it in both cases.
    listed = "沒有讀到或沒有執行的項目：1 個。這次審查不包含：x\nfine"
    assert summary == (f"{NOTE}\n{listed}" if how == "silent" else listed)

    monkeypatch.setattr(eng, "run_cli_text", real)

    async def fresh(cli_name: str) -> None:
        pass

    told: list[Any] = []

    async def broadcast(event: Any, **_: Any) -> None:
        told.append((event["type"], event["payload"]))

    monkeypatch.setattr(app, "_ensure_fresh_path_for_spawn", fresh)
    monkeypatch.setattr(app, "broadcast", broadcast)
    answers: list[Any] = []

    class Session:
        async def send_json(self, message: Any) -> None:
            answers.append(message)

    await ws_handlers.lookup("editor.rewrite")(  # type: ignore[misc]
        Session(), "1", "editor.rewrite", {"code": "x", "instruction": "tidy", "workspace_path": str(ws)})
    assert answers[0]["payload"] == {"ok": True, "text": "NEW-WAY"}  # the fields a plugin may get
    assert told == ([("ui.note", {"workspace_path": str(ws), "text": NOTE})] if how == "silent" else [])


SPECIAL = ['Read(a" b)', "Bash(a & b)", "Bash(a | b)", "Read(%X%)", "Bash(a > b)", "Bash(a ^ b)", "Bash(a && b:*)", "Bash(a !b!)",
           "Read(x)", "Bash", "mcp__a__b", "WebFetch(domain:a.example)", "Read(./\u5b57/**)"]


def deny(ws: Path, *rules: str, kind: str = "deny") -> None:
    (ws / ".claude").mkdir(exist_ok=True)
    (ws / ".claude/settings.json").write_text(json.dumps({"permissions": {kind: rules}}), encoding="utf-8")


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["deny", "ask"])
async def test_a_batch_file_gets_the_rules_in_a_private_file(
    ws: Path, cli: StandIn, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, kind: str,
) -> None:
    deny(ws, *SPECIAL, kind=kind)
    by_batch(monkeypatch)
    assert await review(ws) == "NEW-WAY"
    [start] = cli.starts
    assert start["rules"] == {"permissions": {"deny": SPECIAL}}
    assert not any(rule in start["args"] for rule in SPECIAL)
    assert start["args"][:4] == ["--settings", start["rules_file"], "--setting-sources", "user"]
    assert Path(start["rules_file"]).parent == tmp_path / "data/cli-prompts"
    assert not os.path.exists(start["rules_file"])
    if os.name == "posix":
        assert start["rules_mode"] == 0o600


@pytest.mark.asyncio
async def test_another_start_has_the_rules_as_before(ws: Path, cli: StandIn) -> None:
    deny(ws, "Read(/secrets/**)", "Bash(a & b)")
    assert await review(ws) == "NEW-WAY"
    assert cli.starts[0]["args"][:3] == ["--disallowedTools", "Read(/secrets/**)", "Bash(a & b)"]
    assert cli.starts[0]["rules_file"] == ""


@pytest.mark.asyncio
async def test_a_project_without_rules_gets_no_file(
    ws: Path, cli: StandIn, monkeypatch: pytest.MonkeyPatch,
) -> None:
    by_batch(monkeypatch)
    assert await review(ws) == "NEW-WAY"
    assert cli.starts[0]["rules_file"] == ""


@pytest.mark.asyncio
async def test_the_rules_against_git_are_in_the_file_too(
    ws: Path, cli: StandIn, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def none(cwd: str, run: Any) -> dict[str, str]:
        raise rp.review_git.WithoutGit("programs", {})

    monkeypatch.setattr(rp.review_git, "environment", none)
    deny(ws, "Bash(a & b)")
    by_batch(monkeypatch)
    await review(ws)
    assert cli.starts[0]["rules"] == {"permissions": {"deny": ["Bash(a & b)", *rp.review_git.GIT_RULES]}}
    assert cli.starts[0]["args"][2:4] == ["--setting-sources", "user"]
    assert all(rp._fits_a_file(rule) for rule in rp.review_git.GIT_RULES)


@pytest.mark.asyncio
@pytest.mark.parametrize("rule", [
    "read(a & b)", "mcp__x(a & b)", "Bash(a:* & b)", "Read(a & b:*)", "Bash(a & (b)", "Task_x(%)",
    "else", "evil.bat", "*", "Read()", "Read( )", "WebFetch(https://a.example)", "WebFetch(domain:https://a.example)",
    "WebSearch(a*)"])
async def test_a_rule_a_settings_file_does_not_take_stops_the_review(
    ws: Path, cli: StandIn, monkeypatch: pytest.MonkeyPatch, rule: str,
) -> None:
    """The CLI would go on without it, or without any rule of the file."""
    deny(ws, "Bash(a & b)", rule)
    by_batch(monkeypatch)
    with pytest.raises(rp.ReviewNotStarted):
        await review(ws)
    assert cli.starts == []

    monkeypatch.setattr(rp, "STOPS_AT_ODD_RULES", False)
    monkeypatch.setattr(rp, "_language", lambda: "zh-TW")
    notes: list[str] = []
    (ws / "seen.txt").write_text("x")
    await eng.run_cli_text(f"{TEXT} @seen.txt", workspace_path=str(ws), refused=[], notes=notes)
    assert "mentions these files" not in sent(cli.starts[0])
    assert notes == ["看不懂這個專案的部分規則（settings.json），這次審查沒有套用。"]
    kept = cli.starts[0]["rules"]["permissions"]["deny"]
    assert "Bash(a & b)" in kept and rule not in kept
    assert "--setting-sources" in cli.starts[0]["args"]


@pytest.mark.asyncio
@pytest.mark.skipif(os.name != "posix", reason="the folder's name is a POSIX one")
async def test_a_rule_from_the_projects_root_keeps_its_folder(
    ws: Path, cli: StandIn, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In a file "/x" is the file's own folder: alone it would close nothing."""
    deny(ws, "Read(/a&b/**)", "Read(//etc/&)", "Read(~/&)", "Read(./&)", "Bash(/bin/ls & *)")
    by_batch(monkeypatch)
    await review(ws)
    listed = cli.starts[0]["rules"]["permissions"]["deny"]
    whole = [f"Read(/{folder}/a&b/**)" for folder in dict.fromkeys((str(ws), str(ws.resolve())))]
    assert listed == ["Read(/a&b/**)", *whole, "Read(//etc/&)", "Read(~/&)", "Read(./&)", "Bash(/bin/ls & *)"]


@pytest.mark.parametrize(("folder", "anchor"), [
    ("C:/Users/a/project (1)", "//c/Users/a/project (1)"), ("D:/", "//d"), ("/home/a", "//home/a"),
    ("//server/share/x", ""), ("C:/a[b]", ""), ("C:/a{b}", ""), ("x", ""),
])
def test_a_folder_a_rule_can_name(folder: str, anchor: str) -> None:
    assert rp._anchor(folder) == anchor


@pytest.mark.parametrize(("drive", "roots"), [("", ["."]), ("//n/work", ["//n/work", "."])], ids=["brackets", "a network drive"])
def test_a_folder_no_rule_can_name_is_named_from_inside(
    ws: Path, cli: StandIn, monkeypatch: pytest.MonkeyPatch, drive: str, roots: list[str],
) -> None:
    """A drive letter for a network folder is a name; the folder behind it is not."""
    by_batch(monkeypatch)
    real = Path.resolve
    monkeypatch.setattr(rp, "_anchor", lambda folder: "" if folder == "//server/share" else drive)
    monkeypatch.setattr(Path, "resolve", lambda self, strict=False: Path("//server/share") if self == ws else real(self, strict))
    with rp.rules_file_args([("Read(/&)", "x"), ("Bash(/bin/ls & *)", "x")], (), str(ws)) as args:
        listed = json.loads(Path(args[1]).read_text("utf-8"))["permissions"]["deny"]
    assert listed == ["Read(/&)", *(f"Read({root}/&)" for root in roots), "Bash(/bin/ls & *)"]


@pytest.mark.asyncio
@pytest.mark.skipif(os.name != "posix", reason="the folder's name is a POSIX one")
async def test_a_review_in_a_folder_with_brackets_in_its_name(
    tmp_path: Path, cli: StandIn, monkeypatch: pytest.MonkeyPatch,
) -> None:
    by_batch(monkeypatch)
    folder = tmp_path / "a [b] {c}"
    (folder / ".git").mkdir(parents=True)
    deny(folder, "Read(/secrets/**)")
    assert await review(folder) == "NEW-WAY"
    assert cli.starts[0]["rules"]["permissions"]["deny"] == ["Read(/secrets/**)", "Read(./secrets/**)"]


def in_a_network_folder(monkeypatch: pytest.MonkeyPatch) -> None:
    real = rp.rules_file_args
    monkeypatch.setattr(rp, "rules_file_args",
                        lambda rules, more, folder, **kw: real(rules, more, "//server/share/project", **kw))


@pytest.mark.asyncio
@pytest.mark.parametrize(("rule", "given"), [
    ("Read(./a)", ["Read(./a)"]), ("Edit(/a/**)", ["Edit(/a/**)", "Edit(./a/**)"]),
    ("Read(*.env)", ["Read(*.env)"]), ("Grep(a)", ["Grep(a)"]),
])
async def test_a_batch_file_in_a_network_folder_starts_a_review_with_a_path_from_the_project(
    ws: Path, cli: StandIn, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, rule: str, given: list[str],
) -> None:
    deny(ws, "Bash(a)", rule)
    by_batch(monkeypatch)
    in_a_network_folder(monkeypatch)
    assert await review(ws) == "NEW-WAY"
    # Off Windows the resolved folder is a local one, and named after these.
    assert cli.starts[0]["rules"]["permissions"]["deny"][:1 + len(given)] == ["Bash(a)", *given]
    assert caplog.text.count("a rule in settings.json may not apply in a network folder") == 1


@pytest.mark.asyncio
async def test_a_rule_that_is_not_understood_starts_no_review_in_a_network_folder(
    ws: Path, cli: StandIn, monkeypatch: pytest.MonkeyPatch,
) -> None:
    deny(ws, "Read(a & b:*)")
    by_batch(monkeypatch)
    in_a_network_folder(monkeypatch)
    with pytest.raises(rp.ReviewNotStarted):
        await review(ws)
    assert cli.starts == []


def test_rules_that_need_no_folder_start_a_review_in_a_network_folder(cli: StandIn) -> None:
    rules = ["Bash(rm:*)", "Read(//etc/**)", "Read(~/a)", "Read", "WebFetch(domain:a.example)", "Skill(a)", "mcp__a__b"]
    with rp.rules_file_args([(rule, "x") for rule in rules], (), "//server/share/project") as args:
        assert json.loads(Path(args[1]).read_text("utf-8"))["permissions"]["deny"] == rules


@pytest.mark.asyncio
@pytest.mark.parametrize("rule", ["Read(a & b:*)", "Read(./a)", "Read(a"])
async def test_with_guard_off_no_rule_and_no_network_folder_stops_a_review(
    ws: Path, cli: StandIn, monkeypatch: pytest.MonkeyPatch, rule: str,
) -> None:
    deny(ws, rule)
    by_batch(monkeypatch)
    monkeypatch.setattr(rp.runtime, "master_cached", lambda: False)
    in_a_network_folder(monkeypatch)
    assert await review(ws) == "NEW-WAY"
    assert "--settings" not in cli.starts[0]["args"]


def test_a_network_folder_without_rules_starts_a_review(cli: StandIn) -> None:
    with rp.rules_file_args([], (), "//server/share/project") as args:
        assert args == []


@pytest.mark.asyncio
async def test_a_cli_too_old_for_the_rules_file_starts_no_review(
    ws: Path, cli: StandIn, monkeypatch: pytest.MonkeyPatch,
) -> None:
    deny(ws, "Bash(a & b)")
    by_batch(monkeypatch)
    monkeypatch.setenv("STANDIN", "no-rules")
    with pytest.raises(rp.CliTooOld):
        await review(ws)
    [start] = cli.starts  # never once more without the rules
    assert not os.path.exists(start["rules_file"])


@pytest.mark.asyncio
@pytest.mark.parametrize("end", ["limit", "timeout", "cancelled", "not-started"])
async def test_the_rules_file_is_gone_however_the_run_ends(
    ws: Path, cli: StandIn, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, end: str,
) -> None:
    deny(ws, "Bash(a & b)")
    by_batch(monkeypatch)
    monkeypatch.setenv("STANDIN", "hangs" if end in ("timeout", "cancelled") else end)
    if end == "not-started":
        async def fails(*args: str, **kwargs: Any) -> Any:
            assert os.path.exists(args[args.index("--settings") + 1])
            raise FileNotFoundError("gone")

        monkeypatch.setattr(asyncio, "create_subprocess_exec", fails)
    run = asyncio.ensure_future(eng.run_cli_text(TEXT, workspace_path=str(ws), refused=[], timeout=2))
    if end == "cancelled":
        while not cli.starts:
            await asyncio.sleep(0.05)
        run.cancel()
    with pytest.raises(asyncio.CancelledError if end == "cancelled" else RuntimeError):
        await run
    assert end == "not-started" or cli.starts
    assert list((tmp_path / "data/cli-prompts").iterdir()) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["limit", "limit-silent", "error-at-0", "no-result"])
async def test_an_error_is_shown_as_before_and_not_tried_again(
    ws: Path, cli: StandIn, monkeypatch: pytest.MonkeyPatch, how: str,
) -> None:
    """A limit, a login or the network: also where the text was not said back."""
    monkeypatch.setenv("STANDIN", how)
    with pytest.raises(RuntimeError, match="^CLI exited with code 1$"):
        await review(ws)
    assert len(cli.starts) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["\u5b57" * 12_000, "d" * 30_000, '"\\' * 15_000, "\U0001f600" * 60_000],
                         ids=["12000", "30000", "quotes", "long"])
async def test_a_long_text_arrives(ws: Path, cli: StandIn, monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    by_batch(monkeypatch)
    assert await review(ws, text) == "NEW-WAY"
    assert sent(cli.starts[0]).startswith(text)


@pytest.mark.asyncio
async def test_a_rewrite_and_a_review_with_the_guard_off(
    ws: Path, cli: StandIn, monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert await eng.run_cli_text("half \ud83d @x", system_prompt="") == "NEW-WAY"
    assert "--append-system-prompt-file" not in cli.starts[0]["args"]
    assert sent(cli.starts[0]) == "half \ufffd \u2060@x"
    monkeypatch.setattr(rp.runtime, "master_cached", lambda: False)
    assert await review(ws) == "NEW-WAY"
    assert cli.starts[1]["args"][0] == "-p" and sent(cli.starts[1]) == TEXT and cli.starts[1]["system"] == SYSTEM


def test_the_start_without_a_folder_of_ours(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_TEAM_DATA_DIR", str(tmp_path))
    cli_stdin_prompt.remove_left_over()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="links may need a permission there")
@pytest.mark.asyncio
async def test_no_file_is_named_with_a_space_in_its_path(
    ws: Path, cli: StandIn, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    by_batch(monkeypatch)
    monkeypatch.setenv("AGENT_TEAM_DATA_DIR", str(tmp_path / "with a space"))
    deny(ws, "Read(./a)")
    assert await review(ws) == "NEW-WAY"
    (start,) = cli.starts
    assert start["system"].startswith(SYSTEM) and start["rules_file"]
    assert " " not in start["file"] + start["rules_file"]
    assert list((tmp_path / "with a space/cli-prompts").iterdir()) == []


def test_the_texts_for_what_did_not_arrive_are_in_every_language() -> None:
    for texts in (*rp.NOT_ARRIVED.values(), *rp.TOO_LONG.values(), *rp.NO_ANSWER.values()):
        assert set(texts) == set(rp.CLI_TOO_OLD) and len(set(texts.values())) == len(texts)


# ── git, gh and glab ─────────────────────────────────────────────────────────

MESSAGE = 'title & "x" %PATH% ^ !\n\n# not a comment\n\u5b57\n\nlast  '


def git(folder: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=folder, check=True, capture_output=True, encoding="utf-8").stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    folder = tmp_path / "repo"
    folder.mkdir()
    git(folder, "init", "-q", "-b", "main")
    git(folder, "config", "user.email", "t@example.invalid")
    git(folder, "config", "user.name", "T")
    git(folder, "commit", "-q", "--allow-empty", "-m", "first")
    return folder


@pytest.mark.asyncio
async def test_messages_are_what_they_were_as_an_argument(repo: Path) -> None:
    git(repo, "commit", "-q", "--allow-empty", "-m", MESSAGE)
    wanted = git(repo, "log", "-1", "--format=%B")
    git(repo, "tag", "-a", "old", "-m", MESSAGE.strip())

    (repo / "a").write_text("a")
    git(repo, "add", "a")
    assert (await git_service.commit(str(repo), MESSAGE))["ok"]
    assert git(repo, "log", "-1", "--format=%B") == wanted
    assert (await git_service.amend_commit(str(repo), "other\n\n" + MESSAGE))["ok"]
    assert git(repo, "log", "-1", "--format=%B") == "other\n\n" + wanted
    assert (await git_service.create_tag(str(repo), "new", MESSAGE))["ok"]
    body = "%(contents)"
    assert git(repo, "tag", "-l", "new", f"--format={body}") == git(repo, "tag", "-l", "old", f"--format={body}")


@pytest.mark.asyncio
async def test_a_merge_message_from_a_file_is_the_same(repo: Path, tmp_path: Path) -> None:
    git(repo, "switch", "-q", "-c", "side")
    git(repo, "commit", "-q", "--allow-empty", "-m", "side")
    git(repo, "switch", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "-m", MESSAGE, "side")
    wanted = git(repo, "log", "-1", "--format=%B")
    git(repo, "reset", "-q", "--hard", "HEAD~1")
    with cli_stdin_prompt.private_file(".txt", MESSAGE) as name:
        assert (await arena._git(["merge", "--no-ff", "-F", name, "side"], str(repo)))[0] == 0
    assert git(repo, "log", "-1", "--format=%B") == wanted


STASHED = ["a&b", 'say "hi" & go', "100% %OS% ^ !", "one\ntwo\n\nfour", "a & back\\slash\\", "\\\" & x", "\u5b57 (\U0001f600)",
           "it's $HOME `x` & y"]


def stashed(folder: Path) -> str:
    return git(folder, "log", "-1", "--format=%B", "refs/stash")


@pytest.mark.asyncio
@pytest.mark.parametrize("message", STASHED)
@pytest.mark.parametrize("guard", [True, False])
async def test_a_stash_message_past_a_batch_file_is_what_it_was(
    repo: Path, monkeypatch: pytest.MonkeyPatch, message: str, guard: bool,
) -> None:
    """The user's own settings in the environment stay, and "git stash push -m" gives the wanted one."""
    monkeypatch.setattr(rp.runtime, "master_cached", lambda: guard)
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "user.name")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "Somebody Else")
    (repo / "new.txt").write_text("x")
    git(repo, "stash", "push", "-q", "--include-untracked", "-m", message)
    wanted = stashed(repo)
    git(repo, "stash", "pop", "-q")
    monkeypatch.setattr(git_service, "started_by_batch", lambda name: True)
    commands: list[list[str]] = []
    real = git_service._run

    async def run(args: list[str], cwd: str, env: dict[str, str] | None = None) -> tuple[int, str, str]:
        commands.append(args)
        return await real(args, cwd, env=env)

    monkeypatch.setattr(git_service, "_run", run)
    result = await git_service.stash_push(str(repo), message)
    assert result["ok"] and stashed(repo) == wanted and not (repo / "new.txt").exists()
    assert commands[-1] == ["git", "navide-stash"]
    assert git(repo, "log", "-1", "--format=%an", "refs/stash").strip() == "Somebody Else"


@pytest.mark.asyncio
@pytest.mark.parametrize("where", ["a folder inside", "another working tree"])
async def test_a_stash_past_a_batch_file_takes_the_files_it_was_given(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str,
) -> None:
    if where == "another working tree":
        git(repo, "worktree", "add", "-q", str(tmp_path / "tree"))
        repo = tmp_path / "tree"
    inside = repo / "sub"
    inside.mkdir()
    for folder in (repo, inside):
        (folder / "a.txt").write_text("x")
        (folder / "b.txt").write_text("x")
    monkeypatch.setattr(git_service, "started_by_batch", lambda name: True)
    assert (await git_service.stash_push(str(inside), "a&b", ["a.txt"]))["ok"]
    left = {path.relative_to(repo).as_posix() for path in repo.rglob("*.txt")} & {"a.txt", "b.txt", "sub/a.txt", "sub/b.txt"}
    assert left == {"a.txt", "b.txt", "sub/b.txt"}
    assert (await git_service.stash_push(str(inside), "a&b"))["ok"]
    assert not any((folder / name).exists() for folder in (repo, inside) for name in ("a.txt", "b.txt"))


def recorded(monkeypatch: pytest.MonkeyPatch, batch: bool, read_back: str) -> list[list[str]]:
    """The commands of a git that answers *read_back* to what it was given to read."""
    commands: list[list[str]] = []

    async def run(args: list[str], cwd: str, env: dict[str, str] | None = None) -> tuple[int, str, str]:
        commands.append(args)
        return (0 if read_back or args[1] != "config" else 1), read_back, ""

    monkeypatch.setattr(git_service, "_run", run)
    monkeypatch.setattr(git_service, "started_by_batch", lambda name: batch)
    return commands


@pytest.mark.asyncio
@pytest.mark.parametrize(("batch", "message"), [(False, 'a & "b" %x%\nc'), (True, "wip"), (True, "a plain line, \u5b57."),
                                                (True, "back\\slash\\"), (True, "it's $HOME `x`")])
async def test_any_other_stash_is_the_command_it_was(monkeypatch: pytest.MonkeyPatch, batch: bool, message: str) -> None:
    commands = recorded(monkeypatch, batch, "")
    await git_service.stash_push("/ws", message, ["f"])
    assert commands == [["git", "stash", "push", "--include-untracked", "-m", message, "--", "f"]]


@pytest.mark.asyncio
@pytest.mark.parametrize("read_back", ["", "stash push\0"], ids=["not read", "another"])
@pytest.mark.parametrize(("message", "given"), [("a & b", "a & b"), ("a&b", "a&b "), ("100% done", "100% done")])
async def test_a_git_that_does_not_read_it_gets_the_message_as_an_argument(
    monkeypatch: pytest.MonkeyPatch, read_back: str, message: str, given: str,
) -> None:
    commands = recorded(monkeypatch, True, read_back)
    assert (await git_service.stash_push("/ws", message))["ok"]
    assert commands[1:] == [["git", "stash", "push", "--include-untracked", "-m", given]]


@pytest.mark.asyncio
@pytest.mark.parametrize(("message", "kept"), [
    ("one\ntwo", "one two"), ("one\r\n\r\ntwo", "one two"), ("a %SET_ONE% b", "a SET_ONE b"), ("5% a %SET_ONE%", "5 a SET_ONE"),
    ("a %SET_ONE:~0,1% b", "a SET_ONE:~0,1 b"), ("it is %time%", "it is time"), ('say "a" & go', "say 'a' & go"), ('a"^b', "a'^b "),
    ("\u4fee\u6b63\n100% %SET_ONE%", "\u4fee\u6b63 100 SET_ONE")])
@pytest.mark.parametrize("guard", [True, False])
async def test_a_message_that_git_cannot_be_given_is_simplified(
    monkeypatch: pytest.MonkeyPatch, message: str, kept: str, guard: bool,
) -> None:
    from agent_team_backend import mobile_settings

    monkeypatch.setenv("SET_ONE", "x")
    monkeypatch.setattr(rp.runtime, "master_cached", lambda: guard)
    monkeypatch.setattr(mobile_settings, "desktop_language", lambda: "zh-TW")
    commands = recorded(monkeypatch, True, "")
    result = await git_service.stash_push("/ws", message, ["f"])
    assert result["ok"] and result["note"] == "Git 無法照原樣存下這個說明，已改成簡化的文字。變更已暫存。"
    assert commands[1:] == [["git", "stash", "push", "--include-untracked", "-m", kept, "--", "f"]]
    assert not git_service._cmd_changes(kept)


@pytest.mark.asyncio
@pytest.mark.parametrize("note", ["", "simplified"])
async def test_the_note_for_a_stash_is_told_beside_the_answer(monkeypatch: pytest.MonkeyPatch, note: str) -> None:
    from agent_team_backend import app, ws_handlers

    async def stash(*_: Any) -> dict[str, Any]:
        return {"ok": False, "output": "", "error": "", **({"note": note} if note else {})}

    said: list[Any] = []

    async def broadcast(event: Any, **_: Any) -> None:
        said.append((event["type"], event["payload"]))

    class Session:
        async def send_json(self, message: Any) -> None:
            said.append(message["payload"])

    monkeypatch.setattr(app.git_service, "stash_push", stash)
    monkeypatch.setattr(app, "broadcast", broadcast)
    await ws_handlers.lookup("git.stash")(Session(), "1", "git.stash", {"workspace_path": "/ws"})  # type: ignore[misc]
    told = [("ui.note", {"workspace_path": "/ws", "text": note})] if note else []
    assert said == [{"ok": False, "output": "", "error": ""}, *told]


@pytest.mark.asyncio
@pytest.mark.parametrize("message", [
    "wip", "one plain line", "\u4fee\u6b63\u767b\u5165\u756b\u9762", "a (b), c.", "100% done", "a%b", "%NO_SUCH_ONE%", "wow!", "a^b", "a&b", 'a "b" c'])
async def test_one_line_of_plain_text_is_not_simplified(monkeypatch: pytest.MonkeyPatch, message: str) -> None:
    """Nor is what may go well changed."""
    monkeypatch.delenv("NO_SUCH_ONE", raising=False)
    monkeypatch.setattr(rp.runtime, "master_cached", lambda: True)
    commands = recorded(monkeypatch, True, "")
    result = await git_service.stash_push("/ws", message)
    assert result["ok"] and "note" not in result
    assert commands[-1][-1].strip() == message


GH = r"""
import json, os, sys
args, given = sys.argv[1:], "" if sys.stdin is None or sys.argv[1] == "repo" else sys.stdin.buffer.read().decode("utf-8")
with open(os.environ["STANDIN_LOG"], "a", encoding="ascii") as log:
    log.write(json.dumps({"args": args, "given": given, "folder": os.getcwd()}) + "\n")
if args[0] == "repo":
    if os.environ.get("STANDIN") == "no-repo":
        sys.exit("no git remotes found")
    # As gh does: GH_REPO is not looked at, a repository that is named is.
    named = args[2].removeprefix("https://github.com/") if args[2] != "--json" else "o-1/r.x"
    host, path = named.split("/", 1) if named.count("/") == 2 else ("github.com", named)
    print(os.environ.get("STANDIN") or f"https://{host}/{path}")
elif args[0] == "api" and "--jq" not in args:
    print(json.dumps({"web_url": "https://example.invalid/1"}))
else:
    print("https://example.invalid/1")
"""
TITLES = ["100% %PATH%", 'say "x" ^ ! & | < >', "one\ntwo", "\u4e2d\u6587\u6a19\u984c", "\U0001f600 done", "plain"]


@pytest.fixture
def issues(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """`gh` and `glab` as stand-ins that write down what they were given."""
    monkeypatch.delenv("GH_REPO", raising=False)
    log = tmp_path / "issues.log"
    (tmp_path / "gh.py").write_text(GH, encoding="utf-8")
    monkeypatch.setenv("STANDIN_LOG", str(log))

    def start(args: list[str], folder: str, timeout: float, **given: Any) -> Any:
        if args == ["git", "rev-parse", "--git-common-dir"]:  # asked before glab; there is no repo here
            return 128, "", ""
        assert args[0] in ("gh", "glab")
        run = subprocess.run([sys.executable, str(tmp_path / "gh.py"), *args[1:]], cwd=folder, timeout=timeout,
                             input=given.get("input_text", "").encode("utf-8"), capture_output=True)
        return run.returncode, run.stdout.decode("utf-8"), run.stderr.decode("utf-8")

    async def run(args: list[str], folder: str, *, timeout: float, **given: Any) -> Any:
        return await asyncio.to_thread(start, args, folder, timeout, **given)

    monkeypatch.setattr(issue_service, "run_allowlisted_text", run)
    return lambda: [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def issue_host(monkeypatch: pytest.MonkeyPatch, host: str, batch: bool, guard: bool) -> None:
    async def which(cwd: str) -> tuple[str, str]:
        return host, ""

    monkeypatch.setattr(issue_service, "_host_of", which)
    monkeypatch.setattr(issue_service, "started_by_batch", lambda name: batch)
    monkeypatch.setattr(git_service.git_read_settings, "on", lambda: guard)


@pytest.mark.asyncio
@pytest.mark.parametrize("host", ["github", "gitlab"])
@pytest.mark.parametrize("batch", [False, True])
@pytest.mark.parametrize("guard", [False, True])
@pytest.mark.parametrize("title", TITLES)
async def test_an_issue_arrives_as_it_is(
    tmp_path: Path, issues: Any, monkeypatch: pytest.MonkeyPatch, host: str, batch: bool, guard: bool, title: str,
) -> None:
    issue_host(monkeypatch, host, batch, guard)
    body = 'one & "two"\n%PATH%'
    made = await issue_service.create_issue(str(tmp_path), title, body)
    assert made == {"ok": True, "url": "https://example.invalid/1", "error": ""}
    *before, call = issues()
    if not batch:
        assert not before and title in call["args"] and body in call["args"] and not call["given"]
        return
    text = json.loads(call["given"])
    assert text == {"title": title, "body" if host == "github" else "description": body}
    # What a batch file would read is in no argument.
    assert not set('%"^!&|<>\n') & set("".join("".join(c["args"]) for c in [*before, call]))
    if host == "github":
        assert [c["args"][:2] for c in before] == [["repo", "view"]]
        assert call["args"][:4] == ["api", "--hostname", "github.com", "repos/o-1/r.x/issues"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("named", "host", "repo"), [
    ("someone/else", "github.com", "someone/else"),
    ("https://github.com/someone/else", "github.com", "someone/else"),
    ("ghe.example/some-one/el.se", "ghe.example", "some-one/el.se"),
    ("https://github.com/someone/else.git", "github.com", "someone/else"),
    ("https://github.com/someone/else/?tab=a&b=%20c", "github.com", "someone/else"),
    ("https://github.com/someone/else#a&b", "github.com", "someone/else"),
    ("https://some%40one@ghe.example:8443/some-one/el.se", "ghe.example", "some-one/el.se"),
    ("ssh://git@github.com/someone/else.git", "github.com", "someone/else"),
    ("", "github.com", "o-1/r.x"),
])
async def test_an_issue_goes_to_the_repository_in_gh_repo(
    tmp_path: Path, issues: Any, monkeypatch: pytest.MonkeyPatch, named: str, host: str, repo: str,
) -> None:
    issue_host(monkeypatch, "github", True, True)
    monkeypatch.setenv("GH_REPO", named)
    assert (await issue_service.create_issue(str(tmp_path), "a", "b"))["ok"]
    asked, call = issues()
    assert call["args"][:4] == ["api", "--hostname", host, f"repos/{repo}/issues"]
    # What a batch file would read is in no argument, nor is an account's name.
    assert not set("%&#?") & set("".join(asked["args"])) and "one@" not in "".join(asked["args"])


@pytest.mark.asyncio
@pytest.mark.parametrize("named", ["solo", "a&b/c", "o/%PATH%", 'o/"r"', "o/r\nx", "-o/r", "o/r ",
                                   "https://github.com/o/r&x", "https://github.com/o/%41", "https://github.com/o?x=/r",
                                   "https://github.com/\u4e2d/r", "https://github.com/o/r?a b"])
@pytest.mark.parametrize(("language", "said"), [("zh-TW", "環境變數 GH_REPO 的寫法不對"), ("fr-FR", "variable d’environnement GH_REPO n’est pas")])
async def test_no_issue_where_gh_repo_names_none(
    tmp_path: Path, issues: Any, monkeypatch: pytest.MonkeyPatch, named: str, language: str, said: str,
) -> None:
    from agent_team_backend import mobile_settings

    monkeypatch.setattr(mobile_settings, "desktop_language", lambda: language)
    issue_host(monkeypatch, "github", True, True)
    monkeypatch.setenv("GH_REPO", named)
    made = await issue_service.create_issue(str(tmp_path), "a", "b")
    assert not made["ok"] and said in made["error"] and issues() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("batch", [False, True])
@pytest.mark.parametrize("host", ["github", "gitlab"])
async def test_an_issue_comment_arrives_as_it_is(
    tmp_path: Path, issues: Any, monkeypatch: pytest.MonkeyPatch, host: str, batch: bool,
) -> None:
    issue_host(monkeypatch, host, batch, True)
    body = 'one & "two"\n%PATH%'
    assert (await issue_service.comment_issue(str(tmp_path), 7, body))["ok"]
    [call] = issues()
    if not batch:
        assert body in call["args"]
    elif host == "github":
        assert call["given"] == body and call["args"][-2:] == ["--body-file", "-"]
    else:
        assert json.loads(call["given"]) == {"body": body}


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", ["no-repo", "https://github.com/o/r&x", "not a link"])
async def test_no_issue_where_the_repository_is_not_known(
    tmp_path: Path, issues: Any, monkeypatch: pytest.MonkeyPatch, answer: str,
) -> None:
    issue_host(monkeypatch, "github", True, True)
    monkeypatch.setenv("STANDIN", answer)
    made = await issue_service.create_issue(str(tmp_path), "a", "b")
    assert not made["ok"] and made["error"] and len(issues()) == 1
    assert answer != "no-repo" or made["error"] == "no git remotes found"


def test_a_path_cmd_would_not_take_as_a_name() -> None:
    from agent_team_backend.osplat import _windows

    start = _windows.paths.launch_argv
    head = ["cmd.exe", "/d", "/c"]
    assert start(r"C:\R&D\(x)\a.cmd", ["-p"]) == [*head, r"C:\R^&D\^(x^)\a.cmd", "-p"]
    assert start(r"C:\a b\x.cmd", ["-p", "one"]) == [*head, r"C:\a b\x.cmd", "-p", "one"]
    assert start(r"C:\a b\x.cmd", ["-p", "one two"]) == [*head, "call", r"C:\a b\x.cmd", "-p", "one two"]
    assert start(r"C:\a (b)\x.cmd") == [*head, "call", r"C:\a (b)\x.cmd"]
