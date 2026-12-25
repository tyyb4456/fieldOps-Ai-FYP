import pytest

from app.application.knowledge.identifiers import identifiers


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("The unit shows F1", ("F1",)),
        ("EL 01 on the display", ("EL 01",)),
        ("Grundfos GO shows code 40", ("code 40",)),
        ("MS35058-22 or 48085?", ("MS35058-22", "48085")),
        ("the light gives three flashes", ("three flashes",)),
        ("F1 and again F1", ("F1",)),
        ("wait 20 minutes at 104 degrees", ()),
        ("آؤٹ ڈور یونٹ پر F4 آ رہا ہے", ("F4",)),
        ("the chiller will not start", ()),
    ],
)
def test_finds_codes_and_part_numbers(query: str, expected: tuple[str, ...]) -> None:
    assert identifiers(query) == expected
