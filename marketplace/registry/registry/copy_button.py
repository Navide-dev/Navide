"""The one script the website runs: the detail page's Copy buttons.

Every other page stays script-free. The detail page allows exactly this
script by its sha256 hash, so no other inline or external script can run
there either. The buttons ship `hidden` and the script reveals them, so a
browser without script still gets the plain click-to-select code block.
"""

from __future__ import annotations

import base64
import hashlib

COPY_SCRIPT = """
(function () {
  var buttons = document.querySelectorAll("button[data-copy]");
  function report(status, text) {
    status.textContent = text;
    clearTimeout(status._timer);
    status._timer = setTimeout(function () { status.textContent = ""; }, 2500);
  }
  function selectText(el) {
    var range = document.createRange();
    range.selectNodeContents(el);
    var sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
  }
  Array.prototype.forEach.call(buttons, function (button) {
    var source = document.getElementById(button.getAttribute("data-copy"));
    var status = document.getElementById(button.getAttribute("aria-describedby"));
    if (!source || !status) return;
    button.hidden = false;
    button.addEventListener("click", function () {
      var text = source.getAttribute("data-copy-text") || source.textContent.trim();
      if (text.charAt(0) === "/") text = new URL(text, window.location.href).href;
      function fallback() {
        selectText(source);
        report(status, button.getAttribute("data-fail-label"));
      }
      if (!navigator.clipboard || !window.isSecureContext) { fallback(); return; }
      navigator.clipboard.writeText(text).then(function () {
        report(status, button.getAttribute("data-done-label"));
      }, fallback);
    });
  });
})();
"""

COPY_SCRIPT_HASH = "'sha256-" + base64.b64encode(
    hashlib.sha256(COPY_SCRIPT.encode("utf-8")).digest()
).decode("ascii") + "'"
