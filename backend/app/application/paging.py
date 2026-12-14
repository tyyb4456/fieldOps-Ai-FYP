"""One page of a list that can be searched."""

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True, slots=True, kw_only=True)
class Page:
    after_id: UUID | None = None
    limit: int
    # Finds a part of a name or of a reference.
    text: str | None = None
