"""Setup data through the use cases: create, change, repeat, refuse (Doc 02 §2.29)."""

from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.application.assignments.eligibility import find_eligible_technicians
from app.application.context import ActorContext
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
from app.application.setup.common import Change, Edit, SetupResult
from app.application.setup.customers import (
    AssetInput,
    ChangeContactStatus,
    ContactInput,
    CustomerAccountInput,
    UpsertAsset,
    UpsertContact,
    UpsertCustomerAccount,
)
from app.application.setup.technicians import (
    AddOwnTimeOff,
    AddTechnicianTimeOff,
    CancelOwnTimeOff,
    CancelTechnicianTimeOff,
    SetTechnicianRegions,
    SetTechnicianSkills,
    SetTechnicianWorkHours,
    TechnicianInput,
    TechnicianSkillInput,
    TimeOffInput,
    UpsertTechnician,
    save_technician,
    save_technician_regions,
    save_technician_skills,
    save_technician_work_hours,
)
from app.common.exceptions import (
    CodeInUseError,
    ConflictError,
    DuplicateResourceError,
    IdempotencyKeyReusedError,
    InvalidInputError,
    InvalidTransitionError,
    NotFoundError,
    StaleVersionError,
    TechnicianHasOpenAssignmentsError,
)
from app.common.types import ActionSource, ActorType
from app.domain.assets.enums import AssetStatus, SkillRequirement
from app.domain.organizations.enums import (
    CustomerAccountStatus,
    MembershipStatus,
    Role,
    UserStatus,
)
from app.domain.technicians.availability import Period, WorkShift
from app.domain.technicians.eligibility import (
    EligibilityResult,
    Ineligibility,
    JobRequirements,
    JobSkill,
)
from app.domain.technicians.enums import (
    Proficiency,
    TechnicianStatus,
    TimeOffKind,
    TimeOffSource,
)
from app.domain.work_orders.enums import AssignmentStatus
from app.infrastructure.database.models import (
    Asset,
    AssetType,
    AuditEvent,
    CustomerAccount,
    CustomerAccountMember,
    Organization,
    OrganizationMember,
    OutboxEvent,
    ServiceRegion,
    Skill,
    TechnicianAssignment,
    TechnicianProfile,
    TechnicianTimeOff,
    User,
    UserInvitation,
    WorkOrder,
)
from app.infrastructure.database.unit_of_work import SqlUnitOfWork, unit_of_work_factory
from tests.integration.world import World, typed_reason

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]


class Setup:
    """The use cases, called by the admin of one organization."""

    def __init__(self, session_factory: Factory, world: World) -> None:
        self.session_factory, self.world = session_factory, world
        self.admin = world.actor(Permission.SETUP_MANAGE)
        self.technician_id = world.ids[TechnicianProfile]

    def run(self, use_case: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        built = use_case(unit_of_work_factory(self.session_factory))
        return built.execute(self.admin, *args, **kwargs)

    def skill(self, code: str = "WELDING", name: str = "Welding", **edit: Any) -> SetupResult:
        result = self.run(UpsertSkill, SkillInput(code=code, name=name), Edit(**edit))
        assert isinstance(result, SetupResult)
        return result

    def technician(self, *, edit: Edit | None = None, **values: Any) -> SetupResult:
        unique = uuid4().hex
        details: dict[str, Any] = {
            "employee_ref": f"E-{unique[:8]}",
            "name": "Nadia Noor",
            "email": f"nadia-{unique}@example.test",
            **values,
        }
        result = self.run(UpsertTechnician, TechnicianInput(**details), edit or Edit())
        assert isinstance(result, SetupResult)
        return result

    def asset(self, **values: Any) -> AssetInput:
        details: dict[str, Any] = {
            "customer_account_id": self.world.ids[CustomerAccount],
            "asset_type_id": self.world.ids[AssetType],
            **values,
        }
        return AssetInput(**details)

    def rows(self, model: Any, *filters: Any) -> list[Any]:
        statement = select(model).where(
            model.organization_id == self.world.organization_id, *filters
        )
        with self.session_factory() as session:
            return list(session.scalars(statement))

    def audit(self, resource_id: UUID) -> list[AuditEvent]:
        events = self.rows(AuditEvent, AuditEvent.resource_id == resource_id)
        return sorted(events, key=lambda event: event.created_at)

    def user(self, user_id: UUID) -> User:
        with self.session_factory() as session:
            return session.get_one(User, user_id)

    def eligible(
        self, job: JobRequirements | None = None, technician_ids: list[UUID] | None = None
    ) -> EligibilityResult:
        with SqlUnitOfWork(self.session_factory, self.admin) as uow:
            return find_eligible_technicians(
                uow,
                job or JobRequirements(),
                now=datetime.now(UTC),
                technician_ids=technician_ids,
            )


@pytest.fixture
def setup(session_factory: Factory, org_a: World) -> Setup:
    return Setup(session_factory, org_a)


def _from_now(start: int, end: int) -> Period:
    now = datetime.now(UTC)
    return Period(now + timedelta(days=start), now + timedelta(days=end))


# Creating, changing, repeating


def test_a_skill_is_created_changed_and_left_alone(setup: Setup) -> None:
    created = setup.skill(" welding ")
    again = setup.skill("WELDING")
    renamed = setup.skill("WELDING", "Arc welding", expected_version=1)

    assert [r.change for r in (created, again, renamed)] == [
        Change.CREATED,
        Change.UNCHANGED,
        Change.UPDATED,
    ]
    assert created.id == again.id == renamed.id
    assert (again.version, renamed.version) == (1, 2)
    events = setup.audit(created.id)
    assert [event.action for event in events] == ["skill.created", "skill.updated"]
    assert events[1].changes == {"name": {"old": "Welding", "new": "Arc welding"}}
    assert {event.actor_id for event in events} == {setup.world.admin_id}


def test_every_catalog_works_the_same_way(setup: Setup) -> None:
    cases: tuple[tuple[Any, Any, Any], ...] = (
        (UpsertRegion, RegionInput(code="EAST", name="East"), ServiceRegion),
        (UpsertAssetType, AssetTypeInput(code="LIFT", name="Lift"), AssetType),
    )
    for use_case, value, model in cases:
        created = setup.run(use_case, value)
        assert (created.change, created.version) == (Change.CREATED, 1)
        assert setup.run(use_case, value).change is Change.UNCHANGED
        (row,) = setup.rows(model, model.code == value.code)
        assert (row.id, row.name, row.active) == (created.id, value.name, True)


def test_an_old_version_is_refused(setup: Setup) -> None:
    setup.skill()
    setup.skill(name="Arc welding")

    with pytest.raises(StaleVersionError) as error:
        setup.skill(name="Gas welding", expected_version=1)

    assert error.value.details == {"current_version": 2}


def test_a_screen_that_creates_does_not_change_an_existing_record(setup: Setup) -> None:
    setup.skill()

    with pytest.raises(CodeInUseError) as error:
        setup.skill(name="Other", create_only=True)

    assert error.value.details == {"field": "code"}


def test_a_code_never_changes(setup: Setup) -> None:
    skill = setup.skill()

    with pytest.raises(InvalidInputError):
        setup.skill("SOLDERING", record_id=skill.id)
    with pytest.raises(CodeInUseError):
        setup.skill("PUMPS", record_id=skill.id)
    with pytest.raises(InvalidInputError):
        setup.skill("not a code")


def test_organizations_use_the_same_codes_without_seeing_each_other(
    setup: Setup, session_factory: Factory, org_b: World
) -> None:
    other = Setup(session_factory, org_b)
    ours, theirs = setup.skill(), other.skill(name="Their welding")

    assert ours.id != theirs.id
    assert theirs.change is Change.CREATED
    with pytest.raises(NotFoundError):
        other.skill(record_id=ours.id)


def test_what_is_not_given_stays_as_it_is(setup: Setup) -> None:
    """A field that a screen did not send, and an empty cell of a CSV file."""
    setup.run(UpsertSkill, SkillInput(code="WELDING", name="Welding", description="With gas"))

    renamed = setup.run(UpsertSkill, SkillInput(code="WELDING", name="Arc welding"))
    (skill,) = setup.rows(Skill, Skill.code == "WELDING")
    assert (renamed.change, skill.name, skill.description) == (
        Change.UPDATED,
        "Arc welding",
        "With gas",
    )
    cleared = setup.run(UpsertSkill, SkillInput(description=None), Edit(record_id=skill.id))
    (skill,) = setup.rows(Skill, Skill.code == "WELDING")
    assert (cleared.change, skill.name, skill.description) == (Change.UPDATED, "Arc welding", None)

    # A new record still needs its name.
    with pytest.raises(InvalidInputError) as error:
        setup.run(UpsertSkill, SkillInput(code="SOLDERING"))
    assert error.value.details == {"field": "name"}


def test_several_steps_fit_into_one_transaction(setup: Setup) -> None:
    """One row of a technician file needs four of them: all or nothing."""
    technician = TechnicianInput(
        employee_ref="E-7", name="Nadia", email=f"nadia-{uuid4().hex}@example.test"
    )
    skill = TechnicianSkillInput(skill_id=setup.world.ids[Skill], proficiency=Proficiency.EXPERT)

    def add(region_id: UUID) -> None:
        with SqlUnitOfWork(setup.session_factory, setup.admin) as uow:
            added = save_technician(uow, technician)
            save_technician_skills(uow, added.id, [skill])
            save_technician_work_hours(uow, added.id, [WorkShift(1, time(8), time(17))])
            save_technician_regions(uow, added.id, [region_id])
            uow.commit()

    with pytest.raises(InvalidInputError):
        add(uuid4())
    assert len(setup.rows(TechnicianProfile)) == 1

    add(setup.world.ids[ServiceRegion])
    assert len(setup.rows(TechnicianProfile)) == 2


# Nobody reaches another organization


def test_another_organizations_records_do_not_exist(setup: Setup, org_b: World) -> None:
    ids = org_b.ids
    technician_id, account_id = ids[TechnicianProfile], ids[CustomerAccount]
    absence_id = ids[TechnicianTimeOff]
    time_off = TimeOffInput(period=_from_now(1, 2), kind=TimeOffKind.LEAVE)
    contact = ContactInput(name="X", email="x@example.test")
    foreign_asset = setup.asset(customer_account_id=account_id, external_ref="N-1")
    attempts: list[Callable[[], Any]] = [
        lambda: setup.technician(edit=Edit(record_id=technician_id)),
        lambda: setup.run(SetTechnicianSkills, technician_id, []),
        lambda: setup.run(SetTechnicianRegions, technician_id, []),
        lambda: setup.run(SetTechnicianWorkHours, technician_id, []),
        lambda: setup.run(AddTechnicianTimeOff, technician_id, time_off, idempotency_key="k"),
        lambda: setup.run(CancelTechnicianTimeOff, technician_id, absence_id),
        lambda: setup.run(CancelTechnicianTimeOff, setup.technician_id, absence_id),
        lambda: setup.run(SetAssetTypeSkills, ids[AssetType], []),
        lambda: setup.run(UpsertContact, account_id, contact),
        lambda: setup.run(
            ChangeContactStatus,
            account_id,
            org_b.customer_id,
            MembershipStatus.INACTIVE,
            expected_version=1,
            reason="x",
        ),
        lambda: setup.run(
            UpsertCustomerAccount, CustomerAccountInput(name="X"), Edit(record_id=account_id)
        ),
        lambda: setup.run(UpsertAsset, AssetInput(model="X"), Edit(record_id=ids[Asset])),
        lambda: setup.run(UpsertAsset, foreign_asset),
    ]
    for attempt in attempts:
        with pytest.raises(NotFoundError):
            attempt()


def test_links_to_another_organizations_catalogs_are_refused(setup: Setup, org_b: World) -> None:
    ids = org_b.ids
    skill = TechnicianSkillInput(skill_id=ids[Skill], proficiency=Proficiency.BASIC)
    needed = AssetTypeSkillInput(ids[Skill], SkillRequirement.REQUIRED)
    wrong_type = setup.asset(asset_type_id=ids[AssetType], external_ref="N-1")
    wrong_region = setup.asset(service_region_id=ids[ServiceRegion], external_ref="N-1")
    attempts: list[Callable[[], Any]] = [
        lambda: setup.run(SetTechnicianSkills, setup.technician_id, [skill]),
        lambda: setup.run(SetTechnicianRegions, setup.technician_id, [ids[ServiceRegion]]),
        lambda: setup.run(SetAssetTypeSkills, setup.world.ids[AssetType], [needed]),
        lambda: setup.run(UpsertAsset, wrong_type),
        lambda: setup.run(UpsertAsset, wrong_region),
    ]
    for attempt in attempts:
        with pytest.raises(InvalidInputError):
            attempt()


# Technicians


def test_a_new_technician_is_invited_but_gets_no_email(setup: Setup) -> None:
    created = setup.technician(employee_ref="E-7", phone="+92 300 1", time_zone="Asia/Karachi")

    (profile,) = setup.rows(TechnicianProfile, TechnicianProfile.id == created.id)
    (member,) = setup.rows(OrganizationMember, OrganizationMember.user_id == profile.user_id)
    person = setup.user(profile.user_id)
    assert (profile.employee_ref, profile.time_zone) == ("E-7", "Asia/Karachi")
    assert (person.display_name, person.phone) == ("Nadia Noor", "+92 300 1")
    assert person.status is UserStatus.INVITED
    assert (member.role, member.status) == ("technician", MembershipStatus.INVITED)
    assert not setup.rows(UserInvitation, UserInvitation.user_id == profile.user_id)
    # Not eligible before the first sign-in.
    (assessment,) = setup.eligible(technician_ids=[created.id]).not_eligible
    assert Ineligibility.ACCOUNT_NOT_ACTIVE in assessment.reasons


def test_an_invited_technician_can_be_corrected_but_not_the_email(setup: Setup) -> None:
    email = f"nadia-{uuid4().hex}@example.test"
    created = setup.technician(employee_ref="E-7", email=email)
    corrected = setup.technician(employee_ref="E-7", email=email, name="Nadia N.")

    (profile,) = setup.rows(TechnicianProfile, TechnicianProfile.id == created.id)
    assert corrected.change is Change.UPDATED
    assert setup.user(profile.user_id).display_name == "Nadia N."
    (event,) = setup.audit(profile.user_id)
    assert event.changes == {"fields": ["display_name"]}
    with pytest.raises(ConflictError) as error:
        setup.technician(employee_ref="E-7", email="new@example.test")
    assert error.value.code == "EMAIL_CANNOT_CHANGE"


def test_details_of_someone_who_signs_in_are_kept(setup: Setup) -> None:
    person = setup.user(setup.world.technician_user_id)

    result = setup.technician(
        edit=Edit(record_id=setup.technician_id),
        employee_ref="E-1",
        email=person.email,
        name="Another Name",
        max_active_jobs=4,
    )

    assert (result.change, result.warnings) == (Change.UPDATED, ("person_details_kept",))
    assert setup.user(person.id).display_name == person.display_name
    (profile,) = setup.rows(TechnicianProfile)
    assert (profile.employee_ref, profile.max_active_jobs) == ("E-1", 4)


def test_details_of_someone_another_organization_knows_are_kept(
    setup: Setup, session_factory: Factory, org_b: World
) -> None:
    """Two organizations added the same person. Neither can rename them for the other."""
    email = f"shared-{uuid4().hex}@example.test"
    other = Setup(session_factory, org_b)
    setup.technician(employee_ref="E-7", email=email, name="First Name")

    second = other.technician(employee_ref="E-7", email=email, name="Second Name")
    again = other.technician(employee_ref="E-7", email=email, name="Second Name")

    assert (second.change, second.warnings) == (Change.CREATED, ())
    assert (again.change, again.warnings) == (Change.UNCHANGED, ("person_details_kept",))
    with session_factory() as session:
        user = session.scalars(select(User).where(User.email == email)).one()
    assert user.display_name == "First Name"


def test_an_admin_and_an_existing_technician_cannot_become_technicians(setup: Setup) -> None:
    admin = setup.user(setup.world.admin_id).email
    technician = setup.user(setup.world.technician_user_id).email

    with pytest.raises(ConflictError) as error:
        setup.technician(email=admin)
    assert error.value.code == "PERSON_IS_ADMIN"
    with pytest.raises(DuplicateResourceError):
        setup.technician(email=technician)


@pytest.mark.parametrize(
    "values",
    [
        {"email": "nobody"},
        {"name": " "},
        {"employee_ref": " "},
        {"time_zone": "Mars/Base"},
        {"max_active_jobs": 0},
    ],
)
def test_bad_technician_details_are_refused(setup: Setup, values: dict[str, Any]) -> None:
    with pytest.raises(InvalidInputError):
        setup.technician(**values)
    assert len(setup.rows(TechnicianProfile)) == 1


def test_a_failed_step_leaves_nothing_behind(setup: Setup, monkeypatch: pytest.MonkeyPatch) -> None:
    """The person, the membership, the profile, and the audit event: all of them or none."""

    def fail(*args: object, **kwargs: object) -> None:
        raise RuntimeError("the audit log failed")

    email = f"nadia-{uuid4().hex}@example.test"
    audit_events = len(setup.rows(AuditEvent))
    monkeypatch.setattr("app.infrastructure.repositories.reliability.SqlAuditLog.record", fail)

    with pytest.raises(RuntimeError):
        setup.technician(email=email)

    with setup.session_factory() as session:
        found = select(func.count()).select_from(User).where(User.email == email)
        assert session.scalar(found) == 0
    assert len(setup.rows(TechnicianProfile)) == 1
    assert len(setup.rows(OrganizationMember)) == 2
    assert len(setup.rows(AuditEvent)) == audit_events


def test_lists_of_a_technician_are_replaced_and_raise_the_version(setup: Setup) -> None:
    welding = setup.skill().id
    east = setup.run(UpsertRegion, RegionInput(code="EAST", name="East")).id
    until = date(2030, 1, 1)
    skill = TechnicianSkillInput(
        skill_id=welding, proficiency=Proficiency.EXPERT, valid_until=until
    )
    hours = [WorkShift(1, time(22), time(0)), WorkShift(2, time(0), time(6))]

    changes: tuple[tuple[Any, Any], ...] = (
        (SetTechnicianSkills, [skill]),
        (SetTechnicianRegions, [east]),
        (SetTechnicianWorkHours, hours),
    )
    for version, (use_case, value) in enumerate(changes, start=1):
        changed = setup.run(use_case, setup.technician_id, value, expected_version=version)
        assert (changed.change, changed.version) == (Change.UPDATED, version + 1)
        repeated = setup.run(use_case, setup.technician_id, value)
        assert (repeated.change, repeated.version) == (Change.UNCHANGED, version + 1)
        with pytest.raises(StaleVersionError):
            setup.run(use_case, setup.technician_id, [], expected_version=version)

    with SqlUnitOfWork(setup.session_factory, setup.admin) as uow:
        (facts,) = uow.technicians.facts(now=datetime.now(UTC))
    assert [(s.code, s.proficiency, s.valid_until) for s in facts.skills] == [
        ("WELDING", Proficiency.EXPERT, until)
    ]
    assert facts.region_ids == {east}
    assert list(facts.shifts) == hours
    events = setup.audit(setup.technician_id)
    assert [event.action for event in events] == [
        "technician.skills_changed",
        "technician.regions_changed",
        "technician.work_hours_changed",
    ]
    assert events[1].changes == {"old": ["NORTH"], "new": ["EAST"]}
    assert events[2].changes is not None
    assert events[2].changes["new"] == ["1 22:00-00:00", "2 00:00-06:00"]


def test_a_switched_off_skill_stays_where_it_is_but_cannot_be_added(setup: Setup) -> None:
    setup.run(UpsertSkill, SkillInput(code="PUMPS", name="Pumps", active=False))
    pumps = TechnicianSkillInput(skill_id=setup.world.ids[Skill], proficiency=Proficiency.EXPERT)

    assert setup.run(SetTechnicianSkills, setup.technician_id, [pumps]).change is Change.UPDATED
    other = setup.technician()
    with pytest.raises(InvalidInputError):
        setup.run(SetTechnicianSkills, other.id, [pumps])
    with pytest.raises(InvalidInputError):
        setup.run(SetTechnicianSkills, setup.technician_id, [pumps, pumps])


def _set_assignment(setup: Setup, status: AssignmentStatus) -> None:
    with setup.session_factory.begin() as session:
        session.execute(
            update(TechnicianAssignment)
            .where(TechnicianAssignment.organization_id == setup.world.organization_id)
            .values(status=status)
        )


def test_a_technician_with_open_work_cannot_be_switched_off(setup: Setup) -> None:
    def switch(status: TechnicianStatus, reason: str | None = None) -> SetupResult:
        edit = Edit(record_id=setup.technician_id, reason=reason)
        result = setup.run(UpsertTechnician, TechnicianInput(status=status), edit)
        assert isinstance(result, SetupResult)
        return result

    _set_assignment(setup, AssignmentStatus.ACTIVE)
    with pytest.raises(TechnicianHasOpenAssignmentsError) as error:
        switch(TechnicianStatus.INACTIVE)
    (work_order,) = setup.rows(WorkOrder)
    assert error.value.details == {"work_orders": [work_order.reference]}

    _set_assignment(setup, AssignmentStatus.COMPLETED)
    off = switch(TechnicianStatus.INACTIVE, "Left the team")
    again = switch(TechnicianStatus.INACTIVE)
    (assessment,) = setup.eligible().not_eligible
    on = switch(TechnicianStatus.ACTIVE)

    assert [r.change for r in (off, again, on)] == [
        Change.UPDATED,
        Change.UNCHANGED,
        Change.UPDATED,
    ]
    assert assessment.reasons == (Ineligibility.TECHNICIAN_INACTIVE,)
    # Signing in is a separate matter.
    (member,) = setup.rows(
        OrganizationMember, OrganizationMember.user_id == setup.world.technician_user_id
    )
    assert member.status is MembershipStatus.ACTIVE
    entries = setup.audit(setup.technician_id)
    assert [(e.action, typed_reason(setup.session_factory, e)) for e in entries] == [
        ("technician.deactivated", "Left the team"),
        ("technician.reactivated", None),
    ]


# Time off


def _technician(world: World) -> ActorContext:
    return ActorContext(
        actor_type=ActorType.USER,
        user_id=world.technician_user_id,
        organization_id=world.organization_id,
        source=ActionSource.API,
        roles=frozenset({Role.TECHNICIAN}),
        permissions=frozenset({Permission.AVAILABILITY_UPDATE_OWN}),
    )


def test_time_off_is_added_once_and_cancelled_but_never_deleted(setup: Setup) -> None:
    time_off = TimeOffInput(period=_from_now(-1, 3), kind=TimeOffKind.SICK, note="Flu")
    other = TimeOffInput(period=_from_now(5, 6), kind=TimeOffKind.SICK)

    def add(value: TimeOffInput) -> UUID:
        added = setup.run(
            AddTechnicianTimeOff, setup.technician_id, value, idempotency_key="sick-1"
        )
        assert isinstance(added, UUID)
        return added

    first = add(time_off)
    assert add(time_off) == first
    (assessment,) = setup.eligible().not_eligible
    assert assessment.reasons == (Ineligibility.ON_TIME_OFF,)
    with pytest.raises(IdempotencyKeyReusedError):
        add(other)

    setup.run(CancelTechnicianTimeOff, setup.technician_id, first)
    setup.run(CancelTechnicianTimeOff, setup.technician_id, first)

    assert len(setup.eligible().eligible) == 1
    (row,) = setup.rows(TechnicianTimeOff, TechnicianTimeOff.id == first)
    assert row.cancelled_at is not None
    assert (row.source, row.created_by_user_id) == (TimeOffSource.ADMIN, setup.world.admin_id)
    events = setup.audit(setup.technician_id)
    assert [e.action for e in events] == [
        "technician.time_off_added",
        "technician.time_off_cancelled",
    ]
    assert "Flu" not in str(events[0].changes)


def test_time_off_that_is_over_cannot_be_cancelled(setup: Setup) -> None:
    with pytest.raises(InvalidTransitionError):
        setup.run(CancelTechnicianTimeOff, setup.technician_id, setup.world.ids[TechnicianTimeOff])


def test_technicians_manage_only_their_own_time_off(setup: Setup) -> None:
    time_off = TimeOffInput(period=_from_now(1, 2), kind=TimeOffKind.LEAVE)
    colleague = setup.technician().id
    theirs = setup.run(AddTechnicianTimeOff, colleague, time_off, idempotency_key="k")
    open_unit_of_work = unit_of_work_factory(setup.session_factory)
    technician = _technician(setup.world)

    own = AddOwnTimeOff(open_unit_of_work).execute(technician, time_off, idempotency_key="k")

    (row,) = setup.rows(TechnicianTimeOff, TechnicianTimeOff.id == own)
    assert row.technician_profile_id == setup.technician_id
    assert row.source is TimeOffSource.TECHNICIAN
    with pytest.raises(NotFoundError):
        CancelOwnTimeOff(open_unit_of_work).execute(technician, theirs)
    CancelOwnTimeOff(open_unit_of_work).execute(technician, own)
    (row,) = setup.rows(TechnicianTimeOff, TechnicianTimeOff.id == own)
    assert row.cancelled_at is not None


def test_someone_without_a_technician_profile_has_no_own_time_off(setup: Setup) -> None:
    admin = setup.world.actor(Permission.AVAILABILITY_UPDATE_OWN)
    time_off = TimeOffInput(period=_from_now(1, 2), kind=TimeOffKind.LEAVE)

    with pytest.raises(NotFoundError):
        AddOwnTimeOff(unit_of_work_factory(setup.session_factory)).execute(
            admin, time_off, idempotency_key="k"
        )


# Customers, contacts, assets


def test_a_customer_account_is_managed_and_private_fields_stay_out_of_the_audit(
    setup: Setup,
) -> None:
    first = CustomerAccountInput(account_ref="C-1", name="Acme", address="1 Secret Street")
    second = CustomerAccountInput(account_ref="C-1", name="Acme Ltd", address="2 Secret Street")

    created = setup.run(UpsertCustomerAccount, first)
    changed = setup.run(UpsertCustomerAccount, second)
    off, on = (
        setup.run(
            UpsertCustomerAccount, CustomerAccountInput(status=status), Edit(record_id=created.id)
        )
        for status in (CustomerAccountStatus.INACTIVE, CustomerAccountStatus.ACTIVE)
    )

    assert (created.change, changed.change, off.change, on.version) == (
        Change.CREATED,
        Change.UPDATED,
        Change.UPDATED,
        4,
    )
    events = setup.audit(created.id)
    assert [event.action for event in events] == [
        "customer_account.created",
        "customer_account.updated",
        "customer_account.deactivated",
        "customer_account.reactivated",
    ]
    assert events[1].changes == {
        "address": "changed",
        "name": "changed",
    }
    assert not any("Secret" in str(event.changes) for event in events)
    # A customer can be one person, and nobody can delete an entry.
    assert not any("Acme" in str(event.changes) for event in events)


def test_a_contact_is_added_once_and_can_be_switched_off(setup: Setup) -> None:
    account_id = setup.world.ids[CustomerAccount]
    contact = ContactInput(name="Omar", email=f"omar-{uuid4().hex}@example.test")

    def change(user_id: UUID, status: MembershipStatus) -> Any:
        return setup.run(
            ChangeContactStatus,
            account_id,
            user_id,
            status,
            expected_version=1,
            reason="Left the company",
        )

    added = setup.run(UpsertContact, account_id, contact)
    again = setup.run(UpsertContact, account_id, contact)

    assert (added.change, again.change) == (Change.CREATED, Change.UNCHANGED)
    (member,) = setup.rows(CustomerAccountMember, CustomerAccountMember.user_id == added.id)
    assert member.status is MembershipStatus.INVITED
    # Only the person can finish an invitation.
    with pytest.raises(InvalidTransitionError):
        change(added.id, MembershipStatus.ACTIVE)
    assert change(setup.world.customer_id, MembershipStatus.INACTIVE).version == 2
    with pytest.raises(StaleVersionError):
        change(setup.world.customer_id, MembershipStatus.ACTIVE)
    assert [event.action for event in setup.audit(account_id)] == [
        "customer_account.contact_added",
        "customer_account.contact_status_changed",
    ]


def test_assets_are_found_by_reference_or_protected_by_a_key(setup: Setup) -> None:
    with pytest.raises(InvalidInputError):
        setup.run(UpsertAsset, setup.asset(model="X"))

    by_ref = setup.run(UpsertAsset, setup.asset(external_ref="A-1", model="X"))
    changed = setup.run(UpsertAsset, setup.asset(external_ref="A-1", model="Y"))
    one = setup.run(UpsertAsset, setup.asset(model="X"), idempotency_key="one")
    same = setup.run(UpsertAsset, setup.asset(model="X"), idempotency_key="one")
    two = setup.run(UpsertAsset, setup.asset(model="X"), idempotency_key="two")

    assert (by_ref.id, changed.change) == (changed.id, Change.UPDATED)
    assert one == same
    assert two.id != one.id


def test_the_same_serial_number_is_a_warning(setup: Setup) -> None:
    machine = {"manufacturer": "Flow", "serial_number": "S-1"}
    first = setup.run(UpsertAsset, setup.asset(external_ref="A-1", **machine))
    second = setup.run(UpsertAsset, setup.asset(external_ref="A-2", **machine))

    assert (first.warnings, second.warnings) == ((), ("duplicate_serial_number",))


def test_an_asset_stays_with_its_customer_and_can_be_retired(setup: Setup) -> None:
    other = setup.run(UpsertCustomerAccount, CustomerAccountInput(account_ref="C-9", name="Other"))
    asset_id = setup.world.ids[Asset]
    moved = setup.asset(customer_account_id=other.id, external_ref="PUMP-1")

    with pytest.raises(InvalidInputError):
        setup.run(UpsertAsset, moved, Edit(record_id=asset_id))
    for status in (AssetStatus.RETIRED, AssetStatus.ACTIVE):
        edit = Edit(record_id=asset_id, reason="Found again")
        changed = setup.run(UpsertAsset, AssetInput(status=status), edit)
        (asset,) = setup.rows(Asset, Asset.id == asset_id)
        assert (changed.change, asset.status) == (Change.UPDATED, status)
    # Nothing else was touched.
    assert (asset.model, asset.external_ref) == ("X1", "PUMP-1")
    assert [event.action for event in setup.audit(asset_id)] == [
        "asset.retired",
        "asset.reactivated",
    ]


def test_the_skills_of_an_asset_type_are_replaced(setup: Setup) -> None:
    asset_type = setup.world.ids[AssetType]
    wanted = [
        AssetTypeSkillInput(setup.world.ids[Skill], SkillRequirement.PREFERRED),
        AssetTypeSkillInput(setup.skill().id, SkillRequirement.REQUIRED),
    ]

    changed = setup.run(SetAssetTypeSkills, asset_type, wanted, expected_version=1)
    again = setup.run(SetAssetTypeSkills, asset_type, wanted)

    assert (changed.version, again.change) == (2, Change.UNCHANGED)
    (event,) = setup.audit(asset_type)
    assert event.changes == {
        "old": {"PUMPS": "required"},
        "new": {"PUMPS": "preferred", "WELDING": "required"},
    }


def test_setup_changes_write_no_outbox_event(setup: Setup) -> None:
    """Nothing reacts to them (Doc 08 §6)."""
    before = len(setup.rows(OutboxEvent))
    setup.skill()
    setup.technician()
    assert len(setup.rows(OutboxEvent)) == before


# The facts behind eligibility


def test_eligibility_reads_the_real_data_of_one_organization(setup: Setup, org_b: World) -> None:
    job = JobRequirements(
        skills=(JobSkill(setup.world.ids[Skill], "PUMPS", SkillRequirement.REQUIRED),),
        region_id=setup.world.ids[ServiceRegion],
    )
    _set_assignment(setup, AssignmentStatus.ACTIVE)

    result = setup.eligible(job)

    (assessment,) = result.eligible
    assert assessment.technician_id == setup.technician_id
    assert [skill.code for skill in assessment.matched_skills] == ["PUMPS"]
    assert assessment.open_jobs == 1
    assert not result.not_eligible
    foreign = setup.eligible(job, technician_ids=[org_b.ids[TechnicianProfile]])
    assert not foreign.eligible
    assert not foreign.not_eligible


@pytest.mark.parametrize("status", AssignmentStatus)
def test_only_open_assignments_count_for_the_cap(setup: Setup, status: AssignmentStatus) -> None:
    person = setup.user(setup.world.technician_user_id)
    setup.technician(
        edit=Edit(record_id=setup.technician_id),
        email=person.email,
        name=person.display_name,
        max_active_jobs=1,
    )
    _set_assignment(setup, status)

    result = setup.eligible()

    if status in (AssignmentStatus.APPROVED, AssignmentStatus.ACTIVE):
        (assessment,) = result.not_eligible
        assert assessment.reasons == (Ineligibility.JOB_CAP_REACHED,)
    else:
        assert len(result.eligible) == 1


def test_the_organizations_cap_is_used_when_the_technician_has_none(setup: Setup) -> None:
    _set_assignment(setup, AssignmentStatus.ACTIVE)
    with setup.session_factory.begin() as session:
        organization = session.get_one(Organization, setup.world.organization_id)
        organization.settings = {"default_max_active_jobs": 1}

    (assessment,) = setup.eligible().not_eligible

    assert assessment.reasons == (Ineligibility.JOB_CAP_REACHED,)


@pytest.mark.parametrize("what", ["membership", "person"])
def test_someone_who_cannot_sign_in_is_not_eligible(setup: Setup, what: str) -> None:
    user_id = setup.world.technician_user_id
    with setup.session_factory.begin() as session:
        if what == "person":
            session.get_one(User, user_id).status = UserStatus.DISABLED
        else:
            session.execute(
                update(OrganizationMember)
                .where(OrganizationMember.user_id == user_id)
                .values(status=MembershipStatus.INACTIVE)
            )

    (assessment,) = setup.eligible().not_eligible

    assert assessment.reasons == (Ineligibility.ACCOUNT_NOT_ACTIVE,)
