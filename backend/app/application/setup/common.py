"""How every setup record is created and changed (Doc 02 §2.29).

Screens, CSV import, and the demo seed use the same use cases, but ask for different things:
a screen says "create this" or "change version 3", an import says "make it look like this".
``Edit`` holds that difference. Saving the same values again writes nothing, so an import can
be repeated. What is not given stays as it is: a field that a screen did not send, and an empty
cell of a CSV file.

Each use case is a permission check and a transaction around a ``save_...`` function. An import
calls these functions itself, because one row of a file can need several of them in one
transaction.
"""

from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, replace
from enum import Enum, StrEnum
from typing import ClassVar, Final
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
from app.domain.setup.rules import MAX_REASON


class SetupUseCase:
    required_permission: ClassVar[Permission] = Permission.SETUP_MANAGE

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work


class Keep(Enum):
    KEEP = "keep"


KEEP: Final = Keep.KEEP
# A value, or nothing said about it. ``None`` is a value: it clears the field.
type Given[T] = T | Keep


def unless_kept[T, R](value: Given[T], clean: Callable[[T], R]) -> Given[R]:
    return KEEP if value is KEEP else clean(value)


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
    # Saved in the audit log when the status changes.
    reason: str | None = None


ANY_CHANGE = Edit()


def combined(first: SetupResult, second: SetupResult) -> SetupResult:
    """Two steps on one record, as one change."""
    change = second.change if first.change is Change.UNCHANGED else first.change
    return replace(
        first,
        version=max(first.version, second.version),
        change=change,
        warnings=(*first.warnings, *second.warnings),
    )


def once(
    uow: UnitOfWork,
    operation: str,
    key: str | None,
    request: Mapping[str, object],
    change: Callable[[], SetupResult],
) -> SetupResult:
    """A repeated request gets the first result. Without a key, the change always runs."""
    if key is None:
        return change()
    earlier = uow.idempotency.begin(operation=operation, key=key, request=request)
    if earlier is not None and earlier.resource_id is not None:
        return SetupResult(
            id=earlier.resource_id,
            version=int(str(earlier.result["version"])),
            change=Change(str(earlier.result["change"])),
            warnings=tuple(str(earlier.result["warnings"]).split()),
        )
    result = change()
    uow.idempotency.complete(
        operation=operation,
        key=key,
        resource_id=result.id,
        result={
            "version": result.version,
            "change": result.change,
            "warnings": " ".join(result.warnings),
        },
    )
    return result


def text(value: str | None, field: str, limit: int) -> str | None:
    """Blank text is no text."""
    cleaned = (value or "").strip() or None
    if cleaned is not None and len(cleaned) > limit:
        raise InvalidInputError(
            f"This is too long. Use at most {limit} characters.", details={"field": field}
        )
    if cleaned is not None and "\x00" in cleaned:
        raise InvalidInputError(
            "This text has a character that is not allowed.", details={"field": field}
        )
    return cleaned


def required_text(value: str | None, what: str, field: str, limit: int) -> str:
    cleaned = text(value, field, limit)
    if cleaned is None:
        raise InvalidInputError(f"{what} is required.", details={"field": field})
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
    required: Mapping[str, str] | None = None,
    fixed: Collection[str] = (),
    private: Collection[str] = (),
) -> SetupResult:
    """Write the record and its audit event. The caller commits.

    ``required`` says what a new record cannot be without, with a name for people. ``fixed``
    fields cannot change after creation. For ``private`` fields the audit log says that they
    changed, but not their value (Doc 03 §12).
    """
    values = {field: value for field, value in values.items() if value is not KEEP}
    if existing is None:
        for field, what in (required or {}).items():
            if values.get(field) is None:
                raise InvalidInputError(f"{what} is required.", details={"field": field})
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
    status: Given[StrEnum],
    *,
    action: str,
    reason: str | None,
) -> SetupResult:
    if status is KEEP or record.values["status"] == status:
        return unchanged(record)
    updated = table.update(record.id, {"status": status})
    uow.audit.record(
        action=f"{kind}.{action}",
        resource_type=kind,
        resource_id=record.id,
        reason=text(reason, "reason", MAX_REASON),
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
    table: CatalogTable,
    ids: Iterable[UUID],
    *,
    already_linked: Collection[UUID],
    what: str,
    field: str,
) -> Mapping[UUID, str]:
    """Codes by ID. A switched-off entry can stay where it is used, but cannot be added."""
    wanted = list(ids)
    if len(set(wanted)) != len(wanted):
        raise InvalidInputError(f"The same {what} is listed twice.", details={"field": field})
    entries = table.entries(wanted)
    unusable = [
        str(entry_id)
        for entry_id in wanted
        if entry_id not in entries or not (entries[entry_id].active or entry_id in already_linked)
    ]
    if unusable:
        raise InvalidInputError(
            f"The {what} does not exist or is switched off.",
            details={"field": field, "ids": unusable},
        )
    return {entry_id: entries[entry_id].code for entry_id in wanted}
