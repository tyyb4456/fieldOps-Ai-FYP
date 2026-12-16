"""The questions of an information request, and whether an answer is complete (Doc 03 §4.16)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from app.common.exceptions import InvalidInputError, MissingFieldsError
from app.domain.information_requests.enums import FieldType, InformationRequestKind

MAX_TEXT = 4000

Answer = str | int | float | bool
Answers = Mapping[str, Answer]


@dataclass(frozen=True, slots=True, kw_only=True)
class FieldSpec:
    key: str
    label: str
    type: FieldType = FieldType.STRING
    required: bool = True
    hint: str | None = None
    # Only for ``choice``.
    options: tuple[str, ...] = field(default=())


# What an admin's question asks for. The comment of the admin is the prompt.
CLARIFICATION_FIELDS = (FieldSpec(key="details", label="Your answer"),)

# "Is it fixed?" The comment is needed when it is not (Doc 03 §4.18).
RESOLUTION_FIELDS = (
    FieldSpec(
        key="outcome",
        label="Is the problem fixed?",
        type=FieldType.CHOICE,
        options=("fixed", "not_fixed"),
    ),
    FieldSpec(
        key="comment",
        label="What is still wrong?",
        required=False,
        hint="Needed when the problem is not fixed.",
    ),
)


def chat_answers(
    kind: InformationRequestKind, text: str | None, *, fixed: bool | None
) -> dict[str, object]:
    """What a customer says in a chat, as the answers to one of the two questions above."""
    text = (text or "").strip() or None
    if kind is not InformationRequestKind.RESOLUTION_CONFIRMATION:
        if text is None:
            raise MissingFieldsError(
                "The answer is missing. Ask the customer.", details={"missing_fields": ["answer"]}
            )
        return {"details": text}
    if fixed is None:
        raise MissingFieldsError(
            "It must be clear whether the problem is fixed. Ask the customer.",
            details={"missing_fields": ["fixed"]},
        )
    if not fixed and text is None:
        raise MissingFieldsError(
            "It must be clear what is still wrong. Ask the customer.",
            details={"missing_fields": ["answer"]},
        )
    return {"outcome": "fixed" if fixed else "not_fixed", "comment": text}


def check_answers(specs: Sequence[FieldSpec], answers: Mapping[str, object]) -> dict[str, Answer]:
    """The answers to keep. Blank text counts as no answer."""
    by_key = {spec.key: spec for spec in specs}
    invalid = sorted(set(answers) - set(by_key))
    missing: list[str] = []
    kept: dict[str, Answer] = {}
    for key, spec in by_key.items():
        value = answers.get(key)
        if isinstance(value, str):
            value = value.strip() or None
        if value is None:
            if spec.required:
                missing.append(key)
        elif _fits(spec, value):
            assert isinstance(value, str | int | float)  # noqa: S101 - _fits has checked it
            kept[key] = value
        else:
            invalid.append(key)
    if missing:
        raise MissingFieldsError(details={"missing_fields": missing})
    if invalid:
        raise InvalidInputError("Some answers are not valid.", details={"fields": invalid})
    return kept


def _fits(spec: FieldSpec, value: object) -> bool:
    match spec.type:
        case FieldType.STRING:
            return isinstance(value, str) and len(value) <= MAX_TEXT
        case FieldType.NUMBER:
            # True is an int in Python, but not a number to a person.
            return isinstance(value, int | float) and not isinstance(value, bool)
        case FieldType.BOOLEAN:
            return isinstance(value, bool)
        case FieldType.CHOICE:
            return isinstance(value, str) and value in spec.options
