"""Where uploaded files are kept (Doc 11 §9). Never in the database, and never public."""

from pathlib import Path
from typing import Protocol


class FileMissingError(Exception):
    """Nothing is stored under this key. Not for a person: the caller says what it means."""


class FileStorage(Protocol):
    """Keys are made by the server, such as ``imports/<organization>/<id>.csv``. They never
    contain anything that a client sent.

    Every method raises ``ServiceUnavailableError`` when the storage cannot be reached.
    """

    def save(self, key: str, content: bytes) -> None: ...

    def read(self, key: str) -> bytes:
        """Raises ``FileMissingError``."""
        ...

    def copy_to(self, key: str, path: Path) -> None:
        """For programs that need a file on this computer. Raises ``FileMissingError``."""
        ...

    def delete(self, key: str) -> None:
        """Does nothing if it is gone already."""
        ...
