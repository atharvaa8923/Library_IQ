-- =====================================================================
-- LibraryIQ | MySQL views, functions, stored procedures and triggers
-- Run with the mysql client (uses DELIMITER) or via data_gen/seed_mysql.py
-- =====================================================================
USE library_ops;

-- ---------------------------- VIEWS ----------------------------------
CREATE OR REPLACE VIEW v_open_loans AS
SELECT l.loan_id, l.checkout_date, l.due_date, m.card_number,
       CONCAT(m.first_name, ' ', m.last_name) AS member_name,
       t.title, t.isbn13, b.branch_code,
       GREATEST(DATEDIFF(CURDATE(), l.due_date), 0) AS days_overdue
FROM loans l
JOIN members m  ON m.member_id = l.member_id
JOIN copies c   ON c.copy_id = l.copy_id
JOIN titles t   ON t.title_id = c.title_id
JOIN branches b ON b.branch_id = l.branch_id
WHERE l.return_date IS NULL;

CREATE OR REPLACE VIEW v_branch_monthly_circulation AS
SELECT b.branch_code, b.name AS branch_name,
       DATE_FORMAT(l.checkout_date, '%Y-%m') AS month,
       COUNT(*) AS checkouts,
       COUNT(DISTINCT l.member_id) AS unique_borrowers
FROM loans l JOIN branches b ON b.branch_id = l.branch_id
GROUP BY b.branch_code, b.name, DATE_FORMAT(l.checkout_date, '%Y-%m');

CREATE OR REPLACE VIEW v_member_outstanding_fines AS
SELECT m.member_id, m.card_number, SUM(f.amount) AS outstanding
FROM fines f JOIN members m ON m.member_id = f.member_id
WHERE f.paid_date IS NULL AND f.waived = FALSE
GROUP BY m.member_id, m.card_number;

-- ---------------------------- FUNCTIONS ------------------------------
DROP FUNCTION IF EXISTS fn_overdue_fine;
DELIMITER $$
CREATE FUNCTION fn_overdue_fine(p_due DATE, p_returned DATETIME, p_type VARCHAR(10))
RETURNS DECIMAL(8,2) DETERMINISTIC
BEGIN
    -- 0.25/day, children and seniors are fine-free, cap of 10.00 per item
    DECLARE v_days INT;
    IF p_type IN ('CHILD','SENIOR') THEN RETURN 0.00; END IF;
    SET v_days = DATEDIFF(DATE(COALESCE(p_returned, NOW())), p_due);
    IF v_days <= 0 THEN RETURN 0.00; END IF;
    RETURN LEAST(v_days * 0.25, 10.00);
END$$
DELIMITER ;

DROP FUNCTION IF EXISTS fn_member_borrow_limit;
DELIMITER $$
CREATE FUNCTION fn_member_borrow_limit(p_member_id INT)
RETURNS INT READS SQL DATA
BEGIN
    DECLARE v_type VARCHAR(10);
    SELECT membership_type INTO v_type FROM members WHERE member_id = p_member_id;
    RETURN CASE v_type WHEN 'CHILD' THEN 10 WHEN 'TEEN' THEN 15 ELSE 30 END;
END$$
DELIMITER ;

-- ---------------------------- PROCEDURES -----------------------------
DROP PROCEDURE IF EXISTS sp_checkout;
DELIMITER $$
CREATE PROCEDURE sp_checkout(IN p_copy_id INT, IN p_member_id INT, IN p_branch_id INT, OUT p_loan_id INT)
BEGIN
    DECLARE v_status VARCHAR(12);
    DECLARE v_open INT;
    DECLARE v_mstatus VARCHAR(12);
    DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;

    START TRANSACTION;
    SELECT status INTO v_status FROM copies WHERE copy_id = p_copy_id FOR UPDATE;
    SELECT status INTO v_mstatus FROM members WHERE member_id = p_member_id;
    SELECT COUNT(*) INTO v_open FROM loans WHERE member_id = p_member_id AND return_date IS NULL;

    IF v_status IS NULL OR v_status <> 'AVAILABLE' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Copy is not available';
    END IF;
    IF v_mstatus <> 'ACTIVE' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Member account is not active';
    END IF;
    IF v_open >= fn_member_borrow_limit(p_member_id) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Borrowing limit reached';
    END IF;

    INSERT INTO loans(copy_id, member_id, branch_id, checkout_date, due_date, channel)
    VALUES (p_copy_id, p_member_id, p_branch_id, NOW(), DATE_ADD(CURDATE(), INTERVAL 21 DAY), 'DESK');
    SET p_loan_id = LAST_INSERT_ID();
    COMMIT;
END$$
DELIMITER ;

DROP PROCEDURE IF EXISTS sp_return;
DELIMITER $$
CREATE PROCEDURE sp_return(IN p_loan_id INT)
BEGIN
    UPDATE loans SET return_date = NOW() WHERE loan_id = p_loan_id AND return_date IS NULL;
    IF ROW_COUNT() = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Loan not found or already returned';
    END IF;
END$$
DELIMITER ;

DROP PROCEDURE IF EXISTS sp_branch_report;
DELIMITER $$
CREATE PROCEDURE sp_branch_report(IN p_from DATE, IN p_to DATE)
BEGIN
    SELECT b.branch_code, b.name,
           COUNT(l.loan_id) AS checkouts,
           COUNT(DISTINCT l.member_id) AS borrowers,
           ROUND(AVG(DATEDIFF(COALESCE(l.return_date, NOW()), l.checkout_date)), 1) AS avg_loan_days
    FROM branches b
    LEFT JOIN loans l ON l.branch_id = b.branch_id AND l.checkout_date BETWEEN p_from AND p_to
    GROUP BY b.branch_code, b.name
    ORDER BY checkouts DESC;
END$$
DELIMITER ;

-- ---------------------------- TRIGGERS -------------------------------
DROP TRIGGER IF EXISTS trg_members_before_insert;
DELIMITER $$
CREATE TRIGGER trg_members_before_insert BEFORE INSERT ON members
FOR EACH ROW
BEGIN
    SET NEW.email = LOWER(TRIM(NEW.email));
    IF NEW.email IS NOT NULL AND NEW.email NOT LIKE '%_@_%._%' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Invalid email address';
    END IF;
END$$
DELIMITER ;

DROP TRIGGER IF EXISTS trg_loans_after_insert;
DELIMITER $$
CREATE TRIGGER trg_loans_after_insert AFTER INSERT ON loans
FOR EACH ROW
BEGIN
    IF NEW.return_date IS NULL THEN
        UPDATE copies SET status = 'ON_LOAN' WHERE copy_id = NEW.copy_id;
    END IF;
    INSERT INTO audit_log(table_name, record_id, action, details)
    VALUES ('loans', NEW.loan_id, 'CHECKOUT', CONCAT('copy=', NEW.copy_id, ' member=', NEW.member_id));
END$$
DELIMITER ;

DROP TRIGGER IF EXISTS trg_loans_after_return;
DELIMITER $$
CREATE TRIGGER trg_loans_after_return AFTER UPDATE ON loans
FOR EACH ROW
BEGIN
    DECLARE v_fine DECIMAL(8,2);
    DECLARE v_type VARCHAR(10);
    IF OLD.return_date IS NULL AND NEW.return_date IS NOT NULL THEN
        UPDATE copies SET status = 'AVAILABLE' WHERE copy_id = NEW.copy_id;
        SELECT membership_type INTO v_type FROM members WHERE member_id = NEW.member_id;
        SET v_fine = fn_overdue_fine(NEW.due_date, NEW.return_date, v_type);
        IF v_fine > 0 THEN
            INSERT INTO fines(loan_id, member_id, amount, reason, assessed_date)
            VALUES (NEW.loan_id, NEW.member_id, v_fine, 'OVERDUE', CURDATE());
        END IF;
        INSERT INTO audit_log(table_name, record_id, action, details)
        VALUES ('loans', NEW.loan_id, 'RETURN', CONCAT('fine=', v_fine));
    END IF;
END$$
DELIMITER ;
