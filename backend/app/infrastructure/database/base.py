"""Declarative base, shared columns, and the tenant foreign-key helper."""

from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar
from uuid import UUID, uuid4

from sqlalchemy import (
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    MetaData,
    Text,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, declared_attr, mapped_column

JsonObject = dict[str, Any]


class Base(DeclarativeBase):
    # Fixed names, so migrations can refer to every constraint.
    metadata = MetaData(
        naming_convention={
            "pk": "pk_%(table_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
        }
    )
    type_annotation_map: ClassVar[dict[Any, Any]] = {
        datetime: DateTime(timezone=True),
        UUID: Uuid(),
        str: Text(),
        JsonObject: JSONB(),
    }


class IdMixin:
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class CreatedAtMixin:
    """For rows that are never edited.

    ``clock_timestamp()`` keeps rows written in one transaction in order;
    ``now()`` would give them all the same time.
    """

    created_at: Mapped[datetime] = mapped_column(server_default=func.clock_timestamp())


class TenantMixin:
    """Every table except ``organizations`` and ``users`` uses this (ADR 0004).

    ``infrastructure/database/tenancy.py`` filters and guards these tables.
    """

    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"))


class TenantBase(IdMixin, TenantMixin, Base):
    """What every tenant table extends."""

    __abstract__ = True


class VersionMixin:
    """Optimistic concurrency: an UPDATE of a row that changed meanwhile fails."""

    version: Mapped[int] = mapped_column(Integer, nullable=False)

    @declared_attr.directive
    def __mapper_args__(cls) -> dict[str, Any]:
        return {"version_id_col": cls.version}


def enum_type(enum: type[StrEnum], name: str) -> Enum:
    """Text with a check constraint, not a PostgreSQL enum type (ADR 0004)."""
    return Enum(
        enum,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=50,
        values_callable=lambda members: [member.value for member in members],
    )


def tenant_fk(
    table: str, column: str, target: str, *, use_alter: bool = False, ondelete: str | None = None
) -> ForeignKeyConstraint:
    """A foreign key that includes the organization, so cross-organization links fail."""
    return ForeignKeyConstraint(
        ["organization_id", column],
        [f"{target}.organization_id", f"{target}.id"],
        name=f"fk_{table}_{column}",
        use_alter=use_alter,
        ondelete=ondelete,
    )
