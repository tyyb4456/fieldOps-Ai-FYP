"""Deletes the data of one person or one customer, because somebody has asked for it (ADR 0016).

The rows of people and customers stay, because the audit points to them and cannot be changed for 36
months. They are emptied: a made-up name and address, and nothing else. Their complaints stay with
number, dates and status, like those that are old.

Everything can be repeated. When it breaks off, a regular job goes on, and after a restore
``restore`` does it again from the list next to the backups. The name and the address are emptied at
the end, because until then they are needed to find them in what others have written.
"""

import logging
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    ColumnElement,
    Engine,
    String,
    cast,
    delete,
    exists,
    func,
    or_,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.orm import Session, sessionmaker

from app.application.files import FileStorage
from app.application.identity.ports import IdentityProvider
from app.common.exceptions import AppError
from app.common.types import ActionSource
from app.domain.assets.enums import AssetStatus
from app.domain.conversations.runs import ACTIVE
from app.domain.lifecycle import FINISHED
from app.domain.organizations.enums import (
    CustomerAccountStatus,
    InvitationStatus,
    MembershipStatus,
    Role,
    StaffRole,
    UserStatus,
)
from app.domain.retention.data import TABLES, Holds
from app.domain.retention.requests import (
    DELETED,
    ErasureKind,
    Traces,
    nameless,
    no_address,
    no_reference,
)
from app.domain.setup.imports import AT_WORK, FILE_NAME_GONE, ImportStatus, ImportType
from app.domain.technicians.enums import TechnicianStatus
from app.domain.work_orders.enums import AssignmentStatus
from app.infrastructure.backup.written_down import ErasureRequest, WrittenDown
from app.infrastructure.database.base import Base
from app.infrastructure.database.models import (
    AgentRun,
    ApprovalRequest,
    Asset,
    AuditEvent,
    AuditReason,
    Complaint,
    ComplaintNote,
    ComplaintStatusHistory,
    Conversation,
    CustomerAccount,
    CustomerAccountMember,
    Erasure,
    EvidenceItem,
    ImportJob,
    ImportRowRecord,
    InformationRequest,
    InformationResponse,
    Notification,
    Organization,
    OrganizationMember,
    TechnicianAssignment,
    TechnicianProfile,
    TechnicianRegion,
    TechnicianSkill,
    TechnicianTimeOff,
    TechnicianWorkHours,
    User,
    UserInvitation,
    WorkOrder,
)
from app.infrastructure.database.one_at_a_time import SomebodyElseError, alone
from app.infrastructure.execution.recovery import system_actor
from app.infrastructure.repositories.reliability import SqlAuditLog
from app.infrastructure.retention.by_age import CHATS_AT_ONCE, note_deleted_content
from app.infrastructure.retention.contents import (
    about_complaints,
    delete_chats,
    delete_files,
    empty_complaint,
    mark_files,
)

logger = logging.getLogger(__name__)

# What an import can have about people and customers.
_ABOUT_PEOPLE = (
    ImportType.TECHNICIANS,
    ImportType.CUSTOMERS,
    ImportType.CONTACTS,
    ImportType.ASSETS,
)
_NO_SYNC = {"synchronize_session": False}


class CannotEraseError(Exception):
    """``text`` says why, for the person at the command."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Subject:
    """Who it is about, as it is now."""

    kind: ErasureKind
    record_id: UUID
    organization_id: UUID
    organization: str
    name: str
    traces: Traces
    # What goes, for the person who has to say yes.
    counts: dict[str, int]
    # What has to be done first.
    obstacles: list[str]
    # Of a customer: the people who belong to nobody else. They go too.
    contacts: list[UUID] = field(default_factory=list)
    # Of a person: another organization knows them too, and keeps them.
    is_elsewhere: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class Erased:
    # By table and column: where the name still stands, on purpose or because it is not clear.
    left: dict[str, int]
    # Complaints that are open, so their words are still needed. The regular job looks again.
    waits_for: list[str]


@dataclass(frozen=True, slots=True)
class Eraser:
    session_factory: sessionmaker[Session]
    storage: FileStorage
    source: ActionSource = ActionSource.COMMAND

    # --- Looking --------------------------------------------------------------------------

    def find(self, wanted: str) -> list[tuple[ErasureKind, UUID, str, str]]:
        """People and customers whose name, address or reference has this in it, with the
        organization."""
        with self.session_factory() as session:
            belongs = or_(
                *(
                    exists().where(table.user_id == User.id, table.organization_id == _ORG.id)
                    for table in (OrganizationMember, CustomerAccountMember, UserInvitation)
                )
            )
            people = session.execute(
                select(User.id, User.display_name, User.email, _ORG.name)
                .join(_ORG, belongs)
                .where(
                    or_(
                        User.display_name.icontains(wanted, autoescape=True),
                        User.email.icontains(wanted, autoescape=True),
                    )
                )
                .order_by(User.display_name)
            )
            customers = session.execute(
                select(
                    CustomerAccount.id, CustomerAccount.name, CustomerAccount.account_ref, _ORG.name
                )
                .join(_ORG, _ORG.id == CustomerAccount.organization_id)
                .where(
                    or_(
                        CustomerAccount.name.icontains(wanted, autoescape=True),
                        CustomerAccount.account_ref.icontains(wanted, autoescape=True),
                    )
                )
                .order_by(CustomerAccount.name)
            )
            return [
                *((ErasureKind.PERSON, id, f"{a}, {b}", org) for id, a, b, org in people),
                *((ErasureKind.CUSTOMER, id, f"{a}, {b}", org) for id, a, b, org in customers),
            ]

    def look(self, kind: ErasureKind, record_id: UUID, organization_id: UUID | None) -> Subject:
        """Changes nothing. Raises ``CannotEraseError`` when there is no such record."""
        with self.session_factory() as session:
            if kind is ErasureKind.CUSTOMER:
                return _customer(session, record_id)
            return _person(session, record_id, organization_id)

    # --- Asking for it --------------------------------------------------------------------

    def request(self, subject: Subject, written_down: WrittenDown | None) -> list[UUID]:
        """First outside of the database, and then in it. When the first does not work, nothing is
        deleted. ``None``: there are no backups, so nothing can come back."""
        if subject.obstacles:
            raise CannotEraseError(" ".join(subject.obstacles))
        now = datetime.now(UTC)
        wanted = [(ErasureKind.PERSON, contact) for contact in subject.contacts]
        requests = [
            ErasureRequest(
                id=uuid4(),
                organization_id=subject.organization_id,
                kind=kind,
                record_id=record_id,
                requested_at=now,
            )
            # The customer first: its name is looked for in everything.
            for kind, record_id in [(subject.kind, subject.record_id), *wanted]
        ]
        if written_down is not None:
            written_down.add(requests)
        self.save(requests)
        return [one.id for one in requests]

    def save(self, requests: Collection[ErasureRequest]) -> list[UUID]:
        """Also after a restore. The new ones only."""
        added = []
        with self.session_factory.begin() as session:
            known = set(session.scalars(select(Organization.id)))
            for one in requests:
                if one.organization_id not in known:
                    continue  # The backup is older than the organization.
                new = session.scalar(
                    insert(Erasure)
                    .values(
                        id=one.id,
                        organization_id=one.organization_id,
                        kind=one.kind,
                        record_id=one.record_id,
                        requested_at=one.requested_at,
                    )
                    .on_conflict_do_nothing()
                    .returning(Erasure.id)
                )
                if new is None:
                    continue
                added.append(new)
                SqlAuditLog(session, system_actor(one.organization_id, self.source)).record(
                    action=f"{one.kind.value}.erasure_requested",
                    resource_type="user" if one.kind is ErasureKind.PERSON else "customer_account",
                    resource_id=one.record_id,
                    changes={"erasure_id": one.id},
                )
        return added

    # --- Doing it -------------------------------------------------------------------------

    def carry_out(self, erasure_id: UUID) -> Erased:
        """All of it, or what is left of it."""
        with self.session_factory() as session:
            one = session.get_one(Erasure, erasure_id)
            organization_id, record_id = one.organization_id, one.record_id
            is_person = one.kind is ErasureKind.PERSON
            table: Any = User if is_person else CustomerAccount
            if session.get(table, record_id) is None:
                traces = None  # The backup is older than this person.
            elif is_person:
                traces = _traces_of_person(session, record_id)
            else:
                traces = _traces_of_customer(session, record_id)
        left: dict[str, int] = {}
        waits_for: list[str] = []
        if traces is not None:
            step = _OfPerson if is_person else _OfCustomer
            work = step(self, erasure_id, organization_id, record_id, traces)
            waits_for = work.run()
            with self.session_factory() as session:
                left = places_of(session, organization_id, traces)
        if not waits_for:
            with self.session_factory.begin() as session:
                session.execute(
                    update(Erasure)
                    .where(Erasure.id == erasure_id, Erasure.finished_at.is_(None))
                    .values(finished_at=func.now())
                )
        logger.info(
            "data was deleted on request",
            extra={"record_id": erasure_id, "kind": one.kind, "n": len(waits_for)},
        )
        return Erased(left=left, waits_for=waits_for)


_ORG = Organization


# --- Who it is ----------------------------------------------------------------------------


def _count(session: Session, table: Any, *where: ColumnElement[bool]) -> int:
    return session.scalar(select(func.count()).select_from(table).where(*where)) or 0


def _traces_of_person(session: Session, user_id: UUID) -> Traces | None:
    person = session.get_one(User, user_id)
    if person.email == no_address(user_id):
        return Traces()  # Emptied already.
    invited = session.scalars(select(UserInvitation.email).where(UserInvitation.user_id == user_id))
    emails = {person.email, *(one for one in invited if not one.endswith("@deleted.invalid"))}
    return Traces(
        name=person.display_name,
        emails=tuple(sorted(emails)),
        phones=() if person.phone is None else (person.phone,),
    )


def _traces_of_customer(session: Session, account_id: UUID) -> Traces | None:
    account = session.get_one(CustomerAccount, account_id)
    if account.account_ref == no_reference(account_id):
        return Traces()
    return Traces(
        name=account.name,
        emails=() if account.contact_email is None else (account.contact_email,),
        phones=() if account.contact_phone is None else (account.contact_phone,),
        others=(account.account_ref, *(() if account.address is None else (account.address,))),
    )


def _open_references(session: Session, *of: ColumnElement[bool]) -> list[str]:
    return list(
        session.scalars(
            select(Complaint.reference)
            .where(*of, Complaint.status.not_in(FINISHED))
            .order_by(Complaint.reference)
        )
    )


def _imports_about(session: Session, organization_id: UUID, traces: Traces) -> list[ImportJob]:
    """Not deleted yet, and somebody of these is in it. Before its check an import has no rows, so
    nobody knows, and it counts too."""
    row = ImportRowRecord
    references = [one.casefold() for one in traces.others]
    patterns = traces.patterns(in_json=True, also_unclear=True)
    plain = traces.patterns(also_unclear=True)
    named = exists().where(
        row.import_job_id == ImportJob.id,
        or_(
            *(cast(row.raw_values, String).regexp_match(one, flags="i") for one in patterns),
            *(row.natural_key.regexp_match(one, flags="i") for one in plain),
            # The equipment of a customer names only the reference, which can be short.
            func.lower(row.raw_values["account_ref"].astext).in_(references),
        ),
    )
    return list(
        session.scalars(
            select(ImportJob).where(
                ImportJob.organization_id == organization_id,
                ImportJob.type.in_(_ABOUT_PEOPLE),
                ImportJob.purged_at.is_(None),
                or_(named, ImportJob.status.in_((ImportStatus.UPLOADED, ImportStatus.VALIDATING))),
            )
        )
        if patterns
        else ()
    )


_ENDED_IMPORTS = frozenset(ImportStatus) - AT_WORK - {ImportStatus.VALIDATED}


def _obstacle_of_imports(session: Session, organization_id: UUID, traces: Traces) -> list[str]:
    is_open = any(
        one.status not in _ENDED_IMPORTS for one in _imports_about(session, organization_id, traces)
    )
    text_ = "An import with this data is not finished. Finish or cancel it first, in the app."
    return [text_] if is_open else []


def _obstacle_of_complaints(references: Sequence[str]) -> list[str]:
    if not references:
        return []
    return [f"These complaints are open. Finish or cancel them first: {', '.join(references)}."]


def _organizations_of(session: Session, user_id: UUID) -> set[UUID]:
    return {
        id
        for table in (OrganizationMember, CustomerAccountMember, UserInvitation)
        for id in session.scalars(select(table.organization_id).where(table.user_id == user_id))
    }


def _is_elsewhere(session: Session, user_id: UUID, organization_id: UUID) -> bool:
    return bool(_organizations_of(session, user_id) - {organization_id})


def _is_here(session: Session, user_id: UUID, organization_id: UUID) -> bool:
    return organization_id in _organizations_of(session, user_id)


def _person(session: Session, user_id: UUID, organization_id: UUID | None) -> Subject:
    person = session.get(User, user_id)
    if person is None:
        raise CannotEraseError("There is no such person.")
    organizations = _organizations_of(session, user_id)
    if organization_id is None:
        if len(organizations) > 1:
            raise CannotEraseError(
                "This person belongs to several organizations. Say which one has asked:"
                " --organization ID. The others keep the person."
            )
        organization_id = next(iter(organizations), None)
    if organization_id is None or organization_id not in organizations:
        raise CannotEraseError("This person does not belong to this organization.")
    traces = _traces_of_person(session, user_id)
    assert traces is not None  # noqa: S101 - for the types
    here = Complaint.organization_id == organization_id
    reported = Complaint.created_by_user_id == user_id
    jobs = session.scalars(
        select(WorkOrder.reference)
        .join(TechnicianAssignment, TechnicianAssignment.work_order_id == WorkOrder.id)
        .join(TechnicianProfile, TechnicianProfile.id == TechnicianAssignment.technician_profile_id)
        .where(
            TechnicianProfile.organization_id == organization_id,
            TechnicianProfile.user_id == user_id,
            TechnicianAssignment.status.in_((AssignmentStatus.APPROVED, AssignmentStatus.ACTIVE)),
        )
        .order_by(WorkOrder.reference)
    ).all()
    obstacles = _obstacle_of_complaints(_open_references(session, here, reported))
    if jobs:
        obstacles.append(
            f"These jobs are with this technician. Release them first: {', '.join(jobs)}."
        )
    if _is_last_admin(session, user_id, organization_id):
        obstacles.append("This is the last active admin of the organization.")
    obstacles += _obstacle_of_imports(session, organization_id, traces)
    chats = and_here(Conversation, organization_id, Conversation.created_by_user_id == user_id)
    obstacles += _obstacle_of_answers(session, chats)
    return Subject(
        kind=ErasureKind.PERSON,
        record_id=user_id,
        organization_id=organization_id,
        organization=session.get_one(Organization, organization_id).name,
        name=person.display_name,
        traces=traces,
        counts={
            "complaints that they have reported": _count(session, Complaint, here, reported),
            "chats": _count(session, Conversation, *chats),
            "files that they have sent": _count(
                session,
                EvidenceItem,
                EvidenceItem.organization_id == organization_id,
                EvidenceItem.submitted_by_user_id == user_id,
                EvidenceItem.submitted_role == Role.CUSTOMER,
            ),
        },
        obstacles=obstacles,
        is_elsewhere=_is_elsewhere(session, user_id, organization_id),
    )


def and_here(
    table: Any, organization_id: UUID, *where: ColumnElement[bool]
) -> tuple[ColumnElement[bool], ...]:
    return (table.organization_id == organization_id, *where)


def _obstacle_of_answers(session: Session, chats: Collection[ColumnElement[bool]]) -> list[str]:
    is_writing = session.scalar(
        select(
            exists().where(
                AgentRun.conversation_id.in_(select(Conversation.id).where(*chats)),
                AgentRun.status.in_(ACTIVE),
            )
        )
    )
    return ["The assistant is writing an answer in a chat. Wait two minutes."] if is_writing else []


def _is_last_admin(session: Session, user_id: UUID, organization_id: UUID) -> bool:
    member = OrganizationMember
    admins = set(
        session.scalars(
            select(member.user_id).where(
                member.organization_id == organization_id,
                member.role == StaffRole.ADMIN,
                member.status == MembershipStatus.ACTIVE,
            )
        )
    )
    return admins == {user_id}


def _only_contacts(session: Session, account_id: UUID, organization_id: UUID) -> list[UUID]:
    """People who are here only because of this customer. Whoever is also somebody else stays."""
    other = CustomerAccountMember
    found = []
    for user_id in session.scalars(
        select(other.user_id).where(other.customer_account_id == account_id)
    ):
        is_staff = session.scalar(
            select(
                exists().where(
                    OrganizationMember.organization_id == organization_id,
                    OrganizationMember.user_id == user_id,
                )
            )
        )
        has_another = session.scalar(
            select(
                exists().where(
                    other.organization_id == organization_id,
                    other.user_id == user_id,
                    other.customer_account_id != account_id,
                )
            )
        )
        if not is_staff and not has_another:
            found.append(user_id)
    return found


def _customer(session: Session, account_id: UUID) -> Subject:
    account = session.get(CustomerAccount, account_id)
    if account is None:
        raise CannotEraseError("There is no such customer.")
    organization_id = account.organization_id
    traces = _traces_of_customer(session, account_id)
    assert traces is not None  # noqa: S101 - for the types
    of_account = Complaint.customer_account_id == account_id
    contacts = _only_contacts(session, account_id, organization_id)
    chats = and_here(
        Conversation,
        organization_id,
        or_(
            Conversation.customer_account_id == account_id,
            Conversation.created_by_user_id.in_(contacts),
        ),
    )
    obstacles = _obstacle_of_complaints(_open_references(session, of_account))
    obstacles += _obstacle_of_imports(session, organization_id, traces)
    obstacles += _obstacle_of_answers(session, chats)
    return Subject(
        kind=ErasureKind.CUSTOMER,
        record_id=account_id,
        organization_id=organization_id,
        organization=session.get_one(Organization, organization_id).name,
        name=account.name,
        traces=traces,
        counts={
            "complaints": _count(session, Complaint, of_account),
            "chats of the customer": _count(session, Conversation, *chats),
            "pieces of equipment": _count(session, Asset, Asset.customer_account_id == account_id),
            "contact persons who belong to nobody else": len(contacts),
        },
        obstacles=obstacles,
        contacts=contacts,
    )


# --- The steps ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Steps:
    eraser: Eraser
    erasure_id: UUID
    organization_id: UUID
    record_id: UUID
    traces: Traces

    def run(self) -> list[str]:
        """Which complaints are open, so that it has to wait for them."""
        raise NotImplementedError

    @property
    def _sessions(self) -> sessionmaker[Session]:
        return self.eraser.session_factory

    def _chats(self, *of: ColumnElement[bool]) -> None:
        while True:
            with self._sessions.begin() as session:
                ids = session.scalars(select(Conversation.id).where(*of).limit(CHATS_AT_ONCE)).all()
                if not ids:
                    return
                delete_chats(session, ids)

    def _complaints(self, *of: ColumnElement[bool]) -> list[str]:
        """Their words and files, and the chats of everybody about them. An open one waits: people
        still work with its words."""
        with self._sessions() as session:
            ended = session.scalars(
                select(Complaint.id).where(*of, Complaint.status.in_(FINISHED))
            ).all()
            still_open = _open_references(session, *of)
        for complaint_id in ended:
            self._chats(Conversation.id.in_(about_complaints([complaint_id])))
            with self._sessions.begin() as session:
                was_deleted = session.scalars(
                    select(Complaint.content_deleted_at)
                    .where(Complaint.id == complaint_id)
                    .with_for_update()
                ).one()
                files = empty_complaint(
                    session, self.organization_id, complaint_id, report_too=True
                )
                if was_deleted is None:
                    note_deleted_content(
                        session,
                        self.organization_id,
                        complaint_id,
                        files=len(files),
                        because="request",
                        source=self.eraser.source,
                    )
            delete_files(self._sessions, self.eraser.storage, files)
        return still_open

    def _imports(self) -> None:
        """The whole file, because it cannot be changed. After a restore one can be at work again:
        it would add this person a second time, so it ends."""
        with self._sessions() as session:
            jobs = [
                (one.id, one.storage_key, one.status in _ENDED_IMPORTS)
                for one in _imports_about(session, self.organization_id, self.traces)
            ]
        for import_id, storage_key, has_ended in jobs:
            self.eraser.storage.delete(storage_key)
            with self._sessions.begin() as session:
                session.execute(
                    delete(ImportRowRecord).where(ImportRowRecord.import_job_id == import_id)
                )
                values: dict[str, object] = {"purged_at": func.now(), "file_name": FILE_NAME_GONE}
                if not has_ended:
                    values |= {
                        "status": ImportStatus.CANCELLED,
                        "ended_at": func.now(),
                        "claimed_by": None,
                        "claimed_until": None,
                    }
                session.execute(
                    update(ImportJob).where(ImportJob.id == import_id).values(**values),
                    execution_options=_NO_SYNC,
                )

    def _replace(self) -> None:
        """The name, the address and the number in the words of others."""
        for name, column, is_json in _text_columns(Holds.WORDS):
            patterns = self.traces.patterns(in_json=is_json)
            if not patterns:
                continue
            value = f'"{column}"::text' if is_json else f'"{column}"'
            new = value
            for place in range(len(patterns)):
                new = f"regexp_replace({new}, :p{place}, :instead, 'gi')"
            with self._sessions.begin() as session:
                session.execute(
                    text(
                        f'UPDATE "{name}" SET "{column}" = {new}{"::jsonb" if is_json else ""}'  # noqa: S608
                        f" WHERE organization_id = :organization AND {value} ~* :any"
                    ),
                    {
                        **{f"p{place}": one for place, one in enumerate(patterns)},
                        "any": "|".join(f"(?:{one})" for one in patterns),
                        "instead": DELETED,
                        "organization": self.organization_id,
                    },
                )

    def _invitations(self, session: Session, *of: ColumnElement[bool]) -> None:
        """Nobody can use one any more. Clerk has the address too, so its IDs are kept until it is
        deleted there."""
        invitation = UserInvitation
        mine = and_here(invitation, self.organization_id, *of)
        ids = session.scalars(
            select(invitation.clerk_invitation_id).where(
                *mine, invitation.clerk_invitation_id.is_not(None)
            )
        ).all()
        if ids:
            session.execute(
                update(Erasure)
                .where(Erasure.id == self.erasure_id)
                .values(
                    clerk_invitation_ids=Erasure.clerk_invitation_ids.op("||")(
                        cast(list(ids), JSONB)
                    )
                ),
                execution_options=_NO_SYNC,
            )
        session.execute(
            update(invitation)
            .where(*mine, invitation.status.in_(_OPEN_INVITATIONS))
            .values(status=InvitationStatus.REVOKED, claimed_by=None, claimed_until=None),
            execution_options=_NO_SYNC,
        )
        session.execute(
            update(invitation).where(*mine).values(clerk_invitation_id=None),
            execution_options=_NO_SYNC,
        )


_OPEN_INVITATIONS = (InvitationStatus.PENDING_SEND, InvitationStatus.SENT)


class _OfPerson(_Steps):
    __slots__ = ()

    def run(self) -> list[str]:
        user_id, here = self.record_id, self.organization_id
        with self._sessions.begin() as session:
            self._switch_off(session)
        self._chats(*and_here(Conversation, here, Conversation.created_by_user_id == user_id))
        waits_for = self._complaints(
            Complaint.organization_id == here, Complaint.created_by_user_id == user_id
        )
        self._as_a_customer()
        self._imports()
        with self._sessions.begin() as session:
            session.execute(
                delete(Notification).where(
                    *and_here(Notification, here, Notification.recipient_user_id == user_id)
                )
            )
        self._replace()
        with self._sessions.begin() as session:
            self._empty(session, waits=bool(waits_for))
        return waits_for

    def _switch_off(self, session: Session) -> None:
        """From here on nobody signs in as this person."""
        user_id, here = self.record_id, self.organization_id
        off = MembershipStatus.INACTIVE
        for member in (OrganizationMember, CustomerAccountMember):
            session.execute(
                update(member)
                .where(*and_here(member, here, member.user_id == user_id))
                .values(status=off),
                execution_options=_NO_SYNC,
            )
        self._invitations(session, UserInvitation.user_id == user_id)
        profile = TechnicianProfile
        mine = and_here(profile, here, profile.user_id == user_id)
        session.execute(
            update(profile)
            .where(*mine)
            .values(status=TechnicianStatus.INACTIVE, employee_ref=None),
            execution_options=_NO_SYNC,
        )
        for table in (TechnicianSkill, TechnicianRegion, TechnicianWorkHours, TechnicianTimeOff):
            session.execute(
                delete(table).where(
                    table.technician_profile_id.in_(select(profile.id).where(*mine))
                )
            )
        if _is_elsewhere(session, user_id, here):
            return
        clerk_id = session.scalar(select(User.clerk_user_id).where(User.id == user_id))
        if clerk_id is not None:
            session.execute(
                update(Erasure)
                .where(Erasure.id == self.erasure_id)
                .values(clerk_user_id=clerk_id, provider_done_at=None),
                execution_options=_NO_SYNC,
            )
        session.execute(
            update(User)
            .where(User.id == user_id)
            .values(clerk_user_id=None, status=UserStatus.DISABLED, emails_enabled=False),
            execution_options=_NO_SYNC,
        )

    def _as_a_customer(self) -> None:
        """What they have written in complaints that a colleague has reported.

        What somebody wrote as a technician or an admin belongs to the complaint of a customer. It
        stays without the name, until that complaint is old (ADR 0016)."""
        user_id, here = self.record_id, self.organization_id
        with self._sessions.begin() as session:
            accounts = select(CustomerAccountMember.customer_account_id).where(
                *and_here(CustomerAccountMember, here, CustomerAccountMember.user_id == user_id)
            )
            theirs = select(Complaint.id).where(Complaint.customer_account_id.in_(accounts))
            session.execute(
                delete(ComplaintNote).where(
                    ComplaintNote.author_user_id == user_id, ComplaintNote.complaint_id.in_(theirs)
                )
            )
            answered = select(InformationRequest.id).where(
                InformationRequest.addressee_role == Role.CUSTOMER,
                InformationRequest.complaint_id.in_(theirs),
            )
            emptied: list[tuple[Any, Any, dict[str, Any]]] = [
                (
                    InformationResponse,
                    (
                        InformationResponse.submitted_by_user_id == user_id,
                        InformationResponse.information_request_id.in_(answered),
                    ),
                    {"answers": {}, "evidence_item_ids": []},
                ),
                (
                    ComplaintStatusHistory,
                    (
                        ComplaintStatusHistory.actor_id == user_id,
                        ComplaintStatusHistory.complaint_id.in_(theirs),
                    ),
                    {"reason": None},
                ),
                (
                    ApprovalRequest,
                    (
                        ApprovalRequest.requested_by_user_id == user_id,
                        ApprovalRequest.complaint_id.in_(theirs),
                    ),
                    {"reason": None},
                ),
                (
                    Complaint,
                    (Complaint.cancelled_by_user_id == user_id, Complaint.id.in_(theirs)),
                    {"cancel_reason_text": None},
                ),
            ]
            for table, where, values in emptied:
                session.execute(
                    update(table).where(*where).values(**values), execution_options=_NO_SYNC
                )
            session.execute(
                delete(AuditReason).where(
                    AuditReason.id.in_(
                        select(AuditEvent.id).where(
                            *and_here(AuditEvent, here, AuditEvent.actor_id == user_id),
                            AuditEvent.resource_type == "complaint",
                            AuditEvent.resource_id.in_(theirs),
                        )
                    )
                )
            )
            files = mark_files(
                session,
                *and_here(EvidenceItem, here, EvidenceItem.submitted_by_user_id == user_id),
                EvidenceItem.submitted_role == Role.CUSTOMER,
            )
        delete_files(self._sessions, self.eraser.storage, files)

    def _empty(self, session: Session, *, waits: bool) -> None:
        user_id, here = self.record_id, self.organization_id
        if _is_elsewhere(session, user_id, here):
            # Afterwards nobody could find their complaints any more.
            if waits or not _is_here(session, user_id, here):
                return
            user_id = self._somebody_else(session)
        else:
            session.execute(
                update(User)
                .where(User.id == user_id)
                .values(
                    display_name=nameless(ErasureKind.PERSON, user_id),
                    email=no_address(user_id),
                    phone=None,
                ),
                execution_options=_NO_SYNC,
            )
        session.execute(
            update(UserInvitation)
            .where(*and_here(UserInvitation, here, UserInvitation.user_id == user_id))
            .values(email=no_address(user_id)),
            execution_options=_NO_SYNC,
        )

    def _somebody_else(self, session: Session) -> UUID:
        """Another organization has the same person, with the same row. So the records of this one
        get an empty person of their own. Only the audit still points to the old row."""
        old, new = self.record_id, uuid4()
        session.add(
            User(
                id=new,
                display_name=nameless(ErasureKind.PERSON, new),
                email=no_address(new),
                status=UserStatus.DISABLED,
                emails_enabled=False,
            )
        )
        session.flush()
        for table in Base.metadata.sorted_tables:
            if table.name == AuditEvent.__tablename__ or "organization_id" not in table.columns:
                continue
            for column in table.columns:
                if any(key.column.table.name == "users" for key in column.foreign_keys):
                    session.execute(
                        update(table)
                        .where(table.c.organization_id == self.organization_id, column == old)
                        .values({column: new})
                    )
        return new


class _OfCustomer(_Steps):
    __slots__ = ()

    def run(self) -> list[str]:
        account_id, here = self.record_id, self.organization_id
        with self._sessions.begin() as session:
            session.execute(
                update(CustomerAccount)
                .where(CustomerAccount.id == account_id)
                .values(status=CustomerAccountStatus.INACTIVE),
                execution_options=_NO_SYNC,
            )
            session.execute(
                update(CustomerAccountMember)
                .where(CustomerAccountMember.customer_account_id == account_id)
                .values(status=MembershipStatus.INACTIVE),
                execution_options=_NO_SYNC,
            )
            self._invitations(session, UserInvitation.customer_account_id == account_id)
        waits_for = self._complaints(Complaint.customer_account_id == account_id)
        still_open = select(Complaint.id).where(
            Complaint.customer_account_id == account_id, Complaint.status.not_in(FINISHED)
        )
        self._chats(
            *and_here(
                Conversation,
                here,
                Conversation.customer_account_id == account_id,
                or_(
                    Conversation.linked_complaint_id.is_(None),
                    Conversation.linked_complaint_id.not_in(still_open),
                ),
            )
        )
        self._imports()
        self._replace()
        with self._sessions.begin() as session:
            session.execute(
                update(Asset)
                .where(Asset.customer_account_id == account_id)
                # The type, the manufacturer and the model stay: they say nothing about who has it.
                .values(
                    external_ref=None,
                    serial_number=None,
                    site_address=None,
                    location=None,
                    notes=None,
                    status=AssetStatus.RETIRED,
                ),
                execution_options=_NO_SYNC,
            )
            session.execute(
                update(CustomerAccount)
                .where(CustomerAccount.id == account_id)
                .values(
                    name=nameless(ErasureKind.CUSTOMER, account_id),
                    account_ref=no_reference(account_id),
                    contact_email=None,
                    contact_phone=None,
                    address=None,
                ),
                execution_options=_NO_SYNC,
            )
        return waits_for


# --- Where somebody still is --------------------------------------------------------------


def _text_columns(*holds: Holds) -> list[tuple[str, str, bool]]:
    """Of tables that belong to an organization: the table, the column, and whether it is JSON."""
    found = []
    for name, table in TABLES.items():
        columns = Base.metadata.tables[name].columns
        if "organization_id" not in columns:
            continue
        found += [
            (name, column, isinstance(columns[column].type, JSONB))
            for column, one in table.columns.items()
            if one in holds
        ]
    return found


def places_of(session: Session, organization_id: UUID, traces: Traces) -> dict[str, int]:
    """Every column with text of this organization is read, also those where nothing should be.
    Not the manuals: nobody expects a customer there, and they are the largest part."""
    found = {}
    for name, column, is_json in _text_columns(Holds.WORDS, Holds.CONTACT, Holds.OURS, Holds.LISTS):
        patterns = traces.patterns(in_json=is_json, also_unclear=True)
        if not patterns or name in ("knowledge_pages", "knowledge_chunks"):
            continue
        count = session.scalar(
            text(
                f'SELECT count(*) FROM "{name}" WHERE organization_id = :organization'  # noqa: S608
                f' AND "{column}"::text ~* :any'
            ),
            {
                "organization": organization_id,
                "any": "|".join(f"(?:{one})" for one in patterns),
            },
        )
        if count:
            found[f"{name}.{column}"] = int(count)
    return found


# --- What is not ours ---------------------------------------------------------------------


def delete_at_provider(session_factory: sessionmaker[Session], provider: IdentityProvider) -> int:
    """The account and the invitations at Clerk. How many requests are done. What does not work now
    is tried again by the next run, and the state says when it takes too long."""
    with session_factory() as session:
        waiting = [
            (one.id, one.clerk_user_id, list(one.clerk_invitation_ids))
            for one in session.scalars(
                select(Erasure)
                .where(Erasure.provider_done_at.is_(None))
                .order_by(Erasure.requested_at)
                .limit(100)
            )
        ]
    done = 0
    for erasure_id, clerk_user_id, invitation_ids in waiting:
        with session_factory() as session:
            # Invited again meanwhile, and signed in with the same account.
            is_used = clerk_user_id is not None and session.scalar(
                select(exists().where(User.clerk_user_id == clerk_user_id))
            )
        try:
            for invitation_id in invitation_ids:
                provider.delete_invitation(invitation_id)
            if clerk_user_id is not None and not is_used:
                provider.delete_person(clerk_user_id)
        except AppError as error:
            logger.warning(
                "an account was not deleted at the provider yet",
                extra={"record_id": erasure_id, "error": error.code},
            )
            continue
        with session_factory.begin() as session:
            session.execute(
                update(Erasure)
                .where(Erasure.id == erasure_id)
                .values(provider_done_at=func.now(), clerk_user_id=None, clerk_invitation_ids=[]),
                execution_options=_NO_SYNC,
            )
        done += 1
    return done


def finish_erasures(eraser: Eraser, provider: IdentityProvider) -> None:
    """The regular job. It goes on with what broke off, and with what waits for a complaint."""
    with eraser.session_factory() as session:
        waiting = session.scalars(
            select(Erasure.id)
            .where(Erasure.finished_at.is_(None))
            .order_by(Erasure.requested_at)
            .limit(100)
        ).all()
        engine: Engine = eraser.session_factory.kw["bind"]
    if waiting:
        try:
            with alone(engine):
                for erasure_id in waiting:
                    try:
                        eraser.carry_out(erasure_id)
                    except Exception:
                        # The others go on. This one is tried again, and the state says that it
                        # is still open.
                        logger.exception(
                            "a deletion on request failed", extra={"record_id": erasure_id}
                        )
        except SomebodyElseError:
            logger.info("deletions on request wait for a backup or a migration")
    delete_at_provider(eraser.session_factory, provider)
