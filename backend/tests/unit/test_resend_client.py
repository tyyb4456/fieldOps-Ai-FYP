"""Our side of the Resend API, against recorded shapes. Nothing leaves the process."""

import json
import logging
from datetime import timedelta

import httpx
import pytest

from app.application.notifications.email_ports import EmailMessage
from app.common.exceptions import (
    EmailRefusedError,
    PostponedError,
    ServiceUnavailableError,
    UnclearOutcomeError,
)
from app.config import EmailSenderChoice, Settings
from app.domain.notifications.emails import KEY_OF_ANOTHER_TEXT
from app.infrastructure.external_services.resend_client import ResendClient, build_email_sender

SECRET = "made-up-secret-key"
MESSAGE = EmailMessage(
    to="sara@example.test", subject="FO-1: Is it fixed?", text="Open it", html="<p>Open it</p>"
)


class FakeApi:
    def __init__(
        self,
        status: int = 200,
        body: object = None,
        *,
        headers: dict[str, str] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.status, self.body, self.headers, self.error = status, body, headers, error
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return httpx.Response(self.status, json=self.body, headers=self.headers)


def _send(api: FakeApi) -> str | None:
    client = ResendClient(
        SECRET, sender="FieldOps <hello@example.test>", transport=httpx.MockTransport(api)
    )
    return client.send(MESSAGE, key="notification-email/1/0")


def _error(status: int, name: object = "validation_error") -> FakeApi:
    return FakeApi(status, {"statusCode": status, "name": name, "message": "About sara@..."})


def test_the_request() -> None:
    api = FakeApi(body={"id": "provider-1"})

    assert _send(api) == "provider-1"

    (request,) = api.requests
    assert (request.method, str(request.url)) == ("POST", "https://api.resend.com/emails")
    assert request.headers["authorization"] == f"Bearer {SECRET}"
    assert request.headers["idempotency-key"] == "notification-email/1/0"
    assert request.headers["user-agent"] == "fieldops-ai"
    assert json.loads(request.content) == {
        "from": "FieldOps <hello@example.test>",
        "to": ["sara@example.test"],
        "subject": "FO-1: Is it fixed?",
        "text": "Open it",
        "html": "<p>Open it</p>",
    }


@pytest.mark.parametrize("body", [None, [], {}, {"id": 5}])
def test_an_accepted_email_counts_also_without_an_id(body: object) -> None:
    assert _send(FakeApi(body=body)) is None


@pytest.mark.parametrize(
    ("status", "name"),
    [
        (400, "validation_error"),
        (401, "missing_api_key"),
        (403, "invalid_api_key"),
        (422, "missing_required_field"),
    ],
)
def test_what_can_never_work(status: int, name: str) -> None:
    with pytest.raises(EmailRefusedError) as refused:
        _send(_error(status, name))
    assert refused.value.details == {"error_class": name}


def test_a_key_that_belongs_to_another_text() -> None:
    """The first email may have arrived, so this is not an ordinary refusal."""
    with pytest.raises(EmailRefusedError) as refused:
        _send(_error(409, "invalid_idempotent_request"))
    assert refused.value.details == {"error_class": KEY_OF_ANOTHER_TEXT}


@pytest.mark.parametrize("name", [None, 7, "About sara@example.test", "x" * 100])
def test_a_strange_name_of_an_error_is_not_passed_on(name: object) -> None:
    with pytest.raises(EmailRefusedError) as refused:
        _send(_error(422, name))
    assert refused.value.details == {"error_class": "http_422"}


@pytest.mark.parametrize(
    "api",
    [
        _error(500, "application_error"),
        _error(503),
        _error(408),
        _error(409, "concurrent_idempotent_requests"),
        FakeApi(error=httpx.ReadTimeout("slow")),
        FakeApi(error=httpx.WriteTimeout("slow")),
        FakeApi(error=httpx.RemoteProtocolError("closed")),
    ],
)
def test_when_nobody_knows_if_it_was_sent(api: FakeApi) -> None:
    with pytest.raises(UnclearOutcomeError):
        _send(api)


@pytest.mark.parametrize(
    "error",
    [httpx.ConnectError("no"), httpx.ConnectTimeout("no"), httpx.PoolTimeout("no")],
)
def test_without_a_connection_it_was_surely_not_sent(error: Exception) -> None:
    with pytest.raises(ServiceUnavailableError) as away:
        _send(FakeApi(error=error))
    assert not isinstance(away.value, UnclearOutcomeError | PostponedError)


@pytest.mark.parametrize(
    ("headers", "wait"),
    [
        ({"Retry-After": "7"}, timedelta(seconds=7)),
        ({"Retry-After": "0"}, timedelta(seconds=1)),
        ({"Retry-After": "999999"}, timedelta(hours=1)),
        ({"Retry-After": "soon"}, timedelta(minutes=1)),
        ({}, timedelta(minutes=1)),
    ],
)
def test_too_many_requests(headers: dict[str, str], wait: timedelta) -> None:
    with pytest.raises(PostponedError) as postponed:
        _send(FakeApi(429, {"name": "rate_limit_exceeded"}, headers=headers))
    assert postponed.value.wait == wait


def test_neither_the_log_nor_the_error_has_the_key_or_the_address(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    for api in (_error(422), _error(500), FakeApi(error=httpx.ReadTimeout(f"{SECRET} sara@"))):
        with pytest.raises((EmailRefusedError, ServiceUnavailableError)) as failed:
            _send(api)
        said = f"{failed.value!r} {failed.value} {vars(failed.value)}"
        assert "sara" not in said
        assert SECRET not in said
        # A traceback would show the message of the first error.
        assert failed.value.__cause__ is None
    ours = [str(vars(record)) for record in caplog.records]
    assert ours
    assert not any("sara" in line or SECRET in line for line in ours)


def test_which_sender_the_settings_give() -> None:
    assert build_email_sender(Settings(_env_file=None)) is None
    chosen = Settings(
        email_sender=EmailSenderChoice.RESEND,
        resend_api_key=SECRET,
        email_from="hello@example.test",
        _env_file=None,
    )
    assert isinstance(build_email_sender(chosen), ResendClient)
