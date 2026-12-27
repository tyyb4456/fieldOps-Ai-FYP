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
    # Once, when a question of us has waited for some days.
    QUESTION_REMINDER = "question_reminder"
    # The same for "Is it fixed?", with the day on which the complaint closes by itself.
    CONFIRMATION_REMINDER = "confirmation_reminder"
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


class EmailStatus(StrEnum):
    PENDING = "pending"
    # The provider has accepted it. Nobody tells us whether it arrived.
    SENT = "sent"
    FAILED = "failed"
    # Not sent on purpose. ``EmailSkip`` says why.
    SKIPPED = "skipped"


class EmailSkip(StrEnum):
    """Why an email was not sent, although nothing went wrong."""

    # EMAIL_SENDER is off on this server.
    SENDER_OFF = "sender_off"
    # Not in EMAIL_ONLY_TO, or an address of example.com.
    ADDRESS_NOT_ALLOWED = "address_not_allowed"
    # The person does not want emails.
    SWITCHED_OFF = "switched_off"
    # They can no longer sign in, or lost the role, the customer account, or the job.
    NO_ACCESS = "no_access"
    # It has been dealt with meanwhile, for example a question that was answered.
    OUTDATED = "outdated"


class EmailProblem(StrEnum):
    """Why an email failed, as far as an admin can do something with it."""

    # There was no clear answer, so it may have arrived.
    UNCLEAR = "unclear"
    # No answer, also after several attempts.
    SERVICE_UNAVAILABLE = "service_unavailable"
    # It waited for days, for example because no worker was running.
    TOO_OLD = "too_old"
    REFUSED = "refused"
