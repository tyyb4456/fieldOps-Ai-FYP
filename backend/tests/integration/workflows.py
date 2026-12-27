"""The lifecycle graph in the test's own process, without Redis (Phase 7, Part B)."""

import atexit
from functools import cache

from pydantic import SecretStr
from sqlalchemy.orm import Session, sessionmaker

from app.config import AppEnv, Settings
from app.workers.workflow import WorkflowRuntime


@cache
def runtime_for(session_factory: sessionmaker[Session]) -> WorkflowRuntime:
    """One for each database. Its checkpoints are in the same database."""
    engine = session_factory.kw["bind"]
    settings = Settings(
        app_env=AppEnv.TEST,
        database_url=SecretStr(engine.url.render_as_string(hide_password=False)),
        redis_url=SecretStr("redis://localhost:1/0"),
        _env_file=None,
    )
    runtime = WorkflowRuntime.build(settings, session_factory)
    atexit.register(runtime.checkpoints.close)
    return runtime
