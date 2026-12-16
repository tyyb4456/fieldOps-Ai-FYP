"""A person's own conversations (Doc 12, Phase 5, Part A; Doc 04 §7; Doc 09 §8)."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.application.context import ActorContext
from app.application.conversations.read import GetConversation, ListConversations, ListMessages
from app.application.conversations.rename import RenameConversation
from app.application.conversations.resolve import (
    ConversationRequest,
    ResolveConversation,
    ResolvedConversation,
)
from app.application.permissions import permissions_for
from app.common.exceptions import (
    ConversationReadOnlyError,
    InvalidInputError,
    NotFoundError,
    PermissionDeniedError,
    StaleVersionError,
)
from app.domain.assets.enums import AssetStatus
from app.domain.conversations.enums import (
    ConversationPurpose,
    ConversationScope,
    ConversationStatus,
    MessageType,
)
from app.domain.conversations.rules import ConversationAction
from app.domain.organizations.enums import MembershipStatus, Role
from app.infrastructure.database.models import (
    Asset,
    Complaint,
    Conversation,
    CustomerAccount,
    CustomerAccountMember,
    Message,
    OrganizationMember,
    WorkOrder,
)
from tests.integration.signin import call, error_code, invite
from tests.integration.test_endpoints import _as, _second_customer
from tests.integration.test_intake import Http, key, make_intake, together
from tests.integration.test_work import Work
from tests.integration.world import World

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]
S = ConversationScope


class Chats:
    """Opens and reads conversations in one organization."""

    def __init__(self, work: Work) -> None:
        self.work = work
        self.world = work.world
        self.uow = work.uow
        self.session_factory = work.session_factory
        self.customer, self.admin = work.customer, work.admin
        self.technician = work.technician
        # Made by ``build_world``: the customer's conversation about this complaint.
        self.complaint_id = self.world.ids[Complaint]
        self.known_id = self.world.ids[Conversation]

    def open(self, actor: ActorContext, scope: S, **values: Any) -> ResolvedConversation:
        same = values.pop("key", None) or key()
        return ResolveConversation(self.uow).execute(
            actor, ConversationRequest(scope=scope, **values), idempotency_key=same
        )

    def general(self, actor: ActorContext | None = None) -> UUID:
        return self.open(actor or self.admin, S.GENERAL).conversation.id

    def titles(self, actor: ActorContext, **options: Any) -> list[str]:
        found = ListConversations(self.uow).execute(actor, limit=100, **options)
        return [one.title for one in found]

    def ids(self, actor: ActorContext, **options: Any) -> list[UUID]:
        found = ListConversations(self.uow).execute(actor, limit=100, **options)
        return [one.id for one in found]

    def get(self, actor: ActorContext, conversation_id: UUID) -> Any:
        return GetConversation(self.uow).execute(actor, conversation_id).conversation

    def rename(
        self,
        actor: ActorContext,
        conversation_id: UUID,
        title: str | None,
        version: int | None = None,
    ) -> Any:
        return RenameConversation(self.uow).execute(
            actor,
            conversation_id,
            title,
            expected_version=version or self.row(conversation_id).version,
        )

    def row(self, conversation_id: UUID) -> Conversation:
        with self.session_factory() as session:
            return session.get_one(Conversation, conversation_id)

    def set(self, conversation_id: UUID, **values: Any) -> None:
        """Without a new version, as with a new message."""
        with self.session_factory.begin() as session:
            session.execute(
                update(Conversation).where(Conversation.id == conversation_id).values(**values)
            )

    def count(self) -> int:
        with self.session_factory() as session:
            return (
                session.scalar(
                    select(func.count())
                    .select_from(Conversation)
                    .where(Conversation.organization_id == self.world.organization_id)
                )
                or 0
            )

    def say(self, conversation_id: UUID, *texts: str, start: int = 1) -> list[UUID]:
        """Saves messages. How they are sent is in ``test_runs.py``."""
        rows = [
            Message(
                organization_id=self.world.organization_id,
                conversation_id=conversation_id,
                sequence=start + place,
                message_type=MessageType.ASSISTANT,
                content=text,
            )
            for place, text in enumerate(texts)
        ]
        with self.session_factory.begin() as session:
            session.add_all(rows)
            session.flush()
            return [row.id for row in rows]


@pytest.fixture
def chats(session_factory: Factory, org_a: World) -> Chats:
    return Chats(Work(make_intake(session_factory, org_a)))


@pytest.fixture
def http(signed_in_app: FastAPI, org_a: World) -> Http:
    return Http(signed_in_app, org_a)


def _both_roles(chats: Chats) -> ActorContext:
    """The admin is also a customer of the account."""
    roles = [Role.ADMIN, Role.CUSTOMER]
    return replace(
        chats.admin,
        roles=frozenset(roles),
        permissions=permissions_for(roles),
        account_ids=chats.customer.account_ids,
    )


# --- Opening --------------------------------------------------------------------------------


def test_the_conversation_about_a_complaint_comes_back(chats: Chats) -> None:
    first = chats.open(chats.customer, S.COMPLAINT, complaint_id=chats.complaint_id)
    by_admin = chats.open(chats.admin, S.COMPLAINT, complaint_id=chats.complaint_id)
    again = chats.open(chats.admin, S.COMPLAINT, complaint_id=chats.complaint_id)

    assert (first.created, first.conversation.id) == (False, chats.known_id)
    assert by_admin.created
    assert by_admin.conversation.id != chats.known_id
    assert (again.created, again.conversation) == (False, by_admin.conversation)
    conversation = by_admin.conversation
    assert conversation.title == "Complaint FO-1"
    assert conversation.purpose is ConversationPurpose.REVIEW
    assert conversation.role is Role.ADMIN
    assert conversation.allowed_actions == tuple(ConversationAction)
    row = chats.row(conversation.id)
    # The account only matters in a customer's conversation.
    assert row.customer_account_id is None
    assert row.agent_thread_id not in (row.id, row.linked_complaint_id)


def test_a_closed_conversation_does_not_come_back(chats: Chats) -> None:
    chats.set(chats.known_id, status=ConversationStatus.CLOSED)

    new = chats.open(chats.customer, S.COMPLAINT, complaint_id=chats.complaint_id)

    assert new.created
    assert chats.row(new.conversation.id).customer_account_id == chats.world.ids[CustomerAccount]


def test_general_conversations_are_always_new(chats: Chats) -> None:
    for actor in (chats.admin, chats.technician):
        first, second = (chats.open(actor, S.GENERAL) for _ in range(2))
        assert first.created
        assert second.created
        assert first.conversation.id != second.conversation.id
        assert first.conversation.title == "New chat"


def test_a_new_problem_is_always_new(chats: Chats) -> None:
    asset_id = chats.work.intake.asset_id
    first = chats.open(chats.customer, S.COMPLAINT, asset_id=asset_id)
    second = chats.open(chats.customer, S.COMPLAINT)

    assert first.created
    assert second.created
    assert first.conversation.purpose is ConversationPurpose.INTAKE
    assert first.conversation.asset_id == asset_id
    for one in (first, second):
        account = chats.row(one.conversation.id).customer_account_id
        assert account == chats.world.ids[CustomerAccount]


def test_a_new_problem_of_a_person_with_several_accounts(chats: Chats) -> None:
    """Which account it is for is not known yet, and nothing is guessed."""
    _, other = _second_customer(chats.session_factory, chats.world)
    person = replace(chats.customer, account_ids=chats.customer.account_ids | {other})

    opened = chats.open(person, S.COMPLAINT)

    assert chats.row(opened.conversation.id).customer_account_id is None
    assert opened.conversation.id in chats.ids(person)


def test_equipment_must_be_usable_by_the_customer(chats: Chats, org_b: World) -> None:
    _, account_id = _second_customer(chats.session_factory, chats.world)
    with chats.session_factory.begin() as session:
        known = session.get_one(Asset, chats.world.ids[Asset])
        own = {"organization_id": known.organization_id, "asset_type_id": known.asset_type_id}
        foreign = Asset(**own, customer_account_id=account_id)
        retired = Asset(
            **own, customer_account_id=known.customer_account_id, status=AssetStatus.RETIRED
        )
        session.add_all([foreign, retired])
        session.flush()
        wrong = [foreign.id, retired.id, org_b.ids[Asset], uuid4()]

    for asset_id in wrong:
        with pytest.raises(InvalidInputError) as refused:
            chats.open(chats.customer, S.COMPLAINT, asset_id=asset_id)
        assert refused.value.details == {"field": "asset_id"}


def test_the_conversation_about_a_job(chats: Chats) -> None:
    complaint_id = chats.work.assigned()
    job = chats.work.order(complaint_id)

    first = chats.open(chats.technician, S.WORK_ORDER, work_order_id=job.id)
    again = chats.open(chats.technician, S.WORK_ORDER, work_order_id=job.id)

    assert (first.created, again.created) == (True, False)
    assert again.conversation == first.conversation
    assert first.conversation.title == f"Job {job.reference}"
    assert first.conversation.complaint_id == complaint_id
    assert first.conversation.purpose is ConversationPurpose.TECHNICIAN_WORK


def test_two_tabs_get_the_same_conversation(chats: Chats) -> None:
    open_one = partial(chats.open, chats.admin, S.COMPLAINT, complaint_id=chats.complaint_id)
    before = chats.count()

    results = together(*[open_one] * 4)

    assert {one.conversation.id for one in results} == {results[0].conversation.id}
    assert sorted(one.created for one in results) == [False, False, False, True]
    assert chats.count() == before + 1


def test_each_role_of_one_person_has_its_own_conversation(chats: Chats) -> None:
    both = _both_roles(chats)
    values = {"complaint_id": chats.complaint_id}

    as_admin = chats.open(both, S.COMPLAINT, area=Role.ADMIN, **values)
    as_customer = chats.open(both, S.COMPLAINT, area=Role.CUSTOMER, **values)

    assert as_admin.created
    assert as_customer.created
    ids = {as_admin.conversation.id, as_customer.conversation.id}
    assert set(chats.ids(both)) == ids
    assert chats.ids(both, area=Role.ADMIN) == [as_admin.conversation.id]
    assert chats.ids(both, area=Role.CUSTOMER) == [as_customer.conversation.id]
    with pytest.raises(InvalidInputError) as unclear:
        chats.open(both, S.COMPLAINT, **values)
    assert unclear.value.details == {"field": "area"}


def test_in_a_customers_conversation_an_admin_has_no_more_rights(chats: Chats) -> None:
    """The complaint is of another account. The admin role would see it, this role does not."""
    _, other = _second_customer(chats.session_factory, chats.world)
    both = replace(_both_roles(chats), account_ids=frozenset({other}))

    with pytest.raises(NotFoundError):
        chats.open(both, S.COMPLAINT, area=Role.CUSTOMER, complaint_id=chats.complaint_id)
    assert chats.open(both, S.COMPLAINT, area=Role.ADMIN, complaint_id=chats.complaint_id).created


def test_what_a_role_cannot_open(chats: Chats) -> None:
    before = chats.count()
    for actor, scope in (
        (chats.customer, S.GENERAL),
        (chats.customer, S.WORK_ORDER),
        (chats.technician, S.COMPLAINT),
        (chats.admin, S.WORK_ORDER),
    ):
        with pytest.raises(PermissionDeniedError):
            chats.open(actor, scope)
    with pytest.raises(PermissionDeniedError):
        chats.open(chats.customer, S.GENERAL, area=Role.ADMIN)
    assert chats.count() == before


def test_what_does_not_fit_together(chats: Chats) -> None:
    some = uuid4()
    cases: list[tuple[ActorContext, S, dict[str, Any], str]] = [
        (chats.admin, S.KNOWLEDGE, {}, "scope"),
        (chats.admin, S.COMPLAINT, {}, "complaint_id"),
        (chats.admin, S.GENERAL, {"complaint_id": some}, "complaint_id"),
        (chats.admin, S.GENERAL, {"work_order_id": some}, "work_order_id"),
        (chats.admin, S.GENERAL, {"asset_id": some}, "asset_id"),
        (chats.admin, S.GENERAL, {"purpose": ConversationPurpose.REVIEW}, "purpose"),
        (chats.technician, S.WORK_ORDER, {}, "work_order_id"),
        (
            chats.customer,
            S.COMPLAINT,
            {"complaint_id": chats.complaint_id, "asset_id": some},
            "asset_id",
        ),
    ]
    for actor, scope, values, field in cases:
        with pytest.raises(InvalidInputError) as refused:
            chats.open(actor, scope, **values)
        assert refused.value.details == {"field": field}


def test_nobody_opens_one_about_what_they_may_not_see(chats: Chats, org_b: World) -> None:
    _, account_id = _second_customer(chats.session_factory, chats.world)
    stranger = replace(chats.customer, account_ids=frozenset({account_id}))
    foreign = org_b.ids[Complaint]
    # ``build_world`` only proposes the technician for this job.
    proposed = chats.world.ids[WorkOrder]
    before = chats.count()

    for actor, scope, values in (
        (stranger, S.COMPLAINT, {"complaint_id": chats.complaint_id}),
        (chats.customer, S.COMPLAINT, {"complaint_id": foreign}),
        (chats.admin, S.COMPLAINT, {"complaint_id": foreign}),
        (chats.admin, S.COMPLAINT, {"complaint_id": uuid4()}),
        (chats.technician, S.WORK_ORDER, {"work_order_id": proposed}),
        (chats.technician, S.WORK_ORDER, {"work_order_id": org_b.ids[WorkOrder]}),
    ):
        with pytest.raises(NotFoundError):
            chats.open(actor, scope, **values)
    assert chats.count() == before


# --- Who can read ---------------------------------------------------------------------------


def test_only_the_person_who_opened_it_reaches_it(
    chats: Chats, session_factory: Factory, org_b: World
) -> None:
    general = chats.general()
    colleague = invite(session_factory, chats.world, Role.CUSTOMER).user_id
    other_admin = invite(session_factory, chats.world, Role.ADMIN).user_id
    foreign_admin = org_b.person(Role.ADMIN)

    for actor, conversation_id in (
        # Of the same customer account, so they share the complaint, but not the conversation.
        (chats.world.person(Role.CUSTOMER, user_id=colleague), chats.known_id),
        (chats.admin, chats.known_id),
        (chats.technician, chats.known_id),
        (chats.world.person(Role.ADMIN, user_id=other_admin), general),
        (foreign_admin, general),
        # The same person in another organization.
        (replace(foreign_admin, user_id=chats.admin.user_id), general),
        (chats.admin, uuid4()),
    ):
        assert conversation_id not in chats.ids(actor)
        for use in (
            partial(chats.get, actor, conversation_id),
            partial(chats.rename, actor, conversation_id, "Mine", version=1),
            partial(ListMessages(chats.uow).execute, actor, conversation_id, limit=5),
        ):
            with pytest.raises(NotFoundError):
                use()
    assert chats.row(chats.known_id).title is None
    assert chats.row(general).title is None


def test_a_lost_role_or_account_hides_its_conversations(chats: Chats) -> None:
    both = _both_roles(chats)
    as_customer = chats.open(
        both, S.COMPLAINT, area=Role.CUSTOMER, complaint_id=chats.complaint_id
    ).conversation.id
    as_admin = chats.open(both, S.GENERAL, area=Role.ADMIN).conversation.id

    assert set(chats.ids(both)) == {as_customer, as_admin}
    assert chats.ids(chats.admin) == [as_admin]
    without_account = replace(both, account_ids=frozenset())
    assert chats.ids(without_account) == [as_admin]
    with pytest.raises(NotFoundError):
        chats.get(without_account, as_customer)


def test_after_losing_a_job_the_conversation_can_only_be_read(chats: Chats) -> None:
    complaint_id = chats.work.assigned()
    job = chats.work.order(complaint_id)
    conversation_id = chats.open(
        chats.technician, S.WORK_ORDER, work_order_id=job.id
    ).conversation.id
    chats.say(conversation_id, "The valve is open.")

    chats.work.release(complaint_id)

    assert chats.get(chats.technician, conversation_id).allowed_actions == ()
    assert conversation_id in chats.ids(chats.technician)
    history = ListMessages(chats.uow).execute(chats.technician, conversation_id, limit=5)
    assert [message.content for message in history.messages] == ["The valve is open."]
    with pytest.raises(ConversationReadOnlyError):
        chats.rename(chats.technician, conversation_id, "Mine")
    with pytest.raises(NotFoundError):
        chats.open(chats.technician, S.WORK_ORDER, work_order_id=job.id)


def test_after_finishing_a_job_the_conversation_stays(chats: Chats) -> None:
    complaint_id = chats.work.assigned()
    job = chats.work.order(complaint_id)
    opened = chats.open(chats.technician, S.WORK_ORDER, work_order_id=job.id)
    chats.work.start(complaint_id)
    chats.work.submit(complaint_id)
    chats.work.play()

    again = chats.open(chats.technician, S.WORK_ORDER, work_order_id=job.id)

    assert again.conversation.id == opened.conversation.id
    assert again.conversation.allowed_actions == tuple(ConversationAction)


# --- The list -------------------------------------------------------------------------------


def test_the_last_used_is_first_and_pages_do_not_overlap(chats: Chats) -> None:
    now = datetime.now(UTC)
    opened = [chats.general() for _ in range(5)]
    # Two at the same moment must not get lost between two pages.
    for conversation_id, hours in zip(opened, (3, 1, 1, 2, 0), strict=True):
        chats.set(conversation_id, last_activity_at=now - timedelta(hours=hours))
    expected = [
        opened[4],
        *sorted(opened[1:3], reverse=True),
        opened[3],
        opened[0],
    ]
    # A new name is no activity.
    chats.rename(chats.admin, opened[0], "The oldest")

    assert chats.ids(chats.admin) == expected
    seen: list[UUID] = []
    after: UUID | None = None
    while page := ListConversations(chats.uow).execute(chats.admin, after_id=after, limit=2):
        seen += [one.id for one in page]
        after = seen[-1]
    assert seen == expected
    # Somebody else's ID as the position finds nothing.
    assert chats.ids(chats.admin, after_id=chats.known_id) == []


def test_the_list_can_be_searched(chats: Chats) -> None:
    chats.open(chats.admin, S.COMPLAINT, complaint_id=chats.complaint_id)
    chats.rename(chats.admin, chats.general(), "100% sure")
    chats.general()

    def found(text: str | None, **options: Any) -> set[str]:
        return set(chats.titles(chats.admin, text=text, **options))

    assert found("fo-1") == {"Complaint FO-1"}
    assert found("SURE") == {"100% sure"}
    # These are plain characters here, not placeholders.
    assert found("%") == {"100% sure"}
    assert found("_") == set()
    assert found("no\x00thing") == set()
    assert found("  ") == {"Complaint FO-1", "100% sure", "New chat"}
    assert found(None, scope=S.COMPLAINT) == {"Complaint FO-1"}
    assert found(None, area=Role.CUSTOMER) == set()


def test_the_list_shows_the_last_message(chats: Chats) -> None:
    (known,) = ListConversations(chats.uow).execute(chats.customer, limit=5)
    assert known.preview == "The pump stops after ten minutes."

    chats.say(chats.known_id, "Is it\nstill warm?", start=2)

    assert chats.get(chats.customer, chats.known_id).preview == "Is it still warm?"
    assert chats.get(chats.admin, chats.general()).preview is None


# --- A name of its own ----------------------------------------------------------------------


def test_renaming_and_going_back_to_the_automatic_name(chats: Chats) -> None:
    version = chats.row(chats.known_id).version
    renamed = chats.rename(chats.customer, chats.known_id, "  The pump\nin the cellar ")
    assert (renamed.title, renamed.version) == ("The pump in the cellar", version + 1)

    with pytest.raises(StaleVersionError) as stale:
        chats.rename(chats.customer, chats.known_id, "Too late", version=version)
    assert stale.value.details == {"current_version": version + 1}

    automatic = chats.rename(chats.customer, chats.known_id, " ")
    assert (automatic.title, automatic.version) == ("Complaint FO-1", version + 2)


def test_two_tabs_rename_at_the_same_time(chats: Chats) -> None:
    version = chats.row(chats.known_id).version
    rename = partial(chats.rename, chats.customer, chats.known_id, version=version)

    results = together(*[partial(rename, name) for name in ("A", "B")])

    assert sum(isinstance(one, StaleVersionError) for one in results) == 1
    assert chats.row(chats.known_id).version == version + 1


# --- Messages -------------------------------------------------------------------------------


def test_history_from_the_end_and_only_what_is_new(chats: Chats) -> None:
    conversation_id = chats.general()
    ids = chats.say(conversation_id, "1", "2", "3", "4", "5")
    read = partial(ListMessages(chats.uow).execute, chats.admin, conversation_id, limit=2)

    def texts(history: Any) -> list[str]:
        return [message.content for message in history.messages]

    last = read()
    middle = read(before_id=last.earlier_from)
    first = read(before_id=middle.earlier_from)
    assert [texts(page) for page in (last, middle, first)] == [["4", "5"], ["2", "3"], ["1"]]
    assert first.earlier_from is None

    newer = read(after_id=ids[1])
    assert (texts(newer), newer.has_newer, newer.earlier_from) == (["3", "4"], True, None)
    rest = read(after_id=newer.messages[-1].id)
    assert (texts(rest), rest.has_newer) == (["5"], False)
    assert texts(read(after_id=ids[4])) == []


def test_a_message_of_another_conversation_is_no_position(chats: Chats) -> None:
    conversation_id = chats.general()
    (foreign,) = chats.say(chats.general(), "Secret")
    read = partial(ListMessages(chats.uow).execute, chats.admin, conversation_id, limit=2)

    for use in (
        partial(read, before_id=foreign),
        partial(read, after_id=foreign),
        partial(read, after_id=uuid4()),
    ):
        with pytest.raises(NotFoundError):
            use()
    with pytest.raises(InvalidInputError):
        read(before_id=foreign, after_id=foreign)


# --- Over HTTP ------------------------------------------------------------------------------


def test_the_endpoints_work_together(http: Http, chats: Chats) -> None:
    body = {"scope": "complaint", "complaint_id": str(chats.complaint_id)}
    created = http(Role.ADMIN, "/conversations", body)
    found = http(Role.ADMIN, "/conversations", body)

    assert (created.status_code, found.status_code) == (201, 200)
    assert created.json() == found.json()
    conversation = created.json()
    assert (
        conversation.items()
        >= {
            "scope": "complaint",
            "purpose": "review",
            "area": "admin",
            "title": "Complaint FO-1",
            "status": "active",
            "linked_complaint_id": str(chats.complaint_id),
            "linked_complaint_reference": "FO-1",
            "linked_work_order_id": None,
            "last_message_preview": None,
            "version": 1,
            "allowed_actions": ["rename", "send_message"],
        }.items()
    )
    # The agent's own ID is never shown.
    assert not [name for name in conversation if "thread" in name]
    path = f"/conversations/{conversation['conversation_id']}"
    assert http(Role.ADMIN, path).json() == {
        **conversation,
        "newest_run": None,
        "pinned_cards": [],
    }

    rename = {"title": "Cellar", "expected_version": 1}
    renamed = http(Role.ADMIN, path, rename, method="PATCH")
    assert (renamed.status_code, renamed.json()["title"]) == (200, "Cellar")
    stale = http(Role.ADMIN, path, rename, method="PATCH")
    assert error_code(stale) == (409, "STALE_VERSION")
    assert stale.json()["error"]["details"]["current_version"] == 2

    http(Role.ADMIN, "/conversations", {"scope": "general"})
    first = http(Role.ADMIN, "/conversations?limit=1").json()
    second = http(Role.ADMIN, f"/conversations?limit=1&cursor={first['next_cursor']}").json()
    assert [first["items"][0]["title"], second["items"][0]["title"]] == ["New chat", "Cellar"]
    assert second["next_cursor"] is None
    assert len(http(Role.ADMIN, "/conversations?q=fo-1&area=admin").json()["items"]) == 1


def test_messages_over_http(http: Http, chats: Chats) -> None:
    ids = [chats.world.ids[Message], *chats.say(chats.known_id, "2", "3", start=2)]
    path = f"/conversations/{chats.known_id}/messages"

    last = http(Role.CUSTOMER, f"{path}?limit=2").json()
    first = http(Role.CUSTOMER, f"{path}?limit=2&cursor={last['next_cursor']}").json()
    newer = http(Role.CUSTOMER, f"{path}?after_message_id={ids[0]}&limit=1").json()

    assert [one["message_id"] for one in last["items"]] == [str(ids[1]), str(ids[2])]
    assert (
        first["items"][0].items()
        >= {
            "message_id": str(ids[0]),
            "type": "user",
            "content": "The pump stops after ten minutes.",
        }.items()
    )
    assert (first["next_cursor"], first["has_newer"]) == (None, False)
    assert ([one["content"] for one in newer["items"]], newer["has_newer"]) == (["2"], True)
    both = f"{path}?cursor={last['next_cursor']}&after_message_id={ids[0]}"
    assert error_code(http(Role.CUSTOMER, both))[0] == 422


def test_a_retry_opens_nothing_more(http: Http, chats: Chats) -> None:
    same = key()
    body = {"scope": "general"}
    first = http(Role.ADMIN, "/conversations", body, key=same)
    count = chats.count()

    again = http(Role.ADMIN, "/conversations", body, key=same)
    # One role only, so naming it asks for the same.
    named = http(Role.ADMIN, "/conversations", {**body, "area": "admin"}, key=same)

    for repeated in (again, named):
        assert (repeated.status_code, repeated.json()) == (201, first.json())
    assert chats.count() == count
    other = {"scope": "complaint", "complaint_id": str(chats.complaint_id)}
    reused = http(Role.ADMIN, "/conversations", other, key=same)
    assert error_code(reused) == (409, "IDEMPOTENCY_KEY_REUSED")
    missing = http(Role.ADMIN, "/conversations", body, headers={})
    assert missing.status_code == 422


def test_wrong_input_over_http(http: Http, chats: Chats) -> None:
    for body in (
        {},
        {"scope": "everything"},
        {"scope": "complaint", "complaint_id": "FO-1"},
        {"scope": "general", "area": "owner"},
        {"scope": "knowledge"},
    ):
        assert http(Role.ADMIN, "/conversations", body).status_code == 422, body
    # Fields that only the server decides.
    for extra in ("organization_id", "created_by_user_id", "role_context", "agent_thread_id"):
        sent = {"scope": "general", extra: str(uuid4())}
        assert http(Role.ADMIN, "/conversations", sent).status_code in (400, 422), extra

    path = f"/conversations/{chats.general()}"
    for wrong in (
        {"title": "A"},
        {"expected_version": 1},
        {"title": "A", "expected_version": 0},
        {"title": "x" * 101, "expected_version": 1},
    ):
        assert http(Role.ADMIN, path, wrong, method="PATCH").status_code == 422, wrong
    for query in ("limit=0", "limit=101", "area=owner", f"q={'x' * 500}"):
        assert http(Role.ADMIN, f"/conversations?{query}").status_code == 422, query
    assert http(Role.ADMIN, "/conversations?cursor=wrong").status_code in (400, 422)
    assert http(Role.ADMIN, "/conversations/not-an-id").status_code == 422


def test_everyone_else_gets_the_same_answer_as_for_a_missing_one(
    http: Http, chats: Chats, session_factory: Factory, org_b: World
) -> None:
    stranger, _ = _second_customer(session_factory, chats.world)
    path = f"/conversations/{chats.known_id}"
    others = [
        (http, Role.ADMIN),
        (http, Role.TECHNICIAN),
        (_as(http, Role.CUSTOMER, stranger), Role.CUSTOMER),
        (Http(http.app, org_b), Role.CUSTOMER),
        (Http(http.app, org_b), Role.ADMIN),
    ]

    for person, role in others:
        rename = {"title": "Mine", "expected_version": 1}
        for response in (
            person(role, path),
            person(role, f"{path}/messages"),
            person(role, path, rename, method="PATCH"),
        ):
            assert error_code(response) == (404, "NOT_FOUND")
        listed = person(role, "/conversations").json()["items"]
        assert str(chats.known_id) not in [one["conversation_id"] for one in listed]
    opened = http(Role.CUSTOMER, "/conversations", {"scope": "general"})
    assert error_code(opened) == (403, "PERMISSION_DENIED")


def test_leaving_the_account_or_the_organization_ends_access_at_once(
    http: Http, chats: Chats, session_factory: Factory
) -> None:
    general = f"/conversations/{chats.general()}"
    assert http(Role.ADMIN, general).status_code == 200
    assert http(Role.CUSTOMER, f"/conversations/{chats.known_id}").status_code == 200
    with session_factory.begin() as session:
        for model, user_id in (
            (CustomerAccountMember, chats.customer.user_id),
            (OrganizationMember, chats.admin.user_id),
        ):
            session.execute(
                update(model)
                .where(model.user_id == user_id)
                .values(status=MembershipStatus.INACTIVE)
            )

    assert http(Role.ADMIN, general).status_code == 403
    assert http(Role.CUSTOMER, f"/conversations/{chats.known_id}").status_code == 403


def test_a_person_with_two_roles_over_http(
    http: Http, chats: Chats, session_factory: Factory
) -> None:
    with session_factory.begin() as session:
        session.add(
            CustomerAccountMember(
                organization_id=chats.world.organization_id,
                customer_account_id=chats.world.ids[CustomerAccount],
                user_id=chats.admin.user_id,
                status=MembershipStatus.ACTIVE,
            )
        )
    body = {"scope": "complaint", "complaint_id": str(chats.complaint_id)}

    unclear = http(Role.ADMIN, "/conversations", body)
    by_role = [
        http(Role.ADMIN, "/conversations", {**body, "area": area}) for area in ("admin", "customer")
    ]

    assert unclear.status_code == 422
    assert [one.status_code for one in by_role] == [201, 201]
    assert [one.json()["purpose"] for one in by_role] == ["review", "support"]
    listed = call(
        http.app, chats.world.clerk[Role.ADMIN], "/api/v1/conversations?area=customer"
    ).json()["items"]
    assert [one["area"] for one in listed] == ["customer"]
