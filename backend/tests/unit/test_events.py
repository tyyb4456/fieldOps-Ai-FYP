"""Every event that is saved has a receiver, or says that it has none (ADR 0016)."""

import ast
from pathlib import Path

from app.config import Settings
from app.workers.celery_app import build_celery
from app.workers.publisher import WITHOUT_RECEIVER, celery_handlers

APP = Path(__file__).resolve().parents[2] / "app"


def _saved_events() -> set[str]:
    """Every text that is given as ``event_type``, also through a constant."""
    constants: dict[str, str] = {}
    texts: set[str] = set()
    for path in APP.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id.endswith("_EVENT"):
                        constants[target.id] = str(node.value.value)
            elif isinstance(node, ast.keyword) and isinstance(node.value, ast.Constant):
                if node.arg == "event_type":
                    texts.add(str(node.value.value))
    return texts | set(constants.values())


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
