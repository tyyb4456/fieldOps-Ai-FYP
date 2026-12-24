"""The assistant prepares what a technician sends about a job: a blocker, photos and files, the
answer to a question, or the report (ADR 0013, Part C).

Nothing is sent here: no status, no audit, no outbox event. A card waits in the chat, and only
the technician's click sends it. Every text is found in the technician's own messages, as in
``quoted_work``, or was written down on the job before. Whether the problem is fixed is never
taken from there: the technician must have said it in this chat, and the card shows where.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import ClassVar
from uuid import UUID

from app.application.context import ActorContext
from app.application.conversations.action_ports import NewAction
from app.application.conversations.actions import Place, Prepared, put_card
from app.application.conversations.ports import MessageRecord
from app.application.conversations.quoted_notes import (
    Quote,
    find_quote,
    join_quotes,
    plain,
    written_messages,
)
from app.application.conversations.quoted_work import (
    check_job_of_message,
    check_under_way,
    is_saved,
    job_to_write_to,
)
from app.application.conversations.reports import SavedLine
from app.application.conversations.technician_cards import (
    as_content,
    basis_now,
    job_effect,
    open_question,
    report_lines,
)
from app.application.information_requests.ports import InformationRequestRecord
from app.application.permissions import Permission
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.application.work_orders.ports import SubmissionRecord, WorkUpdateRecord
from app.application.work_orders.readiness import readiness_of
from app.application.work_orders.technician import OwnWork, lock_own_work
from app.common.exceptions import (
    AlreadyBlockedError,
    InformationRequestNotOpenError,
    InvalidInputError,
    MissingFieldsError,
    PermissionDeniedError,
)
from app.domain.conversations.actions import OPEN_FOR, ActionKind
from app.domain.information_requests.fields import Answer, check_answers
from app.domain.organizations.enums import Role
from app.domain.work_orders.completion import (
    CompletionContent,
    as_facts,
    clean_content,
    missing_fields,
    with_answers,
)
from app.domain.work_orders.enums import BlockerReason, CompletionOutcome, WorkUpdateType
from app.domain.work_orders.rules import check_blocker

# The end of a sentence. The point in "2.5" is none.
_END = re.compile(r"[.!?\u061f\u06d4]+(?=\s|\Z)|\n")
_QUESTION = ("?", "\u061f")
_LISTS: Mapping[str, WorkUpdateType] = {
    "work_performed": WorkUpdateType.WORK_PERFORMED,
    "observations": WorkUpdateType.OBSERVATION,
    "parts_used": WorkUpdateType.PART_USED,
}


@dataclass(frozen=True, slots=True, kw_only=True)
class PreparedWork:
    prepared: Prepared
    job: str
    # What the card shows, whole.
    lines: Sequence[SavedLine]


@dataclass(frozen=True, slots=True, kw_only=True)
class StillMissing:
    """No card was made: the technician has not said everything yet."""

    job: str
    # The keys of ``missing_fields``.
    fields: Sequence[str]


@dataclass(frozen=True, slots=True, kw_only=True)
class WantedReport:
    """What the model points to: exact parts of the technician's messages. What was written down
    on the job is there already."""

    job: str | None = None
    work_performed: Sequence[str] = ()
    observations: Sequence[str] = ()
    parts_used: Sequence[str] = ()
    technician_notes: Sequence[str] = ()
    # None: the technician has not said it.
    fixed: bool | None = None
    # Where they have said it.
    fixed_words: str | None = None
    why_not_fixed: str | None = None


# --- The technician's words -----------------------------------------------------------------


def _own_words(text: str, written: Sequence[MessageRecord], work: OwnWork, field: str) -> Quote:
    found = find_quote(text, written)
    if found is None:
        raise InvalidInputError(
            f"No card was made. {field} must be copied exactly from a message that the technician"
            " wrote in this chat, without a change and without a translation.",
            details={"field": field},
        )
    check_job_of_message(found, work.work_order)
    return found


def sentence_of(quote: Quote) -> str:
    """The whole sentence, so that nobody can leave out a "not" at its beginning or end."""
    content = quote.message.content
    ends = [found.end() for found in _END.finditer(content)]
    start = max((end for end in ends if end <= quote.start), default=0)
    end = min((end for end in ends if end >= quote.end), default=len(content))
    return content[start:end].strip()


def _lines(quote: Quote) -> list[str]:
    return [line for one in quote.text.splitlines() if (line := one.strip())]


def _said(
    wanted: WantedReport, written: Sequence[MessageRecord], work: OwnWork
) -> tuple[CompletionOutcome, str] | None:
    """Whether it is fixed, and the sentence that says so. None: they have not said it."""
    if wanted.fixed is None:
        if wanted.fixed_words is not None:
            raise InvalidInputError(
                "No card was made. Say in fixed what the technician means with fixed_words.",
                details={"field": "fixed"},
            )
        return None
    if wanted.fixed_words is None:
        raise InvalidInputError(
            "No card was made. fixed needs fixed_words: the words with which the technician said"
            " it. If they have not said it, leave out fixed and ask them.",
            details={"field": "fixed_words"},
        )
    quote = _own_words(wanted.fixed_words, written, work, "fixed_words")
    sentence = sentence_of(quote)
    if sentence.endswith(_QUESTION):
        raise InvalidInputError(
            "No card was made. The technician asked this and did not say it. Ask them whether the"
            " problem is fixed.",
            details={"field": "fixed_words"},
        )
    started = work.assignment.started_at
    if started is not None and quote.message.created_at < started:
        raise InvalidInputError(
            "No card was made. The technician wrote this before the work on this job started. Ask"
            " them whether the problem is fixed.",
            details={"field": "fixed_words"},
        )
    return CompletionOutcome.FIXED if wanted.fixed else CompletionOutcome.NOT_FIXED, sentence


def _is_there(
    quote: Quote,
    field: str,
    entries: Sequence[str],
    updates: Sequence[WorkUpdateRecord],
    last: SubmissionRecord | None,
) -> bool:
    """It was written down or reported before. The same part can be used again later."""
    if field == "parts_used":
        reported = last is not None and quote.message.created_at <= last.created_at
        if not reported:
            return is_saved(quote, WorkUpdateType.PART_USED, updates)
    elif is_saved(quote, _LISTS[field], updates):
        return True
    return plain(quote.text) in {plain(entry) for entry in entries}


@dataclass(frozen=True, slots=True, kw_only=True)
class _Filled:
    content: CompletionContent
    said: str | None
    # The fields for which the technician has said something now.
    given: frozenset[str]


def _fill(
    start: CompletionContent,
    wanted: WantedReport,
    written: Sequence[MessageRecord],
    work: OwnWork,
    updates: Sequence[WorkUpdateRecord],
    last: SubmissionRecord | None,
) -> _Filled:
    """``start``, and behind it what the technician has said, word for word."""
    given: set[str] = set()
    changes: dict[str, tuple[str, ...]] = {}
    for field in _LISTS:
        entries = list(getattr(start, field))
        for text in getattr(wanted, field):
            quote = _own_words(text, written, work, field)
            given.add(field)
            if not _is_there(quote, field, entries, updates, last):
                entries += _lines(quote)
        changes[field] = tuple(entries)
    notes = start.technician_notes
    for text in wanted.technician_notes:
        quote = _own_words(text, written, work, "technician_notes")
        given.add("technician_notes")
        if plain(quote.text) not in plain(notes or ""):
            notes = quote.text if notes is None else f"{notes}\n{quote.text}"
    outcome, explanation, sentence = start.outcome, start.outcome_explanation, None
    said = _said(wanted, written, work)
    if said is not None:
        outcome, sentence = said
        given.add("outcome")
        explanation = None
    if wanted.why_not_fixed is not None:
        if outcome is CompletionOutcome.FIXED:
            raise InvalidInputError(
                "No card was made. why_not_fixed is only for a problem that is not fixed.",
                details={"field": "why_not_fixed"},
            )
        explanation = _own_words(wanted.why_not_fixed, written, work, "why_not_fixed").text
        given.add("outcome_explanation")
    content = CompletionContent(
        **changes,
        outcome=outcome,
        outcome_explanation=explanation,
        technician_notes=notes,
    )
    return _Filled(content=clean_content(content), said=sentence, given=frozenset(given))


# --- Preparing ------------------------------------------------------------------------------


class _PrepareWork:
    """Only in a technician's chat, and only about their own job. In a chat about a job, only
    about this one."""

    required_permission: ClassVar[Permission]

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    @staticmethod
    def _lock(uow: UnitOfWork, actor: ActorContext, place: Place, job: str | None) -> OwnWork:
        """Locked, although nothing changes: the card points to the job, and a click elsewhere
        locks it in the same order."""
        conversation = uow.conversations.get(place.conversation_id)
        if conversation.role is not Role.TECHNICIAN:
            raise PermissionDeniedError()
        return lock_own_work(uow, actor, job_to_write_to(uow, conversation, job).id)

    @staticmethod
    def _put(
        uow: UnitOfWork,
        actor: ActorContext,
        place: Place,
        work: OwnWork,
        kind: ActionKind,
        content: Mapping[str, object],
        lines: Sequence[SavedLine],
        question: InformationRequestRecord | None = None,
    ) -> PreparedWork:
        job = work.work_order
        new = NewAction(
            conversation_id=place.conversation_id,
            run_id=place.run_id,
            kind=kind,
            complaint_id=work.complaint.id,
            information_request_id=None if question is None else question.id,
            work_order_id=job.id,
            content={
                **content,
                "basis": as_content(basis_now(uow, job.id, work.assignment.id)),
            },
            expires_at=datetime.now(UTC) + OPEN_FOR,
        )
        effect = job_effect(uow, actor, new, question)
        prepared = put_card(
            uow, place, new, effect, reference=work.complaint.reference, job=job.reference
        )
        return PreparedWork(prepared=prepared, job=job.reference, lines=lines)


class PrepareBlocker(_PrepareWork):
    required_permission: ClassVar[Permission] = Permission.WORK_ORDER_UPDATE_ASSIGNED

    def execute(
        self,
        actor: ActorContext,
        place: Place,
        answered_message_id: UUID,
        *,
        reason: BlockerReason,
        texts: Sequence[str],
        job: str | None,
    ) -> PreparedWork:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            work = self._lock(uow, actor, place, job)
            if uow.work.open_blocker(work.work_order.id) is not None:
                raise AlreadyBlockedError(
                    "No card was made. Our team knows already that the technician cannot go on with"
                    f" {work.work_order.reference}. If it is something else now, the technician"
                    " ends the old one on the page of the job first."
                )
            written = written_messages(uow, place.conversation_id, answered_message_id)
            description = check_blocker(
                join_quotes([_own_words(text, written, work, "text") for text in texts])
            )
            return self._put(
                uow,
                actor,
                place,
                work,
                ActionKind.REPORT_BLOCKER,
                {"reason": reason.value, "description": description},
                [
                    SavedLine(key="reason", label="reason", value=reason.value),
                    SavedLine(key="description", label="text", value=description),
                ],
            )


class PrepareFiles(_PrepareWork):
    """The model never sees a file. The card only opens the dialog of the page."""

    required_permission: ClassVar[Permission] = Permission.EVIDENCE_UPLOAD_ASSIGNED

    def execute(self, actor: ActorContext, place: Place, *, job: str | None) -> PreparedWork:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            work = self._lock(uow, actor, place, job)
            check_under_way(work.work_order)
            return self._put(uow, actor, place, work, ActionKind.ADD_FILES, {}, [])


class PrepareCompletion(_PrepareWork):
    """The whole report: what was written down and reported before, and what the technician has
    said in this chat. Only a complete one gets a card."""

    required_permission: ClassVar[Permission] = Permission.WORK_ORDER_UPDATE_ASSIGNED

    def execute(
        self, actor: ActorContext, place: Place, answered_message_id: UUID, wanted: WantedReport
    ) -> PreparedWork | StillMissing:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            work = self._lock(uow, actor, place, wanted.job)
            job = work.work_order
            check_under_way(job)
            if open_question(uow, job.id) is not None:
                raise InvalidInputError(
                    "No card was made. Our team has asked something about the report of"
                    f" {job.reference}, and now only the answer can be sent. Use"
                    " submit_requested_information."
                )
            updates, reports = uow.work.updates(job.id), uow.work.submissions(job.id)
            # Whether it is fixed now is a new statement, also when an earlier report has one.
            start = replace(
                readiness_of(updates, reports).starts_with, outcome=None, outcome_explanation=None
            )
            filled = _fill(
                start,
                wanted,
                written_messages(uow, place.conversation_id, answered_message_id),
                work,
                updates,
                reports[-1] if reports else None,
            )
            missing = missing_fields(filled.content)
            if missing:
                return StillMissing(job=job.reference, fields=missing)
            return self._put(
                uow,
                actor,
                place,
                work,
                ActionKind.SUBMIT_COMPLETION,
                {"report": _plain_facts(filled.content), "said": filled.said},
                report_lines(filled.content),
            )


class PrepareReportAnswer(_PrepareWork):
    """To what our team asks about the report. An answer takes the place of what was in its field
    (Doc 03 §4.16), so a list has the old entries and the new ones."""

    required_permission: ClassVar[Permission] = Permission.INFORMATION_REQUEST_RESPOND

    def execute(
        self, actor: ActorContext, place: Place, answered_message_id: UUID, wanted: WantedReport
    ) -> PreparedWork | StillMissing:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            work = self._lock(uow, actor, place, wanted.job)
            job = work.work_order
            question = open_question(uow, job.id)
            if question is None:
                raise InformationRequestNotOpenError(
                    f"No card was made. No question about the report of {job.reference} waits. To"
                    " send the report, use submit_completion_details."
                )
            updates, reports = uow.work.updates(job.id), uow.work.submissions(job.id)
            last = reports[-1]
            filled = _fill(
                readiness_of(updates, reports).starts_with,
                wanted,
                written_messages(uow, place.conversation_id, answered_message_id),
                work,
                updates,
                last,
            )
            asked = {spec.key for spec in question.fields}
            if filled.given - asked:
                raise InvalidInputError(
                    "No card was made. Our team has not asked for this, so it cannot be in the"
                    f" answer: {', '.join(sorted(filled.given - asked))}. Leave it out. Something"
                    " that was seen, done or used can be written down on the job.",
                    details={"fields": sorted(filled.given - asked)},
                )
            answers = _answers(filled.content, last.content, asked)
            missing = [spec.key for spec in question.fields if spec.required]
            missing = [key for key in missing if key not in answers]
            missing += [
                key
                for key in missing_fields(with_answers(last.content, answers))
                if key not in missing
            ]
            if missing:
                return StillMissing(job=job.reference, fields=missing)
            if not answers:
                raise MissingFieldsError(
                    "No card was made. The answer is missing, or it is in the report already. Ask"
                    " the technician.",
                    details={"missing_fields": ["answer"]},
                )
            answers = check_answers(question.fields, answers)
            return self._put(
                uow,
                actor,
                place,
                work,
                ActionKind.ANSWER_QUESTION,
                {"answers": answers, "said": filled.said},
                [
                    SavedLine(key=spec.key, label=spec.label, value=answers[spec.key])
                    for spec in question.fields
                    if spec.key in answers
                ],
                question,
            )


def _plain_facts(content: CompletionContent) -> dict[str, object]:
    """As the database gives them back, so that the same report is the same card."""
    facts = dict(as_facts(content))
    if content.outcome is not None:
        facts["outcome"] = content.outcome.value
    return facts


def _answers(
    content: CompletionContent, last: CompletionContent, asked: set[str]
) -> dict[str, Answer]:
    """Only what is different from the report that the question is about."""
    now, before = _plain_facts(content), _plain_facts(last)
    answers: dict[str, Answer] = {}
    for key, value in now.items():
        if key not in asked or value == before[key] or value in (None, []):
            continue
        answers[key] = "\n".join(value) if isinstance(value, list) else str(value)
    return answers
