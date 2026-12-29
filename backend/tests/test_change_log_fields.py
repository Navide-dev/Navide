"""Every field a change's record holds has words on the page that lists the
changes, or is one the page leaves out (lib/changeLog.ts): a field's own name
is never what the user reads."""

from __future__ import annotations

import ast
import json
import re
from functools import reduce
from pathlib import Path

from agent_team_backend import mcp_settings, settings_bundle
from agent_team_backend.group_chat_store import UPDATABLE
from agent_team_backend.mcp_server.server import _job_snapshot
from agent_team_backend.mcp_server.window_admin_tools import _UPDATE_SETTINGS
from agent_team_backend.plugins.builtin.navide_plans.plan_tools import PLAN_STAGES

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend/agent_team_backend"
PAGE = (ROOT / "src/renderer/src/lib/changeLog.ts").read_text(encoding="utf-8")
SOURCES = [*sorted((BACKEND / "mcp_server").glob("*.py")), BACKEND / "skills/skills_tools.py",
           BACKEND / "plugins/builtin/navide_plans/plan_tools.py"]

#: The only thing to read in its record, so its value is shown with no name.
ALONE = {"allowed", "mode", "pinned", "real_path", "strict", "ttl_days", "unattended", "value"}
#: Told by the page's own rules (entries()): how an import went, a new key, a plugin request.
RULED = {"action", "key", "status"}
_JOB = set(_job_snapshot({})) - {"schedule", "action", "policy"} | {
    "schedule", "until", "pane_id", "pane_name", "commander_id", "text", "pipeline_id", "pipeline_name", "task",
    "catch_up", "max_runs_per_day", "timeout_s", "heavy"}
_SERVER = {f for server in (mcp_settings.MCPStdioServerSetting, mcp_settings.MCPHttpServerSetting)
           for f in server.model_fields}
_STAGE = {"stage", "approvedAt"}
#: Records built elsewhere than where they are recorded, and what they hold: by
#: the function that records it and how it is written there, so that a name used
#: before says nothing of a new place.
BUILT: dict[tuple[str, str], set[str]] = {
    ("channel_tools._item_result", "after"): {
        "platform", "account", "chat_id", "thread_id", "mode", "title", "verbosity", "pane_id", "pane",
        "workspace_path", "why", "group_chat_id", "group_chat"},  # a chat bound to a pane
    ("gated_admin_tools._save_mcp", "after"): _SERVER,
    ("gated_admin_tools._save_mcp", "before"): _SERVER,
    ("gated_admin_tools.cli_account_add", "after"): {"id", "agentKey", "name", "scope"},
    ("gated_admin_tools.group_chat_update", "before"): set(UPDATABLE),
    ("gated_admin_tools.group_chat_update", "{key: view.get(key) for key in changes}"): set(UPDATABLE),
    ("gated_admin_tools.memory_save", "kept"): {"text"},
    ("gated_admin_tools.skills_save", "await asyncio.to_thread(_skill_text, name, revision) or {}"): {
        "name", "description", "allowed-tools", "disallowed-tools", "user-invocable", "disable-model-invocation",
        "model", "effort", "context", "body"},
    ("gated_admin_tools.skills_save", "old or {}"): set(),
    ("gated_system_tools.scheduler_system_remove", "before"): {
        "command", "hidden_args", "schedule", "location", "content", "loaded"},
    ("gated_system_tools.share_export",
     "{scope: settings_bundle.selected_ids(selection, scope) for scope in settings_bundle.SCOPES}"):
        set(settings_bundle.SCOPES),
    ("gated_system_tools.share_import_apply", "now"): {
        "text", "name", "icon", "description", "prompt", "resumePrompt", "maxTurns", "category", "enabled",
        "isDefault"},  # a prompt; a server and a skill's files are above, or named by the user
    ("plan_tools._gated_plan_change", "arguments"): set(),  # its callers' arguments, read below
    ("plan_tools._through_gate", "kept"): _STAGE,
    ("plan_tools._through_gate", "before"): _STAGE,
    ("plan_tools.plan_add_todo", "after"): set(),  # where it goes, not a record
    ("plan_tools.plan_set_block", "after"): set(),  # the same
    ("plugin_admin_tools._switch", "args"): {"strict", "allowed", "enabled", "expectedDigest", "expectedFolder"},
    ("server._gated_job_change", "_job_snapshot(after)"): _JOB,
    ("server._gated_job_change", "before"): _JOB,
    ("server.preview_clear", "cutoff"): set(),  # a page of the message log, not a record
    ("server.preview_clear", "cutoff or 0"): set(),
    ("ui_parity_tools.cli_reorder_pane", "before_id"): set(),
    ("window_admin_tools", "settings"): set(_UPDATE_SETTINGS),
}


def _listed(name: str) -> set[str]:
    """The names in ``const name`` of the page's module."""
    body = re.search(rf"const {name}\b[^=]*= (?:new Set\(\[|\{{)\n(.*?)\n[\]}}]", PAGE, re.S)
    assert body, name
    return {a or b for a, b in re.findall(r"(?:^|[,\s])(?:'([^']+)'|(\w+))(?=:|,|$)" if name == "BOOKKEEPING"
                                          else r"(?:'([^']+)'|(\w+)): '", body[1])}


def _recorded(sources: dict[str, str]) -> tuple[set[str], set[tuple[str, str]]]:
    """(the field names written out where a change is recorded, the rest as (function, code))."""
    names: set[str] = set()
    code: set[tuple[str, str]] = set()
    where = ""

    def take(node: ast.AST) -> None:
        if isinstance(node, ast.IfExp):
            take(node.body)
            take(node.orelse)
        elif isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if key is None:
                    take(value)
                elif isinstance(key, ast.Constant):
                    names.add(key.value)
                else:
                    code.add((where, ast.unparse(node)))
        elif not isinstance(node, ast.Constant):
            code.add((where, ast.unparse(node)))

    for module, source in sources.items():
        for top in ast.parse(source).body:
            where = f"{module}.{getattr(top, 'name', '')}"
            for node in ast.walk(top):
                if isinstance(node, ast.Dict):
                    for key, value in zip(node.keys, node.values):
                        if isinstance(key, ast.Constant) and key.value in ("before", "after"):
                            take(value)
                elif isinstance(node, ast.Call):
                    called = getattr(node.func, "attr", getattr(node.func, "id", ""))
                    if called == "record_first" and isinstance(node.args[0], ast.Dict):
                        for value in node.args[0].values:
                            take(value)
                    elif called == "_gated_plan_change":  # its arguments are the record
                        names.update(key.value for key in node.args[7].keys)
                    elif called in ("update", "dict"):
                        for word in node.keywords:
                            if word.arg in ("before", "after"):
                                take(word.value)
    return names, code


def _sources() -> dict[str, str]:
    return {path.stem: path.read_text(encoding="utf-8") for path in SOURCES}


def test_every_recorded_field_has_words_or_is_left_out() -> None:
    names, code = _recorded(_sources())
    # A record built in a new way says here what it holds.
    assert code <= set(BUILT), f"add what these hold to BUILT: {sorted(code - set(BUILT))}"
    names |= set().union(*BUILT.values())
    known = _listed("LABELS") | _listed("BOOKKEEPING") | ALONE | RULED
    assert names <= known, f"add these to LABELS or BOOKKEEPING in lib/changeLog.ts: {sorted(names - known)}"


def test_a_new_place_that_records_by_an_old_name_is_not_taken_as_known() -> None:
    new = "def new_tool():\n    return {'before': before, 'after': after}\n"
    _names, code = _recorded({**_sources(), "new_tools": new})
    assert code - set(BUILT) == {("new_tools.new_tool", "before"), ("new_tools.new_tool", "after")}


def test_every_word_for_a_field_is_there_in_every_language() -> None:
    labels = PAGE[PAGE.index("const LABELS"):PAGE.index("export const NOTHING_TO_READ")]
    keys = re.findall(r": '([\w.-]+\.[\w.-]+)'", labels)
    assert len(keys) == len(_listed("LABELS"))
    files = sorted((ROOT / "src/renderer/src/i18n/locales").glob("*.json"))
    assert len(files) == 11
    for file in files:
        words = json.loads(file.read_text(encoding="utf-8"))
        for key in keys:
            assert reduce(lambda held, part: held[part], key.split("."), words), (file.name, key)


def test_every_word_for_a_value_is_there_in_every_language() -> None:
    table = PAGE[PAGE.index("const VALUES"):PAGE.index("export const NOTHING_TO_READ")]
    keys = [words + code for words, codes in re.findall(r"\['([\w.-]+)', \[([^\]]+)\]\]", table)
            for code in re.findall(r"'([\w-]+)'", codes)]
    assert len(keys) == 25
    for file in sorted((ROOT / "src/renderer/src/i18n/locales").glob("*.json")):
        # The page has the shared words as well as its own.
        held = [json.loads(path.read_text(encoding="utf-8"))
                for path in (file, ROOT / "packages/plugin-ui/src/foundation/i18n/locales" / file.name)]
        for key in keys:
            assert any(reduce(lambda part, name: part.get(name) if isinstance(part, dict) else None,
                              key.split("."), words) for words in held), (file.name, key)
    stages = re.search(r"stage: \['pane.plans.stage-', \[([^\]]+)\]", table)
    assert stages and set(re.findall(r"'([\w-]+)'", stages[1])) == PLAN_STAGES
