"""Where uploaded files are kept (Doc 11 §9). Never in the database, and never public."""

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

    def delete(self, key: str) -> None:
        """Does nothing if it is gone already."""
        ...
