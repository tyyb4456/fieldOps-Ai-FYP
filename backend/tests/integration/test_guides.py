"""Every question to the database in a guide works, word for word. They are for a bad day."""

import re

import pytest
from sqlalchemy import Engine, text

from app.config import BACKEND

pytestmark = pytest.mark.integration
GUIDES = BACKEND.parent / "guides"
NOBODY = "00000000-0000-0000-0000-000000000000"


def _questions() -> list[tuple[str, str]]:
    found = []
    for guide in sorted(GUIDES.glob("*.md")):
        for block in re.findall(r"```sql\n(.*?)```", guide.read_text(encoding="utf-8"), re.S):
            found += [(guide.name, one.strip()) for one in block.split(";") if one.strip()]
    return found


def test_the_questions_of_the_guides_work(db_engine: Engine) -> None:
    questions = _questions()
    assert len(questions) >= 6
    for guide, question in questions:
        assert question.startswith("SELECT"), (guide, question)
        with db_engine.connect() as connection:
            connection.execute(text(re.sub(r"'ID[A-Z ]*'", f"'{NOBODY}'", question)))
