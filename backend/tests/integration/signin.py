"""Signing in to a test application, with local tokens and a fake Clerk."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response  # What the test client returns.
from sqlalchemy.orm import Session, sessionmaker

from app.application.identity.ports import OpenInvitation
from app.common.exceptions import PostponedError, ServiceUnavailableError
from app.domain.organizations.enums import (
    InvitationStatus,
    MembershipStatus,
    Role,
    StaffRole,
    UserStatus,
)
from app.infrastructure.database.models import (
    CustomerAccount,
    CustomerAccountMember,
    OrganizationMember,
    TechnicianProfile,
    User,
    UserInvitation,
)
from app.infrastructure.database.unit_of_work import SqlUnitOfWork
from tests.clerk import SigningKey, claims, sign
from tests.integration.world import World

KEY = SigningKey.new()


@dataclass
class FakeClerk:
    """Implements ``IdentityProvider``. Holds the verified primary email of each Clerk user."""

    emails: dict[str, str] = field(default_factory=dict)
    # The open ones, for each of our invitations.
    invitations: dict[UUID, list[OpenInvitation]] = field(default_factory=dict)
    revoked: list[str] = field(default_factory=list)
    # Accounts and invitations.
    deleted: list[str] = field(default_factory=list)
    sent: list[dict[str, object]] = field(default_factory=list)
    lookups: int = 0
    available: bool = True
    # Clerk asks us to wait, after this many more invitations.
    allowed: int | None = None
    on_call: Callable[[], object] = lambda: None
    create_error: Exception | None = None
    # Happens once, before the answer is sent back.
    after_create: Callable[[], object] | None = None
    # The invitation is created, but the answer is lost on the way back.
    lose_next_answer: bool = False

    def _called(self) -> None:
        self.on_call()
        if not self.available:
            raise ServiceUnavailableError()

    def verified_primary_email(self, clerk_user_id: str) -> str | None:
        self.lookups += 1
        self._called()
        return self.emails.get(clerk_user_id)

    def open_invitations(self, *, email: str, reference: UUID) -> Sequence[OpenInvitation]:
        self._called()
        return list(self.invitations.get(reference, ()))

    def revoke_invitation(self, provider_id: str) -> None:
        self._called()
        self.revoked.append(provider_id)
        for reference, found in self.invitations.items():
            self.invitations[reference] = [one for one in found if one.id != provider_id]

    def delete_invitation(self, provider_id: str) -> None:
        self._called()
        self.deleted.append(provider_id)

    def delete_person(self, clerk_user_id: str) -> None:
        self._called()
        self.deleted.append(clerk_user_id)
        self.emails.pop(clerk_user_id, None)

    def create_invitation(
        self,
        *,
        email: str,
        reference: UUID,
        send_number: int,
        redirect_url: str,
        expires_in_days: int,
    ) -> str:
        self._called()
        if self.create_error is not None:
            raise self.create_error
        if self.allowed is not None:
            if self.allowed == 0:
                raise PostponedError(timedelta(minutes=30))
            self.allowed -= 1
        created = f"inv_{len(self.sent)}"
        self.invitations.setdefault(reference, []).append(
            OpenInvitation(id=created, send_number=send_number)
        )
        self.sent.append(
            {"email": email, "redirect_url": redirect_url, "expires_in_days": expires_in_days}
        )
        if (action := self.after_create) is not None:
            self.after_create = None
            action()
        if self.lose_next_answer:
            self.lose_next_answer = False
            raise ServiceUnavailableError()
        return created


def call(
    app: FastAPI,
    clerk_user_id: str,
    path: str = "/api/v1/me",
    *,
    method: str = "GET",
    organization_id: UUID | str | None = None,
    json: dict[str, Any] | None = None,
    data: dict[str, str] | None = None,
    files: dict[str, tuple[str, bytes, str]] | None = None,
    headers: dict[str, str] | None = None,
) -> Response:
    sent = {"Authorization": f"Bearer {sign(KEY, claims(clerk_user_id))}", **(headers or {})}
    if organization_id is not None:
        sent["X-Organization-Id"] = str(organization_id)
    with TestClient(app) as client:
        response: Response = client.request(
            method, path, json=json, data=data, files=files, headers=sent
        )
    return response


def error_code(response: Response) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


@dataclass
class Invited:
    invitation_id: UUID
    user_id: UUID
    email: str
    # What Clerk will call this person when they sign up.
    clerk_user_id: str = field(default_factory=lambda: f"user_{uuid4().hex}")


def invite(
    session_factory: sessionmaker[Session],
    world: World,
    role: Role = Role.ADMIN,
    *,
    existing_user_id: UUID | None = None,
    status: InvitationStatus = InvitationStatus.SENT,
    expires_in: timedelta = timedelta(days=14),
    membership: MembershipStatus = MembershipStatus.INVITED,
) -> Invited:
    """A person an admin added, with an invitation in the given state."""
    with session_factory.begin() as session:
        if existing_user_id is None:
            user = User(
                email=f"new-{uuid4().hex}@example.test",
                display_name="New Person",
                status=UserStatus.INVITED,
            )
            session.add(user)
            session.flush()
        else:
            user = session.get_one(User, existing_user_id)
    with SqlUnitOfWork(session_factory, world.actor()) as uow:
        profile_id = account_id = None
        if role is Role.CUSTOMER:
            account_id = world.ids[CustomerAccount]
            uow.repository(CustomerAccountMember).add(
                CustomerAccountMember(
                    customer_account_id=account_id, user_id=user.id, status=membership
                )
            )
        else:
            uow.repository(OrganizationMember).add(
                OrganizationMember(user_id=user.id, role=StaffRole(role), status=membership)
            )
        if role is Role.TECHNICIAN:
            profile = uow.repository(TechnicianProfile).add(TechnicianProfile(user_id=user.id))
            profile_id = profile.id
        now = datetime.now(UTC)
        invitation = uow.repository(UserInvitation).add(
            UserInvitation(
                email=user.email,
                role=role,
                technician_profile_id=profile_id,
                customer_account_id=account_id,
                user_id=user.id,
                status=status,
                sent_at=now,
                expires_at=now + expires_in,
                accepted_at=now if status is InvitationStatus.ACCEPTED else None,
            )
        )
        uow.commit()
        return Invited(invitation.id, user.id, user.email)
