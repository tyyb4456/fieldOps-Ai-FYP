"""Whether what an old answer is based on still counts."""

from collections.abc import Iterable
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.orm import Session, aliased

from app.application.knowledge.sources import ShownSource, Source, SourceState
from app.domain.knowledge.documents import VersionStatus
from app.infrastructure.database.models import KnowledgeDocVersion


def shown_sources(
    session: Session, organization_id: UUID, sources: Iterable[Source]
) -> dict[Source, ShownSource]:
    wanted = set(sources)
    if not wanted:
        return {}
    used, current = KnowledgeDocVersion, aliased(KnowledgeDocVersion)
    rows = session.execute(
        select(used.id, used.status, current.id)
        .outerjoin(
            current,
            and_(
                current.organization_id == used.organization_id,
                current.document_id == used.document_id,
                current.status == VersionStatus.PUBLISHED,
            ),
        )
        .where(
            used.organization_id == organization_id,
            used.id.in_({one.version_id for one in wanted}),
        )
    )
    found = {version_id: (status, opens) for version_id, status, opens in rows}
    return {one: _shown(one, *found.get(one.version_id, (None, None))) for one in wanted}


def _shown(source: Source, status: VersionStatus | None, opens: UUID | None) -> ShownSource:
    match status:
        case VersionStatus.PUBLISHED:
            return ShownSource(source=source, state=SourceState.CURRENT, opens=opens)
        case VersionStatus.SUPERSEDED:
            # The newer one can be withdrawn itself. Then there is nothing to open.
            return ShownSource(source=source, state=SourceState.REPLACED, opens=opens)
        case _:
            return ShownSource(source=source, state=SourceState.WITHDRAWN)
