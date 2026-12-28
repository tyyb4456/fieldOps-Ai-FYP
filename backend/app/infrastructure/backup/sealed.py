"""How the files of a backup are encrypted (ADR 0016), and how to open one without the app.

This file needs nothing of the app, only Python and the package ``cryptography``. So a backup can
be opened as long as somebody has the key:

    python sealed.py <key file> <sealed file> <new file>

**The key file** has one key in each line, ``fieldops-backup-key-1:<32 bytes in base64>``. The
first is for new backups. The others are older ones, which can still open theirs.

**A sealed file** is a header, and then pieces of at most 1 MiB:

    header  "FOPS1\\n", fingerprint of the key (8), salt (16), length of the name (2), the name
    piece   AES-256-GCM, with its tag of 16 bytes at the end
              key    HKDF-SHA256 of the key, with this salt and the info "fieldops backup file"
              nonce  the number of the piece (11 bytes, from 0), and 1 for the last one, else 0
              extra  the whole header

The name says what the file is, for example which backup it belongs to. A changed byte, a missing
end, pieces in another order, and a file of another backup under this name are all noticed. Every
file has a salt of its own, and so a key of its own.
"""

import base64
import hashlib
import os
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Protocol, Self

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MAGIC = b"FOPS1\n"
PIECE = 1024 * 1024
_TAG = 16
_KEY_START = "fieldops-backup-key-1:"


class SealError(Exception):
    """The file cannot be opened."""


class WrongKeyError(SealError):
    """It was made with a key that is not in the key file."""


class DamagedError(SealError):
    """It is not what was written, or not all of it."""


class KeyFileError(SealError):
    """The key file is missing, or has no key in it."""


@dataclass(frozen=True, slots=True, repr=False)
class Key:
    secret: bytes

    @property
    def fingerprint(self) -> bytes:
        """Says which key it is, and nothing about it."""
        return hashlib.sha256(b"fieldops backup key" + self.secret).digest()[:8]

    def __repr__(self) -> str:
        return f"Key({self.fingerprint.hex()})"


@dataclass(frozen=True, slots=True)
class Keys:
    current: Key
    older: tuple[Key, ...] = ()

    @classmethod
    def read(cls, path: Path) -> Self:
        try:
            lines = path.read_text(encoding="ascii").split()
        except (OSError, UnicodeDecodeError) as error:
            raise KeyFileError(f"The key file cannot be read ({type(error).__name__}).") from None
        found = []
        for line in lines:
            try:
                if not line.startswith(_KEY_START):
                    raise ValueError
                secret = base64.b64decode(line.removeprefix(_KEY_START), validate=True)
                if len(secret) != 32:
                    raise ValueError
            except ValueError:
                # Never the line itself.
                raise KeyFileError("The key file has a line that is no key.") from None
            found.append(Key(secret))
        if not found:
            raise KeyFileError("The key file is empty.")
        return cls(found[0], tuple(found[1:]))

    def with_fingerprint(self, fingerprint: bytes) -> Key:
        for key in (self.current, *self.older):
            if key.fingerprint == fingerprint:
                return key
        raise WrongKeyError(
            f"This was made with the key {fingerprint.hex()}, and the key file has"
            f" {', '.join(key.fingerprint.hex() for key in (self.current, *self.older))}."
        )


def new_key_file(path: Path) -> Key:
    """Never writes over another file: that could be the only copy of a key."""
    key = Key(os.urandom(32))
    line = f"{_KEY_START}{base64.b64encode(key.secret).decode()}\n"
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="ascii", newline="\n") as file:
        file.write(line)
    return key


def _of_the_file(key: Key, salt: bytes) -> AESGCM:
    made = HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=b"fieldops backup file")
    return AESGCM(made.derive(key.secret))


def _nonce(number: int, *, is_last: bool) -> bytes:
    return number.to_bytes(11, "big") + (b"\1" if is_last else b"\0")


class Target(Protocol):
    def write(self, content: bytes, /) -> int: ...


class SealingWriter:
    """Encrypts what is written into it. Without ``finish`` the file has no end, and nobody can
    open it."""

    def __init__(self, target: Target, key: Key, name: str) -> None:
        salt, text = os.urandom(16), name.encode()
        self._header = MAGIC + key.fingerprint + salt + len(text).to_bytes(2, "big") + text
        self._cipher = _of_the_file(key, salt)
        self._target = target
        self._waiting = bytearray()
        self._number = 0
        target.write(self._header)

    def write(self, content: bytes) -> None:
        self._waiting += content
        # One piece always waits, because the last one is marked.
        while len(self._waiting) > PIECE:
            self._piece(bytes(self._waiting[:PIECE]), is_last=False)
            del self._waiting[:PIECE]

    def finish(self) -> None:
        self._piece(bytes(self._waiting), is_last=True)
        self._waiting.clear()

    def _piece(self, content: bytes, *, is_last: bool) -> None:
        nonce = _nonce(self._number, is_last=is_last)
        self._target.write(self._cipher.encrypt(nonce, content, self._header))
        self._number += 1


def _exactly(source: BinaryIO, size: int) -> bytes:
    found = source.read(size)
    if len(found) != size:
        raise DamagedError("The file is too short.")
    return found


def name_of(source: BinaryIO) -> str:
    """What the file says that it is. Only ``opened`` proves it."""
    if _exactly(source, len(MAGIC)) != MAGIC:
        raise DamagedError("This is no sealed file.")
    source.seek(24, os.SEEK_CUR)
    return _exactly(source, int.from_bytes(_exactly(source, 2), "big")).decode(errors="replace")


def opened(source: BinaryIO, keys: Keys, name: str) -> Iterator[bytes]:
    """The content, piece by piece. Each piece is checked before it comes out. When the end is
    missing, the error comes only then: so nobody may use the content before the last piece."""
    if _exactly(source, len(MAGIC)) != MAGIC:
        raise DamagedError("This is no sealed file.")
    fingerprint, salt = _exactly(source, 8), _exactly(source, 16)
    length = _exactly(source, 2)
    text = _exactly(source, int.from_bytes(length, "big"))
    key = keys.with_fingerprint(fingerprint)
    if text != name.encode():
        raise DamagedError("This file belongs to something else.")
    header = MAGIC + fingerprint + salt + length + text
    cipher = _of_the_file(key, salt)
    number, piece = 0, source.read(PIECE + _TAG)
    while True:
        after = source.read(PIECE + _TAG)
        try:
            yield cipher.decrypt(_nonce(number, is_last=not after), piece, header)
        except InvalidTag:
            raise DamagedError("The file was changed, or its end is missing.") from None
        if not after:
            return
        number, piece = number + 1, after


def _main(arguments: list[str]) -> int:
    if len(arguments) != 3:
        print("python sealed.py <key file> <sealed file> <new file>", file=sys.stderr)
        return 2
    key_file, sealed, new = map(Path, arguments)
    try:
        keys = Keys.read(key_file)
        with sealed.open("rb") as source:
            name = name_of(source)
            source.seek(0)
            with new.open("xb") as target:
                try:
                    for content in opened(source, keys, name):
                        target.write(content)
                except SealError:
                    # What was written until then is not the whole file.
                    target.close()
                    new.unlink()
                    raise
    except SealError as error:
        print(error, file=sys.stderr)
        return 1
    except OSError as error:
        print(f"{type(error).__name__}: the new file was not written.", file=sys.stderr)
        return 1
    print(f"{name}: written to {new}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
