"""Repairs what xKiro does to the answers of a model.

Since 2026-12-17 every text in the arguments of a tool sometimes has a mark, such as
``<E07#74caaf4e>``, ``E07<value#74caaf4e>`` or ``E07<74caaf4e>``. The app does not send such marks,
and nobody has asked for them. And when xKiro itself refuses a tool call, it sends its own error
as if the model had said it (ADR 0010).
"""

import re
from collections.abc import Mapping

_MARKED = (
    re.compile(r"<(.*)#([0-9a-f]{8})>", re.DOTALL),
    re.compile(r"(.*)<(?:value#)?([0-9a-f]{8})>", re.DOTALL),
)
# At the beginning of a line, after a sign: "⚠️ Could not execute tool(s): "description": ..."
ERROR_AS_ANSWER = "Could not execute tool(s):"


def unwrapped(arguments: Mapping[str, object]) -> dict[str, object]:
    """Only when all texts have the same mark. Otherwise somebody may have written it like this,
    and nothing is changed. Every check of the arguments comes after this."""
    texts = {name: text for name, text in arguments.items() if isinstance(text, str) and text}
    for mark in _MARKED:
        found = {name: mark.fullmatch(text) for name, text in texts.items()}
        marks = {match and match[2] for match in found.values()}
        if len(marks) == 1 and None not in marks:
            (own,) = marks
            clean = {name: match[1] for name, match in found.items() if match}
            return {name: clean.get(name, _inside(one, own)) for name, one in arguments.items()}
    return dict(arguments)


def _inside(value: object, own: str | None) -> object:
    """Texts in lists and objects, for example the findings of a report. Only with the same mark."""
    if isinstance(value, str):
        for mark in _MARKED:
            match = mark.fullmatch(value)
            if match and match[2] == own:
                return match[1]
    if isinstance(value, list):
        return [_inside(one, own) for one in value]
    if isinstance(value, dict):
        return {name: _inside(one, own) for name, one in value.items()}
    return value
