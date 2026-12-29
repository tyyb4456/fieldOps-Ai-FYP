"""All data that the app keeps: what is in it about people, how long it stays, and what happens then
(ADR 0016). ``python -m app.commands retention list`` shows it.

This is the one list. A test fails when a table or a column with text is not in it, so nobody can
add a place for personal data without a decision about it. The search after a deletion on request
reads the same list.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum


class Holds(StrEnum):
    """What a column with text has in it."""

    # Codes, IDs, numbers and words of our own programs. Never something that a person has typed.
    OURS = "ours"
    # What people write, and what is made from it. It can be about anybody.
    WORDS = "words"
    # Who somebody is and how to reach them: names, addresses, numbers.
    CONTACT = "contact"
    # Manuals and lists of the organization. No personal data is expected there.
    LISTS = "lists"


class Rule(StrEnum):
    """How long, since when, and what then. The words are for people."""

    COMPLAINT = "24 months after the end of the complaint: the words are emptied, the row stays"
    COMPLAINT_ROW = "24 months after the end of the complaint: deleted"
    REPORT = "stays, as the history of the equipment; emptied on request"
    FILE = "24 months after the end of the complaint: the file, its preview and the row are deleted"
    CHAT = (
        "24 months after the end of the complaint, and 30 days after the last message: deleted;"
        " a chat without a complaint 24 months after its last message"
    )
    RUN_EVENTS = "24 hours after the end of the answer: deleted"
    NOTIFICATION = "90 days: deleted"
    IMPORT = "30 days after the end of the import: the file and the rows are deleted"
    AUDIT = "36 months: deleted"
    REASON = "24 months: deleted"
    EVENT = "30 days after it was sent: deleted, together with its receipts"
    REPEAT = "30 days: deleted; those of a workflow only after it has ended"
    FAILURE = "30 days after it was solved: deleted; an open one stays"
    LEAVE = "12 months after its last day: deleted"
    UNTIL_ASKED = "stays until somebody asks: then it is emptied"
    TECHNICIAN = "as long as the technician; deleted on request"
    WITH_COMPLAINT = "stays with the complaint; nothing about people"
    ADMINS_DECIDE = "an admin decides; nothing about people is expected"
    STAYS = "stays; nothing about people"
    COUNTS = "30 days: deleted"
    MINUTES = "1 day: deleted; only numbers"


@dataclass(frozen=True, slots=True)
class Table:
    rule: Rule
    # Every column with text or JSON. The others are IDs, numbers, times and fixed values.
    columns: Mapping[str, Holds] = field(default_factory=dict)


O, W, C, L = Holds.OURS, Holds.WORDS, Holds.CONTACT, Holds.LISTS  # noqa: E741
R = Rule

TABLES: Mapping[str, Table] = {
    # --- Complaints and jobs ----------------------------------------------------------------
    "complaints": Table(
        R.COMPLAINT,
        {
            "reference": O,
            "description": W,
            "summary": W,
            "symptoms": W,
            "cancel_reason_text": W,
        },
    ),
    "complaint_status_history": Table(R.COMPLAINT, {"reason": W, "correlation_id": O}),
    "complaint_notes": Table(R.COMPLAINT_ROW, {"body": W, "evidence_item_ids": O}),
    "approval_requests": Table(R.COMPLAINT, {"reason": W, "closed_reason": W}),
    "approval_decisions": Table(R.COMPLAINT, {"reason": W}),
    "work_orders": Table(R.COMPLAINT, {"reference": O, "instructions": W}),
    "work_order_required_skills": Table(R.STAYS),
    "technician_assignments": Table(R.COMPLAINT, {"rationale": W, "criteria_snapshot": W}),
    "work_order_updates": Table(R.COMPLAINT_ROW, {"description": W, "unit": W}),
    "work_order_blockers": Table(R.COMPLAINT, {"description": W}),
    "completion_submissions": Table(
        R.COMPLAINT,
        {
            "work_performed": W,
            "observations": W,
            "parts_used": W,
            "outcome_explanation": W,
            "technician_notes": W,
            "evidence_item_ids": O,
            "missing_fields": O,
        },
    ),
    "completion_reports": Table(
        R.REPORT, {"generator": O, "content": W, "choices": O, "evidence_item_ids": O}
    ),
    "information_requests": Table(R.COMPLAINT, {"prompt": W, "fields": W}),
    "information_responses": Table(R.COMPLAINT, {"answers": W, "evidence_item_ids": O}),
    "investigation_reports": Table(
        R.COMPLAINT, {"summary": W, "findings": W, "evidence": W, "model": O}
    ),
    "technician_recommendations": Table(
        R.COMPLAINT,
        {
            "ranking_version": O,
            "candidates": W,
            "ineligible_counts": O,
            "warnings": O,
            "feedback": W,
        },
    ),
    "evidence_items": Table(
        R.FILE,
        {
            "storage_key": O,
            "content_type": O,
            "checksum_sha256": O,
            "description": W,
            "original_file_name": W,
        },
    ),
    "workflow_runs": Table(
        R.WITH_COMPLAINT,
        {"graph_version": O, "current_stage": O, "waiting_for": O, "last_error_code": O},
    ),
    "workflow_leases": Table(R.WITH_COMPLAINT, {"owner": O}),
    # --- Chats ------------------------------------------------------------------------------
    "conversations": Table(R.CHAT, {"channel": O, "title": W}),
    "messages": Table(R.CHAT, {"content": W, "structured_content": O}),
    "agent_runs": Table(R.CHAT, {"responder": O, "model": O, "prompt_version": O, "request_id": O}),
    "tool_executions": Table(R.CHAT, {"tool_name": O, "arguments": O, "error_code": O}),
    "prepared_actions": Table(R.CHAT, {"content": W, "error_code": O, "error_details": O}),
    "agent_run_events": Table(R.RUN_EVENTS, {"payload": W}),
    # --- People, customers and their equipment ----------------------------------------------
    "users": Table(R.UNTIL_ASKED, {"clerk_user_id": C, "email": C, "display_name": C, "phone": C}),
    "organization_members": Table(R.UNTIL_ASKED),
    "customer_accounts": Table(
        R.UNTIL_ASKED,
        {"account_ref": C, "name": C, "contact_email": C, "contact_phone": C, "address": C},
    ),
    "customer_account_members": Table(R.UNTIL_ASKED),
    "user_invitations": Table(
        R.UNTIL_ASKED,
        {"email": C, "clerk_invitation_id": C, "last_error_class": O, "claimed_by": O},
    ),
    "assets": Table(
        R.UNTIL_ASKED,
        {
            "external_ref": C,
            "manufacturer": L,
            "model": L,
            "serial_number": C,
            "site_address": C,
            "location": C,
            "notes": W,
        },
    ),
    "technician_profiles": Table(R.UNTIL_ASKED, {"employee_ref": C, "time_zone": O}),
    "technician_skills": Table(R.TECHNICIAN),
    "technician_regions": Table(R.TECHNICIAN),
    "technician_work_hours": Table(R.TECHNICIAN),
    "technician_time_off": Table(R.LEAVE, {"note": W}),
    # --- What people hear of ----------------------------------------------------------------
    "notifications": Table(R.NOTIFICATION),
    "notification_emails": Table(
        R.NOTIFICATION, {"reason": O, "provider_message_id": O, "claimed_by": O}
    ),
    # --- Imports ----------------------------------------------------------------------------
    "import_jobs": Table(
        R.IMPORT, {"file_name": W, "storage_key": O, "checksum_sha256": O, "claimed_by": O}
    ),
    "import_rows": Table(
        R.IMPORT,
        {"natural_key": C, "warnings": W, "errors": W, "raw_values": C, "target_state": O},
    ),
    # --- The record of what was done --------------------------------------------------------
    "audit_events": Table(
        R.AUDIT,
        # ``reason`` has only our own codes since migration 0040, and ``changes`` no name and no
        # number of a person or a customer. Older entries can have them, and stay as they are.
        {"action": O, "resource_type": O, "reason": O, "changes": L, "request_id": O},
    ),
    "audit_reasons": Table(R.REASON, {"text": W}),
    "erasures": Table(R.STAYS, {"clerk_user_id": C, "clerk_invitation_ids": C}),
    # --- Our own work -----------------------------------------------------------------------
    "outbox_events": Table(
        R.EVENT,
        {
            "event_type": O,
            "aggregate_type": O,
            "payload": O,
            "claimed_by": O,
            "last_error": O,
            "correlation_id": O,
        },
    ),
    "event_receipts": Table(R.EVENT, {"consumer": O}),
    "idempotency_records": Table(
        R.REPEAT, {"operation": O, "key": O, "request_fingerprint": O, "result": O}
    ),
    "task_failures": Table(
        R.FAILURE, {"task_name": O, "failure_key": O, "reference": O, "error_class": O}
    ),
    "background_signs": Table(R.STAYS, {"name": O}),
    "api_minutes": Table(R.MINUTES),
    "restores": Table(R.STAYS, {"backup": O}),
    "retention_switch": Table(R.STAYS, {"name": O, "stopped": O}),
    "retention_days": Table(R.COUNTS, {"kind": O}),
    # --- Lists and manuals of an organization -----------------------------------------------
    "organizations": Table(R.STAYS, {"name": L, "time_zone": O, "settings": O}),
    "reference_counters": Table(R.STAYS, {"prefix": O}),
    "skill_catalog": Table(R.STAYS, {"code": L, "name": L, "description": L}),
    "service_regions": Table(R.STAYS, {"code": L, "name": L}),
    "asset_types": Table(R.STAYS, {"code": L, "name": L}),
    "asset_type_skills": Table(R.STAYS),
    "knowledge_documents": Table(R.ADMINS_DECIDE, {"title": L, "publisher": L, "language": O}),
    "knowledge_document_models": Table(R.ADMINS_DECIDE, {"manufacturer": L, "model": L}),
    "knowledge_doc_versions": Table(
        R.ADMINS_DECIDE,
        {
            "revision": L,
            "file_name": L,
            "storage_key": O,
            "checksum_sha256": O,
            "revoke_reason": W,
        },
    ),
    "knowledge_pages": Table(R.ADMINS_DECIDE, {"text": L}),
    "knowledge_chunks": Table(
        R.ADMINS_DECIDE,
        {
            "text": L,
            "context": L,
            "section": L,
            "content_hash": O,
            "embedding_model": O,
            "content_tsv": L,
        },
    ),
    "ingestion_jobs": Table(R.ADMINS_DECIDE, {"claimed_by": O}),
}

# Outside of the tables of the app.
ELSEWHERE: Mapping[str, str] = {
    "checkpoints of the workflow (schema langgraph)": "30 days after its end: deleted; only IDs."
    " Those of a failed workflow stay until somebody has looked at it",
    "files without a row": "7 days: deleted",
    "files that were only half written": "24 hours: deleted",
    "backups": "BACKUP_KEEP_DAYS (30 days), encrypted; the newest three always stay",
    "requests for a deletion, next to the backups": "12 months, only IDs",
    "logs": "30 days, only IDs, and the addresses of refused requests (infra/server/journald.conf)",
    "Clerk": "the account and the invitations, until somebody asks",
    "Resend": "the emails, 30 days, in the USA",
}


def columns_with(*holds: Holds) -> list[tuple[str, str]]:
    return [
        (table, column)
        for table, known in TABLES.items()
        for column, one in known.columns.items()
        if one in holds
    ]
