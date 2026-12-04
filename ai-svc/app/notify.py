"""Sending something to a human, which this platform could not do at all.

Grepping `smtplib|sendgrid|mailgun|postmark|resend` across `ai-svc/app` and
`web/src` returned zero hits before this file existed. That is a real gap rather
than a missing nicety: the platform already renders a disclaimered client report
(`toolkit.export_answer`, backed by `report.py`) and already computes its own
honesty record per turn (`/ops/turns` — citation/value mismatches, unresolved
citations, tool failures), and BOTH died inside the process. A backup thread
could stop for a week and nobody would learn of it.

Deliberately small, and deliberately stdlib. `smtplib` and `email` ship with
Python, so this adds nothing to `requirements.lock.txt` — the file whose 71 pins
are the reason the published retrieval numbers describe a reproducible machine.
Every transactional provider worth using (Resend, Sweego, Postmark, SES) speaks
SMTP, so "which vendor" stays a deployment decision rather than a dependency.

**Off unless configured.** With no `PLATFORM_SMTP_HOST` this module is inert and every
call returns ``{"sent": False, "reason": "not_configured"}``. That is the correct
default for a laptop, and it means a caller never has to ask whether mail is set
up before deciding to report something.

It never raises. A notification that takes down the thing it was reporting on is
worse than no notification, so failures are logged and returned, never thrown.
"""
from __future__ import annotations

import logging
import os
import smtplib
import ssl
from email.message import EmailMessage
from typing import Any, Optional

log = logging.getLogger(__name__)

#: Read from the environment rather than `app.settings` on purpose: this module is
#: imported by `backup.py`, which runs on a daemon thread started before the app
#: is fully wired, and it must stay importable in isolation for tests.
_HOST = "PLATFORM_SMTP_HOST"
_PORT = "PLATFORM_SMTP_PORT"
_USER = "PLATFORM_SMTP_USER"
_PASSWORD = "PLATFORM_SMTP_PASSWORD"
_FROM = "PLATFORM_SMTP_FROM"
_TO = "PLATFORM_NOTIFY_TO"


def configured() -> bool:
    """Whether a mail route exists. Cheap enough to call on every path."""
    return bool(os.environ.get(_HOST) and os.environ.get(_TO))


def recipients() -> list[str]:
    raw = os.environ.get(_TO) or ""
    return [a.strip() for a in raw.replace(";", ",").split(",") if a.strip()]


def send(subject: str, body: str, *, to: Optional[list[str]] = None,
         timeout: float = 20.0) -> dict[str, Any]:
    """Send one plain-text message. Never raises.

    Returns ``{"sent": bool, "reason": str}`` so a caller can record the outcome
    in the same report it was going to write anyway — which is what makes a
    silent failure impossible to mistake for a success.
    """
    if not configured():
        return {"sent": False, "reason": "not_configured"}

    addresses = to or recipients()
    if not addresses:
        return {"sent": False, "reason": "no_recipients"}

    host = os.environ[_HOST]
    port = int(os.environ.get(_PORT) or 587)
    sender = os.environ.get(_FROM) or os.environ.get(_USER) or "phcopilot@localhost"

    msg = EmailMessage()
    msg["Subject"] = subject[:200]
    msg["From"] = sender
    msg["To"] = ", ".join(addresses)
    msg.set_content(body)

    try:
        # 465 is implicit TLS; everything else is STARTTLS, which is what the
        # transactional providers document. Both verify certificates — an
        # unverified channel for a message that may carry a client's project
        # name is not a saving worth making.
        context = ssl.create_default_context()
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=timeout, context=context) as s:
                _login(s)
                s.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=timeout) as s:
                s.starttls(context=context)
                _login(s)
                s.send_message(msg)
        log.info("notification sent to %d recipient(s): %s", len(addresses), subject[:80])
        return {"sent": True, "reason": "ok", "recipients": len(addresses)}
    except Exception as exc:  # noqa: BLE001 — see the module docstring
        log.error("notification FAILED (%s: %s) — subject was %r",
                  type(exc).__name__, exc, subject[:80])
        return {"sent": False, "reason": f"{type(exc).__name__}: {exc}"[:200]}


def _login(s: smtplib.SMTP) -> None:
    user, password = os.environ.get(_USER), os.environ.get(_PASSWORD)
    if user and password:
        s.login(user, password)


def ping(url: Optional[str], *, timeout: float = 10.0, suffix: str = "") -> dict[str, Any]:
    """Tell a dead-man's-switch that something ran. Never raises.

    A scheduled job that stops running produces no error to alert on — which is
    exactly how `backup.py`'s daemon thread could die unnoticed. The remedy is
    inverted: an external watcher expects a ping and complains about SILENCE.
    healthchecks.io and Better Stack both take a plain GET, and appending
    ``/fail`` is their convention for reporting a run that ran and went wrong.
    """
    if not url:
        return {"pinged": False, "reason": "not_configured"}
    try:
        import httpx

        target = url.rstrip("/") + suffix
        r = httpx.get(target, timeout=timeout)
        ok = 200 <= r.status_code < 300
        if not ok:
            log.warning("heartbeat ping returned HTTP %s", r.status_code)
        return {"pinged": ok, "status": r.status_code}
    except Exception as exc:  # noqa: BLE001
        log.warning("heartbeat ping failed (%s: %s)", type(exc).__name__, exc)
        return {"pinged": False, "reason": f"{type(exc).__name__}"}
