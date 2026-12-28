"""ClamAV behind its interface, with a made-up server. ``integration/test_clamav.py`` asks the
real one."""

import time
from pathlib import Path

import pytest

from app.application.scanning import (
    FileLockedError,
    ScanFailedError,
    ScanProblem,
    VirusFoundError,
)
from app.domain.knowledge.documents import MAX_FILE_BYTES
from tests.clamav import BAD_ANSWERS, ENCRYPTED, Script, fake_clamav

UNAVAILABLE = {
    "away",
    "old signatures",
    "no signatures",
    "says ok over its limits",
    "says ok about encrypted files",
}


@pytest.fixture
def path(tmp_path: Path) -> Path:
    path = tmp_path / "document.pdf"
    path.write_bytes(b"%PDF" + bytes(200_000))
    return path


def test_a_file_passes_with_a_clear_answer(path: Path) -> None:
    script = Script()
    with fake_clamav(script) as scanner:
        scanner.scan(path)
        scanner.scan(path)
    # It gets the whole file, and the settings are tried once.
    assert script.files == [path.read_bytes()] * 2
    assert script.commands == [b"zVERSION\0", *[b"zINSTREAM\0"] * 3, b"zVERSION\0", b"zINSTREAM\0"]


@pytest.mark.parametrize("name", list(BAD_ANSWERS))
def test_any_other_answer_is_no_yes(path: Path, name: str) -> None:
    started = time.monotonic()
    with fake_clamav(BAD_ANSWERS[name]) as scanner, pytest.raises(ScanFailedError) as failed:
        scanner.scan(path)
    expected = ScanProblem.SCANNER_UNAVAILABLE if name in UNAVAILABLE else ScanProblem.SCAN_FAILED
    assert failed.value.problem is expected
    # The time is for everything together.
    assert time.monotonic() - started < 1.4


def test_a_virus_is_found(path: Path) -> None:
    with (
        fake_clamav(Script(b"stream: Eicar-Test-Signature FOUND\0")) as scanner,
        pytest.raises(VirusFoundError),
    ):
        scanner.scan(path)


def test_an_encrypted_file_is_no_virus(path: Path) -> None:
    with fake_clamav(Script(ENCRYPTED)) as scanner, pytest.raises(FileLockedError):
        scanner.scan(path)


def test_a_file_that_is_too_big_is_not_sent(tmp_path: Path) -> None:
    path = tmp_path / "big.pdf"
    with path.open("wb") as file:
        file.truncate(MAX_FILE_BYTES + 1)
    script = Script()
    with fake_clamav(script) as scanner, pytest.raises(ScanFailedError) as failed:
        scanner.scan(path)
    assert failed.value.problem is ScanProblem.SCAN_FAILED
    assert script.commands == []


def test_old_signatures_are_noticed_before_they_are_too_old(
    path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with fake_clamav(Script(signature_days=4)) as scanner:
        scanner.scan(path)
    assert "getting old" in caplog.text


def test_wrong_settings_are_tried_again(path: Path) -> None:
    """Somebody may have put them right in the meantime."""
    script = Script(limit=b"stream: OK\0")
    with fake_clamav(script) as scanner:
        with pytest.raises(ScanFailedError):
            scanner.scan(path)
        script.limit = Script().limit
        scanner.scan(path)
