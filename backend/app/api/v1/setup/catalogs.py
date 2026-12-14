"""Skills, regions, asset types, and the setup status (Doc 09 §26.2, §26.7)."""

from uuid import UUID

from fastapi import APIRouter, status

from app.api.dependencies.context import CurrentActor, IdempotencyKey, UnitOfWorkFactoryDep
from app.api.pagination import decode_cursor, next_cursor
from app.api.v1.complaints.routes import Limit, SearchText
from app.api.v1.setup.schemas import (
    AssetTypeCreate,
    AssetTypeOut,
    AssetTypePage,
    AssetTypeSkillsUpdate,
    AssetTypeUpdate,
    RegionCreate,
    RegionOut,
    RegionPage,
    RegionUpdate,
    SetupSaved,
    SetupStatusOut,
    SkillCreate,
    SkillOut,
    SkillPage,
    SkillUpdate,
)
from app.application.setup.catalogs import (
    AssetTypeInput,
    AssetTypeSkillInput,
    RegionInput,
    SetAssetTypeSkills,
    SkillInput,
    UpsertAssetType,
    UpsertRegion,
    UpsertSkill,
)
from app.application.setup.common import Edit
from app.application.setup.read import GetSetupStatus, ListAssetTypes, ListRegions, ListSkills
from app.application.setup.views import Page

router = APIRouter(prefix="/admin", tags=["setup"])


@router.get("/setup/status")
def get_setup_status(actor: CurrentActor, uow: UnitOfWorkFactoryDep) -> SetupStatusOut:
    """What is there, and what is missing before jobs can be assigned. It blocks nothing."""
    return SetupStatusOut.model_validate(GetSetupStatus(uow).execute(actor))


@router.get("/skills")
def list_skills(
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    q: SearchText = None,
    active: bool | None = None,
    cursor: str | None = None,
    limit: Limit = 25,
) -> SkillPage:
    page = Page(after_id=decode_cursor(cursor), limit=limit + 1, text=q)
    rows = ListSkills(uow).execute(actor, page, active=active)
    return SkillPage(
        items=[SkillOut.model_validate(row) for row in rows[:limit]],
        next_cursor=next_cursor(rows, limit),
    )


@router.post("/skills", status_code=status.HTTP_201_CREATED)
def create_skill(
    body: SkillCreate,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> SetupSaved:
    skill, edit = SkillInput(**body.given()), Edit(create_only=True)
    return SetupSaved.of(
        UpsertSkill(uow).execute(actor, skill, edit, idempotency_key=idempotency_key)
    )


@router.patch("/skills/{skill_id}")
def update_skill(
    skill_id: UUID, body: SkillUpdate, actor: CurrentActor, uow: UnitOfWorkFactoryDep
) -> SetupSaved:
    edit = Edit(record_id=skill_id, expected_version=body.expected_version)
    return SetupSaved.of(UpsertSkill(uow).execute(actor, SkillInput(**body.given()), edit))


@router.get("/regions")
def list_regions(
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    q: SearchText = None,
    active: bool | None = None,
    cursor: str | None = None,
    limit: Limit = 25,
) -> RegionPage:
    page = Page(after_id=decode_cursor(cursor), limit=limit + 1, text=q)
    rows = ListRegions(uow).execute(actor, page, active=active)
    return RegionPage(
        items=[RegionOut.model_validate(row) for row in rows[:limit]],
        next_cursor=next_cursor(rows, limit),
    )


@router.post("/regions", status_code=status.HTTP_201_CREATED)
def create_region(
    body: RegionCreate,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> SetupSaved:
    region, edit = RegionInput(**body.given()), Edit(create_only=True)
    return SetupSaved.of(
        UpsertRegion(uow).execute(actor, region, edit, idempotency_key=idempotency_key)
    )


@router.patch("/regions/{region_id}")
def update_region(
    region_id: UUID, body: RegionUpdate, actor: CurrentActor, uow: UnitOfWorkFactoryDep
) -> SetupSaved:
    edit = Edit(record_id=region_id, expected_version=body.expected_version)
    return SetupSaved.of(UpsertRegion(uow).execute(actor, RegionInput(**body.given()), edit))


@router.get("/asset-types")
def list_asset_types(
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    q: SearchText = None,
    active: bool | None = None,
    cursor: str | None = None,
    limit: Limit = 25,
) -> AssetTypePage:
    page = Page(after_id=decode_cursor(cursor), limit=limit + 1, text=q)
    rows = ListAssetTypes(uow).execute(actor, page, active=active)
    return AssetTypePage(
        items=[AssetTypeOut.model_validate(row) for row in rows[:limit]],
        next_cursor=next_cursor(rows, limit),
    )


@router.post("/asset-types", status_code=status.HTTP_201_CREATED)
def create_asset_type(
    body: AssetTypeCreate,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> SetupSaved:
    asset_type, edit = AssetTypeInput(**body.given()), Edit(create_only=True)
    return SetupSaved.of(
        UpsertAssetType(uow).execute(actor, asset_type, edit, idempotency_key=idempotency_key)
    )


@router.patch("/asset-types/{asset_type_id}")
def update_asset_type(
    asset_type_id: UUID, body: AssetTypeUpdate, actor: CurrentActor, uow: UnitOfWorkFactoryDep
) -> SetupSaved:
    edit = Edit(record_id=asset_type_id, expected_version=body.expected_version)
    return SetupSaved.of(UpsertAssetType(uow).execute(actor, AssetTypeInput(**body.given()), edit))


@router.put("/asset-types/{asset_type_id}/skills")
def set_asset_type_skills(
    asset_type_id: UUID,
    body: AssetTypeSkillsUpdate,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
) -> SetupSaved:
    """What a job on this equipment needs. Work orders that already exist keep their own list."""
    skills = [AssetTypeSkillInput(skill.skill_id, skill.requirement) for skill in body.skills]
    return SetupSaved.of(
        SetAssetTypeSkills(uow).execute(
            actor, asset_type_id, skills, expected_version=body.expected_version
        )
    )
