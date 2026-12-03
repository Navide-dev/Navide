"""The server instructions, with the agent-instruction fragments of plugins.

A package may declare ``agentInstructions`` (plugin-development-v2,
0.2.53): plain text for agents, disclosed on its install card. The Host sends
each enabled package's fragment with the agent-tools snapshot, and the core's
instructions become:

    <core text> + one labelled block per fragment, sorted by plugin id

A fragment never replaces or edits core text, with one exception kept for a
single version: the legacy Plans paragraphs (what plan documents are, when and
how to use the plan_* tools, figures) stay in the core text until the bundled
``navide.plans`` package declares its own fragment, and only then leave it, so
Plans guidance is never shown twice or not at all. With no fragment at all the
instructions are exactly what they were, byte for byte.
"""

from __future__ import annotations

import re
from typing import Any

#: Longest fragment accepted, in UTF-16 code units (the TypeScript twin's
#: ``AGENT_INSTRUCTIONS_MAX_LENGTH``).
MAX_LENGTH = 4000
PLANS_PLUGIN_ID = "navide.plans"

#: Control characters other than LF and TAB, the line and paragraph separators,
#: and the invisible characters of the agent-tools text rule.
_FORBIDDEN = re.compile(
    "[\u0000-\u0008\u000b-\u001f\u007f-\u009f  "
    "­͏؜᠎​-‏‪-‮⁠-⁩︀-️﻿\U000e0000-\U000e007f]"
)

#: Where the legacy Plans paragraphs start and end in the core text. The
#: workspace_path paragraph between them is about every tool, so it stays.
_PLANS_HEAD_END = "workspace_path: omit it."
_PLANS_USAGE_START = "When to use:"
_PLANS_USAGE_END = "Talking to other CLI panes:"


def is_valid_fragment_text(value: Any) -> bool:
    """Non-empty plain text of at most MAX_LENGTH code units, no control or invisible characters."""
    return (
        isinstance(value, str)
        and value.strip() != ""
        and len(value.encode("utf-16-le", "surrogatepass")) // 2 <= MAX_LENGTH
        and _FORBIDDEN.search(value) is None
    )


def without_plans_paragraphs(core: str) -> str:
    """``core`` with the legacy Plans paragraphs taken out."""
    head = core.index(_PLANS_HEAD_END)
    usage = core.index(_PLANS_USAGE_START)
    rest = core.index(_PLANS_USAGE_END)
    return core[head:usage] + core[rest:]


def fragment_label(fragment: dict[str, Any]) -> str:
    kind = "bundled" if fragment.get("bundled") is True and fragment["pluginId"].startswith("navide.") else "third-party"
    return f"[agent instructions from {kind} Navide plugin {fragment['pluginId']} v{fragment['pluginVersion']}]"


def assemble(core: str, fragments: list[dict[str, Any]]) -> str:
    """The instructions served for ``core`` and the applied ``fragments``."""
    if not fragments:
        return core
    from agent_team_backend.mcp_server.plugin_agent_tools import neutralize_plugin_text

    ordered = sorted(fragments, key=lambda fragment: fragment["pluginId"])
    plans_declared = any(
        fragment["pluginId"] == PLANS_PLUGIN_ID and fragment.get("bundled") is True for fragment in ordered
    )
    text = without_plans_paragraphs(core) if plans_declared else core
    blocks = [f"{fragment_label(fragment)}\n{neutralize_plugin_text(fragment['text'])}" for fragment in ordered]
    return "\n\n".join([text, *blocks])
