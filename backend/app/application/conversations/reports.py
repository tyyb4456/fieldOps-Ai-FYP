"""A new problem on a card: what it shows, and what the click saves (ADR 0010, decision 5).

There is no complaint yet, so everything is in the prepared action. Whose equipment and account
it is comes from the database and the person, never from a model.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast
from uuid import UUID

from app.application.complaints.create import (
    NewComplaint,
    SimilarComplaint,
    find_similar,
    own_asset,
    report_problem,
)
from app.application.complaints.ports import AssetSummary, ComplaintRecord
from app.application.context import ActorContext
from app.application.conversations.action_ports import NewAction
from app.application.ports import UnitOfWork
from app.domain.complaints.enums import ComplaintStatus, Severity

NOT_LISTED = "Not on your list"
# Short facts beside the description. Without their names, an answer such as "since yesterday"
# would say little. They are saved as symptoms of the complaint.
DETAILS: Mapping[str, str] = {
    "since_when": "Since when",
    "where": "Where",
    "error_code": "Error code",
}


@dataclass(frozen=True, slots=True, kw_only=True)
class SavedLine:
    """One thing that will be saved, or was."""

    key: str
    label: str
    value: object


@dataclass(frozen=True, slots=True, kw_only=True)
class ReportView:
    lines: Sequence[SavedLine]
    # The equipment is in use, and the finished complaint is still finished.
    is_possible: bool
    # The person says with the click that it is another problem than these.
    similar: Sequence[SimilarComplaint]
    # Only the person knows it. A model never chooses an account.
    asks_for_whom: bool


def report_content(
    *, description: str, details: Mapping[str, str], severity: Severity | None
) -> Mapping[str, object]:
    return {
        "description": description,
        "symptoms": dict(details),
        "severity": None if severity is None else severity.value,
    }


def account_of(uow: UnitOfWork, actor: ActorContext, action: NewAction) -> UUID | None:
    """None: the person has several, and nothing says which one it is."""
    if action.asset_id is not None:
        return own_asset(uow, actor, action.asset_id).customer_account_id
    if action.follow_up_of_complaint_id is not None:
        return uow.lifecycle.get(action.follow_up_of_complaint_id).customer_account_id
    return next(iter(actor.account_ids)) if len(actor.account_ids) == 1 else None


def new_complaint(
    action: NewAction, account_id: UUID | None, *, different_from: Collection[UUID] = ()
) -> NewComplaint:
    severity = action.content["severity"]
    return NewComplaint(
        description=str(action.content["description"]),
        asset_id=action.asset_id,
        customer_account_id=account_id,
        symptoms=cast("Mapping[str, object]", action.content["symptoms"]),
        severity=None if severity is None else Severity(str(severity)),
        different_from=frozenset(different_from),
        follow_up_of_complaint_id=action.follow_up_of_complaint_id,
    )


def similar_to(
    uow: UnitOfWork, actor: ActorContext, action: NewAction
) -> Sequence[SimilarComplaint]:
    """Without the one that it goes on with. Without equipment nothing can be compared."""
    if action.asset_id is None:
        return ()
    account_id = own_asset(uow, actor, action.asset_id).customer_account_id
    return [
        one
        for one in find_similar(uow, account_id, action.asset_id, now=datetime.now(UTC))
        if one.complaint_id != action.follow_up_of_complaint_id
    ]


def create_from(
    uow: UnitOfWork,
    actor: ActorContext,
    action: NewAction,
    *,
    chosen_account_id: UUID | None,
    seen_similar: Collection[UUID],
) -> ComplaintRecord:
    """The same code as behind the form, and then the link to the chat, which is locked."""
    account_id = account_of(uow, actor, action) or chosen_account_id
    # Only what is really similar: this goes into the audit log.
    different_from = {one.complaint_id for one in similar_to(uow, actor, action)} & {*seen_similar}
    complaint = report_problem(
        uow,
        actor,
        new_complaint(action, account_id, different_from=different_from),
        conversation_id=action.conversation_id,
    )
    uow.conversations.link(action.conversation_id, complaint.id, complaint.customer_account_id)
    return complaint


def _equipment(asset: AssetSummary) -> str:
    """As the form shows it."""
    facts = (
        asset.type_name,
        " ".join(filter(None, (asset.manufacturer, asset.model))),
        asset.reference,
        asset.location,
        asset.site_address,
    )
    return " · ".join(filter(None, facts))


def read_report(
    uow: UnitOfWork, actor: ActorContext, action: NewAction, *, is_open: bool
) -> ReportView:
    """Raises ``NotFoundError`` when the person may not see the equipment any more."""
    equipment, account, is_possible = NOT_LISTED, None, True
    if action.asset_id is not None:
        own_asset(uow, actor, action.asset_id)
        equipment = _equipment(uow.lifecycle.asset_summary(action.asset_id))
        # Only what is in use, of an account that is active.
        in_use = uow.lifecycle.own_assets(
            text=None, asset_id=action.asset_id, after_id=None, limit=1
        )
        is_possible = bool(in_use)
        account = in_use[0].account_name if in_use and len(actor.account_ids) > 1 else None
    earlier = (
        None
        if action.follow_up_of_complaint_id is None
        else uow.lifecycle.get(action.follow_up_of_complaint_id)
    )
    if earlier is not None and earlier.status is not ComplaintStatus.COMPLETED:
        is_possible = False
    details = cast("Mapping[str, object]", action.content["symptoms"])
    values = {
        "equipment": ("Equipment", equipment),
        "account": ("For", account),
        "description": ("What is wrong", action.content["description"]),
        **{key: (label, details.get(key)) for key, label in DETAILS.items()},
        "severity": ("How bad", action.content["severity"]),
        "follow_up_of": ("Goes on with", None if earlier is None else earlier.reference),
    }
    return ReportView(
        lines=[
            SavedLine(key=key, label=label, value=value)
            for key, (label, value) in values.items()
            if value is not None
        ],
        is_possible=is_possible,
        similar=similar_to(uow, actor, action) if is_open and is_possible else (),
        asks_for_whom=is_open and account_of(uow, actor, action) is None,
    )
