"""One whole server from ``infra/server``, on this computer: the real script, images and containers.

It has a name and folders of its own, and ports that nobody else uses. ``end`` takes it away.
"""

import json
import os
import shutil
import signal
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx2
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from app.config import BACKEND
from tests.clerk import SigningKey, claims, sign
from tests.integration.failures.house import Person

SCRIPT = BACKEND.parent / "infra" / "server" / "fieldops"
HTTP_PORT, HTTPS_PORT = 18080, 18443
# As ``build`` in the script: with "-dirty", it always builds, and takes what has not changed.
VERSION = os.environ.get("FIELDOPS_VERSION", "test-dirty")
PROGRAMS = (
    *("proxy", "api-1", "api-2", "dispatcher", "beat", "general", "workflow", "ingestion"),
    *("backup", "postgres", "redis", "clamav"),
)


def _build_options() -> str:
    """A cloud session reaches the package servers only through a proxy that signs HTTPS anew."""
    if given := os.environ.get("FIELDOPS_BUILD_OPTIONS"):
        return given
    proxy, trusted = os.environ.get("HTTPS_PROXY"), os.environ.get("SSL_CERT_FILE")
    if not proxy or not trusted:
        return ""
    without = os.environ.get("NO_PROXY", "")
    return (
        f"--network host --build-arg HTTPS_PROXY={proxy} --build-arg NO_PROXY={without}"
        f" --secret id=ca,src={trusted}"
    )


BUILD_OPTIONS = _build_options()


def certificates(folder: Path, *names: str, days: int = 90) -> None:
    """``ca.pem`` is trusted by the test. The other two are of the server."""

    def name(text: str) -> x509.Name:
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, text)])

    ca_key, key = (ec.generate_private_key(ec.SECP256R1()) for _ in range(2))
    now = datetime.now(UTC)

    def build(
        subject: str, public: ec.EllipticCurvePublicKey, *, is_ca: bool
    ) -> x509.CertificateBuilder:
        return (
            x509.CertificateBuilder()
            .subject_name(name(subject))
            .issuer_name(name("Test CA"))
            .public_key(public)
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=2))
            .not_valid_after(now + timedelta(days=days))
            .add_extension(x509.BasicConstraints(ca=is_ca, path_length=None), critical=True)
            # Python looks at these two since 3.13.
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(public), critical=False)
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
                critical=False,
            )
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True,
                    key_cert_sign=is_ca,
                    crl_sign=is_ca,
                    content_commitment=False,
                    key_encipherment=False,
                    data_encipherment=False,
                    key_agreement=False,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
        )

    ca = build("Test CA", ca_key.public_key(), is_ca=True).sign(ca_key, hashes.SHA256())
    own = (
        build(names[0], key.public_key(), is_ca=False)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(n) for n in names]), False)
        .sign(ca_key, hashes.SHA256())
    )
    pem = serialization.Encoding.PEM
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "ca.pem").write_bytes(ca.public_bytes(pem))
    (folder / "fullchain.pem").write_bytes(own.public_bytes(pem) + ca.public_bytes(pem))
    (folder / "privkey.pem").write_bytes(
        key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )


@dataclass
class Package:
    folder: Path
    name: str = "fieldops-test"
    program: Path = SCRIPT
    # None: whatever Git says about the folder of the program, as on a server.
    version: str | None = VERSION
    # For the script, and only from here on.
    more: dict[str, str] = field(default_factory=dict)
    key: SigningKey = field(default_factory=SigningKey.new)
    # For ``Person``: what the server should have known.
    mistakes: list[str] = field(default_factory=list)
    settings: dict[str, str] = field(default_factory=dict)

    @property
    def home(self) -> Path:
        return self.folder / "etc"

    @property
    def outside(self) -> Path:
        return self.folder / "outside"

    @property
    def backups(self) -> Path:
        return self.folder / "backups"

    @property
    def address(self) -> str:
        return f"https://localhost:{HTTPS_PORT}"

    @property
    def environment(self) -> dict[str, str]:
        return {
            **{name: one for name, one in os.environ.items() if name in _FROM_OUTSIDE},
            "FIELDOPS_HOME": str(self.home),
            "FIELDOPS_PROJECT": self.name,
            **({} if self.version is None else {"FIELDOPS_VERSION": self.version}),
            "FIELDOPS_COMPOSE": str(BACKEND / "tests" / "server" / "compose.yml"),
            "FIELDOPS_LOGS": str(self.folder / "logs"),
            "OUTSIDE": str(self.outside),
            "OUTSIDE_PROGRAM": str(BACKEND / "tests" / "server" / "outside.py"),
            "HTTP_PORT": str(HTTP_PORT),
            "HTTPS_PORT": str(HTTPS_PORT),
            # The signatures of the image are enough here.
            "CLAMAV_NO_FRESHCLAMD": "true",
            "FIELDOPS_TRIES": "5",
            "FIELDOPS_LEAST_GB": "4",
            "FIELDOPS_BUILD_OPTIONS": BUILD_OPTIONS,
            **self.more,
        }

    # --- The script -------------------------------------------------------------------------

    def script(self, *words: str, given: str = "", check: bool = True, seconds: int = 900) -> str:
        """As a person would use it. Returns everything that it says."""
        done = subprocess.run(  # noqa: S603 - our own script
            [str(self.program), *words],
            env=self.environment,
            input=given,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
            timeout=seconds,
        )
        if check and done.returncode:
            raise AssertionError(f"fieldops {' '.join(words)}: {done.returncode}\n{done.stdout}")
        return done.stdout

    def begin(self, *words: str) -> subprocess.Popen[str]:
        """In a group of its own, as a terminal has it. And it hears when the terminal closes: with
        ``nohup`` before the tests, it would not, and nobody could notice what is wrong."""
        return subprocess.Popen(  # noqa: S603 - our own script
            [str(self.program), *words],
            env=self.environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
            preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_DFL),
        )

    def code(self, *words: str, given: str = "") -> tuple[int, str]:
        done = subprocess.run(  # noqa: S603 - our own script
            [str(self.program), *words],
            env=self.environment,
            input=given,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
            timeout=900,
        )
        return done.returncode, done.stdout

    def fill_in(self, **settings: str) -> None:
        """What a person writes into the file of the settings."""
        self.settings = {**self.settings, **settings}
        path = self.home / "settings.env"
        lines = path.read_text(encoding="utf-8").splitlines()
        known = {line.split("=", 1)[0] for line in lines if "=" in line and line[0] != "#"}
        assert set(settings) <= known, set(settings) - known
        path.write_text(
            "\n".join(
                f"{line.split('=', 1)[0]}={settings[line.split('=', 1)[0]]}"
                if line.split("=", 1)[0] in settings
                else line
                for line in lines
            )
            + "\n",
            encoding="utf-8",
        )

    def before_the_first_start(self) -> None:
        """An empty place, up to the moment when everything is filled in."""
        certificates(
            self.outside, "localhost", "clerk.example.test", "api.clerk.com", "api.resend.com"
        )
        (self.outside / "jwks.json").write_text(json.dumps({"keys": [self.key.public_jwk()]}))
        shutil.chown(self.outside, 10001)
        for one in self.outside.iterdir():
            one.chmod(0o644)
        assert "Fill in" in self.script("install", check=False)
        self.fill_in(
            DOMAIN="localhost",
            CLERK_ISSUER="https://clerk.example.test",
            CLERK_PUBLISHABLE_KEY="pk_test_bWFkZS11cA",
            CERTIFICATE="files",
            APP_ENV="staging",
            BACKUPS=str(self.backups),
            EMAIL_SENDER="resend",
            EMAIL_FROM="FieldOps <hello@fieldops.test>",
            EMBEDDER="off",
            LOG_DRIVER=os.environ.get("FIELDOPS_LOG_DRIVER", "json-file"),
        )
        (self.home / "certificate").mkdir(exist_ok=True)
        for file in ("fullchain.pem", "privkey.pem"):
            shutil.copy(self.outside / file, self.home / "certificate" / file)
        for name in ("clerk_secret_key", "resend_api_key"):
            self.write_secret(name, f"sk_live_made_up_{name}")

    def end(self) -> None:
        """Also what is left of a run that was stopped with force."""
        mine = ("-q", "--filter", f"label=com.docker.compose.project={self.name}")
        # Those without a name are not deleted with a container that got them from the one before.
        used = '{{range .Mounts}}{{if eq .Type "volume"}}{{.Name}} {{end}}{{end}}'
        containers = self.docker("container", "ls", "-a", *mine).split()
        volumes = self.docker("inspect", "-f", used, *containers).split() if containers else []
        for kind, *delete in (
            ("container", "rm", "-f", "-v"),
            ("volume", "rm", "-f"),
            ("network", "rm"),
        ):
            everything = ("-a",) if kind == "container" else ()
            if found := self.docker(kind, "ls", *everything, *mine).split():
                self.docker(kind, *delete, *found)
        if volumes:
            self.docker("volume", "rm", "-f", *volumes)

    def forget_versions(self) -> None:
        """The images of made-up versions. A tag never moves on a server, so the script does not
        build one twice, and ``v1.1.0`` of another test would be taken for the one of this."""
        for image in ("fieldops-app", "fieldops-web"):
            for tag in self.docker("image", "ls", image, "--format", "{{.Tag}}").split():
                if tag[:2] in {f"v{number}" for number in range(10)}:
                    self.docker("image", "rm", "-f", f"{image}:{tag}")

    def write_secret(self, name: str, text: str) -> None:
        folder = self.home / "secrets"
        folder.mkdir(mode=0o700, exist_ok=True)
        path = folder / name
        path.unlink(missing_ok=True)
        path.write_text(text)
        shutil.chown(path, 10001)
        path.chmod(0o400)

    def secrets(self) -> list[str]:
        """Those that are not empty."""
        folder = self.home / "secrets"
        return sorted(one.name for one in folder.iterdir() if one.stat().st_size)

    def alerts(self) -> set[str]:
        """Without two: a test does not ask for new signatures, and the disk belongs to the computer
        that runs the tests."""
        _, said = self.code("state", "--json")
        found = json.loads(said[said.index("{") :])
        return {one["code"] for one in found["alerts"]} - {"signatures_old", "disk_full"}

    # --- Its containers ---------------------------------------------------------------------

    def container(self, program: str) -> str:
        return f"{self.name}-{program}-1"

    def docker(self, *words: str, check: bool = True) -> str:
        done = subprocess.run(  # noqa: S603
            ["docker", *words],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
        )
        if check and done.returncode:
            raise AssertionError(f"docker {words[0]}: {done.stderr[-800:]}")
        return (done.stdout + done.stderr).strip()

    def inspect(self, program: str) -> dict[str, Any]:
        found: list[dict[str, Any]] = json.loads(self.docker("inspect", self.container(program)))
        return found[0]

    def healthy(self, program: str) -> bool:
        state = self.inspect(program)["State"]
        return bool(
            state["Status"] == "running"
            and state.get("Health", {}).get("Status", "healthy") == "healthy"
        )

    def python(self, program: str, code: str, *words: str) -> str:
        """With the settings and the rights of this program."""
        return self.docker("exec", self.container(program), "python", "-c", code, *words)

    def sql(self, statement: str, **values: Any) -> list[Any]:
        """As the superuser, inside of the container. Only for looking and for made-up people."""
        for name, value in values.items():
            statement = statement.replace(f":{name}", f"'{value}'")
        said = self.docker(
            *("exec", self.container("postgres"), "psql", "-U", "postgres", "-d", "fieldops"),
            *("-v", "ON_ERROR_STOP=1", "-AtF", "\t", "-c", statement),
        )
        return [tuple(line.split("\t")) for line in said.splitlines()]

    def number(self, statement: str) -> int:
        return int(self.sql(statement)[0][0])

    # --- The people -------------------------------------------------------------------------

    def move_in(self) -> None:
        """The demo people, who can sign in and get emails."""
        self.script("run", "seed-demo")
        for statement in (
            "UPDATE users SET email = replace(email, '@example.com', '@example.test')",
            "UPDATE users SET clerk_user_id = 'local_' || email",
            "UPDATE technician_profiles SET max_active_jobs = 500",
        ):
            self.sql(statement)

    def person(self, email: str) -> Person:
        person = Person(self, email)  # type: ignore[arg-type]  # It uses only what is here too.
        now = int(time.time())
        token = sign(self.key, claims(f"local_{email}", exp=now + 7200, azp="https://localhost"))
        person.headers = {"Authorization": f"Bearer {token}"}
        return person

    def told(self, kind: str) -> list[dict[str, Any]]:
        """What Clerk or Resend were asked to send."""
        path = self.outside / "told.jsonl"
        if not path.exists():
            return []
        lines = [json.loads(line) for line in path.read_text().splitlines()]
        return [line["what"] for line in lines if line["kind"] == kind]

    def wait[T](self, check: Callable[[], T | None], what: str, seconds: float = 60) -> T:
        end = time.monotonic() + seconds
        while not (value := check()):
            assert time.monotonic() < end, f"timed out after {seconds} s: {what}"
            time.sleep(0.5)
        return value

    def answers(self, path: str = "/health/live") -> bool:
        try:
            return httpx2.get(f"{self.address}{path}", timeout=3).status_code == 200
        except httpx2.TransportError:
            return False


# Nothing of the settings of this computer reaches the script.
_FROM_OUTSIDE = {"PATH", "HOME", "LANG", "TERM", "DOCKER_HOST", "DOCKER_CONFIG"}
