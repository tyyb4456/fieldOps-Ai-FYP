"""pg_dump and pg_restore (ADR 0016).

They must have the same main version as the server. So on a computer for development they run in a
second container of the image that the server has, next to it. Never inside of the server's own
container: there PostgreSQL is the first process, and would have to look after strangers.

The password goes through the environment. In the arguments everybody on the computer could read it.
"""

import os
import re
import shutil
import subprocess
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from tempfile import TemporaryFile
from typing import IO, BinaryIO, Self
from uuid import uuid4

import psycopg
from sqlalchemy.engine import make_url

from app.config import Settings
from app.domain.backups import BackupError, BackupProblem

# Inside of the container of the server.
_PORT_INSIDE = "5432"
_PIECE = 1024 * 1024
# What the programs need besides the address of the database. The last two lines are for Docker,
# which keeps its own settings in the folder of the person.
_NEEDED = (
    *("PATH", "SYSTEMROOT", "LD_LIBRARY_PATH", "TEMP", "TMP", "TMPDIR"),
    *("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES"),
    *("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG", "XDG_RUNTIME_DIR"),
)
_VERSION = re.compile(r"\(PostgreSQL\) (\d+)")


@dataclass(frozen=True, slots=True)
class Address:
    """Of one database. It never shows its password."""

    host: str
    port: str
    user: str
    password: str
    database: str

    @classmethod
    def of(cls, settings: Settings) -> Self:
        url = make_url(settings.database_url.get_secret_value())
        return cls(
            host=url.host or "localhost",
            port=str(url.port or 5432),
            user=url.username or "",
            password=str(url.password or ""),
            database=url.database or "",
        )

    def other(self, database: str) -> "Address":
        return Address(self.host, self.port, self.user, self.password, database)

    def connect(self, **options: object) -> psycopg.Connection:
        """Without a limit for one statement: counting a big table takes a while."""
        return psycopg.connect(
            host=self.host,
            port=self.port,
            user=self.user,
            password=self.password,
            dbname=self.database,
            connect_timeout=10,
            options="-c timezone=UTC",
            application_name="fieldops-backup",
            **options,  # type: ignore[arg-type]
        )

    def __repr__(self) -> str:
        return f"Address({self.database})"


class PostgresTools:
    """``container``: the one that the server runs in. None: the programs of this computer."""

    def __init__(self, container: str | None) -> None:
        self._container = container
        self._image: str | None = None

    def _command(self, program: str, at: Address, name: str) -> tuple[list[str], dict[str, str]]:
        environment = {key: os.environ[key] for key in _NEEDED if key in os.environ}
        if self._container is None:
            found = shutil.which(program)
            if found is None:
                raise BackupError(
                    BackupProblem.TOOLS,
                    f"{program} is not on this computer. When PostgreSQL runs in a container, set"
                    " PG_TOOLS_CONTAINER to its name.",
                )
            address = {"PGHOST": at.host, "PGPORT": at.port}
            command = [found]
        else:
            address = {"PGHOST": "localhost", "PGPORT": _PORT_INSIDE}
            command = [
                *("docker", "run", "--rm", "-i", "--init", "--name", name),
                # Docker would keep everything that goes through in a log of its own, readable.
                *("--log-driver", "none"),
                *("--network", f"container:{self._container}"),
                # Only the names. Docker takes the values from the environment.
                *(part for key in _PG_NAMES for part in ("-e", key)),
                self._its_image(environment),
                program,
            ]
        environment |= {
            **address,
            "PGUSER": at.user,
            "PGPASSWORD": at.password,
            "PGDATABASE": at.database,
            # Mostly for the indexes of a restore.
            "PGOPTIONS": "-c maintenance_work_mem=256MB",
        }
        return command, environment

    @property
    def nowhere(self) -> str:
        """Where pg_restore can write what nobody needs."""
        return os.devnull if self._container is None else "/dev/null"

    def _its_image(self, environment: Mapping[str, str]) -> str:
        if self._image is None:
            assert self._container is not None  # noqa: S101 - the caller has looked
            asked = ["docker", "inspect", "-f", "{{.Config.Image}}", self._container]
            try:
                done = subprocess.run(  # noqa: S603 - a fixed program, and no shell
                    asked, env=dict(environment), capture_output=True, text=True, check=False
                )
            except OSError:
                raise BackupError(
                    BackupProblem.TOOLS, "Docker is not on this computer, or does not run."
                ) from None
            if done.returncode != 0:
                raise BackupError(
                    BackupProblem.TOOLS,
                    "There is no container with the name of PG_TOOLS_CONTAINER, or Docker does not"
                    " run.",
                )
            self._image = done.stdout.strip()
        return self._image

    def check_version(self, at: Address, server_version: int) -> None:
        """``server_version`` as PostgreSQL gives it, for example 170012."""
        text = b"".join(self.output(at, "pg_dump", "--version")).decode(errors="replace")
        found = _VERSION.search(text)
        server = server_version // 10_000
        if found is None or int(found[1]) != server:
            raise BackupError(
                BackupProblem.TOOLS,
                f"pg_dump has the main version {found[1] if found else 'unknown'}, and the server"
                f" {server}. They must be the same.",
            )

    def output(self, at: Address, program: str, *arguments: str) -> Iterator[bytes]:
        """What it writes, piece by piece. When it did not work, the error comes at the end."""
        with self._running(at, program, arguments, stdin=subprocess.DEVNULL) as (process, end):
            assert process.stdout is not None  # noqa: S101 - asked for here
            while piece := process.stdout.read(_PIECE):
                yield piece
            end()

    def feed(self, at: Address, program: str, *arguments: str, content: Iterable[bytes]) -> None:
        """Gives it ``content``. An error of ``content`` itself comes first: then the program got
        only a part, and what it says about that does not matter."""
        pieces = iter(content)
        with self._running(at, program, arguments, stdin=subprocess.PIPE) as (process, end):
            assert process.stdin is not None  # noqa: S101 - asked for here
            while (piece := next(pieces, None)) is not None:
                try:
                    process.stdin.write(piece)
                except OSError:
                    # It has stopped, and says why. If not, the error is about this very pipe.
                    end()
                    raise BackupError(BackupProblem.TOOLS) from None
            _close(process.stdin)
            end()

    @contextmanager
    def _running(
        self, at: Address, program: str, arguments: Sequence[str], *, stdin: int
    ) -> Iterator[tuple["subprocess.Popen[bytes]", "_End"]]:
        name = f"fieldops-{program.replace('_', '-')}-{uuid4().hex[:12]}"
        command, environment = self._command(program, at, name)
        with TemporaryFile() as said:
            try:
                process = subprocess.Popen(  # noqa: S603 - fixed programs, and no shell
                    [*command, *arguments],
                    env=environment,
                    stdin=stdin,
                    stdout=subprocess.PIPE if stdin == subprocess.DEVNULL else subprocess.DEVNULL,
                    stderr=said,
                )
            except OSError:
                raise BackupError(BackupProblem.TOOLS) from None
            is_over = False
            try:
                yield process, _End(process, said, program)
                is_over = True
            finally:
                if not is_over:
                    process.kill()
                    if self._container is not None:
                        # The container does not end with the program that has started it.
                        subprocess.run(  # noqa: S603
                            ["docker", "rm", "-f", name],  # noqa: S607
                            env=environment,
                            capture_output=True,
                            check=False,
                        )
                for pipe in (process.stdin, process.stdout):
                    _close(pipe)
                process.wait()


_PG_NAMES = ("PGHOST", "PGPORT", "PGUSER", "PGPASSWORD", "PGDATABASE", "PGOPTIONS")


def _close(pipe: IO[bytes] | None) -> None:
    if pipe is not None:
        try:
            pipe.close()
        except OSError:
            return  # Nobody listens any more.


@dataclass(frozen=True, slots=True)
class _End:
    """Waits for the program, and raises when it did not work."""

    process: "subprocess.Popen[bytes]"
    said: BinaryIO
    program: str

    def __call__(self) -> None:
        if self.process.wait() == 0:
            return
        self.said.seek(0)
        raise BackupError(BackupProblem.TOOLS, f"{self.program} said: {self._first_error()}")

    def _first_error(self) -> str:
        """The first line with an error. The lines after it can quote what is in the database."""
        for line in self.said.read(64_000).decode(errors="replace").splitlines():
            if "error:" in line.lower():
                # 'invalid input syntax for type uuid: "a value"'
                return re.sub(r': ".*"$', "", line.strip())[:300]
        return f"nothing useful, and ended with {self.process.returncode}"
