"""Lists and details of setup data, for the admin screens."""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    ColumnElement,
    Select,
    String,
    and_,
    case,
    cast,
    exists,
    func,
    literal,
    or_,
    select,
    tuple_,
    union_all,
)
from sqlalchemy.orm import Session

from app.application.setup.views import (
    AssetFilter,
    AssetTypeView,
    AssetView,
    ContactView,
    CustomerFilter,
    CustomerView,
    NamedEntry,
    NeededSkill,
    Page,
    RegionView,
    SkillView,
    TechnicianDetails,
    TechnicianFilter,
    TechnicianSkillView,
    TechnicianView,
    TimeOffList,
    TimeOffView,
)
from app.common.exceptions import NotFoundError
from app.domain.assets.enums import AssetStatus
from app.domain.organizations.enums import (
    CustomerAccountStatus,
    InvitationStatus,
    MembershipStatus,
)
from app.domain.setup.enums import CustomerGap, InvitationState, SetupWarning
from app.domain.setup.readiness import SKILL_EXPIRY_NOTICE, SetupCounts
from app.domain.technicians.availability import Period
from app.domain.technicians.eligibility import JobSkill
from app.domain.technicians.enums import TechnicianStatus
from app.infrastructure.database.models import (
    Asset,
    AssetType,
    AssetTypeSkill,
    CustomerAccount,
    CustomerAccountMember,
    Organization,
    OrganizationMember,
    ServiceRegion,
    Skill,
    TechnicianProfile,
    TechnicianRegion,
    TechnicianSkill,
    TechnicianTimeOff,
    TechnicianWorkHours,
    User,
    UserInvitation,
)
from app.infrastructure.repositories.setup import SqlPeopleRepository
from app.infrastructure.repositories.technicians import SqlTechnicianRepository

type _Rows = Select[*tuple[Any, ...]]


def _next_rows(
    statement: _Rows, page: Page, order: Sequence[Any], *, newest_first: bool = False
) -> _Rows:
    """The rows after ``page.after_id``, in this order. Its last column is the ID of the row.

    Call this before adding filters: a row that no longer matches them still has a place.
    """
    result = statement
    if page.after_id is not None:
        position = (
            statement.with_only_columns(*order)
            .where(order[-1] == page.after_id)
            # A search of its own, not about the row of the outer query.
            .correlate(None)
            .scalar_subquery()
        )
        place = tuple_(*order)
        result = result.where(place < position if newest_first else place > position)
    ordered = (column.desc() if newest_first else column.asc() for column in order)
    return result.order_by(*ordered).limit(page.limit)


def _contains(text: str | None, *columns: Any) -> list[ColumnElement[bool]]:
    if text is None:
        return []
    return [or_(*(column.icontains(text, autoescape=True) for column in columns))]


class SqlSetupViews:
    """Implements ``app.application.setup.views.SetupViews``."""

    def __init__(self, session: Session, organization_id: UUID) -> None:
        self._session = session
        self._organization_id = organization_id

    # --- Catalogs -------------------------------------------------------------------------

    def skills(self, page: Page, *, active: bool | None) -> Sequence[SkillView]:
        return [
            SkillView(**_entry(row), description=row.description)
            for row in self._catalog(Skill, page, active)
        ]

    def regions(self, page: Page, *, active: bool | None) -> Sequence[RegionView]:
        return [RegionView(**_entry(row)) for row in self._catalog(ServiceRegion, page, active)]

    def asset_types(self, page: Page, *, active: bool | None) -> Sequence[AssetTypeView]:
        rows = self._catalog(AssetType, page, active)
        skills: dict[UUID, list[NeededSkill]] = {row.id: [] for row in rows}
        for link, skill in self._needed_skills(list(skills)):
            skills[link.asset_type_id].append(
                NeededSkill(
                    id=skill.id, code=skill.code, name=skill.name, requirement=link.requirement
                )
            )
        return [AssetTypeView(**_entry(row), skills=skills[row.id]) for row in rows]

    def _catalog(self, model: type[Any], page: Page, active: bool | None) -> Sequence[Any]:
        statement = select(model).where(model.organization_id == self._organization_id)
        statement = _next_rows(statement, page, (model.code, model.id))
        statement = statement.where(*_contains(page.text, model.code, model.name))
        if active is not None:
            statement = statement.where(model.active == active)
        return self._session.scalars(statement).all()

    def _needed_skills(
        self, asset_type_ids: Sequence[UUID]
    ) -> Sequence[tuple[AssetTypeSkill, Skill]]:
        rows = self._session.execute(
            select(AssetTypeSkill, Skill)
            .join(Skill, Skill.id == AssetTypeSkill.skill_id)
            .where(
                AssetTypeSkill.organization_id == self._organization_id,
                AssetTypeSkill.asset_type_id.in_(asset_type_ids),
            )
            .order_by(Skill.code)
        )
        return [(link, skill) for link, skill in rows]

    # --- Technicians ----------------------------------------------------------------------

    def technicians(
        self, page: Page, wanted: TechnicianFilter, *, now: datetime
    ) -> Sequence[TechnicianView]:
        statement = _next_rows(
            self._technicians(now), page, (func.lower(User.display_name), TechnicianProfile.id)
        )
        statement = statement.where(
            *_contains(page.text, User.display_name, User.email, TechnicianProfile.employee_ref)
        )
        if wanted.status is not None:
            statement = statement.where(TechnicianProfile.status == wanted.status)
        if wanted.skill_id is not None:
            statement = statement.where(
                _has(TechnicianSkill, TechnicianSkill.skill_id == wanted.skill_id)
            )
        if wanted.region_id is not None:
            statement = statement.where(
                _has(TechnicianRegion, TechnicianRegion.service_region_id == wanted.region_id)
            )
        if wanted.invitation_status is not None:
            statement = statement.where(self._technician_state(now) == wanted.invitation_status)
        if wanted.warning is not None:
            statement = statement.where(self._warnings(now)[wanted.warning])
        return [_technician(row) for row in self._session.execute(statement)]

    def technician(self, technician_id: UUID, *, now: datetime) -> TechnicianDetails:
        row = self._session.execute(
            self._technicians(now).where(TechnicianProfile.id == technician_id)
        ).one_or_none()
        if row is None:
            raise NotFoundError()
        technician = _technician(row)
        skills = self._session.execute(
            select(TechnicianSkill, Skill)
            .join(Skill, Skill.id == TechnicianSkill.skill_id)
            .where(
                TechnicianSkill.organization_id == self._organization_id,
                TechnicianSkill.technician_profile_id == technician_id,
            )
            .order_by(Skill.code)
        )
        regions = self._session.scalars(
            select(ServiceRegion)
            .join(TechnicianRegion, TechnicianRegion.service_region_id == ServiceRegion.id)
            .where(
                TechnicianRegion.organization_id == self._organization_id,
                TechnicianRegion.technician_profile_id == technician_id,
            )
            .order_by(ServiceRegion.code)
        )
        links = SqlTechnicianRepository(self._session, self._organization_id)
        people = SqlPeopleRepository(self._session, self._organization_id)
        return TechnicianDetails(
            technician=technician,
            skills=[
                TechnicianSkillView(
                    id=skill.id,
                    code=skill.code,
                    name=skill.name,
                    proficiency=held.proficiency,
                    valid_until=held.valid_until,
                )
                for held, skill in skills
            ],
            regions=[NamedEntry(id=r.id, code=r.code, name=r.name) for r in regions],
            work_hours=links.work_hours(technician_id),
            effective_time_zone=technician.time_zone or self._time_zone(),
            open_work_orders=links.open_work_orders(technician_id),
            can_edit_person=people.may_be_edited(technician.user_id, lock=False),
        )

    def time_off(self, technician_id: UUID, page: Page, *, now: datetime) -> TimeOffList:
        profile = self._session.scalars(
            select(TechnicianProfile).where(
                TechnicianProfile.organization_id == self._organization_id,
                TechnicianProfile.id == technician_id,
            )
        ).one_or_none()
        if profile is None:
            raise NotFoundError()
        statement = select(TechnicianTimeOff).where(
            TechnicianTimeOff.organization_id == self._organization_id,
            TechnicianTimeOff.technician_profile_id == technician_id,
        )
        order = (TechnicianTimeOff.starts_at, TechnicianTimeOff.id)
        rows = self._session.scalars(_next_rows(statement, page, order, newest_first=True))
        return TimeOffList(
            time_zone=profile.time_zone or self._time_zone(),
            entries=[
                TimeOffView(
                    id=row.id,
                    period=Period(row.starts_at, row.ends_at),
                    kind=row.kind,
                    note=row.note,
                    source=row.source,
                    cancelled_at=row.cancelled_at,
                    can_cancel=row.cancelled_at is None and row.ends_at > now,
                )
                for row in rows
            ],
        )

    def _time_zone(self) -> str:
        return self._session.get_one(Organization, self._organization_id).time_zone

    def _technicians(self, now: datetime) -> _Rows:
        def count(model: type[Any]) -> ColumnElement[int]:
            return _count(
                model,
                model.organization_id == TechnicianProfile.organization_id,
                model.technician_profile_id == TechnicianProfile.id,
                of=TechnicianProfile,
            )

        return self._with_people(
            select(
                TechnicianProfile,
                User,
                self._technician_state(now).label("invitation_status"),
                count(TechnicianSkill).label("skill_count"),
                count(TechnicianRegion).label("region_count"),
                *(check.label(warning) for warning, check in self._warnings(now).items()),
            )
        )

    def _with_people(self, statement: _Rows) -> _Rows:
        return (
            statement.select_from(TechnicianProfile)
            .join(User, User.id == TechnicianProfile.user_id)
            .outerjoin(
                OrganizationMember,
                and_(
                    OrganizationMember.organization_id == TechnicianProfile.organization_id,
                    OrganizationMember.user_id == TechnicianProfile.user_id,
                ),
            )
            .where(TechnicianProfile.organization_id == self._organization_id)
        )

    def _warnings(self, now: datetime) -> Mapping[SetupWarning, ColumnElement[bool]]:
        """The one place that says what a warning means: for the list, its filter, and the
        setup status."""
        uses_regions = exists().where(
            ServiceRegion.organization_id == self._organization_id, ServiceRegion.active
        )
        soon = (now + SKILL_EXPIRY_NOTICE).date()
        return {
            SetupWarning.NO_SKILLS: ~_has(TechnicianSkill),
            SetupWarning.NO_WORK_HOURS: ~_has(TechnicianWorkHours),
            SetupWarning.NO_REGIONS: and_(uses_regions, ~_has(TechnicianRegion)),
            SetupWarning.SKILL_EXPIRING: _has(TechnicianSkill, TechnicianSkill.valid_until <= soon),
        }

    # --- Invitations ----------------------------------------------------------------------

    def _technician_state(self, now: datetime) -> ColumnElement[str]:
        return self._invitation_state(
            OrganizationMember.status,
            now,
            UserInvitation.technician_profile_id == TechnicianProfile.id,
            of=TechnicianProfile,
        )

    def _contact_state(self, now: datetime) -> ColumnElement[str]:
        return self._invitation_state(
            CustomerAccountMember.status,
            now,
            UserInvitation.customer_account_id == CustomerAccountMember.customer_account_id,
            UserInvitation.user_id == CustomerAccountMember.user_id,
            of=CustomerAccountMember,
        )

    def _invitation_state(
        self, membership: Any, now: datetime, *target: ColumnElement[bool], of: type[Any]
    ) -> ColumnElement[str]:
        """An ``InvitationState``: of the latest invitation, if there ever was one."""
        not_used_in_time = and_(
            UserInvitation.status == InvitationStatus.SENT, UserInvitation.expires_at <= now
        )
        latest = (
            select(
                case(
                    (not_used_in_time, literal(InvitationState.EXPIRED.value)),
                    else_=cast(UserInvitation.status, String),
                )
            )
            .where(UserInvitation.organization_id == self._organization_id, *target)
            .order_by(UserInvitation.created_at.desc(), UserInvitation.id.desc())
            .limit(1)
            .correlate(of)
            .scalar_subquery()
        )
        return case(
            # Some people are active without an invitation, such as those of the demo data.
            (membership == MembershipStatus.ACTIVE, literal(InvitationState.ACCEPTED.value)),
            else_=func.coalesce(latest, literal(InvitationState.NOT_INVITED.value)),
        )

    # --- Customers ------------------------------------------------------------------------

    def customers(self, page: Page, wanted: CustomerFilter) -> Sequence[CustomerView]:
        statement = _next_rows(
            self._customers(), page, (func.lower(CustomerAccount.name), CustomerAccount.id)
        )
        statement = statement.where(
            *_contains(page.text, CustomerAccount.name, CustomerAccount.account_ref)
        )
        if wanted.status is not None:
            statement = statement.where(CustomerAccount.status == wanted.status)
        if wanted.missing is not None:
            statement = statement.where(_customer_gap(wanted.missing))
        return [_customer(row) for row in self._session.execute(statement)]

    def customer(self, account_id: UUID) -> CustomerView:
        row = self._session.execute(
            self._customers().where(CustomerAccount.id == account_id)
        ).one_or_none()
        if row is None:
            raise NotFoundError()
        return _customer(row)

    def _customers(self) -> _Rows:
        return select(
            CustomerAccount,
            _contact_count().label("contact_count"),
            _asset_count().label("asset_count"),
        ).where(CustomerAccount.organization_id == self._organization_id)

    def contacts(self, account_id: UUID, page: Page, *, now: datetime) -> Sequence[ContactView]:
        self.customer(account_id)
        statement = (
            select(CustomerAccountMember, User, self._contact_state(now))
            .join(User, User.id == CustomerAccountMember.user_id)
            .where(
                CustomerAccountMember.organization_id == self._organization_id,
                CustomerAccountMember.customer_account_id == account_id,
            )
        )
        order = (func.lower(User.display_name), CustomerAccountMember.id)
        return [
            ContactView(
                id=member.id,
                user_id=user.id,
                name=user.display_name,
                email=user.email,
                phone=user.phone,
                status=member.status,
                invitation_status=InvitationState(state),
                can_change_status=member.status is not MembershipStatus.INVITED,
                version=member.version,
            )
            for member, user, state in self._session.execute(_next_rows(statement, page, order))
        ]

    # --- Assets ---------------------------------------------------------------------------

    def assets(self, page: Page, wanted: AssetFilter) -> Sequence[AssetView]:
        reference = func.lower(func.coalesce(Asset.external_ref, ""))
        statement = _next_rows(
            self._assets(), page, (func.lower(CustomerAccount.name), reference, Asset.id)
        )
        statement = statement.where(
            *_contains(
                page.text,
                Asset.external_ref,
                Asset.manufacturer,
                Asset.model,
                Asset.serial_number,
                Asset.site_address,
                Asset.location,
                AssetType.name,
                CustomerAccount.name,
            )
        )
        if wanted.customer_id is not None:
            statement = statement.where(Asset.customer_account_id == wanted.customer_id)
        if wanted.asset_type_id is not None:
            statement = statement.where(Asset.asset_type_id == wanted.asset_type_id)
        if wanted.region_id is not None:
            statement = statement.where(Asset.service_region_id == wanted.region_id)
        if wanted.status is not None:
            statement = statement.where(Asset.status == wanted.status)
        return [_asset(row) for row in self._session.execute(statement)]

    def asset(self, asset_id: UUID) -> AssetView:
        row = self._session.execute(self._assets().where(Asset.id == asset_id)).one_or_none()
        if row is None:
            raise NotFoundError()
        return _asset(row)

    def _assets(self) -> _Rows:
        return (
            select(Asset, CustomerAccount.name, AssetType.name, ServiceRegion.name)
            .join(CustomerAccount, CustomerAccount.id == Asset.customer_account_id)
            .join(AssetType, AssetType.id == Asset.asset_type_id)
            .outerjoin(ServiceRegion, ServiceRegion.id == Asset.service_region_id)
            .where(Asset.organization_id == self._organization_id)
        )

    # --- Setup status ---------------------------------------------------------------------

    def counts(self) -> SetupCounts:
        def count(model: type[Any], in_use: ColumnElement[bool]) -> int:
            statement = (
                select(func.count())
                .select_from(model)
                .where(model.organization_id == self._organization_id, in_use)
            )
            return self._session.scalar(statement) or 0

        return SetupCounts(
            skills=count(Skill, Skill.active.is_(True)),
            regions=count(ServiceRegion, ServiceRegion.active.is_(True)),
            asset_types=count(AssetType, AssetType.active.is_(True)),
            technicians=count(
                TechnicianProfile, TechnicianProfile.status == TechnicianStatus.ACTIVE
            ),
            customers=count(
                CustomerAccount, CustomerAccount.status == CustomerAccountStatus.ACTIVE
            ),
            contacts=count(
                CustomerAccountMember, CustomerAccountMember.status != MembershipStatus.INACTIVE
            ),
            assets=count(Asset, Asset.status == AssetStatus.ACTIVE),
        )

    def asset_type_needs(self) -> Sequence[tuple[JobSkill, ...]]:
        ids = self._session.scalars(
            select(AssetType.id).where(
                AssetType.organization_id == self._organization_id, AssetType.active
            )
        )
        needs: dict[UUID, list[JobSkill]] = {asset_type_id: [] for asset_type_id in ids}
        for link, skill in self._needed_skills(list(needs)):
            needs[link.asset_type_id].append(JobSkill(skill.id, skill.code, link.requirement))
        return [tuple(skills) for skills in needs.values()]

    def technician_warnings(self, *, now: datetime) -> Mapping[SetupWarning, int]:
        checks = self._warnings(now)
        row = self._session.execute(
            select(*(func.count().filter(check) for check in checks.values()))
            .select_from(TechnicianProfile)
            .where(
                TechnicianProfile.organization_id == self._organization_id,
                TechnicianProfile.status == TechnicianStatus.ACTIVE,
            )
        ).one()
        return dict(zip(checks, row, strict=True))

    def customer_gaps(self) -> Mapping[CustomerGap, int]:
        row = self._session.execute(
            select(*(func.count().filter(_customer_gap(gap)) for gap in CustomerGap))
            .select_from(CustomerAccount)
            .where(
                CustomerAccount.organization_id == self._organization_id,
                CustomerAccount.status == CustomerAccountStatus.ACTIVE,
            )
        ).one()
        return dict(zip(CustomerGap, row, strict=True))

    def waiting_people(self, *, now: datetime) -> Mapping[InvitationState, int]:
        technicians = self._with_people(select(self._technician_state(now).label("state"))).where(
            TechnicianProfile.status == TechnicianStatus.ACTIVE,
            OrganizationMember.status == MembershipStatus.INVITED,
        )
        contacts = (
            select(self._contact_state(now).label("state"))
            .select_from(CustomerAccountMember)
            .join(CustomerAccount, CustomerAccount.id == CustomerAccountMember.customer_account_id)
            .where(
                CustomerAccountMember.organization_id == self._organization_id,
                CustomerAccountMember.status == MembershipStatus.INVITED,
                CustomerAccount.status == CustomerAccountStatus.ACTIVE,
            )
        )
        people = union_all(technicians, contacts).subquery()
        rows = self._session.execute(select(people.c.state, func.count()).group_by(people.c.state))
        return {InvitationState(state): count for state, count in rows}


def _count(model: type[Any], *filters: ColumnElement[bool], of: type[Any]) -> ColumnElement[int]:
    """How many rows belong to the row of the outer query."""
    return select(func.count()).select_from(model).where(*filters).correlate(of).scalar_subquery()


def _has(model: type[Any], *filters: ColumnElement[bool]) -> ColumnElement[bool]:
    """Does the technician of the outer query have such a row?"""
    return exists().where(
        model.organization_id == TechnicianProfile.organization_id,
        model.technician_profile_id == TechnicianProfile.id,
        *filters,
    )


def _contact_count() -> ColumnElement[int]:
    return _count(
        CustomerAccountMember,
        CustomerAccountMember.organization_id == CustomerAccount.organization_id,
        CustomerAccountMember.customer_account_id == CustomerAccount.id,
        CustomerAccountMember.status != MembershipStatus.INACTIVE,
        of=CustomerAccount,
    )


def _asset_count() -> ColumnElement[int]:
    return _count(
        Asset,
        Asset.organization_id == CustomerAccount.organization_id,
        Asset.customer_account_id == CustomerAccount.id,
        Asset.status == AssetStatus.ACTIVE,
        of=CustomerAccount,
    )


def _customer_gap(gap: CustomerGap) -> ColumnElement[bool]:
    return (_contact_count() if gap is CustomerGap.NO_CONTACTS else _asset_count()) == 0


def _entry(row: Any) -> dict[str, Any]:
    return {
        "id": row.id,
        "code": row.code,
        "name": row.name,
        "active": row.active,
        "version": row.version,
    }


def _technician(row: Any) -> TechnicianView:
    profile, user = row[0], row[1]
    return TechnicianView(
        id=profile.id,
        user_id=user.id,
        employee_ref=profile.employee_ref,
        name=user.display_name,
        email=user.email,
        phone=user.phone,
        time_zone=profile.time_zone,
        max_active_jobs=profile.max_active_jobs,
        status=profile.status,
        invitation_status=InvitationState(row.invitation_status),
        skill_count=row.skill_count,
        region_count=row.region_count,
        warnings=[warning for warning in SetupWarning if getattr(row, warning)],
        version=profile.version,
    )


def _customer(row: Any) -> CustomerView:
    account = row[0]
    return CustomerView(
        id=account.id,
        account_ref=account.account_ref,
        name=account.name,
        contact_email=account.contact_email,
        contact_phone=account.contact_phone,
        address=account.address,
        status=account.status,
        contact_count=row.contact_count,
        asset_count=row.asset_count,
        version=account.version,
    )


def _asset(row: Any) -> AssetView:
    asset, customer_name, type_name, region_name = row
    return AssetView(
        id=asset.id,
        customer_account_id=asset.customer_account_id,
        customer_name=customer_name,
        asset_type_id=asset.asset_type_id,
        asset_type_name=type_name,
        service_region_id=asset.service_region_id,
        service_region_name=region_name,
        external_ref=asset.external_ref,
        manufacturer=asset.manufacturer,
        model=asset.model,
        serial_number=asset.serial_number,
        site_address=asset.site_address,
        location=asset.location,
        install_date=asset.install_date,
        notes=asset.notes,
        status=asset.status,
        version=asset.version,
    )
