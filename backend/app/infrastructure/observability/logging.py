"""Structured JSON logs with redaction (Doc 11 §16.1, §17.3).

Usage: ``logger.info("outbox event written", extra={"event_type": "..."})``.
Put variable data in ``extra``, never in the message text.
"""

import json
import logging
import sys
import traceback
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import override

from app.infrastructure.observability.context import current_log_fields

REDACTED = "[redacted]"
_SENSITIVE_PARTS = (
    "password",
    "passwd",
    "secret",
    "token",
    "authorization",
    "cookie",
    "api_key",
    "apikey",
    "credential",
    "database_url",
    "dsn",
)
_HANDLER_NAME = "fieldops-json"
# Attributes every LogRecord has; anything else came from ``extra``.
_STANDARD_ATTRS = frozenset(vars(logging.makeLogRecord({}))) | {"message", "asctime", "taskName"}


def _redact(key: str, value: object) -> object:
    if any(part in key.lower() for part in _SENSITIVE_PARTS):
        return REDACTED
    if isinstance(value, Mapping):
        return {str(k): _redact(str(k), v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_redact(key, item) for item in value]
    return value


class JsonFormatter(logging.Formatter):
    def __init__(self, *, env: str, include_exception_messages: bool) -> None:
        super().__init__()
        self._env = env
        self._include_exception_messages = include_exception_messages

    @override
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "env": self._env,
            **current_log_fields(),
        }
        for key, value in vars(record).items():
            if key not in _STANDARD_ATTRS:
                entry[key] = _redact(key, value)
        if record.exc_info and record.exc_info[1] is not None:
            entry["exception"] = self._format_exception(record.exc_info[1])
        return json.dumps(entry, default=str, ensure_ascii=False)

    def _format_exception(self, exc: BaseException) -> list[dict[str, object]]:
        """Type and stack for the whole chain.

        Messages are left out in staging and production: database and
        validation errors quote the offending values, which can be customer data.
        """
        chain: list[dict[str, object]] = []
        current: BaseException | None = exc
        while current is not None and len(chain) < 5:
            item: dict[str, object] = {
                "type": f"{type(current).__module__}.{type(current).__qualname__}",
                "stack": [
                    f"{frame.filename}:{frame.lineno} in {frame.name}"
                    for frame in traceback.extract_tb(current.__traceback__)
                ],
            }
            if self._include_exception_messages:
                item["message"] = str(current)
            chain.append(item)
            current = current.__cause__ or (
                None if current.__suppress_context__ else current.__context__
            )
        return chain


def configure_logging(*, level: str, env: str, include_exception_messages: bool) -> None:
    """Send all logs to stdout as JSON. Safe to call more than once."""
    handler = logging.StreamHandler(sys.stdout)
    handler.set_name(_HANDLER_NAME)
    handler.setFormatter(
        JsonFormatter(env=env, include_exception_messages=include_exception_messages)
    )
    root = logging.getLogger()
    root.handlers = [h for h in root.handlers if h.get_name() != _HANDLER_NAME]
    root.addHandler(handler)
    root.setLevel(level)
    for name in ("uvicorn", "uvicorn.error"):
        server_logger = logging.getLogger(name)
        server_logger.handlers = []
        server_logger.propagate = True
    # Our middleware logs requests without query strings, which can hold customer data.
    logging.getLogger("uvicorn.access").disabled = True
    # HTTP clients log full URLs at INFO, including query strings and any keys in them.
    for name in ("httpx", "httpx2", "httpcore", "httpcore2", "urllib3"):
        logging.getLogger(name).setLevel(logging.WARNING)
