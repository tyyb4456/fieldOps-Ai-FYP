"""Which tokens are accepted, and how the signing keys are cached (Doc 04 §4)."""

import base64
import hmac
import json
import logging
import time
from collections.abc import Callable, Iterator

import jwt
import pytest
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from app.common.exceptions import AuthenticationRequiredError, ServiceUnavailableError
from app.infrastructure.external_services.clerk_tokens import KEY_CACHE_S, ClerkSessionVerifier
from app.infrastructure.observability.context import current_log_fields, log_fields
from tests.clerk import ISSUER, FakeKeyServer, SigningKey, build_verifier, claims, key_server, sign

KEY = SigningKey.new()
OTHER_KEY = SigningKey.new()


@pytest.fixture
def server() -> Iterator[FakeKeyServer]:
    with key_server(KEY) as running:
        yield running


@pytest.fixture
def verifier(server: FakeKeyServer) -> ClerkSessionVerifier:
    return build_verifier(server)


def _part(value: object) -> str:
    return base64.urlsafe_b64encode(json.dumps(value).encode()).rstrip(b"=").decode()


def _unsigned() -> str:
    return f"{_part({'alg': 'none', 'typ': 'JWT', 'kid': KEY.kid})}.{_part(claims())}."


def _signed_with_the_public_key() -> str:
    """The classic trick: HS256, with the public RSA key used as the shared secret."""
    secret = KEY.private.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    body = f"{_part({'alg': 'HS256', 'typ': 'JWT', 'kid': KEY.kid})}.{_part(claims())}"
    signature = hmac.digest(secret, body.encode(), "sha256")
    return f"{body}.{base64.urlsafe_b64encode(signature).rstrip(b'=').decode()}"


def _tampered() -> str:
    head, _, signature = sign(KEY, claims()).split(".")
    return f"{head}.{_part(claims('user_admin'))}.{signature}"


# Signed when the test runs, because a token is valid for only a minute.
REFUSED: dict[str, Callable[[], str]] = {
    "empty": lambda: "",
    "not a token": lambda: "hello",
    "three bad parts": lambda: "a.b.c",
    "expired": lambda: sign(KEY, claims(exp=int(time.time()) - 60)),
    "not yet valid": lambda: sign(KEY, claims(nbf=int(time.time()) + 600)),
    "wrong signature": lambda: sign(SigningKey(OTHER_KEY.private, KEY.kid), claims()),
    "changed after signing": _tampered,
    "wrong issuer": lambda: sign(KEY, claims(iss="https://evil.example.test")),
    "algorithm none": _unsigned,
    "algorithm HS256": _signed_with_the_public_key,
    "algorithm RS512": lambda: jwt.encode(
        claims(), KEY.private, algorithm="RS512", headers={"kid": KEY.kid}
    ),
    "wrong authorized party": lambda: sign(KEY, claims(azp="https://evil.example.test")),
    "no authorized party": lambda: sign(KEY, claims(azp=None)),
    "unknown key": lambda: sign(OTHER_KEY, claims()),
    "no key ID": lambda: jwt.encode(claims(), KEY.private, algorithm="RS256"),
    "made for another audience": lambda: sign(KEY, claims(aud="https://other.example.test")),
    "no session (a JWT template token)": lambda: sign(KEY, claims(sid=None)),
    "no subject": lambda: sign(KEY, claims(sub=None)),
    "empty subject": lambda: sign(KEY, claims(sub="")),
    "no expiry": lambda: sign(KEY, claims(exp=None)),
    "pending session": lambda: sign(KEY, claims(sts="pending")),
    "impersonated session": lambda: sign(KEY, claims(act={"sub": "user_support"})),
}


# The logged reason proves that a token fails for its own fault and not for another one.
REASONS = {
    "empty": "DecodeError",
    "not a token": "DecodeError",
    "three bad parts": "DecodeError",
    "expired": "ExpiredSignatureError",
    "not yet valid": "ImmatureSignatureError",
    "wrong signature": "InvalidSignatureError",
    "changed after signing": "InvalidSignatureError",
    "wrong issuer": "InvalidIssuerError",
    "algorithm none": "algorithm",
    "algorithm HS256": "algorithm",
    "algorithm RS512": "algorithm",
    "wrong authorized party": "authorized_party",
    "no authorized party": "MissingRequiredClaimError",
    "unknown key": "PyJWKClientError",
    "no key ID": "key_id",
    "made for another audience": "InvalidAudienceError",
    "no session (a JWT template token)": "MissingRequiredClaimError",
    "no subject": "MissingRequiredClaimError",
    "empty subject": "subject",
    "no expiry": "MissingRequiredClaimError",
    "pending session": "pending_session",
    "impersonated session": "impersonation",
}


def test_a_valid_token_gives_the_clerk_user(verifier: ClerkSessionVerifier) -> None:
    assert verifier.verify(sign(KEY, claims("user_42"))).clerk_user_id == "user_42"


def test_small_clock_differences_are_tolerated(verifier: ClerkSessionVerifier) -> None:
    now = int(time.time())

    assert verifier.verify(sign(KEY, claims(nbf=now + 2, iat=now + 2)))


@pytest.mark.parametrize("case", REFUSED)
def test_bad_tokens_are_refused(verifier: ClerkSessionVerifier, case: str) -> None:
    # The reason goes into the one line of the request.
    with log_fields():
        with pytest.raises(AuthenticationRequiredError):
            verifier.verify(REFUSED[case]())

        assert current_log_fields() == {"refusal": REASONS[case]}


def test_keys_named_in_the_token_are_ignored(verifier: ClerkSessionVerifier) -> None:
    """A token cannot bring its own key."""
    with key_server(OTHER_KEY) as evil:
        for headers in ({"jwk": OTHER_KEY.public_jwk()}, {"jku": evil.url}):
            with pytest.raises(AuthenticationRequiredError):
                verifier.verify(sign(OTHER_KEY, claims(), **headers))
        assert evil.requests == 0


def test_refusals_never_log_the_token(
    verifier: ClerkSessionVerifier, caplog: pytest.LogCaptureFixture
) -> None:
    token = REFUSED["wrong authorized party"]()
    with caplog.at_level(logging.DEBUG), log_fields():
        with pytest.raises(AuthenticationRequiredError):
            verifier.verify(token)
        fields = current_log_fields()

    logged = " ".join(str(vars(record)) for record in caplog.records) + str(fields)
    assert fields == {"refusal": "authorized_party"}
    assert token not in logged
    assert "evil.example.test" not in logged


def test_keys_are_fetched_once_for_many_requests(
    server: FakeKeyServer, verifier: ClerkSessionVerifier
) -> None:
    for _ in range(20):
        verifier.verify(sign(KEY, claims()))

    assert server.requests == 1


def test_no_keys_are_fetched_before_the_first_token(server: FakeKeyServer) -> None:
    build_verifier(server)

    assert server.requests == 0


def test_a_rotated_key_works_without_a_restart(server: FakeKeyServer) -> None:
    verifier = build_verifier(server, cooldown_s=0)
    verifier.verify(sign(KEY, claims()))
    new_key = SigningKey.new()

    server.keys = [KEY, new_key]  # both, while old tokens are still in use
    assert verifier.verify(sign(new_key, claims()))
    assert verifier.verify(sign(KEY, claims()))
    assert server.requests == 2

    server.keys = [new_key]
    with pytest.raises(AuthenticationRequiredError):
        verifier.verify(sign(OTHER_KEY, claims()))  # refreshes, and drops the old key
    with pytest.raises(AuthenticationRequiredError):
        verifier.verify(sign(KEY, claims()))


def test_made_up_key_ids_cannot_flood_clerk(
    server: FakeKeyServer, verifier: ClerkSessionVerifier
) -> None:
    for number in range(20):
        with pytest.raises(AuthenticationRequiredError):
            verifier.verify(sign(SigningKey(OTHER_KEY.private, f"k{number}"), claims()))

    assert server.requests == 1


def test_cached_keys_survive_an_outage(
    server: FakeKeyServer, verifier: ClerkSessionVerifier
) -> None:
    verifier.verify(sign(KEY, claims()))
    server.broken = True

    assert verifier.verify(sign(KEY, claims()))


def test_without_any_key_the_answer_is_unavailable_not_accepted(
    server: FakeKeyServer, verifier: ClerkSessionVerifier
) -> None:
    server.broken = True

    with pytest.raises(ServiceUnavailableError):
        verifier.verify(sign(KEY, claims()))


def test_a_removed_key_stops_working_after_the_cache_expires(
    server: FakeKeyServer, verifier: ClerkSessionVerifier, monkeypatch: pytest.MonkeyPatch
) -> None:
    verifier.verify(sign(KEY, claims()))
    server.keys = [OTHER_KEY]
    real = time.monotonic
    monkeypatch.setattr(time, "monotonic", lambda: real() + KEY_CACHE_S + 1)

    with pytest.raises(AuthenticationRequiredError):
        verifier.verify(sign(KEY, claims()))


def test_the_issuer_is_compared_exactly(verifier: ClerkSessionVerifier) -> None:
    with pytest.raises(AuthenticationRequiredError):
        verifier.verify(sign(KEY, claims(iss=f"{ISSUER}/")))
