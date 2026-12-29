"""Embeddings on our own machine: ONNX Runtime and no PyTorch. Nothing leaves it (ADR 0014)."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from tokenizers import Tokenizer, Truncation

from app.infrastructure.knowledge.onnx import onnxruntime

_MOST_TOKENS = 512


@dataclass(frozen=True, slots=True, kw_only=True)
class EmbeddingModel:
    """How a model wants its input. A wrong prefix gives no error, only bad results."""

    name: str
    dimensions: int
    query_prefix: str
    passage_prefix: str
    # The average of all tokens, or the first one.
    average: bool


MULTILINGUAL_E5_SMALL = EmbeddingModel(
    name="multilingual-e5-small",
    dimensions=384,
    query_prefix="query: ",
    passage_prefix="passage: ",
    average=True,
)
BGE_SMALL_EN = EmbeddingModel(
    name="bge-small-en-v1.5",
    dimensions=384,
    query_prefix="Represent this sentence for searching relevant passages: ",
    passage_prefix="",
    average=False,
)


class OnnxEmbedder:
    """``folder`` holds ``model.onnx`` and ``tokenizer.json``."""

    def __init__(self, model: EmbeddingModel, folder: Path, *, threads: int = 2) -> None:
        self._model = model
        tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        tokenizer.truncation = Truncation(_MOST_TOKENS)
        self._tokenizer = tokenizer.compile()
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = threads
        # Without it, a worker keeps the memory of its longest text.
        options.enable_cpu_mem_arena = False
        self._session: Any = onnxruntime.InferenceSession(
            str(folder / "model.onnx"), options, providers=["CPUExecutionProvider"]
        )
        self._inputs = {i.name for i in self._session.get_inputs()}

    @property
    def name(self) -> str:
        return self._model.name

    @property
    def dimensions(self) -> int:
        return self._model.dimensions

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        # One at a time. The numbers of an int8 model depend a little on what else is in its batch,
        # and the same text must always get the same vector. It needs less memory, and no more time.
        return [self._embed(self._model.passage_prefix + text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed(self._model.query_prefix + text)

    def _embed(self, text: str) -> list[float]:
        ids = np.array([self._tokenizer.encode(text).ids], dtype=np.int64)
        mask = np.ones_like(ids)
        given = {
            "input_ids": ids,
            "attention_mask": mask,
            "token_type_ids": np.zeros_like(mask),
        }
        tokens = self._session.run(None, {k: v for k, v in given.items() if k in self._inputs})[0]
        vector: list[float] = pool(tokens, mask, average=self._model.average)[0].tolist()
        return vector


def pool(
    tokens: NDArray[np.float32], mask: NDArray[np.int64], *, average: bool
) -> NDArray[np.float32]:
    """One vector of length 1 for each text."""
    vectors: NDArray[Any]
    if average:
        weights = mask[..., None].astype(np.float32)
        vectors = (tokens * weights).sum(axis=1) / np.maximum(weights.sum(axis=1), 1.0)
    else:
        vectors = tokens[:, 0]
    lengths = np.linalg.norm(vectors, axis=1, keepdims=True)
    result: NDArray[np.float32] = (vectors / np.maximum(lengths, 1e-12)).astype(np.float32)
    return result
