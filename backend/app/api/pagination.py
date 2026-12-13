"""Opaque cursors (Doc 09 §18)."""

import base64
from uuid import UUID

from app.common.exceptions import InvalidInputError


def encode_cursor(last_id: UUID) -> str:
    return base64.urlsafe_b64encode(last_id.bytes).rstrip(b"=").decode()


def decode_cursor(cursor: str | None) -> UUID | None:
    """The cursor only marks a position. It gives no access to the row it points to."""
    if cursor is None:
        return None
    try:
        return UUID(bytes=base64.b64decode(cursor + "==", altchars=b"-_", validate=True))
    except ValueError:  # Also covers binascii.Error.
        raise InvalidInputError("This page link is not valid.") from None
