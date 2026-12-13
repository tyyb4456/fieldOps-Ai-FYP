"""A local stand-in for Clerk: test keys, test tokens, and a key server on localhost.

Nothing here contacts the real Clerk.
"""

import json
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Any
from uuid import uuid4

import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey, generate_private_key
from jwt.algorithms import RSAAlgorithm

from app.infrastructure.external_services.clerk_tokens import ClerkSessionVerifier

ISSUER = "https://clerk.example.test"
ORIGIN = "http://localhost:5173"


@dataclass(frozen=True)
class SigningKey:
    private: RSAPrivateKey
    kid: str

    @classmethod
    def new(cls) -> "SigningKey":
        return cls(generate_private_key(public_exponent=65537, key_size=2048), f"ins_{uuid4().hex}")

    def public_jwk(self) -> dict[str, Any]:
        jwk: dict[str, Any] = json.loads(RSAAlgorithm.to_jwk(self.private.public_key()))
        return {**jwk, "kid": self.kid, "use": "sig", "alg": "RS256"}


@dataclass
class FakeKeyServer:
    url: str = ""
    keys: list[SigningKey] = field(default_factory=list)
    requests: int = 0
    broken: bool = False


@contextmanager
def key_server(*keys: SigningKey) -> Iterator[FakeKeyServer]:
    state = FakeKeyServer(keys=list(keys))

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            state.requests += 1
            self.send_response(500 if state.broken else 200)
            self.end_headers()
            body = {"keys": [key.public_jwk() for key in state.keys]}
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    state.url = f"http://127.0.0.1:{server.server_port}/jwks"
    Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()


def claims(subject: str = "user_1", **changes: object) -> dict[str, Any]:
    """What a Clerk session token contains by default. ``None`` removes a claim."""
    now = int(time.time())
    values: dict[str, object] = {
        "iss": ISSUER,
        "sub": subject,
        "sid": "sess_1",
        "azp": ORIGIN,
        "iat": now,
        "nbf": now - 10,
        "exp": now + 60,
        "jti": uuid4().hex,
        "v": 2,
        **changes,
    }
    return {name: value for name, value in values.items() if value is not None}


def sign(key: SigningKey, payload: dict[str, Any], **headers: Any) -> str:
    return jwt.encode(payload, key.private, algorithm="RS256", headers={"kid": key.kid, **headers})


def build_verifier(server: FakeKeyServer, cooldown_s: float = 30) -> ClerkSessionVerifier:
    return ClerkSessionVerifier(
        issuer=ISSUER,
        jwks_url=server.url,
        authorized_parties=[ORIGIN],
        key_refresh_cooldown_s=cooldown_s,
    )
