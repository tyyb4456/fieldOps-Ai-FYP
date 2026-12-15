"""The trusted actor context every use case receives (Doc 04 §8, Doc 11 §4.5).

It is built by the server: from a verified session (Phase 2), or by a worker for
system and workflow actors. Request bodies, query strings, and model output
never contribute to it.
"""

from dataclasses import dataclass, field, replace
from typing import Self
from uuid import UUID

from app.application.permissions import Permission, permissions_for
from app.common.exceptions import PermissionDeniedError
from app.common.types import ActionSource, ActorType
from app.domain.organizations.enums import Role


@dataclass(frozen=True, slots=True, kw_only=True)
class ActorContext:
    actor_type: ActorType
    organization_id: UUID
    source: ActionSource
    user_id: UUID | None = None
    clerk_user_id: str | None = None
    roles: frozenset[Role] = field(default_factory=frozenset)
    permissions: frozenset[Permission] = field(default_factory=frozenset)
    # Customer accounts the actor may act for.
    account_ids: frozenset[UUID] = field(default_factory=frozenset)
    request_id: str | None = None

    def __post_init__(self) -> None:
        if (self.actor_type is ActorType.USER) != (self.user_id is not None):
            raise ValueError("a user actor needs a user_id, and only a user actor has one")

    def require(self, permission: Permission) -> None:
        """First step of every protected use case. It does not replace checks on the resource."""
        if permission not in self.permissions:
            raise PermissionDeniedError()

    def require_any(self, permissions: frozenset[Permission]) -> None:
        """For reads that several roles share. The query decides which records each one sees."""
        if self.permissions.isdisjoint(permissions):
            raise PermissionDeniedError()

    def in_role(self, role: Role) -> Self:
        """The same person, limited to one of their roles. It never adds anything."""
        if role not in self.roles:
            raise PermissionDeniedError()
        return replace(
            self,
            roles=frozenset({role}),
            permissions=self.permissions & permissions_for([role]),
            account_ids=self.account_ids if role is Role.CUSTOMER else frozenset(),
        )
