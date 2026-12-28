"""IDs that belong to every log line of the current request, task or answer (Doc 11 §16.2).

Only IDs and codes belong here, never text of a person. A scope is one dictionary that everybody
in it shares. FastAPI runs a dependency in a thread with a *copy* of the context, so what it
sets anew is lost afterwards. What it adds to the shared dictionary is not.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_fields: ContextVar[dict[str, object] | None] = ContextVar("log_fields", default=None)


def current_log_fields() -> dict[str, object]:
    return dict(_fields.get() or {})


def current_request_id() -> str | None:
    """Of the request that this work goes back to, also in a worker."""
    found = (_fields.get() or {}).get("request_id")
    return found if isinstance(found, str) else None


@contextmanager
def log_fields(**fields: object) -> Iterator[None]:
    """Fields for the duration of the block, besides those around it. ``None`` is left out."""
    given = {name: value for name, value in fields.items() if value is not None}
    token = _fields.set({**(_fields.get() or {}), **given})
    try:
        yield
    finally:
        _fields.reset(token)


def add_log_fields(**fields: object) -> None:
    """More fields for the block around this call. Outside of one, nothing happens."""
    here = _fields.get()
    if here is not None:
        here.update({name: value for name, value in fields.items() if value is not None})
