"""Reading setup data (Doc 09 §26)."""

from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import ClassVar
from uuid import UUID
from zoneinfo import ZoneInfo

from app.application.context import ActorContext
from app.application.invitations.describe import invitations_by_person
from app.application.invitations.views import InvitationFilter
from app.application.permissions import Permission
from app.application.ports import UnitOfWorkFactory
from app.application.setup.technicians import own_profile
from app.application.setup.views import (
    AssetFilter,
    AssetTypeView,
    AssetView,
    AvailabilityView,
    ContactView,
    CustomerFilter,
    CustomerView,
    Page,
    RegionView,
    SkillView,
    TechnicianDetails,
    TechnicianFilter,
    TechnicianView,
    TimeOffList,
)
from app.domain.organizations.enums import Role
from app.domain.setup.readiness import SetupFacts, SetupStatus, check_setup
from app.domain.technicians.availability import is_at_work, next_free_time
from app.domain.technicians.eligibility import TechnicianFacts
from app.domain.technicians.enums import TechnicianStatus


class SetupReader:
    required_permission: ClassVar[Permission] = Permission.SETUP_READ

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work


def clean_page(page: Page) -> Page:
    """Blank text finds everything."""
    return replace(page, text=(page.text or "").strip() or None)


class ListSkills(SetupReader):
    def execute(
        self, actor: ActorContext, page: Page, *, active: bool | None = None
    ) -> Sequence[SkillView]:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            return uow.setup_views.skills(clean_page(page), active=active)


class ListRegions(SetupReader):
    def execute(
        self, actor: ActorContext, page: Page, *, active: bool | None = None
    ) -> Sequence[RegionView]:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            return uow.setup_views.regions(clean_page(page), active=active)


class ListAssetTypes(SetupReader):
    def execute(
        self, actor: ActorContext, page: Page, *, active: bool | None = None
    ) -> Sequence[AssetTypeView]:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            return uow.setup_views.asset_types(clean_page(page), active=active)


class ListTechnicians(SetupReader):
    def execute(
        self, actor: ActorContext, page: Page, wanted: TechnicianFilter
    ) -> Sequence[TechnicianView]:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            return uow.setup_views.technicians(clean_page(page), wanted, now=datetime.now(UTC))


class GetTechnician(SetupReader):
    def execute(self, actor: ActorContext, technician_id: UUID) -> TechnicianDetails:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            details = uow.setup_views.technician(technician_id, now=datetime.now(UTC))
            user_id = details.technician.user_id
            invitations = invitations_by_person(
                uow, actor, InvitationFilter(role=Role.TECHNICIAN, user_ids=[user_id]), limit=1
            )
            return replace(details, invitation=invitations.get(user_id))


class ListTechnicianTimeOff(SetupReader):
    def execute(self, actor: ActorContext, technician_id: UUID, page: Page) -> TimeOffList:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            return uow.setup_views.time_off(technician_id, page, now=datetime.now(UTC))


class ListOwnTimeOff(SetupReader):
    """For technicians. The profile comes from the signed-in person, never from the request."""

    required_permission: ClassVar[Permission] = Permission.AVAILABILITY_UPDATE_OWN

    def execute(self, actor: ActorContext, page: Page) -> TimeOffList:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            return uow.setup_views.time_off(own_profile(uow, actor), page, now=datetime.now(UTC))


def _availability(facts: TechnicianFacts, now: datetime) -> AvailabilityView:
    zone = ZoneInfo(facts.time_zone)
    return AvailabilityView(
        technician_id=facts.technician_id,
        name=facts.name,
        time_zone=facts.time_zone,
        on_shift_now=is_at_work(facts.shifts, zone, facts.time_off, now),
        time_off_now=any(absence.contains(now) for absence in facts.time_off),
        next_available_start=next_free_time(facts.shifts, zone, facts.time_off, now),
        open_jobs=facts.open_jobs,
        max_active_jobs=facts.max_active_jobs,
    )


class ListAvailability(SetupReader):
    """Who works now, of the technicians who are not switched off."""

    def execute(self, actor: ActorContext, page: Page) -> Sequence[AvailabilityView]:
        actor.require(self.required_permission)
        now = datetime.now(UTC)
        active = TechnicianFilter(status=TechnicianStatus.ACTIVE)
        with self._open_unit_of_work(actor) as uow:
            ids = [row.id for row in uow.setup_views.technicians(clean_page(page), active, now=now)]
            facts = {
                found.technician_id: found
                for found in uow.technicians.facts(now=now, technician_ids=ids)
            }
            return [_availability(facts[technician_id], now) for technician_id in ids]


class ListCustomers(SetupReader):
    def execute(
        self, actor: ActorContext, page: Page, wanted: CustomerFilter
    ) -> Sequence[CustomerView]:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            return uow.setup_views.customers(clean_page(page), wanted)


class GetCustomer(SetupReader):
    def execute(self, actor: ActorContext, account_id: UUID) -> CustomerView:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            return uow.setup_views.customer(account_id)


class ListContacts(SetupReader):
    def execute(self, actor: ActorContext, account_id: UUID, page: Page) -> Sequence[ContactView]:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            contacts = uow.setup_views.contacts(account_id, page, now=datetime.now(UTC))
            people = [contact.user_id for contact in contacts]
            invitations = invitations_by_person(
                uow, actor, InvitationFilter(customer_id=account_id, user_ids=people), page.limit
            )
            return [
                replace(contact, invitation=invitations.get(contact.user_id))
                for contact in contacts
            ]


class ListAssets(SetupReader):
    def execute(self, actor: ActorContext, page: Page, wanted: AssetFilter) -> Sequence[AssetView]:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            return uow.setup_views.assets(clean_page(page), wanted)


class GetAsset(SetupReader):
    def execute(self, actor: ActorContext, asset_id: UUID) -> AssetView:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            return uow.setup_views.asset(asset_id)


class GetSetupStatus(SetupReader):
    def execute(self, actor: ActorContext) -> SetupStatus:
        actor.require(self.required_permission)
        now = datetime.now(UTC)
        with self._open_unit_of_work(actor) as uow:
            views = uow.setup_views
            facts = SetupFacts(
                counts=views.counts(),
                technicians=uow.technicians.facts(now=now),
                asset_types=views.asset_type_needs(),
                technician_warnings=views.technician_warnings(now=now),
                customer_gaps=views.customer_gaps(),
                waiting_people=uow.invitation_views.waiting_people(now=now),
                failed_emails=uow.emails.failed_count(),
            )
        return check_setup(facts, now=now)
