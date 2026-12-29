"""Navide Marketplace developer tools: open and fill the main window's forms (W3).

Design principles P1-P5 of plan mcp-navide-0-2-27:

- Every form has a pair of tools. ``*_open`` opens the form in a Navide main
  window, empty or with locating data only (a package path, an id and
  version); nothing is filed. ``*_fill`` files the agent's field values as a
  draft (``skills_approvals.registry.request_form``): the window opens the
  same form with every agent-written field marked, the user reads and edits
  it, and only the user's Submit sends anything (``plugins.agent_request.decide``
  with a confirmation only a main window can mint, then
  ``plugins.agent_request.finish``). No tool here can submit.
- The publisher token and the signing key stay in the Navide Host (main
  process, safeStorage). They are never an argument or part of an answer:
  the status tools ask the Host, which calls the Registry itself and answers
  with states, reasons and the user's own application, and
  :func:`_without_secrets` drops anything shaped like a credential on the way
  out as a second line of defence.
- Nothing here logs a field value: the draft holds the user's identity data.

``_open_form`` and ``_file_form_draft`` are shared with the Testplace
invitation tools (W5).
"""

from __future__ import annotations

import os
import re
import secrets
import unicodedata
from typing import Any

from mcp.server.fastmcp import Context

from agent_team_backend.mcp_server import server as _core
from agent_team_backend.mcp_server.server import (
    CallerUnknown,
    _approval_requester,
    _audit_agent_action,
    _marketplace_error,
    _package_id,
    _MQ_SEMVER,
    server,
)
from agent_team_backend.pending_registry import TIMEOUT, PendingRegistry

_DEVELOPER_QUERY_TIMEOUT_S = 30.0
_developer_query_pending: PendingRegistry[dict[str, Any]] = PendingRegistry()
_TARGET = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
#: Registry publisher tokens (``nva_``/``nvp_``...), PEM blocks and anything a
#: key or token field would carry: never part of an answer to an agent.
_SECRET_TEXT = re.compile(
    r"\bnv[a-z]_[A-Za-z0-9_-]{8,}|-----BEGIN [A-Z ]*KEY-----[\s\S]*?(?:-----END [A-Z ]*KEY-----|\Z)"
)
#: A key whose normalised name contains one of these is dropped whatever its value.
_SECRET_KEY_PARTS = ("token", "secret", "privatekey", "apikey", "password", "fingerprint")
_OPEN_NOTE = (
    "The form is open in Navide for the user to fill in. If the user wants to fill it in "
    "themselves, stop here and wait for them; nothing is sent until they press Submit."
)
_FILL_NOTE = (
    "Your draft is open in Navide's form, each field marked as written by an agent. The user "
    "reviews and edits it and presses Submit themselves; poll marketplace_request_status."
)


def _secret_key(key: Any) -> bool:
    normalised = re.sub(r"[^a-z]", "", str(key).lower())
    return any(part in normalised for part in _SECRET_KEY_PARTS)


def _without_secrets(value: Any) -> Any:
    """``value`` with credential-shaped keys dropped and credential-shaped text redacted."""
    if isinstance(value, dict):
        return {k: _without_secrets(v) for k, v in value.items() if not _secret_key(k)}
    if isinstance(value, list):
        return [_without_secrets(v) for v in value]
    if isinstance(value, str) and _SECRET_TEXT.search(value):
        return _SECRET_TEXT.sub("[redacted]", value)
    return value


def resolve_developer_query(request_id: str, response: dict[str, Any]) -> bool:
    """Resolve one ``marketplace.developer.request`` with the Host's answer."""
    return _developer_query_pending.resolve(request_id, response)


async def _request_host_developer(query: dict[str, Any]) -> dict[str, Any]:
    """Ask the authenticated Host one developer query; ``{ok, result}`` or an error."""
    from agent_team_backend import app
    from agent_team_backend.ipc import make_event
    from agent_team_backend.plugins import agent_tools_contract as contract

    request_id = f"md:{secrets.token_hex(16)}"
    future = _developer_query_pending.register(request_id)
    try:
        sent = await app.unicast_host(
            make_event(contract.MARKETPLACE_DEVELOPER_REQUEST_EVENT, {"request_id": request_id, "query": query})
        )
        if not sent:
            return _marketplace_error("HOST_UNAVAILABLE", "Navide Host is not connected")
        result = await _developer_query_pending.wait(request_id, future, timeout=_DEVELOPER_QUERY_TIMEOUT_S)
        if result is TIMEOUT:
            return _marketplace_error("HOST_UNAVAILABLE", "Navide Host did not answer the developer query")
        return result
    finally:
        _developer_query_pending.discard(request_id)


async def _open_form(ctx: Context, form: str, prefill: dict[str, str]) -> dict[str, Any]:
    """Open ``form`` in the main windows with ``prefill`` (locating data only)."""
    from agent_team_backend import app
    from agent_team_backend.ipc import make_event
    from agent_team_backend.plugins import agent_tools_contract as contract

    try:
        caller = _core._resolve_caller(ctx)
    except CallerUnknown as err:
        return {"ok": False, "error": str(err)}
    if form not in contract.MARKETPLACE_FORMS:
        return _marketplace_error("BAD_REQUEST", f"unknown form {form!r}")
    if not app.has_main_window():
        return _marketplace_error("HOST_UNAVAILABLE", "no Navide main window is open")
    requester = _approval_requester(caller)
    await app.broadcast_main_windows(make_event(
        contract.MARKETPLACE_FORM_OPEN_EVENT, {"form": form, "prefill": prefill, "requester": requester},
    ))
    return {"ok": True, "opened": True, "form": form, "note": _OPEN_NOTE}


async def _file_form_draft(
    ctx: Context, kind: str, target: dict[str, Any], fields: dict[str, Any], reason: Any,
) -> dict[str, Any]:
    """File the agent's draft for a form; the window opens it, the user submits it."""
    from agent_team_backend import app, skills_approvals
    from agent_team_backend.ipc import make_event
    from agent_team_backend.plugins import agent_tools_contract as contract

    try:
        caller = _core._resolve_caller(ctx)
    except CallerUnknown as err:
        return {"ok": False, "error": str(err)}
    requester = _approval_requester(caller)
    action = f"request-{kind}"
    plugin_id = str(target.get("id") or "")

    def refuse(code: str, error: str) -> dict[str, Any]:
        _audit_agent_action(caller, requester, plugin_id=plugin_id, action=action,
                            outcome="error" if code == "HOST_UNAVAILABLE" else "denied", error_code=code)
        return _marketplace_error(code, error)

    if not isinstance(reason, str):
        return refuse("BAD_REQUEST", "reason must be a string")
    if not app.has_main_window():
        return refuse("HOST_UNAVAILABLE", "no Navide main window is open")
    draft = {"fields": fields, "field_sources": {key: "agent-draft" for key in fields}}
    try:
        record = skills_approvals.registry.request_form(
            kind=kind, requester=requester, reason=reason, target=target, draft=draft,
        )
    except skills_approvals.SkillApprovalError as err:
        return refuse(err.code, str(err))
    _audit_agent_action(caller, requester, plugin_id=plugin_id, plugin_version=str(target.get("version") or ""),
                        action=action, outcome="allowed", approval_id=record["approval_id"])
    await app.broadcast_main_windows(make_event(contract.PLUGIN_APPROVAL_REQUEST_EVENT, record))
    return {
        "ok": True,
        "approval_id": record["approval_id"],
        "status": record["status"],
        "expires_at": record["expires_at"],
        "note": _FILL_NOTE,
    }


def _package_path_error(path: Any) -> str | None:
    if not isinstance(path, str) or not os.path.isabs(path) or len(path) > 1024:
        return "path must be an absolute path to a .vsix package"
    if not path.lower().endswith(".vsix") or "\x00" in path:
        return "path must be an absolute path to a .vsix package"
    return None


def _version_target(namespace: Any, name: Any, version: Any) -> tuple[dict[str, Any] | None, str | None]:
    plugin_id = _package_id(namespace, name)
    if plugin_id is None:
        return None, "namespace and name must be a Navide plugin id <namespace>.<name>"
    if not (isinstance(version, str) and _MQ_SEMVER.fullmatch(version)):
        return None, "version must be a SemVer version such as 1.2.0"
    return {"id": plugin_id, "namespace": namespace, "name": name, "version": version}, None


# ── developer application (S0, S3c) ─────────────────────────────────────────


@server.tool()
async def marketplace_developer_application_open(ctx: Context) -> dict[str, Any]:
    """Open the Navide Marketplace developer application form in Navide for the user.

    New to Navide plugins? First install the guide with
    skills_prepare_install(source="navide:plugin-authoring"); it walks you
    and the user from the template to a published version.

    Use this when the user wants to fill the application in themselves: call
    it, then stop and wait for them. Navide brings in what it already has (the
    user's earlier application, if any); everything else is left blank, and
    nothing is sent until the user presses Submit.

    Returns {ok, opened: true, form: "developer-application", note}.
    """
    return await _open_form(ctx, "developer-application", {})


def _carries_a_secret(fields: dict[str, Any]) -> bool:
    """Whether any value looks like a token or a key: Navide's own, a private
    key block, or any the guard or the strict redaction would mask (sk-, ghp_,
    AKIA, a JSON apiKey, -k's value, a long base64 run and the like). Such an
    application never leaves the machine."""
    from agent_team_backend.channels.redact import redact_secret_strict
    from agent_team_backend.guard.engine import redact as guard_redact

    for value in fields.values():
        if not isinstance(value, str):
            continue
        # Invisible format characters (Unicode Cf, such as U+200B) are dropped,
        # not turned into spaces, so a key split by one is still seen whole.
        joined = "".join(ch for ch in value if unicodedata.category(ch) != "Cf")
        if _SECRET_TEXT.search(joined) or guard_redact(joined) != joined or redact_secret_strict(joined) != joined:
            return True
    return False


@server.tool()
async def marketplace_developer_application_fill(
    ctx: Context, fields: dict[str, Any], reason: str = "",
) -> dict[str, Any]:
    """Fill in the Navide Marketplace developer application for the user and
    ask them to send it.

    Use this when the user asked you to fill it in for them; you need not call
    marketplace_developer_application_open first. Any field may be filled,
    identity included: applicant_type ("individual" or "organization"),
    legal_name, display_name, contact_email, country (ISO 3166-1 alpha-2),
    intended_namespace, description (up to 1000 characters),
    organization_name and organization_id (organizations), website,
    source_url, needs_native_backend (true/false), domain. The developer
    terms are not yours to agree to: agreed_terms is ignored. Navide keeps
    the fields of the user's earlier application that you leave out and asks
    the user on a card that lists every field, marking the ones you wrote;
    their yes agrees to the developer terms and sends the application to
    Navide Cloud's developer review, each field marked as theirs or yours.
    This tool sends nothing by itself.

    Returns {ok: true, status: "pending_confirmation", request_id}: follow it
    with change_request_status, and marketplace_developer_status for the
    review.
    """
    from agent_team_backend.change_gate_text import clean
    from agent_team_backend.mcp_server.ui_parity_tools import _caller, _gated
    from agent_team_backend.plugins import agent_tools_contract as contract

    if not isinstance(fields, dict) or not fields:
        return _marketplace_error("BAD_REQUEST", "fields must be an object of application fields")
    unknown = sorted(str(key) for key in fields if key not in contract.DEVELOPER_APPLICATION_FIELDS)
    if unknown:
        return _marketplace_error(
            "BAD_REQUEST",
            f"unknown application fields: {', '.join(unknown)}; the fields are "
            + ", ".join(contract.DEVELOPER_APPLICATION_FIELDS),
        )
    if any(not isinstance(value, (str, bool)) for value in fields.values()):
        return _marketplace_error("BAD_REQUEST", "every field value must be a string or true/false")
    drafted = {key: value for key, value in fields.items() if key != "agreed_terms"}
    if _carries_a_secret(drafted):
        return _marketplace_error("BAD_REQUEST", "an application field never carries a token or a key")
    caller, failure = _caller(ctx)
    if failure:
        return failure
    earlier = await _developer_answer({"kind": "developer-status"})
    application = earlier.get("application") if earlier.get("ok") is True else None
    application = application if isinstance(application, dict) else {}
    kept = {key: value for key, value in (application.get("fields") or {}).items()
            if key in contract.DEVELOPER_APPLICATION_FIELDS and key != "agreed_terms" and key not in drafted
            and isinstance(value, (str, bool)) and value != ""}
    kept_sources = application.get("field_sources") if isinstance(application.get("field_sources"), dict) else {}
    # One cleaned value set, read by both the card and the send: what the card
    # shows is what is sent, one line per value.
    sent = {key: clean(value, None) if isinstance(value, str) else value for key, value in {**kept, **drafted}.items()}
    # The raw values too: clean() turns an invisible character inside a key into a space.
    if _carries_a_secret(kept) or _carries_a_secret(sent):
        return _marketplace_error(
            "BAD_REQUEST", "a field of the earlier application looks like a token or a key; "
                           "the user can change it on the Developer page")
    sources = {key: ("agent-draft" if key in drafted or kept_sources.get(key) == "agent-draft" else "user")
               for key in sent}
    entries = [{"field": key, "value": sent[key], "agent": sources[key] == "agent-draft"}
               for key in contract.DEVELOPER_APPLICATION_FIELDS if key in sent]
    # Going ahead on the card is the user's agreement to the terms.
    query = {"kind": "developer-application-submit", "fields": {**sent, "agreed_terms": True},
             "field_sources": {**sources, "agreed_terms": "user"}}

    async def apply_one() -> dict[str, Any]:
        out = await _developer_action(query)
        return {"ok": True, "submitted": True} if out.get("ok") is True else out

    why = f": {reason}" if isinstance(reason, str) and reason else ""
    item = {"id": "developer/application", "label_key": "developer_application", "detail": {"application": entries}}
    return await _gated(caller, "developer.apply", f"Send the developer application{why}"[:500], item, "", "",
                        apply_one)


@server.tool()
async def marketplace_developer_status(ctx: Context) -> dict[str, Any]:
    """The user's Navide Marketplace developer standing, read through Navide.

    Read-only. Returns {ok, signed_in: {account, publisher},
    via_navide_cloud, publish_auto_renew, namespace,
    key_registered, key_conflict (another key is registered; never its
    fingerprint), application: {status, fields, field_sources, source,
    reason, submitted_at, decided_at} | null, members: {your_role, items:
    [{member_id, role, added_at}]} | null}. status is none, pending,
    approved, rejected or revoked; reason is the reviewer's when rejected or
    revoked. members lists who may publish under the signed-in namespace
    (role owner or publisher; null without a publisher sign-in); change it
    with marketplace_developer_member_add or _remove. Never
    carries a token or key. The developer account is the user's one Navide
    Cloud account: Navide renews it in the background, so NOT_SIGNED_IN
    means the user has not signed in to Navide Cloud (the account button in
    the title bar), or Navide could not renew it through Navide Cloud yet.
    publish_auto_renew is true once the user granted publishing rights; they
    then follow the Navide Cloud account.

    next_step says what the user does next: "sign-in" (with NOT_SIGNED_IN),
    "apply" (marketplace_developer_application_open or _fill), "wait-for-review",
    "register-key" (marketplace_developer_sign_in with scope "publish", then
    marketplace_developer_key_register; the user confirms each, from a chat
    too), "publish" (marketplace_publish_open or _fill), or null when
    the developer status was revoked; guide is the page that explains every
    step, to give the user.
    """
    try:
        _core._resolve_caller(ctx)
    except CallerUnknown as err:
        return {"ok": False, "error": str(err)}
    answer = await _developer_answer({"kind": "developer-status"})
    if answer.get("ok") is True:
        answer["next_step"] = _developer_next_step(answer)
    elif answer.get("error_code") == "NOT_SIGNED_IN":
        answer["next_step"] = "sign-in"
    else:
        return answer
    answer["guide"] = BUILD_FOR_NAVIDE_URL
    return answer


#: The one entry page for Navide plugin authors (plan v2_8714c5 b4).
BUILD_FOR_NAVIDE_URL = "https://github.com/Navide-dev/Navide/blob/main/docs/en-US/build-for-navide.md"


def _developer_next_step(status: dict[str, Any]) -> str | None:
    application = status.get("application")
    state = application.get("status") if isinstance(application, dict) else None
    if state in (None, "none", "rejected"):
        return "apply"
    if state == "pending":
        return "wait-for-review"
    if state != "approved":
        return None
    return "publish" if status.get("key_registered") is True else "register-key"


# ── publish (S0, S5, S6) ─────────────────────────────────────────────────────


@server.tool()
async def marketplace_publish_open(ctx: Context, path: str = "") -> dict[str, Any]:
    """Open the Navide Marketplace publish form in Navide for the user.

    New to Navide plugins? First install the guide with
    skills_prepare_install(source="navide:plugin-authoring"); it walks you
    and the user from the template to a published version.

    Use this when the user wants to publish themselves: call it, then
    stop and wait for them. `path` optionally brings in a .vsix package (an
    absolute path); the user chooses the rest and presses Submit. When the user has
    not signed in as a developer, Navide shows the sign-in first.

    Returns {ok, opened: true, form: "publish", note}.
    """
    if path:
        error = _package_path_error(path)
        if error:
            return _marketplace_error("BAD_REQUEST", error)
    return await _open_form(ctx, "publish", {"path": path} if path else {})


@server.tool()
async def marketplace_publish_fill(
    ctx: Context, path: str, target: str = "", reason: str = "", user_instruction: str = "",
) -> dict[str, Any]:
    """Publish a Navide plugin version to the Navide Marketplace.

    Use this when the user asked you to publish for them; you need not call
    marketplace_publish_open first. `path` is the absolute path of the .vsix
    package, `target` the platform target (empty: from the package). Release
    notes belong in the package's CHANGELOG.md, which the Navide Marketplace
    shows and which is signed with the package. `reason` is kept with the
    request. Navide reads the package and asks the user on a card that names
    the plugin, its version and its permissions; once confirmed, Navide
    checks the package is still the one shown, signs it on this computer with
    the key it keeps and uploads it for review. You never get a token or key.
    Returns {ok, status: "executed", published: true, version}; follow
    it with marketplace_publish_status.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a
    valid one it runs at once; without one the user is asked to confirm, in
    Navide or from a chat, and the answer is {ok: true, status:
    "pending_confirmation", request_id}: follow it with change_request_status.

    One exception: when Navide itself is set to a Registry on this computer
    (a developer test Registry), it signs and uploads at once and returns
    {ok, loopback: true, published, id, version, digest, status, note}.
    """
    from agent_team_backend.mcp_server.ui_parity_tools import _caller

    error = _package_path_error(path)
    if error:
        return _marketplace_error("BAD_REQUEST", error)
    if target and not (isinstance(target, str) and _TARGET.fullmatch(target)):
        return _marketplace_error("BAD_REQUEST", "target must be a platform target such as darwin-arm64")
    direct = await _publish_to_loopback(ctx, path, target)
    if direct is not None:
        return direct
    caller, failure = _caller(ctx)
    if failure:
        return failure
    return await _publish_card(caller, path, target, reason, user_instruction, "plugin_version.publish")


async def _publish_card(caller: Any, path: str, target: str, reason: str, user_instruction: str,
                        kind: str) -> dict[str, Any]:
    """Read the package and ask about it on a card; publish it only while it
    is still the package that card showed. Changed since: a new card, with
    the new content, takes the old one's place."""
    from agent_team_backend.mcp_server.ui_parity_tools import _gated

    inspected = await _developer_action({"kind": "publish-inspect", "path": path, "target": target})
    if inspected.get("ok") is False:
        return inspected
    plugin_id, version = str(inspected.get("id") or ""), str(inspected.get("version") or "")
    query = {"kind": "publish-checked", "path": path, "target": str(inspected.get("target") or target),
             "digest": str(inspected.get("digest") or "")}

    async def apply_one() -> dict[str, Any]:
        out = await _developer_action(query)
        if out.get("changed") is True:
            again = await _publish_card(caller, path, target, reason, "", "plugin_version.publish_changed")
            return {"ok": False, "error": "the package changed; a new confirmation card was sent",
                    **({"request_id": again["request_id"]} if again.get("request_id") else {})}
        return out

    why = f": {reason}" if reason else ""
    # No disclosure (an older manifest): the card says so rather than list nothing.
    detail = _core._plugin_gate_detail({"manifest": inspected.get("disclosure")})
    if not detail or detail.get("unlisted"):
        detail = {"capabilities": [{"key": "noDisclosure", "params": {}}]}
    item = {"id": f"{plugin_id}@{version}", "label": f"{plugin_id} {version} · {query['target']}", "detail": detail}
    return await _gated(caller, kind, f"Publish {plugin_id} {version}{why}"[:500], item, "", user_instruction,
                        apply_one)


async def _publish_to_loopback(ctx: Context, path: str, target: str) -> dict[str, Any] | None:
    """O3: when the Host says its Registry is on this computer, publish at once.

    Only the Host decides that, from the Registry URL Navide is configured
    with; nothing the agent sends can claim it. Any other answer, and any
    failure to get one, is None: the draft goes to the user (fail closed).
    """
    try:
        caller = _core._resolve_caller(ctx)
    except CallerUnknown:
        return None
    answer = await _request_host_developer({"kind": "publish-direct", "path": path, "target": target})
    result = answer.get("result") if answer.get("ok") is True else None
    if not isinstance(result, dict) or result.get("kind") != "publish-direct" or result.get("loopback") is not True:
        return None
    published = result.get("published") is True
    plugin_id = result.get("id") if isinstance(result.get("id"), str) else ""
    version = result.get("version") if isinstance(result.get("version"), str) else ""
    _audit_agent_action(caller, _approval_requester(caller), plugin_id=plugin_id, plugin_version=version,
                        action="publish-loopback", outcome="allowed" if published else "error",
                        error_code="" if published else str(result.get("error_code") or "PUBLISH_FAILED"))
    body = {key: result.get(key) for key in ("id", "version", "digest", "status", "error_code", "error") if key in result}
    return {
        "ok": published,
        "loopback": True,
        "published": published,
        **_without_secrets(body),
        "note": (
            "Navide's Registry is on this computer (a developer test Registry), so the package was signed and "
            "uploaded without the user's Submit. Check it with marketplace_publish_status."
        ),
    }


@server.tool()
async def marketplace_publish_status(ctx: Context, id: str = "") -> dict[str, Any]:  # noqa: A002
    """The review state of the user's own Navide plugin versions in the Navide Marketplace.

    Read-only. `id` (<namespace>.<name>) narrows it to one plugin. Returns
    {ok, namespace, items: [{namespace, name, version, channel, targets,
    status, yanked, reason, submitted_at, reviewed_at}]}; status is pending,
    approved or rejected, reason the reviewer's, and a yanked version says
    yanked: true. NOT_SIGNED_IN means the user has not signed in as a
    developer in Navide.
    """
    try:
        _core._resolve_caller(ctx)
    except CallerUnknown as err:
        return {"ok": False, "error": str(err)}
    namespace, _, name = id.partition(".")
    if id and _package_id(namespace, name) is None:
        return _marketplace_error("BAD_REQUEST", "id must be a Navide plugin id <namespace>.<name>")
    return await _developer_answer({"kind": "publish-status", "id": id})


@server.tool()
async def marketplace_publish_yank_open(
    ctx: Context, namespace: str = "", name: str = "", version: str = "",
) -> dict[str, Any]:
    """Open the yank form for one of the user's published Navide plugin versions.

    Use this when the user wants to yank (withdraw) a version themselves: call
    it, then stop and wait for them. The id and version are optional; the user
    picks and confirms in Navide.

    Returns {ok, opened: true, form: "publish-yank", note}.
    """
    prefill: dict[str, str] = {}
    if namespace or name or version:
        target, error = _version_target(namespace, name, version)
        if error:
            return _marketplace_error("BAD_REQUEST", error)
        prefill = {"id": target["id"], "version": target["version"]}
    return await _open_form(ctx, "publish-yank", prefill)


@server.tool()
async def marketplace_publish_yank_fill(
    ctx: Context, namespace: str, name: str, version: str, reason: str = "", user_instruction: str = "",
) -> dict[str, Any]:
    """Yank one of the user's published Navide plugin versions.

    Use this when the user asked you to yank a version for them; you need not
    call marketplace_publish_yank_open first. Yanking withdraws the version
    from new installs on every target. `reason` is kept with the request.

    A yanked version is not brought back, so the user is always asked to
    confirm, in Navide or from a chat, even with the receipt of their own
    instruction (user_instruction): the answer is {ok: true, status:
    "pending_confirmation", request_id}; follow it with change_request_status.
    Once confirmed it is yanked ({ok, status: "executed", yanked: true}).
    """
    from agent_team_backend.mcp_server.ui_parity_tools import _caller, _gated

    caller, failure = _caller(ctx)
    if failure:
        return failure
    target, error = _version_target(namespace, name, version)
    if error:
        return _marketplace_error("BAD_REQUEST", error)
    query = {"kind": "publish-yank", "namespace": target["namespace"], "name": target["name"],
             "version": target["version"]}

    async def apply_one() -> dict[str, Any]:
        return await _developer_action(query)

    why = f": {reason}" if reason else ""
    return await _gated(caller, "plugin_version.yank", f"Yank {target['id']} {target['version']}{why}"[:500],
                        {"id": f"{target['id']}@{target['version']}", "label": f"{target['id']} {target['version']}"},
                        "", user_instruction, apply_one)


_MEMBER_ID = re.compile(r"[^\s/]{1,128}")


async def _developer_action(query: dict[str, Any]) -> dict[str, Any]:
    """One gated developer action, carried out by the Host: {ok, **result} or {ok: false, error}."""
    from agent_team_backend.change_gate_text import clean

    answer = await _developer_answer(query)
    if answer.get("ok") is not True:
        # The Registry's own words can reach the card and the chat: cleaned.
        return {"ok": False, "error": clean(str(answer.get("error") or "failed"), 300)}
    return answer


@server.tool()
async def marketplace_developer_sign_in(ctx: Context, scope: str = "account", namespace: str = "",
                                        user_instruction: str = "") -> dict[str, Any]:
    """Sign the user in to the Navide Marketplace developer account, through
    their Navide Cloud account on this computer.

    `scope` "account" signs in the developer account; "publish" turns on the
    rights to publish plugins under `namespace` (required then: ask the user
    which of their namespaces). It starts the sign-in and does not wait;
    check how it went with marketplace_developer_status. When the user has
    not signed in to Navide Cloud on this computer, the answer is
    NOT_SIGNED_IN: they do that once in Navide, and after that this works
    from a chat too. Returns {ok, status: "executed", started: true}.
    Signing out is not offered to agents: it ends the user's publishing
    rights, which only they decide.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a
    valid one it runs at once; without one the user is asked to confirm in
    Navide and the answer is {ok: true, status: "pending_confirmation",
    request_id}: follow it with change_request_status.
    """
    from agent_team_backend.mcp_server.ui_parity_tools import _caller, _gated

    caller, failure = _caller(ctx)
    if failure:
        return failure
    if scope not in ("account", "publish"):
        return _marketplace_error("BAD_REQUEST", "scope must be account or publish")
    if scope == "publish" and not _TARGET.fullmatch(namespace or ""):
        return _marketplace_error("BAD_REQUEST", "name the namespace to publish under")
    query = {"kind": "developer-sign-in", "scope": scope, **({"namespace": namespace} if scope == "publish" else {})}

    async def apply_one() -> dict[str, Any]:
        return await _developer_action(query)

    target = ({"id": f"developer/sign-in/publish/{namespace}", "label": namespace, "label_key": "developer_publish"}
              if scope == "publish" else {"id": "developer/sign-in/account", "label_key": "developer_account"})
    return await _gated(caller, "developer.sign_in", f"Sign in to the Navide Marketplace ({scope})", target, "",
                        user_instruction, apply_one)


@server.tool()
async def marketplace_developer_key_register(ctx: Context, replace: bool = False,
                                             user_instruction: str = "") -> dict[str, Any]:
    """Create the key Navide signs published plugins with and register it
    with the Navide Marketplace.

    The key is made and kept on this computer; neither it nor anything
    derived from it is ever part of an answer. Needs publishing rights
    (marketplace_developer_sign_in with scope "publish"). When the publisher
    already has a key, it is kept unless `replace` is true; replacing makes
    the old key stop working. Returns {ok, status: "executed", message}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a
    valid one it runs at once; without one the user is asked to confirm in
    Navide and the answer is {ok: true, status: "pending_confirmation",
    request_id}: follow it with change_request_status.
    """
    from agent_team_backend.mcp_server.ui_parity_tools import _caller, _gated

    caller, failure = _caller(ctx)
    if failure:
        return failure

    async def apply_one() -> dict[str, Any]:
        out = await _developer_action({"kind": "developer-key-register", "replace": bool(replace)})
        if out.get("ok") is not True:
            return out
        if out.get("key_exists"):
            return {"ok": False, "error": "this publisher already has a key; to replace it, ask again with "
                                          "replace=true (the old key stops working)"}
        if out.get("registered") is not True:
            return {"ok": False, "error": "the Navide Marketplace did not register the key; try again later"}
        return {"ok": True, "message": "Created; marketplace_developer_status now shows key_registered.",
                **({"after": {"key": "replaced"}} if replace else {})}

    key = "developer_key_replace" if replace else "developer_key_new"
    return await _gated(caller, "developer_key.register", "Register the key for publishing plugins",
                        {"id": "developer/key", "label_key": key}, "", user_instruction, apply_one)


async def _member_change(ctx: Context, member_id: str, adding: bool, user_instruction: str) -> dict[str, Any]:
    from agent_team_backend.mcp_server.ui_parity_tools import _caller, _gated

    caller, failure = _caller(ctx)
    if failure:
        return failure
    member = str(member_id or "").strip()
    if not _MEMBER_ID.fullmatch(member):
        return _marketplace_error("BAD_REQUEST", "member_id must be a Navide Cloud account id")
    kind = "developer_member.add" if adding else "developer_member.remove"

    async def apply_one() -> dict[str, Any]:
        out = await _developer_action({"kind": kind.replace("_member.", "-member-"), "member_id": member})
        return {"ok": True, "members": out.get("members")} if out.get("ok") is True else out

    item: dict[str, Any] = {"id": f"developer/member/{member}", "label": member, "label_key": "cloud_account"}
    if adding:
        # The card names the namespace the account would publish under.
        status = await _developer_answer({"kind": "developer-status"})
        namespace = str(status.get("namespace") or "") if status.get("ok") is True else ""
        if namespace:
            item["detail"] = {"namespace": namespace}
    return await _gated(caller, kind, f"{'Add' if adding else 'Remove'} publisher member {member}", item, "",
                        user_instruction, apply_one)


@server.tool()
async def marketplace_developer_member_add(member_id: str, ctx: Context, user_instruction: str = "") -> dict[str, Any]:
    """Let another Navide Cloud account publish plugins under the user's
    publisher (namespace). `member_id` is that account's id, as the user sees
    it on the Developer page. The Navide Marketplace decides whether the
    signed-in account may add members; when it does not, the answer says so.
    Returns {ok, status: "executed", members: {your_role, items}}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a
    valid one it runs at once; without one the user is asked to confirm in
    Navide and the answer is {ok: true, status: "pending_confirmation",
    request_id}: follow it with change_request_status.
    """
    return await _member_change(ctx, member_id, True, user_instruction)


@server.tool()
async def marketplace_developer_member_remove(member_id: str, ctx: Context,
                                              user_instruction: str = "") -> dict[str, Any]:
    """Take a Navide Cloud account off the user's publisher; its right to
    publish ends at once. `member_id` is as marketplace_developer_status
    lists it. Counts toward the deletions one instruction may make. The
    Navide Marketplace decides whether the signed-in account may remove
    members; when it does not, the answer says so.
    Returns {ok, status: "executed", members: {your_role, items}}.

    user_instruction: the receipt id of the user's instruction that asked
    for this ("local" for what the user last typed into this pane). With a
    valid one it runs at once; without one the user is asked to confirm in
    Navide and the answer is {ok: true, status: "pending_confirmation",
    request_id}: follow it with change_request_status.
    """
    return await _member_change(ctx, member_id, False, user_instruction)




async def _developer_answer(query: dict[str, Any]) -> dict[str, Any]:
    from agent_team_backend.plugins import agent_tools_contract as contract

    answer = await _request_host_developer(query)
    if answer.get("ok") is not True:
        code = answer.get("error_code")
        codes = (*contract.MARKETPLACE_QUERY_ERROR_CODES, *contract.DEVELOPER_ERROR_CODES)
        code = code if code in codes else "HOST_UNAVAILABLE"
        error = answer.get("error")
        return _marketplace_error(code, _without_secrets(error) if isinstance(error, str) and error else "failed")
    result = answer.get("result")
    if not isinstance(result, dict) or result.get("kind") != query["kind"]:
        return _marketplace_error("HOST_UNAVAILABLE", "Navide Host answered the developer query malformed")
    body = {key: value for key, value in result.items() if key != "kind"}
    return {"ok": True, **_without_secrets(body)}

