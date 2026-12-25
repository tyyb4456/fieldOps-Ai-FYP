"""Documents of the knowledge base, their versions, and the checks of their files."""

from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Select, exists, func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from app.application.knowledge.events import JOB
from app.application.knowledge.registry import (
    DocumentFilter,
    DocumentRecord,
    JobRecord,
    KnowledgeRef,
    NewDocument,
    NewVersion,
    SameFile,
    VersionRecord,
)
from app.application.paging import Page
from app.common.exceptions import NotFoundError
from app.common.types import OutboxStatus
from app.domain.knowledge.documents import OPEN_JOBS, Equipment, VersionStatus
from app.infrastructure.database.errors import translate_database_error
from app.infrastructure.database.models import (
    IngestionJob,
    KnowledgeDocument,
    KnowledgeDocumentModel,
    KnowledgeDocVersion,
    OutboxEvent,
    User,
)
from app.infrastructure.repositories.base import lock_organization
from app.infrastructure.repositories.setup_views import contains, next_rows


class SqlKnowledgeRepository:
    """Implements ``app.application.knowledge.registry.KnowledgeRepository``."""

    def __init__(self, session: Session, organization_id: UUID) -> None:
        self._session = session
        self._organization_id = organization_id

    # --- Upload ---------------------------------------------------------------------------

    def uploaded_since(self, since: datetime) -> int:
        lock_organization(self._session, self._organization_id)
        return (
            self._session.scalar(
                select(func.count())
                .select_from(KnowledgeDocVersion)
                .where(self._own(KnowledgeDocVersion), KnowledgeDocVersion.created_at > since)
            )
            or 0
        )

    def same_file(self, checksum_sha256: str) -> SameFile | None:
        row = self._session.execute(
            select(KnowledgeDocument.id, KnowledgeDocument.title)
            .join(KnowledgeDocVersion, KnowledgeDocVersion.document_id == KnowledgeDocument.id)
            .where(
                self._own(KnowledgeDocument),
                self._own(KnowledgeDocVersion),
                KnowledgeDocVersion.checksum_sha256 == checksum_sha256,
                KnowledgeDocVersion.status != VersionStatus.REJECTED,
            )
        ).one_or_none()
        return None if row is None else SameFile(document_id=row.id, title=row.title)

    def add_document(self, new: NewDocument) -> UUID:
        document = KnowledgeDocument(
            organization_id=self._organization_id,
            title=new.title,
            doc_type=new.doc_type,
            audience=new.audience,
            publisher=new.publisher,
            language=new.language,
        )
        self._session.add(document)
        self._session.flush()
        for one in new.equipment:
            self._session.add(
                KnowledgeDocumentModel(
                    organization_id=self._organization_id,
                    document_id=document.id,
                    manufacturer=one.manufacturer,
                    model=one.model,
                )
            )
        self._session.flush()
        return document.id

    def add_version(self, document_id: UUID, new: NewVersion) -> None:
        # Two versions at the same moment must not get the same number.
        document = self._session.scalars(
            select(KnowledgeDocument)
            .where(self._own(KnowledgeDocument), KnowledgeDocument.id == document_id)
            .with_for_update()
        ).one_or_none()
        if document is None:
            raise NotFoundError()
        last = self._session.scalar(
            select(func.max(KnowledgeDocVersion.number)).where(
                self._own(KnowledgeDocVersion), KnowledgeDocVersion.document_id == document_id
            )
        )
        self._session.add(
            KnowledgeDocVersion(
                id=new.id,
                organization_id=self._organization_id,
                document_id=document_id,
                number=(last or 0) + 1,
                revision=new.revision,
                file_name=new.file_name,
                storage_key=new.storage_key,
                checksum_sha256=new.checksum_sha256,
                size_bytes=new.size_bytes,
                uploaded_by_user_id=new.uploaded_by_user_id,
            )
        )
        self._session.flush()

    def add_job(self, version_id: UUID) -> UUID:
        job = IngestionJob(organization_id=self._organization_id, document_version_id=version_id)
        self._session.add(job)
        self._session.flush()
        return job.id

    # --- Reading --------------------------------------------------------------------------

    def get(self, document_id: UUID) -> DocumentRecord:
        document = self._session.scalars(
            select(KnowledgeDocument).where(
                self._own(KnowledgeDocument), KnowledgeDocument.id == document_id
            )
        ).one_or_none()
        if document is None:
            raise NotFoundError()
        versions = self._versions(KnowledgeDocVersion.document_id == document_id)
        return self._records([document], versions)[0]

    def list(self, page: Page, wanted: DocumentFilter) -> Sequence[DocumentRecord]:
        document = KnowledgeDocument
        statement = next_rows(
            select(document).where(self._own(document)),
            page,
            (document.created_at, document.id),
            newest_first=True,
        ).where(*self._having(page.text))
        if wanted.doc_type is not None:
            statement = statement.where(document.doc_type == wanted.doc_type)
        if wanted.audience is not None:
            statement = statement.where(document.audience == wanted.audience)
        if wanted.status is not None:
            statement = statement.where(
                exists().where(
                    self._own(KnowledgeDocVersion),
                    KnowledgeDocVersion.document_id == document.id,
                    KnowledgeDocVersion.status == wanted.status,
                    self._is_newest(),
                )
            )
        found = self._session.scalars(statement).all()
        versions = self._versions(
            KnowledgeDocVersion.document_id.in_([one.id for one in found]), self._is_newest()
        )
        return self._records(found, versions)

    def lock_version(self, document_id: UUID, version_id: UUID) -> VersionRecord:
        self._version(version_id, lock=True)
        found = self._versions(
            KnowledgeDocVersion.id == version_id, KnowledgeDocVersion.document_id == document_id
        )
        if not found:
            raise NotFoundError()
        return found[0][1]

    def job(self, job_id: UUID, *, lock: bool = False) -> JobRecord:
        if lock:
            self._job(job_id, lock=True)
        row = self._session.execute(
            select(IngestionJob, KnowledgeDocVersion)
            .join(KnowledgeDocVersion, KnowledgeDocVersion.id == IngestionJob.document_version_id)
            .where(self._own(IngestionJob), IngestionJob.id == job_id)
        ).one_or_none()
        if row is None:
            raise NotFoundError()
        return _job_record(*row)

    # --- Changing -------------------------------------------------------------------------

    def change_version(self, version_id: UUID, **values: object) -> None:
        self._set(self._version(version_id), values)

    def change_job(self, job_id: UUID, **values: object) -> None:
        self._set(self._job(job_id), values)

    def rejected_file(self, version_id: UUID) -> str | None:
        version = self._version(version_id, lock=True)
        if version.status is not VersionStatus.REJECTED or version.file_deleted_at is not None:
            return None
        return version.storage_key

    # --- Helpers --------------------------------------------------------------------------

    def _own(self, model: Any) -> Any:
        return model.organization_id == self._organization_id

    def _set(self, row: object, values: dict[str, object]) -> None:
        for field, value in values.items():
            setattr(row, field, value)
        self._session.flush()

    def _one[RowT: (KnowledgeDocVersion, IngestionJob)](
        self, model: type[RowT], row_id: UUID, *, lock: bool
    ) -> RowT:
        statement = select(model).where(self._own(model), model.id == row_id)
        if lock:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        row = self._session.scalars(statement).one_or_none()
        if row is None:
            raise NotFoundError()
        return row

    def _version(self, version_id: UUID, *, lock: bool = False) -> KnowledgeDocVersion:
        return self._one(KnowledgeDocVersion, version_id, lock=lock)

    def _job(self, job_id: UUID, *, lock: bool = False) -> IngestionJob:
        return self._one(IngestionJob, job_id, lock=lock)

    def _having(self, text: str | None) -> Iterable[Any]:
        """The text is in the title, the publisher, or a model."""
        if text is None:
            return ()
        model = KnowledgeDocumentModel
        is_about = exists().where(
            self._own(model),
            model.document_id == KnowledgeDocument.id,
            *contains(text, model.manufacturer, model.model),
        )
        return (
            or_(*contains(text, KnowledgeDocument.title, KnowledgeDocument.publisher), is_about),
        )

    def _is_newest(self) -> Any:
        version = KnowledgeDocVersion.__table__.alias("later")
        return ~exists().where(
            version.c.organization_id == self._organization_id,
            version.c.document_id == KnowledgeDocVersion.document_id,
            version.c.number > KnowledgeDocVersion.number,
        )

    def _versions(self, *conditions: Any) -> Sequence[tuple[UUID, VersionRecord]]:
        """With the document of each. The newest first."""
        later = IngestionJob.__table__.alias("later_job")
        is_latest_job = ~exists().where(
            later.c.organization_id == self._organization_id,
            later.c.document_version_id == IngestionJob.document_version_id,
            later.c.created_at > IngestionJob.created_at,
        )
        statement: Select[KnowledgeDocVersion, IngestionJob, str] = (
            select(KnowledgeDocVersion, IngestionJob, User.display_name)
            .join(IngestionJob, IngestionJob.document_version_id == KnowledgeDocVersion.id)
            .join(User, User.id == KnowledgeDocVersion.uploaded_by_user_id)
            .where(
                self._own(KnowledgeDocVersion), self._own(IngestionJob), is_latest_job, *conditions
            )
            .order_by(KnowledgeDocVersion.number.desc())
        )
        return [
            (version.document_id, _version_record(version, job, uploaded_by))
            for version, job, uploaded_by in self._session.execute(statement)
        ]

    def _records(
        self,
        documents: Sequence[KnowledgeDocument],
        versions: Sequence[tuple[UUID, VersionRecord]],
    ) -> Sequence[DocumentRecord]:
        model = KnowledgeDocumentModel
        equipment: dict[UUID, list[Equipment]] = {}
        for row in self._session.scalars(
            select(model)
            .where(self._own(model), model.document_id.in_([one.id for one in documents]))
            .order_by(model.created_at, model.id)
        ):
            equipment.setdefault(row.document_id, []).append(Equipment(row.manufacturer, row.model))
        return [
            DocumentRecord(
                id=document.id,
                title=document.title,
                doc_type=document.doc_type,
                audience=document.audience,
                publisher=document.publisher,
                language=document.language,
                equipment=tuple(equipment.get(document.id, ())),
                created_at=document.created_at,
                versions=tuple(version for of, version in versions if of == document.id),
            )
            for document in documents
        ]


def _job_record(job: IngestionJob, version: KnowledgeDocVersion) -> JobRecord:
    return JobRecord(
        id=job.id,
        document_id=version.document_id,
        version_id=version.id,
        version_status=version.status,
        refusal=version.refusal,
        storage_key=version.storage_key,
        status=job.status,
        stage=job.stage,
        problem=job.problem,
        attempts=job.attempts,
        claimed_by=job.claimed_by,
        claimed_until=job.claimed_until,
        created_at=job.created_at,
        ended_at=job.ended_at,
    )


def _version_record(
    version: KnowledgeDocVersion, job: IngestionJob, uploaded_by: str
) -> VersionRecord:
    return VersionRecord(
        id=version.id,
        number=version.number,
        revision=version.revision,
        status=version.status,
        refusal=version.refusal,
        file_name=version.file_name,
        size_bytes=version.size_bytes,
        page_count=version.page_count,
        uploaded_by=uploaded_by,
        created_at=version.created_at,
        job=_job_record(job, version),
    )


class SqlKnowledgeDirectory:
    """Implements ``app.application.knowledge.registry.KnowledgeDirectory``.

    It looks at the documents of all organizations, but gives out nothing except their IDs.
    """

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    @contextmanager
    def _read(self) -> Iterator[Session]:
        try:
            with self._session_factory() as session:
                yield session
        except Exception as error:
            if (translated := translate_database_error(error)) is not None:
                raise translated from error
            raise

    def _find(self, model: Any, *conditions: Any, limit: int) -> Sequence[KnowledgeRef]:
        with self._read() as session:
            rows = session.execute(
                select(model.id, model.organization_id)
                .where(*conditions)
                .order_by(model.updated_at, model.id)
                .limit(limit)
            )
            return [KnowledgeRef(id=row.id, organization_id=row.organization_id) for row in rows]

    def forgotten_jobs(self, *, before: datetime, limit: int) -> Sequence[KnowledgeRef]:
        has_event = exists().where(
            OutboxEvent.organization_id == IngestionJob.organization_id,
            OutboxEvent.aggregate_type == JOB,
            OutboxEvent.aggregate_id == IngestionJob.id,
            # Its task can still be waiting for a free worker.
            or_(OutboxEvent.status == OutboxStatus.PENDING, OutboxEvent.dispatched_at > before),
        )
        return self._find(
            IngestionJob,
            IngestionJob.status.in_(OPEN_JOBS),
            IngestionJob.updated_at < before,
            or_(IngestionJob.claimed_until.is_(None), IngestionJob.claimed_until < before),
            ~has_event,
            limit=limit,
        )

    def rejected_files(self, *, limit: int) -> Sequence[KnowledgeRef]:
        return self._find(
            KnowledgeDocVersion,
            KnowledgeDocVersion.status == VersionStatus.REJECTED,
            KnowledgeDocVersion.file_deleted_at.is_(None),
            limit=limit,
        )
