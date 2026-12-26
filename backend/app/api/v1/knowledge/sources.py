"""How a source is shown below an answer and a finding."""

from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.application.knowledge.sources import ShownSource, SourceState


class NamedSource(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    version: str = Field(description="The revision of the manufacturer, or `Version 2`.")
    page_start: int
    page_end: int


class SourceOut(NamedSource):
    state: SourceState = Field(
        description="`replaced`: a newer version counts now. `withdrawn`: nobody should use it."
    )
    document_id: UUID | None = Field(description="Only together with `version_id`.")
    version_id: UUID | None = Field(
        description="What this person can open: of a replaced version, the newer one."
    )

    @classmethod
    def of(cls, shown: ShownSource) -> Self:
        source = shown.source
        return cls(
            title=source.title,
            version=source.version,
            page_start=source.page_start,
            page_end=source.page_end,
            state=shown.state,
            document_id=None if shown.opens is None else source.document_id,
            version_id=shown.opens,
        )
