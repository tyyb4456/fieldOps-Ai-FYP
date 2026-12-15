"""Photos and PDF files made by the tests. Never real photos."""

from io import BytesIO

from PIL import Image

ORIENTATION = 0x0112
MAKE = 0x010F
GPS = 0x8825
# What a phone writes, and what must never reach anybody else.
CAMERA = "PhoneMaker"
PLACE = b"<x:xmpmeta>Hidden Street 1</x:xmpmeta>"
COMMENT = b"taken at home"


def photo(
    format: str = "JPEG",
    *,
    size: tuple[int, int] = (300, 200),
    mode: str = "RGB",
    turned: bool = False,
    with_location: bool = True,
) -> bytes:
    """A red picture, with what a phone adds to it. ``turned``: the camera says "turn it by 90
    degrees", as phones do when they are held upright."""
    image = Image.new(mode, size, "red" if mode != "1" else 1)
    options: dict[str, object] = {}
    if with_location:
        exif = Image.Exif()
        exif[MAKE] = CAMERA
        exif[GPS] = {1: "N", 2: (52.0, 31.0, 12.0), 3: "E", 4: (13.0, 24.0, 0.0)}
        if turned:
            exif[ORIENTATION] = 6
        options["exif"] = exif.tobytes()
        if format in ("JPEG", "WEBP"):
            options["xmp"] = PLACE
        if format == "JPEG":
            options["comment"] = COMMENT
    output = BytesIO()
    image.save(output, format, **options)
    return output.getvalue()


def pdf() -> bytes:
    return (
        b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
        b"2 0 obj<</Type/Pages/Kids[]/Count 0>>endobj\n"
        b"trailer<</Root 1 0 R>>\n%%EOF\n"
    )


def leaks(content: bytes) -> bool:
    """Whether anything a phone added is still in the file."""
    return any(secret in content for secret in (CAMERA.encode(), PLACE, COMMENT, b"Exif"))


def opened(content: bytes) -> Image.Image:
    image = Image.open(BytesIO(content))
    image.load()
    return image
