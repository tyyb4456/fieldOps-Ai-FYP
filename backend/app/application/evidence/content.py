"""What is inside an uploaded file, and a clean copy of it (Doc 11 §9.1).

A photo is opened, turned the right way up, and saved again. The new file has the pixels and
the colour profile, and nothing else: no location, no camera, no time, no comments. A PDF is
kept as it is, and only ever downloaded, never shown inside our pages.
"""

import warnings
from dataclasses import dataclass
from io import BytesIO

from PIL import Image, ImageOps

from app.common.exceptions import FileTooLargeError, FileTypeNotAllowedError, InvalidInputError
from app.domain.evidence.rules import (
    ALLOWED,
    JPEG,
    MAX_FILE_BYTES,
    MAX_PIXELS,
    PDF,
    PNG,
    WEBP,
    FileKind,
    file_kind,
)

PREVIEW_SIZE = (640, 640)
PREVIEW_TYPE = "image/jpeg"

_TOO_LARGE = "A file can be at most 10 MB."
_DAMAGED = "This file is damaged or cannot be read. Choose another one."
_TOO_MANY_PIXELS = "This photo is too large. Take a new photo, or make it smaller first."
_PILLOW_FORMAT = {JPEG: "JPEG", PNG: "PNG", WEBP: "WEBP"}
# Readers find this near the end of every PDF. Its absence means a cut-off file.
_PDF_END = b"%%EOF"


@dataclass(frozen=True, slots=True)
class CleanFile:
    kind: FileKind
    content: bytes
    # A small JPEG for lists, only for photos.
    preview: bytes | None


def clean_file(content: bytes) -> CleanFile:
    """Raises ``FileTooLargeError``, ``FileTypeNotAllowedError``, or ``InvalidInputError``."""
    if len(content) > MAX_FILE_BYTES:
        raise FileTooLargeError(_TOO_LARGE)
    if not content:
        raise InvalidInputError("This file is empty.", details={"field": "file"})
    kind = file_kind(content)
    if kind is None:
        raise FileTypeNotAllowedError(ALLOWED)
    if kind is PDF:
        if _PDF_END not in content[-1024:]:
            raise InvalidInputError(_DAMAGED, details={"field": "file"})
        return CleanFile(kind, content, None)
    return _clean_photo(content, kind)


def _clean_photo(content: bytes, kind: FileKind) -> CleanFile:
    try:
        with warnings.catch_warnings():
            # Pillow only warns at first. Here it is an error, like everything else too large.
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(content), formats=[_PILLOW_FORMAT[kind]]) as opened:
                width, height = opened.size
                # Before anything is decoded: the header alone says how much memory it needs.
                if width * height > MAX_PIXELS:
                    raise InvalidInputError(_TOO_MANY_PIXELS, details={"field": "file"})
                opened.load()
                colours = opened.info.get("icc_profile")
                upright = ImageOps.exif_transpose(opened)
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise InvalidInputError(_TOO_MANY_PIXELS, details={"field": "file"}) from None
    except (OSError, SyntaxError, ValueError, EOFError):
        # Pillow says so for a cut-off or broken file, and for one that only looks like a photo.
        raise InvalidInputError(_DAMAGED, details={"field": "file"}) from None
    # Whatever the file brought along. The image itself does not need it.
    upright.info = {}
    return CleanFile(kind, _save(upright, kind, colours), _preview(upright))


def _save(image: Image.Image, kind: FileKind, colours: bytes | None) -> bytes:
    options: dict[str, object] = {}
    if colours:
        options["icc_profile"] = colours
    if kind in (JPEG, WEBP):
        options["quality"] = 92
    output = BytesIO()
    image.save(output, _PILLOW_FORMAT[kind], **options)
    return output.getvalue()


def _preview(image: Image.Image) -> bytes:
    small = image.copy()
    small.thumbnail(PREVIEW_SIZE)
    if small.mode not in ("RGB", "L"):
        # Transparent parts become white, as on a page.
        rgba = small.convert("RGBA")
        small = Image.new("RGB", rgba.size, "white")
        small.paste(rgba, mask=rgba.getchannel("A"))
    output = BytesIO()
    small.save(output, "JPEG", quality=80)
    return output.getvalue()
