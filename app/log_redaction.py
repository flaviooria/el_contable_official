"""Logging setup: app messages next to uvicorn's, and one-time password links kept out of all of them.

Always redacted in production. Locally (CONTABLE_ENV=development) CONTABLE_LOG_SECRET_LINKS=true shows them.
"""

import logging
import os
import re

from uvicorn.logging import DefaultFormatter

from app.env import is_development

SECRET_LINK = re.compile(r"(/set-password/)[A-Za-z0-9_-]+")
REDACTED = r"\1[redacted]"
# Loggers that write request URLs.
URL_LOGGERS = ("uvicorn.access", "uvicorn.error")


def show_secret_links() -> bool:
    # Ignored in production: flipping one variable on the server must not expose live links.
    flag = os.environ.get("CONTABLE_LOG_SECRET_LINKS", "").strip().lower() in ("1", "true", "yes")
    return is_development() and flag


def redact(text: str) -> str:
    return SECRET_LINK.sub(REDACTED, text)


class RedactSecretLinks(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact(record.msg)
        if isinstance(record.args, tuple):
            # uvicorn.access passes the path as an argument: (client, method, path, http_version, status)
            record.args = tuple(redact(arg) if isinstance(arg, str) else arg for arg in record.args)
        # A token split across msg and args ("/set-password/%s", token) only shows up once formatted.
        message = record.getMessage()
        if (cleaned := redact(message)) != message:
            record.msg, record.args = cleaned, ()
        return True  # never drops the line, only cleans it


class AppLogHandler(logging.StreamHandler):  # type: ignore[type-arg]
    """Prints the app's own loggers (app.*), which uvicorn's config leaves without a handler."""


def _set_redaction(target: logging.Logger | logging.Handler) -> None:
    for existing in [f for f in target.filters if isinstance(f, RedactSecretLinks)]:
        target.removeFilter(existing)
    if not show_secret_links():
        target.addFilter(RedactSecretLinks())


def configure_logging() -> None:
    """Idempotent: safe to call on every startup and reload."""
    for name in URL_LOGGERS:
        _set_redaction(logging.getLogger(name))

    app_logger = logging.getLogger("app")
    app_logger.setLevel(logging.INFO)
    handler = next((h for h in app_logger.handlers if isinstance(h, AppLogHandler)), None)
    if handler is None:
        handler = AppLogHandler()
        handler.setFormatter(DefaultFormatter("%(levelprefix)s %(message)s"))  # same look as uvicorn
        app_logger.addHandler(handler)
    # On the handler, not the logger: logger filters do not apply to child loggers (app.admin...).
    _set_redaction(handler)
