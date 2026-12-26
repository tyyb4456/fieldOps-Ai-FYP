"""Who turns text into vectors: the model on this computer, a stand-in, or nobody (ADR 0014)."""

import math
import re
import threading
from collections.abc import Sequence
from functools import cached_property
from pathlib import Path
from zlib import crc32

from app.application.knowledge.checks import CheckFailedError
from app.application.knowledge.documents import Embedder
from app.config import EmbedderChoice, Settings
from app.domain.knowledge.documents import EMBEDDING_DIMENSIONS, JobProblem
from app.infrastructure.knowledge.model_files import EMBEDDING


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

    name = EMBEDDING.name
    dimensions = EMBEDDING_DIMENSIONS

    def __init__(self, folder: Path) -> None:
        self._models = folder
        self._loading = threading.Lock()

    @property
    def _model(self) -> Embedder:
        # Several answers can search at the same moment, and two copies need twice the memory.
        with self._loading:
            return self._loaded

    @cached_property
    def _loaded(self) -> Embedder:
        if not EMBEDDING.is_complete(self._models):
            raise CheckFailedError(JobProblem.EMBEDDER_UNAVAILABLE)
        # Large. The API and the workers get it at their first search or document.
        from app.infrastructure.knowledge.embedding import BGE_SMALL_EN, OnnxEmbedder

        return OnnxEmbedder(BGE_SMALL_EN, EMBEDDING.folder(self._models))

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
