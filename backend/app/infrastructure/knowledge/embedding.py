"""Embeddings on our own machine: ONNX Runtime and no PyTorch. Nothing leaves it (ADR 0014)."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import onnxruntime
from numpy.typing import NDArray
from tokenizers import Padding, Tokenizer, Truncation

_MOST_TOKENS = 512
_TEXTS_AT_ONCE = 8


@dataclass(frozen=True, slots=True, kw_only=True)
class EmbeddingModel:
    """How a model wants its input. A wrong prefix gives no error, only bad results."""

    name: str
    dimensions: int
    query_prefix: str
    passage_prefix: str
    # The average of all tokens, or the first one.
    average: bool
    padding: str


MULTILINGUAL_E5_SMALL = EmbeddingModel(
    name="multilingual-e5-small",
    dimensions=384,
    query_prefix="query: ",
    passage_prefix="passage: ",
    average=True,
    padding="<pad>",
)
BGE_SMALL_EN = EmbeddingModel(
    name="bge-small-en-v1.5",
    dimensions=384,
    query_prefix="Represent this sentence for searching relevant passages: ",
    passage_prefix="",
    average=False,
    padding="[PAD]",
)


class OnnxEmbedder:
    """``folder`` holds ``model.onnx`` and ``tokenizer.json``."""

    def __init__(self, model: EmbeddingModel, folder: Path, *, threads: int = 2) -> None:
        self._model = model
        tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        tokenizer.truncation = Truncation(_MOST_TOKENS)
        self._tokenizer = tokenizer.compile()
        pad_id = self._tokenizer.token_to_id(model.padding)
        if pad_id is None:
            raise ValueError(f"the tokenizer of {model.name} has no {model.padding}")
        self._padding = Padding(pad_id=pad_id, pad_token=model.padding)
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = threads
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
        prefixed = [self._model.passage_prefix + text for text in texts]
        # Texts of similar length together: the short ones do not wait for a long one.
        order = sorted(range(len(prefixed)), key=lambda i: len(prefixed[i]))
        result: list[list[float]] = [[] for _ in prefixed]
        for start in range(0, len(order), _TEXTS_AT_ONCE):
            batch = order[start : start + _TEXTS_AT_ONCE]
            vectors = self._embed([prefixed[i] for i in batch])
            for i, vector in zip(batch, vectors.tolist(), strict=True):
                result[i] = vector
        return result

    def embed_query(self, text: str) -> list[float]:
        vector: list[float] = self._embed([self._model.query_prefix + text])[0].tolist()
        return vector

    def _embed(self, texts: list[str]) -> NDArray[np.float32]:
        encoded = self._tokenizer.encode_batch(texts, padding=self._padding)
        mask = np.array([e.attention_mask for e in encoded], dtype=np.int64)
        given = {
            "input_ids": np.array([e.ids for e in encoded], dtype=np.int64),
            "attention_mask": mask,
            "token_type_ids": np.zeros_like(mask),
        }
        tokens = self._session.run(None, {k: v for k, v in given.items() if k in self._inputs})[0]
        return pool(tokens, mask, average=self._model.average)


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
