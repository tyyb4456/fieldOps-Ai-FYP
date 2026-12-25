"""The arithmetic only. The models are not in Git, so nothing here loads one."""

import numpy as np
import pytest

from app.infrastructure.knowledge.embedding import pool

TOKENS = np.array([[[3.0, 0.0], [0.0, 4.0], [9.0, 9.0]]], dtype=np.float32)
MASK = np.array([[1, 1, 0]], dtype=np.int64)


def test_the_average_leaves_out_the_padding() -> None:
    assert pool(TOKENS, MASK, average=True)[0].tolist() == pytest.approx([0.6, 0.8])


def test_the_first_token() -> None:
    assert pool(TOKENS, MASK, average=False)[0].tolist() == pytest.approx([1.0, 0.0])
