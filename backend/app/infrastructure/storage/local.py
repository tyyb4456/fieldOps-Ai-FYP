"""Files in a folder of this computer. Every API and worker process needs the same folder."""

import logging
import os
import re
from contextlib import suppress
from pathlib import Path
from uuid import uuid4

from app.application.files import FileMissingError
from app.common.exceptions import ServiceUnavailableError

logger = logging.getLogger(__name__)

# No dots except before the ending, so a key can never lead out of the folder.
_KEY = re.compile(r"[a-z0-9-]+(/[a-z0-9-]+)*(\.[a-z0-9]+)?")


class LocalFileStorage:
    """Implements ``app.application.files.FileStorage``."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder

    def _path(self, key: str) -> Path:
        if _KEY.fullmatch(key) is None:
            raise ValueError("not a key of this storage")
        return self._folder / key

    def save(self, key: str, content: bytes) -> None:
        path = self._path(key)
        unfinished = path.with_name(f"{uuid4().hex}.part")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            # Nobody ever reads half a file, also after a crash.
            unfinished.write_bytes(content)
            os.replace(unfinished, path)
        except OSError as error:
            # The folder itself can be the problem. Then there is nothing to tidy up.
            with suppress(OSError):
                unfinished.unlink()
            raise _unavailable(error) from error

    def read(self, key: str) -> bytes:
        try:
            return self._path(key).read_bytes()
        except FileNotFoundError:
            raise FileMissingError(key) from None
        except OSError as error:
            raise _unavailable(error) from error

    def delete(self, key: str) -> None:
        try:
            self._path(key).unlink(missing_ok=True)
        except OSError as error:
            raise _unavailable(error) from error


def _unavailable(error: OSError) -> ServiceUnavailableError:
    logger.error("file storage failed", extra={"error": type(error).__name__})
    return ServiceUnavailableError()
