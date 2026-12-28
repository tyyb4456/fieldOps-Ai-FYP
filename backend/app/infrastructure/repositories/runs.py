"""Runs, their events, and the tools that they used (ADR 0009).

Every change is one statement on a run that is still active, so it does not matter who is first:
the run itself, the person who stops it, or the time limit. Only the database's clock is used.
"""

from collections.abc import Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import ColumnElement, CursorResult, delete, func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.application.conversations.run_ports import (
    ModelCalled,
    NewRun,
    RunEvent,
    RunRecord,
    RunRef,
    TokensToday,
)
from app.application.knowledge.sources import Source
from app.common.exceptions import NotFoundError
from app.domain.conversations.enums import (
    RunError,
    RunEventType,
    RunOutcome,
    RunStatus,
    ToolStatus,
)
from app.domain.conversations.runs import ACTIVE, EVENTS_KEPT, LOST_AFTER
from app.infrastructure.database.errors import translate_database_error
from app.infrastructure.database.models import (
    AgentRun,
    AgentRunEvent,
    InvestigationReport,
    ToolExecution,
)
from app.infrastructure.repositories.base import TenantRepository, lock_person


def _is_active() -> ColumnElement[bool]:
    return AgentRun.status.in_(ACTIVE)


def _is_lost() -> ColumnElement[bool]:
    return AgentRun.heartbeat_at < func.now() - LOST_AFTER


def _has_old_events() -> ColumnElement[bool]:
    return AgentRun.events_deleted_at.is_(None) & (AgentRun.finished_at < func.now() - EVENTS_KEPT)


class SqlRunRepository:
    """Implements ``app.application.conversations.run_ports.RunRepository``."""

    def __init__(self, session: Session, organization_id: UUID) -> None:
        self._session = session
        self._organization_id = organization_id
        self._rows = TenantRepository(AgentRun, session, organization_id)
        self._events = TenantRepository(AgentRunEvent, session, organization_id)
        self._tools = TenantRepository(ToolExecution, session, organization_id)

    def _one(self, *conditions: ColumnElement[bool]) -> RunRecord | None:
        row = self._session.execute(
            self._rows.query()
            .with_only_columns(AgentRun, _is_active() & _is_lost())
            .where(*conditions)
            .order_by(AgentRun.created_at.desc())
            .limit(1)
            .execution_options(populate_existing=True)
        ).one_or_none()
        if row is None:
            return None
        run, lost = row
        return RunRecord(
            id=run.id,
            conversation_id=run.conversation_id,
            user_message_id=run.user_message_id,
            answer_message_id=run.answer_message_id,
            status=run.status,
            error_code=run.error_code,
            created_at=run.created_at,
            lost=lost,
            events_deleted=run.events_deleted_at is not None,
        )

    def add(self, new: NewRun) -> RunRecord:
        row = self._rows.add(
            AgentRun(
                conversation_id=new.conversation_id,
                user_message_id=new.user_message_id,
                answer_message_id=uuid4(),
                created_by_user_id=new.created_by_user_id,
                responder=new.responder,
                request_id=new.request_id,
            )
        )
        return self.get(new.conversation_id, row.id)

    def get(self, conversation_id: UUID, run_id: UUID) -> RunRecord:
        found = self._one(AgentRun.conversation_id == conversation_id, AgentRun.id == run_id)
        if found is None:
            raise NotFoundError()
        return found

    def latest(self, conversation_id: UUID) -> RunRecord | None:
        return self._one(AgentRun.conversation_id == conversation_id)

    def times_since(self, user_id: UUID, since: datetime) -> Sequence[datetime]:
        lock_person(self._session, user_id)
        return self._session.scalars(
            select(AgentRun.created_at).where(
                AgentRun.organization_id == self._organization_id,
                AgentRun.created_by_user_id == user_id,
                AgentRun.created_at > since,
            )
        ).all()

    def _change(self, run_id: UUID, *conditions: ColumnElement[bool], **values: Any) -> bool:
        changed = self._session.execute(
            update(AgentRun)
            .where(
                AgentRun.organization_id == self._organization_id,
                AgentRun.id == run_id,
                *conditions,
            )
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        return cast("CursorResult[Any]", changed).rowcount == 1

    def claim(self, run_id: UUID) -> bool:
        return self._change(
            run_id,
            AgentRun.status == RunStatus.QUEUED,
            status=RunStatus.RUNNING,
            started_at=func.now(),
            heartbeat_at=func.now(),
        )

    def append(self, run_id: UUID, type_: RunEventType, payload: Mapping[str, object]) -> bool:
        # The row stays locked until the commit. So the numbers have no gaps, and a reader never
        # sees a number before the ones in front of it.
        sequence = self._session.scalar(
            update(AgentRun)
            .where(
                AgentRun.organization_id == self._organization_id,
                AgentRun.id == run_id,
                _is_active(),
            )
            .values(event_count=AgentRun.event_count + 1)
            .returning(AgentRun.event_count)
            .execution_options(synchronize_session=False)
        )
        if sequence is None:
            return False
        self._events.add(
            AgentRunEvent(run_id=run_id, sequence=sequence, event_type=type_, payload=dict(payload))
        )
        return True

    def events_after(self, run_id: UUID, sequence: int, *, limit: int) -> Sequence[RunEvent]:
        rows = self._session.scalars(
            self._events.query()
            .where(AgentRunEvent.run_id == run_id, AgentRunEvent.sequence > sequence)
            .order_by(AgentRunEvent.sequence)
            .limit(limit)
        )
        return [
            RunEvent(sequence=row.sequence, type=row.event_type, payload=row.payload)
            for row in rows
        ]

    def written_text(self, run_id: UUID) -> str:
        pieces = self._session.scalars(
            self._events.query()
            .with_only_columns(AgentRunEvent.payload["delta"].astext)
            .where(
                AgentRunEvent.run_id == run_id,
                AgentRunEvent.event_type == RunEventType.TEXT_DELTA,
            )
            .order_by(AgentRunEvent.sequence)
        )
        return "".join(pieces)

    def named_sources(self, run_id: UUID) -> tuple[Source, ...] | None:
        saved = self._session.scalars(
            self._events.query()
            .with_only_columns(AgentRunEvent.payload)
            .where(AgentRunEvent.run_id == run_id, AgentRunEvent.event_type == RunEventType.SOURCES)
            .order_by(AgentRunEvent.sequence)
        ).all()
        if not saved:
            return None
        return tuple(dict.fromkeys(Source.of(one) for event in saved for one in event["sources"]))

    def finish(self, run_id: UUID, outcome: RunOutcome, error: RunError | None) -> None:
        self._change(
            run_id,
            _is_active(),
            status=RunStatus(outcome.value),
            error_code=error,
            finished_at=func.now(),
        )
        self._end_tools(ToolExecution.run_id == run_id, ToolStatus.CANCELLED, None)

    def start_tool(self, run_id: UUID, name: str, arguments: Mapping[str, object]) -> UUID:
        return self._tools.add(
            ToolExecution(run_id=run_id, tool_name=name, arguments=dict(arguments))
        ).id

    def end_tool(self, tool_id: UUID, status: ToolStatus, error_code: str | None) -> None:
        self._end_tools(ToolExecution.id == tool_id, status, error_code)

    def _end_tools(
        self, which: ColumnElement[bool], status: ToolStatus, error_code: str | None
    ) -> None:
        self._session.execute(
            update(ToolExecution)
            .where(
                ToolExecution.organization_id == self._organization_id,
                ToolExecution.status == ToolStatus.RUNNING,
                which,
            )
            .values(status=status, error_code=error_code, finished_at=func.clock_timestamp())
            .execution_options(synchronize_session=False)
        )

    def count_model_call(self, run_id: UUID, call: ModelCalled) -> None:
        self._change(
            run_id,
            model=call.model,
            prompt_version=call.prompt_version,
            model_calls=AgentRun.model_calls + 1,
            input_tokens=AgentRun.input_tokens + call.input_tokens,
            output_tokens=AgentRun.output_tokens + call.output_tokens,
        )

    def delete_old_events(self, *, limit: int) -> int:
        run_ids = self._session.scalars(
            self._rows.query()
            .with_only_columns(AgentRun.id)
            .where(_has_old_events())
            .order_by(AgentRun.finished_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        ).all()
        if run_ids:
            self._session.execute(
                delete(AgentRunEvent)
                .where(
                    AgentRunEvent.organization_id == self._organization_id,
                    AgentRunEvent.run_id.in_(run_ids),
                )
                .execution_options(synchronize_session=False)
            )
            self._session.execute(
                update(AgentRun)
                .where(AgentRun.organization_id == self._organization_id, AgentRun.id.in_(run_ids))
                .values(events_deleted_at=func.now())
                .execution_options(synchronize_session=False)
            )
        return len(run_ids)


class SqlRunDirectory:
    """Implements ``app.application.conversations.run_ports.RunDirectory``."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    @contextmanager
    def _transaction(self) -> Iterator[Session]:
        try:
            with self._session_factory.begin() as session:
                yield session
        except Exception as error:
            if (translated := translate_database_error(error)) is not None:
                raise translated from error
            raise

    def keep_alive(self, run_ids: Collection[UUID]) -> None:
        if not run_ids:
            return
        with self._transaction() as session:
            session.execute(
                update(AgentRun)
                .where(AgentRun.id.in_(run_ids), _is_active())
                .values(heartbeat_at=func.now())
                .execution_options(synchronize_session=False)
            )

    def lost(self, *, limit: int) -> Sequence[RunRef]:
        with self._transaction() as session:
            rows = session.execute(
                select(AgentRun.id, AgentRun.conversation_id, AgentRun.organization_id)
                .where(_is_active(), _is_lost())
                .order_by(AgentRun.heartbeat_at)
                .limit(limit)
            )
            return [
                RunRef(
                    run_id=row.id,
                    conversation_id=row.conversation_id,
                    organization_id=row.organization_id,
                )
                for row in rows
            ]

    def organizations_with_old_events(self) -> Sequence[UUID]:
        with self._transaction() as session:
            return session.scalars(
                select(AgentRun.organization_id).where(_has_old_events()).distinct()
            ).all()

    def tokens_today(self, user_id: UUID) -> TokensToday:
        used = func.sum(AgentRun.input_tokens + AgentRun.output_tokens)
        with self._transaction() as session:
            person, everybody = session.execute(
                select(
                    func.coalesce(used.filter(AgentRun.created_by_user_id == user_id), 0),
                    func.coalesce(used, 0),
                ).where(AgentRun.created_at >= _midnight())
            ).one()
            investigations = _investigation_tokens(session)
        return TokensToday(person=person, everybody=everybody + investigations)

    def server_tokens_today(self) -> int:
        """Of agents and investigations together, for the investigation's budget (ADR 0011
        decision 8). An investigation has no person, so only the server's limit applies."""
        with self._transaction() as session:
            agents = session.scalar(
                select(
                    func.coalesce(func.sum(AgentRun.input_tokens + AgentRun.output_tokens), 0)
                ).where(AgentRun.created_at >= _midnight())
            )
            return int(agents or 0) + _investigation_tokens(session)


def _midnight() -> ColumnElement[Any]:
    return func.date_trunc("day", func.now(), "UTC")


def _investigation_tokens(session: Session) -> int:
    used = session.scalar(
        select(
            func.coalesce(
                func.sum(InvestigationReport.input_tokens + InvestigationReport.output_tokens), 0
            )
        ).where(InvestigationReport.created_at >= _midnight())
    )
    return int(used or 0)
