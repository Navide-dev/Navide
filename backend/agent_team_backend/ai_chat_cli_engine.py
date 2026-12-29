"""One-shot Claude CLI runner for AI review and Monaco inline AI.

Runs a headless coding CLI (v1: Claude Code) as a subprocess for plain-text
one-shot prompts: ``run_cli_text`` backs ai.review.* (review_service) and the
editor.rewrite / editor.complete handlers; ``resolve_cli_binary`` is the
shared binary lookup. The streaming AI chat engine that used to live here was
removed together with the AI chat feature.
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import json
import logging
import os
from pathlib import Path
from typing import Any, Iterable

from . import cli_stdin_prompt, git_read_settings, git_service, host_shell, onboarding_deps, osplat, review_git, review_project

log = logging.getLogger("agent_team_backend.ai_chat_cli_engine")

# CLI output can embed whole file contents, so the default 64 KB
# StreamReader limit is far too small.
_STREAM_LINE_LIMIT = 10 * 1024 * 1024
_STDERR_TAIL_CHARS = 1_000
_TEXT_TIMEOUT_DEFAULT = 120.0
# SIGTERM → grace → SIGKILL window for the CLI's process group.
_KILL_GRACE_S = 3.0

# ── Engine registry ──────────────────────────────────────────────────────────
# v1 registers only Claude Code. Future engines add an entry here; agent_key
# must match onboarding_deps (cli_binary_overrides) and command is the PATH
# executable name.
ENGINES: dict[str, dict[str, str]] = {
    "claude": {"agent_key": "claude", "command": "claude"},
}


def resolve_cli_binary(engine: str = "claude") -> str:
    """Absolute path of the engine CLI ('' when not installed).

    The user's persisted binary choice (onboarding "multiple installs" picker)
    wins over plain PATH lookup — same policy as terminal agent spawns.
    """
    spec = ENGINES.get(engine)
    if spec is None:
        return ""
    override = onboarding_deps.cli_binary_override(spec["agent_key"])
    if override:
        return override
    return osplat.paths.resolve_program(spec["command"]) or ""


def _cwd_for(workspace_path: str) -> str | None:
    return workspace_path if workspace_path and Path(workspace_path).is_dir() else None


async def _terminate_proc_tree(proc: Any, grace: float = _KILL_GRACE_S) -> None:
    """SIGTERM the CLI's whole process group, escalate to SIGKILL after *grace*.

    The CLI is spawned with start_new_session=True, so killing its process
    group also takes down running Bash tool commands and MCP servers instead
    of orphaning them (same breakaway-kill policy as PTY terminals).
    """
    pgid: int | None = None
    with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
        pgid = osplat.process_tree.group_of(proc.pid)
    if pgid is not None:
        with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
            osplat.process_tree.kill_group(pgid, force=False)
    else:
        with contextlib.suppress(ProcessLookupError):
            proc.terminate()
    try:
        await asyncio.wait_for(proc.wait(), timeout=grace)
        return
    except asyncio.TimeoutError:
        pass
    if pgid is not None:
        with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
            osplat.process_tree.kill_group(pgid, force=True)
    with contextlib.suppress(ProcessLookupError):
        proc.kill()
    with contextlib.suppress(Exception):
        await proc.wait()


class _DidNotStart(RuntimeError):
    """The CLI could not be started; the cause is the OSError."""


async def _run_once(
    args: list[str], text: bytes, *, cwd: str | None, env: dict[str, str] | None, timeout: float,
) -> tuple[int, str, str]:
    """One run of the CLI with *text* on its standard input: exit code, stdout, stderr."""
    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.PIPE if text else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd,
            env=env,
            limit=_STREAM_LINE_LIMIT,
            start_new_session=True,
        )
    except (FileNotFoundError, OSError) as exc:
        raise _DidNotStart(f"failed to launch CLI: {exc}") from exc
    try:
        reading = proc.communicate(text) if text else proc.communicate()
        stdout, stderr = await asyncio.wait_for(reading, timeout=timeout)
    except asyncio.TimeoutError:
        await _terminate_proc_tree(proc)
        raise RuntimeError(f"CLI timed out after {int(timeout)}s")
    except asyncio.CancelledError:
        with contextlib.suppress(Exception):
            await _terminate_proc_tree(proc)
        raise
    return proc.returncode or 0, stdout.decode(errors="replace"), stderr.decode(errors="replace")


# ── Plain-text helper (review / rewrite) ─────────────────────────────────────

async def run_cli_text(
    prompt: str,
    *,
    system_prompt: str = "",
    workspace_path: str = "",
    timeout: float = _TEXT_TIMEOUT_DEFAULT,
    engine: str = "claude",
    touched: Iterable[str] = (),
    given: slice | None = None,
    mentions_in: str = "",
    run_dir: str | None = None,
    refused: list[Any] | None = None,
    notes: list[str] | None = None,
) -> str:
    """Run a one-shot non-streaming prompt and return the result text.

    In a project (*workspace_path*) the CLI is started without the project's
    settings; its permission rules and notes are passed along instead, see
    review_project. The git commands it runs get the user's settings, or it runs
    none, see review_git. *touched* names the changed files the prompt is about,
    *given* is the part of *prompt* that is not the user's own words, all of it
    by default: a file it mentions as @path is attached only when it is one of
    the project's. Without
    a *workspace_path*, *mentions_in* is the project's folder for that alone,
    and the CLI is started in *run_dir*. In a project, *refused* is filled with
    what the CLI did not let the reviewer read or run. *notes* is filled with
    what the user has to be told next to the answer.

    Raises RuntimeError when the CLI is missing, times out, or exits non-zero.
    """
    binary = resolve_cli_binary(engine)
    if not binary:
        raise RuntimeError(
            f"{engine} CLI not found — install it or select a binary in onboarding."
        )
    # Not npm's own kind, which does nothing but start Node: that is started directly.
    by_batch = osplat.paths.pty_launch_parts(binary)[0] == "cmd.exe"
    cwd = _cwd_for(workspace_path)
    project = review_project.ReviewProject()
    # In front of the prompt: cmd.exe drops what follows a line break.
    cli_args: list[str] = []
    more_rules: tuple[str, ...] = ()
    guarded = await asyncio.to_thread(review_project.applies)
    given_text = ""
    git_env: dict[str, str] = {}
    without_git: review_git.WithoutGit | None = None
    cli_doubt = ""
    if guarded:
        start, stop, _ = (given or slice(None)).indices(len(prompt))
        given_text = prompt[start:stop]
        prompt = prompt[:start] + review_project.unmentioned(given_text) + prompt[stop:]
    if cwd and guarded:
        project = await asyncio.to_thread(
            review_project.read, cwd, touched=touched, text=given_text,
        )
        cli_doubt = await asyncio.to_thread(review_project.cli_doubt, binary)
        try:
            with git_read_settings.for_a_review(True):
                git_env = await review_git.environment(cwd, git_service._run)
        except review_git.WithoutGit as reason:
            without_git, git_env = reason, reason.env
            log.info("review: without git commands, reason: %s", reason.reason)
        more_rules = review_git.GIT_RULES if without_git else ()
        cli_args = [*(() if by_batch else project.rule_args(more_rules)), *review_project.SETTINGS_ARGS]
        if system_prompt:
            system_prompt += "\n\n" + review_project.OTHER_NOTES
        log.info("review: %d project rules, %d characters of project notes", len(project.rules), len(project.notes))
    elif given_text and _cwd_for(mentions_in):
        project.mentioned = await asyncio.to_thread(review_project.mentioned, mentions_in, given_text)
    listed = bool(cwd) and guarded and refused is not None
    env = {**os.environ, **git_env} if git_env else None

    async def run(args: list[str], text: bytes) -> tuple[int, str, str]:
        # Through the interpreter the binary needs: an npm-installed CLI is a
        # `.cmd` shim on Windows, which CreateProcess cannot start on its own.
        head, rest = osplat.paths.pty_launch_parts(binary, host_shell.quoted_for_batch(args) if by_batch else args)
        try:
            return await _run_once([head, *rest], text, cwd=cwd or run_dir, env=env, timeout=timeout)
        except _DidNotStart as exc:
            cause = exc.__cause__
            if getattr(cause, "errno", None) == errno.E2BIG or getattr(cause, "winerror", None) == 206:
                raise review_project.TooLong(review=refused is not None) from exc
            raise

    message: dict[str, Any] | None = None  # the CLI's last word, where it comes as JSON
    answer = ""
    code, stderr = 0, ""
    again = whole = False
    with (review_project.servers_args(project.servers) as servers,
          review_project.rules_file_args(project.rules if by_batch else (), more_rules if by_batch else (),
                                         cwd or "", left_out=project.left_out) as rules):
        # A rule that was left out may have closed a file the changes mention.
        mentioned = "" if project.left_out else project.mentioned
        attached = "\n".join(filter(None, (project.notes, mentioned)))
        options = [*servers, *rules, *cli_args]
        if osplat.paths.prompts_through_stdin():
            # Windows: see cli_stdin_prompt.
            text = cli_stdin_prompt.sendable("\n".join(filter(None, (prompt, attached))))
            for say_back in (True, False):
                with cli_stdin_prompt.arguments(system_prompt, say_back=say_back) as extra:
                    code, stdout, stderr = await run([*options, *extra], cli_stdin_prompt.line(text))
                unknown = cli_stdin_prompt.unknown_option(stderr) if code else ""
                if not by_batch or unknown != cli_stdin_prompt.SAY_BACK:
                    break  # else once more without that option: there is no older way
            message = cli_stdin_prompt.result(stdout)
            if message is not None:
                answer = str(message.get("result") or "").strip()
                if message.get("is_error"):
                    code = code or 1
            elif not code:
                code = 1
            again = bool(unknown)
            if code == 0:
                arrived = cli_stdin_prompt.arrived(stdout, text)
                whole = arrived is True
                again = arrived is False or (arrived is None and not answer)
            if again:
                stops = by_batch and cli_stdin_prompt.stops_incomplete()
                again = not (by_batch and answer)
                log.warning("CLI cannot take its text through standard input (%s), %s",
                            unknown or "it came out different",
                            "not used" if stops else "started the older way" if again else "used all the same")
                if stops:
                    raise review_project.NotArrived(review=refused is not None)
        if again or not osplat.paths.prompts_through_stdin():
            # In front of the prompt: cmd.exe drops what follows a line break.
            system = ["--append-system-prompt", system_prompt] if system_prompt else []
            asked = [prompt]
            # The CLI reads standard input as the rest of the prompt.
            rest = attached
            if by_batch:  # as all of it: cmd.exe would read an argument for itself
                asked, system, rest = [], [], "\n\n".join(filter(None, (system_prompt, prompt, attached)))
            code, stdout, stderr = await run(
                [*options, "-p", *asked, "--output-format", "json" if listed else "text", *system],
                rest.encode(errors="replace"))
            answer, message = stdout.strip(), None
            if listed:
                with contextlib.suppress(ValueError, RecursionError):
                    # The user's settings can make it the whole list of messages.
                    said = json.loads(answer)
                    said = said[-1] if isinstance(said, list) and said else said
                    if isinstance(said, dict) and "result" in said:
                        message, answer = said, str(said["result"]).strip()
    if code != 0:
        detail = stderr.strip()[-_STDERR_TAIL_CHARS:]
        if cwd and guarded and any(f"unknown option '{option}'" in detail for option in (
                review_project.SETTINGS_ARGS[0], review_project.RULES_FILE_ARG)):
            raise review_project.CliTooOld()
        raise RuntimeError(detail or f"CLI exited with code {code}")
    if not answer:
        raise review_project.NoAnswer(review=refused is not None)
    if by_batch and not whole and notes is not None:
        notes.append(review_project.maybe_not_whole())
    if project.left_out and notes is not None:
        notes += review_project.rules_left_out(project.left_out)
    if listed and refused is not None:
        refused += (message or {}).get("permission_denials") or ()
        if without_git:
            refused[:] = [without_git, *(item for item in refused if not review_git.only_git(item))]
        if cli_doubt:
            refused.insert(0, review_project.CliDoubt(cli_doubt))
    return review_project.restored(answer) if given_text else answer
