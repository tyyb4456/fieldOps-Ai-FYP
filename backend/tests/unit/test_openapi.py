"""The OpenAPI document is the contract with the app (ADR 0007), so it must tell the truth."""

from typing import Any

import pytest

from app.config import Settings
from app.main import create_app

DOCUMENT: dict[str, Any] = create_app(Settings(_env_file=None)).openapi()
OPERATIONS = [
    (f"{method.upper()} {path}", operation)
    for path, methods in DOCUMENT["paths"].items()
    for method, operation in methods.items()
    if path.startswith("/api/v1")
]

# A `POST` only so that no address contains what somebody has asked.
ONLY_READS = {"POST /api/v1/knowledge/search"}


def test_every_operation_has_a_short_name_of_its_own() -> None:
    names = [operation["operationId"] for _, operation in OPERATIONS]

    assert len(set(names)) == len(names)
    assert not [name for name in names if "api_v1" in name]


@pytest.mark.parametrize(("name", "operation"), OPERATIONS, ids=[name for name, _ in OPERATIONS])
def test_every_operation_shows_the_real_errors(name: str, operation: dict[str, Any]) -> None:
    for status in ("400", "401", "403", "404", "409", "422", "503"):
        schema = operation["responses"][status]["content"]["application/json"]["schema"]
        assert schema == {"$ref": "#/components/schemas/ErrorResponse"}, status


@pytest.mark.parametrize(("name", "operation"), OPERATIONS, ids=[name for name, _ in OPERATIONS])
def test_every_post_needs_a_key(name: str, operation: dict[str, Any]) -> None:
    keys = [p for p in operation.get("parameters", []) if p["name"] == "Idempotency-Key"]

    assert bool(keys) is (name.startswith("POST") and name not in ONLY_READS)
    assert all(parameter["required"] for parameter in keys)


def test_the_error_model_of_the_framework_is_not_shown() -> None:
    """It would describe answers that this API never gives."""
    assert "HTTPValidationError" not in DOCUMENT["components"]["schemas"]
