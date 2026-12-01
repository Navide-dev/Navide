"""Ask several, after the answers: a judge pane's vote and a merger pane's
combined answer (plan c2c210, P3).

Both are one more answerer on the same run, armed and filed by
arena_answers.py like any other: this module only adds the entry to the run
(``judges`` / ``merges``, re-runs keep the earlier ones) and writes the prompt
the window types into that pane.

A judge sees the finished answers without their authors and in a random
order, so it judges the text, not the model; its first line names the one it
picks ("VOTE: 2"), which is mapped back to the answerer here.
"""

from __future__ import annotations

import random
import re
from typing import Any

from . import arena
from .arena import ArenaError

_REASON_MAX = 1500
_INSTRUCTION_MAX = 2000
_VOTE_RE = re.compile(r"^[ \t>*_]*VOTE[ \t*_]*[:：][ \t*_]*#?[ \t]*(\d+)", re.IGNORECASE | re.MULTILINE)


def _fence(text: str) -> str:
    # The answers are other models' output: kept inside markers a reader can
    # tell from the instructions around them.
    return "<<<\n" + text.replace("<<<", "‹‹‹").replace(">>>", "›››").strip() + "\n>>>"


def _finished(run: dict[str, Any]) -> list[dict[str, Any]]:
    done = [c for c in run["candidates"] if c["status"] == "done" and c["answer"].strip()]
    if len(done) < 2:
        raise ArenaError("at least two finished answers are needed")
    return done


def judge_prompt(question: str, answers: list[str]) -> str:
    parts = [
        f"You are judging {len(answers)} answers to the same question. "
        "Who wrote them is hidden and their order is random.",
        "",
        "Question:",
        _fence(question),
    ]
    for number, text in enumerate(answers, 1):
        parts += ["", f"Answer {number}:", _fence(text)]
    parts += [
        "",
        f'Pick the single best answer. Reply with a first line exactly "VOTE: <number>" (1-{len(answers)}), '
        "then a short reason, at most five sentences. Write the reason in the language of the question. "
        "Do not change any files.",
    ]
    return "\n".join(parts)


def merge_prompt(question: str, answers: list[tuple[str, str]], instruction: str) -> str:
    parts = [
        f"Below are {len(answers)} answers to the same question, labelled by source.",
        "",
        "Question:",
        _fence(question),
    ]
    for label, text in answers:
        parts += ["", f"[{label}]:", _fence(text)]
    parts += [
        "",
        "Merge them into one answer." + (" Follow this instruction from the user:" if instruction else ""),
    ]
    if instruction:
        parts.append(_fence(instruction))
    parts.append(
        "Mark where each part comes from with its source label in brackets, such as [A] or [B][C]. "
        "Write in the language of the question. Do not change any files."
    )
    return "\n".join(parts)


def parse_vote(text: str, order: list[str]) -> tuple[str, str]:
    """(answerer id, reason) from a judge's reply; ('', reply) when it named
    no answer it was shown. The reason is the reply without its VOTE line."""
    text = text or ""
    match = _VOTE_RE.search(text)
    if not match:
        return "", text.strip()[:_REASON_MAX]
    number = int(match.group(1))
    vote = order[number - 1] if 1 <= number <= len(order) else ""
    line_start = text.rfind("\n", 0, match.start()) + 1
    line_end = text.find("\n", match.end())
    before = text[:line_start].strip()
    after = text[line_end:].strip() if line_end >= 0 else ""
    reason = "\n".join(part for part in (before, after) if part)
    return vote, reason[:_REASON_MAX]


def _start(workspace: str, run_id: str, kind: str, answerer: Any, build: Any) -> dict[str, Any]:
    with arena.answer_lock:
        run = arena.load_run(workspace, run_id)
        if not arena.is_answer_run(run):
            raise ArenaError("not an answer-mode run")
        pool = run.setdefault("judges" if kind == "judge" else "merges", [])
        if len(pool) >= arena.MAX_EXTRAS:
            raise ArenaError(f"at most {arena.MAX_EXTRAS} per run")
        sid = f"{'J' if kind == 'judge' else 'M'}{len(pool) + 1}"
        slot = arena.new_answer_slot(answerer, sid, kind)
        prompt = build(run, slot)
        pool.append(slot)
        arena.save_run(run)
    return {"run": run, "slot": sid, "prompt": prompt}


def start_judge(workspace: str, run_id: str, answerer: Any) -> dict[str, Any]:
    def build(run: dict[str, Any], slot: dict[str, Any]) -> str:
        done = _finished(run)
        order = [c["id"] for c in done]
        random.SystemRandom().shuffle(order)
        slot["order"] = order
        slot["vote"] = ""
        slot["reason"] = ""
        by_id = {c["id"]: c["answer"] for c in done}
        return judge_prompt(run["task"], [by_id[cid] for cid in order])
    return _start(workspace, run_id, "judge", answerer, build)


def start_merge(workspace: str, run_id: str, answerer: Any, instruction: str) -> dict[str, Any]:
    instruction = (instruction or "").strip()[:_INSTRUCTION_MAX]

    def build(run: dict[str, Any], slot: dict[str, Any]) -> str:
        done = _finished(run)
        slot["instruction"] = instruction
        slot["sources"] = [c["id"] for c in done]
        return merge_prompt(run["task"], [(c["id"], c["answer"]) for c in done], instruction)
    return _start(workspace, run_id, "merge", answerer, build)
