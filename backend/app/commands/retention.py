"""``python -m app.commands retention``: how long data is kept, and whether old data is deleted.

    retention list               # all data, how long it stays, and what happens then
    retention show               # how much is due now; changes nothing
    retention on --total N       # really delete; N is the total that ``show`` has printed
    retention off                # only count again
    retention approve --total N  # after a stop: the numbers and the date are right

It is about the data of all organizations, so there is no page for it in the app. What to do and
when is in ``guides/delete-data.md`` (ADR 0016).
"""

import argparse
import sys
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.domain.lifecycle import FINISHED
from app.domain.organizations.enums import CustomerAccountStatus, MembershipStatus
from app.domain.retention.data import ELSEWHERE, TABLES, Holds
from app.domain.retention.rules import Kind, Stop
from app.infrastructure.database.engine import build_engine, build_session_factory
from app.infrastructure.database.models import (
    Complaint,
    CustomerAccount,
    CustomerAccountMember,
    OrganizationMember,
)
from app.infrastructure.retention.by_age import Look, NotSwitchedError
from app.workers.jobs import Services

GUIDE = "guides/delete-data.md"


def add_parser(commands: Any) -> None:
    parser = commands.add_parser(
        "retention", help="how long data is kept: list, show, and switch the deletion on or off"
    )
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("list", help="all data, how long it stays, and what happens then")
    actions.add_parser("show", help="how much is due now; changes nothing")
    actions.add_parser("off", help="stop the deletion; from then on it only counts")
    for name, help_ in (
        ("on", "really delete what is due, every hour"),
        ("approve", "go on after a stop, when the date and the numbers are right"),
    ):
        action = actions.add_parser(name, help=help_)
        action.add_argument(
            "--total", type=int, required=True, help="the total that 'retention show' has printed"
        )


def run_retention(options: argparse.Namespace, settings: Settings) -> int:
    if options.action == "list":
        print(as_text())
        return 0
    engine = build_engine(settings)
    try:
        sessions = build_session_factory(engine)
        by_age = Services.build(settings, session_factory=sessions).old_data
        if options.action == "show":
            _show(by_age.show(), sessions, settings.content_retention_months)
        elif options.action == "off":
            by_age.switch_off()
            print("Old data is not deleted any more, only counted.")
        elif options.action == "on":
            look = by_age.switch_on(total=options.total)
            print(
                f"Switched on. {look.total} are due, and the next run deletes them. What is deleted"
                " can only come back from a backup.\nTo stop it: retention off"
            )
        else:
            by_age.approve(total=options.total)
            print("Approved. The next run goes on.")
    except NotSwitchedError as error:
        print(f"Nothing was changed. {error}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    return 0


def as_text() -> str:
    lines = []
    for name, table in TABLES.items():
        about = [column for column, holds in table.columns.items() if holds in _ABOUT_PEOPLE]
        lines += [name, f"    {table.rule.value}"]
        if about:
            lines.append(f"    about people: {', '.join(about)}")
    lines += ["", "Outside of the tables:"]
    lines += [f"    {name}: {what}" for name, what in ELSEWHERE.items()]
    return "\n".join(lines)


_ABOUT_PEOPLE = (Holds.WORDS, Holds.CONTACT)


def _show(look: Look, sessions: sessionmaker[Session], months: int) -> None:
    print(f"The database says that it is {look.at.now:%A, %d %B %Y, %H:%M} UTC. Is that right?\n")
    print("Due now:")
    for kind in Kind:
        mark = "   <- MUCH MORE than on other days" if kind in look.stopped else ""
        print(f"  {look.due[kind]:>9}  {kind.words}{mark}")
    print(f"  {look.total:>9}  in total\n")
    print("Not deleted by itself:")
    with sessions() as session:
        for name, count in _only_to_look_at(session, look.at.content, months).items():
            print(f"  {count:>9}  {name}")
    print()
    if not look.is_on:
        print(
            "The deletion is switched OFF. Nothing was changed. When the date and the numbers are"
            f" right:\n  python -m app.commands retention on --total {look.total}"
        )
        return
    print(f"The deletion is switched ON. Words and files go after {months} months.")
    for why in {look.stop, *([Stop.MUCH_MORE] if look.stopped else [])} - {None}:
        assert why is not None  # noqa: S101 - for the types
        print(f"It has STOPPED: {why.words}. Read {GUIDE} first.")
        print(f"  python -m app.commands retention approve --total {look.total}")


def _only_to_look_at(session: Session, before: datetime, months: int) -> dict[str, int]:
    """What stays until somebody decides (ADR 0016)."""

    def count(table: Any, *where: ColumnElement[bool]) -> int:
        return session.scalar(select(func.count()).select_from(table).where(*where)) or 0

    contact, staff = CustomerAccountMember, OrganizationMember
    off = MembershipStatus.INACTIVE
    return {
        f"complaints that are open for more than {months} months": count(
            Complaint, Complaint.status.not_in(FINISHED), Complaint.created_at < before
        ),
        f"people who were switched off more than {months} months ago": count(
            contact, contact.status == off, contact.updated_at < before
        )
        + count(staff, staff.status == off, staff.updated_at < before),
        f"customers who were switched off more than {months} months ago": count(
            CustomerAccount,
            CustomerAccount.status == CustomerAccountStatus.INACTIVE,
            CustomerAccount.updated_at < before,
        ),
    }
