"""Asset values (Doc 03 §4.17)."""

from enum import StrEnum


class AssetStatus(StrEnum):
    ACTIVE = "active"
    RETIRED = "retired"
