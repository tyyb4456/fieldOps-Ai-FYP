"""Structured JSON logs without personal data (Doc 11 §16.1, §17.3; ADR 0016).

Usage: ``logger.info("file opened", extra={"file_id": ...})``. The message never contains data,
and every field has to be in ``LOG_FIELDS``. Three things keep personal data out:

1. Of our own lines, only the fields of the list are written. A test finds others.
2. Of the lines of libraries, only the message is written, and on a server without the values in
   it: Celery and the database driver put the text of an error there.
3. What looks like an address, a phone number or a secret is removed from every text. This is a
   net and not the protection, because nobody can recognize a name.
"""

import json
import logging
import re
import sys
import threading
import time
import traceback
import warnings
from collections.abc import Callable, Mapping
from contextlib import suppress
from datetime import UTC, datetime
from types import TracebackType
from typing import override
from uuid import UUID

from app.infrastructure.observability.context import current_log_fields

# IDs, codes, numbers and names of our own things. Never what a person has written.
LOG_FIELDS = frozenset(
    {
        # Who and where. Our own random IDs, never those of Clerk.
        "request_id",
        "organization_id",
        "person_id",
        # The way through the background work.
        "event_id",
        "event_type",
        "task",
        "task_id",
        "queue",
        "workflow_id",
        "chat_run_id",
        "attempt",
        # The name of one, which is made from the time.
        "backup",
        "consumer",
        "recover_count",
        # Records.
        "action_id",
        "asset_id",
        "asset_type_id",
        "blocker_id",
        "chunk_ids",
        "complaint_id",
        "conversation_id",
        "customer_id",
        "document_id",
        "email_id",
        "failure_id",
        "file_id",
        "import_id",
        "information_request_id",
        "invitation_id",
        "job_id",
        "member_id",
        "notification_id",
        "record_id",
        "region_id",
        "review_id",
        "skill_id",
        "technician_id",
        "time_off_id",
        "user_id",
        "version_id",
        "work_order_id",
        # What happened.
        "method",
        "route",
        "status",
        "duration_ms",
        "error",
        "error_code",
        "error_type",
        "exit_code",
        "finish_reason",
        "kind",
        "limit",
        "missing",
        "outcome",
        "preview",
        "problem",
        "provider_code",
        "provider_error",
        "refusal",
        "seconds",
        "signature",
        "stage",
        "times",
        # Models and searches.
        "audience",
        "complete",
        "days",
        "doc_type",
        "input_tokens",
        "model",
        "model_calls",
        "n",
        "output_tokens",
        "reranked",
        "tool",
    }
)

_HANDLER_NAME = "fieldops-json"
_OURS = "app."
# Attributes every LogRecord has; anything else came from ``extra``.
_STANDARD_ATTRS = frozenset(vars(logging.makeLogRecord({}))) | {"message", "asctime", "taskName"}
REMOVED = "[removed]"
_VALUE = "[value]"
# As ``new_request_id`` makes them.
_REQUEST_ID = re.compile(r"req_[0-9a-f]{32}")

_PERSONAL: tuple[tuple[re.Pattern[str], str], ...] = (
    # Name and password in an address. First, or the rest looks like an email address.
    (re.compile(r"(?<=://)[^/\s@]*@"), REMOVED + "@"),
    (re.compile(r"eyJ[\w-]+\.[\w-]+(\.[\w-]*)?"), REMOVED),
    (re.compile(r"(?i)\bbearer\s+\S+"), REMOVED),
    # Keys of Clerk, Resend and providers of models.
    (re.compile(r"\b(?:sk|pk|re|rk|whsec)[_-][\w-]{8,}"), REMOVED),
    (re.compile(r"[^\s@<>\"'(),;:=]+@[^\s@<>\"'(),;:=]+\.\w+"), REMOVED),
    # +92 300 1234567, 0300-1234567, 923001234567
    (re.compile(r"(?<![\w-])(?:\+|0|92(?=\d{10}(?!\d)))(?:[\s()-]?\d){8,14}(?![\w-])"), REMOVED),
)
# "file.py:12: UserWarning". The text after it can quote values.
_WARNING_PLACE = re.compile(r"^.*?:\d+: \w+")


def without_personal(text: str) -> str:
    for pattern, instead in _PERSONAL:
        text = pattern.sub(instead, text)
    return text


def _is_id(text: str) -> bool:
    if _REQUEST_ID.fullmatch(text):
        return True
    try:
        UUID(text)
    except ValueError:
        return False
    return True


def _written(name: str, value: object) -> object:
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, list | tuple | set | frozenset):
        return [_written(name, item) for item in value]
    text = str(value)
    if _is_id(text):
        return text
    # An ID can come from a message or an old event, and then it could be any text.
    return REMOVED if name.endswith(("_id", "_ids")) else without_personal(text)


def _numbers_only(args: object) -> object:
    """The values of a library's message: numbers help, and a text can be anything."""

    def shown(value: object) -> object:
        return value if isinstance(value, int | float) else _VALUE

    if isinstance(args, Mapping):
        return {name: shown(value) for name, value in args.items()}
    return tuple(shown(value) for value in args) if isinstance(args, tuple) else ()


class JsonFormatter(logging.Formatter):
    def __init__(self, *, env: str, include_exception_messages: bool) -> None:
        super().__init__()
        self._env = env
        self._shows_texts = include_exception_messages

    @override
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": self._message(record),
            "env": self._env,
        }
        given = current_log_fields()
        if record.name.startswith(_OURS):
            extra = {name: v for name, v in vars(record).items() if name not in _STANDARD_ATTRS}
            given.update(extra)
        for name, value in given.items():
            if name in LOG_FIELDS:
                entry[name] = _written(name, value)
        if left_out := sorted(set(given) - LOG_FIELDS):
            entry["left_out"] = left_out
        if record.exc_info and record.exc_info[1] is not None:
            entry["exception"] = self._format_exception(record.exc_info[1])
        return json.dumps(entry, default=str, ensure_ascii=False)

    def _message(self, record: logging.LogRecord) -> str:
        if record.name.startswith(_OURS) or self._shows_texts:
            return without_personal(record.getMessage())
        if record.name == "py.warnings":
            place = _WARNING_PLACE.match(record.getMessage())
            return "warning" if place is None else place[0]
        text = str(record.msg)
        if record.args:
            # When it does not fit, only the pattern of the message.
            with suppress(TypeError, ValueError, KeyError):
                text = text % _numbers_only(record.args)
        return without_personal(text)

    def _format_exception(self, exc: BaseException) -> list[dict[str, object]]:
        """Type and stack for the whole chain.

        Messages are only written in development: database and validation errors quote the
        offending values, which can be customer data.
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
            if self._shows_texts:
                item["message"] = without_personal(str(current))
            chain.append(item)
            current = current.__cause__ or (
                None if current.__suppress_context__ else current.__context__
            )
        return chain


class _NotAgainAndAgain(logging.Filter):
    """The same problem of a library at most every ten minutes. Celery writes a line for each try
    to reach Redis. That it goes on is shown by ``app.commands state``."""

    def __init__(self, seconds: float = 600, clock: Callable[[], float] = time.monotonic) -> None:
        super().__init__()
        self._seconds = seconds
        self._clock = clock
        self._last: dict[str, float] = {}

    @override
    def filter(self, record: logging.LogRecord) -> bool:
        pattern, now = str(record.msg), self._clock()
        if record.levelno not in (logging.WARNING, logging.ERROR):
            # Beat writes a line for each task that it sends, five in a minute.
            return "Sending due task" not in pattern
        last = self._last.get(pattern)
        if last is not None and now - last < self._seconds:
            return False
        self._last[pattern] = now
        return True


_RECONNECTING = ("celery.worker.consumer.consumer", "celery.beat")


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
    # HTTP clients log full URLs, including query strings and any keys in them, and the client
    # of the models logs whole requests at DEBUG.
    for name in ("httpx", "httpx2", "httpcore", "httpcore2", "urllib3", "openai", "langsmith"):
        logging.getLogger(name).setLevel(logging.WARNING)
    # Our own lines about tasks have IDs and no texts (``app.workers.celery_app``). What is left
    # here is an error inside Celery itself.
    logging.getLogger("celery.app.trace").setLevel(logging.CRITICAL)
    logging.getLogger("celery.worker.strategy").setLevel(logging.WARNING)
    for name in _RECONNECTING:
        library = logging.getLogger(name)
        if not any(isinstance(one, _NotAgainAndAgain) for one in library.filters):
            library.addFilter(_NotAgainAndAgain())


def log_crashes() -> Callable[[], None]:
    """An error that nobody has caught is a line of the log too. Python would print its text,
    outside of the log. For whole programs, and not for tests. Returns how to undo it."""
    logger = logging.getLogger("app.crash")
    before = (sys.excepthook, threading.excepthook, warnings.showwarning)

    def program(
        kind: type[BaseException], error: BaseException, trace: TracebackType | None
    ) -> None:
        if issubclass(kind, KeyboardInterrupt):
            sys.__excepthook__(kind, error, trace)
            return
        logger.critical("the program ended with an error", exc_info=(kind, error, trace))

    def thread(args: threading.ExceptHookArgs) -> None:
        if args.exc_value is not None and not issubclass(args.exc_type, SystemExit):
            logger.critical(
                "a thread ended with an error",
                exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
            )

    sys.excepthook = program
    threading.excepthook = thread
    logging.captureWarnings(True)

    def undo() -> None:
        logging.captureWarnings(False)
        sys.excepthook, threading.excepthook, warnings.showwarning = before

    return undo
