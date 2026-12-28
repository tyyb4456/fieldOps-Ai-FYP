"""Verifies Clerk session tokens (Doc 04 §4, ADR 0005).

Clerk's rules: https://clerk.com/docs/guides/sessions/manual-jwt-verification
"""

import logging
from collections.abc import Collection

import jwt
from jwt import PyJWKClient
from jwt.exceptions import InvalidTokenError, PyJWKClientConnectionError, PyJWKClientError

from app.application.identity.ports import VerifiedSession
from app.common.exceptions import AuthenticationRequiredError, ServiceUnavailableError
from app.infrastructure.observability.context import add_log_fields
from app.infrastructure.observability.outages import Outage

logger = logging.getLogger(__name__)

ALGORITHM = "RS256"
CLOCK_SKEW_S = 5
# A removed key is refused after this long. A new key is found at once, because an
# unknown key ID triggers a refresh, at most once per cooldown.
KEY_CACHE_S = 3600
KEY_REFRESH_COOLDOWN_S = 30
KEY_FETCH_TIMEOUT_S = 5


class _Refused(Exception):
    """``reason`` is a fixed word for the log. It never contains anything from the token."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


class ClerkSessionVerifier:
    """Implements ``app.application.identity.ports.SessionVerifier``."""

    def __init__(
        self,
        *,
        issuer: str,
        jwks_url: str,
        authorized_parties: Collection[str],
        key_refresh_cooldown_s: float = KEY_REFRESH_COOLDOWN_S,
    ) -> None:
        self._issuer = issuer
        self._outage = Outage(
            logger, "signing keys unavailable", "signing keys are back", level=logging.ERROR
        )
        self._authorized_parties = frozenset(authorized_parties)
        self._keys = PyJWKClient(
            jwks_url,
            lifespan=KEY_CACHE_S,
            cooldown_duration=key_refresh_cooldown_s,
            timeout=KEY_FETCH_TIMEOUT_S,
        )

    def verify(self, token: str) -> VerifiedSession:
        try:
            session = self._verify(token)
            self._outage.worked()
            return session
        except _Refused as refused:
            add_log_fields(refusal=refused.reason)  # In the line of the request.
        except PyJWKClientConnectionError as error:
            # Fail closed, but do not tell the browser that its session is bad.
            self._outage.failed(error)
            raise ServiceUnavailableError() from None
        except (InvalidTokenError, PyJWKClientError) as error:
            add_log_fields(refusal=type(error).__name__)
        raise AuthenticationRequiredError() from None

    def _verify(self, token: str) -> VerifiedSession:
        header = jwt.get_unverified_header(token)
        # Checked before the key lookup, so a nonsense token never causes a request to Clerk.
        if header.get("alg") != ALGORITHM:
            raise _Refused("algorithm")
        key_id = header.get("kid")
        if not isinstance(key_id, str) or not key_id:
            raise _Refused("key_id")

        # Without an "audience" argument, PyJWT refuses a token that has one. Clerk session
        # tokens have none, so such a token was made for something else.
        claims = jwt.decode(
            token,
            self._keys.get_signing_key(key_id),
            algorithms=[ALGORITHM],
            issuer=self._issuer,
            leeway=CLOCK_SKEW_S,
            options={"require": ["exp", "nbf", "iat", "iss", "sub", "sid", "azp"]},
        )
        if claims["azp"] not in self._authorized_parties:
            raise _Refused("authorized_party")
        if claims.get("sts", "active") != "active":
            raise _Refused("pending_session")
        if "act" in claims:
            # Someone else is using this person's account through Clerk's impersonation.
            # The audit log would name the wrong person.
            raise _Refused("impersonation")
        subject = claims["sub"]
        if not isinstance(subject, str) or not subject:
            raise _Refused("subject")
        return VerifiedSession(clerk_user_id=subject)
