-- =====================================================================
-- LibraryIQ | Analytical views (business-friendly layer for NL-to-SQL)
-- =====================================================================

-- Monthly KPIs per branch (circulation, reach, overdue rate, per-capita use)
CREATE OR REPLACE VIEW dw.v_branch_monthly_kpis AS
SELECT b.branch_code, b.branch_name, b.region,
       d.year, d.month,
       COUNT(*)                                   AS checkouts,
       COUNT(DISTINCT f.member_key)               AS active_borrowers,
       ROUND(AVG(f.is_overdue::int) * 100, 2)     AS overdue_rate_pct,
       ROUND(COUNT(*)::numeric * 1000 / NULLIF(b.service_population, 0), 2) AS checkouts_per_1000_residents
FROM dw.fact_loans f
JOIN dw.dim_branch b ON b.branch_key = f.branch_key
JOIN dw.dim_date d   ON d.date_key   = f.checkout_date_key
GROUP BY b.branch_code, b.branch_name, b.region, b.service_population, d.year, d.month;

-- Title popularity with collection-demand ratio (holds per copy) and rank within category
CREATE OR REPLACE VIEW dw.v_title_demand AS
WITH loans AS (
    SELECT title_key, COUNT(*) AS checkouts FROM dw.fact_loans GROUP BY title_key
), holds AS (
    SELECT title_key, COUNT(*) AS holds, ROUND(AVG(wait_days), 1) AS avg_wait_days
    FROM dw.fact_holds GROUP BY title_key
)
SELECT t.title, t.author, t.category, t.format, t.copies_owned,
       COALESCE(l.checkouts, 0) AS checkouts,
       COALESCE(h.holds, 0)     AS holds,
       h.avg_wait_days,
       ROUND(COALESCE(h.holds, 0)::numeric / NULLIF(t.copies_owned, 0), 2) AS holds_per_copy,
       ROUND(COALESCE(l.checkouts, 0)::numeric / NULLIF(t.copies_owned, 0), 2) AS turnover,
       RANK() OVER (PARTITION BY t.category ORDER BY COALESCE(l.checkouts, 0) DESC) AS rank_in_category
FROM dw.dim_title t
LEFT JOIN loans l ON l.title_key = t.title_key
LEFT JOIN holds h ON h.title_key = t.title_key;

-- Member 360 engagement across physical, digital, programs and feedback
CREATE OR REPLACE VIEW dw.v_member_engagement AS
SELECT m.member_key, m.card_number, m.membership_type, m.age_band, b.branch_code AS home_branch,
       COALESCE(l.loans, 0)            AS total_loans,
       l.last_loan_date,
       COALESCE(dg.digital_events, 0)  AS digital_events,
       COALESCE(fn.fines_total, 0)     AS fines_total,
       COALESCE(fb.feedback_count, 0)  AS feedback_count,
       fb.avg_rating,
       s.lapse_probability, s.risk_band, s.segment
FROM dw.dim_member m
LEFT JOIN dw.dim_branch b ON b.branch_key = m.home_branch_key
LEFT JOIN (SELECT member_key, COUNT(*) loans, MAX(d.full_date) last_loan_date
           FROM dw.fact_loans f JOIN dw.dim_date d ON d.date_key = f.checkout_date_key
           GROUP BY member_key) l ON l.member_key = m.member_key
LEFT JOIN (SELECT member_key, COUNT(*) digital_events FROM dw.fact_digital_activity GROUP BY member_key) dg
       ON dg.member_key = m.member_key
LEFT JOIN (SELECT member_key, SUM(amount) fines_total FROM dw.fact_fines GROUP BY member_key) fn
       ON fn.member_key = m.member_key
LEFT JOIN (SELECT member_key, COUNT(*) feedback_count, ROUND(AVG(rating), 2) avg_rating
           FROM dw.fact_feedback GROUP BY member_key) fb ON fb.member_key = m.member_key
LEFT JOIN dw.ml_member_scores s ON s.member_key = m.member_key;

-- Feedback sentiment by branch and topic
CREATE OR REPLACE VIEW dw.v_feedback_summary AS
SELECT b.branch_code, b.branch_name, f.topic,
       COUNT(*) AS submissions,
       ROUND(AVG(f.rating), 2) AS avg_rating,
       ROUND(AVG(f.sentiment_score), 3) AS avg_sentiment,
       ROUND(100.0 * AVG((f.sentiment_label = 'negative')::int), 1) AS pct_negative,
       ROUND(AVG(f.response_hours), 1) AS avg_response_hours
FROM dw.fact_feedback f JOIN dw.dim_branch b ON b.branch_key = f.branch_key
GROUP BY b.branch_code, b.branch_name, f.topic;

-- Program effectiveness
CREATE OR REPLACE VIEW dw.v_program_performance AS
SELECT b.branch_code, p.program_category, p.age_group, d.year,
       COUNT(*) AS sessions,
       SUM(a.attended) AS total_attendance,
       ROUND(AVG(a.attendance_rate) * 100, 1) AS avg_fill_rate_pct,
       ROUND(AVG(a.avg_survey_score), 2) AS avg_survey_score,
       ROUND(SUM(a.cost) / NULLIF(SUM(a.attended), 0), 2) AS cost_per_attendee
FROM dw.fact_program_attendance a
JOIN dw.dim_program p ON p.event_id = a.event_id
JOIN dw.dim_branch b ON b.branch_key = a.branch_key
JOIN dw.dim_date d   ON d.date_key = a.date_key
GROUP BY b.branch_code, p.program_category, p.age_group, d.year;

-- Physical vs digital usage trend
CREATE MATERIALIZED VIEW IF NOT EXISTS dw.mv_monthly_usage_mix AS
SELECT d.year, d.month,
       SUM(CASE WHEN src = 'physical' THEN n ELSE 0 END) AS physical_loans,
       SUM(CASE WHEN src = 'digital'  THEN n ELSE 0 END) AS digital_borrows
FROM (
    SELECT checkout_date_key AS date_key, 'physical' AS src, COUNT(*) AS n FROM dw.fact_loans GROUP BY 1
    UNION ALL
    SELECT date_key, 'digital', COUNT(*) FROM dw.fact_digital_activity
    WHERE event_type IN ('borrow_ebook', 'stream') GROUP BY 1
) u JOIN dw.dim_date d ON d.date_key = u.date_key
GROUP BY d.year, d.month;
