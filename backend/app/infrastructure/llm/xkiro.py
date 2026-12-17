"""Repairs the arguments of a tool that come from xKiro.

Since 2026-12-17 every text in them is sometimes wrapped, such as ``<E07#74caaf4e>``. The app does
not send such marks, and nobody has asked for them (ADR 0010).
"""

import re
from collections.abc import Mapping

_WRAPPED = re.compile(r"<(.*)#([0-9a-f]{8})>", re.DOTALL)


def unwrapped(arguments: Mapping[str, object]) -> dict[str, object]:
    """Only when all texts have the same mark. Otherwise somebody may have written it like this,
    and nothing is changed. Every check of the arguments comes after this."""
    found = {
        name: _WRAPPED.fullmatch(value)
        for name, value in arguments.items()
        if isinstance(value, str) and value
    }
    if len({match and match[2] for match in found.values()}) != 1:
        return dict(arguments)
    return dict(arguments) | {name: match[1] for name, match in found.items() if match}
