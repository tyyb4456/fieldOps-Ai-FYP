"""Files in a folder of this computer. Every API and worker process needs the same folder."""

import logging
import os
import re
import shutil
import time
from contextlib import suppress
from pathlib import Path
from uuid import uuid4

from app.application.files import FileMissingError
from app.common.exceptions import ServiceUnavailableError

logger = logging.getLogger(__name__)

# No dots except before the ending, so a key can never lead out of the folder.
_KEY = re.compile(r"[a-z0-9-]+(/[a-z0-9-]+)*(\.[a-z0-9]+)?")

_LEFT_BEHIND_S = 24 * 3600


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

    def copy_to(self, key: str, path: Path) -> None:
        try:
            shutil.copyfile(self._path(key), path)
        except FileNotFoundError:
            raise FileMissingError(key) from None
        except OSError as error:
            raise _unavailable(error) from error

    def delete(self, key: str) -> None:
        try:
            self._path(key).unlink(missing_ok=True)
        except OSError as error:
            raise _unavailable(error) from error


def delete_old_folders(folder: Path) -> None:
    """What a worker that died has left in its work folder. Nobody works on a file this long."""
    if not folder.is_dir():
        return
    for left in folder.iterdir():
        with suppress(OSError):
            if time.time() - left.stat().st_mtime > _LEFT_BEHIND_S:
                shutil.rmtree(left, ignore_errors=True)


def _unavailable(error: OSError) -> ServiceUnavailableError:
    logger.error("file storage failed", extra={"error": type(error).__name__})
    return ServiceUnavailableError()
