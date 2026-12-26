"""The copy of a document that people may open (ADR 0014).

The check of a file saves it, without scripts and attachments. Nobody ever gets the file that was
uploaded, and without this copy a document cannot be opened.
"""

from pathlib import Path

from app.application.files import FileStorage
from app.domain.knowledge.documents import MAX_FILE_BYTES

# Cleaning makes a file a little larger at most.
_MOST_BYTES = 2 * MAX_FILE_BYTES
_PDF_START = b"%PDF-"


def original_key(storage_key: str) -> str:
    """Where the copy of the file with this key is."""
    return f"{storage_key.removesuffix('.pdf')}-open.pdf"


def save_original(storage: FileStorage, storage_key: str, cleaned: Path) -> bool:
    """The process that has written it opened the file of a stranger, so nobody trusts it: not a
    link to another file, not too large, and a PDF."""
    if cleaned.is_symlink() or not cleaned.is_file() or cleaned.stat().st_size > _MOST_BYTES:
        return False
    content = cleaned.read_bytes()
    if not content.startswith(_PDF_START):
        return False
    storage.save(original_key(storage_key), content)
    return True


def delete_files(storage: FileStorage, storage_key: str) -> None:
    storage.delete(original_key(storage_key))
    storage.delete(storage_key)
