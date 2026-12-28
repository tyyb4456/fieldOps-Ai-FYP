"""Organization-scoped data access.

The organization is fixed when the repository is built from the actor context.
No method accepts one, so a caller cannot pass it from a request or a model.
"""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import ColumnElement, Select, select
from sqlalchemy.orm import Session

from app.common.exceptions import NotFoundError, TenantScopeError
from app.infrastructure.database.base import TenantBase
from app.infrastructure.database.models import Organization, User

MAX_PAGE_SIZE = 100


def lock_organization(session: Session, organization_id: UUID) -> None:
    """Whoever counts something in the organization takes this lock first, so the number stays
    true. "NO KEY UPDATE" does not block inserts elsewhere that point to the organization."""
    session.execute(
        select(Organization.id)
        .where(Organization.id == organization_id)
        .with_for_update(key_share=True)
    )


def lock_person(session: Session, user_id: UUID) -> None:
    """The same for what one person does. Take it after the locks of records."""
    session.execute(select(User.id).where(User.id == user_id).with_for_update(key_share=True))


class TenantRepository[RowT: TenantBase]:
    """Base for repositories. Subclass it to add queries for one table."""

    def __init__(self, model: type[RowT], session: Session, organization_id: UUID) -> None:
        self._model = model
        self._session = session
        self._organization_id = organization_id

    def query(self) -> Select[RowT]:
        """Start every query here, so the organization filter is always present."""
        return select(self._model).where(self._model.organization_id == self._organization_id)

    def find(self, row_id: UUID, *, for_update: bool = False) -> RowT | None:
        statement = self.query().where(self._model.id == row_id)
        if for_update:
            # Read the current row, not a copy this session loaded earlier.
            statement = statement.with_for_update().execution_options(populate_existing=True)
        return self._session.scalars(statement).one_or_none()

    def get(self, row_id: UUID, *, for_update: bool = False) -> RowT:
        """Raises the same error for a missing row and for another organization's row."""
        row = self.find(row_id, for_update=for_update)
        if row is None:
            raise NotFoundError()
        return row

    def list(
        self, *filters: ColumnElement[bool], after_id: UUID | None = None, limit: int = 25
    ) -> Sequence[RowT]:
        """Rows in ID order. Screens need better orders; their queries arrive in Phase 3."""
        statement = self.query().where(*filters).order_by(self._model.id)
        if after_id is not None:
            statement = statement.where(self._model.id > after_id)
        return self._session.scalars(statement.limit(max(1, min(limit, MAX_PAGE_SIZE)))).all()

    def add(self, row: RowT) -> RowT:
        """Insert a row. The organization is filled in here, not by the caller."""
        current: UUID | None = row.organization_id  # None until it is set
        if current is not None and current != self._organization_id:
            raise TenantScopeError(f"{type(row).__name__} belongs to another organization")
        row.organization_id = self._organization_id
        self._session.add(row)
        self._session.flush()
        return row
