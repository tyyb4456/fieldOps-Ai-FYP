"""Setup data: catalogs, customers, assets, and the people behind them."""

from collections.abc import Iterable, Mapping, Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, select, union_all
from sqlalchemy.orm import Session

from app.application.setup.ports import (
    CatalogEntry,
    ContactAccess,
    SetupPerson,
    SetupRecord,
)
from app.common.exceptions import NotFoundError
from app.domain.assets.enums import SkillRequirement
from app.domain.organizations.enums import MembershipStatus, StaffRole, UserStatus
from app.infrastructure.database.base import Base
from app.infrastructure.database.models import (
    Asset,
    AssetType,
    AssetTypeSkill,
    CustomerAccount,
    CustomerAccountMember,
    OrganizationMember,
    ServiceRegion,
    Skill,
    TechnicianProfile,
    User,
)
from app.infrastructure.repositories.base import TenantRepository


class SqlSetupTable:
    """Implements ``SetupTable`` and, for tables with a code, ``CatalogTable``."""

    def __init__(
        self,
        session: Session,
        organization_id: UUID,
        model: type[Any],
        *,
        key: str,
        fields: Sequence[str],
    ) -> None:
        self._rows = TenantRepository[Any](model, session, organization_id)
        self._session = session
        self._model = model
        self._fields = (key, *fields)
        self.key = key

    def lock(self, record_id: UUID) -> SetupRecord:
        return self._record(self._rows.get(record_id, for_update=True))

    def lock_by_key(self, key: str) -> SetupRecord | None:
        row = self._session.scalars(
            self._rows.query()
            .where(getattr(self._model, self.key) == key)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).one_or_none()
        return None if row is None else self._record(row)

    def ids(self, keys: Iterable[str]) -> Mapping[str, UUID]:
        column = getattr(self._model, self.key)
        rows = self._session.scalars(self._rows.query().where(column.in_(list(keys))))
        return {getattr(row, self.key): row.id for row in rows}

    def insert(self, values: Mapping[str, object]) -> SetupRecord:
        return self._record(self._rows.add(self._model(**values)))

    def update(self, record_id: UUID, values: Mapping[str, object]) -> SetupRecord:
        row = self._rows.get(record_id)
        for field, value in values.items():
            setattr(row, field, value)
        # Also when no column changed, so that the version goes up.
        row.updated_at = func.now()
        self._session.flush()
        return self._record(row)

    def entries(self, ids: Iterable[UUID]) -> Mapping[UUID, CatalogEntry]:
        rows = self._session.scalars(self._rows.query().where(self._model.id.in_(list(ids))))
        return {row.id: CatalogEntry(code=row.code, active=row.active) for row in rows}

    def _record(self, row: Any) -> SetupRecord:
        return SetupRecord(
            id=row.id,
            version=row.version,
            values={field: getattr(row, field) for field in self._fields},
        )


class SqlSetupRepository:
    """Implements ``app.application.setup.ports.SetupRepository``."""

    def __init__(self, session: Session, organization_id: UUID) -> None:
        self._session = session
        self._organization_id = organization_id

        def table(model: type[Any], key: str, *fields: str) -> SqlSetupTable:
            return SqlSetupTable(session, organization_id, model, key=key, fields=fields)

        self.skills = table(Skill, "code", "name", "description", "active")
        self.regions = table(ServiceRegion, "code", "name", "active")
        self.asset_types = table(AssetType, "code", "name", "active")
        self.technicians = table(
            TechnicianProfile, "employee_ref", "user_id", "time_zone", "max_active_jobs", "status"
        )
        self.customer_accounts = table(
            CustomerAccount,
            "account_ref",
            "name",
            "contact_email",
            "contact_phone",
            "address",
            "status",
        )
        self.assets = table(
            Asset,
            "external_ref",
            "customer_account_id",
            "asset_type_id",
            "service_region_id",
            "manufacturer",
            "model",
            "serial_number",
            "site_address",
            "location",
            "install_date",
            "notes",
            "status",
        )

    def asset_type_skills(self, asset_type_id: UUID) -> Mapping[UUID, SkillRequirement]:
        rows = self._session.scalars(
            select(AssetTypeSkill).where(
                AssetTypeSkill.organization_id == self._organization_id,
                AssetTypeSkill.asset_type_id == asset_type_id,
            )
        )
        return {row.skill_id: row.requirement for row in rows}

    def replace_asset_type_skills(
        self, asset_type_id: UUID, skills: Mapping[UUID, SkillRequirement]
    ) -> None:
        self._session.execute(
            delete(AssetTypeSkill).where(
                AssetTypeSkill.organization_id == self._organization_id,
                AssetTypeSkill.asset_type_id == asset_type_id,
            )
        )
        self._session.add_all(
            AssetTypeSkill(
                organization_id=self._organization_id,
                asset_type_id=asset_type_id,
                skill_id=skill_id,
                requirement=requirement,
            )
            for skill_id, requirement in skills.items()
        )
        self._session.flush()

    def has_asset_with_serial(
        self, *, manufacturer: str, serial_number: str, except_id: UUID
    ) -> bool:
        found = self._session.scalars(
            select(Asset.id)
            .where(
                Asset.organization_id == self._organization_id,
                Asset.manufacturer == manufacturer,
                Asset.serial_number == serial_number,
                Asset.id != except_id,
            )
            .limit(1)
        ).first()
        return found is not None


class SqlPeopleRepository:
    """Implements ``app.application.setup.ports.PeopleRepository``."""

    def __init__(self, session: Session, organization_id: UUID) -> None:
        self._session = session
        self._organization_id = organization_id

    def get(self, user_id: UUID) -> SetupPerson:
        return _person(self._session.get_one(User, user_id))

    def find_by_email(self, email: str) -> SetupPerson | None:
        user = self._session.scalars(select(User).where(User.email == email)).one_or_none()
        return None if user is None else _person(user)

    def add_invited(self, *, email: str, display_name: str, phone: str | None) -> SetupPerson:
        user = User(email=email, display_name=display_name, phone=phone, status=UserStatus.INVITED)
        self._session.add(user)
        self._session.flush()
        return _person(user)

    def may_be_edited(self, user_id: UUID, *, lock: bool = True) -> bool:
        user = self._session.get_one(
            User, user_id, with_for_update=True if lock else None, populate_existing=True
        )
        if user.status is not UserStatus.INVITED:
            return False
        # Tables, not models: this question must look past the organization, and the session
        # filters models (``tenancy.py``). Nothing but yes or no leaves this method.
        tables = [Base.metadata.tables[m.__tablename__] for m in _MEMBERSHIPS]
        elsewhere = union_all(
            *(
                select(table.c.id).where(
                    table.c.user_id == user_id,
                    table.c.organization_id != self._organization_id,
                )
                for table in tables
            )
        )
        return self._session.execute(elsewhere.limit(1)).first() is None

    def update(self, user_id: UUID, *, display_name: str, phone: str | None) -> None:
        user = self._session.get_one(User, user_id)
        user.display_name = display_name
        user.phone = phone
        self._session.flush()

    def staff_role(self, user_id: UUID) -> StaffRole | None:
        return self._session.scalars(
            select(OrganizationMember.role).where(
                OrganizationMember.organization_id == self._organization_id,
                OrganizationMember.user_id == user_id,
            )
        ).one_or_none()

    def add_technician_membership(self, user_id: UUID) -> None:
        self._session.add(
            OrganizationMember(
                organization_id=self._organization_id,
                user_id=user_id,
                role=StaffRole.TECHNICIAN,
                status=MembershipStatus.INVITED,
            )
        )
        self._session.flush()

    def lock_contact(self, account_id: UUID, user_id: UUID) -> ContactAccess | None:
        member = self._contact(account_id, user_id)
        return None if member is None else _access(member)

    def add_contact(self, account_id: UUID, user_id: UUID) -> ContactAccess:
        member = CustomerAccountMember(
            organization_id=self._organization_id,
            customer_account_id=account_id,
            user_id=user_id,
            status=MembershipStatus.INVITED,
        )
        self._session.add(member)
        self._session.flush()
        return _access(member)

    def set_contact_status(
        self, account_id: UUID, user_id: UUID, status: MembershipStatus
    ) -> ContactAccess:
        member = self._contact(account_id, user_id)
        if member is None:
            raise NotFoundError()
        member.status = status
        self._session.flush()
        return _access(member)

    def _contact(self, account_id: UUID, user_id: UUID) -> CustomerAccountMember | None:
        return self._session.scalars(
            select(CustomerAccountMember)
            .where(
                CustomerAccountMember.organization_id == self._organization_id,
                CustomerAccountMember.customer_account_id == account_id,
                CustomerAccountMember.user_id == user_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        ).one_or_none()


_MEMBERSHIPS = (OrganizationMember, CustomerAccountMember)


def _person(user: User) -> SetupPerson:
    return SetupPerson(
        user_id=user.id, email=user.email, display_name=user.display_name, phone=user.phone
    )


def _access(member: CustomerAccountMember) -> ContactAccess:
    return ContactAccess(status=member.status, version=member.version)
