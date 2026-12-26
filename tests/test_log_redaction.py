import logging

import pytest

from app.log_redaction import AppLogHandler, RedactSecretLinks, configure_logging, redact

TOKEN = "Abc_123-xyzTOKENxyz"


def _access_record() -> logging.LogRecord:
    # Same shape uvicorn.access uses.
    return logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:5000", "POST", f"/set-password/{TOKEN}", "1.1", 303),
        None,
    )


def test_redact() -> None:
    assert redact(f"GET /set-password/{TOKEN}?x=1") == "GET /set-password/[redacted]?x=1"
    assert redact("GET /transactions?q=taxi") == "GET /transactions?q=taxi"


def test_filter_cleans_uvicorn_access_lines() -> None:
    record = _access_record()
    assert RedactSecretLinks().filter(record)
    assert record.getMessage() == '127.0.0.1:5000 - "POST /set-password/[redacted] HTTP/1.1" 303'


@pytest.mark.parametrize(
    ("environment", "flag", "redacted"),
    [
        ("development", None, True),
        ("development", "false", True),
        ("development", "true", False),
        ("development", "1", False),
        (None, "true", True),  # production (unset): the flag is ignored
        ("production", "true", True),
    ],
)
def test_flag(
    environment: str | None, flag: str | None, redacted: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if environment is not None:
        monkeypatch.setenv("CONTABLE_ENV", environment)
    if flag is None:
        monkeypatch.delenv("CONTABLE_LOG_SECRET_LINKS", raising=False)
    else:
        monkeypatch.setenv("CONTABLE_LOG_SECRET_LINKS", flag)
    configure_logging()
    configure_logging()  # idempotent: no duplicated filters
    logger = logging.getLogger("uvicorn.access")
    filters = [f for f in logger.filters if isinstance(f, RedactSecretLinks)]
    assert len(filters) == (1 if redacted else 0)
    record = _access_record()
    assert logger.filter(record)
    assert (TOKEN in record.getMessage()) is not redacted


def test_app_messages_are_printed_and_redacted(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging()
    configure_logging()  # idempotent: one handler
    app_logger = logging.getLogger("app")
    handlers = [h for h in app_logger.handlers if isinstance(h, AppLogHandler)]
    assert len(handlers) == 1
    monkeypatch.setattr(handlers[0], "stream", __import__("sys").stderr)  # capsys swaps stderr per test
    logging.getLogger("app.admin.service").info("Created the admin")
    logging.getLogger("app.anything").info("link /set-password/%s", TOKEN)
    output = capsys.readouterr().err
    assert "Created the admin" in output
    assert "/set-password/[redacted]" in output and TOKEN not in output
