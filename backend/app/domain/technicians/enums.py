"""Technician values (Doc 03 §4.17)."""

from enum import StrEnum


class TechnicianStatus(StrEnum):
    ACTIVE = "active"
    INACTIVE = "inactive"
