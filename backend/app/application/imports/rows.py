"""What the rows of each file mean (Doc 09 §26.6).

A row becomes the inputs of the same ``save_...`` functions that the screens use, so there is
one set of rules. Reading a row finds everything that is wrong with its cells. Saving it finds
what only the database knows.

Checking a file and applying it run the same code. The check only does not commit.
"""

from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from hashlib import sha256
from typing import ClassVar
from uuid import UUID

from app.application.imports.cells import Cells
from app.application.imports.ports import RowProblem
from app.application.imports.table import TableRow
from app.application.ports import UnitOfWork
from app.application.setup.catalogs import (
    AssetTypeInput,
    AssetTypeSkillInput,
    RegionInput,
    SkillInput,
    save_asset_type,
    save_asset_type_skills,
    save_region,
    save_skill,
)
from app.application.setup.common import KEEP, Given, SetupResult, combined
from app.application.setup.customers import (
    DUPLICATE_SERIAL_NUMBER,
    AssetInput,
    ContactInput,
    CustomerAccountInput,
    save_asset,
    save_contact,
    save_customer_account,
)
from app.application.setup.people import PERSON_DETAILS_KEPT
from app.application.setup.ports import SetupPerson, SetupTable
from app.application.setup.technicians import (
    TechnicianInput,
    TechnicianSkillInput,
    save_technician,
    save_technician_regions,
    save_technician_skills,
    save_technician_work_hours,
)
from app.common.exceptions import AppError, InvalidInputError
from app.domain.assets.enums import AssetStatus, SkillRequirement
from app.domain.organizations.enums import CustomerAccountStatus
from app.domain.setup.imports import ImportType
from app.domain.technicians.enums import TechnicianStatus

_WARNINGS = {
    DUPLICATE_SERIAL_NUMBER: (
        "serial_number",
        "Other equipment of this manufacturer has the same serial number.",
    ),
    PERSON_DETAILS_KEPT: (
        "name",
        "The name and phone number of this person stay as they are.",
    ),
}


def warning(code: str) -> RowProblem:
    column, message = _WARNINGS[code]
    return RowProblem(code=code, column=column, message=message)


def _ids(table: SetupTable, keys: Sequence[str], column: str, what: str) -> list[UUID]:
    """What a row points to, only in this organization. It is never created by accident."""
    found = table.ids(keys)
    if unknown := [key for key in keys if key not in found]:
        raise InvalidInputError(
            f"There is no {what} with the reference {', '.join(unknown)}.",
            code="UNKNOWN_REFERENCE",
            details={"field": column},
        )
    return [found[key] for key in keys]


def _state(version: int, person: SetupPerson | None = None) -> str:
    """Changes whenever somebody changes the record. The name and phone of a person have no
    version of their own, and a copy of them is not needed here."""
    if person is None:
        return str(version)
    details = f"{person.display_name}\n{person.phone or ''}"
    return f"{version}:{sha256(details.encode()).hexdigest()[:32]}"


def _record_state(table: SetupTable, key: str) -> str | None:
    record = table.lock_by_key(key)
    return None if record is None else _state(record.version)


# --- One class for each type --------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Column:
    name: str
    example: str
    required: bool = False


class ImportRow(ABC):
    """One row. It can only be saved when ``cells`` collected no problem."""

    columns: ClassVar[tuple[Column, ...]]
    # The fields of the ``save_...`` functions that have another name in the file.
    renamed: ClassVar[Mapping[str, str]] = {}
    key_column: ClassVar[str] = "code"

    # Finds the record again when the same file is uploaded again.
    key: str

    @abstractmethod
    def __init__(self, cells: Cells) -> None: ...

    @abstractmethod
    def state(self, uow: UnitOfWork) -> str | None:
        """Lock the record of this row and say how it is now. None: there is none yet."""

    @abstractmethod
    def save(self, uow: UnitOfWork) -> SetupResult:
        """The caller commits, or not."""

    def person(self) -> tuple[str, str] | None:
        """An email address, and everything that has to be the same in each row with it."""
        return None

    def machine(self) -> tuple[str, str] | None:
        """Manufacturer and serial number."""
        return None


class SkillRow(ImportRow):
    columns = (
        Column("code", "HVAC", required=True),
        Column("name", "Heating and air conditioning", required=True),
        Column("description", "Example: installs and repairs heating and cooling systems"),
        Column("active", "yes"),
    )

    def __init__(self, cells: Cells) -> None:
        self.key = cells.key_code()
        self._input = SkillInput(
            code=self.key,
            name=cells.text("name"),
            description=cells.text("description"),
            active=cells.flag("active"),
        )

    def state(self, uow: UnitOfWork) -> str | None:
        return _record_state(uow.setup.skills, self.key)

    def save(self, uow: UnitOfWork) -> SetupResult:
        return save_skill(uow, self._input)


class RegionRow(ImportRow):
    columns = (
        Column("code", "NORTH", required=True),
        Column("name", "Example: north of the city", required=True),
        Column("active", "yes"),
    )

    def __init__(self, cells: Cells) -> None:
        self.key = cells.key_code()
        self._input = RegionInput(
            code=self.key, name=cells.text("name"), active=cells.flag("active")
        )

    def state(self, uow: UnitOfWork) -> str | None:
        return _record_state(uow.setup.regions, self.key)

    def save(self, uow: UnitOfWork) -> SetupResult:
        return save_region(uow, self._input)


class AssetTypeRow(ImportRow):
    columns = (
        Column("code", "CHILLER", required=True),
        Column("name", "Example: water chiller", required=True),
        Column("required_skills", "HVAC"),
        Column("preferred_skills", "ELEC"),
        Column("active", "yes"),
    )
    renamed: ClassVar[Mapping[str, str]] = {"skills": "required_skills"}

    def __init__(self, cells: Cells) -> None:
        self.key = cells.key_code()
        self._input = AssetTypeInput(
            code=self.key, name=cells.text("name"), active=cells.flag("active")
        )
        required, preferred = cells.codes("required_skills"), cells.codes("preferred_skills")
        self._skills = {
            SkillRequirement.REQUIRED: required,
            SkillRequirement.PREFERRED: preferred,
        }
        if required is not KEEP and preferred is not KEEP and (both := {*required} & {*preferred}):
            cells.problem(
                "preferred_skills", f"Also in required_skills: {', '.join(sorted(both))}."
            )

    def state(self, uow: UnitOfWork) -> str | None:
        return _record_state(uow.setup.asset_types, self.key)

    def save(self, uow: UnitOfWork) -> SetupResult:
        result = save_asset_type(uow, self._input)
        if all(codes is KEEP for codes in self._skills.values()):
            return result
        # Each of the two columns is a list of its own, so an empty one keeps its part.
        needs = {
            skill_id: requirement
            for skill_id, requirement in uow.setup.asset_type_skills(result.id).items()
            if self._skills[requirement] is KEEP
        }
        for requirement, codes in self._skills.items():
            if codes is not KEEP:
                found = _ids(uow.setup.skills, codes, f"{requirement}_skills", "skill")
                needs |= dict.fromkeys(found, requirement)
        skills = [AssetTypeSkillInput(skill_id, needed) for skill_id, needed in needs.items()]
        return combined(result, save_asset_type_skills(uow, result.id, skills))


class TechnicianRow(ImportRow):
    columns = (
        Column("employee_ref", "E-100", required=True),
        Column("name", "Example Technician", required=True),
        Column("email", "technician@example.com", required=True),
        Column("phone", "+92 300 0000000"),
        Column("time_zone", "Asia/Karachi"),
        Column("max_active_jobs", "3"),
        Column("regions", "NORTH"),
        Column("skills", "HVAC:expert;ELEC:qualified:2027-06-30"),
        Column("work_days", "MON;TUE;WED;THU;FRI"),
        Column("work_start", "08:00"),
        Column("work_end", "17:00"),
        Column("status", "active"),
    )
    renamed: ClassVar[Mapping[str, str]] = {"work_hours": "work_end"}
    key_column = "employee_ref"

    def __init__(self, cells: Cells) -> None:
        self.key = cells.key("employee_ref")
        self._input = TechnicianInput(
            employee_ref=self.key,
            name=cells.text("name"),
            email=cells.email(),
            phone=cells.text("phone"),
            time_zone=cells.text("time_zone"),
            max_active_jobs=cells.number("max_active_jobs"),
            status=cells.one_of("status", TechnicianStatus),
        )
        self._regions = cells.codes("regions")
        self._skills = cells.skills()
        self._shifts = cells.shifts()

    def person(self) -> tuple[str, str] | None:
        # One person is only one technician.
        email = self._input.email
        return (email, self.key) if isinstance(email, str) else None

    def state(self, uow: UnitOfWork) -> str | None:
        record = uow.setup.technicians.lock_by_key(self.key)
        if record is None:
            return None
        return _state(record.version, uow.people.get(UUID(str(record.values["user_id"]))))

    def save(self, uow: UnitOfWork) -> SetupResult:
        result = save_technician(uow, self._input)
        if self._regions is not KEEP:
            regions = _ids(uow.setup.regions, self._regions, "regions", "region")
            result = combined(result, save_technician_regions(uow, result.id, regions))
        if self._skills is not KEEP:
            codes = [skill.code for skill in self._skills]
            found = _ids(uow.setup.skills, codes, "skills", "skill")
            skills = [
                TechnicianSkillInput(
                    skill_id=skill_id, proficiency=skill.proficiency, valid_until=skill.valid_until
                )
                for skill_id, skill in zip(found, self._skills, strict=True)
            ]
            result = combined(result, save_technician_skills(uow, result.id, skills))
        if self._shifts is not KEEP:
            hours = save_technician_work_hours(uow, result.id, self._shifts)
            result = combined(result, hours)
        return result


class CustomerRow(ImportRow):
    columns = (
        Column("account_ref", "C-100", required=True),
        Column("name", "Example Hotel", required=True),
        Column("email", "office@example.com"),
        Column("phone", "+92 21 0000000"),
        Column("address", "1 Example Road, Karachi"),
        Column("status", "active"),
    )
    renamed: ClassVar[Mapping[str, str]] = {"contact_email": "email", "contact_phone": "phone"}
    key_column = "account_ref"

    def __init__(self, cells: Cells) -> None:
        self.key = cells.key("account_ref")
        self._input = CustomerAccountInput(
            account_ref=self.key,
            name=cells.text("name"),
            contact_email=cells.email(),
            contact_phone=cells.text("phone"),
            address=cells.text("address"),
            status=cells.one_of("status", CustomerAccountStatus),
        )

    def state(self, uow: UnitOfWork) -> str | None:
        return _record_state(uow.setup.customer_accounts, self.key)

    def save(self, uow: UnitOfWork) -> SetupResult:
        return save_customer_account(uow, self._input)


class ContactRow(ImportRow):
    columns = (
        Column("account_ref", "C-100", required=True),
        Column("name", "Example Contact", required=True),
        Column("email", "contact@example.com", required=True),
        Column("phone", "+92 300 0000001"),
    )
    key_column = "email"

    def __init__(self, cells: Cells) -> None:
        self._account_ref = cells.key("account_ref")
        self._email = cells.key_email()
        self._input = ContactInput(
            name=cells.text("name"), email=self._email, phone=cells.text("phone")
        )
        self.key = f"{self._account_ref} {self._email}".strip()

    def person(self) -> tuple[str, str] | None:
        # A contact of two customers is in two rows. With another name in each, every upload
        # of the file would change it back and forth.
        if not self._email:
            return None
        return self._email, f"{self._input.name}\n{self._input.phone}"

    def state(self, uow: UnitOfWork) -> str | None:
        account = uow.setup.customer_accounts.lock_by_key(self._account_ref)
        person = uow.people.find_by_email(self._email)
        if account is None or person is None:
            return None
        access = uow.people.lock_contact(account.id, person.user_id)
        return None if access is None else _state(access.version, person)

    def save(self, uow: UnitOfWork) -> SetupResult:
        table = uow.setup.customer_accounts
        (account_id,) = _ids(table, [self._account_ref], "account_ref", "customer")
        return save_contact(uow, account_id, self._input)


class AssetRow(ImportRow):
    columns = (
        Column("asset_ref", "A-100", required=True),
        Column("account_ref", "C-100", required=True),
        Column("asset_type", "CHILLER", required=True),
        Column("manufacturer", "Example Maker"),
        Column("model", "X-200"),
        Column("serial_number", "SN-0001"),
        Column("region", "NORTH"),
        Column("site_address", "1 Example Road, Karachi"),
        Column("install_date", "2024-05-31"),
        Column("status", "active"),
    )
    renamed: ClassVar[Mapping[str, str]] = {
        "external_ref": "asset_ref",
        "customer_account_id": "account_ref",
        "asset_type_id": "asset_type",
        "service_region_id": "region",
    }
    key_column = "asset_ref"

    def __init__(self, cells: Cells) -> None:
        self.key = cells.key("asset_ref")
        self._account_ref = cells.text("account_ref")
        self._asset_type = cells.code("asset_type")
        self._region = cells.code("region")
        self._input = AssetInput(
            external_ref=self.key,
            manufacturer=cells.text("manufacturer"),
            model=cells.text("model"),
            serial_number=cells.text("serial_number"),
            site_address=cells.text("site_address"),
            install_date=cells.day("install_date"),
            status=cells.one_of("status", AssetStatus),
        )

    def machine(self) -> tuple[str, str] | None:
        manufacturer, serial_number = self._input.manufacturer, self._input.serial_number
        if isinstance(manufacturer, str) and isinstance(serial_number, str):
            return manufacturer, serial_number
        return None

    def state(self, uow: UnitOfWork) -> str | None:
        if isinstance(self._account_ref, str):
            # In the same order as ``save_asset``, so two people never wait for each other.
            uow.setup.customer_accounts.lock_by_key(self._account_ref)
        return _record_state(uow.setup.assets, self.key)

    def save(self, uow: UnitOfWork) -> SetupResult:
        setup = uow.setup

        def one(table: SetupTable, key: Given[str | None], column: str, what: str) -> Given[UUID]:
            return _ids(table, [key], column, what)[0] if isinstance(key, str) else KEEP

        asset = replace(
            self._input,
            customer_account_id=one(
                setup.customer_accounts, self._account_ref, "account_ref", "customer"
            ),
            asset_type_id=one(setup.asset_types, self._asset_type, "asset_type", "equipment type"),
            service_region_id=one(setup.regions, self._region, "region", "region"),
        )
        return save_asset(uow, asset)


ROWS: Mapping[ImportType, type[ImportRow]] = {
    ImportType.SKILLS: SkillRow,
    ImportType.REGIONS: RegionRow,
    ImportType.ASSET_TYPES: AssetTypeRow,
    ImportType.TECHNICIANS: TechnicianRow,
    ImportType.CUSTOMERS: CustomerRow,
    ImportType.CONTACTS: ContactRow,
    ImportType.ASSETS: AssetRow,
}


def column_names(import_type: ImportType) -> tuple[str, ...]:
    return tuple(column.name for column in ROWS[import_type].columns)


def required_columns(import_type: ImportType) -> frozenset[str]:
    return frozenset(column.name for column in ROWS[import_type].columns if column.required)


def example_row(import_type: ImportType) -> dict[str, str]:
    """The row of the template that shows how to fill it in."""
    return {column.name: column.example for column in ROWS[import_type].columns}


def row_problem(import_type: ImportType, error: AppError) -> RowProblem:
    """Names the column of the file instead of the field of the function."""
    fields = error.details.get("fields")
    field = fields[0] if isinstance(fields, list) and fields else error.details.get("field")
    column = ROWS[import_type].renamed.get(str(field), str(field))
    known = column in column_names(import_type)
    return RowProblem(code=error.code, column=column if known else None, message=error.message)


# --- The whole file -----------------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class ReadRow:
    number: int
    cells: Mapping[str, str]
    row: ImportRow
    errors: Sequence[RowProblem]
    warnings: Sequence[RowProblem]


def read_row(import_type: ImportType, cells: Mapping[str, str]) -> ImportRow:
    """A row that was found to be fine before."""
    return ROWS[import_type](Cells(cells))


def read_rows(import_type: ImportType, table: Sequence[TableRow]) -> Sequence[ReadRow]:
    """Everything that can be said without the database, also about rows that do not fit
    together."""
    kind = ROWS[import_type]
    the_example = example_row(import_type)
    keys: dict[str, int] = {}
    people: dict[str, tuple[int, str]] = {}
    machines: dict[tuple[str, str], int] = {}
    result = []
    for found in table:
        cells = Cells(found.cells)
        row = kind(cells)
        warnings = []
        if found.has_too_many_cells:
            cells.problem(
                None,
                "This row has more cells than the header. Put a text with a comma in"
                " quotation marks.",
                "TOO_MANY_CELLS",
            )
        if found.cells == the_example:
            cells.problem(
                None, "This is the example of the template. Delete this row.", "EXAMPLE_ROW"
            )
        if row.key and (first := keys.setdefault(row.key, found.number)) != found.number:
            cells.problem(
                kind.key_column, f"Row {first} is about the same record.", "DUPLICATE_ROW"
            )
        elif (person := row.person()) is not None:
            email, details = person
            first, expected = people.setdefault(email, (found.number, details))
            if details != expected:
                cells.problem(
                    "email",
                    f"Row {first} has the same email address, but other details.",
                    "DIFFERENT_PERSON",
                )
        machine = row.machine()
        if machine and machines.setdefault(machine, found.number) != found.number:
            warnings.append(warning(DUPLICATE_SERIAL_NUMBER))
        result.append(
            ReadRow(
                number=found.number,
                cells=found.cells,
                row=row,
                errors=tuple(cells.problems),
                warnings=tuple(warnings),
            )
        )
    return result
