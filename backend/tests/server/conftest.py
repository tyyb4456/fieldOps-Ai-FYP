"""One package for all tests of a file, because a start takes a minute."""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.server.package import Package


@pytest.fixture(scope="module")
def package(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Package]:
    """Before its first start: an empty place where everything is filled in."""
    # Docker has to read it, and the folders of pytest are closed for others.
    folder = Path(tmp_path_factory.mktemp("server", numbered=True))
    package = Package(folder)
    package.end()
    package.before_the_first_start()
    yield from looked_after(package)


def looked_after(package: Package) -> Iterator[Package]:
    """Its certificate is trusted by this process, and at the end everything of it goes."""
    before = os.environ.get("SSL_CERT_FILE")
    os.environ["SSL_CERT_FILE"] = str(package.outside / "ca.pem")
    try:
        yield package
    finally:
        if before is None:
            del os.environ["SSL_CERT_FILE"]
        else:
            os.environ["SSL_CERT_FILE"] = before
        if os.environ.get("KEEP_THE_SERVER"):
            print(f"It stays: {package.home}")  # To look at after a test that failed.
        else:
            package.end()
