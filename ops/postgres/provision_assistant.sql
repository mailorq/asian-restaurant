-- roles and the vector extension of the assistant's database, run by its bootstrap superuser before the migrations.
-- idempotent. table rights are not given here: the owner of the tables does it after migrating (manage.py grant_tables)
--
-- env: ASSISTANT_DB_MIGRATOR_PASSWORD ASSISTANT_DB_RUNTIME_PASSWORD ASSISTANT_DB_INGEST_PASSWORD, plus the libpq PGHOST PGDATABASE PGUSER PGPASSWORD of the bootstrap superuser
\set ON_ERROR_STOP on
\getenv migrator_password ASSISTANT_DB_MIGRATOR_PASSWORD
\getenv runtime_password ASSISTANT_DB_RUNTIME_PASSWORD
\getenv ingest_password ASSISTANT_DB_INGEST_PASSWORD

-- a failed statement is logged with its text, and the statements below carry passwords
SET log_min_error_statement = panic;
SET log_statement = none;

SELECT :{?migrator_password} AND :{?runtime_password} AND :{?ingest_password} AS vars_set
\gset
\if :vars_set
\else
DO $$ BEGIN RAISE EXCEPTION 'the passwords of the migrator, runtime and ingest roles must all be set'; END $$;
\endif
SELECT bool_and(p ~ '^[A-Za-z0-9_-]{16,}$') AND count(DISTINCT p) = 3 AS passwords_ok
FROM unnest(ARRAY[:'migrator_password', :'runtime_password', :'ingest_password']) AS p
\gset
\if :passwords_ok
\else
DO $$ BEGIN RAISE EXCEPTION 'the three passwords must differ and be 16 or more characters of [A-Za-z0-9_-], they go into a connection url'; END $$;
\endif

CREATE EXTENSION IF NOT EXISTS vector;

SELECT format('CREATE ROLE %I', r) FROM unnest(ARRAY['assistant_migrator', 'assistant_runtime', 'assistant_ingest']) AS r
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = r)
\gexec
ALTER ROLE assistant_migrator WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'migrator_password';
ALTER ROLE assistant_runtime WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'runtime_password';
ALTER ROLE assistant_ingest WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'ingest_password';
-- a query of the runtime role is a lookup of a few rows; anything longer is a mistake
ALTER ROLE assistant_runtime SET statement_timeout = '3s';
-- vectors are searched with a filter by reader, so the index scan goes on until enough rows pass it
ALTER ROLE assistant_runtime SET hnsw.iterative_scan = 'strict_order';

SELECT current_database() AS dbname
\gset
REVOKE ALL ON DATABASE :"dbname" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"dbname" TO assistant_migrator, assistant_runtime, assistant_ingest;
SELECT format('REVOKE CONNECT, TEMPORARY ON DATABASE %I FROM PUBLIC', datname)
FROM pg_database WHERE datname IN ('postgres', 'template1') AND datname <> current_database()
\gexec
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO assistant_runtime, assistant_ingest;
GRANT USAGE, CREATE ON SCHEMA public TO assistant_migrator;

\echo assistant database roles converged for :dbname
