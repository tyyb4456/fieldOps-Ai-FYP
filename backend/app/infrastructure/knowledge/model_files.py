"""The two models of the search, as files on this computer (ADR 0014).

Always the files that were measured: a fixed revision, and a checksum for each file.
"""

import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

Download = Callable[[str], bytes]


def _download(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as response:  # noqa: S310 - always https
        content: bytes = response.read()
        return content


def _is_right(content: bytes, checksum: str) -> bool:
    return sha256(content).hexdigest() == checksum


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelFiles:
    name: str
    source: str
    # Name here, name there, SHA-256.
    files: tuple[tuple[str, str, str], ...]

    def folder(self, models: Path) -> Path:
        return models / self.name

    def is_complete(self, models: Path) -> bool:
        folder = self.folder(models)
        return all(
            (folder / name).is_file() and _is_right((folder / name).read_bytes(), checksum)
            for name, _, checksum in self.files
        )

    def fetch(self, models: Path, *, download: Download = _download) -> bool:
        """False: it was there already. Raises ``ValueError`` when a file is not the one we
        know."""
        if self.is_complete(models):
            return False
        folder = self.folder(models)
        folder.mkdir(parents=True, exist_ok=True)
        for name, source, checksum in self.files:
            content = download(self.source + source)
            if not _is_right(content, checksum):
                raise ValueError(f"{name} of {self.name} is not the file that was expected")
            unfinished = folder / f"{name}.part"
            unfinished.write_bytes(content)
            unfinished.replace(folder / name)
        return True


# The int8 file that Part A has measured. BAAI, who made the model under the MIT licence, offers
# only a file four times as large.
EMBEDDING = ModelFiles(
    name="bge-small-en-v1.5",
    source="https://huggingface.co/Xenova/bge-small-en-v1.5/resolve/"
    "ea104dacec62c0de699686887e3f920caeb4f3e3/",
    files=(
        (
            "model.onnx",
            "onnx/model_int8.onnx",
            "bf64d05457cb391fa88d045faf5927a15ea36d96228ddf23ea970087afdc1197",
        ),
        (
            "tokenizer.json",
            "tokenizer.json",
            "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
        ),
    ),
)
# Apache-2.0, measured in Part F.
RERANKING = ModelFiles(
    name="ms-marco-MiniLM-L6-v2",
    source="https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2/resolve/"
    "233902d25c440f23af6f7d6e94d2946bac0bee0a/",
    files=(
        (
            "model.onnx",
            "onnx/model_quint8_avx2.onnx",
            "c80a8b34256ea453093d612e3ac48d3d965a0c0a48c7906709af8b8e28461bf9",
        ),
        (
            "tokenizer.json",
            "tokenizer.json",
            "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
        ),
    ),
)
