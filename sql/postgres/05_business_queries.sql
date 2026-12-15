-- 1. Total physical circulation
SELECT COUNT(*) AS loans FROM dw.fact_loans;
-- 2. Branch circulation
SELECT b.branch_name,COUNT(*) AS loans FROM dw.fact_loans l JOIN dw.dim_branch b USING(branch_key) GROUP BY b.branch_name ORDER BY loans DESC;
-- 3. Overdue rate
SELECT AVG(is_overdue::int) AS overdue_rate FROM dw.fact_loans;
-- 4. Digital borrowing
SELECT COUNT(*) AS digital_borrows FROM dw.fact_digital_activity WHERE event_type IN ('borrow_ebook','stream');
-- 5. Top titles
SELECT t.title,COUNT(*) AS loans FROM dw.fact_loans l JOIN dw.dim_title t USING(title_key) GROUP BY t.title ORDER BY loans DESC,t.title LIMIT 10;
-- 6. Outstanding fines
SELECT SUM(amount-amount_paid) AS outstanding FROM dw.fact_fines WHERE NOT is_waived;
-- 7. Feedback by topic
SELECT topic,AVG(rating) AS avg_rating,COUNT(*) AS responses FROM dw.fact_feedback GROUP BY topic;
-- 8. Program attendance
SELECT SUM(attended) AS attendance FROM dw.fact_program_attendance;
-- 9. Waiting holds
SELECT COUNT(*) AS waiting FROM dw.fact_holds WHERE status='WAITING';
-- 10. High risk members
SELECT COUNT(*) AS high_risk FROM dw.ml_member_scores WHERE risk_band='High';
