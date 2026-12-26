"""The agent with a model that follows a script: no key, no network, no database."""

import json
import logging
import threading
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, cast
from uuid import uuid4

import httpx2
import openai
import pytest
from langchain_core.callbacks import CallbackManager
from langchain_core.messages import SystemMessage, ToolMessage
from langchain_openai import ChatOpenAI
from pydantic import Field, SecretStr

from app.ai.agents.customer import CUSTOMER
from app.ai.agents.factory import FAILED_TRIES, MODEL_CALLS, TOOL_CALLS, AgentProfile
from app.ai.context import AnswerContext
from app.ai.ports import ChatModels, TokenLimits
from app.ai.services.responder import AgentResponder
from app.ai.services.spoken import SpokenText
from app.ai.tools.base import AgentTool, Arguments
from app.application.context import ActorContext
from app.application.conversations.ports import ConversationRecord
from app.application.conversations.run_ports import (
    AnswerError,
    ModelCalled,
    Output,
    Question,
    TextPiece,
    TokensToday,
    ToolEnded,
    ToolStarted,
)
from app.application.permissions import permissions_for
from app.common.exceptions import NotFoundError
from app.common.types import ActionSource, ActorType
from app.config import ChatResponder, LlmProvider, Settings
from app.domain.conversations.enums import (
    ConversationScope,
    ConversationStatus,
    RunError,
    ToolStatus,
)
from app.domain.organizations.enums import Role
from app.infrastructure.llm.models import build_chat_models, is_unavailable
from app.infrastructure.llm.xkiro import ERROR_AS_ANSWER, unwrapped
from app.infrastructure.observability.logging import configure_logging
from app.infrastructure.observability.tracing import turn_tracing_off
from devtools.fake_model import Call, FakeChatModel, Piece

ACTOR = ActorContext(
    actor_type=ActorType.USER,
    organization_id=uuid4(),
    source=ActionSource.AGENT_TOOL,
    user_id=uuid4(),
    roles=frozenset({Role.CUSTOMER}),
    permissions=permissions_for([Role.CUSTOMER]),
)
REQUEST = httpx2.Request("POST", "https://model.example.test/v1")


def provider_error(status: int) -> openai.APIStatusError:
    kind = {400: openai.BadRequestError, 401: openai.AuthenticationError}.get(
        status, openai.RateLimitError
    )
    return kind("secret request text", response=httpx2.Response(status, request=REQUEST), body=None)


class Look(Arguments):
    what: str = Field(max_length=5)


def _look(context: AnswerContext, wanted: Look) -> Mapping[str, object]:
    if wanted.what == "none":
        raise NotFoundError()
    if wanted.what == "bug":
        raise KeyError("a secret of the database")
    return {"seen": wanted.what, "by": str(context.question.actor.user_id)}


LOOK: AgentTool[Any] = AgentTool(name="look", description="Looks.", arguments=Look, run=_look)
PROFILE = AgentProfile(role=Role.CUSTOMER, prompt="Be kind.", prompt_version="t-1", tools=(LOOK,))


class Directory:
    """The part of ``RunDirectory`` that the responder needs."""

    def __init__(self, person: int = 0, everybody: int = 0) -> None:
        self.used = TokensToday(person=person, everybody=everybody)

    def tokens_today(self, _user_id: object) -> TokensToday:
        return self.used


class Agent:
    def __init__(self, *turns: Sequence[Piece], reserve: FakeChatModel | None = None) -> None:
        self.model = FakeChatModel(turns=list(turns))
        self.reserve = reserve
        self.directory = Directory()
        self.now = 0.0
        self.repair: Callable[[Mapping[str, object]], dict[str, object]] = dict
        self.error_as_answer: str | None = None

    def responder(self, profile: AgentProfile = PROFILE) -> AgentResponder:
        return AgentResponder(
            cast("Any", None),
            cast("Any", self.directory),
            ChatModels(
                main=self.model,
                reserve=self.reserve,
                is_unavailable=is_unavailable,
                repair=self.repair,
                error_as_answer=self.error_as_answer,
            ),
            [profile],
            TokenLimits(per_day=1000, per_person_per_day=500),
            clock=lambda: self.now,
        )

    def answer(self, text: str = "Hello?") -> Generator[Output]:
        return self.responder().answer(question(text))


def question(text: str = "Hello?") -> Question:
    return Question(
        actor=ACTOR,
        conversation=ConversationRecord(
            id=uuid4(),
            scope=ConversationScope.GENERAL,
            purpose=None,
            role=Role.CUSTOMER,
            own_title=None,
            status=ConversationStatus.ACTIVE,
            complaint_id=None,
            complaint_reference=None,
            work_order_id=None,
            work_order_reference=None,
            asset_id=None,
            last_activity_at=datetime.now(UTC),
            created_at=datetime.now(UTC),
            version=1,
            first_message=None,
            last_message=None,
            writable=True,
        ),
        text=text,
        run_id=uuid4(),
        message_id=uuid4(),
    )


def said(outputs: Sequence[Output]) -> str:
    return "".join(one.text for one in outputs if isinstance(one, TextPiece))


def ended(outputs: Sequence[Output]) -> list[tuple[ToolStatus, str | None]]:
    return [(one.status, one.error_code) for one in outputs if isinstance(one, ToolEnded)]


def result(agent: Agent) -> Any:
    """What the model was told about its last tool call."""
    last = agent.model.heard[-1][-1]
    assert isinstance(last, ToolMessage)
    return json.loads(last.text)


# --- Answers --------------------------------------------------------------------------------


def test_the_answer_comes_in_pieces() -> None:
    agent = Agent(["Good morning to you."])
    outputs = list(agent.answer("Hi"))

    pieces = [one.text for one in outputs if isinstance(one, TextPiece)]
    assert pieces == ["Good", " morning", " to", " you."]
    assert outputs[-1] == ModelCalled(
        model="fake", prompt_version="t-1", input_tokens=100, output_tokens=10
    )
    (heard,) = agent.model.heard
    assert isinstance(heard[0], SystemMessage)
    assert [message.text for message in heard] == ["Be kind.", "Hi"]
    assert agent.model.offered == ["look"]


def test_only_one_empty_line_between_two_paragraphs() -> None:
    agent = Agent(["One moment.\n\n", Call("look", '{"what": "x"}')], ["Found it."])
    assert said(list(agent.answer())) == "One moment.\n\nFound it."


def test_it_looks_something_up_and_then_goes_on() -> None:
    agent = Agent(["One moment.", Call("look", '{"what": "x"}')], ["Found it."])
    outputs = list(agent.answer())

    # What it says before and after a tool are two paragraphs.
    assert said(outputs) == "One moment.\n\nFound it."
    started = [one for one in outputs if isinstance(one, ToolStarted)]
    assert [(one.name, one.arguments) for one in started] == [("look", {"what": "x"})]
    assert ended(outputs) == [(ToolStatus.SUCCEEDED, None)]
    assert len([one for one in outputs if isinstance(one, ModelCalled)]) == 2
    # The person comes from the trusted context, and the model did not name anybody.
    assert result(agent) == {"seen": "x", "by": str(ACTOR.user_id)}


def test_arguments_are_repaired_before_anybody_sees_them() -> None:
    agent = Agent([Call("look", '{"what": "<x#74caaf4e>"}')], ["Found it."])
    agent.repair = unwrapped
    outputs = list(agent.answer())

    assert [one.arguments for one in outputs if isinstance(one, ToolStarted)] == [{"what": "x"}]
    assert result(agent)["seen"] == "x"
    # The model also sees its own call without them, so it does not copy them.
    assert "74caaf4e" not in str(agent.model.heard[-1])


@pytest.mark.parametrize(
    ("sent", "repaired"),
    [
        (
            {"a": "<E07#74caaf4e>", "b": "<two\nlines <3#74caaf4e>", "c": True, "d": None},
            {"a": "E07", "b": "two\nlines <3", "c": True, "d": None},
        ),
        ({"a": "<#74caaf4e>", "b": ""}, {"a": "", "b": ""}),
        # The second form, seen later on the same day.
        (
            {"a": "FO-2<value#92cd1fcb>", "b": "Building C,\nbelow.<value#92cd1fcb>"},
            {"a": "FO-2", "b": "Building C,\nbelow."},
        ),
        ({"a": "FO-2<value#92cd1fcb>", "b": "x"}, None),
        # And the third.
        ({"a": "FO-1<c5d8d3cc>", "b": "It drips.<c5d8d3cc>"}, {"a": "FO-1", "b": "It drips."}),
        # Not all of them, or not the same: then it is what somebody has written.
        ({"a": "<E07#74caaf4e>", "b": "x"}, None),
        ({"a": "<E07#74caaf4e>", "b": "<x#31ec9567>"}, None),
        ({"a": "<E07#12>"}, None),
        ({"a": "E07 <x#74caaf4e>"}, None),
        ({"a": 1}, None),
        ({}, None),
    ],
)
def test_only_the_marks_of_xkiro_are_taken_off(
    sent: dict[str, object], repaired: dict[str, object] | None
) -> None:
    assert unwrapped(sent) == (sent if repaired is None else repaired)


def test_only_xkiro_is_repaired() -> None:
    for provider, is_repaired in ((LlmProvider.XKIRO, True), (LlmProvider.OPENAI, False)):
        models = build_chat_models(
            Settings(
                _env_file=None,
                llm_provider=provider,
                llm_model="qwen/qwen3.7-max:free" if is_repaired else "some-model",
                xkiro_api_key=SecretStr("k"),
                openai_api_key=SecretStr("k"),
            )
        )
        assert models is not None
        assert (models.repair({"a": "<x#74caaf4e>"}) == {"a": "x"}) is is_repaired
        assert (models.error_as_answer is not None) is is_repaired


@pytest.mark.parametrize(
    ("arguments", "code"),
    [
        ('{"what": "none"}', "NOT_FOUND"),
        ('{"what": "bug"}', "INTERNAL_ERROR"),
        ('{"what": "far too long"}', "INVALID_ARGUMENTS"),
        ("{}", "INVALID_ARGUMENTS"),
        # Rights and organizations are no arguments, so nobody can talk the model into them.
        ('{"what": "x", "organization_id": "other"}', "INVALID_ARGUMENTS"),
        ('{"what": "x", "role": "admin"}', "INVALID_ARGUMENTS"),
    ],
)
def test_the_model_learns_that_a_tool_did_not_work(arguments: str, code: str) -> None:
    agent = Agent([Call("look", arguments)], ["Sorry."])
    outputs = list(agent.answer())

    assert said(outputs) == "Sorry."
    assert ended(outputs) == [(ToolStatus.FAILED, code)]
    assert result(agent)["error"] == code
    assert "secret" not in json.dumps(result(agent))


def test_the_model_learns_which_argument_is_wrong() -> None:
    agent = Agent([Call("look", '{"what": "far too long", "role": "secret"}')], ["Sorry."])
    list(agent.answer())
    told = result(agent)["message"]
    assert "what: String should have at most 5 characters" in told
    assert "role: Extra inputs are not permitted" in told
    # Only the name of it, and never what was sent.
    assert "far too long" not in told
    assert "secret" not in told


def test_arguments_that_do_not_fit_are_not_saved() -> None:
    outputs = list(Agent([Call("look", '{"password": "x"}')], ["Sorry."]).answer())
    assert [one.arguments for one in outputs if isinstance(one, ToolStarted)] == [{}]


def test_a_tool_that_does_not_exist() -> None:
    agent = Agent([Call("approve_complaint", '{"id": 1}')], ["I cannot do that."])
    outputs = list(agent.answer())

    assert result(agent)["error"] == "UNKNOWN_TOOL"
    # The name comes from the model, so the person does not see it and it is not saved.
    assert not [one for one in outputs if isinstance(one, ToolStarted | ToolEnded)]


# --- Limits ---------------------------------------------------------------------------------


def test_an_agent_that_never_stops_is_stopped() -> None:
    agent = Agent(*[[Call("look", '{"what": "x"}')] for _ in range(MODEL_CALLS + 5)])
    with pytest.raises(Exception, match="limit"):
        list(agent.answer())
    assert len(agent.model.heard) == MODEL_CALLS


def test_too_many_tools_at_once() -> None:
    agent = Agent([Call("look", '{"what": "x"}')] * (TOOL_CALLS + 2), ["Done."])
    outputs = list(agent.answer())

    codes = [code for _, code in ended(outputs)]
    assert sorted(codes, key=str) == [None] * TOOL_CALLS + ["TOO_MANY_TOOL_CALLS"] * 2


@pytest.mark.parametrize("used", [Directory(person=500, everybody=500), Directory(0, 1000)])
def test_the_limit_for_one_day(used: Directory) -> None:
    agent = Agent(["Hi"])
    agent.directory = used
    with pytest.raises(AnswerError) as refused:
        list(agent.answer())
    assert refused.value.error is RunError.ASSISTANT_UNAVAILABLE
    assert agent.model.heard == []


def test_an_answer_that_takes_too_long() -> None:
    """Also when the model sends pieces without any text, because it thinks."""
    agent = Agent([])

    def late() -> None:
        agent.now = 121.0

    agent.model.turns = [[late, "Too late"]]
    with pytest.raises(AnswerError) as refused:
        list(agent.answer())
    assert refused.value.error is RunError.ANSWER_TOO_LONG


@pytest.mark.parametrize("reason", ["length", "content_filter", "error"])
def test_an_answer_that_is_cut_off_is_not_whole(reason: str) -> None:
    agent = Agent(["It begins"])
    agent.model.finish_reason = reason
    with pytest.raises(AnswerError):
        list(agent.answer())


WRONG = Call("look", '{"what": "far too long"}')


def test_the_same_mistake_is_not_repeated_until_the_limit() -> None:
    """After two tries the model may use no tool, and is told to say that it did not work."""
    agent = Agent([WRONG], [WRONG], ["That did not work. Please use the form."])
    outputs = list(agent.answer())

    assert said(outputs) == "That did not work. Please use the form."
    assert agent.model.choices == [None, None, "none"]
    assert len(agent.model.heard) == FAILED_TRIES + 1 < MODEL_CALLS
    first, second = [
        json.loads(one.text) for one in agent.model.heard[-1] if isinstance(one, ToolMessage)
    ]
    assert "use the tool again" in first["message"]
    assert "what_to_do_now" not in first
    assert "use the tool again" not in second["message"]
    assert "the form instead" in second["what_to_do_now"]


def test_a_model_that_does_not_listen_is_stopped() -> None:
    agent = Agent(*[[WRONG]] * MODEL_CALLS)
    outputs: list[Output] = []
    with pytest.raises(AnswerError) as refused:
        for output in agent.answer():
            outputs.append(output)
    assert refused.value.error is RunError.ANSWER_FAILED
    assert len(agent.model.heard) == FAILED_TRIES + 1
    # Every call is counted, also the last one, and that one was not carried out.
    assert len([one for one in outputs if isinstance(one, ModelCalled)]) == FAILED_TRIES + 1
    assert len(ended(outputs)) == FAILED_TRIES


def test_several_mistakes_at_once_count_as_one_try() -> None:
    good = Call("look", '{"what": "x"}')
    agent = Agent([WRONG, WRONG, good], [good], [good], ["Found it."])
    assert said(list(agent.answer())) == "Found it."
    assert agent.model.choices == [None] * 4


def test_the_model_stops_when_nobody_needs_the_answer() -> None:
    went_on = threading.Event()
    agent = Agent(["One", lambda: threading.Event().wait(0.2), "two", went_on.set])
    with closing(agent.answer()) as outputs:
        assert next(outputs) == TextPiece("One")
    assert not went_on.wait(0.5)


# --- The provider ---------------------------------------------------------------------------

# Exactly what xKiro has sent on 2026-12-17.
XKIRO_ERROR = (
    '\n\n\u26a0\ufe0f Could not execute tool(s): "description": expected array, got string'
    " (not valid JSON)"
)


@pytest.mark.parametrize("before", ["", "One moment."])
def test_an_error_of_the_provider_is_no_answer(before: str) -> None:
    agent = Agent([*([before] if before else []), XKIRO_ERROR])
    agent.error_as_answer = ERROR_AS_ANSWER
    outputs: list[Output] = []
    with pytest.raises(AnswerError) as refused:
        for output in agent.answer():
            outputs.append(output)
    assert refused.value.error is RunError.ANSWER_FAILED
    assert said(outputs) == before
    # It has cost tokens, so it is counted.
    assert isinstance(outputs[-1], ModelCalled)


@pytest.mark.parametrize("size", [1, 3, 1000])
@pytest.mark.parametrize(
    ("text", "shown"),
    [
        (XKIRO_ERROR, ""),
        (ERROR_AS_ANSWER, ""),
        ("Hi.\n" + XKIRO_ERROR + "\nMore.", "Hi."),
        # Only at the beginning of a line, and only the whole sign.
        ("I could not execute tool(s): sorry", None),
        ("Could not find it.\n\n- One\n- Could be two\n", None),
        ("\u062c\u06cc \u06c1\u0627\u06ba\u06d4\n\u26a0\ufe0f \u0628\u0627\u06c1\u0631", None),
        ("Could not", None),
        ("", None),
    ],
)
def test_only_the_error_is_held_back(text: str, shown: str | None, size: int) -> None:
    spoken = SpokenText(ERROR_AS_ANSWER)
    pieces = [spoken.add(text[at : at + size]) for at in range(0, len(text), size)]
    assert "".join([*pieces, spoken.rest()]) == (text if shown is None else shown)
    assert spoken.is_error is (shown is not None)


def test_other_text_is_not_held_back() -> None:
    spoken = SpokenText(ERROR_AS_ANSWER)
    assert [spoken.add(one) for one in ("Yes", " and", " no.", "\n", "So")] == [
        "Yes", " and", " no.", "", "\nSo"
    ]  # fmt: skip


@pytest.mark.parametrize(
    "error",
    [
        provider_error(401),
        provider_error(429),
        openai.APITimeoutError(request=REQUEST),
        httpx2.ReadError("gone"),
    ],
)
def test_the_reserve_takes_over(error: Exception, caplog: pytest.LogCaptureFixture) -> None:
    agent = Agent([error], reserve=FakeChatModel(turns=[["Here I am."]], model_name="spare"))
    outputs = list(agent.answer())

    assert said(outputs) == "Here I am."
    assert [one.model for one in outputs if isinstance(one, ModelCalled)] == ["spare"]
    assert "a model is not available" in caplog.text
    assert "secret request text" not in caplog.text


def test_nobody_is_there() -> None:
    reserve = FakeChatModel(turns=[[provider_error(429)]])
    for one in (None, reserve):
        with pytest.raises(AnswerError) as refused:
            list(Agent([provider_error(401)], reserve=one).answer())
        assert refused.value.error is RunError.ASSISTANT_UNAVAILABLE


def test_no_second_beginning_after_the_first_words() -> None:
    reserve = FakeChatModel(turns=[["Other words"]])
    agent = Agent(["It is", httpx2.ReadError("gone")], reserve=reserve)
    outputs: list[Output] = []
    with pytest.raises(AnswerError):
        for output in agent.answer():
            outputs.append(output)
    assert said(outputs) == "It is"
    assert reserve.heard == []


def test_our_own_fault_is_not_hidden_by_the_reserve() -> None:
    reserve = FakeChatModel(turns=[["Hello"]])
    with pytest.raises(openai.BadRequestError):
        list(Agent([provider_error(400)], reserve=reserve).answer())
    assert reserve.heard == []


# --- What is built --------------------------------------------------------------------------


def test_the_customer_agent_has_only_its_tools() -> None:
    agent = Agent(["Hi"])
    # The first look needs a database. It is in ``test_agent_context.py``.
    responder = agent.responder(replace(CUSTOMER, first_look=lambda _: ()))
    list(responder.answer(question()))

    assert responder.roles == {Role.CUSTOMER}
    assert agent.model.offered == [
        "get_my_complaints",
        "get_complaint_status",
        "get_complaint_details",
        "get_open_information_requests",
        "get_customer_assets",
        "check_similar_complaints",
        "search_customer_knowledge",
        "create_complaint",
        "cancel_complaint",
        "reopen_complaint",
        "submit_requested_information",
        "add_complaint_note",
    ]
    for tool in CUSTOMER.tools:
        fields = set(tool.arguments.model_fields)
        assert not {"user_id", "organization_id", "role", "customer_account_id"} & fields


def test_the_provider_is_only_a_setting() -> None:
    def built(**values: Any) -> Any:
        return build_chat_models(
            Settings(_env_file=None, chat_responder=ChatResponder.AGENT, **values)
        )

    free = built(xkiro_api_key="made-up")
    assert (free.main.model_name, free.main.openai_api_base) == (
        "qwen/qwen3.7-max:free",
        "https://api.xkiro.com/v1",
    )
    assert free.reserve.model_name == "meta/muse-ember-1.1:free"
    assert (free.main.max_retries, free.main.reasoning_effort) == (0, "none")

    paid = built(llm_provider=LlmProvider.OPENAI, llm_model="some-model", openai_api_key="made-up")
    assert (paid.main.model_name, paid.main.openai_api_base) == (
        "some-model",
        "https://api.openai.com/v1",
    )
    assert (paid.reserve, paid.main.max_retries) == (None, 1)
    assert "made-up" not in repr(free) + repr(paid)
    # The key of another provider is no key.
    assert built(openai_api_key="made-up") is None


def test_what_a_customer_writes_is_not_logged(capsys: pytest.CaptureFixture[str]) -> None:
    """Not even with LOG_LEVEL=DEBUG. The request goes to a port where nobody is."""
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    configure_logging(level="DEBUG", env="test", include_exception_messages=True)
    try:
        agent = Agent()
        nobody = ChatOpenAI(
            model="m", base_url="http://127.0.0.1:9/v1", api_key=SecretStr("made-up"), max_retries=0
        )
        agent.model = cast("Any", nobody)
        with pytest.raises(AnswerError):
            list(agent.answer("My secret address"))
    finally:
        root.handlers[:] = handlers
        root.setLevel(level)
    logged = capsys.readouterr().out
    assert "a model is not available" in logged
    assert "My secret address" not in logged
    assert "made-up" not in logged


def test_nothing_is_traced_whatever_the_environment_says(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2"):
        monkeypatch.setenv(name, "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "made-up")
    monkeypatch.setenv("LANGSMITH_ENDPOINT", "http://127.0.0.1:9")
    turn_tracing_off()
    tracers: list[str] = []

    def look() -> None:
        tracers.extend(type(one).__name__ for one in CallbackManager.configure().handlers)

    list(Agent([look, "Hi"]).answer())
    assert [name for name in tracers if "Tracer" in name] == []
