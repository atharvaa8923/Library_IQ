USE library_ops;
-- Multi-table join and aggregation
SELECT b.name, COUNT(l.loan_id) AS loans FROM branches b LEFT JOIN loans l ON b.branch_id=l.branch_id GROUP BY b.branch_id,b.name;
-- Nested subquery
SELECT title FROM titles WHERE title_id IN (SELECT title_id FROM copies WHERE status='ON_LOAN');
-- Correlated subquery
SELECT m.member_id, (SELECT COUNT(*) FROM loans l WHERE l.member_id=m.member_id) AS loan_count FROM members m;
-- UNION ALL across operational activity
SELECT member_id,'loan' AS activity FROM loans UNION ALL SELECT member_id,'hold' FROM holds;
-- Above-average fine amounts
SELECT fine_id,amount FROM fines WHERE amount > (SELECT AVG(amount) FROM fines);
SELECT * FROM v_open_loans LIMIT 10;
