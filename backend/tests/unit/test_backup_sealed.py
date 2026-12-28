"""The encryption of a backup, and the file that opens one without the app (ADR 0016)."""

import os
import random
import re
import shutil
import subprocess
import sys
from io import BytesIO
from pathlib import Path

import pytest

import app.infrastructure.backup.sealed as sealed
from app.infrastructure.backup.sealed import (
    PIECE,
    DamagedError,
    Key,
    KeyFileError,
    Keys,
    SealingWriter,
    WrongKeyError,
    name_of,
    new_key_file,
    opened,
)

KEYS = Keys(Key(b"1" * 32))
OTHER = Key(b"2" * 32)
NAME = "a backup/database"
# Of a piece, with its tag.
SEALED_PIECE = PIECE + 16


def _seal(content: bytes, keys: Keys = KEYS, name: str = NAME, step: int = 300_000) -> bytes:
    target = BytesIO()
    writer = SealingWriter(target, keys.current, name)
    for start in range(0, len(content), step):
        writer.write(content[start : start + step])
    writer.finish()
    return target.getvalue()


def _open(content: bytes, keys: Keys = KEYS, name: str = NAME) -> bytes:
    return b"".join(opened(BytesIO(content), keys, name))


@pytest.mark.parametrize("size", [0, 1, PIECE - 1, PIECE, PIECE + 1, 3 * PIECE, 3 * PIECE + 7])
def test_what_goes_in_comes_out(size: int) -> None:
    content = os.urandom(size)
    found = _seal(content)

    assert _open(found) == content
    assert len(found) - size < 200 + 16 * (size // PIECE + 1)
    if size > 100:
        assert content[:50] not in found
    # Two of the same are not the same.
    assert _seal(content) != found


def test_every_changed_bit_is_noticed() -> None:
    """pg_restore alone has noticed 3 of 25."""
    whole = _seal(os.urandom(2 * PIECE + 500))
    header = len(whole) - (2 * PIECE + 500 + 3 * 16)
    chosen = random.Random(1)  # noqa: S311 - the same places each time
    places = [*range(header), *(chosen.randrange(header, len(whole)) for _ in range(25))]
    for place in places:
        changed = bytearray(whole)
        changed[place] ^= 1 << chosen.randrange(8)
        with pytest.raises((DamagedError, WrongKeyError)):
            _open(bytes(changed))


@pytest.mark.parametrize("missing", [1, 16, 516, 516 + SEALED_PIECE, 516 + 2 * SEALED_PIECE])
def test_a_missing_end_is_noticed(missing: int) -> None:
    """Also when whole pieces are missing, so that the rest looks right."""
    whole = _seal(os.urandom(2 * PIECE + 500))
    with pytest.raises(DamagedError):
        _open(whole[:-missing])
    with pytest.raises(DamagedError):
        _open(whole + b"more")


def test_pieces_cannot_change_their_places() -> None:
    whole = _seal(os.urandom(3 * PIECE + 500))
    start = len(whole) - 516 - 3 * SEALED_PIECE
    first = slice(start, start + SEALED_PIECE)
    second = slice(start + SEALED_PIECE, start + 2 * SEALED_PIECE)
    swapped = whole[:start] + whole[second] + whole[first] + whole[second.stop :]
    assert len(swapped) == len(whole)
    with pytest.raises(DamagedError):
        _open(swapped)


def test_a_file_of_another_backup_is_noticed() -> None:
    with pytest.raises(DamagedError, match="belongs to something else"):
        _open(_seal(b"rows", name="another backup/database"))


def test_a_wrong_key_says_which_one_is_needed() -> None:
    found = _seal(b"rows")
    with pytest.raises(WrongKeyError) as error:
        _open(found, Keys(OTHER))

    assert KEYS.current.fingerprint.hex() in str(error.value)
    assert OTHER.fingerprint.hex() in str(error.value)


def test_an_older_key_still_opens_its_backups() -> None:
    old = _seal(b"rows")
    after = Keys(OTHER, (KEYS.current,))

    assert _open(old, after) == b"rows"
    assert _open(_seal(b"new", after), Keys(OTHER)) == b"new"


# --- The key file ---------------------------------------------------------------------------


def test_a_new_key_is_only_for_its_owner_and_never_replaces_one(tmp_path: Path) -> None:
    path = tmp_path / "backup.key"
    key = new_key_file(path)

    assert Keys.read(path) == Keys(key)
    if os.name != "nt":
        assert path.stat().st_mode & 0o777 == 0o600
    before = path.read_bytes()
    with pytest.raises(FileExistsError):
        new_key_file(path)
    assert path.read_bytes() == before


def test_the_key_is_in_no_text(tmp_path: Path) -> None:
    path = tmp_path / "backup.key"
    key = new_key_file(path)
    secret = path.read_text().strip().partition(":")[2]
    path.write_text(f"{path.read_text()}{secret}\n")
    with pytest.raises(KeyFileError) as error:
        Keys.read(path)

    for text in (repr(key), str(key), repr(Keys(key)), str(error.value), repr(error.value)):
        assert secret not in text and repr(key.secret) not in text


@pytest.mark.parametrize("content", ["", "\n", "fieldops-backup-key-1:abcd", "something else"])
def test_what_is_no_key_file(tmp_path: Path, content: str) -> None:
    path = tmp_path / "backup.key"
    path.write_text(content)
    with pytest.raises(KeyFileError):
        Keys.read(path)
    with pytest.raises(KeyFileError):
        Keys.read(tmp_path / "nowhere")


# --- Without the app ------------------------------------------------------------------------


def test_the_file_alone_opens_a_backup(tmp_path: Path) -> None:
    """In five years somebody may have the backup and the key, and no app that runs."""
    program = shutil.copy(str(sealed.__file__), tmp_path / "sealed.py")
    new_key_file(tmp_path / "k")
    content = os.urandom(PIECE + 5)
    good = _seal(content, Keys.read(tmp_path / "k"))
    (tmp_path / "database.sealed").write_bytes(good)

    def use(target: str) -> "subprocess.CompletedProcess[str]":
        return subprocess.run(  # noqa: S603 - our own program
            [sys.executable, "-I", program, "k", "database.sealed", target],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )

    done = use("new")
    assert (done.returncode, done.stderr) == (0, "")
    assert NAME in done.stdout
    assert (tmp_path / "new").read_bytes() == content
    # It writes over nothing.
    assert use("new").returncode == 1
    assert (tmp_path / "new").read_bytes() == content
    # And it leaves no half file behind.
    (tmp_path / "database.sealed").write_bytes(good[:-1])
    broken = use("half")
    assert broken.returncode == 1 and "end is missing" in broken.stderr
    assert not (tmp_path / "half").exists()


def test_it_needs_nothing_of_the_app() -> None:
    text = Path(str(sealed.__file__)).read_text(encoding="utf-8")
    assert not re.search(r"^\s*(from|import) app", text, re.MULTILINE)
    assert name_of(BytesIO(_seal(b"x"))) == NAME
