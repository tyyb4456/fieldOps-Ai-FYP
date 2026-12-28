"""The Celery application of the proof's worker processes.

    python -m celery -A tests.integration.proof.worker_app worker -P solo -Q workflow

It is the real application (``build_celery``), with the real lifecycle graph, built from the
environment that the test gives the process, and with:

- ``PROOF_KEYPREFIX``: the Redis keys of one test, so tests never share a queue;
- ``PROOF_VISIBILITY_TIMEOUT``: how soon Redis gives the message of a dead worker back;
- ``PROOF_CHECKPOINT_URL``: the checkpointer's connections go there, through a proxy;
- ``PROOF_FAULT=exit_after_work_order``: the process ends right after the transaction that
  created a work order was committed, before the graph wrote its checkpoint. Only once:
  ``PROOF_FAULT_MARKER`` is a file that the first exit creates.
- ``PROOF_FAULT=pause_after_work_order``: the node waits 5 seconds after that commit, so the
  test can take the checkpoint database away in the middle of the run. Also only once.
- ``PROOF_POST_URL``: emails go to the stand-in for the provider that the test runs there.
- ``PROOF_FAULT=exit_before_sending`` and ``exit_after_sending``: the process ends right before
  the provider is asked, or after it has accepted the email and before that is saved. Only once.
- ``PROOF_FAULT=exit_after:<table>``: see ``exit_after_saving``.
"""

import os
import time
from functools import cache
from typing import Any

import httpx
from pydantic import SecretStr
from sqlalchemy import event
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.infrastructure.checkpointing.factory import Checkpoints
from app.infrastructure.database.engine import build_engine, build_session_factory
from app.infrastructure.database.models import WorkOrder
from app.infrastructure.execution.retries import is_transient
from app.infrastructure.execution.store import SqlWorkflowStore
from app.infrastructure.external_services.resend_client import ResendClient
from app.workers.celery_app import build_celery
from app.workers.jobs import Services
from app.workers.workflow import WorkflowRuntime, lifecycle_definitions, lifecycle_router
from app.workflows.executor import WorkflowExecutor
from tests.integration.proof.faults import (
    PAUSE_SECONDS,
    WORKER_EXIT_CODE,
    exit_after_saving,
    fire_once,
)
from tests.integration.proof.post_office import Detour
from tests.integration.signin import FakeClerk


def _install_faults(session_factory: sessionmaker[Session]) -> None:
    fault = os.environ.get("PROOF_FAULT", "")
    exit_after_saving(session_factory, fault, WORKER_EXIT_CODE)
    if fault not in ("exit_after_work_order", "pause_after_work_order"):
        return

    @event.listens_for(session_factory, "after_flush")
    def _note(session: Session, _: Any) -> None:
        if any(isinstance(row, WorkOrder) for row in session.new):
            session.info["work_order_created"] = True

    @event.listens_for(session_factory, "after_commit")
    def _exit(session: Session) -> None:
        if session.info.pop("work_order_created", False) and fire_once():
            if fault == "pause_after_work_order":
                time.sleep(PAUSE_SECONDS)
                return
            # Like a kill: no cleanup, no acknowledgement, no checkpoint.
            os._exit(WORKER_EXIT_CODE)


class _DyingDetour(Detour):
    def handle_request(self, request: httpx.Request) -> httpx.Response:
        fault = os.environ.get("PROOF_FAULT")
        if fault == "exit_before_sending" and fire_once():
            os._exit(WORKER_EXIT_CODE)
        response = super().handle_request(request)
        if fault == "exit_after_sending" and fire_once():
            os._exit(WORKER_EXIT_CODE)
        return response


settings = Settings(_env_file=None)


@cache
def _session_factory() -> sessionmaker[Session]:
    factory = build_session_factory(build_engine(settings))
    _install_faults(factory)
    return factory


@cache
def _services() -> Services:
    post = os.environ.get("PROOF_POST_URL")
    return Services.build(
        settings,
        session_factory=_session_factory(),
        provider=FakeClerk(),
        # The app's own client, with a key that is none.
        email_sender=None
        if post is None
        else ResendClient(
            "made-up-key", sender="FieldOps <hello@fieldops.test>", transport=_DyingDetour(post)
        ),
    )


@cache
def _workflows() -> WorkflowRuntime:
    factory = _session_factory()
    proxied = os.environ.get("PROOF_CHECKPOINT_URL")
    checkpoints = Checkpoints(
        settings
        if proxied is None
        else settings.model_copy(update={"database_url": SecretStr(proxied)})
    )
    executor = WorkflowExecutor(
        SqlWorkflowStore(factory, lease_seconds=settings.workflow_lease_seconds),
        checkpoints.saver,
        lifecycle_definitions(factory, settings),
        is_transient=is_transient,
        step_limit=settings.workflow_step_limit,
    )
    return WorkflowRuntime(executor, lifecycle_router(factory), checkpoints)


app = build_celery(settings, _services, _workflows)
app.conf.broker_transport_options = {
    **app.conf.broker_transport_options,
    "global_keyprefix": os.environ["PROOF_KEYPREFIX"],
    "visibility_timeout": int(os.environ.get("PROOF_VISIBILITY_TIMEOUT", "8")),
}
