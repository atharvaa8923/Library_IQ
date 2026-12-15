-- =====================================================================
-- LibraryIQ | PostgreSQL library_dw : staging + audit schemas
-- Staging tables hold raw extracts (truncated & reloaded every run).
-- =====================================================================
CREATE SCHEMA IF NOT EXISTS staging;
CREATE SCHEMA IF NOT EXISTS dw;
CREATE SCHEMA IF NOT EXISTS audit;

-- Staging tables are created by pandas.to_sql() at load time so they
-- always mirror the raw source shape (stg_mysql_*, stg_mongo_*, stg_file_*).

CREATE TABLE IF NOT EXISTS audit.etl_runs (
    run_id        SERIAL PRIMARY KEY,
    started_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at   TIMESTAMPTZ,
    status        VARCHAR(20) NOT NULL DEFAULT 'RUNNING',
    rows_extracted JSONB,
    rows_loaded   JSONB,
    message       TEXT
);

CREATE TABLE IF NOT EXISTS audit.dq_issues (
    issue_id    SERIAL PRIMARY KEY,
    run_id      INT REFERENCES audit.etl_runs(run_id),
    source      VARCHAR(40) NOT NULL,
    check_name  VARCHAR(80) NOT NULL,
    severity    VARCHAR(10) NOT NULL CHECK (severity IN ('INFO','WARN','ERROR')),
    affected_rows INT NOT NULL,
    action_taken VARCHAR(120),
    logged_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS audit.nl_query_log (
    log_id      SERIAL PRIMARY KEY,
    asked_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    question    TEXT NOT NULL,
    generated_sql TEXT,
    status      VARCHAR(20),
    row_count   INT,
    error       TEXT,
    latency_ms  INT
);
