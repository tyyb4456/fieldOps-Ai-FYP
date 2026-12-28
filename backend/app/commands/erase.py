"""``python -m app.commands erase``: delete the data of a person or a customer who has asked for it.

    erase find "sara"                          # their ID; people and customers
    erase person ID [--organization ID]        # shows what goes and what stays; changes nothing
    erase person ID --yes CODE                 # does it; the code is at the end of what is shown
    erase customer ID [--yes CODE]             # with all contact persons
    erase list                                 # what was asked for, and what is still open

It cannot be taken back. Whoever asks turns to their company, and an admin of it to you. What to do
before and what to tell them is in ``guides/delete-data.md`` (ADR 0016).
"""

import argparse
import hashlib
import sys
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.domain.backups import BackupError
from app.domain.retention.requests import ErasureKind
from app.infrastructure.backup.written_down import WrittenDown
from app.infrastructure.database.engine import build_engine, build_session_factory
from app.infrastructure.database.models import Erasure
from app.infrastructure.database.one_at_a_time import SomebodyElseError, alone
from app.infrastructure.retention.erasing import CannotEraseError, Erased, Eraser, Subject
from app.infrastructure.storage.local import LocalFileStorage

_STAYS = """What stays, on purpose:
  - complaints with their number, dates and status, and the type of the equipment
  - audit entries for 36 months, with an ID and without a name
  - backups for up to {days} days, encrypted. A restore deletes everything again
  - logs for 30 days, with an ID"""
_STAYS_OF_STAFF = """
  - what somebody has written about jobs as a technician or an admin: without the name, until 24
    months after the end of the complaint"""
_FEW = 20


def add_parser(commands: Any) -> None:
    parser = commands.add_parser(
        "erase", help="delete the data of a person or a customer who has asked for it"
    )
    parser.add_argument("what", choices=("find", "person", "customer", "list"))
    parser.add_argument("who", nargs="?", help="an ID; for find: a part of the name or address")
    parser.add_argument(
        "--organization", type=UUID, help="which one was asked, for a person who is in several"
    )
    parser.add_argument("--yes", metavar="CODE", help="really delete; the code is in what is shown")


def run_erase(options: argparse.Namespace, settings: Settings) -> int:
    engine = build_engine(settings)
    sessions = build_session_factory(engine)
    eraser = Eraser(sessions, LocalFileStorage(settings.storage_folder))
    try:
        if options.what == "list":
            return _list(sessions)
        if options.who is None:
            print("Say who: an ID, or for find a part of the name.", file=sys.stderr)
            return 2
        if options.what == "find":
            return _find(eraser, options.who)
        try:
            record_id = UUID(options.who)
        except ValueError:
            print("This is no ID. Look for it: erase find NAME", file=sys.stderr)
            return 2
        subject = eraser.look(ErasureKind(options.what), record_id, options.organization)
        if options.yes is None:
            _show(subject, settings)
            return 0
        if options.yes != _code(subject):
            raise CannotEraseError(
                "The code does not fit. Something has changed, or it is about somebody else. Look"
                " again without --yes."
            )
        written_down = _written_down(settings)
        with alone(engine):
            ids = eraser.request(subject, written_down)
            done = [eraser.carry_out(erasure_id) for erasure_id in ids]
    except (CannotEraseError, BackupError, SomebodyElseError) as error:
        print(f"Nothing was deleted. {error}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    _done(done)
    return 0


def _written_down(settings: Settings) -> WrittenDown | None:
    if settings.backup_folder is not None:
        return WrittenDown(settings.backup_folder)
    if settings.expects_backups:
        raise CannotEraseError(
            "BACKUP_FOLDER must be set. The request is written down there, or a restore would bring"
            " the data back."
        )
    return None


def _code(subject: Subject) -> str:
    """Of everything that is shown. So nobody can say yes to something that they have not seen."""
    seen = repr((subject.record_id, subject.organization_id, subject.name, subject.counts))
    return hashlib.sha256(seen.encode()).hexdigest()[:6]


def _show(subject: Subject, settings: Settings) -> None:
    print(f"{subject.kind.value.capitalize()}: {subject.name}")
    for one in (*subject.traces.emails, *subject.traces.phones, *subject.traces.others):
        print(f"  {one}")
    print(f"Organization: {subject.organization}\n\nWhat goes:")
    for name, count in subject.counts.items():
        print(f"  {count:>6}  {name}")
    print("  and the name, the addresses and the numbers, also in what others have written\n")
    stays = _STAYS.format(days=settings.backup_keep_days)
    print(stays + (_STAYS_OF_STAFF if subject.kind is ErasureKind.PERSON else ""))
    if subject.is_elsewhere:
        print(
            "  - the account, because another organization has this person too. Here the records"
            " get an empty person"
        )
    if subject.obstacles:
        print("\nIt is NOT possible yet:")
        for one in subject.obstacles:
            print(f"  - {one}")
        return
    organization = f" --organization {subject.organization_id}" if subject.is_elsewhere else ""
    print(
        "\nNothing was changed. It cannot be taken back. To do it:\n"
        f"  python -m app.commands erase {subject.kind.value} {subject.record_id}{organization}"
        f" --yes {_code(subject)}"
    )


def _done(done: list[Erased]) -> None:
    print("Done. A worker deletes the account and the invitations at Clerk within ten minutes.")
    left: dict[str, int] = {}
    for one in done:
        for place, count in one.left.items():
            left[place] = max(left.get(place, 0), count)
    if not left:
        print("The name, the addresses and the numbers were looked for everywhere. None is left.")
        return
    print("They are still in these places. Look at them, and see guides/delete-data.md:")
    for place, count in sorted(left.items()):
        print(f"  {count:>6}  {place}")


def _find(eraser: Eraser, wanted: str) -> int:
    found = eraser.find(wanted)
    for kind, record_id, name, organization in found[:_FEW]:
        print(f"{kind.value:<9} {record_id}  {name}  ({organization})")
    if len(found) > _FEW:
        print(f"and {len(found) - _FEW} more")
    if not found:
        print("Nobody was found.", file=sys.stderr)
    return 0 if found else 1


def _list(sessions: sessionmaker[Session]) -> int:
    with sessions() as session:
        rows = session.scalars(select(Erasure).order_by(Erasure.requested_at.desc()).limit(100))
        for one in rows:
            ours = "done" if one.finished_at is not None else "OPEN"
            theirs = "done" if one.provider_done_at is not None else "OPEN"
            print(
                f"{one.requested_at:%Y-%m-%d %H:%M} UTC  {one.kind.value:<9} {one.record_id}"
                f"  here: {ours}  at Clerk: {theirs}"
            )
    return 0
