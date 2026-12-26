"""Documents of the knowledge base, their versions, their jobs, and their text."""

from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Select,
    and_,
    case,
    delete,
    exists,
    func,
    literal,
    not_,
    or_,
    select,
    text,
    update,
)
from sqlalchemy.orm import Session, sessionmaker

from app.application.knowledge.documents import Page as TextPage
from app.application.knowledge.events import JOB
from app.application.knowledge.prepare import embedded_text
from app.application.knowledge.registry import (
    ChunkCount,
    ChunkText,
    DocumentFilter,
    DocumentRecord,
    FoundChunk,
    FoundChunks,
    FoundText,
    JobRecord,
    KnowledgeRef,
    NewChunk,
    NewDocument,
    NewVersion,
    ReadPage,
    SameFile,
    VersionRecord,
)
from app.application.paging import Page
from app.common.exceptions import NotFoundError
from app.common.types import OutboxStatus
from app.domain.knowledge.documents import (
    FIRST_STAGES,
    OPEN_JOBS,
    Audience,
    DocType,
    Equipment,
    JobKind,
    JobProblem,
    JobStatus,
    PageProblem,
    TextQuality,
    VersionStatus,
)
from app.infrastructure.database.errors import translate_database_error
from app.infrastructure.database.models import (
    IngestionJob,
    KnowledgeChunk,
    KnowledgeDocument,
    KnowledgeDocumentModel,
    KnowledgeDocVersion,
    KnowledgePage,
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
                not_(
                    and_(
                        KnowledgeDocVersion.status == VersionStatus.REVOKED,
                        KnowledgeDocVersion.file_deleted_at.is_not(None),
                    )
                ),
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
        self._add_equipment(document.id, new.equipment)
        return document.id

    def _add_equipment(self, document_id: UUID, equipment: Iterable[Equipment]) -> None:
        for one in equipment:
            self._session.add(
                KnowledgeDocumentModel(
                    organization_id=self._organization_id,
                    document_id=document_id,
                    manufacturer=one.manufacturer,
                    model=one.model,
                )
            )
        self._session.flush()

    def add_version(self, document_id: UUID, new: NewVersion) -> None:
        # Two versions at the same moment must not get the same number.
        self._one(KnowledgeDocument, document_id, lock=True)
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

    def add_job(self, version_id: UUID, kind: JobKind) -> UUID:
        job = IngestionJob(
            organization_id=self._organization_id, document_version_id=version_id, kind=kind
        )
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
                    self._is_in_the_list(),
                )
            )
        found = self._session.scalars(statement).all()
        versions = self._versions(
            KnowledgeDocVersion.document_id.in_([one.id for one in found]), self._is_in_the_list()
        )
        return self._records(found, versions)

    def lock_document(self, document_id: UUID) -> DocumentRecord:
        self._one(KnowledgeDocument, document_id, lock=True)
        version = KnowledgeDocVersion
        self._session.execute(
            select(version.id)
            .where(self._own(version), version.document_id == document_id)
            .order_by(version.id)
            .with_for_update()
        )
        self._session.expire_all()
        return self.get(document_id)

    def lock_version(self, document_id: UUID | None, version_id: UUID) -> VersionRecord:
        self._version(version_id, lock=True)
        ((of, version),) = self._versions(KnowledgeDocVersion.id == version_id)
        if document_id not in (None, of):
            raise NotFoundError()
        return version

    def job(self, job_id: UUID, *, lock: bool = False) -> JobRecord:
        if lock:
            # The version first, as everybody else does. Otherwise two could wait for each other.
            self._version(self._job(job_id).document_version_id, lock=True)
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

    def change_document(
        self, document_id: UUID, values: Mapping[str, object], equipment: tuple[Equipment, ...]
    ) -> None:
        document = self._one(KnowledgeDocument, document_id, lock=True)
        # Also when only the equipment changes, so that its version counts up.
        self._set(document, {**values, "updated_at": datetime.now(UTC)})
        model = KnowledgeDocumentModel
        self._session.execute(
            delete(model).where(self._own(model), model.document_id == document_id)
        )
        self._add_equipment(document_id, equipment)

    def cancel_open_job(self, version_id: UUID) -> JobKind | None:
        job = self._session.scalars(
            select(IngestionJob)
            .where(
                self._own(IngestionJob),
                IngestionJob.document_version_id == version_id,
                IngestionJob.status.in_(OPEN_JOBS),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        ).one_or_none()
        if job is None:
            return None
        self._set(
            job,
            {
                "status": JobStatus.FAILED,
                "problem": JobProblem.CANCELLED,
                "stage": job.stage or FIRST_STAGES[job.kind],
                "ended_at": datetime.now(UTC),
                "claimed_by": None,
                "claimed_until": None,
            },
        )
        return job.kind

    def rejected_file(self, version_id: UUID) -> str | None:
        version = self._version(version_id, lock=True)
        if version.status is not VersionStatus.REJECTED or version.file_deleted_at is not None:
            return None
        return version.storage_key

    # --- Text -----------------------------------------------------------------------------

    def _pages_of(self, version_id: UUID) -> tuple[Any, ...]:
        return self._own(KnowledgePage), KnowledgePage.document_version_id == version_id

    def page_numbers(self, version_id: UUID) -> frozenset[int]:
        return frozenset(
            self._session.scalars(select(KnowledgePage.number).where(*self._pages_of(version_id)))
        )

    def add_pages(self, version_id: UUID, pages: Sequence[ReadPage]) -> None:
        self._session.add_all(
            KnowledgePage(
                organization_id=self._organization_id,
                document_version_id=version_id,
                number=page.number,
                text=page.text,
                problem=page.problem,
            )
            for page in pages
        )
        self._session.flush()

    def page(self, version_id: UUID, number: int) -> ReadPage | None:
        row = self._session.scalars(
            select(KnowledgePage).where(*self._pages_of(version_id), KnowledgePage.number == number)
        ).one_or_none()
        if row is None:
            return None
        return ReadPage(number=row.number, text=row.text, problem=row.problem)

    def text(self, version_id: UUID) -> tuple[TextPage, ...]:
        rows = self._session.execute(
            select(KnowledgePage.number, KnowledgePage.text)
            .where(
                *self._pages_of(version_id),
                KnowledgePage.problem.is_distinct_from(PageProblem.NOT_READ),
            )
            .order_by(KnowledgePage.number)
        )
        return tuple(TextPage(row.number, row.text) for row in rows)

    def problem_pages(self, version_id: UUID) -> Mapping[PageProblem, tuple[int, ...]]:
        found: dict[PageProblem, tuple[int, ...]] = {}
        for number, problem in self._session.execute(
            select(KnowledgePage.number, KnowledgePage.problem)
            .where(*self._pages_of(version_id), KnowledgePage.problem.is_not(None))
            .order_by(KnowledgePage.number)
        ):
            if problem is not None:
                found[problem] = (*found.get(problem, ()), number)
        return found

    def forget_unread_pages(self, version_id: UUID) -> None:
        self._session.execute(
            delete(KnowledgePage).where(
                *self._pages_of(version_id), KnowledgePage.problem == PageProblem.NOT_READ
            )
        )

    def delete_pages(self, version_id: UUID) -> None:
        self._session.execute(delete(KnowledgePage).where(*self._pages_of(version_id)))

    # --- Chunks ---------------------------------------------------------------------------

    def add_chunks(
        self, version_id: UUID, job_id: UUID, chunks: Sequence[NewChunk], *, model: str
    ) -> None:
        chunk = KnowledgeChunk
        known = {
            row.content_hash: row.embedding
            for row in self._session.execute(
                select(chunk.content_hash, chunk.embedding).where(
                    self._own(chunk),
                    chunk.document_version_id == version_id,
                    chunk.embedding_model == model,
                    chunk.embedding.is_not(None),
                )
            )
        }
        self._session.add_all(
            KnowledgeChunk(
                organization_id=self._organization_id,
                document_version_id=version_id,
                ingestion_job_id=job_id,
                position=new.piece.position,
                text=new.piece.text,
                context=new.context,
                section=new.piece.section,
                page_start=new.piece.page_start,
                page_end=new.piece.page_end,
                kind=new.piece.kind,
                content_hash=new.content_hash,
                embedding_model=model,
                embedding=known.get(new.content_hash),
            )
            for new in chunks
        )
        self._session.flush()

    def count_chunks(self, job_id: UUID) -> ChunkCount:
        row = self._session.execute(
            select(
                func.count().label("total"),
                func.count(KnowledgeChunk.embedding).label("embedded"),
            ).where(self._own(KnowledgeChunk), KnowledgeChunk.ingestion_job_id == job_id)
        ).one()
        return ChunkCount(total=row.total, embedded=row.embedded)

    def chunks_to_embed(self, job_id: UUID, *, limit: int) -> Sequence[ChunkText]:
        chunk = KnowledgeChunk
        rows = self._session.execute(
            select(chunk.id, chunk.context, chunk.text)
            .where(self._own(chunk), chunk.ingestion_job_id == job_id, chunk.embedding.is_(None))
            .order_by(chunk.position)
            .limit(limit)
        )
        return [ChunkText(id=row.id, text=embedded_text(row.context, row.text)) for row in rows]

    def embedding_model(self, job_id: UUID) -> str | None:
        return self._session.scalar(
            select(KnowledgeChunk.embedding_model)
            .where(self._own(KnowledgeChunk), KnowledgeChunk.ingestion_job_id == job_id)
            .limit(1)
        )

    def save_vectors(self, vectors: Mapping[UUID, Sequence[float]]) -> None:
        for chunk_id, vector in vectors.items():
            self._session.execute(
                update(KnowledgeChunk)
                .where(self._own(KnowledgeChunk), KnowledgeChunk.id == chunk_id)
                .values(embedding=list(vector))
                .execution_options(synchronize_session=False)
            )

    def delete_chunks(self, version_id: UUID, *, except_of: Sequence[UUID] = ()) -> None:
        self._session.execute(
            delete(KnowledgeChunk)
            .where(
                self._own(KnowledgeChunk),
                KnowledgeChunk.document_version_id == version_id,
                KnowledgeChunk.ingestion_job_id.not_in(except_of),
            )
            .execution_options(synchronize_session=False)
        )

    # --- Search ---------------------------------------------------------------------------

    def _searchable(self, *columns: Any) -> Any:
        """Every search starts here."""
        return (
            select(*columns)
            .select_from(KnowledgeChunk)
            .join(KnowledgeDocVersion, KnowledgeDocVersion.id == KnowledgeChunk.document_version_id)
            .join(
                KnowledgeDocument,
                and_(
                    KnowledgeDocument.organization_id == KnowledgeDocVersion.organization_id,
                    KnowledgeDocument.id == KnowledgeDocVersion.document_id,
                ),
            )
            .where(*findable(self._organization_id))
        )

    def find_chunks(
        self,
        audience: Audience,
        *,
        terms: Sequence[str],
        model: str | None,
        vector: Sequence[float] | None,
        doc_type: DocType | None,
        nearest: int,
    ) -> FoundChunks:
        chunk, visible = KnowledgeChunk, _for(audience)
        comparable = and_(chunk.embedding_model == model, chunk.embedding.is_not(None))
        similarity: Any = literal(-1.0)
        if vector is not None:
            similarity = case(
                (comparable, 1 - chunk.embedding.cosine_distance(list(vector))), else_=-1.0
            )
        # A slash separates here as it does in the column.
        having = [
            chunk.content_tsv.op("@@")(
                func.phraseto_tsquery(
                    text("'simple'::regconfig"), func.translate(term, "/\\|", "   ")
                )
            )
            for term in terms
        ]
        columns = (
            chunk.id,
            chunk.document_version_id,
            KnowledgeDocument.id.label("document_id"),
            KnowledgeDocument.doc_type,
            chunk.position,
            chunk.section,
            chunk.kind,
            similarity.label("similarity"),
            *(one.label(f"term_{place}") for place, one in enumerate(having)),
        )
        rows: dict[UUID, Any] = {}
        known: set[str] = set()

        def terms_of(row: Any) -> tuple[str, ...]:
            return tuple(t for place, t in enumerate(terms) if getattr(row, f"term_{place}"))

        if having:
            for row in self._session.execute(
                self._searchable(*columns).where(*visible, or_(*having))
            ):
                known.update(terms_of(row))
                if doc_type in (None, row.doc_type):
                    rows[row.id] = row
        if vector is not None:
            of_type = () if doc_type is None else (KnowledgeDocument.doc_type == doc_type,)
            for row in self._session.execute(
                self._searchable(*columns)
                .where(*visible, *of_type, comparable)
                # The ID, so that equal ones always come in the same order.
                .order_by(chunk.embedding.cosine_distance(list(vector)), chunk.id)
                .limit(nearest)
            ):
                rows.setdefault(row.id, row)
        equipment = self._equipment_of({row.document_id for row in rows.values()})
        return FoundChunks(
            chunks=[
                FoundChunk(
                    id=row.id,
                    document_version_id=row.document_version_id,
                    position=row.position,
                    section=row.section,
                    kind=row.kind,
                    similarity=float(row.similarity),
                    terms=terms_of(row),
                    equipment=equipment.get(row.document_id, ()),
                )
                for row in rows.values()
            ],
            known=tuple(term for term in terms if term in known),
            has_other_models=model is not None
            and bool(
                self._session.scalar(
                    select(self._searchable(chunk.id).where(*visible, not_(comparable)).exists())
                )
            ),
        )

    def chunk_texts(self, chunk_ids: Sequence[UUID]) -> Mapping[UUID, FoundText]:
        if not chunk_ids:
            return {}
        page = KnowledgePage
        unreadable = exists().where(
            page.organization_id == self._organization_id,
            page.document_version_id == KnowledgeChunk.document_version_id,
            page.number.between(KnowledgeChunk.page_start, KnowledgeChunk.page_end),
            page.problem == PageProblem.UNREADABLE_SIGNS,
        )
        rows = self._session.execute(
            self._searchable(
                KnowledgeChunk, KnowledgeDocument, KnowledgeDocVersion, unreadable.label("bad")
            ).where(KnowledgeChunk.id.in_(chunk_ids))
        ).all()
        equipment = self._equipment_of({document.id for _, document, *_ in rows})
        return {
            chunk.id: FoundText(
                id=chunk.id,
                document_id=document.id,
                document_version_id=version.id,
                title=document.title,
                doc_type=document.doc_type,
                number=version.number,
                revision=version.revision,
                section=chunk.section,
                page_start=chunk.page_start,
                page_end=chunk.page_end,
                text=chunk.text,
                equipment=equipment.get(document.id, ()),
                low_quality=bad,
            )
            for chunk, document, version, bad in rows
        }

    # --- Helpers --------------------------------------------------------------------------

    def _equipment_of(self, document_ids: Iterable[UUID]) -> dict[UUID, tuple[Equipment, ...]]:
        row, found = KnowledgeDocumentModel, dict[UUID, tuple[Equipment, ...]]()
        for one in self._session.scalars(
            select(row)
            .where(self._own(row), row.document_id.in_(list(document_ids)))
            .order_by(row.manufacturer, row.model)
        ):
            found[one.document_id] = (
                *found.get(one.document_id, ()),
                Equipment(one.manufacturer, one.model),
            )
        return found

    def _own(self, model: Any) -> Any:
        return model.organization_id == self._organization_id

    def _set(self, row: object, values: dict[str, object]) -> None:
        for field, value in values.items():
            setattr(row, field, value)
        self._session.flush()

    def _one[RowT: (KnowledgeDocument, KnowledgeDocVersion, IngestionJob)](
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

    def _is_in_the_list(self) -> Any:
        """The newest one, and the one that can be found now."""
        return or_(self._is_newest(), KnowledgeDocVersion.status == VersionStatus.PUBLISHED)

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
                version=document.version,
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
        kind=job.kind,
        document_id=version.document_id,
        version_id=version.id,
        version_status=version.status,
        refusal=version.refusal,
        storage_key=version.storage_key,
        status=job.status,
        stage=job.stage,
        problem=job.problem,
        done=job.done,
        total=job.total,
        attempts=job.attempts,
        claimed_by=job.claimed_by,
        claimed_until=job.claimed_until,
        created_at=job.created_at,
        ended_at=job.ended_at,
    )


def _quality(version: KnowledgeDocVersion) -> TextQuality | None:
    if (
        version.page_count is None
        or version.pages_not_read is None
        or version.pages_without_text is None
        or version.pages_unreadable is None
    ):
        return None
    return TextQuality(
        pages=version.page_count,
        not_read=version.pages_not_read,
        without_text=version.pages_without_text,
        unreadable=version.pages_unreadable,
    )


def findable(organization_id: UUID) -> tuple[Any, ...]:
    """Which chunks a search may see: conditions for a query of ``KnowledgeChunk`` joined with
    ``KnowledgeDocVersion`` on the job (ADR 0014, decision 43). Every search needs them."""
    return (
        KnowledgeChunk.organization_id == organization_id,
        KnowledgeDocVersion.organization_id == organization_id,
        KnowledgeDocVersion.id == KnowledgeChunk.document_version_id,
        KnowledgeDocVersion.index_job_id == KnowledgeChunk.ingestion_job_id,
        KnowledgeDocVersion.status == VersionStatus.PUBLISHED,
    )


def _for(audience: Audience) -> tuple[Any, ...]:
    """Needs a join with ``KnowledgeDocument``. It is looked up and not copied to the chunks, so a
    change of a document counts at once."""
    if audience is Audience.CUSTOMER:
        return (KnowledgeDocument.audience == Audience.CUSTOMER,)
    return ()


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
        index_job_id=version.index_job_id,
        chunk_count=version.chunk_count,
        quality=_quality(version),
        storage_key=version.storage_key,
        file_deleted_at=version.file_deleted_at,
        published_at=version.published_at,
        superseded_at=version.superseded_at,
        revoked_at=version.revoked_at,
        revoke_reason=version.revoke_reason,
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

    def of_other_models(self, model: str) -> Sequence[KnowledgeRef]:
        with self._read() as session:
            rows = session.execute(
                select(KnowledgeDocVersion.id, KnowledgeDocVersion.organization_id)
                .where(
                    KnowledgeDocVersion.status == VersionStatus.PUBLISHED,
                    exists().where(
                        KnowledgeChunk.organization_id == KnowledgeDocVersion.organization_id,
                        KnowledgeChunk.ingestion_job_id == KnowledgeDocVersion.index_job_id,
                        KnowledgeChunk.embedding_model != model,
                    ),
                )
                .order_by(KnowledgeDocVersion.published_at)
            )
            return [KnowledgeRef(id=row.id, organization_id=row.organization_id) for row in rows]

    def rejected_files(self, *, limit: int) -> Sequence[KnowledgeRef]:
        return self._find(
            KnowledgeDocVersion,
            KnowledgeDocVersion.status == VersionStatus.REJECTED,
            KnowledgeDocVersion.file_deleted_at.is_(None),
            limit=limit,
        )
