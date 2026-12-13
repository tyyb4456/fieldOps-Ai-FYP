"""Customer accounts, the people who may act for them, and their assets (Doc 02 §2.29)."""

from dataclasses import dataclass, replace
from datetime import date
from uuid import UUID

from app.application.context import ActorContext
from app.application.setup.common import (
    ANY_CHANGE,
    Change,
    Edit,
    SetupResult,
    SetupUseCase,
    check_links,
    check_version,
    find_existing,
    required_text,
    save,
    set_status,
    text,
)
from app.application.setup.people import clean_email, find_or_add_person, update_person
from app.common.exceptions import (
    InvalidInputError,
    InvalidTransitionError,
    NotFoundError,
    StaleVersionError,
)
from app.domain.assets.enums import AssetStatus
from app.domain.organizations.enums import CustomerAccountStatus, MembershipStatus

DUPLICATE_SERIAL_NUMBER = "duplicate_serial_number"


@dataclass(frozen=True, slots=True, kw_only=True)
class CustomerAccountInput:
    account_ref: str
    name: str
    contact_email: str | None = None
    contact_phone: str | None = None
    address: str | None = None


class UpsertCustomerAccount(SetupUseCase):
    def execute(
        self, actor: ActorContext, account: CustomerAccountInput, edit: Edit = ANY_CHANGE
    ) -> SetupResult:
        actor.require(self.required_permission)
        reference = required_text(account.account_ref, "An account reference")
        email = text(account.contact_email)
        values = {
            "account_ref": reference,
            "name": required_text(account.name, "A name"),
            "contact_email": None if email is None else clean_email(email),
            "contact_phone": text(account.contact_phone),
            "address": text(account.address),
        }
        with self._open_unit_of_work(actor) as uow:
            table = uow.setup.customer_accounts
            existing = find_existing(table, reference, edit)
            result = save(
                uow,
                table,
                "customer_account",
                existing,
                values,
                private=("contact_email", "contact_phone", "address"),
            )
            uow.commit()
            return result


class DeactivateCustomerAccount(SetupUseCase):
    """The account cannot report new complaints. Open ones continue."""

    def execute(
        self,
        actor: ActorContext,
        account_id: UUID,
        *,
        expected_version: int | None = None,
        reason: str | None = None,
    ) -> SetupResult:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            account = uow.setup.customer_accounts.lock(account_id)
            check_version(account, expected_version)
            result = set_status(
                uow,
                uow.setup.customer_accounts,
                "customer_account",
                account,
                CustomerAccountStatus.INACTIVE,
                action="deactivated",
                reason=reason,
            )
            uow.commit()
            return result


class ReactivateCustomerAccount(SetupUseCase):
    def execute(
        self,
        actor: ActorContext,
        account_id: UUID,
        *,
        expected_version: int | None = None,
        reason: str | None = None,
    ) -> SetupResult:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            account = uow.setup.customer_accounts.lock(account_id)
            check_version(account, expected_version)
            result = set_status(
                uow,
                uow.setup.customer_accounts,
                "customer_account",
                account,
                CustomerAccountStatus.ACTIVE,
                action="reactivated",
                reason=reason,
            )
            uow.commit()
            return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ContactInput:
    name: str
    email: str
    phone: str | None = None


class UpsertContact(SetupUseCase):
    """Adds a person to a customer account as ``invited``. The result's ID is their user ID."""

    def execute(self, actor: ActorContext, account_id: UUID, contact: ContactInput) -> SetupResult:
        actor.require(self.required_permission)
        email = clean_email(contact.email)
        with self._open_unit_of_work(actor) as uow:
            # Also makes two requests for the same contact wait for each other.
            uow.setup.customer_accounts.lock(account_id)
            person = find_or_add_person(uow, email=email, name=contact.name, phone=contact.phone)
            access = uow.people.lock_contact(account_id, person.user_id)
            change = Change.CREATED
            warnings: tuple[str, ...] = ()
            if access is None:
                access = uow.people.add_contact(account_id, person.user_id)
                uow.audit.record(
                    action="customer_account.contact_added",
                    resource_type="customer_account",
                    resource_id=account_id,
                    changes={"user_id": person.user_id},
                )
            else:
                changed, warnings = update_person(
                    uow, person, email=email, name=contact.name, phone=contact.phone
                )
                change = Change.UPDATED if changed else Change.UNCHANGED
            uow.commit()
            return SetupResult(
                id=person.user_id, version=access.version, change=change, warnings=warnings
            )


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
        reason = required_text(reason, "A reason")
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
    customer_account_id: UUID
    asset_type_id: UUID
    service_region_id: UUID | None = None
    external_ref: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    serial_number: str | None = None
    site_address: str | None = None
    location: str | None = None
    install_date: date | None = None
    notes: str | None = None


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
        reference = text(asset.external_ref)
        manufacturer, serial_number = text(asset.manufacturer), text(asset.serial_number)
        if reference is None and edit.record_id is None and idempotency_key is None:
            raise InvalidInputError("An asset needs a reference or an idempotency key.")
        values: dict[str, object] = {
            "customer_account_id": asset.customer_account_id,
            "asset_type_id": asset.asset_type_id,
            "service_region_id": asset.service_region_id,
            "external_ref": reference,
            "manufacturer": manufacturer,
            "model": text(asset.model),
            "serial_number": serial_number,
            "site_address": text(asset.site_address),
            "location": text(asset.location),
            "install_date": asset.install_date,
            "notes": text(asset.notes),
        }
        operation = "asset.save"
        with self._open_unit_of_work(actor) as uow:
            if idempotency_key is not None:
                earlier = uow.idempotency.begin(
                    operation=operation,
                    key=idempotency_key,
                    request={**values, "record_id": edit.record_id},
                )
                if earlier is not None and earlier.resource_id is not None:
                    return SetupResult(
                        id=earlier.resource_id,
                        version=int(str(earlier.result["version"])),
                        change=Change(str(earlier.result["change"])),
                        warnings=tuple(str(earlier.result["warnings"]).split()),
                    )

            uow.setup.customer_accounts.lock(asset.customer_account_id)
            table = uow.setup.assets
            existing = find_existing(table, reference, edit)
            in_use = existing.values if existing else {}
            for catalog, field, link, what in (
                (uow.setup.asset_types, "asset_type_id", asset.asset_type_id, "asset type"),
                (uow.setup.regions, "service_region_id", asset.service_region_id, "region"),
            ):
                if link is not None:
                    linked = {link} if in_use.get(field) == link else set[UUID]()
                    check_links(catalog, [link], already_linked=linked, what=what)
            result = save(
                uow,
                table,
                "asset",
                existing,
                values,
                # Moving it would show its complaints to another customer.
                fixed=("customer_account_id",),
                private=("site_address", "location", "notes"),
            )
            if (
                manufacturer is not None
                and serial_number is not None
                and uow.setup.has_asset_with_serial(
                    manufacturer=manufacturer, serial_number=serial_number, except_id=result.id
                )
            ):
                result = replace(result, warnings=(DUPLICATE_SERIAL_NUMBER,))
            if idempotency_key is not None:
                uow.idempotency.complete(
                    operation=operation,
                    key=idempotency_key,
                    resource_id=result.id,
                    result={
                        "version": result.version,
                        "change": result.change,
                        "warnings": " ".join(result.warnings),
                    },
                )
            uow.commit()
            return result


class RetireAsset(SetupUseCase):
    """It can no longer be chosen for a new complaint. Its history stays."""

    def execute(
        self,
        actor: ActorContext,
        asset_id: UUID,
        *,
        expected_version: int | None = None,
        reason: str | None = None,
    ) -> SetupResult:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            asset = uow.setup.assets.lock(asset_id)
            check_version(asset, expected_version)
            result = set_status(
                uow,
                uow.setup.assets,
                "asset",
                asset,
                AssetStatus.RETIRED,
                action="retired",
                reason=reason,
            )
            uow.commit()
            return result
