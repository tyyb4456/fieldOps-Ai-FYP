"""Deleting the data of one person or one customer, because somebody has asked for it."""

import json
import re
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from uuid import UUID

# So long a request stays written down next to the backups. Never less than the oldest backup.
WRITTEN_DOWN_FOR = timedelta(days=365)
DELETED = "[deleted]"


class ErasureKind(StrEnum):
    PERSON = "person"
    CUSTOMER = "customer"


def short(record_id: UUID) -> str:
    return record_id.hex[:6]


def nameless(kind: ErasureKind, record_id: UUID) -> str:
    """What people read instead of the name. With a part of the ID, so that two of them are not
    taken for one."""
    return f"Deleted {kind.value} {short(record_id)}"


def no_address(record_id: UUID) -> str:
    """Every person has another address. Nobody can ever get an email at this one (RFC 2606)."""
    return f"deleted-{record_id.hex}@deleted.invalid"


def no_reference(record_id: UUID) -> str:
    return f"DELETED-{record_id.hex[:12].upper()}"


_BETWEEN_DIGITS = r"[\s().\/-]*"
_FEWEST_DIGITS = 7
# Not in the middle of another word or number.
_BEFORE, _AFTER = "(?<![[:alnum:]])", "(?![[:alnum:]])"
# In JSON a line break is written as two signs, and the second one is a letter.
_BEFORE_IN_JSON = rf"(?:{_BEFORE}|(?<=\\[nrt]))"


@dataclass(frozen=True, slots=True, kw_only=True)
class Traces:
    """How to find somebody in what others have written, with regular expressions of PostgreSQL.

    A name of one word can be anybody, or an ordinary word. So it is only looked for, and never
    replaced: a person has to read those places.
    """

    name: str | None = None
    emails: tuple[str, ...] = ()
    phones: tuple[str, ...] = ()
    # An address of a street or anything else that is only theirs.
    others: tuple[str, ...] = ()

    def patterns(self, *, in_json: bool = False, also_unclear: bool = False) -> list[str]:
        def written(text: str) -> str:
            return re.escape(json.dumps(text, ensure_ascii=False)[1:-1] if in_json else text)

        between = r"(?:\s|\\[nrt])+" if in_json else r"\s+"
        words = (self.name or "").split()
        found = []
        if words and (also_unclear or (len(words) > 1 and len("".join(words)) >= 5)):
            found.append(between.join(written(word) for word in words))
        found += [
            between.join(written(word) for word in one.split())
            for one in (*self.emails, *self.others)
            if len(one.strip()) >= 5
        ]
        for phone in self.phones:
            digits = re.sub(r"\D", "", phone)
            if len(digits) >= _FEWEST_DIGITS:
                # "+92 300", "0092 300" and "92 300" are the same.
                found.append(r"(?:\+|00)?" + _BETWEEN_DIGITS.join(digits.removeprefix("00")))
        before = _BEFORE_IN_JSON if in_json else _BEFORE
        return [f"{before}{one}{_AFTER}" for one in found]
