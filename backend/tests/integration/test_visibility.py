"""Which complaints and work orders each person can see (Doc 04 §7, Doc 11 §4.4)."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.application.context import ActorContext
from app.application.permissions import permissions_for
from app.common.exceptions import NotFoundError
from app.common.types import ActionSource, ActorType
from app.domain.organizations.enums import Role
from app.domain.work_orders.enums import AssignmentStatus
from app.infrastructure.database.models import (
    Complaint,
    CustomerAccount,
    TechnicianAssignment,
    TechnicianProfile,
    User,
    WorkOrder,
)
from app.infrastructure.database.unit_of_work import SqlUnitOfWork
from tests.integration.world import World

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]


def _actor(
    world: World, role: Role, *, user_id: UUID | None = None, accounts: set[UUID] | None = None
) -> ActorContext:
    users = {
        Role.ADMIN: world.admin_id,
        Role.CUSTOMER: world.customer_id,
        Role.TECHNICIAN: world.technician_user_id,
    }
    own_accounts = {world.ids[CustomerAccount]} if role is Role.CUSTOMER else set[UUID]()
    return ActorContext(
        actor_type=ActorType.USER,
        user_id=user_id or users[role],
        organization_id=world.organization_id,
        source=ActionSource.API,
        roles=frozenset({role}),
        permissions=permissions_for([role]),
        account_ids=frozenset(own_accounts if accounts is None else accounts),
    )


def _sees(session_factory: Factory, actor: ActorContext, world: World) -> tuple[bool, bool]:
    """(the world's complaint, the world's work order). Lists and lookups must agree."""
    with SqlUnitOfWork(session_factory, actor) as uow:
        complaint, work_order = world.ids[Complaint], world.ids[WorkOrder]
        found = (
            uow.complaints.find(complaint) is not None,
            uow.work_orders.find(work_order) is not None,
        )
        listed = (
            complaint in {row.id for row in uow.complaints.list()},
            work_order in {row.id for row in uow.work_orders.list()},
        )
        assert found == listed
        if not found[0]:
            with pytest.raises(NotFoundError):
                uow.complaints.get(complaint)
        if not found[1]:
            with pytest.raises(NotFoundError):
                uow.work_orders.get(work_order)
        return found


def _assign(session_factory: Factory, world: World, status: AssignmentStatus) -> None:
    with session_factory.begin() as session:
        session.get_one(TechnicianAssignment, world.ids[TechnicianAssignment]).status = status


def test_an_admin_sees_the_organization(session_factory: Factory, org_a: World) -> None:
    assert _sees(session_factory, _actor(org_a, Role.ADMIN), org_a) == (True, True)


def test_a_customer_sees_only_their_accounts(session_factory: Factory, org_a: World) -> None:
    own = _actor(org_a, Role.CUSTOMER)
    other_account = _actor(org_a, Role.CUSTOMER, accounts={uuid4()})
    no_account = _actor(org_a, Role.CUSTOMER, accounts=set())

    assert _sees(session_factory, own, org_a) == (True, False)
    assert _sees(session_factory, other_account, org_a) == (False, False)
    assert _sees(session_factory, no_account, org_a) == (False, False)


@pytest.mark.parametrize(
    ("status", "visible"),
    [
        (AssignmentStatus.PROPOSED, False),
        (AssignmentStatus.PENDING_APPROVAL, False),
        (AssignmentStatus.APPROVED, True),
        (AssignmentStatus.ACTIVE, True),
        (AssignmentStatus.COMPLETED, True),
        (AssignmentStatus.REJECTED, False),
        (AssignmentStatus.CANCELLED, False),
    ],
)
def test_a_technician_sees_work_only_while_assigned(
    session_factory: Factory, org_a: World, status: AssignmentStatus, visible: bool
) -> None:
    _assign(session_factory, org_a, status)

    actor = _actor(org_a, Role.TECHNICIAN)

    assert _sees(session_factory, actor, org_a) == (visible, visible)


def test_a_technician_does_not_see_a_colleagues_work(
    session_factory: Factory, org_a: World
) -> None:
    _assign(session_factory, org_a, AssignmentStatus.ACTIVE)
    with session_factory.begin() as session:
        colleague = User(email=f"{uuid4().hex}@example.test", display_name="Colleague")
        session.add(colleague)
        session.flush()
        session.add(TechnicianProfile(organization_id=org_a.organization_id, user_id=colleague.id))

    actor = _actor(org_a, Role.TECHNICIAN, user_id=colleague.id)

    assert _sees(session_factory, actor, org_a) == (False, False)


@pytest.mark.parametrize("role", Role)
def test_nobody_sees_another_organization(
    session_factory: Factory, org_a: World, org_b: World, role: Role
) -> None:
    """Even with the other organization's account ID in the context."""
    _assign(session_factory, org_b, AssignmentStatus.ACTIVE)
    actor = _actor(org_a, role, accounts={org_b.ids[CustomerAccount]})

    assert _sees(session_factory, actor, org_b) == (False, False)


def test_without_permissions_nothing_is_visible(session_factory: Factory, org_a: World) -> None:
    assert _sees(session_factory, org_a.actor(), org_a) == (False, False)
