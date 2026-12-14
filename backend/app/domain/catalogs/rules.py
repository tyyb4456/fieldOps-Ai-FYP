"""Catalog codes. CSV files and links between records use them (Doc 09 §26.1)."""

import re

from app.common.exceptions import InvalidInputError

_CODE = re.compile(r"[A-Z0-9_-]{2,40}")


def normalize_code(code: str) -> str:
    """Upper case, so that ``hvac`` and ``HVAC`` cannot become two skills."""
    code = code.strip().upper()
    if _CODE.fullmatch(code) is None:
        raise InvalidInputError(
            "A code has 2 to 40 letters, digits, '_' or '-'.", details={"field": "code"}
        )
    return code
