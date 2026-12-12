"""Correlation fields added to every log line of the current request (Doc 11 §16.2).

Only IDs belong here. FastAPI copies the context into its thread pool, so
synchronous routes and use cases see the same values.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from types import MappingProxyType

_fields: ContextVar[MappingProxyType[str, str]] = ContextVar(
    "log_fields", default=MappingProxyType({})
)


def current_log_fields() -> dict[str, str]:
    return dict(_fields.get())


def current_request_id() -> str | None:
    return _fields.get().get("request_id")


@contextmanager
def log_fields(**fields: str) -> Iterator[None]:
    """Add fields for the duration of the block."""
    token = _fields.set(MappingProxyType({**_fields.get(), **fields}))
    try:
        yield
    finally:
        _fields.reset(token)
