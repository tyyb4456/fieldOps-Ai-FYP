"""The one call to Resend that we need. Reference: https://resend.com/docs/api-reference/emails

Addresses, texts, links and the key never get into a log or an error: only the status and the
name of an error, which is a fixed word.
"""

import logging
import re
from typing import Any

import httpx

from app.application.notifications.email_ports import EmailMessage, EmailSender
from app.common.exceptions import (
    EmailRefusedError,
    PostponedError,
    ServiceUnavailableError,
    UnclearOutcomeError,
)
from app.config import NEEDS_RESEND, EmailSenderChoice, Settings
from app.domain.notifications.emails import KEY_OF_ANOTHER_TEXT
from app.infrastructure.external_services.rate_limits import retry_after
from app.infrastructure.observability.outages import Outage

logger = logging.getLogger(__name__)
_OUTAGE = Outage(logger, "resend request failed", "Resend answers again", level=logging.ERROR)

API_URL = "https://api.resend.com"
TIMEOUT_S = 10
_ERROR_NAME = re.compile(r"[a-z][a-z0-9_]{0,59}")
# An earlier request with the same key has not ended yet.
_STILL_SENDING = "concurrent_idempotent_requests"
# The key was used within 24 hours for a request with another content.
_KEY_USED = "invalid_idempotent_request"
# The connection was never made, so nobody got the email.
_NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)


class ResendClient:
    """Implements ``app.application.notifications.email_ports.EmailSender``."""

    def __init__(
        self, api_key: str, *, sender: str, transport: httpx.BaseTransport | None = None
    ) -> None:
        self._from = sender
        self._http = httpx.Client(
            base_url=API_URL,
            # Resend refuses requests without a User-Agent.
            headers={"Authorization": f"Bearer {api_key}", "User-Agent": "fieldops-ai"},
            timeout=TIMEOUT_S,
            transport=transport,
        )

    def send(self, message: EmailMessage, *, key: str) -> str | None:
        try:
            response = self._http.post(
                "/emails",
                headers={"Idempotency-Key": key},
                json={
                    "from": self._from,
                    "to": [message.to],
                    "subject": message.subject,
                    "text": message.text,
                    "html": message.html,
                },
            )
        except httpx.HTTPError as error:
            _OUTAGE.failed(error)
            if isinstance(error, _NOT_SENT):
                raise ServiceUnavailableError() from None
            raise UnclearOutcomeError() from None
        _OUTAGE.worked()
        body = _object(response)
        if response.is_success:
            # Accepted, also if the ID cannot be read.
            found = body.get("id")
            return found if isinstance(found, str) else None
        name = body.get("name")
        error_class = (
            name
            if isinstance(name, str) and _ERROR_NAME.fullmatch(name)
            else f"http_{response.status_code}"
        )
        if response.status_code == 429:
            # Too many in one second, or in one day.
            logger.warning("resend asked us to wait", extra={"error": error_class})
            raise PostponedError(retry_after(response))
        logger.error(
            "resend refused a request",
            extra={"status": response.status_code, "error": error_class},
        )
        if (
            response.status_code >= 500
            or response.status_code == 408
            or error_class == _STILL_SENDING
        ):
            raise UnclearOutcomeError()
        if error_class == _KEY_USED:
            error_class = KEY_OF_ANOTHER_TEXT
        # Also a wrong key or a domain that is not verified: an admin sees it, and sends it again
        # after it was put right.
        raise EmailRefusedError(details={"error_class": error_class})


def _object(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def build_email_sender(settings: Settings) -> EmailSender | None:
    """None: nobody sends."""
    if settings.email_sender is EmailSenderChoice.OFF:
        return None
    if settings.program is not None and settings.program not in NEEDS_RESEND:
        return None  # It never gets such a job, and so it has no key.
    if settings.resend_api_key is None or settings.email_from is None:
        raise RuntimeError("the settings do not load without them")
    return ResendClient(settings.resend_api_key.get_secret_value(), sender=settings.email_from)
