"""Technician values (Doc 03 §4.17)."""

from enum import StrEnum


class TechnicianStatus(StrEnum):
    ACTIVE = "active"
    INACTIVE = "inactive"


class Proficiency(StrEnum):
    BASIC = "basic"
    QUALIFIED = "qualified"
    EXPERT = "expert"


class TimeOffKind(StrEnum):
    LEAVE = "leave"
    SICK = "sick"
    TRAINING = "training"
    OTHER = "other"


class TimeOffSource(StrEnum):
    ADMIN = "admin"
    TECHNICIAN = "technician"
