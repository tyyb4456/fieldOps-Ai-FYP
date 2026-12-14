"""Customers, their contacts, and their equipment (Doc 09 §26.4)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, status

from app.api.dependencies.context import CurrentActor, IdempotencyKey, UnitOfWorkFactoryDep
from app.api.pagination import decode_cursor, next_cursor
from app.api.v1.complaints.routes import Limit, SearchText
from app.api.v1.setup.schemas import (
    AssetCreate,
    AssetOut,
    AssetPage,
    AssetUpdate,
    ContactCreate,
    ContactOut,
    ContactPage,
    ContactUpdate,
    CustomerCreate,
    CustomerOut,
    CustomerPage,
    CustomerUpdate,
    SetupSaved,
)
from app.application.setup.common import Edit
from app.application.setup.customers import (
    AssetInput,
    ChangeContactStatus,
    ContactInput,
    CustomerAccountInput,
    UpsertAsset,
    UpsertContact,
    UpsertCustomerAccount,
)
from app.application.setup.read import (
    GetAsset,
    GetCustomer,
    ListAssets,
    ListContacts,
    ListCustomers,
)
from app.application.setup.views import AssetFilter, CustomerFilter, Page
from app.domain.assets.enums import AssetStatus
from app.domain.organizations.enums import CustomerAccountStatus
from app.domain.setup.enums import CustomerGap

router = APIRouter(prefix="/admin", tags=["setup"])


@router.get("/customers")
def list_customers(
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    q: SearchText = None,
    customer_status: Annotated[CustomerAccountStatus | None, Query(alias="status")] = None,
    missing: CustomerGap | None = None,
    cursor: str | None = None,
    limit: Limit = 25,
) -> CustomerPage:
    """Ordered by name."""
    page = Page(after_id=decode_cursor(cursor), limit=limit + 1, text=q)
    wanted = CustomerFilter(status=customer_status, missing=missing)
    rows = ListCustomers(uow).execute(actor, page, wanted)
    return CustomerPage(
        items=[CustomerOut.model_validate(row) for row in rows[:limit]],
        next_cursor=next_cursor(rows, limit),
    )


@router.post("/customers", status_code=status.HTTP_201_CREATED)
def create_customer(
    body: CustomerCreate,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> SetupSaved:
    customer, edit = CustomerAccountInput(**body.given()), Edit(create_only=True)
    return SetupSaved.of(
        UpsertCustomerAccount(uow).execute(actor, customer, edit, idempotency_key=idempotency_key)
    )


@router.get("/customers/{customer_id}")
def get_customer(customer_id: UUID, actor: CurrentActor, uow: UnitOfWorkFactoryDep) -> CustomerOut:
    return CustomerOut.model_validate(GetCustomer(uow).execute(actor, customer_id))


@router.patch("/customers/{customer_id}")
def update_customer(
    customer_id: UUID, body: CustomerUpdate, actor: CurrentActor, uow: UnitOfWorkFactoryDep
) -> SetupSaved:
    edit = Edit(record_id=customer_id, expected_version=body.expected_version, reason=body.reason)
    return SetupSaved.of(
        UpsertCustomerAccount(uow).execute(actor, CustomerAccountInput(**body.given()), edit)
    )


@router.get("/customers/{customer_id}/contacts")
def list_customer_contacts(
    customer_id: UUID,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    cursor: str | None = None,
    limit: Limit = 25,
) -> ContactPage:
    """Ordered by name."""
    page = Page(after_id=decode_cursor(cursor), limit=limit + 1)
    rows = ListContacts(uow).execute(actor, customer_id, page)
    return ContactPage(
        items=[ContactOut.model_validate(row) for row in rows[:limit]],
        next_cursor=next_cursor(rows, limit),
    )


@router.post("/customers/{customer_id}/contacts", status_code=status.HTTP_201_CREATED)
def create_customer_contact(
    customer_id: UUID,
    body: ContactCreate,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> SetupSaved:
    """Also adds the person. No email is sent: inviting them is a separate step."""
    return SetupSaved.of(
        UpsertContact(uow).execute(
            actor,
            customer_id,
            ContactInput(**body.given()),
            Edit(create_only=True),
            idempotency_key=idempotency_key,
        )
    )


@router.patch("/customers/{customer_id}/contacts/{user_id}")
def change_customer_contact(
    customer_id: UUID,
    user_id: UUID,
    body: ContactUpdate,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
) -> SetupSaved:
    """Switches the access of this person to this customer off and on."""
    return SetupSaved.of(
        ChangeContactStatus(uow).execute(
            actor,
            customer_id,
            user_id,
            body.status,
            expected_version=body.expected_version,
            reason=body.reason,
        )
    )


@router.get("/assets")
def list_assets(
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    q: SearchText = None,
    customer_id: UUID | None = None,
    asset_type_id: UUID | None = None,
    region_id: UUID | None = None,
    asset_status: Annotated[AssetStatus | None, Query(alias="status")] = None,
    cursor: str | None = None,
    limit: Limit = 25,
) -> AssetPage:
    """Ordered by customer, then by reference."""
    wanted = AssetFilter(
        customer_id=customer_id,
        asset_type_id=asset_type_id,
        region_id=region_id,
        status=asset_status,
    )
    page = Page(after_id=decode_cursor(cursor), limit=limit + 1, text=q)
    rows = ListAssets(uow).execute(actor, page, wanted)
    return AssetPage(
        items=[AssetOut.model_validate(row) for row in rows[:limit]],
        next_cursor=next_cursor(rows, limit),
    )


@router.post("/assets", status_code=status.HTTP_201_CREATED)
def create_asset(
    body: AssetCreate,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> SetupSaved:
    asset, edit = AssetInput(**body.given()), Edit(create_only=True)
    return SetupSaved.of(
        UpsertAsset(uow).execute(actor, asset, edit, idempotency_key=idempotency_key)
    )


@router.get("/assets/{asset_id}")
def get_asset(asset_id: UUID, actor: CurrentActor, uow: UnitOfWorkFactoryDep) -> AssetOut:
    return AssetOut.model_validate(GetAsset(uow).execute(actor, asset_id))


@router.patch("/assets/{asset_id}")
def update_asset(
    asset_id: UUID, body: AssetUpdate, actor: CurrentActor, uow: UnitOfWorkFactoryDep
) -> SetupSaved:
    edit = Edit(record_id=asset_id, expected_version=body.expected_version, reason=body.reason)
    return SetupSaved.of(UpsertAsset(uow).execute(actor, AssetInput(**body.given()), edit))
