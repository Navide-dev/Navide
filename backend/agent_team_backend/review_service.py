"""AI Code Review streaming service — structured JSON output."""

from __future__ import annotations

import json
import logging
import re
from typing import Any, AsyncIterator

from . import git_read_settings, review_project
from .channels import notices

log = logging.getLogger("agent_team_backend.review_service")

_MAX_REVIEW_DIFF_CHARS = 30_000

REVIEW_SYSTEM_PROMPT = """\
You are a senior software engineer conducting a thorough code review.
Analyse the provided git diff, then respond with ONLY a JSON object wrapped in a ```json code block.

Schema (all fields required):
{
  "summary": "<2-3 sentence overview of overall change quality>",
  "findings": [
    {
      "id": "<short kebab-case slug, unique within this response>",
      "file": "<relative file path, or empty string for cross-cutting issues>",
      "line": <integer line number or null>,
      "severity": "critical" | "warning" | "suggestion",
      "title": "<one-line description>",
      "body": "<detailed explanation with actionable advice>"
    }
  ],
  "verdict": "approve" | "approve_with_comments" | "request_changes"
}

Severity guide:
- critical: must fix before merging (correctness bugs, security vulnerabilities)
- warning: should fix (performance, architecture, maintainability concerns)
- suggestion: optional improvement (naming, style, minor refactor)

Emit an empty findings array [] when there are no notable issues.
Return NO text outside the ```json block.\
"""


def _changed_files(diff: str) -> list[str]:
    """The files *diff* changes, relative to the repository."""
    names = re.findall(r'^\+\+\+ (?:"[a-z]/(.+)"|[a-z]/([^\t\n]+))', diff, re.MULTILINE)
    # Git quotes a name with other than ASCII letters in it: "b/\346\226\207.md".
    return [
        plain or re.sub(rb"\\([0-7]{3})", lambda m: bytes([int(m[1], 8) & 255]), quoted.encode()).decode("utf-8", "replace")
        for quoted, plain in names
    ]


#: What becomes of an approval when files of a partial clone could not be read:
#: "request_changes", "approve_with_comments", or "approve" to leave it alone.
LEFT_OUT_VERDICT = "request_changes"


def partly_seen(result: dict[str, Any], lang: str, left_out: list[str], not_looked: list[str]) -> None:
    """Say in *result*, a review of a part of the changes, that it is one. With
    a repository inside that was not looked into (*not_looked*) it never
    approves; for files alone (*left_out*) see LEFT_OUT_VERDICT."""
    names = git_read_settings.names_shown([*(f"{name}/" for name in not_looked), *left_out])
    key = "review_part"
    if result["verdict"] != "request_changes":
        wanted = "request_changes" if not_looked else LEFT_OUT_VERDICT
        key = f"review_part_{wanted}"
        if wanted != "approve":
            result["verdict"] = wanted
    result["summary"] = notices.text(lang, key, names=names) + "\n" + result["summary"]


async def stream_review(
    diff: str,
    truncated: bool = False,
    workspace_path: str = "",
) -> AsyncIterator[str]:
    """Yield the AI code review text for *diff* (JSON in a ```json block).

    Runs a one-shot Claude CLI prompt and yields the whole answer once (the
    AsyncIterator shape is kept so the caller's collect loop is unchanged).
    *truncated* signals that *diff* was cut by the caller before being passed in.
    """
    from .ai_chat_cli_engine import run_cli_text

    if not diff.strip():
        yield '```json\n{"summary":"No changes to review.","findings":[],"verdict":"approve"}\n```'
        return

    truncated_diff = diff[:_MAX_REVIEW_DIFF_CHARS]
    truncated = truncated or len(diff) > _MAX_REVIEW_DIFF_CHARS
    truncation_note = (
        f"\n\n*(diff truncated to {_MAX_REVIEW_DIFF_CHARS} chars — some changes not shown)*"
        if truncated
        else ""
    )

    intro = f"Please review the following git diff:{truncation_note}\n\n```diff\n"
    prompt = f"{intro}{truncated_diff}\n```"
    start = len(intro)

    refused: list[Any] = []
    notes = [review_project.only_first_part()] if truncated else []
    answer = await run_cli_text(
        prompt,
        system_prompt=REVIEW_SYSTEM_PROMPT,
        workspace_path=workspace_path,
        timeout=300.0,
        touched=_changed_files(diff),
        given=slice(start, start + len(truncated_diff)),
        refused=refused,
        notes=notes,
    )
    note = "\n".join(filter(None, (*notes, review_project.refused(refused, workspace_path))))
    yield _with_note(answer, note) if note else answer


def _with_note(answer: str, note: str) -> str:
    """*answer* with *note* as the first line of its summary."""
    fence = re.search(r"```json\s*", answer)
    try:
        result, _ = json.JSONDecoder().raw_decode(answer[fence.end():]) if fence else (None, 0)
    except (ValueError, RecursionError):
        result = None
    if not isinstance(result, dict):
        return answer
    result["summary"] = f"{note}\n{result.get('summary') or ''}".strip()
    return f"```json\n{json.dumps(result, ensure_ascii=False)}\n```"
