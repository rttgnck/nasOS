"""Credentials must never reach the logs."""

import logging

from app.core import log_redaction
from app.core.log_redaction import RedactSecretsFilter, redact

JWT = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJ1In0.c2lnbmF0dXJl"


def test_redact_query_tokens():
    assert redact(f"/ws/terminal?token={JWT}") == "/ws/terminal?token=***"
    assert redact(f"/api/files/stream?path=%2Fa.mkv&token={JWT}&x=1") == "/api/files/stream?path=%2Fa.mkv&token=***&x=1"
    assert redact("login?password=hunter2") == "login?password=***"
    assert redact(f"Authorization: Bearer {JWT}") == "Authorization: Bearer ***"
    assert redact("/api/docker/containers?tail=50") == "/api/docker/containers?tail=50"


def _emit(logger_name: str, msg: str, *args) -> str:
    """Log through a real handler and return the formatted output."""
    records = []

    class Capture(logging.Handler):
        def emit(self, record):
            records.append(self.format(record))

    logger = logging.getLogger(logger_name)
    handler = Capture()
    logger.addHandler(handler)
    old_level = logger.level
    logger.setLevel(logging.INFO)
    try:
        log_redaction.install()
        logger.info(msg, *args)
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old_level)
    return records[-1]


def test_uvicorn_access_line_is_redacted():
    # uvicorn.access format: '%s - "%s %s HTTP/%s" %d'
    out = _emit("uvicorn.access", '%s - "%s %s HTTP/%s" %d',
                "192.168.1.5:5000", "GET", f"/api/files/stream?token={JWT}", "1.1", 200)
    assert JWT not in out
    assert "token=***" in out


def test_uvicorn_websocket_accept_line_is_redacted():
    # uvicorn websocket accept: '%s - "WebSocket %s" [accepted]'
    out = _emit("uvicorn.error", '%s - "WebSocket %s" [accepted]', "192.168.1.5:5000", f"/ws/terminal?token={JWT}")
    assert JWT not in out
    assert "/ws/terminal?token=***" in out


def test_filter_never_drops_records():
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "plain %s", ("text",), None)
    assert RedactSecretsFilter().filter(record) is True
    assert record.getMessage() == "plain text"


def test_install_is_idempotent():
    log_redaction.install()
    log_redaction.install()
    access = logging.getLogger("uvicorn.access")
    assert sum(isinstance(f, RedactSecretsFilter) for f in access.filters) == 1
