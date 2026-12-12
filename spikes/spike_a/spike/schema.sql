-- Spike A schema. Throwaway. Domain tables in `app`; checkpointer owns `langgraph`.
DROP SCHEMA IF EXISTS app CASCADE;
CREATE SCHEMA app;
CREATE SCHEMA IF NOT EXISTS langgraph;

SET search_path = app;

CREATE TABLE complaints (
    id          uuid PRIMARY KEY,
    status      text NOT NULL DEFAULT 'pending_admin_review',
    created_at  timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE workflows (
    id                uuid PRIMARY KEY,          -- = LangGraph thread_id
    complaint_id      uuid NOT NULL REFERENCES complaints(id),
    run_number        int  NOT NULL DEFAULT 1,
    execution_status  text NOT NULL DEFAULT 'pending',
    updated_at        timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (complaint_id, run_number)
);

-- kind: complaint | assignment | manual_assignment
CREATE TABLE review_requests (
    id            uuid PRIMARY KEY,
    complaint_id  uuid NOT NULL REFERENCES complaints(id),
    kind          text NOT NULL,
    version       int  NOT NULL,
    status        text NOT NULL DEFAULT 'open',   -- open | decided | superseded
    summary       text,                           -- written once by the (fake) model
    created_at    timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (complaint_id, kind, version)
);

CREATE TABLE decisions (
    id                 uuid PRIMARY KEY,
    review_request_id  uuid NOT NULL UNIQUE REFERENCES review_requests(id),
    decision           text NOT NULL CHECK (decision IN ('approved','rejected','changes_requested')),
    reason             text,
    created_at         timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE information_requests (
    id                 uuid PRIMARY KEY,
    complaint_id       uuid NOT NULL REFERENCES complaints(id),
    review_request_id  uuid NOT NULL UNIQUE REFERENCES review_requests(id),
    prompt             text NOT NULL,
    status             text NOT NULL DEFAULT 'open',   -- open | answered | cancelled
    response           text,
    answered_at        timestamptz
);

CREATE TABLE work_orders (
    id            uuid PRIMARY KEY,
    complaint_id  uuid NOT NULL UNIQUE REFERENCES complaints(id),
    created_at    timestamptz NOT NULL DEFAULT clock_timestamp()
);

-- Every externally visible side effect lands here once per idempotency key.
-- `attempts` counts how many times something tried to apply it.
CREATE TABLE effects (
    key        text PRIMARY KEY,
    kind       text NOT NULL,
    attempts   int  NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE outbox (
    event_id       uuid PRIMARY KEY,
    event_type     text NOT NULL,
    aggregate_id   uuid NOT NULL,             -- workflow id
    payload        jsonb NOT NULL,
    status         text NOT NULL DEFAULT 'pending',   -- pending | dispatched | failed
    attempt_count  int  NOT NULL DEFAULT 0,
    available_at   timestamptz NOT NULL DEFAULT clock_timestamp(),
    claimed_by     text,
    claimed_until  timestamptz,
    dispatched_at  timestamptz,
    last_error     text,
    created_at     timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX outbox_pending_idx ON outbox (available_at) WHERE status = 'pending';

-- Consumer-side dedupe: one row per (event, outcome).
CREATE TABLE event_receipts (
    event_id     uuid PRIMARY KEY,
    workflow_id  uuid NOT NULL,
    outcome      text NOT NULL,        -- resumed | started | ignored_* | cancelled
    created_at   timestamptz NOT NULL DEFAULT clock_timestamp()
);

-- Database lease (one of the two lock candidates).
CREATE TABLE workflow_leases (
    workflow_id  uuid PRIMARY KEY,
    owner        text NOT NULL,
    token        bigint NOT NULL DEFAULT 1,     -- fencing token, +1 per takeover
    lease_until  timestamptz NOT NULL
);

-- Instrumentation.
CREATE TABLE node_runs (
    id           bigserial PRIMARY KEY,
    workflow_id  uuid NOT NULL,
    node         text NOT NULL,
    pid          int  NOT NULL,
    started_at   timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE task_runs (
    id           bigserial PRIMARY KEY,
    task_id      text NOT NULL,
    event_id     uuid NOT NULL,
    pid          int  NOT NULL,
    status       text NOT NULL DEFAULT 'running',   -- running | done | retry | failed
    detail       text,
    started_at   timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at  timestamptz
);

-- Fault injection: a named point fires `remaining` times.
CREATE TABLE faults (
    name       text PRIMARY KEY,
    action     text NOT NULL,     -- exit | sleep | raise
    arg        double precision,
    remaining  int NOT NULL DEFAULT 1
);
