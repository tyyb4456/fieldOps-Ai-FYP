"""Rules from the docs that are easy to break by accident."""

import ast
import re
from pathlib import Path
from uuid import uuid4

import pytest

from app.ai.agents.customer import CUSTOMER
from app.application.context import ActorContext
from app.application.permissions import Permission
from app.common.exceptions import PermissionDeniedError
from app.common.types import ActionSource, ActorType
from app.domain.conversations.enums import RunEventType

BACKEND = Path(__file__).resolve().parents[2]
DOCS = BACKEND.parent / ".docs"

AI_LIBRARIES = ("langchain", "langgraph", "langsmith", "openai")
FRAMEWORKS = (
    "fastapi",
    "starlette",
    "sqlalchemy",
    "psycopg",
    "redis",
    "celery",
    *AI_LIBRARIES,
)
# Doc 02 §2.8: dependencies point inward.
FORBIDDEN = {
    "common": (*FRAMEWORKS, "app."),
    "domain": (
        *FRAMEWORKS,
        "app.api",
        "app.ai",
        "app.application",
        "app.infrastructure",
        "app.config",
    ),
    "application": (*FRAMEWORKS, "app.api", "app.ai", "app.infrastructure"),
    # Agents reach data only through the use cases (ADR 0010).
    "ai": (
        "fastapi",
        "starlette",
        "sqlalchemy",
        "psycopg",
        "redis",
        "celery",
        "langsmith",
        "openai",
        "app.api",
        "app.infrastructure",
        "app.config",
    ),
    "infrastructure": ("fastapi", "app.api"),
    # The lifecycle graphs and their executor (Doc 06 §18). They reach data through use cases
    # and ports, and never choose a model provider.
    "workflows": (
        "fastapi",
        "starlette",
        "sqlalchemy",
        "psycopg",
        "redis",
        "celery",
        "langsmith",
        "openai",
        "langchain_openai",
        "app.api",
        "app.infrastructure",
        "app.config",
        "app.workers",
    ),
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


def test_only_these_places_know_the_ai_libraries() -> None:
    """One factory for models, one switch for traces. So nobody else can send something away."""
    allowed = {
        "app/infrastructure/llm/models.py": {"langchain_openai", "openai"},
        "app/infrastructure/observability/tracing.py": {"langsmith"},
        # The checkpointer of the lifecycle workflow (Doc 06 §8).
        "app/infrastructure/checkpointing/factory.py": {
            "langgraph.checkpoint.postgres",
            "langgraph.checkpoint.serde.jsonplus",
        },
        # It counts the changes that the library makes to its tables (ADR 0016, decision 148).
        "app/commands/facts.py": {"langgraph.checkpoint.postgres"},
        # It only cuts text (ADR 0014).
        "app/infrastructure/knowledge/splitting.py": {"langchain_text_splitters"},
    }
    for path in (BACKEND / "app").rglob("*.py"):
        name = path.relative_to(BACKEND).as_posix()
        used = {module for module in _imports(path) if module.startswith(AI_LIBRARIES)}
        if name.startswith("app/workflows/"):
            # LangGraph runs the graph; a model comes only from app/ai.
            assert all(m.startswith("langgraph") for m in used), name
        elif name.startswith("app/ai/"):
            # No provider: an agent gets its model from outside.
            assert not {m for m in used if m.startswith("langchain_") and "_core" not in m}, name
        else:
            assert used == allowed.get(name, set()), name


def test_only_one_place_loads_onnx_runtime() -> None:
    """It switches off the reports to Microsoft first (ADR 0016)."""
    users = {
        path.relative_to(BACKEND).as_posix()
        for folder in ("app", "devtools", "migrations", "tests")
        for path in (BACKEND / folder).rglob("*.py")
        if any(m.split(".")[0] == "onnxruntime" for m in _imports(path))
    }
    assert users == {"app/infrastructure/knowledge/onnx.py"}
    # The variable counts only when it is there before the library.
    text = (BACKEND / "app/infrastructure/knowledge/onnx.py").read_text(encoding="utf-8")
    switched_off = text.index('os.environ["ORT_DISABLE_TELEMETRY"] = "1"')
    assert switched_off < text.index("import onnxruntime")


def test_only_the_loader_knows_pymupdf() -> None:
    """It is AGPL-3.0 or paid, and must stay replaceable (ADR 0014)."""
    users = {
        path.relative_to(BACKEND).as_posix()
        for folder in ("app", "devtools", "migrations")
        for path in (BACKEND / folder).rglob("*.py")
        if any(m.split(".")[0] in ("pymupdf", "pymupdf4llm", "fitz") for m in _imports(path))
    }

    assert users == {"app/infrastructure/knowledge/pdf.py"}


def test_nothing_imports_the_spikes() -> None:
    for folder in ("app", "migrations", "tests"):
        for path in (BACKEND / folder).rglob("*.py"):
            assert not {m for m in _imports(path) if m.split(".")[0] in ("spike", "spikes")}, path


# Everything else is synchronous and runs in threads (ADR 0003). Whatever is added here must
# never touch the database or wait for another service by itself.
ASYNC_FUNCTIONS = {
    "app/main.py": {"_lifespan"},
    "app/api/errors.py": {
        "_handle_app_error",
        "_handle_validation_error",
        "_handle_http_exception",
    },
    # Who is calling is checked before a form is read. The check itself runs in a thread.
    "app/api/dependencies/context.py": {"handle_signed_in"},
    "app/api/middleware/body_limit.py": {"__call__", "receive_within_limit"},
    "app/api/middleware/request_context.py": {
        "__call__",
        "receive_and_look",
        "send_with_request_id",
    },
    # A request that waits must not need a thread (ADR 0016).
    "app/api/middleware/waiting_line.py": {
        "__call__",
        "take",
        "receive_and_then_wait",
        "send_and_leave",
    },
    # They answer also when no thread is free. The checks themselves run in threads of their own.
    "app/api/health.py": {"live", "ready", "background", "_in_own_thread"},
    # A form of 50 MB, read only after the person was checked (ADR 0014).
    "app/api/v1/knowledge/form.py": {"read_form"},
    # The stream of an answer (ADR 0009). It reads in the thread pool.
    "app/api/v1/conversations/stream.py": {"follow"},
}


def test_only_known_functions_are_async() -> None:
    found: dict[str, set[str]] = {}
    for path in (BACKEND / "app").rglob("*.py"):
        names = {
            node.name
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(node, ast.AsyncFunctionDef)
        }
        if names:
            found[path.relative_to(BACKEND).as_posix()] = names

    assert found == ASYNC_FUNCTIONS


def test_event_names_match_doc_09() -> None:
    text = (DOCS / "09_api_contracts.md").read_text(encoding="utf-8")
    section = text[text.index("Canonical event types") : text.index("Built in Phase 5 are")]

    documented = set(re.findall(r"`([a-z_]+)`", section))

    assert documented == {type_.value for type_ in RunEventType}


def test_the_stand_in_uses_tool_names_of_doc_09() -> None:
    text = (DOCS / "09_api_contracts.md").read_text(encoding="utf-8")
    section = text[text.index("Canonical tool inventory") : text.index("### Knowledge tool")]
    source = (BACKEND / "app/application/conversations/stand_in.py").read_text(encoding="utf-8")

    used = set(re.findall(r'"(get_[a-z_]+)"', source))

    assert used
    assert used <= set(re.findall(r"`([a-z_]+)`", section))


def test_every_agent_tool_is_documented_for_its_role() -> None:
    text = (DOCS / "09_api_contracts.md").read_text(encoding="utf-8")
    section = text[text.index("Canonical tool inventory") : text.index("### Admin Agent")]

    assert {tool.name for tool in CUSTOMER.tools} <= set(re.findall(r"`([a-z_]+)`", section))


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
