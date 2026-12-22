"""evaluate(): classify + rule levels + user rules + taint + policy + audit, in one call."""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass

from . import policy, runtime, skill_checks
from .classify import LEVEL_ORDER, classify, prompt_subjects
from .taint import is_tainted

log = logging.getLogger(__name__)

EXCERPT_MAX = 300

# Hook support per vendor, per the plan's research table.
HOOK_SUPPORT = {
    v: "block" for v in ("claude", "codex", "copilot", "qwen")
} | {
    v: "none"
    for v in ("cursor", "grok", "kimi", "kilo", "opencode", "pi", "muse", "droid", "aider", "antigravity")
}


@dataclass(frozen=True)
class Decision:
    action: str
    level: str
    rule_ids: tuple[str, ...]
    reason: str
    tainted: bool
    # The rule the level comes from: the most severe one the verdict reported
    # ("user-deny:<id>" for the user's own deny pattern); "" when none did.
    top_rule: str = ""


_SECRET_PATTERNS = [
    (re.compile(r"\b(sk|pk|rk)-[A-Za-z0-9_\-]{12,}"), "<redacted>"),
    (re.compile(r"\b(ghp|gho|ghu|ghs|ghr|github_pat)_[A-Za-z0-9_]{12,}"), "<redacted>"),
    (re.compile(r"\bxox[abposr]-[A-Za-z0-9\-]{8,}"), "<redacted>"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "<redacted>"),
    (re.compile(r"\bey[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"), "<redacted>"),
    (re.compile(r"/bot[^/\s\"']+/"), "/bot<redacted>/"),
    (re.compile(r"(?i)(authorization:\s*(bearer|basic|token)\s+)\S+"), r"\1<redacted>"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{8,}"), r"\1<redacted>"),
    (re.compile(r"(?i)((?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key)\s*[=:]\s*)(['\"]?)[^\s'\"&]+"),
     r"\1\2<redacted>"),
    (re.compile(r"(?i)(--?(?:password|passwd|token|secret|api-key|apikey)(?:=|\s+))(['\"]?)[^\s'\"]+"),
     r"\1\2<redacted>"),
    (re.compile(r"(://[^/\s:@]+:)[^@\s/]+@"), r"\1<redacted>@"),
]


def redact(text: str) -> str:
    for pattern, repl in _SECRET_PATTERNS:
        text = pattern.sub(repl, text)
    return text


def excerpt_of(tool: str, tool_input: dict) -> str:
    raw = tool_input.get("command")
    if isinstance(raw, list):
        raw = " ".join(str(x) for x in raw)
    if not isinstance(raw, str):
        for key in ("file_path", "path", "notebook_path", "text"):
            if isinstance(tool_input.get(key), str):
                raw = tool_input[key]
                break
        else:
            try:
                raw = json.dumps(tool_input, ensure_ascii=False)
            except (TypeError, ValueError):
                raw = str(tool_input)
    text = redact(raw)
    return text if len(text) <= EXCERPT_MAX else text[: EXCERPT_MAX - 1] + "…"


def _by_severity(verdict, overrides: dict[str, str]) -> tuple[str, ...]:
    """The verdict's reasons, most severe rule first (ties keep their order):
    the answer names only three, and an opaque note found first must not
    push out the reason the call is asked about."""
    ranked = sorted(zip(verdict.rule_ids, verdict.reasons),
                    key=lambda p: -LEVEL_ORDER[policy.rule_level(p[0], overrides, verdict.level)[1]])
    return tuple(reason for _, reason in ranked)


def _reason(action: str, level: str, reasons: tuple[str, ...], source: str, tainted: bool, parseable: bool) -> str:
    what = "; ".join(reasons[:3]) or f"{level} risk"
    if action == "allow":
        return what if level != "normal" else "no dangerous pattern"
    if source in ("relay", "mcp_answer"):
        return f"{what} — needs confirmation at the computer, not from chat"
    if tainted:
        why = "this pane received external content"
        if not parseable:
            what = f"{what} (cannot be analysed statically)"
        return f"{what} — {why}; confirm locally"
    return f"{what} — confirm locally"


def evaluate(
    *, pane_id: str, vendor: str, tool: str, tool_input: dict, cwd: str,
    workspace: str, source: str = "local", record: bool = True,
) -> Decision:
    """``record=False`` only previews the decision: no audit row, no event."""
    try:
        return _evaluate(pane_id=pane_id, vendor=vendor, tool=tool, tool_input=tool_input,
                         cwd=cwd, workspace=workspace, source=source, record=record)
    except Exception as err:  # noqa: BLE001
        # Fail mode: while Guard is on, an approval from away from the computer
        # (a private or group chat, an agent through MCP) that could not be
        # screened is refused; the CLI's own hooks allow with a visible warning
        # so a guard bug never wedges every CLI. Guard off allows everything.
        log.warning("guard: evaluate failed (%s): %s", source, err, exc_info=True)
        closed = source in policy.REMOTE_ANSWER_SOURCES and not switched_off()
        action = "deny" if closed else "allow"
        reason = f"Navide Guard error, {'denied' if action == 'deny' else 'allowed'}: {err}"
        if record and (closed or not switched_off()):
            _emit_failure(pane_id, reason, action="deny" if action == "deny" else "error")
        return Decision(action, "normal", ("guard-error",), reason, False)


def switched_off() -> bool:
    """Whether the user turned Guard off. A failure that let an action through
    is then not announced: the switch is off, so the notice would read as Guard
    still checking. A switch that cannot be read, or was never read, counts
    as on: this runs on the event loop, so it reads only the in-memory value."""
    try:
        return runtime.enabled_cached() is False
    except Exception:  # noqa: BLE001
        return False


def _emit_failure(pane_id: str, reason: str, *, action: str = "error") -> None:
    """Make a guard error visible in the window: "error" = let through
    undecided (fail-open), "deny" = refused because of it (relay)."""
    try:
        runtime.emit("guard.decision", {
            "pane_id": pane_id, "action": action, "level": "normal", "reason": reason, "excerpt": "",
        })
    except Exception:  # noqa: BLE001 - already failing; the log line above stands
        log.warning("guard: could not report a guard error", exc_info=True)


def _evaluate(*, pane_id, vendor, tool, tool_input, cwd, workspace, source, record=True) -> Decision:
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    store = runtime.store()
    overrides, branches = store.grading()
    verdict = classify(tool, tool_input, cwd=cwd, workspace=workspace, protected_branches=branches)
    verdict = skill_checks.extend(store, verdict, tool, tool_input, cwd=cwd, workspace=workspace)
    excerpt = excerpt_of(tool, tool_input)
    graded = policy.apply_overrides(verdict.level, verdict.rule_ids, overrides)
    subject, rules = _subject(tool_input) or excerpt, store.rules_list()
    # A prompt is a whole box: a deny pattern is tried on the commands in it.
    deny_subjects = [subject, *prompt_subjects(subject)] if tool == "prompt" else None
    level, rule_ids = policy.apply_user_rules(graded, verdict.rule_ids, subject, rules, deny_subjects)
    tainted = is_tainted(pane_id)
    raised = policy.effective_level(level, parseable=verdict.parseable, tainted=tainted)
    level, rule_ids = policy.apply_taint_allow(graded, level, raised, rule_ids, subject, rules, source)
    enforced = policy.enforced(store.enabled(), source)
    action = policy.decide(level, source, tainted=tainted) if enforced else "allow"
    top = _top_rule(level, rule_ids, overrides, rules)
    if enforced and source == "relay_dm" and any(r.startswith("user-deny:") for r in rule_ids):
        # A private chat may allow any built-in level, but a block rule the user
        # set is what they asked Guard to stop: it holds there too, and the card
        # names it as what blocked, even where a built-in rule matched as well.
        action = "deny"
        top = next(r for r in rule_ids if r.startswith("user-deny:"))
    reason = _reason(action, level, _by_severity(verdict, overrides), source, tainted, verdict.parseable)
    if not enforced and level != "normal":
        reason = f"guard disabled; {reason}"
    decision = Decision(action, level, rule_ids, reason, tainted, top)
    if not record:
        return decision
    # Bookkeeping must never overturn the decision: an audit write failing
    # (database is locked) used to raise into evaluate()'s fail-open branch
    # and turn this ask/deny into an allow.
    # A taint raise an allow glob released (level != raised) is audited too.
    if level != "normal" or action != "allow" or level != raised:
        try:
            store.audit_add({
                "ts": time.time(), "pane_id": pane_id or "", "vendor": vendor or "", "source": source,
                "tool": tool or "", "excerpt": excerpt, "level": level, "action": action,
                "rule_ids": rule_ids, "tainted": tainted,
            })
        except Exception:  # noqa: BLE001
            log.warning("guard: audit write failed; decision %s stands", action, exc_info=True)
    if action != "allow":
        try:
            runtime.emit("guard.decision", {
                "pane_id": pane_id, "action": action, "level": level, "reason": reason, "excerpt": excerpt,
            })
        except Exception:  # noqa: BLE001
            log.warning("guard: decision event failed; decision %s stands", action, exc_info=True)
    return decision


def _top_rule(level: str, rule_ids: tuple[str, ...], overrides: dict[str, str], rules: list[dict]) -> str:
    """The first reported rule whose own level is the verdict's (a user deny
    pattern counts at its level), else the first rule; "" for a normal verdict."""
    if level == "normal" or not rule_ids:
        return ""
    levels = {f"user-deny:{r.get('id')}": r.get("level") if r.get("level") in ("critical", "high") else "critical"
              for r in rules if r.get("kind") == "deny"}
    for rule_id in rule_ids:
        own = levels.get(rule_id) or policy.rule_level(rule_id, overrides, level)[1]
        if own == level:
            return rule_id
    return rule_ids[0]


def _subject(tool_input: dict) -> str:
    """The string user rules match against: the command, else the path."""
    cmd = tool_input.get("command")
    if isinstance(cmd, list):
        return " ".join(str(x) for x in cmd)
    if isinstance(cmd, str):
        return cmd
    for key in ("file_path", "path", "notebook_path", "text"):
        if isinstance(tool_input.get(key), str):
            return tool_input[key]
    return ""
