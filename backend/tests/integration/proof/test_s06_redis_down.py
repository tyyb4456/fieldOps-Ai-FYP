"""Scenario 6: Redis is away when a decision is committed. The decision is saved at once, the
event waits in the database, and it is sent when Redis is back."""

import time
from urllib.parse import urlsplit

import pytest
from pydantic import SecretStr
from sqlalchemy import func, update

from app.common.types import OutboxStatus
from app.infrastructure.database.models import OutboxEvent
from app.infrastructure.outbox.dispatcher import OutboxDispatcher
from app.workers.celery_app import build_celery
from app.workers.publisher import celery_handlers
from app.workers.workflow import LIFECYCLE_EVENTS
from tests.integration.proof.conftest import REDIS_URL, Proof, S
from tests.integration.proof.proxy import TcpProxy

pytestmark = pytest.mark.proof


def test_without_redis_the_event_waits_and_is_sent_later(proof: Proof) -> None:
    url = urlsplit(REDIS_URL)
    proxy = TcpProxy(url.hostname or "localhost", url.port or 6379)
    try:
        app = build_celery(
            proof.settings.model_copy(
                update={"redis_url": SecretStr(f"redis://127.0.0.1:{proxy.port}{url.path}")}
            )
        )
        app.conf.broker_transport_options = {
            **app.conf.broker_transport_options,
            "global_keyprefix": proof.prefix,
        }
        handlers = {
            name: handler
            for name, handler in celery_handlers(app).items()
            if name in LIFECYCLE_EVENTS
        }
        dispatcher = OutboxDispatcher(proof.factory, handlers, proof.world.organization_id)
        proof.worker()

        proxy.cut()
        started = time.monotonic()
        complaint_id = proof.work.intake.create(confirm_not_duplicate=True).complaint_id
        assert time.monotonic() - started < 2
        created = proof.event_id(complaint_id, "ComplaintCreated")

        counts = dispatcher.run_once()
        assert counts.postponed >= 1
        row = proof.outbox(created)
        assert row.status is OutboxStatus.PENDING
        assert row.last_error is not None
        # Waiting for Redis uses up no attempt.
        assert row.attempt_count == 0

        proxy.restore()
        # The dispatcher would wait 15 seconds before it tries again.
        with proof.factory.begin() as session:
            session.execute(
                update(OutboxEvent).where(OutboxEvent.id == created).values(available_at=func.now())
            )
        proof.wait_until(lambda: dispatcher.run_once().dispatched >= 1, "sent after Redis")
        assert proof.outbox(created).status is OutboxStatus.DISPATCHED
        proof.wait_until(lambda: proof.receipts(created) == 1, "the worker handled it")
        proof.waits(complaint_id, S.WAITING_FOR_HUMAN, "review:")
        app.close()
    finally:
        proxy.close()
