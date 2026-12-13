"""Asset values (Doc 03 §4.17)."""

from enum import StrEnum


class AssetStatus(StrEnum):
    ACTIVE = "active"
    RETIRED = "retired"


class SkillRequirement(StrEnum):
    """``preferred`` only helps ranking. It never makes anyone ineligible."""

    REQUIRED = "required"
    PREFERRED = "preferred"
