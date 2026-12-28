"""The few Clerk Backend API calls we need. Reference: https://clerk.com/docs/reference/backend-api

Responses hold personal data, so nothing from a response body is logged.
"""

import logging
import re
from collections.abc import Sequence
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from app.application.identity.ports import OpenInvitation
from app.common.exceptions import (
    IdentityProviderRejectedError,
    PostponedError,
    ServiceUnavailableError,
)
from app.domain.organizations.rules import normalize_email
from app.infrastructure.external_services.rate_limits import retry_after
from app.infrastructure.observability.outages import Outage

logger = logging.getLogger(__name__)
_OUTAGE = Outage(logger, "clerk request failed", "Clerk answers again", level=logging.ERROR)

API_URL = "https://api.clerk.com/v1"
API_VERSION = "2025-11-10"
TIMEOUT_S = 10
# Lets us recognize our own invitation after an unclear outcome. It ends up in the Clerk
# user's public metadata, and nothing ever reads it there to decide access (ADR 0005).
REFERENCE_KEY = "fieldops_invitation_id"
SEND_NUMBER_KEY = "fieldops_send_number"


class ClerkClient:
    """Implements ``app.application.identity.ports.IdentityProvider``."""

    def __init__(self, secret_key: str, *, transport: httpx.BaseTransport | None = None) -> None:
        self._http = httpx.Client(
            base_url=API_URL,
            headers={"Authorization": f"Bearer {secret_key}", "Clerk-API-Version": API_VERSION},
            timeout=TIMEOUT_S,
            transport=transport,
        )

    def verified_primary_email(self, clerk_user_id: str) -> str | None:
        response = self._request("GET", f"/users/{quote(clerk_user_id, safe='')}")
        if response.status_code == 404:
            return None  # Deleted in Clerk while the token was still valid.
        user = self._object(response)
        primary_id = user.get("primary_email_address_id")
        for address in user.get("email_addresses") or ():
            if primary_id is not None and address.get("id") == primary_id:
                verification = address.get("verification") or {}
                if verification.get("status") != "verified":
                    return None
                return normalize_email(address["email_address"])
        return None

    def open_invitations(self, *, email: str, reference: UUID) -> Sequence[OpenInvitation]:
        response = self._request(
            "GET",
            "/invitations",
            params={"status": "pending", "email_address": email, "limit": 100},
        )
        body = self._json(response)
        found = []
        for invitation in body.get("data", ()) if isinstance(body, dict) else body:
            metadata = invitation.get("public_metadata") or {}
            if metadata.get(REFERENCE_KEY) == str(reference):
                number = metadata.get(SEND_NUMBER_KEY)
                found.append(
                    OpenInvitation(
                        id=str(invitation["id"]),
                        # Invitations from before Phase 4.5 have no number.
                        send_number=number if isinstance(number, int) else 0,
                    )
                )
        return found

    def revoke_invitation(self, provider_id: str) -> None:
        response = self._request("POST", f"/invitations/{quote(provider_id, safe='')}/revoke")
        if response.is_error:
            # Used, revoked, or deleted there meanwhile. Either way it is no longer open.
            logger.info("clerk invitation was not open", extra={"status": response.status_code})

    def delete_invitation(self, provider_id: str) -> None:
        self._delete(f"/invitations/{quote(provider_id, safe='')}")

    def delete_person(self, clerk_user_id: str) -> None:
        self._delete(f"/users/{quote(clerk_user_id, safe='')}")

    def _delete(self, path: str) -> None:
        """What is not there is deleted already. Every other answer means that it may still be
        there."""
        response = self._request("DELETE", path)
        if response.is_error and response.status_code != 404:
            raise IdentityProviderRejectedError(
                details={"error_class": f"http_{response.status_code}"}
            )

    def create_invitation(
        self,
        *,
        email: str,
        reference: UUID,
        send_number: int,
        redirect_url: str,
        expires_in_days: int,
    ) -> str:
        response = self._request(
            "POST",
            "/invitations",
            json={
                "email_address": email,
                "public_metadata": {
                    REFERENCE_KEY: str(reference),
                    SEND_NUMBER_KEY: send_number,
                },
                "redirect_url": redirect_url,
                "expires_in_days": expires_in_days,
                # Also works for someone who already has a Clerk account, or an
                # invitation from another organization. They still get our link.
                "ignore_existing": True,
            },
        )
        return str(self._object(response)["id"])

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            response = self._http.request(method, path, **kwargs)
        except httpx.HTTPError as error:
            _OUTAGE.failed(error)
            raise ServiceUnavailableError() from None
        if response.status_code == 429:
            # For example more than 100 invitations in one hour.
            logger.warning("clerk asked us to wait")
            raise PostponedError(retry_after(response))
        # A wrong secret key (401, 403) is our problem, and it can be fixed and retried.
        if response.status_code in (401, 403) or response.status_code >= 500:
            _OUTAGE.failed(f"http_{response.status_code}")
            raise ServiceUnavailableError()
        _OUTAGE.worked()
        return response

    @staticmethod
    def _json(response: httpx.Response) -> dict[str, Any] | list[Any]:
        try:
            body = response.json()
        except ValueError:
            raise ServiceUnavailableError() from None
        if not isinstance(body, dict | list):
            raise ServiceUnavailableError()
        if response.is_error:
            errors = body.get("errors") if isinstance(body, dict) else None
            code = errors[0].get("code") if errors else None
            raise IdentityProviderRejectedError(
                # It is saved as a code. Whatever it is, it is no text.
                details={
                    "error_class": re.sub(
                        r"[^A-Za-z0-9_.]", "_", str(code or f"http_{response.status_code}")
                    )[:80]
                }
            )
        return body

    def _object(self, response: httpx.Response) -> dict[str, Any]:
        body = self._json(response)
        if not isinstance(body, dict):
            raise ServiceUnavailableError()
        return body
