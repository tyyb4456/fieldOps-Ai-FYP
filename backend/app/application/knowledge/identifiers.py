"""Error codes, part numbers and models in a question. They must match exactly: F1 is not F11."""

import re

# "EC 53", "PC 0A", "Code 29".
_SPACED = re.compile(r"\b(?:[A-Z]{2,3}|[Cc]ode)\s+\d[0-9A-Za-z]{0,2}\b")
# "three flashes", "6 blinks".
_BLINKS = re.compile(
    r"\b(?:one|two|three|four|five|six|seven|eight|nine|ten|\d{1,2})\s+(?:flash(?:es)?|blinks?)\b",
    re.IGNORECASE,
)
_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9.\-]*[A-Za-z0-9]|[A-Za-z0-9]")


def _is_identifier(word: str) -> bool:
    return any(c.isdigit() for c in word) and (any(c.isalpha() for c in word) or len(word) >= 4)


def identifiers(query: str) -> tuple[str, ...]:
    """In the order in which they are written, each one once."""
    spaced = _BLINKS.findall(query) + _SPACED.findall(query)
    rest = _SPACED.sub(" ", _BLINKS.sub(" ", query))
    return tuple(dict.fromkeys(spaced + [w for w in _WORD.findall(rest) if _is_identifier(w)]))
