"""What can be done with an invitation (ADR 0008)."""

from datetime import UTC, datetime, timedelta

import pytest

from app.domain.organizations.enums import (
    InvitationAction,
    InvitationProblem,
    InvitationStatus,
)
from app.domain.organizations.invitations import (
    SERVICE_UNAVAILABLE,
    invitation_actions,
    invitation_state,
    problem_of,
)
from app.domain.setup.enums import InvitationState

NOW = datetime(2026, 12, 14, 12, tzinfo=UTC)


@pytest.mark.parametrize(
    ("expires_at", "expected"),
    [
        (NOW + timedelta(seconds=1), InvitationState.SENT),
        (NOW, InvitationState.EXPIRED),
        (None, InvitationState.EXPIRED),
    ],
)
def test_a_sent_invitation_ends_by_itself(
    expires_at: datetime | None, expected: InvitationState
) -> None:
    assert invitation_state(InvitationStatus.SENT, expires_at, now=NOW) is expected


def test_only_a_sent_invitation_expires() -> None:
    past = NOW - timedelta(days=1)
    for status in set(InvitationStatus) - {InvitationStatus.SENT}:
        assert invitation_state(status, past, now=NOW) == status.value


@pytest.mark.parametrize("state", list(InvitationState))
def test_what_is_allowed_fits_together(state: InvitationState) -> None:
    actions = invitation_actions(state)
    waits = state in (InvitationState.SENT, InvitationState.PENDING_SEND)
    assert (InvitationAction.REVOKE in actions) is waits
    assert (InvitationAction.INVITE in actions) is (
        not waits and state is not InvitationState.ACCEPTED
    )
    # Nothing is sent to somebody who is switched off.
    assert set(invitation_actions(state, is_wanted=False)) <= {InvitationAction.REVOKE}


@pytest.mark.parametrize(
    ("error_class", "expected"),
    [
        (None, None),
        (SERVICE_UNAVAILABLE, InvitationProblem.SERVICE_UNAVAILABLE),
        ("form_param_format_invalid", InvitationProblem.ADDRESS_REFUSED),
        ("something_new", InvitationProblem.REFUSED),
    ],
)
def test_a_problem_has_a_name_for_the_screen(
    error_class: str | None, expected: InvitationProblem | None
) -> None:
    assert problem_of(error_class) is expected
