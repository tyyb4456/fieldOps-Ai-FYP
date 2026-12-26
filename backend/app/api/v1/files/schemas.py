from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from fastapi import UploadFile
from pydantic import BaseModel, ConfigDict, Field

from app.application.evidence.ports import EvidenceRecord
from app.domain.evidence.enums import EvidenceStatus, EvidenceType, FileRefusal, FileUse
from app.domain.evidence.rules import FILES_PER_COMPLAINT, MAX_DESCRIPTION
from app.domain.organizations.enums import Role

EvidenceIds = Annotated[
    list[UUID],
    Field(
        default_factory=list,
        max_length=FILES_PER_COMPLAINT,
        description=(
            "Drafts that the sender uploaded for this form (`draft=true`), from their own side and"
            " of the same complaint. Each can be used once."
        ),
    ),
]


class FileForm(BaseModel):
    """A form, because it carries a file. Unknown fields are refused."""

    model_config = ConfigDict(extra="forbid")

    file: UploadFile = Field(
        description="JPEG, PNG, WebP, or PDF, up to 10 MB. The content decides, not the name."
    )
    description: Annotated[str, Field(max_length=MAX_DESCRIPTION)] | None = None
    draft: bool = Field(
        default=False,
        description=(
            "For a form that is sent later, which names it in `evidence_ids`. Nobody else sees"
            " a draft, and it is deleted after a day if no form uses it."
        ),
    )


class FileOut(BaseModel):
    id: UUID
    type: Literal["photo", "document"]
    content_type: str = Field(description="Of the stored file, found from its content.")
    size_bytes: int
    file_name: str = Field(description="As the person named it. Text, never a path.")
    description: str | None
    by: Literal["customer", "technician"] = Field(description="Whose side it came from.")
    used_for: FileUse | None = Field(description="Empty for a draft.")
    used_by_id: UUID | None = Field(
        description=(
            "The complaint, job, note, answer, reopen review, or report version it belongs to."
        )
    )
    work_order_id: UUID | None
    state: Literal["checking", "available", "refused"] = Field(
        description=(
            "`checking`: a PDF that waits for its virus check. `refused`: it did not pass, and its"
            " content was deleted. Only an `available` file can be opened. A form may already use"
            " one that is being checked."
        )
    )
    refusal: FileRefusal | None = Field(description="With `refused`: why.")
    has_preview: bool = Field(description="Photos have a small preview for lists.")
    created_at: datetime

    @classmethod
    def of(cls, record: EvidenceRecord) -> Self:
        photo = record.evidence_type is EvidenceType.PHOTO
        state: Literal["checking", "available", "refused"] = "available"
        if record.status is EvidenceStatus.CHECKING:
            state = "checking"
        elif record.status is EvidenceStatus.REFUSED:
            state = "refused"
        return cls(
            id=record.id,
            type="photo" if photo else "document",
            content_type=record.content_type,
            size_bytes=record.size_bytes,
            file_name=record.original_file_name,
            description=record.description,
            by="technician" if record.submitted_role is Role.TECHNICIAN else "customer",
            used_for=record.used_for,
            used_by_id=record.used_by_id,
            work_order_id=record.work_order_id,
            state=state,
            refusal=record.refusal,
            has_preview=photo,
            created_at=record.created_at,
        )


class FileList(BaseModel):
    items: list[FileOut]
