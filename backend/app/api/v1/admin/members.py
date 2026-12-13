"""Staff of the organization and their roles (Doc 09 §26.10)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from app.api.dependencies.context import CurrentActor, UnitOfWorkFactoryDep
from app.api.pagination import decode_cursor, encode_cursor
from app.api.v1.admin.schemas import MemberDetails, MemberPage, MemberUpdate
from app.application.organizations.members import ChangeMember, ListMembers, MemberChange

router = APIRouter(prefix="/admin/members", tags=["admin"])


@router.get("")
def list_members(
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> MemberPage:
    # One more than asked for shows whether there is another page.
    members = ListMembers(uow).execute(actor, after_id=decode_cursor(cursor), limit=limit + 1)
    page = members[:limit]
    return MemberPage(
        items=[MemberDetails.model_validate(member) for member in page],
        next_cursor=encode_cursor(page[-1].id) if len(members) > limit else None,
    )


@router.patch("/{member_id}")
def change_member(
    member_id: UUID, body: MemberUpdate, actor: CurrentActor, uow: UnitOfWorkFactoryDep
) -> MemberDetails:
    change = MemberChange(
        expected_version=body.expected_version,
        reason=body.reason,
        role=body.role,
        status=body.status,
    )
    return MemberDetails.model_validate(ChangeMember(uow).execute(actor, member_id, change))
