"""The demo organization (Doc 12, Phase 3). For development and demonstrations only.

It goes through the same use cases as the admin screens, so the data obeys every rule. It can
run again at any time: it adds what is missing and puts changed demo values back.

It works only in its own organization, and never contacts Clerk or sends an email. Nobody can
sign in as the demo people: example.com is reserved, so no one can prove to own the addresses.
"""

from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.application.context import ActorContext
from app.application.organizations.create import CreateOrganization
from app.application.permissions import Permission
from app.application.setup.catalogs import (
    AssetTypeInput,
    AssetTypeSkillInput,
    RegionInput,
    SetAssetTypeSkills,
    SkillInput,
    UpsertAssetType,
    UpsertRegion,
    UpsertSkill,
)
from app.application.setup.common import Change, SetupResult
from app.application.setup.customers import (
    AssetInput,
    ContactInput,
    CustomerAccountInput,
    UpsertAsset,
    UpsertContact,
    UpsertCustomerAccount,
)
from app.application.setup.technicians import (
    AddTechnicianTimeOff,
    SetTechnicianRegions,
    SetTechnicianSkills,
    SetTechnicianWorkHours,
    TechnicianInput,
    TechnicianSkillInput,
    TimeOffInput,
    UpsertTechnician,
)
from app.common.exceptions import ConflictError
from app.common.types import ActionSource, ActorType
from app.domain.assets.enums import SkillRequirement
from app.domain.organizations.enums import InvitationStatus, MembershipStatus, StaffRole, UserStatus
from app.domain.technicians.availability import Period, WorkShift
from app.domain.technicians.enums import Proficiency, TimeOffKind
from app.infrastructure.database.models import (
    CustomerAccountMember,
    Organization,
    OrganizationMember,
    User,
    UserInvitation,
)
from app.infrastructure.database.unit_of_work import SqlUnitOfWork, unit_of_work_factory

DEMO_ORGANIZATION = "FieldOps AI Demo"
DEMO_TIME_ZONE = "Asia/Karachi"
DEMO_ADMIN_EMAIL = "demo.admin@example.com"


@dataclass(frozen=True, kw_only=True)
class _Technician:
    ref: str
    name: str
    skills: dict[str, tuple[Proficiency, date | None]]
    regions: tuple[str, ...]
    shifts: tuple[WorkShift, ...]
    time_zone: str | None = None
    max_active_jobs: int = 3
    on_leave: bool = False

    @property
    def email(self) -> str:
        return f"demo.{self.name.split()[0].lower()}@example.com"


def _days(days: range, start: int, end: int) -> tuple[WorkShift, ...]:
    return tuple(WorkShift(day, time(start), time(end)) for day in days)


_WEEKDAYS = range(1, 6)

SKILLS = {"HVAC": "Heating and cooling", "ELECTRICAL": "Electrical work", "PUMPS": "Pumps"}
REGIONS = {"NORTH": "North district", "SOUTH": "South district"}
ASSET_TYPES: dict[str, tuple[str, dict[str, SkillRequirement]]] = {
    "AC_UNIT": (
        "Air conditioning unit",
        {"HVAC": SkillRequirement.REQUIRED, "ELECTRICAL": SkillRequirement.PREFERRED},
    ),
    "WATER_PUMP": ("Water pump", {"PUMPS": SkillRequirement.REQUIRED}),
    "GENERATOR": ("Generator", {"ELECTRICAL": SkillRequirement.REQUIRED}),
}
TECHNICIANS = (
    _Technician(
        ref="DEMO-T1",
        name="Amir Raza",
        skills={
            "HVAC": (Proficiency.EXPERT, None),
            "ELECTRICAL": (Proficiency.QUALIFIED, None),
        },
        regions=("NORTH",),
        shifts=_days(_WEEKDAYS, 9, 17),
    ),
    _Technician(
        ref="DEMO-T2",
        name="Bilal Ahmed",
        # The electrical certificate has expired.
        skills={
            "HVAC": (Proficiency.BASIC, None),
            "PUMPS": (Proficiency.QUALIFIED, None),
            "ELECTRICAL": (Proficiency.QUALIFIED, date(2025, 12, 31)),
        },
        regions=("NORTH", "SOUTH"),
        shifts=_days(range(1, 7), 8, 16),
        max_active_jobs=2,
    ),
    _Technician(
        ref="DEMO-T3",
        name="Carla Gomez",
        skills={"PUMPS": (Proficiency.EXPERT, None), "ELECTRICAL": (Proficiency.BASIC, None)},
        regions=("SOUTH",),
        # Night shifts from 22:00 to 06:00, Monday evening to Saturday morning.
        shifts=(*_days(_WEEKDAYS, 22, 0), *_days(range(2, 7), 0, 6)),
    ),
    _Technician(
        ref="DEMO-T4",
        name="Deniz Kaya",
        skills={"ELECTRICAL": (Proficiency.EXPERT, None), "HVAC": (Proficiency.QUALIFIED, None)},
        regions=("NORTH", "SOUTH"),
        shifts=_days(_WEEKDAYS, 9, 17),
        time_zone="Europe/Istanbul",
    ),
    _Technician(
        ref="DEMO-T5",
        name="Emma Olsen",
        skills={"HVAC": (Proficiency.EXPERT, None)},
        regions=("NORTH",),
        shifts=_days(_WEEKDAYS, 9, 17),
        on_leave=True,
    ),
)
# Account: (name, contacts, assets as (reference, type, region, manufacturer, model, serial)).
CUSTOMERS: dict[
    str,
    tuple[str, tuple[str, ...], tuple[tuple[str, str, str, str, str, str], ...]],
] = {
    "DEMO-C1": (
        "Green Valley Hotel",
        ("Farah Malik", "George Hill"),
        (
            ("DEMO-AC-1", "AC_UNIT", "NORTH", "CoolCo", "CC-200", "CC200-0001"),
            ("DEMO-PUMP-1", "WATER_PUMP", "NORTH", "FlowTech", "FT-9", "FT9-0007"),
        ),
    ),
    "DEMO-C2": (
        "City Clinic",
        ("Hana Suzuki",),
        (
            ("DEMO-GEN-1", "GENERATOR", "SOUTH", "PowerMax", "PM-50", "PM50-0042"),
            ("DEMO-AC-2", "AC_UNIT", "SOUTH", "CoolCo", "CC-200", "CC200-0002"),
        ),
    ),
}


def _contact_email(name: str) -> str:
    return f"demo.{name.split()[0].lower()}@example.com"


DEMO_EMAILS = frozenset(
    {DEMO_ADMIN_EMAIL}
    | {technician.email for technician in TECHNICIANS}
    | {_contact_email(name) for _, contacts, _ in CUSTOMERS.values() for name in contacts}
)


@dataclass
class DemoSeeded:
    organization_id: UUID
    changes: Counter[Change] = field(default_factory=Counter)

    def add(self, result: SetupResult) -> UUID:
        self.changes[result.change] += 1
        return result.id


def seed_demo(session_factory: sessionmaker[Session], *, now: datetime | None = None) -> DemoSeeded:
    """The caller has checked that this is not production."""
    now = now or datetime.now(UTC)
    open_unit_of_work = unit_of_work_factory(session_factory)
    organization_id = _find_demo_organization(session_factory)
    if organization_id is None:
        organization_id = (
            CreateOrganization(open_unit_of_work)
            .execute(
                name=DEMO_ORGANIZATION,
                admin_email=DEMO_ADMIN_EMAIL,
                admin_name="Demo Admin",
                time_zone=DEMO_TIME_ZONE,
            )
            .organization_id
        )
    actor = ActorContext(
        actor_type=ActorType.SYSTEM,
        organization_id=organization_id,
        source=ActionSource.COMMAND,
        permissions=frozenset({Permission.SETUP_MANAGE}),
    )
    seeded = DemoSeeded(organization_id)

    skills = {
        code: seeded.add(
            UpsertSkill(open_unit_of_work).execute(actor, SkillInput(code=code, name=name))
        )
        for code, name in SKILLS.items()
    }
    regions = {
        code: seeded.add(
            UpsertRegion(open_unit_of_work).execute(actor, RegionInput(code=code, name=name))
        )
        for code, name in REGIONS.items()
    }
    asset_types: dict[str, UUID] = {}
    for code, (name, needed) in ASSET_TYPES.items():
        asset_types[code] = seeded.add(
            UpsertAssetType(open_unit_of_work).execute(actor, AssetTypeInput(code=code, name=name))
        )
        seeded.add(
            SetAssetTypeSkills(open_unit_of_work).execute(
                actor,
                asset_types[code],
                [AssetTypeSkillInput(skills[skill], how) for skill, how in needed.items()],
            )
        )

    for technician in TECHNICIANS:
        technician_id = seeded.add(
            UpsertTechnician(open_unit_of_work).execute(
                actor,
                TechnicianInput(
                    employee_ref=technician.ref,
                    name=technician.name,
                    email=technician.email,
                    time_zone=technician.time_zone,
                    max_active_jobs=technician.max_active_jobs,
                ),
            )
        )
        seeded.add(
            SetTechnicianSkills(open_unit_of_work).execute(
                actor,
                technician_id,
                [
                    TechnicianSkillInput(
                        skill_id=skills[code], proficiency=proficiency, valid_until=valid_until
                    )
                    for code, (proficiency, valid_until) in technician.skills.items()
                ],
            )
        )
        seeded.add(
            SetTechnicianRegions(open_unit_of_work).execute(
                actor, technician_id, [regions[code] for code in technician.regions]
            )
        )
        seeded.add(
            SetTechnicianWorkHours(open_unit_of_work).execute(
                actor, technician_id, technician.shifts
            )
        )
        if technician.on_leave:
            _keep_on_leave(session_factory, actor, technician_id, now)

    for reference, (name, contacts, assets) in CUSTOMERS.items():
        account_id = seeded.add(
            UpsertCustomerAccount(open_unit_of_work).execute(
                actor, CustomerAccountInput(account_ref=reference, name=name)
            )
        )
        for contact in contacts:
            seeded.add(
                UpsertContact(open_unit_of_work).execute(
                    actor, account_id, ContactInput(name=contact, email=_contact_email(contact))
                )
            )
        for asset_ref, asset_type, region, manufacturer, model, serial_number in assets:
            seeded.add(
                UpsertAsset(open_unit_of_work).execute(
                    actor,
                    AssetInput(
                        customer_account_id=account_id,
                        asset_type_id=asset_types[asset_type],
                        service_region_id=regions[region],
                        external_ref=asset_ref,
                        manufacturer=manufacturer,
                        model=model,
                        serial_number=serial_number,
                    ),
                )
            )

    _activate_people(session_factory, actor)
    return seeded


def _find_demo_organization(session_factory: sessionmaker[Session]) -> UUID | None:
    """The name alone is not enough: a real organization could have it."""
    with session_factory() as session:
        found = session.scalars(
            select(Organization.id).where(
                func.lower(Organization.name) == DEMO_ORGANIZATION.lower()
            )
        ).all()
        if not found:
            return None
        ours = session.scalars(
            select(OrganizationMember.organization_id)
            .join(User, User.id == OrganizationMember.user_id)
            .where(
                OrganizationMember.organization_id.in_(found),
                OrganizationMember.role == StaffRole.ADMIN,
                User.email == DEMO_ADMIN_EMAIL,
            )
        ).all()
    if len(found) != 1 or list(ours) != list(found):
        raise ConflictError(
            f'An organization called "{DEMO_ORGANIZATION}" exists, but it is not the demo.'
        )
    return found[0]


def _keep_on_leave(
    session_factory: sessionmaker[Session], actor: ActorContext, technician_id: UUID, now: datetime
) -> None:
    """A run after the leave has ended adds a new one."""
    with SqlUnitOfWork(session_factory, actor) as uow:
        if any(
            entry.cancelled_at is None and entry.period.contains(now)
            for entry in uow.technicians.time_off(technician_id)
        ):
            return
    start = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    AddTechnicianTimeOff(unit_of_work_factory(session_factory)).execute(
        actor,
        technician_id,
        TimeOffInput(period=Period(start, start + timedelta(days=14)), kind=TimeOffKind.LEAVE),
        idempotency_key=f"demo-leave-{start.date()}",
    )


def _activate_people(session_factory: sessionmaker[Session], actor: ActorContext) -> None:
    """Demo only. Real people become active through their invitation, by signing in.

    Limited to the addresses in this file, to people without a login, and to the demo
    organization.
    """
    with SqlUnitOfWork(session_factory, actor) as uow:
        people = uow.session.scalars(
            select(User).where(User.email.in_(DEMO_EMAILS), User.clerk_user_id.is_(None))
        ).all()
        ids = [person.id for person in people]
        for person in people:
            if person.status is UserStatus.INVITED:
                person.status = UserStatus.ACTIVE
        staff = uow.session.scalars(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == actor.organization_id,
                OrganizationMember.user_id.in_(ids),
                OrganizationMember.status == MembershipStatus.INVITED,
            )
        ).all()
        contacts = uow.session.scalars(
            select(CustomerAccountMember).where(
                CustomerAccountMember.organization_id == actor.organization_id,
                CustomerAccountMember.user_id.in_(ids),
                CustomerAccountMember.status == MembershipStatus.INVITED,
            )
        ).all()
        members: list[OrganizationMember | CustomerAccountMember] = [*staff, *contacts]
        for member in members:
            member.status = MembershipStatus.ACTIVE
            uow.audit.record(
                action="demo.person_activated", resource_type="user", resource_id=member.user_id
            )
        # The admin's invitation must not be sent by accident.
        for invitation in uow.session.scalars(
            select(UserInvitation).where(
                UserInvitation.organization_id == actor.organization_id,
                UserInvitation.user_id.in_(ids),
                UserInvitation.status == InvitationStatus.PENDING_SEND,
            )
        ):
            invitation.status = InvitationStatus.REVOKED
        uow.commit()
