"""Outgoing email over SMTP (stdlib only). Configured with SMTP_* environment variables."""

import os
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage

from app.env import read_secret

SMTP_TIMEOUT_SECONDS = 10


class MailNotConfiguredError(Exception):
    pass


@dataclass(frozen=True)
class SmtpSettings:
    host: str
    port: int
    username: str
    password: str
    sender: str
    security: str  # "starttls" (port 587), "ssl" (port 465) or "none" (local test servers only)


def smtp_settings() -> SmtpSettings | None:
    host = os.environ.get("SMTP_HOST", "")
    if not host:
        return None
    security = os.environ.get("SMTP_SECURITY", "starttls")
    if security not in ("starttls", "ssl", "none"):
        raise ValueError("SMTP_SECURITY must be starttls, ssl or none")
    return SmtpSettings(
        host=host,
        port=int(os.environ.get("SMTP_PORT", "465" if security == "ssl" else "587")),
        username=os.environ.get("SMTP_USERNAME", ""),
        password=read_secret("SMTP_PASSWORD"),
        sender=os.environ.get("SMTP_FROM", ""),
        security=security,
    )


def app_base_url() -> str:
    return os.environ.get("APP_BASE_URL", "http://localhost:8000").rstrip("/")


def send_email(to: str, subject: str, body: str, reply_to: str = "") -> None:
    """Sends a plain-text email. Raises MailNotConfiguredError or smtplib/OSError on failure."""
    settings = smtp_settings()
    if settings is None:
        raise MailNotConfiguredError
    message = EmailMessage()
    message["From"] = settings.sender or settings.username
    message["To"] = to
    message["Subject"] = subject
    if reply_to:
        message["Reply-To"] = reply_to
    message.set_content(body)

    context = ssl.create_default_context()
    smtp: smtplib.SMTP
    if settings.security == "ssl":
        smtp = smtplib.SMTP_SSL(settings.host, settings.port, timeout=SMTP_TIMEOUT_SECONDS, context=context)
    else:
        smtp = smtplib.SMTP(settings.host, settings.port, timeout=SMTP_TIMEOUT_SECONDS)
    with smtp:
        if settings.security == "starttls":
            smtp.starttls(context=context)
        if settings.username:
            smtp.login(settings.username, settings.password)
        smtp.send_message(message)
