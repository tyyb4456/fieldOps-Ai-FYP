"""Values used by several layers."""

from enum import StrEnum


class ActorType(StrEnum):
    """Who performs an operation (Doc 04 §10)."""

    USER = "user"
    SYSTEM = "system"
    WORKFLOW = "workflow"


class ActionSource(StrEnum):
    """The entry point an operation came through (Doc 11 §10.4)."""

    API = "api"
    AGENT_TOOL = "agent_tool"
    WORKER = "worker"
    INTEGRATION = "integration"
    COMMAND = "command"


class AuditOutcome(StrEnum):
    SUCCEEDED = "succeeded"
    DENIED = "denied"
    FAILED = "failed"


class OutboxStatus(StrEnum):
    PENDING = "pending"
    DISPATCHED = "dispatched"
    FAILED = "failed"


class IdempotencyStatus(StrEnum):
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
