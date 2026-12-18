"""The Navide Cloud password-reset and account-deletion pages.

navide-server mails a 6-digit code with a link to /account/reset or
/account/delete on the developer console. These pages are plain forms, with
no script, so the HTML policy stays default-src 'none'. Each form posts back
here and this module relays it, server to server, to navide-server's
/api/account/* at REGISTRY_ACCOUNT_UPSTREAM: the browser never calls
navide-server, so navide-server opens no CORS for this site.

What crosses the relay: the form fields as JSON, and X-Forwarded-For set to
the one address the load balancer appended, so navide-server's per-address
limits key on the visitor (navide-server must trust the registry's address
in NAVIDE_TRUST_PROXY). No cookie and no Origin header: a call without an
Origin is navide-server's server-to-server path.

The forms carry no CSRF token: there is no session to ride on, and every
field the action needs (email, password, mailed code) is typed by the visitor.
"""

from __future__ import annotations

import http.client
import json
import logging
import urllib.parse

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, Response
from fastapi.templating import Jinja2Templates
from starlette.responses import PlainTextResponse

from . import cloud_auth
from .auth_proxy import visitor_address
from .config import Settings
from .web import _TEMPLATES_DIR, _base_path_context

_log = logging.getLogger(__name__)

API_PREFIX = "/api/account"
TIMEOUT_SECONDS = 10
MAX_RESPONSE_BYTES = 16 * 1024
MAX_FIELD_CHARS = 1024
_NO_STORE = {"Cache-Control": "no-store"}

# page -> (template, {form step: (upstream path, fields)})
_PAGES = {
    "reset": (
        "account_reset.html",
        {
            "request": ("/password-reset/request", ("email",)),
            "confirm": ("/password-reset/confirm", ("email", "code", "next")),
        },
    ),
    "delete": (
        "account_delete.html",
        {
            "request": ("/delete/request", ("email", "password")),
            "confirm": ("/delete/confirm", ("email", "code")),
        },
    ),
}

UNAVAILABLE = "Something went wrong. Try again later."


def _post(settings: Settings, path: str, payload: dict, forwarded_for: str) -> tuple[int, dict, str | None]:
    parts = urllib.parse.urlsplit(settings.account_upstream)
    connection_class = (
        http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    )
    connection = connection_class(parts.netloc, timeout=TIMEOUT_SECONDS)
    headers = {"content-type": "application/json", "accept": "application/json"}
    if forwarded_for:
        headers["x-forwarded-for"] = forwarded_for
    try:
        connection.request("POST", API_PREFIX + path, body=json.dumps(payload).encode(), headers=headers)
        response = connection.getresponse()
        content = response.read(MAX_RESPONSE_BYTES + 1)
        if len(content) > MAX_RESPONSE_BYTES:
            raise http.client.HTTPException("navide-server response too large")
        try:
            body = json.loads(content or b"{}")
        except ValueError:
            body = {}
        return response.status, body if isinstance(body, dict) else {}, response.getheader("retry-after")
    finally:
        connection.close()


def _error_message(status: int, body: dict, retry_after: str | None) -> str:
    error = body.get("error") if isinstance(body.get("error"), dict) else {}
    code = error.get("code")
    details = error.get("details") if isinstance(error.get("details"), dict) else {}
    if code == "INVALID_CODE":
        return "The code is wrong, already used or expired. Get a new code and try again."
    if code == "AUTH_REJECTED":
        return "Email or password is wrong."
    if code == "RATE_LIMITED" or status == 429:
        if retry_after and retry_after.isdigit() and int(retry_after) > 60:
            return f"Too many tries. Try again in {-(-int(retry_after) // 60)} minutes."
        return "Too many tries. Try again later."
    if code == "BAD_REQUEST" and details.get("field") == "next":
        return "Use at least 8 characters for the new password."
    if code == "BAD_REQUEST":
        return "Check the fields and try again."
    return UNAVAILABLE


def create_account_router() -> APIRouter:
    router = APIRouter(include_in_schema=False)
    templates = Jinja2Templates(
        directory=str(_TEMPLATES_DIR),
        context_processors=[_base_path_context, cloud_auth.viewer_context],
    )

    def settings_of(request: Request) -> Settings:
        return request.app.state.registry.settings

    def page(request: Request, name: str, context: dict, status: int = 200) -> HTMLResponse:
        return templates.TemplateResponse(request, name, context, status_code=status, headers=_NO_STORE)

    def add_page(kind: str) -> None:
        template, steps = _PAGES[kind]

        @router.get(f"/account/{kind}", response_class=HTMLResponse)
        def show(request: Request, email: str = "") -> Response:
            if settings_of(request).account_upstream is None:
                return PlainTextResponse("Not Found", status_code=404)
            return page(request, template, {"email": email[:MAX_FIELD_CHARS]})

        def add_step(step: str, upstream_path: str, fields: tuple[str, ...]) -> None:
            async def submit(request: Request) -> Response:
                settings = settings_of(request)
                if settings.account_upstream is None:
                    return PlainTextResponse("Not Found", status_code=404)
                form = await request.form()
                values = {name: str(form.get(name) or "") for name in fields}
                values["email"] = values["email"].strip()
                context: dict = {"email": values["email"][:MAX_FIELD_CHARS]}
                if any(len(value) > MAX_FIELD_CHARS for value in values.values()):
                    context["error"] = "Check the fields and try again."
                    return page(request, template, context, status=400)
                try:
                    status, body, retry_after = await run_in_threadpool(
                        _post, settings, upstream_path, values, visitor_address(request)
                    )
                except (OSError, http.client.HTTPException) as exc:
                    _log.warning("navide-server account relay failed: %s", type(exc).__name__)
                    context["error"] = UNAVAILABLE
                    return page(request, template, context, status=502)
                if status == 200 and body.get("ok") is True:
                    context["done"] = step
                    return page(request, template, context)
                context["error"] = _error_message(status, body, retry_after)
                code = 429 if status == 429 else 400 if 400 <= status < 500 else 502
                return page(request, template, context, status=code)

            router.add_api_route(f"/account/{kind}/{step}", submit, methods=["POST"])

        for step, (upstream_path, fields) in steps.items():
            add_step(step, upstream_path, fields)

    for kind in _PAGES:
        add_page(kind)
    return router
