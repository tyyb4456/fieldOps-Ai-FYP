"""Who the workflow is when it calls a use case (Doc 04 §10)."""

from uuid import UUID

from app.application.context import ActorContext
from app.application.permissions import WORKFLOW_PERMISSIONS
from app.common.types import ActionSource, ActorType


def workflow_actor(organization_id: UUID, *, request_id: str | None = None) -> ActorContext:
    """Only the permissions that the steps of the workflow need."""
    return ActorContext(
        actor_type=ActorType.WORKFLOW,
        organization_id=organization_id,
        source=ActionSource.WORKER,
        permissions=WORKFLOW_PERMISSIONS,
        request_id=request_id,
    )
