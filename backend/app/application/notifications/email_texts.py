"""Every text of an email is here, so that it can be translated later (ADR 0015).

An email has only the reference, one sentence, and a link. It passes through servers of others
and lands on locked screens, so it never says what the problem is, or whom it is about.
"""

from collections.abc import Mapping
from datetime import datetime
from html import escape
from types import MappingProxyType
from zoneinfo import ZoneInfo

from app.application.notifications.email_ports import EmailContext, EmailMessage
from app.domain.notifications.enums import NotificationType
from app.domain.organizations.enums import Role

_N = NotificationType

# For each type the subject and the sentence. Only a reminder of "Is it fixed?" has a date.
TEXTS: Mapping[NotificationType, tuple[str, str]] = MappingProxyType(
    {
        _N.COMPLAINT_NOT_ACCEPTED: (
            "Your complaint was not accepted",
            "We did not accept your complaint.",
        ),
        _N.QUESTION_ASKED: (
            "We have a question for you",
            "We need an answer from you before we can go on.",
        ),
        _N.QUESTION_REMINDER: (
            "We are still waiting for your answer",
            "We still need an answer from you before we can go on.",
        ),
        _N.WORK_FINISHED: (
            "Is it fixed?",
            "The work is finished, please tell us if the problem is fixed.",
        ),
        _N.CONFIRMATION_REMINDER: (
            "Is it fixed?",
            "Please tell us if the problem is fixed, otherwise we close your complaint on {date}.",
        ),
        _N.COMPLAINT_CLOSED: (
            "Your complaint was closed",
            "We closed your complaint automatically because we did not hear from you.",
        ),
        _N.COMPLAINT_CANCELLED: (
            "Your complaint was cancelled",
            "We cancelled your complaint.",
        ),
        _N.CANCELLATION_REFUSED: (
            "Your complaint was not cancelled",
            "We refused your request to cancel, so the work goes on.",
        ),
        _N.REOPENING_REFUSED: (
            "Your complaint stays closed",
            "We did not open your complaint again.",
        ),
        _N.JOB_ASSIGNED: ("You have a new job", "A new job was assigned to you."),
        _N.JOB_CANCELLED: ("Your job was cancelled", "This job was cancelled."),
        _N.JOB_TAKEN_AWAY: ("This job is no longer yours", "This job was taken away from you."),
        _N.REPORT_RETURNED: (
            "Your report came back to you",
            "Your report needs a correction before we can accept it.",
        ),
        # Not that it is a safety risk: that would say something about the problem.
        _N.COMPLAINT_REPORTED: (
            "New complaint, please look now",
            "A new complaint needs your attention now.",
        ),
    }
)
OPEN = "Open it here"

_MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


def _day(at: datetime, time_zone: str) -> str:
    """Without ``strftime``: its names of the months depend on the server."""
    local = at.astimezone(ZoneInfo(time_zone))
    return f"{local.day} {_MONTHS[local.month - 1]} {local.year}"


def path_of(context: EmailContext) -> str:
    """The page in the web app, the same one that a click on the notification opens."""
    if context.role is Role.TECHNICIAN:
        if context.work_order_id is None:
            return "/technician/notifications"  # The job itself is closed for them.
        return f"/technician/jobs/{context.work_order_id}"
    if context.role is Role.ADMIN:
        if context.review_id is not None:
            return f"/admin/reviews/{context.review_id}"
        return f"/admin/complaints/{context.complaint_id}"
    return f"/customer/complaints/{context.complaint_id}"


def write_email(context: EmailContext, *, frontend_url: str) -> EmailMessage:
    """Always the same for the same facts: the provider compares it when it is sent again."""
    subject, sentence = TEXTS[context.facts.type]
    if context.facts.type is _N.CONFIRMATION_REMINDER:
        if context.facts.due_at is None:
            raise ValueError("this question always has a day on which the complaint closes")
        sentence = sentence.format(date=_day(context.facts.due_at, context.time_zone))
    link = frontend_url.rstrip("/") + path_of(context)
    return EmailMessage(
        to=context.address,
        subject=f"{context.reference}: {subject}",
        text=f"{context.reference}\n\n{sentence}\n\n{OPEN}: {link}\n",
        html=(
            '<!doctype html><html lang="en"><body>'
            f"<p><strong>{escape(context.reference)}</strong></p>"
            f"<p>{escape(sentence)}</p>"
            f'<p><a href="{escape(link)}">{OPEN}</a></p>'
            "</body></html>"
        ),
    )
