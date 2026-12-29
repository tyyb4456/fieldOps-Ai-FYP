"""Importing this package registers every table on ``Base.metadata``."""

from app.infrastructure.database.models.approvals import ApprovalDecision, ApprovalRequest
from app.infrastructure.database.models.artifacts import (
    InvestigationReport,
    TechnicianRecommendation,
)
from app.infrastructure.database.models.assets import Asset, AssetType, AssetTypeSkill
from app.infrastructure.database.models.complaints import (
    Complaint,
    ComplaintNote,
    ComplaintStatusHistory,
    ReferenceCounter,
)
from app.infrastructure.database.models.conversations import (
    AgentRun,
    AgentRunEvent,
    Conversation,
    Message,
    PreparedAction,
    ToolExecution,
)
from app.infrastructure.database.models.identity import (
    CustomerAccount,
    CustomerAccountMember,
    Organization,
    OrganizationMember,
    TechnicianProfile,
    User,
    UserInvitation,
)
from app.infrastructure.database.models.imports import ImportJob, ImportRowRecord
from app.infrastructure.database.models.information_requests import (
    InformationRequest,
    InformationResponse,
)
from app.infrastructure.database.models.knowledge import (
    IngestionJob,
    KnowledgeChunk,
    KnowledgeDocument,
    KnowledgeDocumentModel,
    KnowledgeDocVersion,
    KnowledgePage,
)
from app.infrastructure.database.models.notifications import Notification, NotificationEmail
from app.infrastructure.database.models.reliability import (
    ApiMinute,
    AuditEvent,
    BackgroundSign,
    EventReceipt,
    IdempotencyRecord,
    OutboxEvent,
    Restore,
    TaskFailure,
    WorkflowLease,
    WorkflowRun,
)
from app.infrastructure.database.models.retention import (
    AuditReason,
    Erasure,
    RetentionDay,
    RetentionSwitch,
)
from app.infrastructure.database.models.technicians import (
    ServiceRegion,
    Skill,
    TechnicianRegion,
    TechnicianSkill,
    TechnicianTimeOff,
    TechnicianWorkHours,
)
from app.infrastructure.database.models.work_orders import (
    CompletionReport,
    CompletionSubmission,
    EvidenceItem,
    TechnicianAssignment,
    WorkOrder,
    WorkOrderBlocker,
    WorkOrderRequiredSkill,
    WorkOrderUpdate,
)

__all__ = [
    "AgentRun",
    "AgentRunEvent",
    "ApiMinute",
    "ApprovalDecision",
    "ApprovalRequest",
    "Asset",
    "AssetType",
    "AssetTypeSkill",
    "AuditEvent",
    "AuditReason",
    "BackgroundSign",
    "Complaint",
    "ComplaintNote",
    "ComplaintStatusHistory",
    "CompletionReport",
    "CompletionSubmission",
    "Conversation",
    "CustomerAccount",
    "CustomerAccountMember",
    "Erasure",
    "EventReceipt",
    "EvidenceItem",
    "IdempotencyRecord",
    "ImportJob",
    "ImportRowRecord",
    "InformationRequest",
    "InformationResponse",
    "IngestionJob",
    "InvestigationReport",
    "KnowledgeChunk",
    "KnowledgeDocVersion",
    "KnowledgeDocument",
    "KnowledgeDocumentModel",
    "KnowledgePage",
    "Message",
    "Notification",
    "NotificationEmail",
    "Organization",
    "OrganizationMember",
    "OutboxEvent",
    "PreparedAction",
    "ReferenceCounter",
    "Restore",
    "RetentionDay",
    "RetentionSwitch",
    "ServiceRegion",
    "Skill",
    "TaskFailure",
    "TechnicianAssignment",
    "TechnicianProfile",
    "TechnicianRecommendation",
    "TechnicianRegion",
    "TechnicianSkill",
    "TechnicianTimeOff",
    "TechnicianWorkHours",
    "ToolExecution",
    "User",
    "UserInvitation",
    "WorkOrder",
    "WorkOrderBlocker",
    "WorkOrderRequiredSkill",
    "WorkOrderUpdate",
    "WorkflowLease",
    "WorkflowRun",
]
