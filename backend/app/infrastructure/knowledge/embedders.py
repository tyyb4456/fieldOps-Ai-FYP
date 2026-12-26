"""Who turns text into vectors: the model on this computer, a stand-in, or nobody (ADR 0014)."""

import math
import re
import threading
import urllib.request
from collections.abc import Callable, Sequence
from functools import cached_property
from hashlib import sha256
from pathlib import Path
from zlib import crc32

from app.application.knowledge.checks import CheckFailedError
from app.application.knowledge.documents import Embedder
from app.config import EmbedderChoice, Settings
from app.domain.knowledge.documents import EMBEDDING_DIMENSIONS, JobProblem

MODEL_NAME = "bge-small-en-v1.5"
# The int8 file that Part A has measured. BAAI, who made the model under the MIT licence, offers
# only a file four times as large. A fixed revision, so it is always the same one.
_SOURCE = (
    "https://huggingface.co/Xenova/bge-small-en-v1.5/resolve/"
    "ea104dacec62c0de699686887e3f920caeb4f3e3/"
)
# Name here, name there, SHA-256.
MODEL_FILES = (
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
)

Download = Callable[[str], bytes]


class NoEmbedder:
    """For a server where nobody has set one up."""

    dimensions = EMBEDDING_DIMENSIONS

    @property
    def name(self) -> str:
        raise CheckFailedError(JobProblem.EMBEDDER_UNAVAILABLE)

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        raise CheckFailedError(JobProblem.EMBEDDER_UNAVAILABLE)

    def embed_query(self, text: str) -> list[float]:
        raise CheckFailedError(JobProblem.EMBEDDER_UNAVAILABLE)


class FakeEmbedder:
    """Texts with the same words are close to each other, and it knows nothing about meaning. For
    tests and for trying the app. Staging and production refuse it."""

    name = "fake"
    dimensions = EMBEDDING_DIMENSIONS

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        return [self.embed_query(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        for word in re.findall(r"\w+", text.lower()) or ["-"]:
            vector[crc32(word.encode()) % self.dimensions] += 1.0
        length = math.sqrt(sum(x * x for x in vector))
        return [x / length for x in vector]


class LocalEmbedder:
    """The model is loaded when somebody needs it, and only if it is the file we know."""

    name = MODEL_NAME
    dimensions = EMBEDDING_DIMENSIONS

    def __init__(self, folder: Path) -> None:
        self._folder = folder / MODEL_NAME
        self._loading = threading.Lock()

    @property
    def _model(self) -> Embedder:
        # Several answers can search at the same moment, and two copies need twice the memory.
        with self._loading:
            return self._loaded

    @cached_property
    def _loaded(self) -> Embedder:
        if not is_complete(self._folder):
            raise CheckFailedError(JobProblem.EMBEDDER_UNAVAILABLE)
        # Large. The API and the workers get it at their first search or document.
        from app.infrastructure.knowledge.embedding import BGE_SMALL_EN, OnnxEmbedder

        return OnnxEmbedder(BGE_SMALL_EN, self._folder)

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        return self._model.embed_passages(texts)

    def embed_query(self, text: str) -> list[float]:
        return self._model.embed_query(text)


def build_embedder(settings: Settings) -> Embedder:
    match settings.embedder:
        case EmbedderChoice.OFF:
            return NoEmbedder()
        case EmbedderChoice.LOCAL:
            return LocalEmbedder(settings.embedding_models_folder)
        case EmbedderChoice.FAKE:
            return FakeEmbedder()


def _is_right(content: bytes, checksum: str) -> bool:
    return sha256(content).hexdigest() == checksum


def is_complete(folder: Path) -> bool:
    return all(
        (folder / name).is_file() and _is_right((folder / name).read_bytes(), checksum)
        for name, _, checksum in MODEL_FILES
    )


def _download(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as response:  # noqa: S310 - always https
        content: bytes = response.read()
        return content


def fetch_model(models: Path, *, download: Download = _download) -> bool:
    """False: it was there already. Raises ``ValueError`` when a file is not the one we know."""
    folder = models / MODEL_NAME
    if is_complete(folder):
        return False
    folder.mkdir(parents=True, exist_ok=True)
    for name, source, checksum in MODEL_FILES:
        content = download(_SOURCE + source)
        if not _is_right(content, checksum):
            raise ValueError(f"{name} is not the file that was expected")
        unfinished = folder / f"{name}.part"
        unfinished.write_bytes(content)
        unfinished.replace(folder / name)
    return True
