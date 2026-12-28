"""Works on runs in background threads of this process (ADR 0009, decision 11).

A run does not depend on the request that started it, so closing the browser does not stop it.
Nothing about a run is kept only here: if the process dies, its runs show no sign of life any
more, and another process (or this one, after a restart) marks them as interrupted.
"""

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from app.application.context import ActorContext
from app.application.conversations.answering import AnswerMessage
from app.application.conversations.ending import InterruptLostRuns, give_up
from app.application.conversations.run_ports import Responder, StartedRun
from app.common.exceptions import ServiceUnavailableError
from app.domain.conversations.enums import RunError, RunOutcome
from app.domain.conversations.runs import HEARTBEAT_EVERY, RUNS_AT_ONCE, TIME_LIMIT
from app.domain.organizations.enums import Role
from app.infrastructure.database.unit_of_work import unit_of_work_factory
from app.infrastructure.observability.context import log_fields
from app.infrastructure.observability.outages import Outage
from app.infrastructure.repositories.runs import SqlRunDirectory

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class _Own:
    """A run of this process, waiting or at work."""

    run: StartedRun
    organization_id: UUID
    # When a thread took it. None while it waits in line.
    started: float | None = None


class RunPool:
    """Implements ``RunLauncher``. ``start`` and ``stop`` belong to the life of the API."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        responder: Responder | None,
        *,
        at_once: int = RUNS_AT_ONCE,
        time_limit: timedelta = TIME_LIMIT,
        heartbeat_every: timedelta = HEARTBEAT_EVERY,
    ) -> None:
        self._open_unit_of_work = unit_of_work_factory(session_factory)
        self._directory = SqlRunDirectory(session_factory)
        self._responder = responder
        self._at_once = at_once
        self._time_limit_s = time_limit.total_seconds()
        self._heartbeat_s = heartbeat_every.total_seconds()
        self._lock = threading.Lock()
        self._outage = Outage(
            logger, "nobody can look after the runs", "somebody looks after the runs again"
        )
        self._own: dict[UUID, _Own] = {}
        self._threads: ThreadPoolExecutor | None = None
        self._stopped = threading.Event()
        self._keeper: threading.Thread | None = None

    @property
    def responder_name(self) -> str | None:
        return None if self._responder is None else self._responder.name

    @property
    def roles(self) -> frozenset[Role]:
        return frozenset() if self._responder is None else self._responder.roles

    # --- The life of the process ----------------------------------------------------------

    def start(self) -> None:
        """Opens no connection. The first look at the database is after some seconds."""
        self._stopped = threading.Event()
        self._threads = ThreadPoolExecutor(self._at_once, thread_name_prefix="run")
        self._keeper = threading.Thread(
            target=self._keep, args=(self._stopped,), name="run-keeper", daemon=True
        )
        self._keeper.start()

    def stop(self) -> None:
        """What is not finished is interrupted now, so nobody waits for it."""
        self._stopped.set()
        if self._keeper is not None:
            self._keeper.join()
        threads, self._threads = self._threads, None
        with self._lock:
            left, self._own = list(self._own.values()), {}
        for own in left:
            self._give_up(own, RunOutcome.INTERRUPTED, RunError.ANSWER_INTERRUPTED)
        if threads is not None:
            # A thread that is still at work sees at its next step that the run has ended.
            threads.shutdown(wait=True, cancel_futures=True)

    # --- One run --------------------------------------------------------------------------

    def launch(self, actor: ActorContext, run: StartedRun) -> None:
        threads = self._threads
        if threads is None:
            logger.warning("a run was not started", extra={"chat_run_id": run.run_id})
            return
        own = _Own(run, actor.organization_id)
        with self._lock:
            self._own[run.run_id] = own
        try:
            threads.submit(self._work, actor, own)
        except RuntimeError:  # The process is ending. The run becomes interrupted.
            self._forget(own)

    def _work(self, actor: ActorContext, own: _Own) -> None:
        assert self._responder is not None  # noqa: S101 - otherwise no run is ever saved
        own.started = time.monotonic()
        with log_fields(
            request_id=actor.request_id,
            organization_id=actor.organization_id,
            person_id=actor.user_id,
            chat_run_id=own.run.run_id,
            conversation_id=own.run.conversation_id,
        ):
            try:
                AnswerMessage(self._open_unit_of_work, self._responder).execute(actor, own.run)
                logger.info(
                    "run finished",
                    extra={"duration_ms": round((time.monotonic() - own.started) * 1000, 1)},
                )
            except Exception:
                # Not even its end could be saved. It shows no life any more from now on.
                logger.exception("a run could not be saved")
            finally:
                self._forget(own)

    def _forget(self, own: _Own) -> None:
        with self._lock:
            self._own.pop(own.run.run_id, None)

    def _give_up(self, own: _Own, outcome: RunOutcome, error: RunError) -> None:
        try:
            give_up(self._open_unit_of_work, own.organization_id, own.run, outcome, error)
        except Exception:
            logger.exception("a run could not be ended", extra={"chat_run_id": own.run.run_id})

    # --- All of them ----------------------------------------------------------------------

    def _keep(self, stopped: threading.Event) -> None:
        while not stopped.wait(self._heartbeat_s):
            try:
                self._look_after()
            except ServiceUnavailableError as error:
                self._outage.failed(error.__cause__ or error)
            except Exception:
                logger.exception("looking after the runs failed")
            else:
                self._outage.worked()

    def _look_after(self) -> None:
        now = time.monotonic()
        with self._lock:
            own = list(self._own.values())
        late = [
            one for one in own if one.started is not None and now - one.started > self._time_limit_s
        ]
        for one in late:
            # Its thread may hang. The person gets an answer anyway.
            self._give_up(one, RunOutcome.FAILED, RunError.ANSWER_TOO_LONG)
            self._forget(one)
        late_ids = {one.run.run_id for one in late}
        self._directory.keep_alive(
            [one.run.run_id for one in own if one.run.run_id not in late_ids]
        )
        # Also those of other processes. After the own ones, which are alive.
        InterruptLostRuns(self._directory, self._open_unit_of_work).execute()
