"""Rules from the docs that are easy to break by accident."""

import ast
import re
from pathlib import Path
from uuid import uuid4

import pytest

from app.application.context import ActorContext
from app.application.permissions import Permission
from app.common.exceptions import PermissionDeniedError
from app.common.types import ActionSource, ActorType

BACKEND = Path(__file__).resolve().parents[2]
DOCS = BACKEND.parent / ".docs"

FRAMEWORKS = ("fastapi", "starlette", "sqlalchemy", "psycopg", "redis", "celery", "langchain")
# Doc 02 §2.8: dependencies point inward.
FORBIDDEN = {
    "common": (*FRAMEWORKS, "langgraph", "app."),
    "domain": (
        *FRAMEWORKS,
        "langgraph",
        "app.api",
        "app.application",
        "app.infrastructure",
        "app.config",
    ),
    "application": (*FRAMEWORKS, "langgraph", "app.api", "app.infrastructure"),
    "infrastructure": ("fastapi", "app.api"),
}


def _imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
    return found


@pytest.mark.parametrize("layer", FORBIDDEN)
def test_layers_only_depend_inward(layer: str) -> None:
    files = list((BACKEND / "app" / layer).rglob("*.py"))
    assert files
    for path in files:
        bad = {m for m in _imports(path) if m.startswith(FORBIDDEN[layer])}
        if layer == "common":
            bad = {m for m in bad if not m.startswith("app.common")}
        assert not bad, f"{path.relative_to(BACKEND)} imports {sorted(bad)}"


def test_nothing_imports_the_spikes() -> None:
    for folder in ("app", "migrations", "tests"):
        for path in (BACKEND / folder).rglob("*.py"):
            assert not {m for m in _imports(path) if m.split(".")[0] in ("spike", "spikes")}, path


def test_permission_catalog_matches_doc_04() -> None:
    text = (DOCS / "04_authentication_and_authorization.md").read_text(encoding="utf-8")
    section = text[text.index("### Permissions") : text.index("## 7. Resource-Level")]

    documented = set(re.findall(r"^\s+`([a-z_]+:[a-z_]+)`", section, flags=re.MULTILINE))

    assert documented == {permission.value for permission in Permission}


def test_actor_context_checks_permissions_and_shape() -> None:
    actor = ActorContext(
        actor_type=ActorType.SYSTEM,
        organization_id=uuid4(),
        source=ActionSource.WORKER,
        permissions=frozenset({Permission.WORK_ORDER_CREATE}),
    )

    actor.require(Permission.WORK_ORDER_CREATE)
    with pytest.raises(PermissionDeniedError):
        actor.require(Permission.COMPLAINT_APPROVE)
    with pytest.raises(AttributeError):
        actor.organization_id = uuid4()  # type: ignore[misc]
    with pytest.raises(ValueError, match="user_id"):
        ActorContext(actor_type=ActorType.USER, organization_id=uuid4(), source=ActionSource.API)
