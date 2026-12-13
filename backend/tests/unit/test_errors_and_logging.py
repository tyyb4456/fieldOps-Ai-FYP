import io
import json
import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.common.exceptions import (
    AppError,
    AuthenticationRequiredError,
    ConflictError,
    InvalidInputError,
    InvalidTransitionError,
    MissingFieldsError,
    NotFoundError,
    PermissionDeniedError,
    ServiceUnavailableError,
    StaleVersionError,
    TenantScopeError,
)
from app.config import Settings
from app.infrastructure.observability.logging import JsonFormatter
from app.main import create_app

SECRET_TEXT = "customer-secret-value"

CASES: list[tuple[Exception, int, str]] = [
    (InvalidInputError(), 422, "VALIDATION_FAILED"),
    (AuthenticationRequiredError(), 401, "AUTHENTICATION_REQUIRED"),
    (PermissionDeniedError(), 403, "PERMISSION_DENIED"),
    (NotFoundError(), 404, "NOT_FOUND"),
    (ConflictError(), 409, "CONFLICT"),
    (InvalidTransitionError(), 409, "INVALID_STATE_TRANSITION"),
    (StaleVersionError(), 409, "STALE_VERSION"),
    (ServiceUnavailableError(), 503, "SERVICE_UNAVAILABLE"),
    (AppError(SECRET_TEXT, code="SOMETHING_INTERNAL"), 500, "INTERNAL_ERROR"),
    (TenantScopeError(SECRET_TEXT), 500, "INTERNAL_ERROR"),
    (RuntimeError(SECRET_TEXT), 500, "INTERNAL_ERROR"),
]


class Body(BaseModel):
    count: int


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    app = create_app(settings)

    @app.get("/raise/{index}")
    def raise_error(index: int) -> None:
        raise CASES[index][0]

    @app.post("/body")
    def read_body(body: Body) -> int:
        return body.count

    return app


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app)


@pytest.mark.parametrize("index", range(len(CASES)), ids=lambda i: type(CASES[i][0]).__name__)
def test_errors_map_to_the_contract(client: TestClient, index: int) -> None:
    _, status, code = CASES[index]

    response = client.get(f"/raise/{index}", headers={"X-Request-ID": "abc-123"})

    assert response.status_code == status
    error = response.json()["error"]
    assert error["code"] == code
    assert error["request_id"] == "abc-123"
    assert set(error) == {"code", "message", "details", "request_id"}
    assert SECRET_TEXT not in response.text


@pytest.mark.parametrize(
    ("error", "problem"),
    [
        (InvalidInputError("Wrong.", details={"field": "count"}), "Wrong."),
        (InvalidInputError("Wrong.", details={"fields": ["count"]}), "Wrong."),
        (MissingFieldsError(details={"missing_fields": ["count"]}), "This is required."),
    ],
)
def test_every_error_about_an_input_names_it_in_the_same_way(
    app: FastAPI, error: AppError, problem: str
) -> None:
    @app.get("/wrong")
    def wrong() -> None:
        raise error

    details = TestClient(app).get("/wrong").json()["error"]["details"]

    assert details["fields"] == [{"field": "count", "problem": problem}]


def test_details_reach_the_client(app: FastAPI) -> None:
    @app.get("/conflict")
    def conflict() -> None:
        raise ConflictError("Already decided.", details={"current_status": "approved"})

    error = TestClient(app).get("/conflict").json()["error"]

    assert error["message"] == "Already decided."
    assert error["details"] == {"current_status": "approved"}


def test_validation_error_names_the_field_without_echoing_input(client: TestClient) -> None:
    response = client.post("/body", json={"count": SECRET_TEXT})

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "VALIDATION_FAILED"
    assert error["details"]["fields"][0]["field"] == "count"
    assert SECRET_TEXT not in response.text


def test_malformed_json_is_400(client: TestClient) -> None:
    response = client.post(
        "/body", content="{not json", headers={"Content-Type": "application/json"}
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_REQUEST"


def test_unknown_route_and_method_use_the_envelope(client: TestClient) -> None:
    missing = client.get("/nope")
    wrong_method = client.delete("/health/live")

    assert (missing.status_code, missing.json()["error"]["code"]) == (404, "NOT_FOUND")
    assert wrong_method.status_code == 405
    assert wrong_method.json()["error"]["code"] == "METHOD_NOT_ALLOWED"
    assert "GET" in wrong_method.headers["allow"]


@pytest.mark.parametrize("bad", ["", "a" * 65, 'x" injected="1', "with space"])
def test_bad_request_ids_are_replaced(client: TestClient, bad: str) -> None:
    returned = client.get("/health/live", headers={"X-Request-ID": bad}).headers["X-Request-ID"]

    assert returned != bad
    assert returned.startswith("req_")


def test_unhandled_errors_keep_cors_and_request_id_headers(client: TestClient) -> None:
    response = client.get(
        f"/raise/{len(CASES) - 1}",
        headers={"Origin": "http://localhost:5173", "X-Request-ID": "abc"},
    )

    assert response.status_code == 500
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert response.headers["X-Request-ID"] == "abc"


def test_request_log_has_route_template_and_request_id(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = io.StringIO()
    handler = next(h for h in logging.getLogger().handlers if h.get_name() == "fieldops-json")
    monkeypatch.setattr(handler, "stream", output)

    client.get("/raise/3?email=person@example.com", headers={"X-Request-ID": "trace-me"})

    lines = [json.loads(line) for line in output.getvalue().splitlines()]
    finished = next(line for line in lines if line["message"] == "request finished")
    assert finished["request_id"] == "trace-me"
    assert finished["route"] == "/raise/{index}"
    assert finished["status"] == 404
    assert all("person@example.com" not in json.dumps(line) for line in lines)


@pytest.mark.parametrize(
    ("path", "route"),
    [
        ("/api/v1/me", "/api/v1/me"),
        ("/api/v1/admin/members/123", "/api/v1/admin/members/{member_id}"),
        ("/health/live", "/health/live"),
        ("/nothing-here", "unmatched"),
    ],
)
def test_request_log_shows_the_full_route(
    client: TestClient, caplog: pytest.LogCaptureFixture, path: str, route: str
) -> None:
    with caplog.at_level(logging.INFO, logger="app.api.middleware.request_context"):
        client.patch(path) if "members" in path else client.get(path)

    (finished,) = [r for r in caplog.records if r.getMessage() == "request finished"]
    assert vars(finished)["route"] == route


def _format(formatter: JsonFormatter, record: logging.LogRecord) -> dict[str, object]:
    parsed: dict[str, object] = json.loads(formatter.format(record))
    return parsed


def _record(**extra: object) -> logging.LogRecord:
    return logging.getLogger("t").makeRecord("t", 20, "f", 1, "hello", (), None, extra=extra)


def test_sensitive_extra_fields_are_redacted() -> None:
    formatter = JsonFormatter(env="test", include_exception_messages=True)

    line = _format(
        formatter,
        _record(access_token="abc", nested={"password": "abc", "ok": 1}, database_url="abc"),
    )

    assert "abc" not in json.dumps(line)
    assert line["nested"] == {"password": "[redacted]", "ok": 1}


@pytest.mark.parametrize("include", [True, False])
def test_exception_messages_are_dropped_when_deployed(include: bool) -> None:
    formatter = JsonFormatter(env="test", include_exception_messages=include)
    try:
        try:
            raise ValueError(SECRET_TEXT)
        except ValueError as inner:
            raise RuntimeError("outer") from inner
    except RuntimeError as exc:
        record = _record()
        record.exc_info = (type(exc), exc, exc.__traceback__)

    text = formatter.format(record)

    assert (SECRET_TEXT in text) is include
    assert "builtins.ValueError" in text
    assert "builtins.RuntimeError" in text
