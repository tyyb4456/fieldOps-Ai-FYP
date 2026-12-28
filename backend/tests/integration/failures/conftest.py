"""One house for each test, because each test breaks something else."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.integration.failures.house import House, build_house


@pytest.fixture
def house(tmp_path: Path) -> Iterator[House]:
    with build_house(tmp_path) as built:
        yield built
        assert built.mistakes == []
