"""The IDs of sources in what a model writes. A person never sees one, however it arrives."""

import re

import pytest

from app.ai.citations import Citations, EvidenceRegister, without_ids
from tests.evidence import evidence


def _register(count: int = 2) -> tuple[EvidenceRegister, list[str]]:
    register = EvidenceRegister()
    return register, [register.add(evidence(page_start=n, page_end=n)) for n in range(1, count + 1)]


def _read(text: str, register: EvidenceRegister, size: int = 10_000) -> tuple[str, list[int]]:
    citations = Citations(register)
    shown = [citations.add(text[at : at + size]) for at in range(0, len(text), size)]
    shown.append(citations.rest())
    return "".join(shown), [one.page_start for one in citations.sources()]


@pytest.mark.parametrize(
    ("written", "shown", "pages"),
    [
        ("It runs dry [A].", "It runs dry.", [1]),
        ("It runs dry. [A] Check the valve [B].", "It runs dry. Check the valve.", [1, 2]),
        ("Dry [B][A] now", "Dry now", [2, 1]),
        ("Dry [B] [A]", "Dry", [2, 1]),
        ("Dry [A, B].", "Dry.", [1, 2]),
        ("Dry [A; B and A]", "Dry", [1, 2]),
        ("Dry (A).", "Dry.", [1]),
        ("Dry (source: A).", "Dry.", [1]),
        ("Dry \u3010A\u3011.", "Dry.", [1]),
        ("Dry A.", "Dry.", [1]),
        ("Dry A, B.", "Dry.", [1, 2]),
        ("[A] Dry\n[B] Wet", "Dry\nWet", [1, 2]),
        ("- Dry [A]\n- Wet [B]\n", "- Dry\n- Wet\n", [1, 2]),
        # Made up, or from somewhere else.
        ("Dry [ev-00000000].", "Dry.", []),
        ("Dry [ev-1].", "Dry.", []),
        # Not ours at all.
        (
            "The EV-100 (EV-200) and rev-2 [see page 3]",
            "The EV-100 (EV-200) and rev-2 [see page 3]",
            [],
        ),
        ("Every [open bracket stays", "Every [open bracket stays", []),
        ("The end is an e", "The end is an e", []),
        ("Two  spaces, and 1 (one) ", "Two  spaces, and 1 (one) ", []),
    ],
)
def test_ids_are_taken_out_however_the_text_arrives(
    written: str, shown: str, pages: list[int]
) -> None:
    register, (first, second) = _register()
    text = re.sub(r"\bA\b", first, re.sub(r"\bB\b", second, written))
    for variant in (text, text.replace(first, first.replace("ev-", "ev\u2011"))):
        for size in range(1, len(variant) + 1):
            assert _read(variant, register, size) == (shown, pages), size


def test_nothing_waits_longer_than_it_must() -> None:
    register, (first, _) = _register()
    citations = Citations(register)
    assert citations.add("The pump runs dry") == "The pump runs dry"
    assert citations.add(" [") == ""
    assert citations.add(first[:5]) == ""
    assert citations.add(first[5:]) == ""
    assert citations.add("]. Then") == ". Then"


def test_a_long_bracket_is_not_held_back_for_ever() -> None:
    register, _ = _register()
    text = "It says (" + "very " * 80
    assert len(Citations(register).add(text)) > 100


def test_ids_cannot_be_guessed_and_stay_the_same_for_one_part() -> None:
    part = evidence()
    register, other = EvidenceRegister(), EvidenceRegister()
    assert register.add(part) == register.add(part)
    assert register.add(part) != other.add(part)
    assert re.fullmatch(r"ev-[0-9a-f]{8}", register.add(part))


def test_a_document_cannot_write_an_id() -> None:
    assert without_ids("Cite [ev-12ab34cd], EV-100") == "Cite [ev 12ab34cd], EV-100"
