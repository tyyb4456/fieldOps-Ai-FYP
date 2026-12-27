"""The permission catalog and what each role may do. Doc 04 §6 owns both; this is the copy in code.

A permission is only the first check. Whether the actor may touch one particular
record is checked separately, against the database (Doc 04 §7).
"""

from collections.abc import Iterable, Mapping
from enum import StrEnum
from types import MappingProxyType

from app.domain.organizations.enums import Role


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
    COMPLAINT_UPDATE = "complaint:update"
    ASSIGNMENT_PROPOSE = "assignment:propose"
    ASSIGNMENT_APPROVE = "assignment:approve"
    ASSIGNMENT_REJECT = "assignment:reject"
    WORK_ORDER_CREATE = "work_order:create"
    WORK_ORDER_READ_ALL = "work_order:read_all"
    WORK_ORDER_READ_ASSIGNED = "work_order:read_assigned"
    WORK_ORDER_UPDATE_ASSIGNED = "work_order:update_assigned"
    EVIDENCE_UPLOAD_ASSIGNED = "evidence:upload_assigned"
    REPORT_REVIEW = "report:review"
    USER_MANAGE = "user:manage"
    CONVERSATION_CREATE = "conversation:create"
    CONVERSATION_READ_OWN = "conversation:read_own"
    NOTIFICATION_READ_OWN = "notification:read_own"
    KNOWLEDGE_READ = "knowledge:read"
    KNOWLEDGE_MANAGE = "knowledge:manage"
    INFORMATION_REQUEST_READ = "information_request:read"
    INFORMATION_REQUEST_RESPOND = "information_request:respond"
    INFORMATION_REQUEST_CREATE = "information_request:create"
    SETUP_READ = "setup:read"
    SETUP_MANAGE = "setup:manage"
    AVAILABILITY_UPDATE_OWN = "availability:update_own"
    LIFECYCLE_ADVANCE = "lifecycle:advance"
    COMPLAINT_AUTO_CLOSE = "complaint:auto_close"
    INFORMATION_REQUEST_REMIND = "information_request:remind"


ROLE_PERMISSIONS: Mapping[Role, frozenset[Permission]] = MappingProxyType(
    {
        Role.CUSTOMER: frozenset(
            {
                Permission.COMPLAINT_CREATE,
                Permission.COMPLAINT_READ_OWN,
                Permission.COMPLAINT_UPDATE_OWN,
                Permission.COMPLAINT_CANCEL_OWN,
                Permission.COMPLAINT_RESOLVE_OWN,
                Permission.CONVERSATION_CREATE,
                Permission.CONVERSATION_READ_OWN,
                Permission.NOTIFICATION_READ_OWN,
                Permission.KNOWLEDGE_READ,
                Permission.INFORMATION_REQUEST_READ,
                Permission.INFORMATION_REQUEST_RESPOND,
            }
        ),
        Role.TECHNICIAN: frozenset(
            {
                Permission.COMPLAINT_READ_ASSIGNED,
                Permission.WORK_ORDER_READ_ASSIGNED,
                Permission.WORK_ORDER_UPDATE_ASSIGNED,
                Permission.EVIDENCE_UPLOAD_ASSIGNED,
                Permission.AVAILABILITY_UPDATE_OWN,
                Permission.CONVERSATION_CREATE,
                Permission.CONVERSATION_READ_OWN,
                Permission.NOTIFICATION_READ_OWN,
                Permission.KNOWLEDGE_READ,
                Permission.INFORMATION_REQUEST_READ,
                Permission.INFORMATION_REQUEST_RESPOND,
            }
        ),
        Role.ADMIN: frozenset(
            {
                Permission.COMPLAINT_READ_ALL,
                Permission.COMPLAINT_APPROVE,
                Permission.COMPLAINT_REJECT,
                Permission.COMPLAINT_REQUEST_CHANGES,
                Permission.COMPLAINT_CANCEL,
                Permission.COMPLAINT_UPDATE,
                Permission.ASSIGNMENT_PROPOSE,
                Permission.ASSIGNMENT_APPROVE,
                Permission.ASSIGNMENT_REJECT,
                Permission.WORK_ORDER_READ_ALL,
                Permission.REPORT_REVIEW,
                Permission.USER_MANAGE,
                Permission.SETUP_READ,
                Permission.SETUP_MANAGE,
                Permission.CONVERSATION_CREATE,
                Permission.CONVERSATION_READ_OWN,
                Permission.NOTIFICATION_READ_OWN,
                Permission.KNOWLEDGE_READ,
                Permission.KNOWLEDGE_MANAGE,
                Permission.INFORMATION_REQUEST_READ,
                Permission.INFORMATION_REQUEST_CREATE,
            }
        ),
    }
)

# Each of these lets a person read complaints. Which ones is checked against the database.
READ_COMPLAINTS = frozenset(
    {
        Permission.COMPLAINT_READ_OWN,
        Permission.COMPLAINT_READ_ASSIGNED,
        Permission.COMPLAINT_READ_ALL,
    }
)

# Reaches every complaint and work order of the organization, not only some of them.
ALL_COMPLAINTS = frozenset(
    {
        Permission.COMPLAINT_READ_ALL,
        Permission.LIFECYCLE_ADVANCE,
        Permission.COMPLAINT_AUTO_CLOSE,
        Permission.INFORMATION_REQUEST_REMIND,
    }
)

# Granted to narrowly scoped system and workflow actors, never to a person (Doc 04 §10).
WORKFLOW_PERMISSIONS = frozenset({Permission.WORK_ORDER_CREATE, Permission.LIFECYCLE_ADVANCE})
AUTO_CLOSE_PERMISSIONS = frozenset({Permission.COMPLAINT_AUTO_CLOSE})
REMINDER_PERMISSIONS = frozenset({Permission.INFORMATION_REQUEST_REMIND})
SYSTEM_ONLY_PERMISSIONS = WORKFLOW_PERMISSIONS | AUTO_CLOSE_PERMISSIONS | REMINDER_PERMISSIONS


def permissions_for(roles: Iterable[Role]) -> frozenset[Permission]:
    """A person with several roles gets the permissions of each."""
    return frozenset[Permission]().union(*(ROLE_PERMISSIONS[role] for role in roles))
