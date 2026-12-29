-- The users of the database of a server, and what each may do (ADR 0016, decision 127).
--
-- infra/server/fieldops runs it as the superuser, who can only sign in inside of the container.
-- Doing it again changes nothing but the passwords. The rights to single tables are given by
-- `migrate`, because only it knows them (app/infrastructure/database/rights.py).
--
-- It needs the variables owner_password, app_password and backup_password.
\set ON_ERROR_STOP on
\set QUIET on
-- An error must not write the statement, with its password, into the log.
SET log_min_error_statement = panic;

SELECT format('CREATE ROLE %I', name) FROM (VALUES
    ('fieldops_owner'), ('fieldops_app'), ('fieldops_backup')) AS wanted (name)
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = name) \gexec

-- Owns all tables: migrations, and bringing everything back. No program that keeps running has it.
ALTER ROLE fieldops_owner WITH LOGIN NOSUPERUSER NOCREATEROLE NOCREATEDB PASSWORD :'owner_password';
-- The API, the workers, the dispatcher and beat. It owns nothing.
ALTER ROLE fieldops_app WITH LOGIN NOSUPERUSER NOCREATEROLE NOCREATEDB PASSWORD :'app_password';
-- Reads everything, and makes a database for the test of a backup.
ALTER ROLE fieldops_backup WITH LOGIN NOSUPERUSER NOCREATEROLE CREATEDB PASSWORD :'backup_password';
GRANT pg_read_all_data TO fieldops_backup;

-- Only a superuser may add the extension "vector". So there is an empty database that has it, and
-- every new one is a copy of it: that of the app, of a restore, and of the test of a backup.
SELECT 'CREATE DATABASE fieldops_empty TEMPLATE template0'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'fieldops_empty') \gexec
REVOKE CONNECT ON DATABASE fieldops_empty FROM PUBLIC;
\connect fieldops_empty
CREATE EXTENSION IF NOT EXISTS vector;
\connect postgres
ALTER DATABASE fieldops_empty IS_TEMPLATE true;

SELECT 'CREATE DATABASE fieldops OWNER fieldops_owner TEMPLATE fieldops_empty'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'fieldops') \gexec
