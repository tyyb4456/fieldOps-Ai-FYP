-- Runs once, on first start of an empty data volume.
-- Creates the test database and enables pgvector in both databases.
CREATE EXTENSION IF NOT EXISTS vector;

CREATE DATABASE fieldops_test OWNER fieldops;
\connect fieldops_test
CREATE EXTENSION IF NOT EXISTS vector;
