"""Who puts the pieces of a search in order: a second model on this computer, or nobody."""

import threading
from collections.abc import Sequence
from functools import cached_property
from pathlib import Path

from app.application.knowledge.checks import CheckFailedError
from app.application.knowledge.documents import Reranker
from app.config import EmbedderChoice, Settings
from app.domain.knowledge.documents import JobProblem
from app.infrastructure.knowledge.model_files import RERANKING


class LocalReranker:
    """The model is loaded when somebody needs it, and only if it is the file we know."""

    def __init__(self, models: Path) -> None:
        self._models = models
        self._loading = threading.Lock()

    @cached_property
    def _loaded(self) -> Reranker:
        if not RERANKING.is_complete(self._models):
            raise CheckFailedError(JobProblem.EMBEDDER_UNAVAILABLE)
        from app.infrastructure.knowledge.reranking import OnnxReranker

        return OnnxReranker(RERANKING.folder(self._models))

    def scores(self, question: str, texts: Sequence[str]) -> list[float]:
        with self._loading:
            model = self._loaded
        return list(model.scores(question, texts))


def build_reranker(settings: Settings) -> Reranker | None:
    """It belongs to the model that finds the pieces: its cut-off was measured behind it."""
    if settings.embedder is EmbedderChoice.LOCAL:
        return LocalReranker(settings.embedding_models_folder)
    return None
