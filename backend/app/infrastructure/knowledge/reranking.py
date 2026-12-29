"""A model that reads a question and a piece together, with ONNX Runtime. Nothing leaves this
computer (ADR 0014)."""

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
from tokenizers import Tokenizer, Truncation

from app.infrastructure.knowledge.onnx import onnxruntime

_MOST_TOKENS = 512


class OnnxReranker:
    """``folder`` holds ``model.onnx`` and ``tokenizer.json``."""

    def __init__(self, folder: Path, *, threads: int = 2) -> None:
        tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        # Only the piece is cut, never the question.
        tokenizer.truncation = Truncation(_MOST_TOKENS, strategy="only_second")
        self._tokenizer = tokenizer.compile()
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = threads
        # Without it, a process keeps the memory of its longest text.
        options.enable_cpu_mem_arena = False
        self._session: Any = onnxruntime.InferenceSession(
            str(folder / "model.onnx"), options, providers=["CPUExecutionProvider"]
        )

    def scores(self, question: str, texts: Sequence[str]) -> list[float]:
        # One at a time, so a score does not depend on the other texts (as in ``embedding.py``).
        return [self._score(question, text) for text in texts]

    def _score(self, question: str, text: str) -> float:
        pair = self._tokenizer.encode((question, text))
        given = {
            "input_ids": np.array([pair.ids], dtype=np.int64),
            "attention_mask": np.ones((1, len(pair.ids)), dtype=np.int64),
            "token_type_ids": np.array([pair.type_ids], dtype=np.int64),
        }
        return float(self._session.run(None, given)[0][0][0])
