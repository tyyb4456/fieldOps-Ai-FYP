"""Deleting the data of one person or one customer, because somebody has asked for it."""

import re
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


def patterns(name: str | None, *exact: str | None, phone: str | None = None) -> list[str]:
    """How to find somebody in what others have written, as regular expressions of PostgreSQL.

    A name of one word can be anybody, or an ordinary word. So it is only looked for, by
    ``looked_for``, and never replaced.
    """
    found = []
    words = (name or "").split()
    if len(words) > 1 and sum(len(word) for word in words) >= 5:
        found.append(r"\s+".join(re.escape(word) for word in words))
    found += [re.escape(one.strip()) for one in exact if one and len(one.strip()) >= 5]
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) >= _FEWEST_DIGITS:
        found.append(r"\+?" + _BETWEEN_DIGITS.join(digits))
    # Not in the middle of another word or number.
    return [f"(?<![[:alnum:]]){one}(?![[:alnum:]])" for one in found]


def looked_for(name: str | None, *exact: str | None, phone: str | None = None) -> list[str]:
    """Also a name of one word: somebody has to look at those places."""
    found = patterns(name, *exact, phone=phone)
    words = (name or "").split()
    if words and not patterns(name) and len(words[0]) > 2:
        found.append(f"(?<![[:alnum:]]){re.escape(' '.join(words))}(?![[:alnum:]])")
    return found
