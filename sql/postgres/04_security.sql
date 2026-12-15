-- Read-only role used by the Llama NL-to-SQL assistant (defence in depth on top of the SQL guard)
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'library_reader') THEN
        CREATE ROLE library_reader LOGIN;
    END IF;
END $$;

GRANT USAGE ON SCHEMA dw TO library_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA dw TO library_reader;
ALTER DEFAULT PRIVILEGES IN SCHEMA dw GRANT SELECT ON TABLES TO library_reader;
REVOKE ALL ON SCHEMA staging, audit FROM library_reader;
ALTER ROLE library_reader SET statement_timeout = '15s';
ALTER ROLE library_reader SET default_transaction_read_only = on;
