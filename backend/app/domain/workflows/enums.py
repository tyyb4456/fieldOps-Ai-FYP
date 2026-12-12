"""Workflow-run values (Doc 03 §4.18, Doc 06 §7)."""

from enum import StrEnum


class WorkflowRunKind(StrEnum):
    INITIAL = "initial"
    REOPEN = "reopen"


class WorkflowExecutionStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    WAITING_FOR_HUMAN = "waiting_for_human"
    WAITING_FOR_EXTERNAL_INPUT = "waiting_for_external_input"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
