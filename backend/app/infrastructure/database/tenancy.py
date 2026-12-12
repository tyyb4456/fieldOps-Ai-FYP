"""Keeps a session inside one organization (Doc 11 §5.1).

Repositories filter by organization themselves. This is the second layer, for
the query someone forgets to filter:

- Every ORM SELECT, UPDATE, and DELETE on a tenant table gets the organization filter.
- Flushing a row that belongs to another organization raises ``TenantScopeError``.

Raw SQL, Core statements on tables, and ``insert()`` statements are not covered. Only
infrastructure code may use them on tenant tables, and it must set the organization itself.
"""

from uuid import UUID

from sqlalchemy import event, inspect
from sqlalchemy.orm import ORMExecuteState, Session, UOWTransaction, with_loader_criteria

from app.common.exceptions import TenantScopeError
from app.infrastructure.database.base import TenantMixin


def scope_session(session: Session, organization_id: UUID) -> None:
    """Bind a new session to an organization for its whole life."""

    def add_filter(state: ORMExecuteState) -> None:
        if state.is_select or state.is_update or state.is_delete:
            state.statement = state.statement.options(
                with_loader_criteria(
                    TenantMixin,
                    lambda cls: cls.organization_id == organization_id,
                    include_aliases=True,
                )
            )

    def check_rows(session: Session, _context: UOWTransaction, _instances: object) -> None:
        for row in [*session.new, *session.dirty, *session.deleted]:
            if not isinstance(row, TenantMixin):
                continue
            moved = inspect(row).attrs.organization_id.history.deleted
            if row.organization_id != organization_id or any(
                old != organization_id for old in moved or ()
            ):
                raise TenantScopeError(f"{type(row).__name__} is outside the session's scope")

    event.listen(session, "do_orm_execute", add_filter)
    event.listen(session, "before_flush", check_rows)
