"""Skills, regions, and asset types. Switching an entry off is an edit with ``active=False``."""

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from uuid import UUID

from app.application.context import ActorContext
from app.application.ports import UnitOfWork
from app.application.setup.common import (
    ANY_CHANGE,
    KEEP,
    Edit,
    Given,
    SetupResult,
    SetupUseCase,
    check_links,
    check_version,
    find_existing,
    once,
    record_list_change,
    required_text,
    save,
    text,
    unchanged,
    unless_kept,
)
from app.application.setup.ports import CatalogTable
from app.domain.assets.enums import SkillRequirement
from app.domain.catalogs.rules import normalize_code
from app.domain.setup.rules import MAX_DESCRIPTION, MAX_NAME


@dataclass(frozen=True, slots=True, kw_only=True)
class RegionInput:
    code: Given[str] = KEEP
    name: Given[str | None] = KEEP
    active: Given[bool] = KEEP


@dataclass(frozen=True, slots=True, kw_only=True)
class AssetTypeInput(RegionInput):
    pass


@dataclass(frozen=True, slots=True, kw_only=True)
class SkillInput(RegionInput):
    description: Given[str | None] = KEEP


def _save_entry(
    uow: UnitOfWork,
    table: CatalogTable,
    kind: str,
    entry: RegionInput,
    edit: Edit,
    **more: Given[str | None],
) -> SetupResult:
    code = unless_kept(entry.code, normalize_code)
    values: Mapping[str, object] = {
        "code": code,
        "name": unless_kept(
            entry.name, lambda name: required_text(name, "A name", "name", MAX_NAME)
        ),
        "active": entry.active,
        **more,
    }
    existing = find_existing(table, None if code is KEEP else code, edit)
    return save(
        uow,
        table,
        kind,
        existing,
        values,
        required={"code": "A code", "name": "A name"},
        fixed=("code",),
    )


def save_skill(uow: UnitOfWork, skill: SkillInput, edit: Edit = ANY_CHANGE) -> SetupResult:
    description = unless_kept(
        skill.description, lambda value: text(value, "description", MAX_DESCRIPTION)
    )
    return _save_entry(uow, uow.setup.skills, "skill", skill, edit, description=description)


def save_region(uow: UnitOfWork, region: RegionInput, edit: Edit = ANY_CHANGE) -> SetupResult:
    return _save_entry(uow, uow.setup.regions, "region", region, edit)


def save_asset_type(
    uow: UnitOfWork, asset_type: AssetTypeInput, edit: Edit = ANY_CHANGE
) -> SetupResult:
    return _save_entry(uow, uow.setup.asset_types, "asset_type", asset_type, edit)


class UpsertSkill(SetupUseCase):
    def execute(
        self,
        actor: ActorContext,
        skill: SkillInput,
        edit: Edit = ANY_CHANGE,
        *,
        idempotency_key: str | None = None,
    ) -> SetupResult:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            result = once(
                uow,
                "skill.save",
                idempotency_key,
                asdict(skill),
                lambda: save_skill(uow, skill, edit),
            )
            uow.commit()
            return result


class UpsertRegion(SetupUseCase):
    def execute(
        self,
        actor: ActorContext,
        region: RegionInput,
        edit: Edit = ANY_CHANGE,
        *,
        idempotency_key: str | None = None,
    ) -> SetupResult:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            result = once(
                uow,
                "region.save",
                idempotency_key,
                asdict(region),
                lambda: save_region(uow, region, edit),
            )
            uow.commit()
            return result


class UpsertAssetType(SetupUseCase):
    def execute(
        self,
        actor: ActorContext,
        asset_type: AssetTypeInput,
        edit: Edit = ANY_CHANGE,
        *,
        idempotency_key: str | None = None,
    ) -> SetupResult:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            result = once(
                uow,
                "asset_type.save",
                idempotency_key,
                asdict(asset_type),
                lambda: save_asset_type(uow, asset_type, edit),
            )
            uow.commit()
            return result


@dataclass(frozen=True, slots=True)
class AssetTypeSkillInput:
    skill_id: UUID
    requirement: SkillRequirement


def save_asset_type_skills(
    uow: UnitOfWork,
    asset_type_id: UUID,
    skills: Sequence[AssetTypeSkillInput],
    expected_version: int | None = None,
) -> SetupResult:
    table = uow.setup.asset_types
    asset_type = table.lock(asset_type_id)
    check_version(asset_type, expected_version)
    old = uow.setup.asset_type_skills(asset_type_id)
    codes = check_links(
        uow.setup.skills,
        [skill.skill_id for skill in skills],
        already_linked=old.keys(),
        what="skill",
        field="skills",
    )
    new = {skill.skill_id: skill.requirement for skill in skills}
    if new == old:
        return unchanged(asset_type)
    old_entries = uow.setup.skills.entries(old)
    uow.setup.replace_asset_type_skills(asset_type_id, new)
    return record_list_change(
        uow,
        table,
        "asset_type",
        asset_type,
        "skills",
        old={old_entries[skill_id].code: value for skill_id, value in old.items()},
        new={codes[skill_id]: value for skill_id, value in new.items()},
    )


class SetAssetTypeSkills(SetupUseCase):
    """Replaces the whole list. Work orders that already exist keep their own copy."""

    def execute(
        self,
        actor: ActorContext,
        asset_type_id: UUID,
        skills: Sequence[AssetTypeSkillInput],
        *,
        expected_version: int | None = None,
    ) -> SetupResult:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            result = save_asset_type_skills(uow, asset_type_id, skills, expected_version)
            uow.commit()
            return result
