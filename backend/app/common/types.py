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


class TaskFailureStatus(StrEnum):
    """A failed task waits for a person (Doc 08 §17)."""

    OPEN = "open"
    RESOLVED = "resolved"
    IGNORED = "ignored"


class IdempotencyStatus(StrEnum):
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
