"""Writes the contract between the backend and the web app (ADR 0007).

uv run python -m devtools.openapi           write frontend/api-types/openapi.json
uv run python -m devtools.openapi --check   fail if the file is out of date
"""

import json
import sys
from pathlib import Path

from app.config import Settings
from app.main import create_app

CONTRACT = Path(__file__).resolve().parents[2] / "frontend" / "api-types" / "openapi.json"


def document() -> str:
    """The same on every computer: it does not depend on the environment or on ``.env``."""
    app = create_app(Settings(_env_file=None))
    return json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n"


def main(arguments: list[str]) -> int:
    current = document()
    if "--check" in arguments:
        if CONTRACT.exists() and CONTRACT.read_text(encoding="utf-8") == current:
            return 0
        print(f"{CONTRACT} is out of date. Run: python -m devtools.openapi", file=sys.stderr)
        return 1
    CONTRACT.write_text(current, encoding="utf-8", newline="\n")
    print(f"Written: {CONTRACT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
