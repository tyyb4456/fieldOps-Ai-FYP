"""For unit tests of what happens after the sign-in, but before the database is asked."""

from dataclasses import replace

from fastapi import FastAPI
from pydantic import SecretStr

from app.application.identity.ports import VerifiedSession
from app.config import AppEnv, Settings
from app.main import create_app


class _Everybody:
    def verify(self, token: str) -> VerifiedSession:
        return VerifiedSession(clerk_user_id=token)


SIGNED_IN = {"Authorization": "Bearer somebody"}


def app_for_everybody() -> FastAPI:
    """Each token is good. Nobody listens at this address of Redis, so there are no limits."""
    app = create_app(
        Settings(app_env=AppEnv.TEST, redis_url=SecretStr("redis://localhost:1/0"), _env_file=None)
    )
    app.state.auth = replace(app.state.auth, session_verifier=_Everybody())
    return app
