"""A measurement in a sentence, such as "2.50 bar" in "the outlet has 2.50 bar" (ADR 0013).

A model only points to it. The number that is saved is read from the technician's own text, digit
by digit, so a model cannot round, convert, or swap it.
"""

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from app.common.exceptions import InvalidInputError

# Phones with an Urdu or Arabic keyboard write these. One sign for one sign, so places stay.
_PLAIN = str.maketrans(
    "\u06f0\u06f1\u06f2\u06f3\u06f4\u06f5\u06f6\u06f7\u06f8\u06f9"
    "\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669"
    "\u066b\u2212",
    "01234567890123456789.-",
)
# Not a part of a longer number or of a range: 2.5 is not in "12.5", and 5 is not in "2-5".
_NUMBER = r"(?<![\w.,\-\u2013])(-?\d+(?:[.,]\d+)*)(?![.,]?\d)\s*"
# Not the start of another unit: "m" is not in "5 mm", "5 m/s", or "5 m\u00b2".
_UNIT_ENDS = r"(?![\w/^*\u00b7\u00b0%\-])"
# 1,200 is one thing in one country and another in the next.
_UNCLEAR = re.compile(r"-?[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?")


@dataclass(frozen=True, slots=True, kw_only=True)
class Measured:
    value: Decimal
    # As the technician wrote it.
    unit: str
    # Where the number starts in the text.
    start: int


def _number(text: str) -> Decimal | None:
    try:
        value = Decimal(text.replace(",", "."))
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def find_measurement(text: str, value: str, unit: str) -> Measured | None:
    """The number directly before its unit. None: it is not in the text."""
    wanted = _number(value.translate(_PLAIN).strip())
    words = unit.split()
    if wanted is None or not words:
        return None
    pattern = _NUMBER + "(" + r"\s+".join(re.escape(word) for word in words) + ")" + _UNIT_ENDS
    for found in re.finditer(pattern, text.translate(_PLAIN), re.IGNORECASE):
        number = _number(found[1])
        if _UNCLEAR.fullmatch(found[1]):
            if wanted in (number, _number(found[1].replace(",", ""))):
                raise InvalidInputError(
                    "Nothing was saved. It is not clear whether the comma in this number stands"
                    " for thousands. Ask the technician to write it without a comma.",
                    details={"field": "value"},
                )
        elif number is not None and number == wanted:
            return Measured(
                # Of the text: "2.50" keeps its last digit when the model says 2.5.
                value=number,
                unit=text[found.start(2) : found.end(2)],
                start=found.start(1),
            )
    return None
