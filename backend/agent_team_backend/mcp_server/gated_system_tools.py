"""Tools for more of what the user manages in Navide's window (0.2.57): the
machine's system scheduled jobs, webhook triggers, chat bindings, the
account switch when quota runs out, share links and settings bundles.

Every change goes through the change gate (change_gate.run), as in
gated_admin_tools: with a ``user_instruction`` receipt for an instruction the
user gave this pane it runs at once; without one the user is asked first in
Navide. Each calls the same functions the window's WS handler does. No answer
carries a webhook key, a GitHub secret or an env or header value.

Registered on the core server by the import at the end of server.py, right
after gated_admin_tools, so the tools/list order before them stays unchanged.
"""

from __future__ import annotations

import asyncio
import plistlib
import re
import time
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import Context

from . import server as core

# gated_admin_tools imports server, which imports this module: its helpers
# are looked up when called, so either module may be imported first.


def _actor(*args: Any, **kwargs: Any) -> Any:
    from .gated_admin_tools import _actor as actor
    return actor(*args, **kwargs)


def _bad(*args: Any, **kwargs: Any) -> Any:
    from .gated_admin_tools import _bad as bad
    return bad(*args, **kwargs)


def _caller(*args: Any, **kwargs: Any) -> Any:
    from .gated_admin_tools import _caller as caller
    return caller(*args, **kwargs)


def _gated(*args: Any, **kwargs: Any) -> Any:
    from .gated_admin_tools import _gated as gated
    return gated(*args, **kwargs)


def _pane_name(*args: Any, **kwargs: Any) -> Any:
    from .gated_admin_tools import _pane_name as pane_name
    return pane_name(*args, **kwargs)


#: Where a target whose workspace is unknown is checked: never the caller's,
#: so the user is always asked about it.
_UNKNOWN_WORKSPACE = "(unknown workspace)"


# ── system scheduled jobs ───────────────────────────────────────────────────


@core.server.tool()
async def scheduler_system_list(ctx: Context) -> dict:
    """List this machine's system scheduled jobs: the user's crontab entries
    and macOS LaunchAgents, as Navide's Schedule panel shows them. Read-only.

    Returns {ok, platform, crontab: {supported, entries: [{name, schedule,
    command, raw, enabled}]}, launch_agents: {supported, agents: [{label,
    name, plist_path, scope, managed, loaded, running, ...}]}}. Only a
    LaunchAgent with managed true can be changed; a crontab entry is picked
    by its raw line, a LaunchAgent by its label.
    """
    from agent_team_backend import executions_service

    _caller_, failure = _caller(ctx)
    if failure:
        return failure
    return {"ok": True, **await executions_service.list_executions()}


def _program(plist_path: str) -> str:
    """A LaunchAgent's command line, from its plist ("" when unreadable)."""
    try:
        with open(plist_path, "rb") as handle:
            data = plistlib.load(handle)
    except (OSError, ValueError, plistlib.InvalidFileException):
        return ""
    args = data.get("ProgramArguments")
    if isinstance(args, list) and args:
        return " ".join(str(arg) for arg in args)
    return str(data.get("Program") or "")


def _shown_command(command: str) -> dict[str, Any]:
    """A command line as the card shows it: arguments that look like a
    secret are masked the way mcp_list masks MCP server args, since the card
    can also go to the user's chat; `hidden_args` names the masked ones
    (1-based, the program not counted)."""
    import shlex

    from agent_team_backend import native_mcp

    try:
        parts = tuple(shlex.split(command))
    except ValueError:
        parts = tuple(command.split())
    shown = native_mcp._mask_args(parts)
    return {"command": " ".join(shown), "hidden_args": hidden_args(shown[1:], parts[1:]),
            **in_window(shown[:1], shown[1:], parts[1:])}


def in_window(program: Any, shown: Any, original: Any) -> dict[str, Any]:
    """What the card on this computer says instead, when an argument masked
    whole is a command line ("sh -c <line>"): only the values in it are masked,
    where they can be told apart. A chat and a phone have it masked whole."""
    from agent_team_backend import native_mcp

    here = [a != b and i and re.fullmatch(r"-[A-Za-z]*c", original[i - 1]) and native_mcp.mask_command_line(b) or a
            for i, (a, b) in enumerate(zip(shown, original))]
    if here == list(shown):
        return {}
    return {"in_window": {"command": " ".join([*program, *here]), "hidden_args": hidden_args(here, original)}}


def hidden_args(shown: Any, original: Any) -> list[int]:
    """The 1-based positions of the arguments masking changed."""
    return [index for index, (a, b) in enumerate(zip(shown, original), start=1) if a != b]


#: Environment names that never hold a credential.
_PLAIN_ENV = frozenset({"HOME", "LANG", "LOGNAME", "PATH", "SHELL", "TMPDIR", "TZ", "USER"})
_MAY_BE_SECRET = re.compile(
    r"pass(word|wd|phrase)|secret|token|api.?key|bearer|authorization|credential|cookie|private.?key"
    r"|://|(?<!\S)-[uUpH]|(?<!\S)-[ak][\s=]+[^\s/~.-]"
    r"|(?<!\S)--?(user|header|auth|key|pw|pwd|pass|pin|sig|cred)(?![A-Za-z])", re.IGNORECASE)
_NUMBER = re.compile(r"[\d*/,:.-]{1,6}")
_OPTION = re.compile(r"-[A-Za-z]{1,3}|--[A-Za-z][A-Za-z-]{0,40}")
_PATH = re.compile(r"(?:~|\.{1,2}|\$HOME)?(?:/[\w.+@-]*)+")
_WORD = re.compile(r"[\w.+-]{1,60}")
#: What long random text looks like, in a file name too.
_RANDOM = re.compile(r"(?<![A-Za-z0-9_-])(?=[A-Za-z_-]*\d)[A-Za-z0-9_-]{20,}")
#: The keys of a plist that hold words of their own, and what may stand there.
_PLIST_TEXT = re.compile(r"[\w .:/~+@-]{0,200}")


def _plain_value(text: str) -> bool:
    """A path, several of them, a number, or a plain word of an environment
    name that holds no credential."""
    return not _RANDOM.search(text) and all(
        _PATH.fullmatch(part) or _WORD.fullmatch(part) for part in text.split(":"))


def _plain_argument(text: str) -> bool:
    """Only a path, an option or a number is taken for no secret: a password
    given bare looks like any other word."""
    name, eq, value = text.partition("=")
    if eq and _OPTION.fullmatch(name):
        return bool(_NUMBER.fullmatch(value) or _PATH.fullmatch(value)) and not _RANDOM.search(value)
    if eq and name in _PLAIN_ENV:
        return _plain_value(value)
    return bool(_NUMBER.fullmatch(text) or _OPTION.fullmatch(text) or _PATH.fullmatch(text)) and not _RANDOM.search(text)


def _plain_command(command: str) -> bool:
    """Whether a command line holds nothing but programs, paths, options and
    numbers. The first word of each part is the program it runs."""
    import shlex

    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split, lexer.commenters = True, ""
    try:
        words = list(lexer)
    except ValueError:
        return False
    program = True
    for word in words:
        if set(word) <= set("();<>|&"):
            program = not set(word) & set("<>")
        elif _plain_argument(word):
            # NAME=value goes before the program.
            program = program and word.partition("=")[0] in _PLAIN_ENV
        elif program and _WORD.fullmatch(word) and not _RANDOM.search(word):
            program = False
        else:
            return False
    return True


def _plain_job(data: Any) -> bool:
    """The same of a LaunchAgent: what it runs, and every other text in it."""
    if not isinstance(data, dict):
        return False
    args = data.get("ProgramArguments") or []
    env = data.get("EnvironmentVariables") or {}
    if not isinstance(args, list) or not all(isinstance(arg, str) for arg in args) or not isinstance(env, dict):
        return False
    if set(env) - _PLAIN_ENV or not all(isinstance(value, str) and _plain_value(value) for value in env.values()):
        return False
    for n, arg in enumerate(args):
        # The program itself, or a command line handed to a shell.
        if not (_plain_command(arg) if n == 0 or " " in arg.strip() else _plain_argument(arg)):
            return False
    rest = {key: value for key, value in data.items() if key not in ("ProgramArguments", "EnvironmentVariables")}
    return all(_PLIST_TEXT.fullmatch(text) and not _RANDOM.search(text) for text in _strings(rest))


def _strings(value: Any) -> list[str]:
    """Every string in a plist, its keys too."""
    if isinstance(value, dict):
        return [s for pair in value.items() for part in pair for s in _strings(part)]
    if isinstance(value, list):
        return [s for part in value for s in _strings(part)]
    if isinstance(value, (bytes, bytearray)):
        return ["secret"]  # unreadable here: taken as one
    return [value] if isinstance(value, str) else []


def _kept_content(kind: str, target: str, detail: dict[str, Any]) -> str:
    """The whole of a job, for the record to put it back from: the crontab
    line, or the plist as XML. "" when it may hold a secret, which the record
    must not keep, or cannot be read."""
    from agent_team_backend import executions_service, guard_off

    if kind == "crontab":
        texts, content = [target], target
        plain = executions_service._DISABLED_RE.sub("", target.strip(), count=1).strip()
        # The schedule: a word like @daily, or five fields.
        parts = plain.split(None, 1 if plain.startswith("@") else 5)
        ok = _plain_command(parts[-1]) if len(parts) in (2, 6) else False
    else:
        try:
            with open(str(detail.get("location") or ""), "rb") as handle:
                data = plistlib.load(handle)
            content = plistlib.dumps(data).decode("utf-8")
        except (OSError, ValueError, TypeError, OverflowError, plistlib.InvalidFileException):
            return ""
        ok = _plain_job(data)
        # An option stands before its value: the arguments are looked at as one.
        texts = [" ".join(data.get("ProgramArguments") or []), *_strings(data)] if ok else []
    if not ok or detail.get("hidden_args") or any(_MAY_BE_SECRET.search(text) for text in texts) or not guard_off.may_keep(content):
        return ""
    return content


def _job_label(entry: dict[str, Any], shown: dict[str, Any]) -> str:
    """A crontab entry's name; one read off a NAME=value may be a secret, so
    the program after it names the job."""
    name = str(entry.get("name") or "")
    if name and "=" not in name:
        return name
    words = [word for word in str(shown["command"]).split() if "=" not in word]
    return words[0].rsplit("/", 1)[-1] if words else "crontab"


async def _system_job(kind: str, target: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """(card target, None) for a listed job, or (None, error answer)."""
    from agent_team_backend import executions_service

    if kind not in ("crontab", "launchagent") or not isinstance(target, str) or not target.strip():
        return None, _bad("kind must be crontab or launchagent, with the target scheduler_system_list gives")
    listing = await executions_service.list_executions()
    if kind == "crontab":
        entry = next((e for e in listing["crontab"].get("entries") or [] if e.get("raw") == target), None)
        if entry is None:
            return None, _bad("no crontab entry has that raw line", "NOT_FOUND")
        shown = _shown_command(str(entry.get("command") or target))
        return {"id": executions_service.crontab_id(target), "label": _job_label(entry, shown),
                "enabled": entry.get("enabled") is True,
                "detail": {**shown, "schedule": entry.get("schedule") or ""}}, None
    agent = next((a for a in listing["launch_agents"].get("agents") or [] if a.get("label") == target), None)
    if agent is None:
        return None, _bad("no LaunchAgent has that label", "NOT_FOUND")
    if not agent.get("managed"):
        return None, _bad(f"{target} is a system-level launchd job: it is read-only here", "READ_ONLY")
    command = await asyncio.to_thread(_program, str(agent.get("plist_path") or ""))
    return {"id": f"launchagent:{target}", "label": str(agent.get("name") or target),
            "enabled": agent.get("loaded") is True,
            "detail": {**_shown_command(command), "location": agent.get("plist_path") or ""}}, None


async def _system_job_done(change: Any) -> dict[str, Any]:
    from agent_team_backend import app, executions_service
    from agent_team_backend.ipc import make_event

    try:
        await change()
    except executions_service.ExecutionsError as err:
        return {"ok": False, "error": str(err)}
    # Every window rescans, the Schedule panel included.
    await app.broadcast(make_event("executions.changed", {}))
    return {"ok": True}


@core.server.tool()
async def scheduler_system_set_enabled(kind: str, target: str, enabled: bool, ctx: Context,
                                       user_instruction: str = "") -> dict:
    """Turn a system crontab entry or macOS LaunchAgent on or off, as
    Navide's Schedule panel does. This is machine-wide, not per workspace.

    kind: "crontab" or "launchagent"; target: the entry's raw line or the
    LaunchAgent's label (scheduler_system_list). A crontab entry is turned
    off by commenting it out. Returns {ok, status: "executed"} or {ok:
    false, error, error_code?}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import executions_service

    caller, failure = _caller(ctx)
    if failure:
        return failure
    if not isinstance(enabled, bool):
        return _bad("enabled must be true or false")
    card, failure = await _system_job(kind, target)
    if failure:
        return failure

    async def change() -> None:
        if kind == "crontab":
            await executions_service.set_crontab_enabled(target, enabled)
        else:
            await executions_service.set_launch_agent_enabled(target, enabled)

    async def apply_one() -> dict[str, Any]:
        now, _gone = await _system_job(kind, target)
        out = await _system_job_done(change)
        return {**out, "before": {"enabled": (now or card)["enabled"]}, "after": {"enabled": enabled}} \
            if out["ok"] else out

    job_kind = "execution.enable" if enabled else "execution.disable"
    return await _gated(caller, job_kind, f"{'Enable' if enabled else 'Disable'} {kind} job {card['label']}",
                        card, "", user_instruction, apply_one)


@core.server.tool()
async def scheduler_system_remove(kind: str, target: str, ctx: Context, user_instruction: str = "") -> dict:
    """Permanently remove a system crontab entry or macOS LaunchAgent, as
    Navide's Schedule panel does (a LaunchAgent is unloaded and its plist
    deleted). This is machine-wide and cannot be undone.

    kind: "crontab" or "launchagent"; target: the entry's raw line or the
    LaunchAgent's label (scheduler_system_list). Returns {ok, status:
    "executed"} or {ok: false, error, error_code?}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import change_gate, executions_service

    caller, failure = _caller(ctx)
    if failure:
        return failure
    card, failure = await _system_job(kind, target)
    if failure:
        return failure

    content = await asyncio.to_thread(_kept_content, kind, target, card["detail"])
    card["kept"] = bool(content)

    async def change() -> None:
        if kind == "crontab":
            await executions_service.remove_crontab_entry(target)
        else:
            await executions_service.remove_launch_agent(target)

    async def apply_one() -> dict[str, Any]:
        # As it is when it goes: a card may have waited a while.
        now, _gone = await _system_job(kind, target)
        held = await asyncio.to_thread(_kept_content, kind, target, (now or card)["detail"])
        if content and not held and change_gate.unasked():
            return {"ok": False, "error": "the job changed since; look at it again", "error_code": "CHANGED"}
        # What may hold a secret is not recorded, its command included; what is
        # for the card on this computer alone never is.
        shown = {k: v for k, v in card["detail"].items() if k != "in_window"}
        before = {"kind": kind, **{k: v for k, v in shown.items() if held or k in ("schedule", "location")},
                  **({"content": held, "loaded": (now or card)["enabled"]} if held else {})}
        await change_gate.record_first({card["id"]: before})
        out = await _system_job_done(change)
        return {**out, "after": {"removed": True}} if out["ok"] else out

    return await _gated(caller, "execution.remove", f"Remove {kind} job {card['label']}", card, "",
                        user_instruction, apply_one)


# ── webhook triggers ────────────────────────────────────────────────────────

_KEY_NOTE = ("The key is shown to no one. To call this trigger, the user replaces its key in Navide's "
             "Webhook settings, which shows the new key once.")


async def _trigger(trigger_id: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    from agent_team_backend import webhook_ws

    service = webhook_ws._service()
    trigger = next((t for t in await asyncio.to_thread(service.store.list) if t["id"] == str(trigger_id or "")),
                   None)
    if trigger is None:
        return None, _bad("no such trigger", "NOT_FOUND")
    return trigger, None


async def _starts(pipeline_id: str) -> dict[str, str]:
    """The name of the pipeline a trigger starts, for a card and for what the
    user is told after: nothing for one that is gone or has no name."""
    from agent_team_backend import webhook_ws

    record = await asyncio.to_thread(webhook_ws._service()._pipeline, str(pipeline_id or "")) or {}
    return {"pipeline": str(record["name"])} if record.get("name") else {}


def _trigger_card(trigger: dict[str, Any]) -> dict[str, Any]:
    return {"id": trigger["id"], "label": trigger["name"], "workspace": trigger["workspace"],
            "detail": {"workspace": trigger["workspace"], "source": trigger["kind"]}}


async def _trigger_change(work: Any) -> dict[str, Any]:
    from agent_team_backend import webhook_ws

    try:
        return {"ok": True, "value": await work}
    except webhook_ws.WebhookRefused as err:
        return {"ok": False, "error": err.message, "error_code": err.code}


@core.server.tool()
async def pipeline_webhook_list(ctx: Context) -> dict:
    """List the webhook triggers that start pipelines on this machine, as
    Navide's Webhook settings show them. Read-only; no key or secret is listed.

    Returns {ok, accepting, listening, triggers: [{id, name,
    workspace, pipeline_id, kind, enabled, unattended, per_minute, per_day,
    approval_timeout_min, github_events, form_fields, ...}]}.
    """
    from agent_team_backend import webhook_ws

    _caller_, failure = _caller(ctx)
    if failure:
        return failure
    status = await webhook_ws._status()
    return {"ok": True, "accepting": status["settings"]["enabled"], "listening": status["listening"],
            "triggers": status["triggers"]}


@core.server.tool()
async def pipeline_webhook_create(name: str, pipeline_id: str, ctx: Context, kind: str = "webhook",
                                  workspace_path: str = "", events: list[str] | None = None,
                                  fields: list[dict[str, Any]] | None = None, per_minute: int | None = None,
                                  per_day: int | None = None, approval_timeout_min: int | None = None,
                                  no_gate: bool = False, form_public: bool = False,
                                  user_instruction: str = "") -> dict:
    """Create a webhook trigger that starts a pipeline, as Navide's Webhook
    settings do. It starts turned off.

    kind: "webhook", "github" (events: the GitHub events that start a run)
    or "form" (fields: the form's fields); workspace_path defaults to your
    pane's. By default a run starts with an approval step and a form opens
    on this computer only. no_gate=true lets a run start without approval
    (the pipeline need not begin with an approval Gate); form_public=true
    (form only) lets the form open from outside this computer; the card
    says so (both follow user_instruction as below). The trigger's key or GitHub secret is never returned: the
    user replaces it in Navide's Webhook settings to see one.
    Returns {ok, status: "executed", trigger, problem, note} or {ok: false,
    error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import webhook_ws

    caller, failure = _caller(ctx)
    if failure:
        return failure
    if not isinstance(no_gate, bool) or not isinstance(form_public, bool):
        return _bad("no_gate and form_public must be true or false")
    if form_public and kind != "form":
        return _bad("form_public is for a form trigger")
    workspace = workspace_path or str(_actor(caller).get("workspace") or "")
    payload: dict[str, Any] = {"name": name, "pipeline_id": pipeline_id, "kind": kind, "workspace_path": workspace,
                               "events": list(events or []), "fields": list(fields or [])}
    for key, value in (("per_minute", per_minute), ("per_day", per_day),
                       ("approval_timeout_min", approval_timeout_min)):
        if value is not None:
            payload[key] = value

    # The window's acknowledgements, sent only with an option the card
    # discloses (webhook.create_unguarded).
    unguarded = no_gate or form_public
    if no_gate:
        payload["no_gate_ack"] = True
    if form_public:
        payload["form_public"] = True

    async def apply_one() -> dict[str, Any]:
        out = await _trigger_change(webhook_ws.create_trigger(payload))
        if not out["ok"]:
            return out
        trigger, _key, problem = out["value"]
        return {"ok": True, "trigger": trigger, "problem": problem, "note": _KEY_NOTE, "before": None,
                "after": {"id": trigger["id"], "name": trigger["name"], "kind": trigger["kind"]}}

    detail: dict[str, Any] = {"workspace": workspace, "source": kind, **await _starts(pipeline_id)}
    if no_gate:
        detail["unattended_warning"] = True
    if form_public:
        detail["public_warning"] = True
    return await _gated(caller, "webhook.create_unguarded" if unguarded else "webhook.create",
                        f"Create {kind} trigger {name!r}" + (" without approval" if no_gate else "")
                        + (" with a public form" if form_public else ""),
                        {"id": "new", "label": str(name), "detail": detail},
                        workspace, user_instruction, apply_one)


@core.server.tool()
async def pipeline_webhook_set_enabled(id: str, enabled: bool, ctx: Context, user_instruction: str = "") -> dict:
    """Turn a webhook trigger on or off, as Navide's Webhook settings do.

    id: the trigger's id (pipeline_webhook_list). Turning on needs a
    pipeline it can run (BINDING_REFUSED); a GitHub trigger on Linux is
    turned on in Navide (WEAK_KEY_ACK_REQUIRED).
    Returns {ok, status: "executed"} or {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import webhook_ws

    caller, failure = _caller(ctx)
    if failure:
        return failure
    if not isinstance(enabled, bool):
        return _bad("enabled must be true or false")
    trigger, failure = await _trigger(id)
    if failure:
        return failure

    asked_at_ms = int(time.time() * 1000)

    async def apply_one() -> dict[str, Any]:
        refused = await webhook_ws.set_trigger_enabled(trigger["id"], enabled, asked_at_ms=asked_at_ms)
        if refused is not None:
            return {"ok": False, "error": refused[1], "error_code": refused[0]}
        return {"ok": True, "before": {"enabled": trigger["enabled"]}, "after": {"enabled": enabled}}

    kind = "webhook.enable" if enabled else "webhook.disable"
    card = _trigger_card(trigger)
    if enabled:
        card["detail"].update(await _starts(trigger["pipeline_id"]))
    return await _gated(caller, kind, f"{'Turn on' if enabled else 'Turn off'} trigger {trigger['name']!r}",
                        card, trigger["workspace"], user_instruction, apply_one)


@core.server.tool()
async def pipeline_webhook_set_unattended(id: str, unattended: bool, ctx: Context, user_instruction: str = "") -> dict:
    """Turn a webhook trigger's "Run unattended" on or off, as its row on
    the Guard page (Settings → Security) does: unattended runs skip
    permission prompts.

    id: the trigger's id (pipeline_webhook_list). Turning it on lets runs
    act with nobody confirming their tool calls; the card says so. Both
    directions follow user_instruction as below.
    Returns {ok, status: "executed"} or {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a
    valid one it runs at once; without one the user is asked to confirm in
    Navide and the answer is {ok: true, status: "pending_confirmation",
    request_id}: follow it with change_request_status. Turning it on is
    refused for an instruction from a chat (Telegram, Discord, Slack), as
    switching Guard off is; its card is shown in Navide's window only.
    """
    from agent_team_backend import guard_fail_closed, webhook_ws

    caller, failure = _caller(ctx)
    if failure:
        return failure
    if not isinstance(unattended, bool):
        return _bad("unattended must be true or false")
    trigger, failure = await _trigger(id)
    if failure:
        return failure
    # Refused before any card: the user must never approve what then fails.
    if unattended and not guard_fail_closed.unattended_supported():
        return {"ok": False, "error": "not on this platform yet", "error_code": "UNATTENDED_UNSUPPORTED"}

    async def apply_one() -> dict[str, Any]:
        out = await _trigger_change(webhook_ws.set_trigger_unattended(trigger["id"], unattended))
        if not out.pop("ok"):
            return {"ok": False, **out}
        return {"ok": True, "before": {"unattended": trigger["unattended"]}, "after": {"unattended": unattended}}

    # The widening direction's card says what follows.
    kind = "webhook.unattended_on" if unattended else "webhook.attended"
    card = _trigger_card(trigger)
    if unattended:
        card["detail"].update(unattended_warning=True, **await _starts(trigger["pipeline_id"]))
    return await _gated(caller, kind, f"{'Run' if unattended else 'Stop running'} trigger {trigger['name']!r} unattended",
                        card, trigger["workspace"], user_instruction, apply_one)


@core.server.tool()
async def pipeline_webhook_rotate(id: str, ctx: Context, user_instruction: str = "") -> dict:
    """Replace a webhook trigger's key (a GitHub trigger's secret), as
    Navide's Webhook settings do: the old one stops working at once.

    id: the trigger's id (pipeline_webhook_list). The new key is never
    returned; the user replaces it again in Navide's Webhook settings to see
    one. Use it to cut off a key that may have leaked. Returns {ok, status:
    "executed", note} or {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import webhook_ws

    caller, failure = _caller(ctx)
    if failure:
        return failure
    trigger, failure = await _trigger(id)
    if failure:
        return failure

    async def apply_one() -> dict[str, Any]:
        out = await _trigger_change(webhook_ws.rotate_trigger(trigger["id"]))
        if not out.pop("ok"):
            return {"ok": False, **out}
        return {"ok": True, "note": _KEY_NOTE, "before": {"key": "replaced"}, "after": {"key": "new"}}

    return await _gated(caller, "webhook.rotate", f"Replace the key of trigger {trigger['name']!r}",
                        _trigger_card(trigger), trigger["workspace"], user_instruction, apply_one)


# ── chat bindings ───────────────────────────────────────────────────────────


@core.server.tool()
async def channels_unbind_many(pane_ids: list[str], ctx: Context, user_instruction: str = "") -> dict:
    """Unbind several panes from their chats at once, as the Channels page's
    bulk Unbind does; each chat is told it is no longer connected.

    pane_ids: panes with a chat (channels_bindings). Each binding is one
    item: counted toward the deletions one instruction may make, and the
    user may approve some and not others. Returns {ok, status: "executed",
    results: [{id, ok, error?}]} or {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import agent_messaging, change_gate, channels

    caller, failure = _caller(ctx)
    if failure:
        return failure
    if not isinstance(pane_ids, list) or not pane_ids or not all(isinstance(p, str) and p for p in pane_ids):
        return _bad("pane_ids must be a list of pane ids")
    manager = channels.get_manager()
    if manager is None:
        return {"ok": False, "error": "chat channels are not running", "error_code": "channels-not-running"}
    rows = {str(b.get("pane_id")): b for b in manager.bindings().get("bindings") or []}
    stored = {b.pane_id: b for b in manager.store.bindings()}
    missing = [p for p in dict.fromkeys(pane_ids) if p not in rows]
    if missing:
        return _bad(f"no chat is bound to {', '.join(missing)}", "NOT_FOUND")
    targets = []
    for pane_id in dict.fromkeys(pane_ids):
        row, pane = rows[pane_id], agent_messaging.get(pane_id)
        workspace = (pane.workspace_path if pane else "") or getattr(stored.get(pane_id), "workspace_path", "")
        chat = " · ".join(str(part) for part in (row.get("platform"), row.get("title")) if part)
        targets.append({"id": pane_id, "label": _pane_name(pane_id), "workspace": workspace or _UNKNOWN_WORKSPACE,
                        "detail": {"pane": _pane_name(pane_id), "chat": chat, "workspace": workspace}})

    async def apply(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = await manager.unbind_many([item["id"] for item in items])
        results = []
        for res in out.get("results") or []:
            row = rows.get(res["pane_id"], {})
            entry = {"id": res["pane_id"], "ok": bool(res.get("ok"))}
            if res.get("ok"):
                entry.update(before={"platform": row.get("platform"), "title": row.get("title")},
                             after={"unbound": True})
            else:
                entry["error"] = res.get("error") or "unbind failed"
            results.append(entry)
        return results

    answer = await change_gate.run(_actor(caller), "channel.remove", f"Unbind {len(targets)} panes from their chats",
                                   targets, str(_actor(caller).get("workspace") or ""), user_instruction or "", apply)
    return answer


# ── the account switch when quota runs out ──────────────────────────────────


@core.server.tool()
async def cli_failover_set_policy(mode: str, ctx: Context, user_instruction: str = "") -> dict:
    """Set what Navide does when a CLI account runs out of quota, as the
    account switch setting does: "off", "notify" (list the accounts to
    switch to; the default) or "auto" (switch automatically).

    Turning auto off withdraws automatic switches that have not moved
    credentials yet. cli_failover_state shows the result. Returns {ok,
    status: "executed", policy} or {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import app, quota_failover

    caller, failure = _caller(ctx)
    if failure:
        return failure
    if mode not in quota_failover.POLICY_MODES:
        return _bad(f"mode must be one of {', '.join(quota_failover.POLICY_MODES)}")
    before = app.quota_failover.store.policy().get("mode")

    async def apply_one() -> dict[str, Any]:
        try:
            # It tells every window itself.
            policy = await app.quota_failover.set_policy(mode)
        except quota_failover.FailoverRefused as err:
            return {"ok": False, "error": err.message, "error_code": err.code}
        return {"ok": True, "policy": policy, "before": {"mode": before}, "after": {"mode": mode}}

    return await _gated(caller, "failover.policy", f"Set the quota account switch to {mode}",
                        {"id": "policy", "label": mode}, "", user_instruction, apply_one)


# ── share links and settings bundles ────────────────────────────────────────


@core.server.tool()
async def share_rekey(link_id: str, ctx: Context, user_instruction: str = "") -> dict:
    """Replace one share link of this account with a new link to the same
    content, as Settings → Share links' New Link does (requires Navide Cloud):
    the old link stops opening.

    link_id: from share_list. Returns {ok, status: "executed", linkId, url,
    expiresAt, replaces, oldRevoked} — url is the new link to give out — or
    {ok: false, error}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import share_links

    if not core._share_cloud_ready():
        return {"ok": False, "error": core._SHARE_NEEDS_CLOUD}
    caller, failure = _caller(ctx)
    if failure:
        return failure

    async def listing(client: Any) -> dict:
        return {"links": await share_links.list_links(client)}

    links = await core._share_run(listing)
    if not links.get("ok"):
        return links
    link = next((row for row in links["links"] if row.get("linkId") == link_id), None)
    if link is None:
        return _bad("no share link of this account has that id", "NOT_FOUND")

    async def apply_one() -> dict[str, Any]:
        async def call(client: Any) -> dict:
            moved = await share_links.rekey(client, link_id)
            return {"linkId": moved.link_id, "url": moved.url, "expiresAt": moved.expires_at,
                    "replaces": link_id, "oldRevoked": moved.replaced}

        out = await core._share_run(call)
        # The audit keeps the ids, never the link (it carries the key).
        return {**out, "before": {"linkId": link_id}, "after": {"linkId": out["linkId"]}} if out.get("ok") else out

    return await _gated(caller, "share.rekey", f"Replace share link {link_id}",
                        {"id": link_id, "label": str(link.get("title") or link_id), "detail": {}}, "",
                        user_instruction, apply_one)


def _bundle_error(err: Any) -> dict[str, Any]:
    return {"ok": False, "error": err.message, "error_code": err.code}


def _mask_keys(bundle: dict[str, Any]) -> int:
    """Mask, in place, what looks like a credential in the args and URLs of
    ``bundle``'s MCP servers (env and header values are already left out);
    how many values were masked."""
    from agent_team_backend import native_mcp

    masked = 0
    items = ((bundle.get("scopes") or {}).get("mcp") or {}).get("items") or {}
    for server in items.values():
        if not isinstance(server, dict):
            continue
        shown = native_mcp.mask_server_row(server)
        if isinstance(server.get("args"), list):
            masked += sum(a != b for a, b in zip(server["args"], shown["args"]))
            server["args"] = shown["args"]
        if isinstance(server.get("url"), str):
            masked += server["url"] != shown["url"]
            server["url"] = shown["url"]
    return masked


@core.server.tool()
async def share_export(selection: dict[str, list[str]], ctx: Context, name: str = "", description: str = "",
                       user_instruction: str = "") -> dict:
    """Pack Prompts, MCP servers, Skills and instruction files into a
    settings bundle, as Settings → Sharing's Export does.

    selection: {"prompts" | "mcp" | "skills" | "memory": [item ids]}, the
    ids share_import_preview and the window's picker use. Secret values (env
    and header values) are left out, as in the window, and what looks like
    a key in an MCP server's args or URL is masked: `masked_keys` says how
    many, and whoever imports the bundle adds them back. Nothing is written
    to disk: the bundle comes back in the answer, to save where the user
    asks. Returns {ok, status: "executed", bundle, masked_keys} or {ok:
    false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import settings_bundle

    caller, failure = _caller(ctx)
    if failure:
        return failure
    if not isinstance(selection, dict):
        return _bad("selection must be an object", "INVALID_SELECTION")

    def build() -> dict[str, Any]:
        return settings_bundle.export_bundle(selection, name=str(name or ""), description=str(description or ""))

    try:
        # Built now as well, so the user is never asked about a bundle that cannot be made.
        sample = await asyncio.to_thread(build)
    except settings_bundle.BundleError as err:
        return _bundle_error(err)
    masked = _mask_keys(sample)

    async def apply_one() -> dict[str, Any]:
        try:
            bundle = await asyncio.to_thread(build)
        except settings_bundle.BundleError as err:
            return _bundle_error(err)
        return {"ok": True, "masked_keys": _mask_keys(bundle), "bundle": bundle, "before": None,
                "after": {scope: settings_bundle.selected_ids(selection, scope) for scope in settings_bundle.SCOPES}}

    detail: dict[str, Any] = {scope: settings_bundle.selected_ids(selection, scope)
                              for scope in settings_bundle.SCOPES}
    if masked:
        detail["masked_keys"] = masked
    return await _gated(caller, "share.export", f"Export settings bundle {name!r}",
                        {"id": "bundle", "label": str(name or "bundle"), "detail": detail}, "", user_instruction, apply_one)


@core.server.tool()
async def share_import_preview(bundle: dict[str, Any], ctx: Context) -> dict:
    """Show what importing a settings bundle would do, item by item, as
    Settings → Sharing's Import preview does. Read-only: writes nothing.

    Returns {ok, items: [{scope, id, action: "create" | "overwrite" |
    "skip", reason, summary?}]} or {ok: false, error, error_code}.
    """
    from agent_team_backend import settings_bundle

    _caller_, failure = _caller(ctx)
    if failure:
        return failure
    try:
        rows = await asyncio.to_thread(settings_bundle.preview_import, bundle)
    except settings_bundle.BundleError as err:
        return _bundle_error(err)
    return {"ok": True, "items": rows}


def _runs_command(server: Any) -> bool:
    return isinstance(server, dict) and (server.get("transport") or "stdio") == "stdio"


def _here_now(parsed: dict[str, Any], keys: list[tuple[str, str]]) -> dict[tuple[str, str], Any]:
    """What importing these (scope, id) would write over, whole, for the
    record; None where nothing is. One it may not hold whole is left out."""
    from agent_team_backend import app, guard_off, settings_bundle, sync_scopes

    from agent_team_backend.skills_store import SkillsStoreError

    from .gated_admin_tools import _keeps_secrets, _public_server

    local = {scope: settings_bundle._local_state(scope) for scope, _ in keys}
    out: dict[tuple[str, str], Any] = {}
    for scope, name in keys:
        here = local[scope].get(name)
        try:
            if scope == "memory":
                # Not from the listing, which leaves out a file it cannot read.
                path = Path(sync_scopes.MemoryScope._resolve(name) or "")
                here = {"text": path.read_bytes().decode("utf-8")} if path.exists() else None
            elif scope == "skills" and (app.skills_store.root / name).exists():
                files, folder = app.skills_store.export_content(name) or {}, app.skills_store.root / name
                there = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_symlink() or p.is_file()}
                if there - {".navide"} != set(files) or any(f["t"] != "text" for f in files.values()):
                    continue
                here = {"files": files}
            elif scope == "mcp" and here is not None:
                if not _keeps_secrets(here, settings_bundle.restore_secrets(parsed["mcp"][name], here)):
                    continue
                here = _public_server(here)
        except (AttributeError, OSError, ValueError, SkillsStoreError):
            continue
        # A server is masked already, and its mask would read as a secret.
        if here is None or scope == "mcp" or guard_off.may_keep(*_strings(here)):
            out[scope, name] = here
    return out


@core.server.tool()
async def share_import_apply(bundle: dict[str, Any], selection: dict[str, list[str]], ctx: Context,
                             user_instruction: str = "") -> dict:
    """Import the chosen items of a settings bundle (Prompts, MCP servers,
    Skills, instruction files), as Settings → Sharing's Import does.

    selection: {"prompts" | "mcp" | "skills" | "memory": [item ids]} from
    share_import_preview; each item is one the user may approve or not. A
    bundle that brings an MCP server that runs a command on this machine
    shows that command on its card. Returns {ok, status:
    "executed", results: [{id, ok, action, reason?, error?}]} (action "skip":
    not imported, reason says why) or {ok: false, error, error_code}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a valid one it runs at once; without one the user is
    asked to confirm in Navide and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.
    """
    from agent_team_backend import app, change_gate, settings_bundle
    from agent_team_backend.ipc import make_event

    caller, failure = _caller(ctx)
    if failure:
        return failure
    if not isinstance(selection, dict):
        return _bad("selection must be an object", "INVALID_SELECTION")
    try:
        parsed = await asyncio.to_thread(settings_bundle.read_bundle, bundle)
        rows = await asyncio.to_thread(settings_bundle.preview_import, bundle)
    except settings_bundle.BundleError as err:
        return _bundle_error(err)
    plan = {(row["scope"], row["id"]): row for row in rows}
    targets = []
    for scope in settings_bundle.SCOPES:
        for item_id in settings_bundle.selected_ids(selection, scope):
            row = plan.get((scope, item_id))
            if row is None:
                return _bad(f"{scope}: the bundle has nothing called {item_id!r}", "ITEM_NOT_FOUND")
            detail: dict[str, Any] = {"type": scope, "action": row["action"]}
            if scope == "mcp" and isinstance(parsed["mcp"].get(item_id), dict):
                from .gated_admin_tools import _server_detail

                server = parsed["mcp"][item_id]
                detail.update(_server_detail(server, env_values=_runs_command(server)))
            targets.append({"id": f"{scope}/{item_id}", "label": item_id, "detail": detail})
    if not targets:
        return _bad("select at least one item", "INVALID_SELECTION")
    keys = [tuple(t["id"].split("/", 1)) for t in targets]
    here = await asyncio.to_thread(_here_now, parsed, keys)
    for target, key in zip(targets, keys):
        # With Guard off, one the record cannot hold is told as lost, not asked;
        # one that is not imported loses nothing.
        target["kept"] = key in here or plan[key]["action"] == settings_bundle.SKIP
        target["last_kept"] = key[0] == "memory"
    runs_command = any(_runs_command(parsed["mcp"].get(t["label"])) for t in targets if t["id"].startswith("mcp/"))

    async def apply(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        left: dict[tuple[str, str], Any] = {}

        def stop(scope: str, ids: list[str], why: str) -> None:
            known = {row["id"] for row in rows if row["scope"] == scope}
            rows.extend({"scope": scope, "id": item_id, "reason": why} for item_id in ids if item_id not in known)

        # A sort at a time, each read again and recorded before it is written
        # over: one that breaks off leaves the record of what is in.
        for scope in settings_bundle.SCOPES:
            ids = [item["id"].partition("/")[2] for item in items if item["id"].startswith(f"{scope}/")]
            if not ids:
                continue
            try:
                now = await asyncio.to_thread(_here_now, parsed, [(scope, item_id) for item_id in ids])
                if change_gate.unasked() and any((scope, i) in here and (scope, i) not in now for i in ids):
                    stop(scope, ids, "not written: what is here changed since; preview the import again")
                    break
                await change_gate.record_first({f"{scope}/{item_id}": now.get((scope, item_id), {"not_kept": True})
                                                for item_id in ids})
            except Exception as err:  # noqa: BLE001 - told item by item
                core._log.warning("import of %s: what is here was not recorded: %r", scope, err)
                stop(scope, ids, "not written: what is here could not be recorded first")
                break
            try:
                part = await asyncio.to_thread(settings_bundle.apply_import, bundle, {scope: ids})
                rows.extend(part["results"])
                for delta in part["settings_deltas"]:
                    await app.broadcast(make_event("ui.settings_changed", {"settings": delta}))
                if part["mcp_changed"]:
                    await app.mcp_manager.reload(app.mcp_settings_store.path)
                    await app.broadcast(make_event("mcp.servers_changed",
                                                   {"revision": str(app.mcp_settings_store.revision)}))
            except Exception as err:  # noqa: BLE001 - told item by item
                core._log.warning("import of %s broke off: %r", scope, err)
                stop(scope, ids, change_gate.BROKE_OFF)
                break
            try:
                left.update(await asyncio.to_thread(_here_now, parsed, [(scope, item_id) for item_id in ids]))
            except Exception as err:  # noqa: BLE001 - it is in: the record only lacks what it is now
                core._log.warning("import of %s: what it left was not recorded: %r", scope, err)
        reached = {f"{row['scope']}/{row['id']}" for row in rows}
        results = [{"id": item["id"], "ok": False, "error": "not reached: the import broke off before it"}
                   for item in items if item["id"] not in reached]
        for row in rows:
            entry = {"id": f"{row['scope']}/{row['id']}", "ok": bool(row.get("ok")), "action": row.get("action")}
            if row.get("ok"):
                # A bundle's own keys are not the record's: these say how a change went (change_log._not_made).
                now = {k: v for k, v in (left.get((row["scope"], row["id"])) or {}).items()
                       if k not in ("approval_id", "deferred")}
                entry.update(after={**now, "action": row.get("action")})
            else:
                entry["error"] = row.get("reason") or "not imported"
            if row.get("action") == settings_bundle.SKIP and row.get("reason"):
                entry["reason"] = row["reason"]  # ok, but not imported: say why
            results.append(entry)
        return results

    # A command that would run on this machine has its own kind and card, as
    # for mcp_servers_upsert.
    kind = "share.import_command" if runs_command else "share.import"
    answer = await change_gate.run(_actor(caller), kind, f"Import {len(targets)} items from a settings bundle",
                                   targets, str(_actor(caller).get("workspace") or ""), user_instruction or "", apply)
    return answer
