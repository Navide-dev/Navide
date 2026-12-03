"""Email the registry admin when an item enters a review queue.

One plain-text email per item, sent through Amazon SES with the host's
instance role (boto3 picks the role up from instance metadata, so no key is
configured anywhere). The email carries only the kind, the package id, the
submission time and the admin page link. One daemon worker sends from a
bounded queue after the submission committed; the same item is emailed at
most once an hour, a full queue drops the email, and a failure is logged and
never reaches the submitter or the review itself.

With decision emails turned on (Settings.decision_notify), the same worker
also tells the developer the outcome of each review: approved or returned,
the reason of a return, and the developer page link. The address is the
contact email of the namespace owner's developer application; an
admin-created namespace has no owner account and gets no email.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from .config import Settings

_log = logging.getLogger(__name__)

VERSION = "version"
TESTPLACE_CODE = "testplace_code"
PROMOTION = "promotion"
DEVELOPER = "developer"

# kind -> (label, admin page path)
KINDS: dict[str, tuple[str, str]] = {
    VERSION: ("listing version", "/admin/review"),
    TESTPLACE_CODE: ("Testplace public code", "/admin/testplace"),
    PROMOTION: ("Testplace promotion", "/admin/testplace"),
    DEVELOPER: ("developer application", "/admin/developers"),
}

# kind -> label of the decision email; the developer page is per kind.
DECISION_LABELS: dict[str, str] = {
    VERSION: "listing version",
    TESTPLACE_CODE: "Testplace public code",
    PROMOTION: "Testplace promotion",
    DEVELOPER: "developer application",
}

_TAIPEI = timezone(timedelta(hours=8))
REPEAT_WINDOW_SECONDS = 3600
QUEUE_SIZE = 100

Sender = Callable[[str, str, str, str], None]
"""(from, to, subject, body) -> None; raises on failure."""


class ReviewNotifier:
    def __init__(
        self, *, to: str, sender_address: str, admin_base: str, send: Sender, decisions: bool = False
    ) -> None:
        self.to = to
        self.sender_address = sender_address
        self.admin_base = admin_base
        self.decisions = decisions
        self._send = send
        # (to, subject, body, kind, item): the email is built when queued.
        self._queue: queue.Queue[tuple[str, str, str, str, str]] = queue.Queue(maxsize=QUEUE_SIZE)
        self._recent: dict[tuple[str, str], float] = {}
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None

    def pending(self, kind: str, item: str, submitted_at: datetime | None = None) -> bool:
        """Queue the email for one item now waiting for review. False when it
        was skipped: the same item was emailed within the hour, or the queue is full."""
        now = time.monotonic()
        with self._lock:
            self._recent = {k: t for k, t in self._recent.items() if now - t < REPEAT_WINDOW_SECONDS}
            # Applications carry no per-applicant id (one pending per account
            # already bounds them), so only the other kinds are de-duplicated.
            if kind != DEVELOPER and (kind, item) in self._recent:
                return False
            subject, body = self.message(kind, item, submitted_at)
            if not self._enqueue_locked(self.to, subject, body, kind, item):
                return False
            self._recent[(kind, item)] = now
        return True

    def decided(self, kind: str, item: str, *, to: str | None, approved: bool, reason: str | None = None,
                page: str = "") -> bool:
        """Queue the email that tells the developer at `to` how the review of
        one item ended. False when skipped: decision emails are off, there is
        no address, or the queue is full. Each decision is emailed once."""
        if not self.decisions or not to:
            return False
        subject, body = self.decision_message(kind, item, approved=approved, reason=reason, page=page)
        with self._lock:
            return self._enqueue_locked(to, subject, body, kind, item)

    def _enqueue_locked(self, to: str, subject: str, body: str, kind: str, item: str) -> bool:
        try:
            self._queue.put_nowait((to, subject, body, kind, item))
        except queue.Full:
            _log.warning("review notify dropped: queue full, kind=%s item=%s", kind, item)
            return False
        if self._worker is None:
            self._worker = threading.Thread(target=self._run, name="review-notify", daemon=True)
            self._worker.start()
        return True

    def _run(self) -> None:
        while True:
            self._deliver(*self._queue.get())

    def send_now(self, kind: str, item: str, submitted_at: datetime | None = None) -> bool:
        subject, body = self.message(kind, item, submitted_at)
        return self._deliver(self.to, subject, body, kind, item)

    def _deliver(self, to: str, subject: str, body: str, kind: str, item: str) -> bool:
        try:
            self._send(self.sender_address, to, subject, body)
            return True
        except Exception as exc:  # never let the email affect the submission
            _log.warning("review notify failed: kind=%s item=%s error=%s", kind, item, _error_code(exc))
            return False

    def message(self, kind: str, item: str, submitted_at: datetime | None) -> tuple[str, str]:
        label, path = KINDS[kind]
        item = _line(item)
        at = submitted_at or datetime.now(timezone.utc)
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        subject = f"[Navide Registry] Pending review: {label} {item}"
        body = "\n".join(
            [
                f"A {label} is waiting for review.",
                "",
                f"Item: {item}",
                f"Submitted: {at.astimezone(timezone.utc):%Y-%m-%d %H:%M} UTC"
                f" ({at.astimezone(_TAIPEI):%Y-%m-%d %H:%M} Taipei)",
                f"Review: {self.admin_base}{path}",
                "",
            ]
        )
        return subject, body

    def decision_message(
        self, kind: str, item: str, *, approved: bool, reason: str | None, page: str
    ) -> tuple[str, str]:
        label = DECISION_LABELS[kind]
        item = _line(item)
        outcome = "Approved" if approved else "Returned"
        subject = f"[Navide Registry] {outcome}: {label} {item}"
        lines = [
            f"Your {label} was {'approved' if approved else 'returned'} by Navide Marketplace review.",
            "",
            f"Item: {item}",
        ]
        if not approved and reason:
            # Line breaks in the reason stay in the body only, one line each.
            lines.append("Reason:")
            lines.extend(f"  {_line(part, 1000)}" for part in reason.splitlines() if part.strip())
        lines.extend([f"Details: {self.admin_base}{page}", ""])
        return subject, "\n".join(lines)


def _line(text: str, limit: int = 200) -> str:
    """One printable line: header and line injection cannot pass through."""
    return "".join(ch for ch in text if ch.isprintable())[:limit]


def _error_code(exc: Exception) -> str:
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        code = response.get("Error", {}).get("Code")
        if code:
            return str(code)
    return type(exc).__name__


def ses_sender(region: str) -> Sender:
    client = None
    lock = threading.Lock()

    def send(sender_address: str, to: str, subject: str, body: str) -> None:
        nonlocal client
        with lock:
            if client is None:
                import boto3  # only loaded when the email is configured

                client = boto3.client("sesv2", region_name=region)
        client.send_email(
            FromEmailAddress=sender_address,
            Destination={"ToAddresses": [to]},
            Content={
                "Simple": {
                    "Subject": {"Data": subject, "Charset": "UTF-8"},
                    "Body": {"Text": {"Data": body, "Charset": "UTF-8"}},
                }
            },
        )

    return send


def from_settings(settings: Settings, send: Sender | None = None) -> ReviewNotifier | None:
    if not settings.review_notify_enabled:
        return None
    assert settings.review_notify_from is not None and settings.ses_region is not None
    # The console host serves admin pages at its root; a single-host registry
    # serves them under root_path (no absolute origin is known there).
    admin_base = settings.developer_origin or settings.root_path
    return ReviewNotifier(
        to=settings.review_notify_to,
        sender_address=settings.review_notify_from,
        admin_base=admin_base,
        send=send or ses_sender(settings.ses_region),
        decisions=settings.decision_notify,
    )


def notify(request: object, kind: str, item: str) -> None:
    """Email the admin about one new pending item, if the email is configured."""
    notifier = getattr(request.app.state.registry, "review_notifier", None)  # type: ignore[attr-defined]
    if notifier is not None:
        notifier.pending(kind, item)


def developer_email(session: object, member_id: str | None) -> str | None:
    """The contact email of the account's developer application, if any."""
    if not member_id:
        return None
    from .models import DeveloperQualification

    row = session.get(DeveloperQualification, member_id)  # type: ignore[attr-defined]
    email = (row.application or {}).get("contact_email") if row is not None else None
    return email.strip() if isinstance(email, str) and email.strip() else None


def notify_decision(
    request: object,
    session: object,
    kind: str,
    item: str,
    *,
    extension: object | None = None,
    member_id: str | None = None,
    approved: bool,
    reason: str | None = None,
) -> None:
    """Email the developer the outcome of one review, if decision emails are
    on. The owner is the extension's namespace owner, or `member_id` for a
    developer application. Never raises: the decision already committed."""
    notifier = getattr(request.app.state.registry, "review_notifier", None)  # type: ignore[attr-defined]
    if notifier is None or not notifier.decisions:
        return
    try:
        page = "/developer"
        if extension is not None:
            from .models import Publisher

            publisher = session.get(Publisher, extension.publisher_id)  # type: ignore[attr-defined]
            member_id = publisher.navide_member_id if publisher is not None else None
            page = f"/publisher/{publisher.name}" if publisher is not None else ""
        notifier.decided(
            kind, item, to=developer_email(session, member_id), approved=approved, reason=reason, page=page
        )
    except Exception as exc:  # the decision stands whatever the email does
        _log.warning("decision notify failed: kind=%s item=%s error=%s", kind, item, _error_code(exc))


def notify_code_decision(request: object, session: object, code: object) -> None:
    """notify_decision for a reviewed Testplace public code."""
    from .models import Extension

    extension = session.get(Extension, code.extension_id)  # type: ignore[attr-defined]
    if extension is None:
        return
    notify_decision(
        request,
        session,
        TESTPLACE_CODE,
        extension.identity,
        extension=extension,
        approved=code.review_status == "approved",
        reason=code.review_reason,
    )
