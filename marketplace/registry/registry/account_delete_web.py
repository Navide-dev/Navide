"""The Navide Cloud account-deletion page (/account/delete).

navide-server mails a 6-digit code with a link to this page on the developer
console, the address in the link's fragment (#email=...). The page takes two
steps, each a fetch from the browser straight to navide-server's
/api/account/* at account_api_origin, which answers this site's origin by
CORS:

  1. email and password  -> POST /api/account/delete/request (mails the code)
  2. email and the code  -> POST /api/account/delete/confirm (deletes)

Straight from the browser, not relayed by this registry, so navide-server's
per-address limits count each visitor rather than the registry's one
address. Nothing typed is sent here, logged, stored or put in a URL; the
script clears the fragment once it has read it. The page allows exactly this
script, by its sha256 hash, and connects only to account_api_origin. The
submit buttons ship disabled and the script enables them, so without script
the forms cannot be sent at all.

What the visitor sees on an error is one of the page's own messages
(account_delete_text): navide-server's own message is never shown.
"""

from __future__ import annotations

import base64
import hashlib

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from markupsafe import Markup

from . import account_delete_text, cloud_auth
from .web import _TEMPLATES_DIR, _base_path_context

DELETE_SCRIPT = """
(function () {
  var root = document.getElementById("account-delete");
  if (!root) return;
  var api = root.getAttribute("data-api");
  var messages = {
    invalid_code: root.getAttribute("data-error-invalid-code"),
    auth_rejected: root.getAttribute("data-error-auth-rejected"),
    too_many: root.getAttribute("data-error-too-many"),
    unavailable: root.getAttribute("data-error-unavailable")
  };
  var requestForm = document.getElementById("delete-request");
  var confirmForm = document.getElementById("delete-confirm");
  var steps = document.getElementById("delete-steps");
  var errorLine = document.getElementById("delete-error");
  var sentLine = document.getElementById("delete-sent");
  var doneLine = document.getElementById("delete-done");
  var hash = window.location.hash.slice(1);
  if (hash.indexOf("email=") === 0) {
    var fromLink = "";
    try { fromLink = decodeURIComponent(hash.slice(6)); } catch (e) {}
    requestForm.elements.email.value = fromLink;
    confirmForm.elements.email.value = fromLink;
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
  }
  function errorOf(status, body) {
    var code = body && body.error && body.error.code;
    if (status === 429 || code === "RATE_LIMITED") return "too_many";
    if (code === "INVALID_CODE") return "invalid_code";
    if (code === "AUTH_REJECTED") return "auth_rejected";
    return "unavailable";
  }
  function fail(key) {
    sentLine.hidden = true;
    errorLine.textContent = "\\u2715 " + messages[key];
    errorLine.hidden = false;
  }
  function send(path, payload, form, done) {
    var button = form.querySelector("button");
    errorLine.hidden = true;
    button.disabled = true;
    fetch(api + "/api/account/" + path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      credentials: "omit",
      cache: "no-store",
      referrerPolicy: "no-referrer"
    }).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (body) {
        button.disabled = false;
        if (response.status === 200 && body && body.ok === true) done();
        else fail(errorOf(response.status, body));
      });
    }, function () {
      button.disabled = false;
      fail("unavailable");
    });
  }
  requestForm.addEventListener("submit", function (event) {
    event.preventDefault();
    var email = requestForm.elements.email.value.trim();
    send("delete/request", { email: email, password: requestForm.elements.password.value }, requestForm, function () {
      requestForm.elements.password.value = "";
      confirmForm.elements.email.value = email;
      sentLine.hidden = false;
      confirmForm.elements.code.focus();
    });
  });
  confirmForm.addEventListener("submit", function (event) {
    event.preventDefault();
    var payload = {
      email: confirmForm.elements.email.value.trim(),
      code: confirmForm.elements.code.value.replace(/\\s+/g, "")
    };
    send("delete/confirm", payload, confirmForm, function () {
      steps.hidden = true;
      sentLine.hidden = true;
      doneLine.hidden = false;
    });
  });
  requestForm.querySelector("button").disabled = false;
  confirmForm.querySelector("button").disabled = false;
})();
"""

DELETE_SCRIPT_HASH = "'sha256-" + base64.b64encode(
    hashlib.sha256(DELETE_SCRIPT.encode("utf-8")).digest()
).decode("ascii") + "'"


def create_account_delete_router() -> APIRouter:
    router = APIRouter(include_in_schema=False)
    templates = Jinja2Templates(
        directory=str(_TEMPLATES_DIR),
        context_processors=[_base_path_context, cloud_auth.viewer_context],
    )

    @router.get("/account/delete", response_class=HTMLResponse)
    def show(request: Request) -> HTMLResponse:
        from .app import html_content_security_policy

        settings = request.app.state.registry.settings
        lang = account_delete_text.pick(
            request.query_params.get("lang", ""), request.headers.get("accept-language", "")
        )
        response = templates.TemplateResponse(
            request,
            "account_delete.html",
            {
                "lang": lang,
                "text": account_delete_text.TEXT[lang],
                "lang_names": account_delete_text.LANG_NAMES,
                "api_origin": settings.account_api_origin,
                "delete_script": Markup(DELETE_SCRIPT),
            },
        )
        response.headers["cache-control"] = "no-store"
        response.headers["referrer-policy"] = "no-referrer"
        response.headers["content-security-policy"] = (
            html_content_security_policy(settings)
            + f"; script-src {DELETE_SCRIPT_HASH}"
            + f"; connect-src {settings.account_api_origin}"
        )
        return response

    return router
