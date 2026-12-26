"""Where uploaded files are kept (Doc 11 §9). Never in the database, and never public."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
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


@contextmanager
def local_copy(storage: FileStorage, storage_key: str, work_folder: Path) -> Iterator[Path | None]:
    """The file for programs of this computer, in a folder of its own. None: it is gone."""
    work_folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=work_folder, ignore_cleanup_errors=True) as folder:
        path = Path(folder) / "document.pdf"
        try:
            storage.copy_to(storage_key, path)
        except FileMissingError:
            yield None
        else:
            yield path
