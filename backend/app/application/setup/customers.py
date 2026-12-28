"""Customer accounts, the people who may act for them, and their assets (Doc 02 §2.29)."""

from dataclasses import asdict, dataclass, replace
from datetime import date
from uuid import UUID

from app.application.context import ActorContext
from app.application.ports import UnitOfWork
from app.application.setup.common import (
    ANY_CHANGE,
    KEEP,
    Change,
    Edit,
    Given,
    SetupResult,
    SetupUseCase,
    check_links,
    combined,
    find_existing,
    once,
    required_text,
    save,
    set_status,
    text,
    unless_kept,
)
from app.application.setup.people import clean_email, find_or_add_person, update_person
from app.common.exceptions import (
    DuplicateResourceError,
    InvalidInputError,
    InvalidTransitionError,
    NotFoundError,
    StaleVersionError,
)
from app.domain.assets.enums import AssetStatus
from app.domain.organizations.enums import CustomerAccountStatus, MembershipStatus
from app.domain.setup.rules import (
    MAX_ADDRESS,
    MAX_NAME,
    MAX_NOTE,
    MAX_PHONE,
    MAX_REASON,
    MAX_REFERENCE,
)

DUPLICATE_SERIAL_NUMBER = "duplicate_serial_number"


@dataclass(frozen=True, slots=True, kw_only=True)
class CustomerAccountInput:
    account_ref: Given[str | None] = KEEP
    name: Given[str | None] = KEEP
    contact_email: Given[str | None] = KEEP
    contact_phone: Given[str | None] = KEEP
    address: Given[str | None] = KEEP
    # Inactive: nobody can report a new complaint for it. Open ones continue.
    status: Given[CustomerAccountStatus] = KEEP


def save_customer_account(
    uow: UnitOfWork, account: CustomerAccountInput, edit: Edit = ANY_CHANGE
) -> SetupResult:
    reference = unless_kept(
        account.account_ref,
        lambda value: required_text(value, "An account reference", "account_ref", MAX_REFERENCE),
    )
    values: dict[str, object] = {
        "account_ref": reference,
        "name": unless_kept(
            account.name, lambda value: required_text(value, "A name", "name", MAX_NAME)
        ),
        "contact_email": unless_kept(
            account.contact_email,
            lambda value: clean_email(value, "contact_email") if (value or "").strip() else None,
        ),
        "contact_phone": unless_kept(
            account.contact_phone, lambda value: text(value, "contact_phone", MAX_PHONE)
        ),
        "address": unless_kept(account.address, lambda value: text(value, "address", MAX_ADDRESS)),
    }
    table = uow.setup.customer_accounts
    existing = find_existing(table, None if reference is KEEP else reference, edit)
    if existing is None:
        values["status"] = account.status
    result = save(
        uow,
        table,
        "customer_account",
        existing,
        values,
        required={"account_ref": "An account reference", "name": "A name"},
        # The customer can be one person, and then the name and the reference say who.
        private=("account_ref", "name", "contact_email", "contact_phone", "address"),
    )
    if existing is None:
        return result
    is_off = account.status is CustomerAccountStatus.INACTIVE
    return combined(
        result,
        set_status(
            uow,
            table,
            "customer_account",
            existing,
            account.status,
            action="deactivated" if is_off else "reactivated",
            reason=edit.reason,
        ),
    )


class UpsertCustomerAccount(SetupUseCase):
    def execute(
        self,
        actor: ActorContext,
        account: CustomerAccountInput,
        edit: Edit = ANY_CHANGE,
        *,
        idempotency_key: str | None = None,
    ) -> SetupResult:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            result = once(
                uow,
                "customer_account.save",
                idempotency_key,
                asdict(account),
                lambda: save_customer_account(uow, account, edit),
            )
            uow.commit()
            return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ContactInput:
    name: Given[str | None] = KEEP
    email: str
    phone: Given[str | None] = KEEP


def save_contact(
    uow: UnitOfWork, account_id: UUID, contact: ContactInput, edit: Edit = ANY_CHANGE
) -> SetupResult:
    """The result's ID is the person's user ID."""
    email = clean_email(contact.email)
    # Also makes two requests for the same contact wait for each other.
    uow.setup.customer_accounts.lock(account_id)
    known = uow.people.find_by_email(email)
    access = None if known is None else uow.people.lock_contact(account_id, known.user_id)
    if known is None or access is None:
        person = find_or_add_person(uow, email=email, name=contact.name, phone=contact.phone)
        access = uow.people.add_contact(account_id, person.user_id)
        uow.audit.record(
            action="customer_account.contact_added",
            resource_type="customer_account",
            resource_id=account_id,
            changes={"user_id": person.user_id},
        )
        return SetupResult(id=person.user_id, version=access.version, change=Change.CREATED)
    if edit.create_only:
        raise DuplicateResourceError(
            "This person is already a contact of this customer.", details={"field": "email"}
        )
    changed, warnings = update_person(
        uow, known, email=email, name=contact.name, phone=contact.phone
    )
    return SetupResult(
        id=known.user_id,
        version=access.version,
        change=Change.UPDATED if changed else Change.UNCHANGED,
        warnings=warnings,
    )


class UpsertContact(SetupUseCase):
    """Adds a person to a customer account as ``invited``. The result's ID is their user ID."""

    def execute(
        self,
        actor: ActorContext,
        account_id: UUID,
        contact: ContactInput,
        edit: Edit = ANY_CHANGE,
        *,
        idempotency_key: str | None = None,
    ) -> SetupResult:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            result = once(
                uow,
                "contact.save",
                idempotency_key,
                {"account_id": account_id, **asdict(contact)},
                lambda: save_contact(uow, account_id, contact, edit),
            )
            uow.commit()
            return result


class ChangeContactStatus(SetupUseCase):
    """Switch a person's access to one customer account off and on."""

    def execute(
        self,
        actor: ActorContext,
        account_id: UUID,
        user_id: UUID,
        status: MembershipStatus,
        *,
        expected_version: int,
        reason: str,
    ) -> SetupResult:
        actor.require(self.required_permission)
        reason = required_text(reason, "A reason", "reason", MAX_REASON)
        with self._open_unit_of_work(actor) as uow:
            uow.setup.customer_accounts.lock(account_id)
            access = uow.people.lock_contact(account_id, user_id)
            if access is None:
                raise NotFoundError()
            if access.version != expected_version:
                raise StaleVersionError(details={"current_version": access.version})
            if access.status is status:
                return SetupResult(id=user_id, version=access.version, change=Change.UNCHANGED)
            if MembershipStatus.INVITED in (access.status, status):
                # Only the invited person can end this state, by signing in.
                raise InvalidTransitionError(details={"current_status": access.status})
            updated = uow.people.set_contact_status(account_id, user_id, status)
            uow.audit.record(
                action="customer_account.contact_status_changed",
                resource_type="customer_account",
                resource_id=account_id,
                reason=reason,
                changes={"user_id": user_id, "status": {"old": access.status, "new": status}},
            )
            uow.commit()
            return SetupResult(id=user_id, version=updated.version, change=Change.UPDATED)


@dataclass(frozen=True, slots=True, kw_only=True)
class AssetInput:
    customer_account_id: Given[UUID] = KEEP
    asset_type_id: Given[UUID] = KEEP
    service_region_id: Given[UUID | None] = KEEP
    external_ref: Given[str | None] = KEEP
    manufacturer: Given[str | None] = KEEP
    model: Given[str | None] = KEEP
    serial_number: Given[str | None] = KEEP
    site_address: Given[str | None] = KEEP
    location: Given[str | None] = KEEP
    install_date: Given[date | None] = KEEP
    notes: Given[str | None] = KEEP
    # Retired: it cannot be chosen for a new complaint. Its history stays.
    status: Given[AssetStatus] = KEEP


_ASSET_TEXTS = {
    "external_ref": MAX_REFERENCE,
    "manufacturer": MAX_NAME,
    "model": MAX_NAME,
    "serial_number": MAX_REFERENCE,
    "site_address": MAX_ADDRESS,
    "location": MAX_ADDRESS,
    "notes": MAX_NOTE,
}


def save_asset(uow: UnitOfWork, asset: AssetInput, edit: Edit = ANY_CHANGE) -> SetupResult:
    texts = {
        field: value if (value := getattr(asset, field)) is KEEP else text(value, field, limit)
        for field, limit in _ASSET_TEXTS.items()
    }
    values: dict[str, object] = {
        **texts,
        "customer_account_id": asset.customer_account_id,
        "asset_type_id": asset.asset_type_id,
        "service_region_id": asset.service_region_id,
        "install_date": asset.install_date,
    }
    if asset.customer_account_id is not KEEP:
        uow.setup.customer_accounts.lock(asset.customer_account_id)
    table = uow.setup.assets
    reference = texts["external_ref"]
    existing = find_existing(table, None if reference is KEEP else reference, edit)
    in_use = existing.values if existing else {}
    for catalog, field, link, what in (
        (uow.setup.asset_types, "asset_type_id", asset.asset_type_id, "asset type"),
        (uow.setup.regions, "service_region_id", asset.service_region_id, "region"),
    ):
        if link is not None and link is not KEEP:
            linked = {link} if in_use.get(field) == link else set[UUID]()
            check_links(catalog, [link], already_linked=linked, what=what, field=field)
    if existing is None:
        values["status"] = asset.status
    result = save(
        uow,
        table,
        "asset",
        existing,
        values,
        required={"customer_account_id": "A customer", "asset_type_id": "An asset type"},
        # Moving it would show its complaints to another customer.
        fixed=("customer_account_id",),
        private=("external_ref", "serial_number", "site_address", "location", "notes"),
    )
    if existing is not None:
        is_off = asset.status is AssetStatus.RETIRED
        result = combined(
            result,
            set_status(
                uow,
                table,
                "asset",
                existing,
                asset.status,
                action="retired" if is_off else "reactivated",
                reason=edit.reason,
            ),
        )
    manufacturer, serial_number = (
        in_use.get(field) if texts[field] is KEEP else texts[field]
        for field in ("manufacturer", "serial_number")
    )
    if (
        manufacturer is not None
        and serial_number is not None
        and uow.setup.has_asset_with_serial(
            manufacturer=str(manufacturer), serial_number=str(serial_number), except_id=result.id
        )
    ):
        result = replace(result, warnings=(DUPLICATE_SERIAL_NUMBER,))
    return result


class UpsertAsset(SetupUseCase):
    """An asset without its own reference needs an idempotency key, because nothing else tells
    a repeated request from a second, similar machine."""

    def execute(
        self,
        actor: ActorContext,
        asset: AssetInput,
        edit: Edit = ANY_CHANGE,
        *,
        idempotency_key: str | None = None,
    ) -> SetupResult:
        actor.require(self.required_permission)
        if (
            asset.external_ref in (None, KEEP)
            and edit.record_id is None
            and idempotency_key is None
        ):
            raise InvalidInputError("An asset needs a reference or an idempotency key.")
        with self._open_unit_of_work(actor) as uow:
            result = once(
                uow,
                "asset.save",
                idempotency_key,
                {**asdict(asset), "record_id": edit.record_id},
                lambda: save_asset(uow, asset, edit),
            )
            uow.commit()
            return result
