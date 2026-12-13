"""Setup data: skills, regions, asset types, and when technicians work.

Revision ID: 0007
Revises: 0006
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "asset_types",
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("code ~ '^[A-Z0-9_-]{2,40}$'", name=op.f("ck_asset_types_code_format")),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], name=op.f("fk_asset_types_organization_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_asset_types")),
        sa.UniqueConstraint(
            "organization_id", "code", name=op.f("uq_asset_types_organization_id_code")
        ),
        sa.UniqueConstraint(
            "organization_id", "id", name=op.f("uq_asset_types_organization_id_id")
        ),
    )
    op.create_table(
        "service_regions",
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "code ~ '^[A-Z0-9_-]{2,40}$'", name=op.f("ck_service_regions_code_format")
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_service_regions_organization_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_service_regions")),
        sa.UniqueConstraint(
            "organization_id", "code", name=op.f("uq_service_regions_organization_id_code")
        ),
        sa.UniqueConstraint(
            "organization_id", "id", name=op.f("uq_service_regions_organization_id_id")
        ),
    )
    op.create_table(
        "skill_catalog",
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "code ~ '^[A-Z0-9_-]{2,40}$'", name=op.f("ck_skill_catalog_code_format")
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], name=op.f("fk_skill_catalog_organization_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_skill_catalog")),
        sa.UniqueConstraint(
            "organization_id", "code", name=op.f("uq_skill_catalog_organization_id_code")
        ),
        sa.UniqueConstraint(
            "organization_id", "id", name=op.f("uq_skill_catalog_organization_id_id")
        ),
    )
    op.create_table(
        "asset_type_skills",
        sa.Column("asset_type_id", sa.Uuid(), nullable=False),
        sa.Column("skill_id", sa.Uuid(), nullable=False),
        sa.Column(
            "requirement",
            sa.Enum(
                "required",
                "preferred",
                name="requirement",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id", "asset_type_id"],
            ["asset_types.organization_id", "asset_types.id"],
            name="fk_asset_type_skills_asset_type_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "skill_id"],
            ["skill_catalog.organization_id", "skill_catalog.id"],
            name="fk_asset_type_skills_skill_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_asset_type_skills_organization_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_asset_type_skills")),
        sa.UniqueConstraint(
            "asset_type_id", "skill_id", name=op.f("uq_asset_type_skills_asset_type_id_skill_id")
        ),
    )
    op.create_table(
        "technician_regions",
        sa.Column("technician_profile_id", sa.Uuid(), nullable=False),
        sa.Column("service_region_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id", "service_region_id"],
            ["service_regions.organization_id", "service_regions.id"],
            name="fk_technician_regions_service_region_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "technician_profile_id"],
            ["technician_profiles.organization_id", "technician_profiles.id"],
            name="fk_technician_regions_technician_profile_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_technician_regions_organization_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_technician_regions")),
        sa.UniqueConstraint(
            "technician_profile_id",
            "service_region_id",
            name=op.f("uq_technician_regions_technician_profile_id_service_region_id"),
        ),
    )
    op.create_table(
        "technician_skills",
        sa.Column("technician_profile_id", sa.Uuid(), nullable=False),
        sa.Column("skill_id", sa.Uuid(), nullable=False),
        sa.Column(
            "proficiency",
            sa.Enum(
                "basic",
                "qualified",
                "expert",
                name="proficiency",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column("valid_until", sa.Date(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id", "skill_id"],
            ["skill_catalog.organization_id", "skill_catalog.id"],
            name="fk_technician_skills_skill_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "technician_profile_id"],
            ["technician_profiles.organization_id", "technician_profiles.id"],
            name="fk_technician_skills_technician_profile_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_technician_skills_organization_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_technician_skills")),
        sa.UniqueConstraint(
            "technician_profile_id",
            "skill_id",
            name=op.f("uq_technician_skills_technician_profile_id_skill_id"),
        ),
    )
    op.create_table(
        "technician_time_off",
        sa.Column("technician_profile_id", sa.Uuid(), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "leave",
                "sick",
                "training",
                "other",
                name="kind",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "source",
            sa.Enum(
                "admin",
                "technician",
                name="source",
                native_enum=False,
                create_constraint=True,
                length=50,
            ),
            nullable=False,
        ),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "ends_at > starts_at", name=op.f("ck_technician_time_off_ends_after_start")
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name=op.f("fk_technician_time_off_created_by_user_id"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "technician_profile_id"],
            ["technician_profiles.organization_id", "technician_profiles.id"],
            name="fk_technician_time_off_technician_profile_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_technician_time_off_organization_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_technician_time_off")),
    )
    op.create_index(
        "ix_technician_time_off_period",
        "technician_time_off",
        ["organization_id", "technician_profile_id", "ends_at"],
        unique=False,
    )
    op.create_table(
        "technician_work_hours",
        sa.Column("technician_profile_id", sa.Uuid(), nullable=False),
        sa.Column("weekday", sa.SmallInteger(), nullable=False),
        sa.Column("start_time", sa.Time(), nullable=False),
        sa.Column("end_time", sa.Time(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "end_time > start_time OR end_time = '00:00:00'::time",
            name=op.f("ck_technician_work_hours_ends_after_start"),
        ),
        sa.CheckConstraint(
            "weekday BETWEEN 1 AND 7", name=op.f("ck_technician_work_hours_weekday_iso")
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "technician_profile_id"],
            ["technician_profiles.organization_id", "technician_profiles.id"],
            name="fk_technician_work_hours_technician_profile_id",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_technician_work_hours_organization_id"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_technician_work_hours")),
        sa.UniqueConstraint(
            "technician_profile_id", "weekday", "start_time", name="uq_technician_work_hours_start"
        ),
    )
    # Every asset needs a type. Assets that exist already get one called "Unspecified", in their
    # own organization, so an admin can find and correct them.
    op.add_column("assets", sa.Column("asset_type_id", sa.Uuid(), nullable=True))
    op.execute(
        """
        INSERT INTO asset_types (id, organization_id, code, name, active, version)
        SELECT gen_random_uuid(), organization_id, 'UNSPECIFIED', 'Unspecified', true, 1
        FROM assets GROUP BY organization_id
        """
    )
    op.execute(
        """
        UPDATE assets SET asset_type_id = asset_types.id
        FROM asset_types WHERE asset_types.organization_id = assets.organization_id
        """
    )
    op.alter_column("assets", "asset_type_id", nullable=False)
    op.add_column("assets", sa.Column("service_region_id", sa.Uuid(), nullable=True))
    op.add_column("assets", sa.Column("install_date", sa.Date(), nullable=True))
    op.create_foreign_key(
        "fk_assets_service_region_id",
        "assets",
        "service_regions",
        ["organization_id", "service_region_id"],
        ["organization_id", "id"],
    )
    op.create_foreign_key(
        "fk_assets_asset_type_id",
        "assets",
        "asset_types",
        ["organization_id", "asset_type_id"],
        ["organization_id", "id"],
    )

    # The default only fills existing rows; the application sets the value for new ones.
    op.add_column(
        "customer_account_members",
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
    )
    op.alter_column("customer_account_members", "version", server_default=None)


def downgrade() -> None:
    op.drop_column("customer_account_members", "version")
    op.drop_constraint("fk_assets_asset_type_id", "assets", type_="foreignkey")
    op.drop_constraint("fk_assets_service_region_id", "assets", type_="foreignkey")
    op.drop_column("assets", "install_date")
    op.drop_column("assets", "service_region_id")
    op.drop_column("assets", "asset_type_id")
    op.drop_table("technician_work_hours")
    op.drop_index("ix_technician_time_off_period", table_name="technician_time_off")
    op.drop_table("technician_time_off")
    op.drop_table("technician_skills")
    op.drop_table("technician_regions")
    op.drop_table("asset_type_skills")
    op.drop_table("skill_catalog")
    op.drop_table("service_regions")
    op.drop_table("asset_types")
