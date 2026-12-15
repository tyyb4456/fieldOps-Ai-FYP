"""Rules about photos and files that need no database (ADR 0008, Doc 11 §9.1)."""

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime

from app.common.exceptions import InvalidInputError
from app.domain.complaints.enums import ComplaintStatus
from app.domain.evidence.enums import EvidenceType
from app.domain.lifecycle import FINISHED

MAX_FILE_BYTES = 10 * 1024 * 1024
FILES_PER_COMPLAINT = 20
FILES_PER_HOUR = 60
# A photo of a phone has 12 to 50 million. More is an attack or a mistake, and would need a
# lot of memory to open.
MAX_PIXELS = 50_000_000
MAX_FILE_NAME = 200
MAX_DESCRIPTION = 500
# Drafts that no form used, and uploads that never finished, are deleted after this.
UNUSED_FILE_HOURS = 24
UNFINISHED_UPLOAD_HOURS = 1

ALLOWED = "Only photos (JPEG, PNG, WebP) and PDF files can be added."


@dataclass(frozen=True, slots=True)
class FileKind:
    evidence_type: EvidenceType
    content_type: str
    # Of the stored file, whatever the name said.
    extension: str


JPEG = FileKind(EvidenceType.PHOTO, "image/jpeg", "jpg")
PNG = FileKind(EvidenceType.PHOTO, "image/png", "png")
WEBP = FileKind(EvidenceType.PHOTO, "image/webp", "webp")
PDF = FileKind(EvidenceType.DOCUMENT, "application/pdf", "pdf")


def file_kind(content: bytes) -> FileKind | None:
    """From the first bytes, never from the name or what the browser said."""
    if content.startswith(b"\xff\xd8\xff"):
        return JPEG
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return PNG
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return WEBP
    if content.startswith(b"%PDF-"):
        return PDF
    return None


_UNSAFE = re.compile(r'[<>:"/\\|?*;]')


def shown_name(name: str) -> str:
    """Only the last part of a path, without characters that nobody can see. Never empty."""
    last = name.replace("\\", "/").rsplit("/", 1)[-1]
    visible = "".join(sign for sign in last if sign.isprintable())
    return visible.strip(" .")[:MAX_FILE_NAME] or "file"


def download_name(name: str, kind: FileKind) -> str:
    """The name a browser saves the file as: the stored name, with the ending of what the file
    really is, and nothing a file system or a header could misread."""
    stem = shown_name(name)
    if "." in stem:
        stem = stem.rsplit(".", 1)[0]
    stem = _UNSAFE.sub("_", stem).strip(" .") or "file"
    return f"{stem[: MAX_FILE_NAME - 10]}.{kind.extension}"


def ascii_name(name: str) -> str:
    """For browsers that do not read the UTF-8 name. ``name`` comes from ``download_name``."""
    stem, _, extension = name.rpartition(".")
    plain = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode()
    plain = re.sub(r"[^A-Za-z0-9_ -]", "_", plain).strip(" _") or "file"
    return f"{plain}.{extension}"


def check_description(description: str | None) -> str | None:
    if description is None:
        return None
    cleaned = description.strip()
    if len(cleaned) > MAX_DESCRIPTION:
        raise InvalidInputError("The description is too long.", details={"field": "description"})
    return cleaned or None


def customer_may_add_files(
    status: ComplaintStatus, reopen_until: datetime | None, *, now: datetime, draft: bool
) -> bool:
    """While the complaint is open. After its end only for a reopening, so only as a draft that
    the reopening then uses."""
    if status not in FINISHED:
        return True
    return draft and reopen_until is not None and now <= reopen_until
