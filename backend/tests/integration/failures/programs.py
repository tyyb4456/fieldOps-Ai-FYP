"""The API of the failure tests, as a program of its own.

    python -m tests.integration.failures.programs PORT

The real application with the settings of the environment. Only Clerk is a stand-in: the keys come
from the test (``HOUSE_KEYS``), and whoever is in the database can sign in.

``HOUSE_FAULT=exit_after:<table>``: see ``exit_after_saving``.
"""

import os
import sys

import uvicorn
from fastapi import FastAPI
from sqlalchemy.orm import Session, sessionmaker

from app.api.auth import build_auth
from app.config import Settings
from app.main import create_app
from devtools.local_clerk import LocalClerk
from tests.clerk import FakeKeyServer, build_verifier
from tests.integration.proof.faults import exit_after_saving

EXIT_CODE = 72


def house_api() -> FastAPI:
    app = create_app(Settings(_env_file=None))
    factory: sessionmaker[Session] = app.state.session_factory
    exit_after_saving(factory, os.environ.get("HOUSE_FAULT", ""), EXIT_CODE)
    keys = FakeKeyServer(url=os.environ["HOUSE_KEYS"])
    app.state.auth = build_auth(build_verifier(keys), LocalClerk(factory), factory)
    return app


if __name__ == "__main__":
    uvicorn.run(house_api(), host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
