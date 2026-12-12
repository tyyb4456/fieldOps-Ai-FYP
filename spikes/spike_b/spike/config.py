"""Settings for Spike B. Throwaway; never imported by backend/."""

from __future__ import annotations

import os
from pathlib import Path

import yaml
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parents[1]
CORPUS = ROOT / "corpus"
CACHE = ROOT / "cache"
RESULTS = ROOT / "results"

PG_ADMIN_DSN = os.environ.get("SPIKE_B_ADMIN_DSN", "postgresql://fieldops:fieldops@localhost:5432/fieldops")
DB_NAME = os.environ.get("SPIKE_B_DB", "spike_b")  # tests use spike_b_test
PG_DSN = f"postgresql://fieldops:fieldops@localhost:5432/{DB_NAME}"
PG_ASYNC_URL = f"postgresql+asyncpg://fieldops:fieldops@localhost:5432/{DB_NAME}"

# "local" (default, free, nothing leaves the machine) or "gemini" (paid/quota: only with the owner's approval).
EMBED_BACKEND = os.environ.get("SPIKE_B_EMBED", "local")
GEMINI_MODEL, LOCAL_MODEL = "gemini-embedding-2", "BAAI/bge-small-en-v1.5"
EMBED_MODEL = GEMINI_MODEL if EMBED_BACKEND == "gemini" else LOCAL_MODEL
EMBED_DIMS = 768  # same for both, so the table is identical


def google_api_key() -> str:
    """Read GOOGLE_API_KEY from the environment or backend/.env. Never print or log the value."""
    key = os.environ.get("GOOGLE_API_KEY") or dotenv_values(REPO / "backend" / ".env").get("GOOGLE_API_KEY")
    if not key:
        raise RuntimeError("GOOGLE_API_KEY not found in environment or backend/.env")
    return key


def corpus_docs() -> list[dict]:
    return yaml.safe_load((ROOT / "corpus.yaml").read_text(encoding="utf-8"))["documents"]


def pdf_path(doc_id: str) -> Path:
    return CORPUS / doc_id / "source.pdf"
