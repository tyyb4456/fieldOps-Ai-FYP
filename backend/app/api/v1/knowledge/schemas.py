"""Documents of the knowledge base over HTTP (Doc 09 §14.1, §14.2)."""

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.application.knowledge.manage import Uploaded
from app.application.knowledge.registry import DocumentRecord, JobRecord, NewDocument, VersionRecord
from app.domain.knowledge.documents import (
    MAX_EQUIPMENT,
    Audience,
    DocType,
    Equipment,
    JobProblem,
    JobStage,
    JobStatus,
    Refusal,
    VersionAction,
    VersionStatus,
    version_actions,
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


class DocumentUploaded(BaseModel):
    document_id: UUID
    version_id: UUID
    operation_id: UUID = Field(description="The check of the file: `GET /operations/{id}`.")

    @classmethod
    def of(cls, uploaded: Uploaded) -> Self:
        return cls(
            document_id=uploaded.document_id,
            version_id=uploaded.version_id,
            operation_id=uploaded.operation_id,
        )


class OperationOut(BaseModel):
    id: UUID
    type: Literal["document_check"] = "document_check"
    status: JobStatus = Field(
        description="`succeeded`: the check came to an end. `result` says how. `failed`: nobody"
        " knows whether the file is good, and it stays in quarantine."
    )
    stage: JobStage | None = Field(description="Where it is, or where it ended.")
    problem: JobProblem | None = Field(description="Why it failed.")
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
            status=job.status,
            stage=job.stage,
            problem=job.problem,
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
    operation: OperationOut = Field(description="The latest check.")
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
            allowed_actions=list(version_actions(version.status, version.job.status)),
        )


class DocumentOut(BaseModel):
    id: UUID
    title: str
    doc_type: DocType
    audience: Audience
    publisher: str | None
    language: str
    equipment: list[EquipmentModel]
    created_at: datetime
    versions: list[DocumentVersionOut] = Field(
        description="The newest first. A list of documents has only the newest one of each."
    )

    @classmethod
    def of(cls, document: DocumentRecord) -> Self:
        return cls(
            id=document.id,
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
