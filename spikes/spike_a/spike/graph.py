"""The spike graph, in the real shape (Doc 06 §5.2, first two stages)."""

from __future__ import annotations

from typing import Any, NotRequired, TypedDict

from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from spike import faults, settings
from spike import usecases as uc

# Fake model (no real LLM in Spike A). Counts calls through node_runs("llm_call").
fake_llm = FakeListChatModel(responses=["Leaking pipe in unit; customer reports water on floor."])


class State(TypedDict):
    workflow_id: str
    complaint_id: str
    review_version: NotRequired[int]
    review_request_id: NotRequired[str]
    info_request_id: NotRequired[str | None]
    work_order_id: NotRequired[str | None]
    assignment_review_id: NotRequired[str]
    assignment_kind: NotRequired[str]
    assignment_attempts: NotRequired[int]
    route: NotRequired[str]
    outcome: NotRequired[str]
    last_resume: NotRequired[Any]  # logged only, never trusted


# ---------------------------------------------------------------- complaint review


def load_context(s: State) -> dict[str, Any]:
    uc.log_node(s["workflow_id"], "load_context")
    return {"review_version": s.get("review_version", 1), "assignment_attempts": 0}


def verify_review(s: State) -> dict[str, Any]:
    uc.log_node(s["workflow_id"], "verify_review")
    rr = uc.get_or_create_review(s["complaint_id"], "complaint", s["review_version"])
    if rr["summary"] is None:
        # Model call outside any DB transaction (Doc 06 §10), result saved idempotently.
        uc.log_node(s["workflow_id"], "llm_call")
        summary = fake_llm.invoke(f"Summarize complaint {s['complaint_id']}").content
        uc.save_review_summary(str(rr["id"]), str(summary))
    return {"review_request_id": str(rr["id"])}


def await_decision(s: State) -> dict[str, Any]:
    # Runs again on resume (Doc 06 §6.2): only reads, never mutates before interrupt().
    uc.log_node(s["workflow_id"], "await_decision")
    # A decision can be committed before the graph gets here (its wake event was then
    # ignored). Only wait if there is nothing to read yet.
    if uc.load_decision(s["review_request_id"]) is not None:
        return {}
    resume = interrupt({"wake_key": f"review:{s['review_request_id']}", "waiting_for": "decision"})
    return {"last_resume": resume}


def load_decision(s: State) -> dict[str, Any]:
    uc.log_node(s["workflow_id"], "load_decision")
    d = uc.load_decision(s["review_request_id"])
    # Authority is the database row, not the resume payload.
    if d is None or str(d["complaint_id"]) != s["complaint_id"] or d["version"] != s["review_version"]:
        return {"route": "wait"}
    return {"route": d["decision"]}


def await_information(s: State) -> dict[str, Any]:
    uc.log_node(s["workflow_id"], "await_information")
    info = uc.information_request_for_review(s["review_request_id"])
    assert info is not None, "decision use case must create the information request"
    resume = None
    if info["status"] == "open":
        resume = interrupt({"wake_key": f"info:{info['id']}", "waiting_for": "information"})
    info = uc.load_information_request(str(info["id"]))
    if info is None or info["status"] != "answered":
        return {"route": "wait", "last_resume": resume}
    return {
        "route": "reverify",
        "info_request_id": str(info["id"]),
        "review_version": s["review_version"] + 1,
        "last_resume": resume,
    }


def notify_outcome(s: State) -> dict[str, Any]:
    uc.log_node(s["workflow_id"], "notify_outcome")
    uc.notify_outcome(s["complaint_id"], s["review_request_id"])
    return {"outcome": "rejected"}


# ---------------------------------------------------------------- work order + assignment


def create_work_order(s: State) -> dict[str, Any]:
    uc.log_node(s["workflow_id"], "create_work_order")
    faults.point("before_work_order")
    wo = uc.create_work_order(s["complaint_id"])
    faults.point("after_work_order")  # side effect committed, checkpoint not yet written
    return {"work_order_id": wo}


def prepare_assignment_review(s: State) -> dict[str, Any]:
    uc.log_node(s["workflow_id"], "prepare_assignment_review")
    attempts = s.get("assignment_attempts", 0)
    cap = settings.ASSIGNMENT_REJECTION_CAP
    if attempts >= cap:
        kind, version = "manual_assignment", attempts - cap + 1
    else:
        kind, version = "assignment", attempts + 1
    rr = uc.get_or_create_review(s["complaint_id"], kind, version)
    return {"assignment_review_id": str(rr["id"]), "assignment_kind": kind}


def await_assignment(s: State) -> dict[str, Any]:
    uc.log_node(s["workflow_id"], "await_assignment")
    if uc.load_decision(s["assignment_review_id"]) is not None:
        return {}
    resume = interrupt({"wake_key": f"review:{s['assignment_review_id']}", "waiting_for": "assignment"})
    return {"last_resume": resume}


def load_assignment_decision(s: State) -> dict[str, Any]:
    uc.log_node(s["workflow_id"], "load_assignment_decision")
    d = uc.load_decision(s["assignment_review_id"])
    if d is None or str(d["complaint_id"]) != s["complaint_id"]:
        return {"route": "wait"}
    if d["decision"] == "approved":
        return {"route": "approved", "outcome": "assigned"}
    return {"route": "rejected", "assignment_attempts": s.get("assignment_attempts", 0) + 1}


def finish(s: State) -> dict[str, Any]:
    uc.log_node(s["workflow_id"], "finish")
    return {}


# ---------------------------------------------------------------- wiring


def build_graph(checkpointer: BaseCheckpointSaver, state_schema: type = State) -> Any:
    g = StateGraph(state_schema)
    for fn in (
        load_context,
        verify_review,
        await_decision,
        load_decision,
        await_information,
        notify_outcome,
        create_work_order,
        prepare_assignment_review,
        await_assignment,
        load_assignment_decision,
        finish,
    ):
        g.add_node(fn.__name__, fn)
    g.add_edge(START, "load_context")
    g.add_edge("load_context", "verify_review")
    g.add_edge("verify_review", "await_decision")
    g.add_edge("await_decision", "load_decision")
    g.add_conditional_edges(
        "load_decision",
        lambda s: s["route"],
        {
            "wait": "await_decision",
            "approved": "create_work_order",
            "rejected": "notify_outcome",
            "changes_requested": "await_information",
        },
    )
    g.add_conditional_edges(
        "await_information",
        lambda s: s["route"],
        {"wait": "await_information", "reverify": "verify_review"},
    )
    g.add_edge("notify_outcome", "finish")
    g.add_edge("create_work_order", "prepare_assignment_review")
    g.add_edge("prepare_assignment_review", "await_assignment")
    g.add_edge("await_assignment", "load_assignment_decision")
    g.add_conditional_edges(
        "load_assignment_decision",
        lambda s: s["route"],
        {"wait": "await_assignment", "approved": "finish", "rejected": "prepare_assignment_review"},
    )
    g.add_edge("finish", END)
    return g.compile(checkpointer=checkpointer)
