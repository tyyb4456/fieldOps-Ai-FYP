"""The real ClamAV, with the settings of ``docker-compose.yml``:

    docker compose --profile clamav up -d --wait
    uv run pytest -m clamav

The signatures of the image can be old, so their age does not count here."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pymupdf
import pytest

from app.application.scanning import FileLockedError, ScanFailedError, ScanProblem, VirusFoundError
from app.config import MalwareScanner, Settings
from app.domain.complaints.enums import ComplaintStatus
from app.domain.knowledge.documents import MAX_FILE_BYTES
from app.domain.organizations.enums import Role
from app.infrastructure.clamav import ClamAvScanner, _over_the_limits
from app.infrastructure.scanners import build_scanner
from tests.integration.test_file_checks import Checks, checks  # noqa: F401 - a fixture
from tests.integration.test_knowledge import Knowledge, http, knowledge  # noqa: F401 - fixtures
from tests.pdfs import pdf

pytestmark = pytest.mark.clamav

# The harmless test file of https://www.eicar.org. In pieces, so that no virus scanner reports
# this repository.
EICAR = b"".join(
    (rb"X5O!P%@AP[4\PZX54(P^)", b"7CC)7}$", b"EICAR-STANDARD-", b"ANTIVIRUS-TEST-", b"FILE!$H+H*")
)


def _with_attachment(content: bytes, **options: Any) -> bytes:
    document: Any = pymupdf.open(stream=pdf(), filetype="pdf")  # type: ignore[no-untyped-call]
    document.embfile_add("attachment.txt", content)
    return bytes(document.tobytes(**options))


@pytest.fixture
def scanner() -> ClamAvScanner:
    settings = Settings(
        malware_scanner=MalwareScanner.CLAMAV, clamav_max_signature_days=365, _env_file=None
    )
    found = build_scanner(settings)
    assert isinstance(found, ClamAvScanner)
    return found


@pytest.fixture
def save(tmp_path: Path) -> Callable[[bytes], Path]:
    def write(content: bytes) -> Path:
        path = tmp_path / "document.pdf"
        path.write_bytes(content)
        return path

    return write


def test_a_good_pdf_passes(scanner: ClamAvScanner, save: Callable[[bytes], Path]) -> None:
    scanner.scan(save(pdf(3)))


@pytest.mark.parametrize("content", [EICAR, _with_attachment(EICAR)], ids=["alone", "in a PDF"])
def test_the_test_virus_is_found(
    scanner: ClamAvScanner, save: Callable[[bytes], Path], content: bytes
) -> None:
    with pytest.raises(VirusFoundError):
        scanner.scan(save(content))


def test_the_biggest_upload_is_scanned_to_its_end(
    scanner: ClamAvScanner, save: Callable[[bytes], Path]
) -> None:
    document = _with_attachment(EICAR)
    filler = b"%" + b"x" * (MAX_FILE_BYTES - len(document) - 2) + b"\n"
    head, rest = document.split(b"\n", 1)
    big = head + b"\n" + filler + rest
    assert len(big) == MAX_FILE_BYTES
    with pytest.raises(VirusFoundError):
        scanner.scan(save(big))


def test_a_file_over_the_limits_is_not_scanned(
    scanner: ClamAvScanner, save: Callable[[bytes], Path]
) -> None:
    with pytest.raises(ScanFailedError) as failed:
        scanner.scan(save(_over_the_limits()))
    assert failed.value.problem is ScanProblem.SCAN_FAILED


@pytest.mark.parametrize("password", ["", "secret"])
def test_an_encrypted_pdf_does_not_pass(
    scanner: ClamAvScanner, save: Callable[[bytes], Path], password: str
) -> None:
    """Without a password to open it, ClamAV still finds nothing in it."""
    content = _with_attachment(
        EICAR, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw=password, owner_pw="owner"
    )
    with pytest.raises(FileLockedError):
        scanner.scan(save(content))


def test_the_whole_way_of_a_file_of_a_complaint(
    checks: Checks,  # noqa: F811
    scanner: ClamAvScanner,
) -> None:
    complaint_id = checks.files.closing.at(ComplaintStatus.PENDING_ADMIN_REVIEW)
    good = checks.upload(complaint_id, pdf())
    bad = checks.upload(complaint_id, _with_attachment(EICAR))
    # It opens without a password, but the scanner cannot look into it.
    locked = checks.upload(
        complaint_id,
        _with_attachment(
            b"x", encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="", owner_pw="owner"
        ),
    )
    checks.work(scanner)

    states = {checks.files.row(one).status.value for one in (good, bad)}
    assert states == {"available", "refused"}
    assert checks.files.content(Role.ADMIN, str(good)).status_code == 200
    assert checks.audit(bad) == [("evidence.refused", "virus")]
    assert checks.audit(locked) == [("evidence.refused", "encrypted")]


def test_the_whole_way_of_a_document(
    knowledge: Knowledge,  # noqa: F811
    scanner: ClamAvScanner,
) -> None:
    knowledge.with_scanner(scanner)
    good = knowledge.upload(pdf(3))
    bad = knowledge.upload(_with_attachment(EICAR))
    locked = knowledge.upload(
        _with_attachment(b"x", encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="", owner_pw="owner")
    )
    knowledge.work()

    assert knowledge.state(good) == ("succeeded", "checked", None, None)
    assert knowledge.state(bad) == ("succeeded", "rejected", "virus", None)
    assert knowledge.state(locked) == ("succeeded", "rejected", "password", None)
