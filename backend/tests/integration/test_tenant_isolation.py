"""One organization cannot read, change, link to, or write into another (Doc 11 §5.3)."""

from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session, sessionmaker

from app.common.exceptions import InvalidReferenceError, NotFoundError, TenantScopeError
from app.infrastructure.database.base import Base, TenantMixin
from app.infrastructure.database.models import (
    Asset,
    AssetType,
    Complaint,
    CustomerAccount,
    EvidenceItem,
    WorkOrder,
)
from app.infrastructure.database.unit_of_work import SqlUnitOfWork
from tests.integration.world import World

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]

TENANT_MODELS: list[Any] = sorted(
    (m.class_ for m in Base.registry.mappers if issubclass(m.class_, TenantMixin)),
    key=lambda model: model.__name__,
)
each_model = pytest.mark.parametrize("model", TENANT_MODELS, ids=lambda m: m.__name__)


def test_the_world_covers_every_tenant_table(org_a: World) -> None:
    assert set(org_a.ids) == set(TENANT_MODELS)


@each_model
def test_own_row_is_found_and_the_other_organizations_is_not(
    session_factory: Factory, org_a: World, org_b: World, model: Any
) -> None:
    with SqlUnitOfWork(session_factory, org_a.actor()) as uow:
        repository = uow.repository(model)
        own, foreign = org_a.ids[model], org_b.ids[model]

        assert repository.get(own).id == own
        assert repository.find(foreign) is None
        assert repository.find(foreign, for_update=True) is None
        with pytest.raises(NotFoundError):
            repository.get(foreign)
        listed = repository.list(limit=100)
        assert own in {row.id for row in listed}
        assert {row.organization_id for row in listed} == {org_a.organization_id}


@each_model
def test_queries_without_a_filter_are_still_scoped(
    session_factory: Factory, org_a: World, org_b: World, model: Any
) -> None:
    """The second layer: ORM statements that forgot the organization filter."""
    foreign = org_b.ids[model]
    with SqlUnitOfWork(session_factory, org_a.actor()) as uow:
        found = set(uow.session.scalars(select(model.organization_id)))
        assert found == {org_a.organization_id}
        assert uow.session.get(model, foreign) is None
        assert uow.session.scalar(select(func.count()).where(model.id == foreign)) == 0

        changed = uow.session.execute(
            update(model)
            .where(model.id == foreign)
            .values(created_at=text("now()"))
            .returning(model.id)
        ).all()
        removed = uow.session.execute(
            delete(model).where(model.id == foreign).returning(model.id)
        ).all()
        assert (changed, removed) == ([], [])
        uow.commit()

    with SqlUnitOfWork(session_factory, org_b.actor()) as uow:
        assert uow.repository(model).get(foreign).id == foreign


def test_scope_does_not_leak_between_sessions(
    session_factory: Factory, org_a: World, org_b: World
) -> None:
    """Statements are cached; the organization in them must not be."""

    def visible(world: World) -> set[UUID]:
        with SqlUnitOfWork(session_factory, world.actor()) as uow:
            return set(uow.session.scalars(select(Complaint.id)))

    for _ in range(3):
        assert visible(org_a) == {org_a.ids[Complaint]}
        assert visible(org_b) == {org_b.ids[Complaint]}


def test_a_row_cannot_be_added_to_another_organization(
    session_factory: Factory, org_a: World, org_b: World
) -> None:
    def account() -> CustomerAccount:
        return CustomerAccount(
            organization_id=org_b.organization_id, account_ref="EVIL", name="Evil"
        )

    with SqlUnitOfWork(session_factory, org_a.actor()) as uow:
        with pytest.raises(TenantScopeError):
            uow.repository(CustomerAccount).add(account())
        uow.session.add(account())  # around the repository
        with pytest.raises(TenantScopeError):
            uow.commit()


def test_a_row_cannot_be_moved_to_another_organization(
    session_factory: Factory, org_a: World, org_b: World
) -> None:
    with SqlUnitOfWork(session_factory, org_a.actor()) as uow:
        uow.repository(Asset).get(org_a.ids[Asset]).organization_id = org_b.organization_id
        with pytest.raises(TenantScopeError):
            uow.commit()


def test_the_database_refuses_links_between_organizations(
    session_factory: Factory, org_a: World, org_b: World
) -> None:
    with (
        pytest.raises(InvalidReferenceError),
        SqlUnitOfWork(session_factory, org_a.actor()) as uow,
    ):
        uow.repository(Asset).add(
            Asset(
                customer_account_id=org_b.ids[CustomerAccount], asset_type_id=org_a.ids[AssetType]
            )
        )

    with (
        pytest.raises(InvalidReferenceError),
        SqlUnitOfWork(session_factory, org_a.actor()) as uow,
    ):
        uow.repository(Complaint).get(org_a.ids[Complaint]).asset_id = org_b.ids[Asset]
        uow.commit()

    with (
        pytest.raises(InvalidReferenceError),
        SqlUnitOfWork(session_factory, org_a.actor()) as uow,
    ):
        evidence = uow.repository(EvidenceItem).get(org_a.ids[EvidenceItem])
        evidence.work_order_id = org_b.ids[WorkOrder]
        uow.commit()


def test_references_are_unique_per_organization_only(org_a: World, org_b: World) -> None:
    """Both worlds use FO-1, WO-1, and ACC-1, and both were created."""
    assert org_a.ids[Complaint] != org_b.ids[Complaint]
