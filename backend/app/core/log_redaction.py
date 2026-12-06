"""Keep credentials out of logs.

Browsers can't set headers on WebSocket or <img>/<video> requests, so the frontend
passes the session token as `?token=` — and uvicorn's access / WebSocket logs would
otherwise write it to the journal verbatim.

Tokens are replaced by a short fingerprint (`token=~3f9a1c2e`) so one session can be
followed through the logs. The fingerprint is a keyed HMAC whose key is derived from
this install's secret key and never logged: it can't be reversed, and without the key
a guessed token can't be checked against it. Passwords and other secrets are masked
entirely (`password=***`).
"""

import hashlib
import hmac
import logging
import re
from functools import lru_cache

_TOKEN_QUERY = re.compile(r"(?i)(\b(?:token|access_token|refresh_token)=)(?!~[0-9a-f]{8}\b|\*\*\*)([^&\s\"'#]+)")
_SECRET_QUERY = re.compile(r"(?i)(\b(?:password|passwd|secret|api_key|apikey)=)[^&\s\"'#]+")
_BEARER = re.compile(r"(?i)(\bbearer\s+)(?!~[0-9a-f]{8}\b)([A-Za-z0-9._~+/=-]+)")

REDACTED = "***"
_FINGERPRINT_LABEL = b"nasos-log-fingerprint-v1"


@lru_cache(maxsize=1)
def _fingerprint_key() -> bytes:
    # Separate key per purpose: the JWT signing key itself is never used for this
    from app.core.config import settings
    return hmac.new(settings.secret_key.encode(), _FINGERPRINT_LABEL, hashlib.sha256).digest()


def fingerprint(token: str) -> str:
    """Short, non-reversible identifier for a token (same token -> same fingerprint)."""
    return "~" + hmac.new(_fingerprint_key(), token.encode(), hashlib.sha256).hexdigest()[:8]


def redact(text: str) -> str:
    text = _TOKEN_QUERY.sub(lambda m: m.group(1) + fingerprint(m.group(2)), text)
    text = _BEARER.sub(lambda m: m.group(1) + fingerprint(m.group(2)), text)
    return _SECRET_QUERY.sub(rf"\g<1>{REDACTED}", text)


def _redact_arg(arg):
    return redact(arg) if isinstance(arg, str) else arg


class RedactSecretsFilter(logging.Filter):
    """Rewrites a record's message and string args with secrets masked. Never drops records."""

    def filter(self, record: logging.LogRecord) -> bool:
        # The filter sits on loggers and handlers, so a record can pass through it twice
        if getattr(record, "_nasos_redacted", False):
            return True
        record._nasos_redacted = True
        if isinstance(record.msg, str):
            record.msg = redact(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(_redact_arg(a) for a in record.args)
        elif isinstance(record.args, dict):
            record.args = {k: _redact_arg(v) for k, v in record.args.items()}
        return True


# uvicorn.access: HTTP request lines; uvicorn.error: WebSocket "[accepted]" lines and tracebacks
_LOGGERS = ("uvicorn.access", "uvicorn.error", "uvicorn", "")


def install() -> None:
    """Attach the filter to uvicorn's loggers and every root handler (idempotent)."""
    for name in _LOGGERS:
        logger = logging.getLogger(name)
        if not any(isinstance(f, RedactSecretsFilter) for f in logger.filters):
            logger.addFilter(RedactSecretsFilter())
        # Logger filters don't apply to records propagated from child loggers, handler filters do
        for handler in logger.handlers:
            if not any(isinstance(f, RedactSecretsFilter) for f in handler.filters):
                handler.addFilter(RedactSecretsFilter())


if __name__ == "__main__":
    # Dev helper, run on the device as the backend user, to find a token you hold in the logs:
    #   cd /opt/nasos/backend && /opt/nasos/venv/bin/python -m app.core.log_redaction <token>
    import sys
    for tok in sys.argv[1:]:
        print(fingerprint(tok))
