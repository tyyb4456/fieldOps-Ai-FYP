from datetime import date, datetime, time
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from fastapi import UploadFile
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from app.application.imports.manage import ImportView
from app.application.invitations.manage import MAX_INVITED_TOGETHER
from app.application.invitations.views import InvitationView
from app.application.setup.common import Change, SetupResult
from app.application.setup.views import TechnicianDetails, TimeOffList
from app.domain.assets.enums import AssetStatus, SkillRequirement
from app.domain.organizations.enums import (
    CustomerAccountStatus,
    InvitationAction,
    InvitationProblem,
    InviteOutcome,
    MembershipStatus,
    Role,
)
from app.domain.setup.enums import InvitationState, SetupWarning
from app.domain.setup.imports import (
    ImportAction,
    ImportProblem,
    ImportStatus,
    ImportType,
    RowAction,
)
from app.domain.setup.readiness import IssueCode, IssueSeverity, SetupScreen
from app.domain.technicians.availability import WorkShift
from app.domain.technicians.enums import (
    Proficiency,
    TechnicianStatus,
    TimeOffKind,
    TimeOffSource,
)

ExpectedVersion = Annotated[int, Field(ge=1, description="The version that the person saw.")]
# More rows than any real list has. The use cases check the rest.
MAX_LINKS = 200
MAX_SHIFTS = 50


class _Body(BaseModel):
    """Unknown fields are refused, so nobody can believe that a sent organization or actor
    had an effect."""

    model_config = ConfigDict(extra="forbid")


class _Values(_Body):
    """A field that is not sent stays as it is. Sending null clears it, where that is possible."""

    @field_validator("active", "status", "asset_type_id", mode="before", check_fields=False)
    @classmethod
    def _cannot_be_cleared(cls, value: object) -> object:
        if value is None:
            raise ValueError("leave it out to keep it, null is not possible")
        return value

    def given(self) -> dict[str, Any]:
        """What was sent, named as in the input of the use case."""
        about_the_request = {"expected_version", "reason"}
        return {name: getattr(self, name) for name in self.model_fields_set - about_the_request}


class _Change(_Values):
    expected_version: ExpectedVersion


class _ChangeWithReason(_Change):
    reason: str | None = Field(
        default=None, description="Saved in the audit log when the status changes."
    )


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class SetupSaved(_Out):
    """The answer to every change. ``unchanged`` means that everything was like this already."""

    id: UUID = Field(description="The changed record. For a contact: the ID of the person.")
    version: int
    change: Change
    warnings: list[Literal["duplicate_serial_number", "person_details_kept"]] = Field(
        description="Problems that did not stop the change."
    )

    @classmethod
    def of(cls, result: SetupResult) -> Self:
        return cls.model_validate(result)


# --- Catalogs -----------------------------------------------------------------------------


class RegionCreate(_Values):
    code: str = Field(description="2 to 40 letters, digits, `_` or `-`. It never changes.")
    name: str
    active: bool | None = None


class RegionUpdate(_Change):
    name: str | None = None
    active: bool | None = None


class SkillCreate(RegionCreate):
    description: str | None = None


class SkillUpdate(RegionUpdate):
    description: str | None = None


class AssetTypeCreate(RegionCreate):
    pass


class AssetTypeUpdate(RegionUpdate):
    pass


class NamedEntryOut(_Out):
    id: UUID
    code: str
    name: str


class RegionOut(NamedEntryOut):
    active: bool
    version: int


class RegionPage(BaseModel):
    items: list[RegionOut]
    next_cursor: str | None


class SkillOut(RegionOut):
    description: str | None


class SkillPage(BaseModel):
    items: list[SkillOut]
    next_cursor: str | None


class NeededSkillOut(NamedEntryOut):
    requirement: SkillRequirement


class AssetTypeOut(RegionOut):
    skills: list[NeededSkillOut]


class AssetTypePage(BaseModel):
    items: list[AssetTypeOut]
    next_cursor: str | None


class AssetTypeSkill(_Body):
    skill_id: UUID
    requirement: SkillRequirement


class AssetTypeSkillsUpdate(_Body):
    skills: list[AssetTypeSkill] = Field(max_length=MAX_LINKS, description="The whole list.")
    expected_version: ExpectedVersion


# --- Technicians --------------------------------------------------------------------------


class TechnicianCreate(_Values):
    employee_ref: str
    name: str
    email: str
    phone: str | None = None
    time_zone: str | None = Field(
        default=None, description="Such as Asia/Karachi. Null: the one of the organization."
    )
    max_active_jobs: int | None = Field(
        default=None, description="Null: the limit of the organization, if there is one."
    )


class TechnicianUpdate(_ChangeWithReason):
    employee_ref: str | None = None
    name: str | None = None
    phone: str | None = None
    time_zone: str | None = None
    max_active_jobs: int | None = None
    status: TechnicianStatus | None = Field(
        default=None, description="Inactive: no new jobs. The person can still sign in."
    )


class InvitationOut(_Out):
    """One person in one place: as admin, as technician, or as contact of one customer."""

    id: UUID = Field(description="Only for the list. Actions use `invitation_id`.")
    user_id: UUID
    name: str
    email: str
    role: Role
    technician_id: UUID | None
    customer_account_id: UUID | None
    customer_name: str | None
    status: InvitationState
    invitation_id: UUID | None = Field(description="The latest one. Null: never invited.")
    sent_at: datetime | None
    expires_at: datetime | None
    problem: InvitationProblem | None = Field(description="Why it failed.")
    allowed_actions: list[InvitationAction] = Field(
        description="What the signed-in person can do now."
    )

    @classmethod
    def of(cls, view: InvitationView) -> Self:
        access = view.access
        return cls(
            id=access.id,
            user_id=access.user_id,
            name=access.name,
            email=access.email,
            role=access.role,
            technician_id=access.technician_id,
            customer_account_id=access.customer_account_id,
            customer_name=access.customer_name,
            status=access.status,
            invitation_id=access.invitation_id,
            sent_at=access.sent_at,
            expires_at=access.expires_at,
            problem=view.problem,
            allowed_actions=list(view.allowed_actions),
        )


class InvitationPage(BaseModel):
    items: list[InvitationOut]
    next_cursor: str | None


class InviteBody(_Body):
    user_ids: list[UUID] = Field(min_length=1, max_length=MAX_INVITED_TOGETHER)


class InviteResult(BaseModel):
    user_id: UUID
    outcome: InviteOutcome


class InviteResults(BaseModel):
    results: list[InviteResult] = Field(description="One for each person, in the same order.")


class InvitationSaved(BaseModel):
    invitation_id: UUID


class TechnicianOut(_Out):
    id: UUID
    user_id: UUID
    employee_ref: str | None
    name: str
    email: str
    phone: str | None
    time_zone: str | None = Field(description="Null: the one of the organization.")
    max_active_jobs: int | None = Field(description="Null: the limit of the organization.")
    status: TechnicianStatus
    invitation_status: InvitationState
    skill_count: int
    region_count: int
    warnings: list[SetupWarning]
    version: int


class TechnicianPage(BaseModel):
    items: list[TechnicianOut]
    next_cursor: str | None


class TechnicianSkillOut(NamedEntryOut):
    proficiency: Proficiency
    valid_until: date | None = Field(description="The last day on which the skill counts.")


class WorkHours(_Body):
    weekday: int = Field(ge=1, le=7, description="1 is Monday, 7 is Sunday.")
    start_time: time = Field(description="On the technician's own clock, without a time zone.")
    end_time: time = Field(description="00:00 means midnight at the end of the day.")

    def to_shift(self) -> WorkShift:
        return WorkShift(self.weekday, self.start_time, self.end_time)


class TechnicianDetailsOut(TechnicianOut):
    skills: list[TechnicianSkillOut]
    regions: list[NamedEntryOut]
    work_hours: list[WorkHours]
    effective_time_zone: str = Field(
        description="Their own time zone, or the one of the organization."
    )
    open_work_orders: list[str] = Field(
        description="While there are any, the technician cannot be switched off."
    )
    can_edit_person: bool = Field(
        description="Name and phone belong to the person once they have signed in."
    )
    invitation: InvitationOut | None

    @classmethod
    def of(cls, details: TechnicianDetails) -> Self:
        summary = TechnicianOut.model_validate(details.technician)
        return cls(
            **summary.model_dump(),
            skills=[TechnicianSkillOut.model_validate(skill) for skill in details.skills],
            regions=[NamedEntryOut.model_validate(region) for region in details.regions],
            work_hours=[
                WorkHours(weekday=shift.weekday, start_time=shift.start, end_time=shift.end)
                for shift in details.work_hours
            ],
            effective_time_zone=details.effective_time_zone,
            open_work_orders=list(details.open_work_orders),
            can_edit_person=details.can_edit_person,
            invitation=None if details.invitation is None else InvitationOut.of(details.invitation),
        )


class TechnicianSkill(_Body):
    skill_id: UUID
    proficiency: Proficiency
    valid_until: date | None = None


class TechnicianSkillsUpdate(_Body):
    skills: list[TechnicianSkill] = Field(max_length=MAX_LINKS, description="The whole list.")
    expected_version: ExpectedVersion


class TechnicianRegion(_Body):
    region_id: UUID


class TechnicianRegionsUpdate(_Body):
    regions: list[TechnicianRegion] = Field(max_length=MAX_LINKS, description="The whole list.")
    expected_version: ExpectedVersion


class TechnicianWorkHoursUpdate(_Body):
    work_hours: list[WorkHours] = Field(
        max_length=MAX_SHIFTS,
        description="The whole week. A night shift is two rows: until 00:00, and from 00:00.",
    )
    expected_version: ExpectedVersion


class TimeOffCreate(_Body):
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    kind: TimeOffKind
    note: str | None = Field(default=None, description="Customers never see it.")


class TimeOffCreated(BaseModel):
    id: UUID


class TimeOffOut(BaseModel):
    id: UUID
    starts_at: datetime
    ends_at: datetime
    kind: TimeOffKind
    note: str | None
    source: TimeOffSource
    cancelled_at: datetime | None
    can_cancel: bool


class TimeOffPage(BaseModel):
    time_zone: str = Field(description="The technician's own clock, for showing the times.")
    items: list[TimeOffOut]
    next_cursor: str | None

    @classmethod
    def of(cls, found: TimeOffList, *, next_cursor: str | None, limit: int) -> Self:
        return cls(
            time_zone=found.time_zone,
            items=[
                TimeOffOut(
                    id=entry.id,
                    starts_at=entry.period.start,
                    ends_at=entry.period.end,
                    kind=entry.kind,
                    note=entry.note,
                    source=entry.source,
                    cancelled_at=entry.cancelled_at,
                    can_cancel=entry.can_cancel,
                )
                for entry in found.entries[:limit]
            ],
            next_cursor=next_cursor,
        )


class AvailabilityOut(_Out):
    technician_id: UUID
    name: str
    time_zone: str
    on_shift_now: bool = Field(description="Inside their work hours, and not on time off.")
    time_off_now: bool
    next_available_start: datetime | None = Field(
        description="When they work next. Null: not within the next weeks."
    )
    open_jobs: int
    max_active_jobs: int | None = Field(description="Null: no limit.")


class AvailabilityPage(BaseModel):
    items: list[AvailabilityOut]
    next_cursor: str | None


# --- Customers and assets -----------------------------------------------------------------


class CustomerCreate(_Values):
    account_ref: str
    name: str
    contact_email: str | None = None
    contact_phone: str | None = None
    address: str | None = None


class CustomerUpdate(_ChangeWithReason):
    account_ref: str | None = None
    name: str | None = None
    contact_email: str | None = None
    contact_phone: str | None = None
    address: str | None = None
    status: CustomerAccountStatus | None = Field(
        default=None, description="Inactive: no new complaints. Open ones continue."
    )


class CustomerOut(_Out):
    id: UUID
    account_ref: str | None
    name: str
    contact_email: str | None
    contact_phone: str | None
    address: str | None
    status: CustomerAccountStatus
    contact_count: int
    asset_count: int
    version: int


class CustomerPage(BaseModel):
    items: list[CustomerOut]
    next_cursor: str | None


class ContactCreate(_Values):
    name: str
    email: str
    phone: str | None = None


class ContactUpdate(_Body):
    status: Literal[MembershipStatus.ACTIVE, MembershipStatus.INACTIVE]
    reason: str = Field(description="Saved in the audit log.")
    expected_version: ExpectedVersion


class ContactOut(_Out):
    user_id: UUID
    name: str
    email: str
    phone: str | None
    status: MembershipStatus
    invitation_status: InvitationState
    can_change_status: bool = Field(
        description="Not before the person has accepted the invitation."
    )
    version: int
    invitation: InvitationOut | None

    @field_validator("invitation", mode="before")
    @classmethod
    def _describe(cls, value: object) -> object:
        return InvitationOut.of(value) if isinstance(value, InvitationView) else value


class ContactPage(BaseModel):
    items: list[ContactOut]
    next_cursor: str | None


class AssetCreate(_Values):
    customer_account_id: UUID
    asset_type_id: UUID
    service_region_id: UUID | None = None
    external_ref: str | None = Field(default=None, description="Unique, if there is one.")
    manufacturer: str | None = None
    model: str | None = None
    serial_number: str | None = None
    site_address: str | None = None
    location: str | None = None
    install_date: date | None = None
    notes: str | None = None


class AssetUpdate(_ChangeWithReason):
    """The customer is missing: moving an asset would show its complaints to somebody else."""

    asset_type_id: UUID | None = None
    service_region_id: UUID | None = None
    external_ref: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    serial_number: str | None = None
    site_address: str | None = None
    location: str | None = None
    install_date: date | None = None
    notes: str | None = None
    status: AssetStatus | None = Field(
        default=None, description="Retired: no new complaints. The history stays."
    )


class AssetOut(_Out):
    id: UUID
    customer_account_id: UUID
    customer_name: str
    asset_type_id: UUID
    asset_type_name: str
    service_region_id: UUID | None
    service_region_name: str | None
    external_ref: str | None
    manufacturer: str | None
    model: str | None
    serial_number: str | None
    site_address: str | None
    location: str | None
    install_date: date | None
    notes: str | None
    status: AssetStatus
    version: int


class AssetPage(BaseModel):
    items: list[AssetOut]
    next_cursor: str | None


# --- CSV imports --------------------------------------------------------------------------


class ImportForm(_Body):
    """A form, because it carries a file."""

    type: ImportType
    file: UploadFile = Field(description="UTF-8, separated by commas, up to 5 MB and 5,000 rows.")


class ImportCommit(_Body):
    expected_version: ExpectedVersion


class ImportSaved(BaseModel):
    import_id: UUID


class ImportCountsOut(_Out):
    total: int = Field(description="Rows in the file. The others count what was checked so far.")
    create: int
    update: int
    unchanged: int
    warning: int = Field(description="Rows with a warning. They are in one of the others too.")
    error: int
    applied: int = Field(description="Created and updated rows that are saved already.")


class ImportOut(BaseModel):
    id: UUID
    type: ImportType
    status: ImportStatus
    file_name: str
    counts: ImportCountsOut
    problem: ImportProblem | None = Field(description="Why the import failed as a whole.")
    created_by: str
    created_at: datetime
    expires_at: datetime | None = Field(description="Until when it can be confirmed.")
    ended_at: datetime | None
    has_rows: bool = Field(description="False: the rows were deleted after some time.")
    allowed_actions: list[ImportAction]
    version: int

    @classmethod
    def of(cls, view: ImportView) -> Self:
        record = view.record
        return cls(
            id=record.id,
            type=record.type,
            status=view.state,
            file_name=record.file_name,
            counts=ImportCountsOut.model_validate(record.counts),
            problem=record.problem,
            created_by=record.created_by,
            created_at=record.created_at,
            expires_at=record.expires_at,
            ended_at=record.ended_at,
            has_rows=record.purged_at is None,
            allowed_actions=list(view.actions),
            version=record.version,
        )


class ImportPage(BaseModel):
    items: list[ImportOut]
    next_cursor: str | None


class RowProblemOut(_Out):
    code: str
    column: str | None = Field(description="Null: it is about the whole row.")
    message: str


class ImportRowOut(_Out):
    id: UUID
    number: int = Field(description="As a spreadsheet shows it. The header is row 1.")
    key: str = Field(description="What identifies the record, for example its code.")
    action: RowAction
    applied: bool
    errors: list[RowProblemOut]
    warnings: list[RowProblemOut]


class ImportRowPage(BaseModel):
    items: list[ImportRowOut]
    next_cursor: str | None


# --- Setup status -------------------------------------------------------------------------


class SetupCountsOut(_Out):
    """Switched-off records are not counted."""

    skills: int
    regions: int
    asset_types: int
    technicians: int
    customers: int
    contacts: int
    assets: int


class SetupIssueOut(_Out):
    code: IssueCode
    severity: IssueSeverity
    count: int
    hint: str
    screen: SetupScreen = Field(description="Where an admin can fix it.")


class SetupStatusOut(_Out):
    counts: SetupCountsOut
    ready_for_assignments: bool = Field(
        description="A technician who has signed in could get a job on some equipment."
    )
    issues: list[SetupIssueOut]
