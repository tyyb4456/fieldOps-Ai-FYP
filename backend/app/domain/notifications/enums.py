"""What a person hears of (ADR 0015)."""

from enum import StrEnum


class NotificationType(StrEnum):
    """What happened, and to whom it matters. The words are in the app, so that they can be
    translated. A new type needs a role in ``rules.ROLES``."""

    # For customers.
    COMPLAINT_ACCEPTED = "complaint_accepted"
    COMPLAINT_NOT_ACCEPTED = "complaint_not_accepted"
    QUESTION_ASKED = "question_asked"
    TECHNICIAN_ASSIGNED = "technician_assigned"
    WORK_STARTED = "work_started"
    # The report can be read, and we ask "Is it fixed?".
    WORK_FINISHED = "work_finished"
    COMPLAINT_CLOSED = "complaint_closed"
    COMPLAINT_CANCELLED = "complaint_cancelled"
    CANCELLATION_REFUSED = "cancellation_refused"
    REOPENING_REFUSED = "reopening_refused"

    # For the technician of the job.
    JOB_ASSIGNED = "job_assigned"
    JOB_CANCELLED = "job_cancelled"
    JOB_TAKEN_AWAY = "job_taken_away"
    REPORT_RETURNED = "report_returned"
    REPORT_INCOMPLETE = "report_incomplete"

    # For admins.
    COMPLAINT_REPORTED = "complaint_reported"
    TECHNICIAN_NEEDED = "technician_needed"
    REPORT_SUBMITTED = "report_submitted"
    CANCELLATION_REQUESTED = "cancellation_requested"
    COMPLAINT_REOPENED = "complaint_reopened"
    JOB_BLOCKED = "job_blocked"
    COMPLAINT_COMPLETED = "complaint_completed"
