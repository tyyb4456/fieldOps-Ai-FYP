"""Our side of the Clerk API, against recorded shapes. Nothing leaves the process."""

import json
import logging
from datetime import timedelta
from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.application.identity.ports import OpenInvitation
from app.common.exceptions import (
    AppError,
    IdentityProviderRejectedError,
    PostponedError,
    ServiceUnavailableError,
)
from app.infrastructure.external_services.clerk_client import (
    REFERENCE_KEY,
    SEND_NUMBER_KEY,
    ClerkClient,
)

SECRET = "made-up-secret-key"


class FakeApi:
    def __init__(
        self, status: int = 200, body: object = None, error: Exception | None = None
    ) -> None:
        self.status, self.body, self.error = status, body, error
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return httpx.Response(self.status, json=self.body)


def _client(api: FakeApi) -> ClerkClient:
    return ClerkClient(SECRET, transport=httpx.MockTransport(api))


def _user(status: str | None = "verified", primary: str | None = "idn_1") -> dict[str, Any]:
    return {
        "id": "user_1",
        "primary_email_address_id": primary,
        "email_addresses": [
            {
                "id": "idn_2",
                "email_address": "second@example.test",
                "verification": {"status": "verified"},
            },
            {
                "id": "idn_1",
                "email_address": " Sara@Example.Test",
                "verification": None if status is None else {"status": status},
            },
        ],
    }


def test_the_verified_primary_email_is_normalized() -> None:
    api = FakeApi(body=_user())

    assert _client(api).verified_primary_email("user_1") == "sara@example.test"
    (request,) = api.requests
    assert str(request.url) == "https://api.clerk.com/v1/users/user_1"
    assert request.headers["authorization"] == f"Bearer {SECRET}"


@pytest.mark.parametrize("status", ["unverified", "failed", "expired", "transferable", None])
def test_an_unverified_primary_email_is_not_used(status: str | None) -> None:
    """Not even when another address of the same person is verified."""
    assert _client(FakeApi(body=_user(status))).verified_primary_email("user_1") is None


def test_no_primary_email_and_deleted_users_give_nothing() -> None:
    assert _client(FakeApi(body=_user(primary=None))).verified_primary_email("user_1") is None
    assert _client(FakeApi(404, {"errors": []})).verified_primary_email("user_1") is None


def test_a_user_id_cannot_change_the_path() -> None:
    api = FakeApi(body=_user())

    _client(api).verified_primary_email("../invitations?x=1")

    assert api.requests[0].url.raw_path == b"/v1/users/..%2Finvitations%3Fx%3D1"


def test_an_invitation_is_created_with_our_link_and_reference() -> None:
    api, reference = FakeApi(body={"id": "inv_1"}), uuid4()

    created = _client(api).create_invitation(
        email="sara@example.test",
        reference=reference,
        send_number=2,
        redirect_url="https://app.example.test/accept-invitation",
        expires_in_days=14,
    )

    assert created == "inv_1"
    assert json.loads(api.requests[0].content) == {
        "email_address": "sara@example.test",
        "public_metadata": {REFERENCE_KEY: str(reference), SEND_NUMBER_KEY: 2},
        "redirect_url": "https://app.example.test/accept-invitation",
        "expires_in_days": 14,
        "ignore_existing": True,
    }


def test_only_our_own_open_invitation_is_found() -> None:
    reference = uuid4()
    others = [
        {"id": "inv_other", "public_metadata": {REFERENCE_KEY: str(uuid4())}},
        {"id": "inv_dashboard", "public_metadata": None},
    ]
    # Sent before there were numbers, and sent again later.
    ours = [
        {"id": "inv_old", "public_metadata": {REFERENCE_KEY: str(reference)}},
        {"id": "inv_new", "public_metadata": {REFERENCE_KEY: str(reference), SEND_NUMBER_KEY: 1}},
    ]
    expected = [
        OpenInvitation(id="inv_old", send_number=0),
        OpenInvitation(id="inv_new", send_number=1),
    ]

    def find(body: object) -> list[OpenInvitation]:
        client = _client(FakeApi(body=body))
        return list(client.open_invitations(email="sara@example.test", reference=reference))

    assert find({"data": [*others, *ours]}) == expected
    assert find([*others, *ours]) == expected  # Clerk answers with a list or an object.
    assert find({"data": others}) == []


@pytest.mark.parametrize("status", [200, 400, 404])
def test_revoking_is_done_when_the_invitation_is_not_open_there(status: int) -> None:
    api = FakeApi(status, {"errors": [{"code": "x"}]})

    _client(api).revoke_invitation("inv/1")

    assert api.requests[0].method == "POST"
    assert api.requests[0].url.raw_path == b"/v1/invitations/inv%2F1/revoke"


@pytest.mark.parametrize("status", [200, 404])
def test_an_account_and_an_invitation_are_deleted(status: int) -> None:
    """What is not there was deleted before."""
    api = FakeApi(status, {"errors": [{"code": "resource_not_found"}]})

    _client(api).delete_person("user/1")
    _client(api).delete_invitation("inv/1")

    assert [(one.method, one.url.raw_path) for one in api.requests] == [
        ("DELETE", b"/v1/users/user%2F1"),
        ("DELETE", b"/v1/invitations/inv%2F1"),
    ]


@pytest.mark.parametrize("status", [400, 409, 422, 401, 500])
def test_an_account_that_was_not_deleted_is_tried_again(status: int) -> None:
    with pytest.raises(AppError):
        _client(FakeApi(status, {"errors": []})).delete_person("user_1")


@pytest.mark.parametrize(
    ("header", "seconds"),
    [("120", 120), ("0", 1), ("999999", 3600), ("soon", 60), (None, 60)],
)
def test_clerk_says_when_to_come_back(header: str | None, seconds: int) -> None:
    headers = {} if header is None else {"Retry-After": header}
    transport = httpx.MockTransport(lambda _: httpx.Response(429, headers=headers, json={}))

    with pytest.raises(PostponedError) as refused:
        ClerkClient(SECRET, transport=transport).revoke_invitation("inv_1")

    assert refused.value.wait == timedelta(seconds=seconds)


@pytest.mark.parametrize(
    "api",
    [
        FakeApi(500, {}),
        FakeApi(429, {}),
        FakeApi(401, {"errors": [{"code": "clerk_key_invalid"}]}),
        FakeApi(error=httpx.ReadTimeout("slow")),
        FakeApi(error=httpx.ConnectError("down")),
        FakeApi(200, "not an object"),
    ],
    ids=["500", "429", "wrong key", "timeout", "no connection", "strange answer"],
)
def test_temporary_problems_are_unavailable(api: FakeApi, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG, logger="app"), pytest.raises(ServiceUnavailableError):
        _client(api).verified_primary_email("user_1")

    assert SECRET not in " ".join(str(vars(record)) for record in caplog.records)


def test_a_permanent_refusal_names_its_class_only() -> None:
    api = FakeApi(422, {"errors": [{"code": "form_param_format_invalid", "message": "sara@"}]})

    with pytest.raises(IdentityProviderRejectedError) as refused:
        _client(api).create_invitation(
            email="sara@",
            reference=uuid4(),
            send_number=0,
            redirect_url="https://x.test",
            expires_in_days=14,
        )

    assert refused.value.details == {"error_class": "form_param_format_invalid"}
