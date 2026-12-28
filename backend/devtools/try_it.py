"""The whole backend with demo people to choose from, instead of Clerk (ADR 0007, decision 13).

    uv run python -m devtools.try_it

It uses the database ``fieldops_demo`` on this computer, never the development database, and
creates and migrates it if necessary. The application is the real one and checks real signed
tokens. Only the key is made here, at every start. The stand-in workflow and the code of the
workers run too, without Celery, so a complaint moves on by itself. Nothing contacts Clerk or
sends an email: whoever you invite appears in the list of people who can sign in.

``--fresh`` is for the end-to-end tests: an empty database ``fieldops_e2e`` at every start.
"""

import argparse
import shutil
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import uvicorn
from alembic import command
from alembic.config import Config
from fastapi import APIRouter, FastAPI, HTTPException
from pydantic import BaseModel, SecretStr
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import Session, sessionmaker

from app.api.auth import build_auth
from app.application.identity.sign_in import roles_in
from app.application.organizations.create import CreateOrganization
from app.application.workflow_runs.actor import workflow_actor
from app.commands.demo import DEMO_EMAILS, seed_demo
from app.config import (
    BACKEND,
    AppEnv,
    ChatResponder,
    EmbedderChoice,
    MalwareScanner,
    Settings,
    get_settings,
)
from app.domain.organizations.enums import InvitationStatus, MembershipStatus, StaffRole, UserStatus
from app.infrastructure.checkpointing.factory import setup_checkpointer
from app.infrastructure.database.models import (
    CustomerAccount,
    CustomerAccountMember,
    Organization,
    OrganizationMember,
    User,
    UserInvitation,
)
from app.infrastructure.database.unit_of_work import SqlUnitOfWork, unit_of_work_factory
from app.infrastructure.outbox.dispatcher import OutboxDispatcher
from app.infrastructure.repositories.identity import SqlIdentityDirectory
from app.infrastructure.repositories.runs import SqlRunDirectory
from app.infrastructure.runs import RunPool
from app.main import create_app
from app.workers.jobs import REGULAR_JOBS, Services, direct_handlers
from app.workers.workflow import WorkflowRuntime, direct_workflow_handlers
from devtools.local_clerk import LocalClerk, local_id
from devtools.rehearsal import RehearsedResponder
from tests.clerk import FakeKeyServer, SigningKey, build_verifier, claims, key_server, sign

DEMO_DATABASE = "fieldops_demo"
# Dropped and created again by --fresh. No other database is ever dropped.
E2E_DATABASE = "fieldops_e2e"
# A folder for each database, next to the one of the development database.
STORAGE = BACKEND / "storage-local"
SECOND_ORGANIZATION = "FieldOps AI Demo Two"
# An admin and a customer in the demo organization, and an admin in the second one.
SEVERAL_ROLES = ("demo.maya@example.com", "Maya Lind")
NO_ROLE = ("demo.noah@example.com", "Noah Berg")
# More often than in production, where it is every hour.
REGULAR_JOBS_SECONDS = 60
PEOPLE = DEMO_EMAILS | {SEVERAL_ROLES[0], NO_ROLE[0]}


class LocalPerson(BaseModel):
    id: str
    name: str
    email: str
    about: str


class LocalToken(BaseModel):
    token: str


class TokenRequest(BaseModel):
    person_id: str


def demo_database_url(configured: str, *, fresh: bool = False) -> URL:
    """The server of the settings, but never their database, and only on this computer."""
    server = make_url(configured)
    if server.host not in ("localhost", "127.0.0.1", "::1"):
        raise SystemExit("This is only for a database on this computer. Nothing was changed.")
    return server.set(database=E2E_DATABASE if fresh else DEMO_DATABASE)


def prepare_database(url: URL) -> str:
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        if url.database == E2E_DATABASE:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{E2E_DATABASE}" WITH (FORCE)'))
        exists = connection.scalar(
            text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": url.database}
        )
        if not exists:
            connection.execute(text(f'CREATE DATABASE "{url.database}" TEMPLATE template0'))
    admin.dispose()

    database_url = url.render_as_string(hide_password=False)
    config = Config("alembic.ini")
    config.attributes["database_url"] = database_url
    command.upgrade(config, "head")
    # The deploy step after the migrations (Doc 06 §8).
    setup_checkpointer(
        Settings(app_env=AppEnv.DEVELOPMENT, database_url=SecretStr(database_url), _env_file=None)
    )
    return database_url


def prepare_people(session_factory: sessionmaker[Session]) -> None:
    """The demo people, one with several roles and organizations, and one with none."""
    organization_id = seed_demo(session_factory).organization_id
    with session_factory() as session:
        second = session.scalar(
            select(Organization.id).where(Organization.name == SECOND_ORGANIZATION)
        )
    if second is None:
        second = (
            CreateOrganization(unit_of_work_factory(session_factory))
            .execute(
                name=SECOND_ORGANIZATION, admin_email=SEVERAL_ROLES[0], admin_name=SEVERAL_ROLES[1]
            )
            .organization_id
        )

    with SqlUnitOfWork(session_factory, workflow_actor(second)) as uow:
        for member in uow.session.scalars(
            select(OrganizationMember).where(OrganizationMember.organization_id == second)
        ):
            member.status = MembershipStatus.ACTIVE
        for invitation in uow.session.scalars(
            select(UserInvitation).where(
                UserInvitation.organization_id == second,
                UserInvitation.status == InvitationStatus.PENDING_SEND,
            )
        ):
            invitation.status = InvitationStatus.REVOKED
        if not uow.session.scalar(select(User.id).where(User.email == NO_ROLE[0])):
            uow.session.add(User(email=NO_ROLE[0], display_name=NO_ROLE[1]))
            uow.session.flush()
        for person in uow.session.scalars(select(User).where(User.email.in_(PEOPLE))):
            person.status = UserStatus.ACTIVE
            person.clerk_user_id = local_id(person.email)
        uow.commit()

    with SqlUnitOfWork(session_factory, workflow_actor(organization_id)) as uow:
        maya = uow.session.scalars(select(User.id).where(User.email == SEVERAL_ROLES[0])).one()
        account = uow.session.scalars(
            select(CustomerAccount.id).where(
                CustomerAccount.organization_id == organization_id,
                CustomerAccount.account_ref == "DEMO-C1",
            )
        ).one()
        if not uow.session.scalar(
            select(OrganizationMember.id).where(
                OrganizationMember.organization_id == organization_id,
                OrganizationMember.user_id == maya,
            )
        ):
            active = MembershipStatus.ACTIVE
            uow.session.add(
                OrganizationMember(
                    organization_id=organization_id,
                    user_id=maya,
                    role=StaffRole.ADMIN,
                    status=active,
                )
            )
            uow.session.add(
                CustomerAccountMember(
                    organization_id=organization_id,
                    customer_account_id=account,
                    user_id=maya,
                    status=active,
                )
            )
        uow.commit()


@dataclass
class LocalSignIn:
    """Stands where Clerk's forms would be."""

    session_factory: sessionmaker[Session]
    key: SigningKey
    clerk: LocalClerk

    def people(self) -> list[LocalPerson]:
        directory = SqlIdentityDirectory(self.session_factory)
        shown = []
        for user in self.clerk.people():
            person = directory.find_person(local_id(user.email))
            about = "invited, has not signed in yet"
            if person is not None:
                roles = (
                    f"{', '.join(sorted(roles_in(membership)))} in {membership.organization_name}"
                    for membership in person.memberships
                )
                about = "; ".join(roles) or "no role"
            shown.append(
                LocalPerson(
                    id=local_id(user.email), name=user.display_name, email=user.email, about=about
                )
            )
        return sorted(shown, key=lambda person: (person.about, person.name))

    def token(self, request: TokenRequest) -> LocalToken:
        if request.person_id not in {local_id(user.email) for user in self.clerk.people()}:
            raise HTTPException(404)
        return LocalToken(token=sign(self.key, claims(request.person_id)))

    def router(self) -> APIRouter:
        router = APIRouter(prefix="/local-sign-in", include_in_schema=False)
        router.get("/people")(self.people)
        router.post("/token")(self.token)
        return router


def build_local_app(
    database_url: str,
    storage: Path,
    key: SigningKey,
    server: FakeKeyServer,
    *,
    xkiro_api_key: SecretStr | None = None,
    without_limits: bool = False,
) -> FastAPI:
    """With a key, the free models answer the customers. Otherwise the stand-in answers, and
    ``devtools.rehearsal`` says how to try the actions of the agent without a model."""
    settings = Settings(
        app_env=AppEnv.DEVELOPMENT,
        database_url=SecretStr(database_url),
        cors_allowed_origins=[],
        storage_folder=storage,
        # Documents can be tried on every computer, with made-up files.
        malware_scanner=MalwareScanner.FAKE,
        embedder=EmbedderChoice.FAKE,
        chat_responder=ChatResponder.AGENT if xkiro_api_key else ChatResponder.STAND_IN,
        xkiro_api_key=xkiro_api_key,
        _env_file=None,
    )
    if without_limits:
        # The end-to-end tests are quicker than any person.
        settings = settings.model_copy(
            update=dict.fromkeys(
                (
                    "requests_per_minute",
                    "searches_per_minute",
                    "complaints_per_hour",
                    "notes_per_hour",
                    "cancellations_per_hour",
                ),
                1_000_000,
            )
        )
    app = create_app(settings)
    factory = app.state.session_factory
    if xkiro_api_key is None:
        app.state.runs = RunPool(
            factory,
            RehearsedResponder(
                unit_of_work_factory(factory), SqlRunDirectory(factory), app.state.knowledge
            ),
        )
    clerk = LocalClerk(factory)
    app.state.auth = build_auth(build_verifier(server), clerk, factory)
    app.state.workers = Services.build(app.state.settings, session_factory=factory, provider=clerk)
    app.include_router(LocalSignIn(factory, key, clerk).router())
    return app


def _run_workers(services: Services, settings: Settings, stop: threading.Event) -> None:
    """What the dispatcher, the workers, and beat do in production. The lifecycle graph runs
    here too, with its checkpoints in the demo database."""
    factory = services.session_factory
    workflows = WorkflowRuntime.build(settings, factory)
    dispatcher = OutboxDispatcher(
        factory, direct_workflow_handlers(workflows) | direct_handlers(services)
    )
    regular_jobs_at = time.monotonic()
    try:
        while not stop.wait(0.5):
            dispatcher.run_once()
            if time.monotonic() >= regular_jobs_at:
                for job in REGULAR_JOBS:
                    job.run(services)
                regular_jobs_at = time.monotonic() + REGULAR_JOBS_SECONDS
    finally:
        workflows.checkpoints.close()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m devtools.try_it")
    parser.add_argument("--fresh", action="store_true", help="for the end-to-end tests")
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument(
        "--agent",
        action="store_true",
        help="free models of xKiro answer the customers (XKIRO_API_KEY). Write only made-up text",
    )
    options = parser.parse_args()
    settings = get_settings()
    if settings.is_deployed:
        raise SystemExit("This is not for staging or production. Nothing was changed.")
    if options.agent and settings.xkiro_api_key is None:
        raise SystemExit("XKIRO_API_KEY is not set in backend/.env. Nothing was changed.")

    url = demo_database_url(settings.database_url.get_secret_value(), fresh=options.fresh)
    database_url = prepare_database(url)
    storage = STORAGE / str(url.database)
    if options.fresh:
        # Its database is new too, so nothing points to these files.
        shutil.rmtree(storage, ignore_errors=True)
    key = SigningKey.new()
    with key_server(key) as server:
        app = build_local_app(
            database_url,
            storage,
            key,
            server,
            xkiro_api_key=settings.xkiro_api_key if options.agent else None,
            without_limits=options.fresh,
        )
        prepare_people(app.state.session_factory)
        stop = threading.Event()
        worker = threading.Thread(
            target=_run_workers, args=(app.state.workers, app.state.settings, stop)
        )
        worker.start()
        print(f"Database: {url.database}. Now start the web app: npm run dev:local")
        try:
            # Only this computer can reach it.
            uvicorn.run(app, host="127.0.0.1", port=options.port, log_level="warning")
        finally:
            stop.set()
            worker.join()


if __name__ == "__main__":
    main()
