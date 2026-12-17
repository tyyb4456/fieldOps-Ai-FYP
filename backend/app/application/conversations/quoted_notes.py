"""What the person has written in a chat, word for word: for a note, and for a new problem.

The text must be a part of what they have written in this chat. So a model cannot add, translate,
or make up anything, and an order that is hidden in another text cannot become a note. A note is
saved without a card, so this is its only protection.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import ClassVar
from uuid import UUID

from app.application.complaints.notes import AddComplaintNote
from app.application.context import ActorContext
from app.application.conversations.actions import check_place
from app.application.conversations.ports import MessageRecord
from app.application.permissions import Permission
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.common.exceptions import IdempotencyKeyReusedError, InvalidInputError
from app.domain.conversations.enums import MessageType

# Earlier messages in which the text can be.
EARLIER_MESSAGES = 20
# A model often writes these in another way, or puts them around a quotation.
_STRAIGHT = str.maketrans("\u2018\u2019\u201c\u201d\u00b4`", "''\"\"''")
_AROUND = " \t\r\n\"'\u2026\u00ab\u00bb"


@dataclass(frozen=True, slots=True, kw_only=True)
class QuotedNote:
    # As the person wrote it.
    text: str
    # It was saved before, so there is no second note.
    was_there: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class Quote:
    message: MessageRecord
    # The place of the message: 0 is the newest.
    age: int
    start: int
    end: int

    @property
    def text(self) -> str:
        """Exactly as the person wrote it."""
        return self.message.content[self.start : self.end]


def written_messages(
    uow: UnitOfWork, conversation_id: UUID, answered_message_id: UUID
) -> Sequence[MessageRecord]:
    """The newest first. What came after the message has nothing to do with this answer."""
    return [
        uow.conversations.message(conversation_id, answered_message_id),
        *uow.conversations.messages_before(
            conversation_id, answered_message_id, limit=EARLIER_MESSAGES
        ),
    ]


def find_quote(text: str, messages: Sequence[MessageRecord]) -> Quote | None:
    """In which message it is, the first one that fits. Spaces, line breaks, quotation marks, and
    large letters may differ. Only whole words, so that "impossible" never becomes "possible"."""
    words = text.translate(_STRAIGHT).strip(_AROUND).split()
    if not words:
        return None
    pattern = re.compile(
        (r"(?<!\w)" if re.match(r"\w", words[0]) else "")
        + r"\s+".join(re.escape(word) for word in words)
        + (r"(?!\w)" if re.search(r"\w$", words[-1]) else ""),
        re.IGNORECASE,
    )
    for age, message in enumerate(messages):
        # Each sign is replaced by exactly one, so the places stay the same.
        found = pattern.search(message.content.translate(_STRAIGHT))
        if message.type is MessageType.USER and found is not None:
            return Quote(message=message, age=age, start=found.start(), end=found.end())
    return None


def join_quotes(quotes: Sequence[Quote]) -> str:
    """In the order in which the person wrote them, each on its own line and nothing twice."""
    joined: list[Quote] = []
    for quote in sorted(quotes, key=lambda one: (-one.age, one.start)):
        last = joined[-1] if joined else None
        if last is not None and last.age == quote.age and quote.start <= last.end:
            joined[-1] = replace(last, end=max(last.end, quote.end))
        else:
            joined.append(quote)
    return "\n".join(quote.text for quote in joined)


def _plain(text: str) -> str:
    return " ".join(text.translate(_STRAIGHT).casefold().split())


class SaveQuotedNote:
    """One message gives at most one note to a complaint, also when its answer is tried again."""

    required_permission: ClassVar[Permission] = Permission.COMPLAINT_UPDATE_OWN

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self,
        actor: ActorContext,
        conversation_id: UUID,
        answered_message_id: UUID,
        complaint_id: UUID,
        text: str,
    ) -> QuotedNote:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            conversation = uow.conversations.get(conversation_id)
            check_place(conversation, complaint_id)
            written = written_messages(uow, conversation_id, answered_message_id)
            notes = uow.lifecycle.view(complaint_id).notes
        found = find_quote(text, written)
        if found is None:
            raise InvalidInputError(
                "Nothing was saved. The text must be copied exactly from a message that the"
                " customer wrote in this chat, without a change and without a translation.",
                details={"field": "text"},
            )
        message_id, quote = found.message.id, found.text
        if _plain(quote) in {_plain(note.body) for note in notes}:
            return QuotedNote(text=quote, was_there=True)
        try:
            note = AddComplaintNote(self._open_unit_of_work).execute(
                actor, complaint_id, quote, idempotency_key=f"chat:{message_id}:{complaint_id}"
            )
        except IdempotencyKeyReusedError:
            # Another part of the same message was saved.
            return QuotedNote(text=quote, was_there=True)
        return QuotedNote(text=note.body, was_there=False)
