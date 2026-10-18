"""Keep credentials out of logs.

Browsers can't set headers on WebSocket or <img>/<video> requests, so the frontend
passes the session token as `?token=` — and uvicorn's access / WebSocket logs would
otherwise write it to the journal verbatim.
"""

import logging
import re

# key=value pairs in query strings (and similar "k=v" text) whose value is a secret
_SECRET_QUERY = re.compile(
    r"(?i)(\b(?:token|access_token|refresh_token|password|passwd|secret|api_key|apikey)=)[^&\s\"'#]+"
)
_BEARER = re.compile(r"(?i)(\bbearer\s+)[A-Za-z0-9._~+/=-]+")

REDACTED = "***"


def redact(text: str) -> str:
    return _BEARER.sub(rf"\g<1>{REDACTED}", _SECRET_QUERY.sub(rf"\g<1>{REDACTED}", text))


def _redact_arg(arg):
    return redact(arg) if isinstance(arg, str) else arg


class RedactSecretsFilter(logging.Filter):
    """Rewrites a record's message and string args with secrets masked. Never drops records."""

    def filter(self, record: logging.LogRecord) -> bool:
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
