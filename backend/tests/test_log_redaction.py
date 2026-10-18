"""Credentials must never reach the logs."""

import logging

from app.core import log_redaction
from app.core.log_redaction import RedactSecretsFilter, redact

JWT = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJ1In0.c2lnbmF0dXJl"


def _fp(token: str) -> str:
    return log_redaction.fingerprint(token)


def test_redact_query_tokens():
    fp = _fp(JWT)
    assert redact(f"/ws/terminal?token={JWT}") == f"/ws/terminal?token={fp}"
    assert redact(f"/api/files/stream?path=%2Fa.mkv&token={JWT}&x=1") == f"/api/files/stream?path=%2Fa.mkv&token={fp}&x=1"
    assert redact(f"Authorization: Bearer {JWT}") == f"Authorization: Bearer {fp}"
    assert redact("/api/docker/containers?tail=50") == "/api/docker/containers?tail=50"


def test_passwords_and_secrets_fully_masked():
    assert redact("login?password=hunter2") == "login?password=***"
    assert redact("x?api_key=abcdef123456") == "x?api_key=***"


def test_fingerprint_is_stable_short_and_distinct():
    fp = _fp(JWT)
    assert fp == _fp(JWT)
    assert fp != _fp(JWT + "x")
    assert len(fp) == 9 and fp.startswith("~")
    assert JWT not in fp


def test_fingerprint_depends_on_install_key(monkeypatch):
    """Knowing the algorithm isn't enough: another install's key gives a different fingerprint."""
    from app.core.config import settings
    fp = _fp(JWT)
    log_redaction._fingerprint_key.cache_clear()
    monkeypatch.setattr(settings, "secret_key", "some-other-install")
    try:
        assert _fp(JWT) != fp
        # and it isn't a plain (unkeyed) hash of the token
        import hashlib
        assert _fp(JWT)[1:] != hashlib.sha256(JWT.encode()).hexdigest()[:8]
    finally:
        log_redaction._fingerprint_key.cache_clear()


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
    assert f"token={_fp(JWT)}" in out


def test_uvicorn_websocket_accept_line_is_redacted():
    # uvicorn websocket accept: '%s - "WebSocket %s" [accepted]'
    out = _emit("uvicorn.error", '%s - "WebSocket %s" [accepted]', "192.168.1.5:5000", f"/ws/terminal?token={JWT}")
    assert JWT not in out
    assert f"/ws/terminal?token={_fp(JWT)}" in out


def test_redact_is_idempotent():
    once = redact(f"/ws/terminal?token={JWT} Bearer {JWT} password=x")
    assert redact(once) == once


def test_filter_never_drops_records():
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "plain %s", ("text",), None)
    assert RedactSecretsFilter().filter(record) is True
    assert record.getMessage() == "plain text"


def test_install_is_idempotent():
    log_redaction.install()
    log_redaction.install()
    access = logging.getLogger("uvicorn.access")
    assert sum(isinstance(f, RedactSecretsFilter) for f in access.filters) == 1
