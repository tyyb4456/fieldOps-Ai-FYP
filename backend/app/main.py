"""FastAPI application factory."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.routing import APIRoute

from app.api import health
from app.api.auth import build_auth, build_identity_provider, build_session_verifier
from app.api.errors import register_error_handlers
from app.api.middleware.body_limit import BodyLimitMiddleware
from app.api.middleware.request_context import REQUEST_ID_HEADER, RequestContextMiddleware
from app.api.router import api_router
from app.config import Settings, get_settings
from app.infrastructure.database.engine import build_engine, build_session_factory
from app.infrastructure.observability.logging import configure_logging
from app.infrastructure.storage.local import LocalFileStorage


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    yield
    app.state.engine.dispose()


def _operation_id(route: APIRoute) -> str:
    """The name of the function. The typed client uses it, so it must not depend on the path."""
    return route.name


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(
        level=settings.log_level,
        env=settings.app_env.value,
        include_exception_messages=not settings.is_deployed,
    )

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
    app.state.engine = build_engine(settings)
    app.state.session_factory = build_session_factory(app.state.engine)
    app.state.storage = LocalFileStorage(settings.storage_folder)
    # Neither does this: Clerk is first contacted when a token arrives.
    app.state.auth = build_auth(
        build_session_verifier(settings),
        build_identity_provider(settings),
        app.state.session_factory,
    )

    # The last one added is the outermost: CORS headers must also reach error responses.
    app.add_middleware(BodyLimitMiddleware)
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_allowed_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[REQUEST_ID_HEADER],
    )

    register_error_handlers(app)
    app.include_router(health.router)
    app.include_router(api_router)
    return app


app = create_app()
