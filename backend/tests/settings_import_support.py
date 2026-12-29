"""A settings-bundle import as the app window sends it: previewed, then
confirmed once for that file and those settings."""

from __future__ import annotations

import time
import uuid
from typing import Any

import pytest

from agent_team_backend import confirm_token, settings_import_preview

ACTION = "settings.bundle.import"


def confirmation(subject: str, *, action: str = ACTION, expires_in: float = 30) -> dict[str, str]:
    """What the main process mints; the signing key must be set already."""
    nonce = uuid.uuid4().hex
    expires = str(time.time() + expires_in)
    return {
        "nonce": nonce,
        "expires": expires,
        "mac": confirm_token._mac(nonce=nonce, expires=expires, action=action, device_id="", subject=subject),
    }


def confirmed_import(monkeypatch: pytest.MonkeyPatch, bundle: dict[str, Any]) -> dict[str, Any]:
    monkeypatch.setattr(confirm_token, "_key", b"test-confirmation-key")
    subject = settings_import_preview.build(bundle)["subject"]
    return {"bundle": bundle, "subject": subject, "confirm": confirmation(subject)}
