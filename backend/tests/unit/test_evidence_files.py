"""What an uploaded photo or file is, what is kept of it, its name, and the size of a request."""

import re
from datetime import UTC, datetime, timedelta
from io import BytesIO

import pytest
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient
from PIL import Image

from app.api.middleware.body_limit import MAX_BODY_BYTES, MAX_UPLOAD_BYTES, UPLOAD_PATHS
from app.application.evidence.content import clean_file
from app.common.exceptions import FileTooLargeError, FileTypeNotAllowedError, InvalidInputError
from app.domain.complaints.enums import ComplaintStatus
from app.domain.evidence.enums import EvidenceType
from app.domain.evidence.rules import (
    JPEG,
    MAX_FILE_BYTES,
    MAX_FILE_NAME,
    PDF,
    PNG,
    WEBP,
    ascii_name,
    check_description,
    customer_may_add_files,
    download_name,
    file_kind,
    shown_name,
)
from tests.images import leaks, opened, pdf, photo
from tests.signed_in import SIGNED_IN, app_for_everybody

NOW = datetime(2026, 12, 15, 12, tzinfo=UTC)

# --- What it is ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("content", "kind"),
    [
        (photo("JPEG"), JPEG),
        (photo("PNG"), PNG),
        (photo("WEBP"), WEBP),
        (pdf(), PDF),
        (photo("GIF", with_location=False), None),
        (photo("BMP", with_location=False), None),
        (b"<html><script>alert(1)</script></html>", None),
        (b"MZ\x90\x00 a program", None),
        (b"RIFF\x00\x00\x00\x00AVI LIST", None),
        (b"", None),
    ],
)
def test_the_content_decides_what_a_file_is(content: bytes, kind: object) -> None:
    assert file_kind(content) == kind


@pytest.mark.parametrize(
    "content",
    [b"<svg onload='alert(1)'/>", b"GIF89a....", b"\x00\x00\x00 ftypmp42 a video"],
)
def test_other_files_are_refused_whatever_their_name(content: bytes) -> None:
    with pytest.raises(FileTypeNotAllowedError, match="JPEG, PNG, WebP"):
        clean_file(content)


def test_a_file_that_is_too_large_is_refused_before_it_is_opened() -> None:
    with pytest.raises(FileTooLargeError, match="10 MB"):
        clean_file(b"\xff\xd8\xff" + b"\x00" * MAX_FILE_BYTES)
    with pytest.raises(InvalidInputError, match="empty"):
        clean_file(b"")


# --- What is kept of a photo --------------------------------------------------------------


@pytest.mark.parametrize("format", ["JPEG", "PNG", "WEBP"])
def test_location_and_everything_else_a_phone_adds_is_removed(format: str) -> None:
    original = photo(format)
    assert leaks(original)

    clean = clean_file(original)

    assert not leaks(clean.content)
    assert dict(opened(clean.content).getexif()) == {}
    assert clean.kind.evidence_type is EvidenceType.PHOTO
    assert clean.preview is not None
    assert not leaks(clean.preview)
    assert opened(clean.preview).format == "JPEG"


@pytest.mark.parametrize("format", ["JPEG", "PNG", "WEBP"])
def test_a_photo_stays_the_right_way_up(format: str) -> None:
    clean = clean_file(photo(format, size=(300, 200), turned=True))

    assert opened(clean.content).size == (200, 300)
    assert clean.preview is not None
    assert opened(clean.preview).size == (200, 300)


def test_the_preview_is_small_and_has_no_transparency() -> None:
    clean = clean_file(photo("PNG", size=(4000, 1000), mode="RGBA", with_location=False))

    assert clean.preview is not None
    small = opened(clean.preview)
    assert small.size == (640, 160)
    assert small.mode == "RGB"
    assert opened(clean.content).mode == "RGBA"


@pytest.mark.parametrize("format", ["JPEG", "PNG", "WEBP"])
def test_a_broken_photo_is_refused(format: str) -> None:
    whole = photo(format, size=(400, 400), with_location=False)

    for broken in (whole[: len(whole) // 2], whole[:24] + b"\x00" * 200):
        with pytest.raises(InvalidInputError, match="damaged"):
            clean_file(broken)


def test_a_photo_with_too_many_pixels_is_refused_before_it_is_decoded() -> None:
    # Small as a file, but it would need gigabytes of memory.
    for size in ((8000, 7000), (20000, 20000)):
        content = photo("PNG", size=size, mode="1", with_location=False)
        assert len(content) < MAX_FILE_BYTES
        with pytest.raises(InvalidInputError, match="too large"):
            clean_file(content)


def test_a_pdf_is_kept_as_it_is_but_must_be_whole() -> None:
    clean = clean_file(pdf())
    assert (clean.kind, clean.content, clean.preview) == (PDF, pdf(), None)

    with pytest.raises(InvalidInputError, match="damaged"):
        clean_file(pdf()[:40])


def test_pillow_does_not_load_more_than_one_frame() -> None:
    frames = [Image.new("RGB", (50, 50), colour) for colour in ("red", "blue")]
    output = BytesIO()
    frames[0].save(output, "WEBP", save_all=True, append_images=frames[1:])

    clean = clean_file(output.getvalue())

    assert getattr(opened(clean.content), "n_frames", 1) == 1


# --- Names --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sent", "shown"),
    [
        ("pump.jpg", "pump.jpg"),
        ("../../etc/passwd", "passwd"),
        ("C:\\Users\\me\\Pictures\\pump.jpg", "pump.jpg"),
        ("pu\x00mp\u200b\n.jpg", "pump.jpg"),
        ("  ...  ", "file"),
        ("", "file"),
        ("a" * 300 + ".jpg", "a" * MAX_FILE_NAME),
    ],
)
def test_the_shown_name_is_only_a_name(sent: str, shown: str) -> None:
    assert shown_name(sent) == shown


@pytest.mark.parametrize(
    ("stored", "kind", "download", "plain"),
    [
        ("pump.jpg", JPEG, "pump.jpg", "pump.jpg"),
        ("invoice.exe", PDF, "invoice.pdf", "invoice.pdf"),
        ("photo.pdf", PNG, "photo.png", "photo.png"),
        ('a"b;c\r\nd.jpg', JPEG, "a_b_cd.jpg", "a_b_cd.jpg"),
        ("Prüfung 東京.webp", WEBP, "Prüfung 東京.webp", "Prufung.webp"),
        ("東京.jpg", JPEG, "東京.jpg", "file.jpg"),
        (".htaccess", JPEG, "htaccess.jpg", "htaccess.jpg"),
    ],
)
def test_the_download_name_is_safe_and_has_the_right_ending(
    stored: str, kind: object, download: str, plain: str
) -> None:
    name = download_name(stored, kind)  # type: ignore[arg-type]

    assert name == download
    assert ascii_name(name) == plain
    assert ascii_name(name).isascii()


def test_a_description_is_short_text_or_nothing() -> None:
    assert check_description("  ") is None
    assert check_description(" Leak at the valve ") == "Leak at the valve"
    with pytest.raises(InvalidInputError, match="too long"):
        check_description("x" * 501)


# --- When a customer may add files --------------------------------------------------------


@pytest.mark.parametrize("status", ComplaintStatus)
def test_a_customer_adds_files_while_open_and_drafts_for_a_reopening(
    status: ComplaintStatus,
) -> None:
    open_ = status not in (
        ComplaintStatus.REJECTED,
        ComplaintStatus.COMPLETED,
        ComplaintStatus.CANCELLED,
    )
    later = NOW + timedelta(days=1)
    earlier = NOW - timedelta(days=1)
    for draft in (False, True):
        assert customer_may_add_files(status, None, now=NOW, draft=draft) is open_
        assert customer_may_add_files(status, earlier, now=NOW, draft=draft) is open_
        assert customer_may_add_files(status, later, now=NOW, draft=draft) is (open_ or draft)


# --- The size of a request ----------------------------------------------------------------


def test_only_the_upload_routes_take_ten_megabytes() -> None:
    assert MAX_BODY_BYTES < MAX_FILE_BYTES < MAX_UPLOAD_BYTES
    app = app_for_everybody()
    uploads = {
        context.path
        for context in iter_route_contexts(app.routes)
        if isinstance(context.route, APIRoute)
        and "POST" in (context.methods or set())
        and UPLOAD_PATHS.fullmatch(re.sub(r"\{[a-z_]+\}", "x", context.path or ""))
    }
    assert uploads == {
        "/api/v1/complaints/{complaint_id}/files",
        "/api/v1/work-orders/{work_order_id}/files",
    }

    piece = b"x" * 1024 * 1024
    nobody = {"Content-Type": "multipart/form-data; boundary=b"}
    form = {**nobody, **SIGNED_IN}
    between = piece * (MAX_BODY_BYTES // len(piece) + 1)
    pieces = MAX_UPLOAD_BYTES // len(piece) + 1
    above = piece * pieces
    with TestClient(app) as client:
        # Larger than a CSV file: refused elsewhere, but read by the upload, which then finds
        # that it is not a real form.
        elsewhere = client.post("/api/v1/complaints/x/notes", content=between, headers=form)
        upload = client.post("/api/v1/complaints/x/files", content=between, headers=form)
        too_large = client.post("/api/v1/work-orders/x/files", content=above, headers=form)
        streamed = client.post(
            "/api/v1/complaints/x/files", content=(piece for _ in range(pieces)), headers=form
        )
        # Without a sign-in nobody reads it.
        unread = client.post("/api/v1/complaints/x/files", content=between, headers=nobody)

    assert elsewhere.status_code == 413
    assert upload.status_code == 400
    assert too_large.status_code == 413
    assert streamed.status_code == 413
    assert unread.status_code == 401
