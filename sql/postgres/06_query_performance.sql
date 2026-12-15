-- Compare query plans with and without indexes, on identical data and without dropping anything.
-- The member chosen is the one with the most loans, so both plans process real rows.
-- Run in psql:  \i sql/postgres/06_query_performance.sql
SELECT member_key AS demo_member FROM dw.fact_loans GROUP BY member_key ORDER BY COUNT(*) DESC LIMIT 1 \gset

-- 1) Indexes disabled for this transaction only -> sequential scan
BEGIN;
SET LOCAL enable_indexscan = off;
SET LOCAL enable_bitmapscan = off;
SET LOCAL enable_indexonlyscan = off;
EXPLAIN (ANALYZE, BUFFERS)
SELECT d.year, COUNT(*) AS loans FROM dw.fact_loans f JOIN dw.dim_date d ON d.date_key = f.checkout_date_key
WHERE f.member_key = :demo_member GROUP BY d.year;
ROLLBACK;

-- 2) Normal planner -> uses ix_loans_member
EXPLAIN (ANALYZE, BUFFERS)
SELECT d.year, COUNT(*) AS loans FROM dw.fact_loans f JOIN dw.dim_date d ON d.date_key = f.checkout_date_key
WHERE f.member_key = :demo_member GROUP BY d.year;

-- 3) Date-range query on the indexed checkout_date_key (one month)
EXPLAIN (ANALYZE, BUFFERS)
SELECT branch_key, COUNT(*) FROM dw.fact_loans
WHERE checkout_date_key BETWEEN 20260101 AND 20260131 GROUP BY branch_key;
