"""How every setup record is created and changed (Doc 02 §2.29).

Screens, CSV import, and the demo seed use the same use cases, but ask for different things:
a screen says "create this" or "change version 3", an import says "make it look like this".
``Edit`` holds that difference. Saving the same values again writes nothing, so an import can
be repeated.
"""

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import ClassVar
from uuid import UUID

from app.application.permissions import Permission
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.application.setup.ports import CatalogTable, SetupRecord, SetupTable
from app.common.exceptions import (
    CodeInUseError,
    InvalidInputError,
    NotFoundError,
    StaleVersionError,
)


class SetupUseCase:
    required_permission: ClassVar[Permission] = Permission.SETUP_MANAGE

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work


class Change(StrEnum):
    CREATED = "created"
    UPDATED = "updated"
    UNCHANGED = "unchanged"


@dataclass(frozen=True, slots=True, kw_only=True)
class SetupResult:
    id: UUID
    version: int
    change: Change
    # Problems that did not stop the change.
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class Edit:
    """Without any of these, the record is found by its reference and created or updated."""

    record_id: UUID | None = None
    expected_version: int | None = None
    create_only: bool = False


ANY_CHANGE = Edit()


def text(value: str | None) -> str | None:
    """Blank text is no text."""
    return (value or "").strip() or None


def required_text(value: str, what: str) -> str:
    cleaned = text(value)
    if cleaned is None:
        raise InvalidInputError(f"{what} is required.")
    return cleaned


def check_version(record: SetupRecord, expected_version: int | None) -> None:
    if expected_version is not None and record.version != expected_version:
        raise StaleVersionError(details={"current_version": record.version})


def unchanged(record: SetupRecord) -> SetupResult:
    return SetupResult(id=record.id, version=record.version, change=Change.UNCHANGED)


def find_existing(table: SetupTable, key: str | None, edit: Edit) -> SetupRecord | None:
    """Lock the record this edit is about. None means that it will be created."""
    same_key = None if key is None else table.lock_by_key(key)
    if edit.record_id is not None:
        existing: SetupRecord | None = table.lock(edit.record_id)
        if same_key is not None and same_key.id != edit.record_id:
            raise CodeInUseError(details={"field": table.key})
    else:
        existing = same_key
        if existing is None and edit.expected_version is not None:
            raise NotFoundError()
        if existing is not None and edit.create_only:
            raise CodeInUseError(details={"field": table.key})
    if existing is not None:
        check_version(existing, edit.expected_version)
    return existing


def save(
    uow: UnitOfWork,
    table: SetupTable,
    kind: str,
    existing: SetupRecord | None,
    values: Mapping[str, object],
    *,
    fixed: Collection[str] = (),
    private: Collection[str] = (),
) -> SetupResult:
    """Write the record and its audit event. The caller commits.

    ``fixed`` fields cannot change after creation. For ``private`` fields the audit log says
    that they changed, but not their value (Doc 03 §12).
    """
    if existing is None:
        record = table.insert(values)
        uow.audit.record(
            action=f"{kind}.created",
            resource_type=kind,
            resource_id=record.id,
            changes={field: value for field, value in values.items() if field not in private},
        )
        return SetupResult(id=record.id, version=record.version, change=Change.CREATED)

    changed = {field for field, value in values.items() if existing.values[field] != value}
    if not changed:
        return unchanged(existing)
    if not changed.isdisjoint(fixed):
        raise InvalidInputError(
            "This cannot be changed after it was created.",
            details={"fields": sorted(changed.intersection(fixed))},
        )
    record = table.update(existing.id, {field: values[field] for field in changed})
    uow.audit.record(
        action=f"{kind}.updated",
        resource_type=kind,
        resource_id=record.id,
        changes={
            field: "changed"
            if field in private
            else {"old": existing.values[field], "new": values[field]}
            for field in sorted(changed)
        },
    )
    return SetupResult(id=record.id, version=record.version, change=Change.UPDATED)


def set_status(
    uow: UnitOfWork,
    table: SetupTable,
    kind: str,
    record: SetupRecord,
    status: StrEnum,
    *,
    action: str,
    reason: str | None,
) -> SetupResult:
    if record.values["status"] == status:
        return unchanged(record)
    updated = table.update(record.id, {"status": status})
    uow.audit.record(
        action=f"{kind}.{action}",
        resource_type=kind,
        resource_id=record.id,
        reason=text(reason),
        changes={"status": {"old": record.values["status"], "new": status}},
    )
    return SetupResult(id=updated.id, version=updated.version, change=Change.UPDATED)


def record_list_change(
    uow: UnitOfWork,
    table: SetupTable,
    kind: str,
    record: SetupRecord,
    what: str,
    *,
    old: object,
    new: object,
) -> SetupResult:
    """Version and audit for a list that belongs to a record. The caller wrote the list."""
    updated = table.update(record.id, {})
    uow.audit.record(
        action=f"{kind}.{what}_changed",
        resource_type=kind,
        resource_id=record.id,
        changes={"old": old, "new": new},
    )
    return SetupResult(id=updated.id, version=updated.version, change=Change.UPDATED)


def check_links(
    table: CatalogTable, ids: Iterable[UUID], *, already_linked: Collection[UUID], what: str
) -> Mapping[UUID, str]:
    """Codes by ID. A switched-off entry can stay where it is used, but cannot be added."""
    wanted = list(ids)
    if len(set(wanted)) != len(wanted):
        raise InvalidInputError(f"The same {what} is listed twice.")
    entries = table.entries(wanted)
    unusable = [
        str(entry_id)
        for entry_id in wanted
        if entry_id not in entries or not (entries[entry_id].active or entry_id in already_linked)
    ]
    if unusable:
        raise InvalidInputError(
            f"The {what} does not exist or is switched off.", details={"ids": unusable}
        )
    return {entry_id: entries[entry_id].code for entry_id in wanted}
