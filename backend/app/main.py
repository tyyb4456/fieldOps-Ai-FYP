"""FastAPI application factory."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.routing import APIRoute
from sqlalchemy.orm import Session, sessionmaker

from app.ai.ports import TokenLimits
from app.ai.services.responder import AgentResponder
from app.ai.switches import Switches
from app.api import health
from app.api.auth import build_auth, build_identity_provider, build_session_verifier
from app.api.errors import register_error_handlers
from app.api.middleware.body_limit import BodyLimitMiddleware
from app.api.middleware.request_context import REQUEST_ID_HEADER, RequestContextMiddleware
from app.api.middleware.waiting_line import WaitingLineMiddleware
from app.api.router import api_router
from app.application.conversations.run_ports import Responder
from app.application.conversations.stand_in import StandInResponder
from app.application.knowledge.retrieval import KnowledgeRetrieval
from app.application.knowledge.search import KnowledgeSearch
from app.application.limits import Limits
from app.config import ChatResponder, Settings, get_settings
from app.infrastructure.database.engine import build_engine, build_session_factory
from app.infrastructure.database.unit_of_work import unit_of_work_factory
from app.infrastructure.knowledge.embedders import build_embedder
from app.infrastructure.knowledge.rerankers import build_reranker
from app.infrastructure.limits import build_limits
from app.infrastructure.llm.models import build_chat_models
from app.infrastructure.observability.api_minutes import CountWriter, RequestCounts
from app.infrastructure.observability.logging import configure_logging, log_crashes
from app.infrastructure.observability.tracing import turn_tracing_off
from app.infrastructure.repositories.runs import SqlRunDirectory
from app.infrastructure.runs import RunPool
from app.infrastructure.storage.local import LocalFileStorage
from app.workers.watched import expected_work

logger = logging.getLogger(__name__)


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    stop_logging_crashes = log_crashes()
    app.state.runs.start()
    writer = CountWriter(app.state.settings, app.state.counts)
    writer.start()
    yield
    writer.stop()
    stop_logging_crashes()
    app.state.runs.stop()
    app.state.limits.close()
    app.state.engine.dispose()


def _build_responder(
    settings: Settings,
    session_factory: sessionmaker[Session],
    knowledge: KnowledgeRetrieval,
    limits: Limits,
) -> Responder | None:
    # Also when nobody answers: a wrong name should not wait until the chat is switched on.
    profiles = Switches(settings.agents_off, settings.tools_off).profiles()
    if settings.chat_responder is ChatResponder.OFF:
        return None
    open_unit_of_work = unit_of_work_factory(session_factory, limits)
    if settings.chat_responder is ChatResponder.STAND_IN:
        return StandInResponder(open_unit_of_work)
    models = build_chat_models(settings)
    if models is None:
        logger.warning("the chat is off, because there is no key for the model")
        return None
    return AgentResponder(
        open_unit_of_work,
        SqlRunDirectory(session_factory),
        models,
        profiles,
        TokenLimits(
            per_day=settings.llm_tokens_per_day,
            per_person_per_day=settings.llm_tokens_per_person_per_day,
        ),
        knowledge=knowledge,
    )


def _operation_id(route: APIRoute) -> str:
    """The name of the function. The typed client uses it, so it must not depend on the path."""
    return route.name


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(
        level=settings.log_level,
        env=settings.app_env.value,
        include_exception_messages=settings.logs_error_texts,
    )
    turn_tracing_off()

    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/openapi.json",
        lifespan=_lifespan,
        generate_unique_id_function=_operation_id,
    )

    # Creating the engine opens no connection, so the app starts without a database.
    app.state.settings = settings
    app.state.known_people = {}
    app.state.counts = RequestCounts()
    app.state.background = health.background_check(settings, expected_work())
    app.state.health_threads = health.health_threads()
    app.state.engine = build_engine(settings)
    app.state.session_factory = build_session_factory(app.state.engine)
    # Neither does this open one, and without Redis there are no limits.
    app.state.limits = build_limits(settings)
    app.state.storage = LocalFileStorage(settings.storage_folder)
    # The model for the questions is loaded at the first search, and not here.
    app.state.knowledge = KnowledgeSearch(
        unit_of_work_factory(app.state.session_factory),
        build_embedder(settings),
        build_reranker(settings),
        limits=app.state.limits,
    )
    app.state.runs = RunPool(
        app.state.session_factory,
        _build_responder(
            settings, app.state.session_factory, app.state.knowledge, app.state.limits
        ),
    )
    # Neither does this: Clerk is first contacted when a token arrives.
    app.state.auth = build_auth(
        build_session_verifier(settings),
        build_identity_provider(settings),
        app.state.session_factory,
    )

    # The last one added is the outermost: CORS headers must also reach error responses.
    app.add_middleware(BodyLimitMiddleware)
    app.add_middleware(WaitingLineMiddleware, at_once=settings.requests_at_once)
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_allowed_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[REQUEST_ID_HEADER, "Retry-After"],
    )

    register_error_handlers(app)
    app.include_router(health.router)
    app.include_router(api_router)
    return app


app = create_app()
