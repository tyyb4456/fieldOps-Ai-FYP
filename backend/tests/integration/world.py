"""One organization with a row in every tenant table, written through the persistence layer."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from uuid import UUID, uuid4

from sqlalchemy.orm import Session, sessionmaker

from app.application.context import ActorContext
from app.application.permissions import Permission, permissions_for
from app.common.types import ActionSource, ActorType
from app.domain.approvals.enums import ApprovalStatus, ApprovalType, DecisionOutcome, ReviewKind
from app.domain.assets.enums import SkillRequirement
from app.domain.complaints.enums import ComplaintStatus
from app.domain.conversations.actions import ActionEffect, ActionKind, ActionStatus
from app.domain.conversations.enums import (
    ConversationPurpose,
    ConversationScope,
    MessageType,
    RunEventType,
    RunStatus,
    ToolStatus,
)
from app.domain.evidence.enums import EvidenceType
from app.domain.information_requests.enums import (
    InformationRequestKind,
    InformationRequestSource,
    InformationRequestStatus,
    SubmittedVia,
)
from app.domain.knowledge.documents import DocType, JobProblem, JobStage, JobStatus, PieceKind
from app.domain.notifications.enums import EmailStatus, NotificationType
from app.domain.organizations.enums import (
    InvitationStatus,
    MembershipStatus,
    Role,
    StaffRole,
    UserStatus,
)
from app.domain.retention.requests import ErasureKind
from app.domain.setup.imports import ImportStatus, ImportType, RowAction
from app.domain.technicians.enums import Proficiency, TimeOffKind, TimeOffSource
from app.domain.work_orders.enums import (
    BlockerEnd,
    BlockerReason,
    ValidationResult,
    WorkUpdateType,
)
from app.domain.workflows.enums import WorkflowRunKind
from app.domain.workflows.investigation import InvestigationStatus
from app.infrastructure.database.base import TenantBase
from app.infrastructure.database.models import (
    AgentRun,
    AgentRunEvent,
    ApprovalDecision,
    ApprovalRequest,
    Asset,
    AssetType,
    AssetTypeSkill,
    AuditEvent,
    AuditReason,
    Complaint,
    ComplaintNote,
    ComplaintStatusHistory,
    CompletionReport,
    CompletionSubmission,
    Conversation,
    CustomerAccount,
    CustomerAccountMember,
    Erasure,
    EventReceipt,
    EvidenceItem,
    IdempotencyRecord,
    ImportJob,
    ImportRowRecord,
    InformationRequest,
    InformationResponse,
    IngestionJob,
    InvestigationReport,
    KnowledgeChunk,
    KnowledgeDocument,
    KnowledgeDocumentModel,
    KnowledgeDocVersion,
    KnowledgePage,
    Message,
    Notification,
    NotificationEmail,
    Organization,
    OrganizationMember,
    OutboxEvent,
    PreparedAction,
    ReferenceCounter,
    ServiceRegion,
    Skill,
    TechnicianAssignment,
    TechnicianProfile,
    TechnicianRecommendation,
    TechnicianRegion,
    TechnicianSkill,
    TechnicianTimeOff,
    TechnicianWorkHours,
    ToolExecution,
    User,
    UserInvitation,
    WorkflowLease,
    WorkflowRun,
    WorkOrder,
    WorkOrderBlocker,
    WorkOrderRequiredSkill,
    WorkOrderUpdate,
)
from app.infrastructure.database.unit_of_work import SqlUnitOfWork


def typed_reason(session_factory: sessionmaker[Session], entry: AuditEvent) -> str | None:
    """What a person typed. It is beside the entry, which nobody can delete (ADR 0016)."""
    assert entry.reason is None
    with session_factory() as session:
        found = session.get(AuditReason, entry.id)
        return None if found is None else found.text


@dataclass
class World:
    organization_id: UUID
    admin_id: UUID
    customer_id: UUID
    technician_user_id: UUID
    # The ID of one row per tenant table.
    ids: dict[type[TenantBase], UUID] = field(default_factory=dict)
    # The Clerk user ID of each person, for signing in.
    clerk: dict[Role, str] = field(default_factory=dict)

    def actor(self, *permissions: Permission) -> ActorContext:
        return ActorContext(
            actor_type=ActorType.USER,
            user_id=self.admin_id,
            organization_id=self.organization_id,
            source=ActionSource.API,
            roles=frozenset({Role.ADMIN}),
            permissions=frozenset(permissions),
            request_id="req_test",
        )

    def person(
        self, role: Role, *, user_id: UUID | None = None, accounts: set[UUID] | None = None
    ) -> ActorContext:
        """One of the three people, as the application sees them after they signed in."""
        users = {
            Role.ADMIN: self.admin_id,
            Role.CUSTOMER: self.customer_id,
            Role.TECHNICIAN: self.technician_user_id,
        }
        own_accounts = {self.ids[CustomerAccount]} if role is Role.CUSTOMER else set[UUID]()
        return ActorContext(
            actor_type=ActorType.USER,
            user_id=user_id or users[role],
            organization_id=self.organization_id,
            source=ActionSource.API,
            roles=frozenset({role}),
            permissions=permissions_for([role]),
            account_ids=frozenset(own_accounts if accounts is None else accounts),
            request_id="req_test",
        )


def _user(name: str) -> User:
    return User(
        email=f"{name}-{uuid4().hex}@example.test",
        display_name=name.title(),
        clerk_user_id=f"user_{uuid4().hex}",
        status=UserStatus.ACTIVE,
    )


def build_world(session_factory: sessionmaker[Session]) -> World:
    # Organizations and users are global, so they are created outside a tenant session.
    with session_factory.begin() as session:
        organization = Organization(name=f"Org {uuid4().hex[:6]}")
        admin, customer, technician = _user("admin"), _user("customer"), _user("technician")
        session.add_all([organization, admin, customer, technician])
        session.flush()
        world = World(organization.id, admin.id, customer.id, technician.id)
        for role, user in (
            (Role.ADMIN, admin),
            (Role.CUSTOMER, customer),
            (Role.TECHNICIAN, technician),
        ):
            assert user.clerk_user_id is not None
            world.clerk[role] = user.clerk_user_id

    with SqlUnitOfWork(session_factory, world.actor()) as uow:

        def add[RowT: TenantBase](row: RowT) -> RowT:
            uow.repository(type(row)).add(row)
            world.ids[type(row)] = row.id
            return row

        for user_id, staff_role in (
            (admin.id, StaffRole.ADMIN),
            (technician.id, StaffRole.TECHNICIAN),
        ):
            add(
                OrganizationMember(user_id=user_id, role=staff_role, status=MembershipStatus.ACTIVE)
            )
        account = add(CustomerAccount(account_ref="ACC-1", name="Acme"))
        add(
            CustomerAccountMember(
                customer_account_id=account.id,
                user_id=customer.id,
                status=MembershipStatus.ACTIVE,
            )
        )
        profile = add(TechnicianProfile(user_id=technician.id, employee_ref="T-1"))
        skill = add(Skill(code="PUMPS", name="Pumps"))
        region = add(ServiceRegion(code="NORTH", name="North"))
        asset_type = add(AssetType(code="PUMP", name="Pump"))
        add(
            AssetTypeSkill(
                asset_type_id=asset_type.id,
                skill_id=skill.id,
                requirement=SkillRequirement.REQUIRED,
            )
        )
        add(
            TechnicianSkill(
                technician_profile_id=profile.id,
                skill_id=skill.id,
                proficiency=Proficiency.QUALIFIED,
            )
        )
        add(TechnicianRegion(technician_profile_id=profile.id, service_region_id=region.id))
        # At work at every hour, so a test does not depend on when it runs.
        for weekday in range(1, 8):
            add(
                TechnicianWorkHours(
                    technician_profile_id=profile.id,
                    weekday=weekday,
                    start_time=time(0),
                    end_time=time(0),
                )
            )
        add(
            TechnicianTimeOff(
                technician_profile_id=profile.id,
                starts_at=datetime.now(UTC) - timedelta(days=30),
                ends_at=datetime.now(UTC) - timedelta(days=20),
                kind=TimeOffKind.LEAVE,
                source=TimeOffSource.ADMIN,
                created_by_user_id=admin.id,
            )
        )
        asset = add(
            Asset(
                customer_account_id=account.id,
                asset_type_id=asset_type.id,
                service_region_id=region.id,
                external_ref="PUMP-1",
                model="X1",
            )
        )
        add(
            UserInvitation(
                email=technician.email,
                role=Role.TECHNICIAN,
                technician_profile_id=profile.id,
                user_id=technician.id,
                invited_by_user_id=admin.id,
                status=InvitationStatus.ACCEPTED,
                accepted_at=datetime.now(UTC),
            )
        )
        conversation = add(
            Conversation(
                scope=ConversationScope.COMPLAINT,
                purpose=ConversationPurpose.INTAKE,
                role_context=Role.CUSTOMER,
                customer_account_id=account.id,
                created_by_user_id=customer.id,
                linked_asset_id=asset.id,
            )
        )
        message = add(
            Message(
                conversation_id=conversation.id,
                sequence=1,
                message_type=MessageType.USER,
                sender_user_id=customer.id,
                content="The pump stops after ten minutes.",
            )
        )
        # Stopped before it said anything, and two hours ago, so no limit counts it.
        run = add(
            AgentRun(
                conversation_id=conversation.id,
                user_message_id=message.id,
                answer_message_id=uuid4(),
                created_by_user_id=customer.id,
                responder="scripted",
                status=RunStatus.CANCELLED,
                event_count=1,
                created_at=datetime.now(UTC) - timedelta(hours=2),
                finished_at=datetime.now(UTC) - timedelta(hours=2),
            )
        )
        add(
            AgentRunEvent(
                run_id=run.id,
                sequence=1,
                event_type=RunEventType.MESSAGE_COMPLETED,
                payload={"finish_reason": "cancelled"},
            )
        )
        add(
            ToolExecution(
                run_id=run.id,
                tool_name="get_complaint_status",
                arguments={},
                status=ToolStatus.CANCELLED,
                finished_at=datetime.now(UTC) - timedelta(hours=2),
            )
        )
        complaint = add(
            Complaint(
                reference="FO-1",
                customer_account_id=account.id,
                created_by_user_id=customer.id,
                conversation_id=conversation.id,
                asset_id=asset.id,
                description="The pump stops after ten minutes.",
                symptoms={"error_code": "E42"},
            )
        )
        conversation.linked_complaint_id = complaint.id
        add(
            PreparedAction(
                conversation_id=conversation.id,
                run_id=run.id,
                kind=ActionKind.CANCEL_COMPLAINT,
                complaint_id=complaint.id,
                content={"reason": "We bought a new one."},
                status=ActionStatus.DONE,
                result=ActionEffect.CANCELLATION_REQUESTED,
                expires_at=datetime.now(UTC),
                closed_at=datetime.now(UTC),
            )
        )
        add(
            ComplaintStatusHistory(
                complaint_id=complaint.id,
                new_status=ComplaintStatus.PENDING_ADMIN_REVIEW,
                actor_type=ActorType.USER,
                actor_id=customer.id,
            )
        )
        add(
            ComplaintNote(
                complaint_id=complaint.id,
                author_user_id=customer.id,
                author_role=Role.CUSTOMER,
                body="It is louder than last week.",
                evidence_item_ids=[],
            )
        )
        review = add(
            ApprovalRequest(
                approval_type=ApprovalType.COMPLAINT_REVIEW,
                kind=ReviewKind.INITIAL,
                complaint_id=complaint.id,
                version=1,
                status=ApprovalStatus.APPROVED,
                requested_by_type=ActorType.USER,
                requested_by_user_id=customer.id,
            )
        )
        add(
            ApprovalDecision(
                approval_request_id=review.id,
                outcome=DecisionOutcome.APPROVED,
                decided_by_user_id=admin.id,
            )
        )
        question = add(
            InformationRequest(
                complaint_id=complaint.id,
                kind=InformationRequestKind.COMPLAINT_CLARIFICATION,
                addressee_user_id=customer.id,
                addressee_role=Role.CUSTOMER,
                requested_by_type=ActorType.USER,
                requested_by_user_id=admin.id,
                source=InformationRequestSource.REVIEW_CHANGES_REQUESTED,
                approval_request_id=review.id,
                prompt="Which pump is it?",
                fields=[{"key": "details", "label": "Your answer"}],
                status=InformationRequestStatus.ANSWERED,
            )
        )
        add(
            InformationResponse(
                information_request_id=question.id,
                request_version=1,
                submitted_by_user_id=customer.id,
                submitted_via=SubmittedVia.FORM,
                answers={"details": "The one in the cellar."},
                evidence_item_ids=[],
            )
        )
        add(ReferenceCounter(prefix="WO", last_number=1))
        add(ReferenceCounter(prefix="FO", last_number=1))
        work_order = add(WorkOrder(complaint_id=complaint.id, reference="WO-1"))
        add(
            WorkOrderRequiredSkill(
                work_order_id=work_order.id,
                skill_id=skill.id,
                requirement=SkillRequirement.REQUIRED,
            )
        )
        add(
            WorkOrderUpdate(
                work_order_id=work_order.id,
                author_user_id=technician.id,
                update_type=WorkUpdateType.OBSERVATION,
                description="The filter is blocked.",
            )
        )
        # Ended, so it is in no list of what is blocked.
        add(
            WorkOrderBlocker(
                work_order_id=work_order.id,
                reason=BlockerReason.NO_ACCESS,
                description="The cellar is locked.",
                reported_by_user_id=technician.id,
                ended_at=datetime.now(UTC),
                ended_by_user_id=technician.id,
                ended_how=BlockerEnd.BY_TECHNICIAN,
            )
        )
        submission = add(
            CompletionSubmission(
                work_order_id=work_order.id,
                version=1,
                submitted_by_user_id=technician.id,
                work_performed=["Cleaned the filter."],
                observations=[],
                parts_used=[],
                evidence_item_ids=[],
                validation_result=ValidationResult.INCOMPLETE,
                missing_fields=["observations", "outcome"],
            )
        )
        # Read, so it is in no number of what is new.
        notification = add(
            Notification(
                recipient_user_id=customer.id,
                role=Role.CUSTOMER,
                type=NotificationType.COMPLAINT_ACCEPTED,
                source_id=review.id,
                complaint_id=complaint.id,
                read_at=datetime.now(UTC),
            )
        )
        # Sent, so no job looks for it.
        add(
            NotificationEmail(
                notification_id=notification.id,
                status=EmailStatus.SENT,
                sent_at=datetime.now(UTC),
            )
        )
        add(
            CompletionReport(
                complaint_id=complaint.id,
                work_order_id=work_order.id,
                completion_submission_id=submission.id,
                approval_request_id=review.id,
                generator="rules-1",
                content={
                    "reference": complaint.reference,
                    "equipment": None,
                    "work_performed": ["Cleaned the filter."],
                    "parts_used": [],
                    "observations": [],
                },
                choices={},
                evidence_item_ids=[],
            )
        )
        add(
            TechnicianAssignment(
                work_order_id=work_order.id,
                technician_profile_id=profile.id,
                proposed_by_type=ActorType.WORKFLOW,
            )
        )
        add(
            EvidenceItem(
                complaint_id=complaint.id,
                work_order_id=work_order.id,
                submitted_by_user_id=technician.id,
                evidence_type=EvidenceType.PHOTO,
                storage_key=f"evidence/{uuid4()}",
                content_type="image/jpeg",
                size_bytes=1024,
                checksum_sha256="0" * 64,
                original_file_name="pump.jpg",
                submitted_role=Role.TECHNICIAN,
            )
        )
        workflow_run = add(
            WorkflowRun(
                complaint_id=complaint.id,
                run_number=1,
                run_kind=WorkflowRunKind.INITIAL,
            )
        )
        # Released: the tests of the workflow can take it at once.
        add(WorkflowLease(id=workflow_run.id, fencing_token=1))
        report = add(
            InvestigationReport(
                complaint_id=complaint.id,
                work_order_id=work_order.id,
                workflow_run_id=workflow_run.id,
                version=1,
                status=InvestigationStatus.PLAIN,
                summary="Asset: Pump. Automatic investigation is off.",
                findings={},
                evidence=[],
                searches=0,
                model_calls=0,
                input_tokens=0,
                output_tokens=0,
            )
        )
        add(
            TechnicianRecommendation(
                complaint_id=complaint.id,
                work_order_id=work_order.id,
                investigation_report_id=report.id,
                version=1,
                ranking_version="rules-1",
                candidates=[],
                ineligible_counts={},
                warnings=[],
                feedback=[],
            )
        )
        add(
            OutboxEvent(
                event_type="ComplaintCreated",
                aggregate_type="complaint",
                aggregate_id=complaint.id,
                payload={"complaint_id": str(complaint.id)},
                available_at=datetime.now(UTC),
            )
        )
        add(EventReceipt(event_id=world.ids[OutboxEvent], consumer="send_invitation"))
        job = add(
            ImportJob(
                type=ImportType.SKILLS,
                file_name="skills.csv",
                storage_key=f"imports/{world.organization_id}/{uuid4()}.csv",
                checksum_sha256="0" * 64,
                size_bytes=64,
                total_count=1,
                status=ImportStatus.CANCELLED,
                ended_at=datetime.now(UTC),
                created_by_user_id=admin.id,
            )
        )
        add(
            ImportRowRecord(
                import_job_id=job.id,
                row_number=2,
                natural_key="HVAC",
                action=RowAction.CREATE,
                warnings=[],
                errors=[],
                raw_values={"code": "HVAC"},
            )
        )
        document = add(
            KnowledgeDocument(title="Pump manual", doc_type=DocType.MANUAL, language="en")
        )
        add(KnowledgeDocumentModel(document_id=document.id, manufacturer="Acme", model="P-1"))
        version = add(
            KnowledgeDocVersion(
                document_id=document.id,
                number=1,
                file_name="pump.pdf",
                storage_key=f"knowledge/{world.organization_id}/{uuid4()}.pdf",
                checksum_sha256="0" * 64,
                size_bytes=64,
                uploaded_by_user_id=admin.id,
            )
        )
        check = add(
            IngestionJob(
                document_version_id=version.id,
                status=JobStatus.FAILED,
                stage=JobStage.VIRUS_SCAN,
                problem=JobProblem.SCANNER_UNAVAILABLE,
                ended_at=datetime.now(UTC),
            )
        )
        add(KnowledgePage(document_version_id=version.id, number=1, text="The pump stops."))
        add(
            KnowledgeChunk(
                document_version_id=version.id,
                ingestion_job_id=check.id,
                position=0,
                text="The pump stops.",
                context="[Pump manual]",
                section="",
                page_start=1,
                page_end=1,
                kind=PieceKind.TEXT,
                content_hash="0" * 64,
                embedding_model="fake",
            )
        )
        add(
            IdempotencyRecord(
                actor_type=ActorType.USER,
                actor_id=customer.id,
                operation="complaint.create",
                key="k-1",
                request_fingerprint="f" * 64,
            )
        )
        add(
            AuditEvent(
                actor_type=ActorType.USER,
                actor_id=customer.id,
                source=ActionSource.API,
                action="complaint.created",
                resource_type="complaint",
                resource_id=complaint.id,
                outcome="succeeded",
            )
        )
        add(AuditReason(text="It works again."))
        # Everything about it is done, so no regular job has to do anything.
        add(
            Erasure(
                kind=ErasureKind.PERSON,
                record_id=uuid4(),
                requested_at=datetime.now(UTC),
                finished_at=datetime.now(UTC),
                provider_done_at=datetime.now(UTC),
            )
        )
        uow.commit()
    return world
