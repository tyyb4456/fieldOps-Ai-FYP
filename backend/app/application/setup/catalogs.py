"""Skills, regions, and asset types. Switching an entry off is an edit with ``active=False``."""

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from app.application.context import ActorContext
from app.application.setup.common import (
    ANY_CHANGE,
    Edit,
    SetupResult,
    SetupUseCase,
    check_links,
    check_version,
    find_existing,
    record_list_change,
    required_text,
    save,
    text,
    unchanged,
)
from app.domain.assets.enums import SkillRequirement
from app.domain.catalogs.rules import normalize_code


@dataclass(frozen=True, slots=True, kw_only=True)
class SkillInput:
    code: str
    name: str
    description: str | None = None
    active: bool = True


class UpsertSkill(SetupUseCase):
    def execute(
        self, actor: ActorContext, skill: SkillInput, edit: Edit = ANY_CHANGE
    ) -> SetupResult:
        actor.require(self.required_permission)
        code = normalize_code(skill.code)
        values = {
            "code": code,
            "name": required_text(skill.name, "A name"),
            "description": text(skill.description),
            "active": skill.active,
        }
        with self._open_unit_of_work(actor) as uow:
            table = uow.setup.skills
            existing = find_existing(table, code, edit)
            result = save(uow, table, "skill", existing, values, fixed=("code",))
            uow.commit()
            return result


@dataclass(frozen=True, slots=True, kw_only=True)
class RegionInput:
    code: str
    name: str
    active: bool = True


class UpsertRegion(SetupUseCase):
    def execute(
        self, actor: ActorContext, region: RegionInput, edit: Edit = ANY_CHANGE
    ) -> SetupResult:
        actor.require(self.required_permission)
        code = normalize_code(region.code)
        values = {
            "code": code,
            "name": required_text(region.name, "A name"),
            "active": region.active,
        }
        with self._open_unit_of_work(actor) as uow:
            table = uow.setup.regions
            existing = find_existing(table, code, edit)
            result = save(uow, table, "region", existing, values, fixed=("code",))
            uow.commit()
            return result


@dataclass(frozen=True, slots=True, kw_only=True)
class AssetTypeInput:
    code: str
    name: str
    active: bool = True


class UpsertAssetType(SetupUseCase):
    def execute(
        self, actor: ActorContext, asset_type: AssetTypeInput, edit: Edit = ANY_CHANGE
    ) -> SetupResult:
        actor.require(self.required_permission)
        code = normalize_code(asset_type.code)
        values = {
            "code": code,
            "name": required_text(asset_type.name, "A name"),
            "active": asset_type.active,
        }
        with self._open_unit_of_work(actor) as uow:
            table = uow.setup.asset_types
            existing = find_existing(table, code, edit)
            result = save(uow, table, "asset_type", existing, values, fixed=("code",))
            uow.commit()
            return result


@dataclass(frozen=True, slots=True)
class AssetTypeSkillInput:
    skill_id: UUID
    requirement: SkillRequirement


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
            table = uow.setup.asset_types
            asset_type = table.lock(asset_type_id)
            check_version(asset_type, expected_version)
            old = uow.setup.asset_type_skills(asset_type_id)
            codes = check_links(
                uow.setup.skills,
                [skill.skill_id for skill in skills],
                already_linked=old.keys(),
                what="skill",
            )
            new = {skill.skill_id: skill.requirement for skill in skills}
            if new == old:
                return unchanged(asset_type)
            old_entries = uow.setup.skills.entries(old)
            uow.setup.replace_asset_type_skills(asset_type_id, new)
            result = record_list_change(
                uow,
                table,
                "asset_type",
                asset_type,
                "skills",
                old={old_entries[skill_id].code: value for skill_id, value in old.items()},
                new={codes[skill_id]: value for skill_id, value in new.items()},
            )
            uow.commit()
            return result
