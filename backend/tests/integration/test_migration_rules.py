"""New migrations while people work, on a database that is not empty (ADR 0016, Doc 03 §13).

The migrations until 0037 did not know these rules. A new server runs them on an empty database,
where they do no harm.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import create_engine, text

from app.config import Settings
from app.infrastructure.checkpointing.factory import setup_checkpointer
from devtools.much_data import FILLED, SMALL, Seen, broken_rules, fill, watch
from tests.integration.databases import BACKEND_DIR, alembic_config, temporary_database

pytestmark = pytest.mark.integration

RULES_SINCE = "0037"
# By migration and the start of the message: why it is right there. For example after a release in
# which no program uses the column any more.
ALLOWED: dict[tuple[str, str], str] = {}
# Since then each migration says which app works with it (``test_releases``). None: a release stops
# the app meanwhile, so there is nobody to stop.
SAY_IT_SINCE = "0045"


@pytest.fixture(scope="module")
def filled() -> Iterator[str]:
    with temporary_database() as url:
        command.upgrade(alembic_config(url), "head")
        setup_checkpointer(Settings(database_url=SecretStr(url), _env_file=None))
        fill(url, complaints=1500)
        yield url


@pytest.fixture
def much(filled: str) -> Iterator[str]:
    with temporary_database(copy_of=filled) as url:
        yield url


def test_every_table_is_filled_or_stays_small(filled: str) -> None:
    engine = create_engine(filled)
    with engine.connect() as connection:
        tables = set(
            connection.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))
        )
    engine.dispose()
    assert tables - {"alembic_version"} == FILLED | SMALL
    assert not FILLED & SMALL


def test_the_data_is_as_the_app_would_save_it(much: str) -> None:
    """It is written without looking at the links, so they are looked at here."""
    engine = create_engine(much)
    with engine.begin() as connection:
        links = connection.execute(
            text(
                "SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid)"
                " FROM pg_constraint WHERE contype = 'f' AND connamespace = 'public'::regnamespace"
            )
        ).all()
        assert len(links) > 100
        for table, name, definition in links:
            connection.execute(text(f"ALTER TABLE {table} DROP CONSTRAINT {name}"))
            connection.execute(text(f"ALTER TABLE {table} ADD CONSTRAINT {name} {definition}"))
    engine.dispose()


def _while_people_work(found: list[Seen], config: Config) -> list[Seen]:
    script = ScriptDirectory.from_config(config)
    return [
        one
        for one in found
        if one.revision <= SAY_IT_SINCE
        or script.get_revision(one.revision).module.oldest_app is not None
    ]


def test_new_migrations_stop_nobody(much: str) -> None:
    found = watch(much, back_to=RULES_SINCE)

    assert [one.revision for one in found][:2] == ["0038", "0039"]
    broken = [
        f"{one.revision} {rule}"
        for one in _while_people_work(found, alembic_config(much))
        for rule in broken_rules(one)
        if not any(one.revision == at and rule.startswith(start) for at, start in ALLOWED)
    ]
    assert broken == []


# --- Each rule finds what it is for -----------------------------------------------------------

# What a migration does, and the start of what is said about it. None: it is fine.
CASES: dict[str, tuple[str, str | None]] = {
    "a table is written anew": (
        "op.execute('ALTER TABLE messages ALTER COLUMN content TYPE varchar(100000)')",
        "messages: is written anew",
    ),
    "an index that locks": (
        "op.create_index('ix_bad', 'audit_events', ['action'])",
        "audit_events: index ix_bad without CONCURRENTLY",
    ),
    "a unique rule that locks": (
        "op.create_unique_constraint('uq_bad', 'messages', ['id', 'content'])",
        "messages: index uq_bad without CONCURRENTLY",
    ),
    "an index without a lock": (
        "from migrations.steps import create_index\n"
        "    create_index('ix_good', 'audit_events', ['action'])",
        None,
    ),
    "a rule that is checked at once": (
        "op.execute('ALTER TABLE messages ADD CONSTRAINT ck_bad CHECK (length(content) > 0)')",
        "messages: rule ck_bad without NOT VALID",
    ),
    "a link that is checked at once": (
        "op.execute('ALTER TABLE event_receipts ADD CONSTRAINT fk_bad FOREIGN KEY (event_id)"
        " REFERENCES outbox_events (id)')",
        "event_receipts: rule fk_bad without NOT VALID",
    ),
    "a rule for new rows": (
        "op.execute('ALTER TABLE messages ADD CONSTRAINT ck_good CHECK (length(content) > 0)"
        " NOT VALID')",
        None,
    ),
    "all rows in one step": (
        "op.execute(\"UPDATE messages SET content = 'x'\")",
        "messages: 7500 rows are changed",
    ),
    "a required column": (
        "op.execute('ALTER TABLE background_signs ADD COLUMN bad int NOT NULL DEFAULT 1')\n"
        "    op.execute('ALTER TABLE background_signs ALTER COLUMN bad DROP DEFAULT')",
        "background_signs.bad: the old app cannot save",
    ),
    "a required column with a default": (
        "op.execute('ALTER TABLE messages ADD COLUMN good int NOT NULL DEFAULT 1')",
        None,
    ),
    "a column that becomes required": (
        "op.execute('ALTER TABLE users ALTER COLUMN clerk_user_id SET NOT NULL')",
        "users.clerk_user_id: must not be empty",
    ),
    "a default that goes": (
        "op.execute('ALTER TABLE evidence_items ALTER COLUMN check_attempts DROP DEFAULT')",
        "evidence_items.check_attempts: has lost its default",
    ),
    "a column that goes": (
        "op.execute('ALTER TABLE messages DROP COLUMN outcome CASCADE')",
        "messages.outcome: is gone",
    ),
    "a table that goes": ("op.execute('DROP TABLE tool_executions')", "tool_executions: is gone"),
}


def _with_one_more(url: str, folder: Path, step: str, oldest_app: str = "'0045'") -> Config:
    config = alembic_config(url)
    versions = BACKEND_DIR / "migrations" / "versions"
    config.set_main_option("path_separator", "newline")
    config.set_main_option("version_locations", f"{versions}\n{folder}")
    (folder / "9999_try.py").write_text(
        "from alembic import op\n"
        "revision = '9999'\n"
        f"down_revision = '{_head(config)}'\n"
        f"branch_labels = None\ndepends_on = None\noldest_app = {oldest_app}\n\n"
        f"def upgrade():\n    {step}\n\ndef downgrade():\n    pass\n",
        encoding="utf-8",
    )
    return config


def _head(config: Config) -> str:
    head = ScriptDirectory.from_config(config).get_current_head()
    assert head is not None
    return head


@pytest.mark.parametrize("case", CASES)
def test_each_rule_finds_what_it_is_for(much: str, tmp_path: Path, case: str) -> None:
    step, expected = CASES[case]
    config = _with_one_more(much, tmp_path, step)
    engine = create_engine(much)
    if "clerk_user_id" in step:
        with engine.begin() as connection:
            connection.execute(text("UPDATE users SET clerk_user_id = id::text"))
    engine.dispose()

    (seen,) = watch(much, back_to=_head(alembic_config(much)), script=config)

    assert isinstance(seen, Seen)
    broken = broken_rules(seen)
    if expected is None:
        assert broken == []
    else:
        assert [one for one in broken if one.startswith(expected)], broken


def test_a_migration_that_stops_the_app_may_do_more(much: str, tmp_path: Path) -> None:
    """The script stops the app for it, and says before that there is no way back."""
    step, _ = CASES["a column that goes"]
    for oldest_app, counts in (("'0045'", True), ("None", False)):
        folder = tmp_path / str(counts)
        folder.mkdir()
        config = _with_one_more(much, folder, step, oldest_app)
        found = [Seen("9999"), Seen("0044")]
        assert [one.revision for one in _while_people_work(found, config)] == (
            ["9999", "0044"] if counts else ["0044"]
        )
