"""Documents of the knowledge base over HTTP (Doc 09 §14.1, §14.2)."""

from datetime import datetime
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.application.knowledge.manage import DocumentChange, Uploaded, VersionPage
from app.application.knowledge.registry import DocumentRecord, JobRecord, NewDocument, VersionRecord
from app.application.knowledge.retrieval import (
    MAX_RESULTS,
    QUERY_LENGTH,
    Applies,
    Evidence,
    SearchRequest,
    SearchResult,
)
from app.domain.knowledge.documents import (
    MAX_EQUIPMENT,
    Audience,
    DocType,
    Equipment,
    JobKind,
    JobProblem,
    JobStage,
    JobStatus,
    PageProblem,
    Refusal,
    TextWarning,
    VersionAction,
    VersionStatus,
)

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
LongText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Revision = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]


class EquipmentModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    manufacturer: ShortText
    model: ShortText


class VersionDetails(BaseModel):
    """What is said about the file."""

    model_config = ConfigDict(extra="forbid")

    revision: Revision | None = Field(
        default=None, description="As the manufacturer calls it, for example `Rev. C, 2024`."
    )


class DocumentDetails(VersionDetails):
    title: LongText
    doc_type: DocType
    audience: Audience = Field(
        default=Audience.TECHNICAL,
        description="`customer`: customers may get answers from it too.",
    )
    publisher: LongText | None = None
    language: Annotated[str, StringConstraints(pattern="^[a-z]{2}$")] = Field(
        default="en", description="Two letters."
    )
    equipment: list[EquipmentModel] = Field(
        default_factory=list,
        max_length=MAX_EQUIPMENT,
        description="Empty: it is not about certain models.",
    )

    def to_new(self) -> NewDocument:
        return NewDocument(
            title=self.title,
            doc_type=self.doc_type,
            audience=self.audience,
            publisher=self.publisher,
            language=self.language,
            equipment=tuple(Equipment(one.manufacturer, one.model) for one in self.equipment),
        )


class DocumentUpdate(BaseModel):
    """A field that is not sent stays as it is. Only the publisher can be cleared with null."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1, description="The `version` that the person saw.")
    title: LongText | None = None
    doc_type: DocType | None = None
    audience: Audience | None = None
    publisher: LongText | None = None
    language: Annotated[str, StringConstraints(pattern="^[a-z]{2}$")] | None = None
    equipment: list[EquipmentModel] | None = Field(
        default=None, max_length=MAX_EQUIPMENT, description="The whole list."
    )

    @field_validator("title", "doc_type", "audience", "language", "equipment", mode="before")
    @classmethod
    def _cannot_be_cleared(cls, value: Any) -> Any:
        if value is None:
            raise ValueError("leave it out to keep it, null is not possible")
        return value

    def to_change(self) -> DocumentChange:
        equipment = self.equipment
        return DocumentChange(
            expected_version=self.expected_version,
            title=self.title,
            doc_type=self.doc_type,
            audience=self.audience,
            publisher=self.publisher,
            language=self.language,
            equipment=None
            if equipment is None
            else tuple(Equipment(one.manufacturer, one.model) for one in equipment),
            fields=frozenset(self.model_fields_set - {"expected_version"}),
        )


class KnowledgeSearchRequest(BaseModel):
    """Whose documents, and which of them this person may find, is never said here."""

    model_config = ConfigDict(extra="forbid")

    query: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=QUERY_LENGTH)
    ] = Field(description="Best in English. Exact codes and models are found first.")
    doc_type: DocType | None = None
    work_order_id: UUID | None = Field(
        default=None, description="A job of this person: documents about its equipment are marked."
    )
    limit: int = Field(default=MAX_RESULTS, ge=1, le=MAX_RESULTS)

    def to_request(self) -> SearchRequest:
        return SearchRequest(query=self.query, doc_type=self.doc_type, limit=self.limit)


class KnowledgeResultOut(BaseModel):
    document_id: UUID
    version_id: UUID
    title: str
    version: str = Field(description="The revision of the manufacturer, or `Version 2`.")
    doc_type: DocType
    section: str | None
    page_start: int
    page_end: int
    excerpt: str = Field(description="Plain text of a document. Never show it as HTML.")
    is_cut: bool = Field(description="The end of the excerpt is missing.")
    equipment: list[EquipmentModel] = Field(description="Empty: it is not about certain models.")
    applies: Applies | None = Field(description="Only with a `work_order_id` that has a model.")
    low_quality: bool = Field(description="A page has signs that could not be read.")

    @classmethod
    def of(cls, found: Evidence) -> Self:
        return cls(
            document_id=found.document_id,
            version_id=found.document_version_id,
            title=found.document_title,
            version=found.document_version,
            doc_type=found.doc_type,
            section=found.section,
            page_start=found.page_start,
            page_end=found.page_end,
            excerpt=found.excerpt,
            is_cut=found.is_cut,
            equipment=[
                EquipmentModel(manufacturer=one.manufacturer, model=one.model)
                for one in found.equipment
            ],
            applies=found.applies,
            low_quality=found.low_quality,
        )


class KnowledgeSearchOut(BaseModel):
    items: list[KnowledgeResultOut] = Field(description="The best first.")
    identifiers_not_found: list[str] = Field(
        description="Codes and models of the query that are in no document."
    )
    complete: bool = Field(
        description="False: only exact codes were searched in some or all documents, so an empty"
        " list does not mean that there is no answer."
    )

    @classmethod
    def of(cls, found: SearchResult) -> Self:
        return cls(
            items=[KnowledgeResultOut.of(one) for one in found.results],
            identifiers_not_found=list(found.identifiers_not_found),
            complete=found.complete,
        )


class PublishRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    accept_warnings: bool = Field(
        default=False,
        description="The person has seen the `warnings` of the version. Without it, a version"
        " that has some is refused with `WARNINGS_NOT_ACCEPTED`.",
    )


class RevokeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
    ] = Field(description="Admins see it beside the version.")


class DocumentUploaded(BaseModel):
    document_id: UUID
    version_id: UUID
    operation_id: UUID = Field(description="The job that now follows: `GET /operations/{id}`.")

    @classmethod
    def of(cls, uploaded: Uploaded) -> Self:
        return cls(
            document_id=uploaded.document_id,
            version_id=uploaded.version_id,
            operation_id=uploaded.operation_id,
        )


class OperationOut(BaseModel):
    id: UUID
    type: Literal["document_check", "document_preparation"] = Field(
        description="A preparation reads the text, cuts it and makes it searchable. It starts by"
        " itself after a good check."
    )
    status: JobStatus = Field(
        description="`succeeded`: it came to an end. After a check, `result` says how. `failed`:"
        " it did not work. After a check nobody knows whether the file is good, and it stays in"
        " quarantine."
    )
    stage: JobStage | None = Field(description="Where it is, or where it ended.")
    problem: JobProblem | None = Field(description="Why it failed.")
    done: int | None = Field(description="Pages (`extracting`) or pieces (`embedding`) so far.")
    total: int | None
    result: VersionStatus = Field(description="The status of the version now.")
    refusal: Refusal | None = Field(description="With `rejected`: what is wrong with the file.")
    document_id: UUID
    version_id: UUID
    created_at: datetime
    ended_at: datetime | None

    @classmethod
    def of(cls, job: JobRecord) -> Self:
        return cls(
            id=job.id,
            type="document_check" if job.kind is JobKind.CHECK else "document_preparation",
            status=job.status,
            stage=job.stage,
            problem=job.problem,
            done=job.done,
            total=job.total,
            result=job.version_status,
            refusal=job.refusal,
            document_id=job.document_id,
            version_id=job.version_id,
            created_at=job.created_at,
            ended_at=job.ended_at,
        )


class DocumentVersionOut(BaseModel):
    id: UUID
    number: int = Field(description="1 for the first one.")
    revision: str | None
    status: VersionStatus
    refusal: Refusal | None = Field(description="Why it was rejected.")
    file_name: str
    size_bytes: int
    page_count: int | None = Field(description="Known after the check.")
    uploaded_by: str
    created_at: datetime
    is_ready: bool = Field(description="Its text is prepared. Now it can be published.")
    warnings: list[TextWarning] = Field(
        description="What was not read well. An admin has to confirm it before publishing."
    )
    published_at: datetime | None
    superseded_at: datetime | None
    revoked_at: datetime | None
    revoke_reason: str | None
    file_deleted: bool
    operation: OperationOut = Field(description="The latest one.")
    allowed_actions: list[VersionAction]

    @classmethod
    def of(cls, version: VersionRecord) -> Self:
        return cls(
            id=version.id,
            number=version.number,
            revision=version.revision,
            status=version.status,
            refusal=version.refusal,
            file_name=version.file_name,
            size_bytes=version.size_bytes,
            page_count=version.page_count,
            uploaded_by=version.uploaded_by,
            created_at=version.created_at,
            operation=OperationOut.of(version.job),
            is_ready=version.index_job_id is not None,
            warnings=list(version.quality.warnings) if version.quality else [],
            published_at=version.published_at,
            superseded_at=version.superseded_at,
            revoked_at=version.revoked_at,
            revoke_reason=version.revoke_reason,
            file_deleted=version.file_deleted_at is not None,
            allowed_actions=list(version.actions),
        )


class VersionTextOut(BaseModel):
    """One page as the assistants will read it. An admin looks at it before publishing."""

    page: int
    page_count: int
    text: str | None = Field(description="Markdown. Null: it was not read, or not yet.")
    problem: PageProblem | None
    pages_not_read: list[int]
    pages_without_text: list[int]
    pages_with_unreadable_signs: list[int]

    @classmethod
    def of(cls, number: int, found: VersionPage) -> Self:
        page = found.page
        is_read = page is not None and page.problem is not PageProblem.NOT_READ
        return cls(
            page=number,
            page_count=found.page_count,
            text=page.text if page is not None and is_read else None,
            problem=page.problem if page is not None else None,
            pages_not_read=list(found.problems.get(PageProblem.NOT_READ, ())),
            pages_without_text=list(found.problems.get(PageProblem.NO_TEXT, ())),
            pages_with_unreadable_signs=list(found.problems.get(PageProblem.UNREADABLE_SIGNS, ())),
        )


class DocumentOut(BaseModel):
    id: UUID
    version: int = Field(description="Of the details, for `expected_version`.")
    title: str
    doc_type: DocType
    audience: Audience
    publisher: str | None
    language: str
    equipment: list[EquipmentModel]
    created_at: datetime
    versions: list[DocumentVersionOut] = Field(
        description="The newest first. A list of documents has only the newest one of each, and the"
        " published one."
    )

    @classmethod
    def of(cls, document: DocumentRecord) -> Self:
        return cls(
            id=document.id,
            version=document.version,
            title=document.title,
            doc_type=document.doc_type,
            audience=document.audience,
            publisher=document.publisher,
            language=document.language,
            equipment=[
                EquipmentModel(manufacturer=one.manufacturer, model=one.model)
                for one in document.equipment
            ],
            created_at=document.created_at,
            versions=[DocumentVersionOut.of(version) for version in document.versions],
        )


class DocumentPage(BaseModel):
    items: list[DocumentOut]
    next_cursor: str | None
