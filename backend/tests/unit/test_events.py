"""Every event that is saved has a receiver, or says that it has none (ADR 0016)."""

import ast
from pathlib import Path

from app.config import Settings
from app.workers.celery_app import build_celery
from app.workers.publisher import WITHOUT_RECEIVER, celery_handlers

APP = Path(__file__).resolve().parents[2] / "app"


def _saved_events() -> set[str]:
    """Every text that is given as ``event_type``, and every constant for one."""
    found: set[str] = set()
    for path in APP.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            value = getattr(node, "value", None)
            if not isinstance(value, ast.Constant):
                continue
            names = [getattr(one, "id", "") for one in getattr(node, "targets", ())]
            is_constant = any(name.endswith("_EVENT") for name in names)
            if is_constant or (isinstance(node, ast.keyword) and node.arg == "event_type"):
                found.add(str(value.value))
    return found


def test_no_event_waits_for_ever() -> None:
    """Its age would be an alarm that never ends, and hide the events that really hang."""
    saved = _saved_events()
    handled = set(celery_handlers(build_celery(Settings(_env_file=None))))

    assert {"ComplaintCreated", "EmailRequested", "WorkStarted"} <= saved
    assert saved - handled == set(), "add a handler, or the name to WITHOUT_RECEIVER"
    assert saved >= WITHOUT_RECEIVER


def test_redis_may_be_away_for_as_long_as_it_takes() -> None:
    """With Celery's 100 tries, workers and beat end after 46 minutes."""
    assert build_celery(Settings(_env_file=None)).conf.broker_connection_max_retries is None
