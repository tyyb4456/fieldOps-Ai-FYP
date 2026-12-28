"""What is deleted by its age or on request, and what is known about it (ADR 0016)."""

from datetime import date, datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, Index, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.retention.requests import ErasureKind
from app.infrastructure.database.base import Base, CreatedAtMixin, TenantBase, enum_type


class AuditReason(CreatedAtMixin, TenantBase):
    """What a person typed as the reason of an audit entry.

    Nobody can change or delete an entry for 36 months, so words of people are not in it. They are
    here, and can go when somebody asks for it. ``id`` is the one of the entry. There is no foreign
    key, because its check would need one more index on the largest table.
    """

    __tablename__ = "audit_reasons"
    __table_args__ = (Index(None, "created_at"),)

    text: Mapped[str]


class Erasure(CreatedAtMixin, TenantBase):
    """Somebody has asked for the data of a person or a customer to be deleted. Only IDs, so it can
    stay. The same is written down next to the backups, because a restore brings the data back."""

    __tablename__ = "erasures"
    __table_args__ = (
        # What the regular job and the state look for.
        Index(
            "ix_erasures_open",
            "requested_at",
            postgresql_where=text("finished_at IS NULL OR provider_done_at IS NULL"),
        ),
        Index(None, "organization_id", "record_id"),
    )

    kind: Mapped[ErasureKind] = mapped_column(enum_type(ErasureKind, "kind"))
    # The person or the customer account. The row itself stays, and is empty.
    record_id: Mapped[UUID]
    requested_at: Mapped[datetime]
    # Everything that is ours is gone. Empty also while a complaint of theirs is open again, after a
    # restore: its words go when it has ended.
    finished_at: Mapped[datetime | None]
    # What is still to be deleted at Clerk. Empty when it is done.
    clerk_user_id: Mapped[str | None]
    clerk_invitation_ids: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'")
    )
    provider_done_at: Mapped[datetime | None]


class RetentionSwitch(Base):
    """Whether old data is really deleted, or only counted. One row for the whole server, so this is
    not a tenant table."""

    __tablename__ = "retention_switch"

    # Always "by_age".
    name: Mapped[str] = mapped_column(primary_key=True)
    is_on: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    changed_at: Mapped[datetime] = mapped_column(server_default=func.now())
    # The last run. When it is too long ago, the clock may be wrong.
    looked_at: Mapped[datetime] = mapped_column(server_default=func.now())
    # Why nothing at all is deleted at the moment, although it is on.
    stopped: Mapped[str | None]


class RetentionDay(Base):
    """How much of one kind was due on one day. A number that is suddenly much larger stops the
    deletion. For the whole server, so this is not a tenant table."""

    __tablename__ = "retention_days"
    __table_args__ = (CheckConstraint("due >= 0 AND deleted >= 0", name="numbers_not_negative"),)

    kind: Mapped[str] = mapped_column(primary_key=True)
    day: Mapped[date] = mapped_column(primary_key=True)
    # The largest number of the day.
    due: Mapped[int]
    deleted: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    # False: it was much more than usual, and nobody has said yes to it.
    is_fine: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
