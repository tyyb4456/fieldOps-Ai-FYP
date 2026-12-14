"""Named time zones, such as Asia/Karachi."""

from zoneinfo import ZoneInfo

from app.common.exceptions import InvalidInputError


def check_time_zone(name: str) -> None:
    try:
        ZoneInfo(name)
    except (ValueError, OSError, KeyError):
        raise InvalidInputError(
            "The time zone is not known. Example: Asia/Karachi.", details={"field": "time_zone"}
        ) from None
