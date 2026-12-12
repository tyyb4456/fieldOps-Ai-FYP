"""Spike settings, read from environment so test subprocesses can be pointed at proxies."""

from __future__ import annotations

import os

PG_HOST = os.environ.get("SPIKE_PG_HOST", "localhost")
PG_PORT = int(os.environ.get("SPIKE_PG_PORT", "5432"))
PG_DB = os.environ.get("SPIKE_PG_DB", "spike_a")
PG_USER = os.environ.get("SPIKE_PG_USER", "fieldops")
PG_PASSWORD = os.environ.get("SPIKE_PG_PASSWORD", "fieldops")


def dsn(port: int | None = None, db: str | None = None) -> str:
    return (
        f"host={PG_HOST} port={port or PG_PORT} dbname={db or PG_DB} "
        f"user={PG_USER} password={PG_PASSWORD} connect_timeout=3"
    )


# Domain database (business rows, outbox, leases).
DOMAIN_DSN = os.environ.get("SPIKE_DOMAIN_DSN", dsn())
# Checkpointer database: same database, may be routed through a proxy in tests.
CHECKPOINT_DSN = os.environ.get("SPIKE_CHECKPOINT_DSN", dsn())
CHECKPOINT_SCHEMA = "langgraph"

BROKER_URL = os.environ.get("SPIKE_BROKER_URL", "redis://localhost:6379/15")

# lease | advisory | none
LOCK_KIND = os.environ.get("SPIKE_LOCK", "lease")
LEASE_TTL_S = float(os.environ.get("SPIKE_LEASE_TTL", "6"))

# Broker visibility timeout: how long before an unacked message is redelivered.
VISIBILITY_TIMEOUT_S = int(os.environ.get("SPIKE_VISIBILITY_TIMEOUT", "8"))

DISPATCH_POLL_S = float(os.environ.get("SPIKE_DISPATCH_POLL", "0.2"))
DISPATCH_CLAIM_S = float(os.environ.get("SPIKE_DISPATCH_CLAIM", "5"))

ASSIGNMENT_REJECTION_CAP = 3
