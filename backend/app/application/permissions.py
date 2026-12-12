"""The permission catalog. Doc 04 §6 owns the names; this is its copy in code.

Which role has which permission is decided in Phase 2 (Doc 12).
"""

from enum import StrEnum


class Permission(StrEnum):
    COMPLAINT_CREATE = "complaint:create"
    COMPLAINT_READ_OWN = "complaint:read_own"
    COMPLAINT_READ_ASSIGNED = "complaint:read_assigned"
    COMPLAINT_READ_ALL = "complaint:read_all"
    COMPLAINT_APPROVE = "complaint:approve"
    COMPLAINT_REJECT = "complaint:reject"
    COMPLAINT_REQUEST_CHANGES = "complaint:request_changes"
    COMPLAINT_UPDATE_OWN = "complaint:update_own"
    COMPLAINT_CANCEL_OWN = "complaint:cancel_own"
    COMPLAINT_RESOLVE_OWN = "complaint:resolve_own"
    COMPLAINT_CANCEL = "complaint:cancel"
    ASSIGNMENT_PROPOSE = "assignment:propose"
    ASSIGNMENT_APPROVE = "assignment:approve"
    ASSIGNMENT_REJECT = "assignment:reject"
    WORK_ORDER_CREATE = "work_order:create"
    WORK_ORDER_READ_ASSIGNED = "work_order:read_assigned"
    WORK_ORDER_UPDATE_ASSIGNED = "work_order:update_assigned"
    EVIDENCE_UPLOAD_ASSIGNED = "evidence:upload_assigned"
    REPORT_REVIEW = "report:review"
    USER_MANAGE = "user:manage"
    CONVERSATION_CREATE = "conversation:create"
    CONVERSATION_READ_OWN = "conversation:read_own"
    KNOWLEDGE_READ = "knowledge:read"
    KNOWLEDGE_MANAGE = "knowledge:manage"
    INFORMATION_REQUEST_READ = "information_request:read"
    INFORMATION_REQUEST_RESPOND = "information_request:respond"
    INFORMATION_REQUEST_CREATE = "information_request:create"
    SETUP_READ = "setup:read"
    SETUP_MANAGE = "setup:manage"
    AVAILABILITY_UPDATE_OWN = "availability:update_own"
