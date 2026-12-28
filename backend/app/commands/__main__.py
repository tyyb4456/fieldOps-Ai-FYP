"""Operator commands. They need access to the server, not a login (Doc 04 §12).

    uv run python -m app.commands create-organization --name "Acme Service" \
        --admin-name "Sara Khan" --admin-email sara@example.com
    uv run python -m app.commands send-invitation <invitation id>
    uv run python -m app.commands seed-demo
    uv run python -m app.commands dispatch-outbox --watch
    uv run python -m app.commands close-unconfirmed
    uv run python -m app.commands demo-lifecycle --pause
    uv run python -m app.commands setup-checkpointer      # after every alembic upgrade
    uv run python -m app.commands fetch-embedding-model   # 60 MB, once for each server
    uv run python -m app.commands prepare-knowledge       # after another EMBEDDER
    uv run python -m app.commands state                   # is everything alive? also: --json
    uv run python -m app.commands workflows status        # also: stalled, recover, retry-event
    uv run python -m app.commands backup --watch          # also: list, check, new-key
    uv run python -m app.commands restore newest          # also: finish, files
    uv run python -m app.commands check-files             # rows without files, and the other way
    uv run python -m app.commands migrate                 # on a server, instead of alembic
    uv run python -m app.commands retention show          # old data; also: list, on, off, approve
    uv run python -m app.commands erase find NAME         # on request; also: person, customer, list
"""

import argparse
import logging
import sys
import time
from collections.abc import Sequence
from typing import NoReturn
from uuid import UUID

from app.api.auth import build_identity_provider
from app.application.identity.ports import IdentityProvider
from app.application.knowledge.background import PrepareForNewModel
from app.application.knowledge.checks import CheckFailedError
from app.application.organizations.create import CreateOrganization
from app.application.setup.common import Change
from app.commands.backup import add_parsers as add_backup_parsers
from app.commands.backup import check_files, run_backup, run_restore
from app.commands.closing import close_unconfirmed
from app.commands.demo import DEMO_ORGANIZATION, seed_demo
from app.commands.demo_lifecycle import STORIES, play_stories
from app.commands.erase import add_parser as add_erase_parser
from app.commands.erase import run_erase
from app.commands.migrate import migrate
from app.commands.retention import add_parser as add_retention_parser
from app.commands.retention import run_retention
from app.commands.state import show_state
from app.commands.workflows import add_parser as add_workflows_parser
from app.commands.workflows import run_workflows
from app.common.exceptions import AppError, IdentityProviderRejectedError
from app.common.types import ActionSource
from app.config import Settings, get_settings
from app.infrastructure.checkpointing.factory import setup_checkpointer
from app.infrastructure.database.engine import build_engine, build_session_factory
from app.infrastructure.database.unit_of_work import unit_of_work_factory
from app.infrastructure.execution.retries import is_transient
from app.infrastructure.execution.signs import DISPATCHER, Signs
from app.infrastructure.knowledge.embedders import build_embedder
from app.infrastructure.knowledge.model_files import EMBEDDING, RERANKING
from app.infrastructure.observability.logging import configure_logging, log_crashes
from app.infrastructure.observability.outages import Outage
from app.infrastructure.outbox.dispatcher import OutboxDispatcher
from app.infrastructure.repositories.knowledge import SqlKnowledgeDirectory
from app.workers.celery_app import build_celery
from app.workers.jobs import Services
from app.workers.publisher import celery_handlers
from app.workers.workflow import WorkflowRuntime, direct_workflow_handlers

WATCH_SECONDS = 2

# Not ``__name__``: that is ``__main__`` here, and only names of the app are trusted in the log.
logger = logging.getLogger("app.commands")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.commands")
    commands = parser.add_subparsers(dest="command", required=True)

    create = commands.add_parser(
        "create-organization",
        help="create an organization and its first admin, and email the admin an invitation",
    )
    create.add_argument("--name", required=True, help="name of the organization")
    create.add_argument("--admin-name", required=True)
    create.add_argument("--admin-email", required=True)
    create.add_argument("--time-zone", default="UTC", help="for example Asia/Karachi")

    send = commands.add_parser(
        "send-invitation", help="send an invitation that failed, was interrupted, or has expired"
    )
    send.add_argument("invitation_id", type=UUID)

    commands.add_parser(
        "seed-demo",
        help="create or repair the demo organization (not in production; contacts nobody)",
    )

    dispatch = commands.add_parser(
        "dispatch-outbox",
        help="give saved events to their handlers and to the workers; several copies may run",
    )
    dispatch.add_argument(
        "--watch", action="store_true", help="keep running until Ctrl+C instead of once"
    )

    commands.add_parser(
        "close-unconfirmed",
        help="close complaints whose customer did not say in time whether it is fixed",
    )

    commands.add_parser(
        "setup-checkpointer",
        help="create or update the workflow's checkpoint tables; a deploy step after"
        " 'alembic upgrade head' (Doc 06 §8)",
    )

    commands.add_parser(
        "fetch-embedding-model",
        help="download the model of EMBEDDER=local, and check that it is the right file",
    )
    commands.add_parser(
        "prepare-knowledge",
        help="prepare published documents again whose text was embedded by another model",
    )

    demo = commands.add_parser(
        "demo-lifecycle",
        help="play complaints from start to end in the demo organization (not in production)",
    )
    demo.add_argument("--story", choices=list(STORIES), help="only this one; default: all")
    demo.add_argument(
        "--pause", action="store_true", help="wait for Enter before every step, to look around"
    )

    state = commands.add_parser(
        "state",
        help="how the background work is; ends with 0 (ok), 3 (warning) or 4 (critical)",
    )
    state.add_argument("--json", action="store_true", help="for programs")

    commands.add_parser(
        "migrate",
        help="change the database for this version of the app; needs a backup of the last hour",
    )

    add_backup_parsers(commands)
    add_workflows_parser(commands)
    add_retention_parser(commands)
    add_erase_parser(commands)
    return parser


def run(
    arguments: Sequence[str],
    *,
    settings: Settings | None = None,
    provider: IdentityProvider | None = None,
) -> int:
    """Returns the exit code."""
    options = _parser().parse_args(arguments)
    settings = settings or get_settings()
    # These are programs of the server. The others talk to the person who started them.
    is_program = options.command in ("dispatch-outbox", "backup") and options.watch
    configure_logging(
        level=settings.log_level if is_program else "WARNING",
        env=settings.app_env.value,
        include_exception_messages=settings.logs_error_texts,
    )
    if options.command == "state":
        return show_state(settings, for_programs=options.json)
    if options.command == "backup":
        return run_backup(options, settings)
    if options.command == "restore":
        return run_restore(options, settings)
    if options.command == "check-files":
        return check_files(settings, read_all=options.read_all)
    if options.command == "migrate":
        return migrate(settings)
    if options.command == "retention":
        return run_retention(options, settings)
    if options.command == "erase":
        return run_erase(options, settings)
    if options.command == "setup-checkpointer":
        return _setup_checkpointer(settings)
    if options.command == "fetch-embedding-model":
        return _fetch_embedding_model(settings)
    if options.command == "prepare-knowledge":
        return _prepare_knowledge(settings)
    if options.command == "seed-demo":
        return _seed_demo(settings)
    if options.command == "dispatch-outbox":
        return _dispatch_outbox(settings, watch=options.watch)
    if options.command == "close-unconfirmed":
        return _close_unconfirmed(settings)
    if options.command == "demo-lifecycle":
        return _demo_lifecycle(settings, options.story, pause=options.pause)
    if options.command == "workflows":
        return _workflows(settings, options)
    if provider is None:
        if settings.clerk_secret_key is None:
            print("CLERK_SECRET_KEY is not set. Nothing was changed.", file=sys.stderr)
            return 1
        provider = build_identity_provider(settings)

    engine = build_engine(settings)
    try:
        session_factory = build_session_factory(engine)
        open_unit_of_work = unit_of_work_factory(session_factory)

        if options.command == "create-organization":
            try:
                created = CreateOrganization(open_unit_of_work).execute(
                    name=options.name,
                    admin_name=options.admin_name,
                    admin_email=options.admin_email,
                    time_zone=options.time_zone,
                )
            except AppError as error:
                print(f"{error.message} Nothing was changed.", file=sys.stderr)
                return 1
            print(f"Organization created: {created.organization_id}")
            invitation_id = created.invitation_id
        else:
            invitation_id = options.invitation_id

        services = Services.build(settings, session_factory=session_factory, provider=provider)
        try:
            services.send_invitation(ActionSource.COMMAND).execute(invitation_id)
        except AppError as error:
            reason = (
                f"Clerk refused it: {error.details.get('error_class')}."
                if isinstance(error, IdentityProviderRejectedError)
                else error.message
            )
            print(
                f"The invitation was not sent. {reason}\n"
                f"Try again: python -m app.commands send-invitation {invitation_id}",
                file=sys.stderr,
            )
            return 1
        print(f"Invitation sent: {invitation_id}")
        return 0
    finally:
        engine.dispose()


def _seed_demo(settings: Settings) -> int:
    if settings.is_production:
        print("The demo data is not for production. Nothing was changed.", file=sys.stderr)
        return 1
    engine = build_engine(settings)
    try:
        seeded = seed_demo(build_session_factory(engine))
    except AppError as error:
        # Finished steps stay. Every step can be repeated.
        print(f"The demo data is not complete. {error.message}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    counts = ", ".join(f"{seeded.changes[change]} {change}" for change in Change)
    print(f"{DEMO_ORGANIZATION}: {seeded.organization_id}\n{counts}")
    return 0


def _fetch_embedding_model(settings: Settings) -> int:
    folder = settings.embedding_models_folder
    try:
        for model in (EMBEDDING, RERANKING):
            is_new = model.fetch(folder)
            print(f"{model.name} is {'now' if is_new else 'already'} in {folder}.")
    except (OSError, ValueError) as error:
        print(f"A model was not saved: {error}", file=sys.stderr)
        return 1
    return 0


def _prepare_knowledge(settings: Settings) -> int:
    try:
        model = build_embedder(settings).name
    except CheckFailedError:
        print("EMBEDDER is off. Nothing was changed.", file=sys.stderr)
        return 1
    engine = build_engine(settings)
    try:
        session_factory = build_session_factory(engine)
        asked = PrepareForNewModel(
            SqlKnowledgeDirectory(session_factory), unit_of_work_factory(session_factory)
        ).execute(model)
    finally:
        engine.dispose()
    print(f"{asked} documents will be prepared again for {model}.")
    return 0


def _close_unconfirmed(settings: Settings) -> int:
    engine = build_engine(settings)
    try:
        counts = close_unconfirmed(build_session_factory(engine))
    finally:
        engine.dispose()
    print(f"{counts.closed} closed, {counts.skipped} skipped, {counts.failed} failed")
    return 1 if counts.failed else 0


def _demo_lifecycle(settings: Settings, story: str | None, *, pause: bool) -> int:
    if settings.is_production:
        print("The demo is not for production. Nothing was changed.", file=sys.stderr)
        return 1
    engine = build_engine(settings)
    session_factory = build_session_factory(engine)
    runtime = WorkflowRuntime.build(settings, session_factory)
    try:
        play_stories(
            session_factory,
            list(STORIES) if story is None else [story],
            direct_workflow_handlers(runtime),
            before_step=(lambda: input("   Enter for the next step... ")) if pause else None,
        )
    except AppError as error:
        print(f"The demo stopped. {error.message}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nStopped. The complaint stays as it is.", file=sys.stderr)
        return 1
    finally:
        runtime.checkpoints.close()
        engine.dispose()
    return 0


def _workflows(settings: Settings, options: argparse.Namespace) -> int:
    engine = build_engine(settings)
    try:
        return run_workflows(options, build_session_factory(engine), settings)
    finally:
        engine.dispose()


def _setup_checkpointer(settings: Settings) -> int:
    """Doing it again changes nothing. The app itself never does it (ADR 0002)."""
    try:
        setup_checkpointer(settings)
    except Exception as error:  # The operator needs a clear line and an exit code.
        print(f"The checkpoint tables were not set up: {type(error).__name__}.", file=sys.stderr)
        return 1
    print("The checkpoint tables are ready.")
    return 0


def _dispatch_outbox(settings: Settings, *, watch: bool) -> int:
    engine = build_engine(settings)
    session_factory = build_session_factory(engine)
    dispatcher = OutboxDispatcher(session_factory, celery_handlers(build_celery(settings)))
    try:
        if watch:
            _dispatch_forever(dispatcher, Signs(session_factory))
        counts = dispatcher.run_once()
        print(
            f"{counts.dispatched} dispatched, {counts.to_retry} to retry, {counts.failed} failed,"
            f" {counts.postponed} postponed because Redis cannot be reached,"
            f" {dispatcher.waiting_without_handler()} waiting without a handler"
        )
        return 1 if counts.failed else 0
    except KeyboardInterrupt:
        return 0
    finally:
        engine.dispose()


def _dispatch_forever(dispatcher: OutboxDispatcher, signs: Signs) -> NoReturn:
    """Until Ctrl+C. A database that is away for some time does not end it (ADR 0016)."""
    database = Outage(
        logger, "the dispatcher cannot reach the database", "the dispatcher works again"
    )
    logger.info("the dispatcher has started")
    while True:
        try:
            counts = dispatcher.run_once()
        except Exception as error:
            if not is_transient(error):
                raise
            database.failed(error)
            time.sleep(WATCH_SECONDS)
            continue
        database.worked()
        signs.give(DISPATCHER)
        if not (counts.dispatched or counts.to_retry or counts.failed):
            time.sleep(WATCH_SECONDS)


if __name__ == "__main__":
    log_crashes()
    raise SystemExit(run(sys.argv[1:]))
