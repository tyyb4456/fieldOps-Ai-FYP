"""What this version of the app expects of the database, the workflow and the messages, as JSON
(ADR 0016, decision 148).

``fieldops release`` asks the old and the new version, and ``release.py`` compares the two. It gives
this file to an older image over the standard input, because that one may not have it yet:

    docker run --rm -i --network none fieldops-app:v1.0.0 python - < facts.py

So it needs no settings, and only names that have been in the app for long. When one of them is gone
in an older version, it says "unknown", and then there is no way back.
"""

import json
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path

NOT_KNOWN = "unknown"


def _of(find: Callable[[], object]) -> object:
    try:
        return find()
    except Exception:  # Whatever is missing there, nobody can say that it is the same.
        return NOT_KNOWN


def _migrations() -> list[dict[str, str | None]]:
    """The oldest first. ``oldest_app``: Doc 03 §13."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    # Without the file, so that nothing of it is needed.
    config = Config()
    config.set_main_option("script_location", str(Path.cwd() / "migrations"))
    newest_first = ScriptDirectory.from_config(config).walk_revisions()
    return [
        {"revision": one.revision, "oldest_app": getattr(one.module, "oldest_app", None)}
        for one in reversed(list(newest_first))
    ]


def _workflow() -> object:
    from app.workflows.lifecycle import LIFECYCLE_VERSION

    return LIFECYCLE_VERSION


def _checkpoints() -> object:
    """The library changes its tables by itself (``setup_checkpointer``), and saves the state of a
    run in its own form."""
    from langgraph.checkpoint.postgres import PostgresSaver

    names = ("langgraph", "langgraph-checkpoint", "langgraph-checkpoint-postgres")
    libraries = {name: ".".join(version(name).split(".")[:2]) for name in names}
    return {"tables": len(PostgresSaver.MIGRATIONS), **libraries}


def _messages() -> object:
    from app.workers.jobs import ENVELOPE_VERSION
    from app.workers.workflow import WORKFLOW_ENVELOPE_VERSION

    return [ENVELOPE_VERSION, WORKFLOW_ENVELOPE_VERSION]


def facts() -> dict[str, object]:
    return {
        "migrations": _of(_migrations),
        "workflow": _of(_workflow),
        "checkpoints": _of(_checkpoints),
        "messages": _of(_messages),
    }


if __name__ == "__main__":
    print(json.dumps(facts()))
