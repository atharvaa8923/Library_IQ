-- =====================================================================
-- LibraryIQ | PostgreSQL star schema (dw)
-- Facts: loans, fines, holds, digital_activity, feedback, program_attendance
-- Dimensions: date, branch, member, title, program
-- =====================================================================
DROP SCHEMA IF EXISTS dw CASCADE;
CREATE SCHEMA dw;

-- ---------------------------- DIMENSIONS -----------------------------
CREATE TABLE dw.dim_date (
    date_key     INT PRIMARY KEY,            -- YYYYMMDD
    full_date    DATE NOT NULL UNIQUE,
    year         SMALLINT NOT NULL,
    quarter      SMALLINT NOT NULL,
    month        SMALLINT NOT NULL,
    month_name   VARCHAR(10) NOT NULL,
    week_of_year SMALLINT NOT NULL,
    day_of_week  SMALLINT NOT NULL,          -- 1=Mon..7=Sun
    day_name     VARCHAR(10) NOT NULL,
    is_weekend   BOOLEAN NOT NULL,
    is_holiday   BOOLEAN NOT NULL DEFAULT FALSE,
    holiday_name VARCHAR(60),
    is_school_term BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE dw.dim_branch (
    branch_key        SERIAL PRIMARY KEY,
    branch_id         INT NOT NULL UNIQUE,     -- MySQL natural key
    branch_code       VARCHAR(10) NOT NULL UNIQUE,
    branch_name       VARCHAR(100) NOT NULL,
    city              VARCHAR(60),
    region            VARCHAR(30),
    floor_area_sqm    INT,
    weekly_hours      NUMERIC(4,1),
    service_population INT,                    -- from external census file
    median_household_income NUMERIC(12,2),
    pct_children      NUMERIC(5,2),
    pct_seniors       NUMERIC(5,2),
    pct_no_home_internet NUMERIC(5,2)
);

CREATE TABLE dw.dim_member (
    member_key      SERIAL PRIMARY KEY,
    member_id       INT NOT NULL UNIQUE,
    card_number     VARCHAR(14) NOT NULL UNIQUE,
    membership_type VARCHAR(10) NOT NULL,
    age_band        VARCHAR(10),
    home_branch_key INT REFERENCES dw.dim_branch(branch_key),
    join_date       DATE,
    tenure_years    NUMERIC(5,1),
    status          VARCHAR(12),
    has_email       BOOLEAN,
    is_duplicate_merged BOOLEAN NOT NULL DEFAULT FALSE  -- result of dedup
);

CREATE TABLE dw.dim_title (
    title_key     SERIAL PRIMARY KEY,
    title_id      INT NOT NULL UNIQUE,
    isbn13        CHAR(13) NOT NULL UNIQUE,
    title         VARCHAR(255) NOT NULL,
    author        VARCHAR(120),
    publisher     VARCHAR(120),
    category      VARCHAR(40),
    audience      VARCHAR(10),
    format        VARCHAR(10),
    pub_year      SMALLINT,
    language      VARCHAR(20),
    list_price    NUMERIC(8,2),
    page_count    INT,                         -- from external publisher catalog
    subjects      TEXT,
    award_winner  BOOLEAN DEFAULT FALSE,
    copies_owned  INT DEFAULT 0
);

CREATE TABLE dw.dim_program (
    program_key   SERIAL PRIMARY KEY,
    event_id      VARCHAR(20) NOT NULL UNIQUE,
    program_title VARCHAR(150),
    program_category VARCHAR(40),
    age_group     VARCHAR(20),
    delivery_mode VARCHAR(20)
);

-- ------------------------------ FACTS --------------------------------
-- Grain: one row per loan transaction
CREATE TABLE dw.fact_loans (
    loan_id          INT PRIMARY KEY,
    checkout_date_key INT NOT NULL REFERENCES dw.dim_date(date_key),
    return_date_key  INT REFERENCES dw.dim_date(date_key),
    member_key       INT NOT NULL REFERENCES dw.dim_member(member_key),
    title_key        INT NOT NULL REFERENCES dw.dim_title(title_key),
    branch_key       INT NOT NULL REFERENCES dw.dim_branch(branch_key),
    channel          VARCHAR(12),
    loan_days        INT,
    days_overdue     INT NOT NULL DEFAULT 0,
    renewals         SMALLINT NOT NULL DEFAULT 0,
    is_returned      BOOLEAN NOT NULL,
    is_overdue       BOOLEAN NOT NULL
);

-- Grain: one row per fine assessed
CREATE TABLE dw.fact_fines (
    fine_id        INT PRIMARY KEY,
    loan_id        INT REFERENCES dw.fact_loans(loan_id),
    assessed_date_key INT NOT NULL REFERENCES dw.dim_date(date_key),
    member_key     INT NOT NULL REFERENCES dw.dim_member(member_key),
    branch_key     INT REFERENCES dw.dim_branch(branch_key),
    reason         VARCHAR(10),
    amount         NUMERIC(8,2) NOT NULL,
    amount_paid    NUMERIC(8,2) NOT NULL,
    is_waived      BOOLEAN NOT NULL,
    days_to_pay    INT
);

-- Grain: one row per hold request
CREATE TABLE dw.fact_holds (
    hold_id          INT PRIMARY KEY,
    request_date_key INT NOT NULL REFERENCES dw.dim_date(date_key),
    title_key        INT NOT NULL REFERENCES dw.dim_title(title_key),
    member_key       INT NOT NULL REFERENCES dw.dim_member(member_key),
    branch_key       INT NOT NULL REFERENCES dw.dim_branch(branch_key),
    status           VARCHAR(12),
    wait_days        INT
);

-- Grain: one row per digital event inside an e-library session (from MongoDB)
CREATE TABLE dw.fact_digital_activity (
    activity_id    BIGSERIAL PRIMARY KEY,
    source_event_key VARCHAR(100) NOT NULL UNIQUE,
    session_id     VARCHAR(40) NOT NULL,
    date_key       INT NOT NULL REFERENCES dw.dim_date(date_key),
    member_key     INT REFERENCES dw.dim_member(member_key),
    title_key      INT REFERENCES dw.dim_title(title_key),
    event_type     VARCHAR(20) NOT NULL,      -- search / borrow_ebook / stream / read
    platform       VARCHAR(20),
    device         VARCHAR(20),
    search_query   TEXT,
    duration_min   NUMERIC(8,2)
);

-- Grain: one row per feedback submission (from MongoDB)
CREATE TABLE dw.fact_feedback (
    feedback_id    VARCHAR(30) PRIMARY KEY,
    date_key       INT NOT NULL REFERENCES dw.dim_date(date_key),
    member_key     INT REFERENCES dw.dim_member(member_key),
    branch_key     INT REFERENCES dw.dim_branch(branch_key),
    channel        VARCHAR(20),
    topic          VARCHAR(40),
    rating         SMALLINT CHECK (rating BETWEEN 1 AND 5),
    sentiment_score NUMERIC(4,3),             -- -1..1 computed in ETL
    sentiment_label VARCHAR(10),
    is_resolved    BOOLEAN,
    response_hours NUMERIC(8,1),
    comment_text   TEXT
);

-- Grain: one row per program session (from MongoDB)
CREATE TABLE dw.fact_program_attendance (
    event_id       VARCHAR(20) PRIMARY KEY REFERENCES dw.dim_program(event_id),
    date_key       INT NOT NULL REFERENCES dw.dim_date(date_key),
    branch_key     INT NOT NULL REFERENCES dw.dim_branch(branch_key),
    capacity       INT,
    registered     INT,
    attended       INT,
    attendance_rate NUMERIC(5,3),
    avg_survey_score NUMERIC(3,2),
    cost           NUMERIC(10,2)
);

-- ML output written back by analytics/ml_models.py
CREATE TABLE dw.ml_member_scores (
    member_key     INT PRIMARY KEY REFERENCES dw.dim_member(member_key),
    lapse_probability NUMERIC(5,4),
    risk_band      VARCHAR(10),
    segment        VARCHAR(30),
    scored_at      TIMESTAMPTZ DEFAULT now()
);

-- ------------------------------ INDEXES ------------------------------
CREATE INDEX ix_loans_date    ON dw.fact_loans(checkout_date_key);
CREATE INDEX ix_loans_branch  ON dw.fact_loans(branch_key);
CREATE INDEX ix_loans_title   ON dw.fact_loans(title_key);
CREATE INDEX ix_loans_member  ON dw.fact_loans(member_key);
CREATE INDEX ix_fines_member  ON dw.fact_fines(member_key);
CREATE INDEX ix_digital_date  ON dw.fact_digital_activity(date_key, event_type);
CREATE INDEX ix_feedback_branch ON dw.fact_feedback(branch_key, date_key);
CREATE INDEX ix_title_category ON dw.dim_title(category);
