-- =====================================================================
-- LibraryIQ  |  MySQL operational database: library_ops
-- Integrated Library System (ILS) transactional data
-- =====================================================================
CREATE DATABASE IF NOT EXISTS library_ops CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE library_ops;

SET FOREIGN_KEY_CHECKS = 0;
DROP TABLE IF EXISTS audit_log, fines, holds, loans, copies, titles, publishers, authors, members, branches;
SET FOREIGN_KEY_CHECKS = 1;

CREATE TABLE branches (
    branch_id      INT AUTO_INCREMENT PRIMARY KEY,
    branch_code    VARCHAR(10)  NOT NULL UNIQUE,
    name           VARCHAR(100) NOT NULL,
    city           VARCHAR(60)  NOT NULL,
    region         VARCHAR(30)  NOT NULL,
    opened_date    DATE         NOT NULL,
    floor_area_sqm INT          CHECK (floor_area_sqm > 0),
    weekly_hours   DECIMAL(4,1) NOT NULL DEFAULT 48.0
) ENGINE=InnoDB;

CREATE TABLE members (
    member_id       INT AUTO_INCREMENT PRIMARY KEY,
    card_number     VARCHAR(14)  NOT NULL UNIQUE,
    first_name      VARCHAR(50)  NOT NULL,
    last_name       VARCHAR(50)  NOT NULL,
    email           VARCHAR(120),
    phone           VARCHAR(25),
    birth_year      SMALLINT     CHECK (birth_year BETWEEN 1900 AND 2030),
    home_branch_id  INT          NOT NULL,
    membership_type ENUM('ADULT','CHILD','TEEN','SENIOR','STUDENT') NOT NULL DEFAULT 'ADULT',
    join_date       DATE         NOT NULL,
    status          ENUM('ACTIVE','SUSPENDED','EXPIRED') NOT NULL DEFAULT 'ACTIVE',
    created_at      TIMESTAMP    DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_member_branch FOREIGN KEY (home_branch_id) REFERENCES branches(branch_id),
    INDEX idx_member_email (email),
    INDEX idx_member_branch (home_branch_id)
) ENGINE=InnoDB;

CREATE TABLE authors (
    author_id INT AUTO_INCREMENT PRIMARY KEY,
    full_name VARCHAR(120) NOT NULL,
    country   VARCHAR(60),
    UNIQUE KEY uq_author_name (full_name)
) ENGINE=InnoDB;

CREATE TABLE publishers (
    publisher_id INT AUTO_INCREMENT PRIMARY KEY,
    name         VARCHAR(120) NOT NULL UNIQUE
) ENGINE=InnoDB;

CREATE TABLE titles (
    title_id     INT AUTO_INCREMENT PRIMARY KEY,
    isbn13       CHAR(13)     NOT NULL UNIQUE,
    title        VARCHAR(255) NOT NULL,
    author_id    INT          NOT NULL,
    publisher_id INT          NOT NULL,
    category     VARCHAR(40)  NOT NULL,
    audience     ENUM('ADULT','TEEN','CHILDREN') NOT NULL DEFAULT 'ADULT',
    format       ENUM('PRINT','EBOOK','AUDIOBOOK','DVD') NOT NULL DEFAULT 'PRINT',
    pub_year     SMALLINT,
    language     VARCHAR(20)  NOT NULL DEFAULT 'English',
    list_price   DECIMAL(8,2) CHECK (list_price >= 0),
    CONSTRAINT fk_title_author FOREIGN KEY (author_id) REFERENCES authors(author_id),
    CONSTRAINT fk_title_publisher FOREIGN KEY (publisher_id) REFERENCES publishers(publisher_id),
    INDEX idx_title_category (category)
) ENGINE=InnoDB;

CREATE TABLE copies (
    copy_id       INT AUTO_INCREMENT PRIMARY KEY,
    title_id      INT          NOT NULL,
    branch_id     INT          NOT NULL,
    barcode       VARCHAR(20)  NOT NULL UNIQUE,
    acquired_date DATE         NOT NULL,
    status        ENUM('AVAILABLE','ON_LOAN','LOST','DAMAGED','WITHDRAWN') NOT NULL DEFAULT 'AVAILABLE',
    unit_cost     DECIMAL(8,2) CHECK (unit_cost >= 0),
    CONSTRAINT fk_copy_title  FOREIGN KEY (title_id)  REFERENCES titles(title_id),
    CONSTRAINT fk_copy_branch FOREIGN KEY (branch_id) REFERENCES branches(branch_id),
    INDEX idx_copy_status (status)
) ENGINE=InnoDB;

CREATE TABLE loans (
    loan_id       INT AUTO_INCREMENT PRIMARY KEY,
    copy_id       INT      NOT NULL,
    member_id     INT      NOT NULL,
    branch_id     INT      NOT NULL,              -- checkout branch
    checkout_date DATETIME NOT NULL,
    due_date      DATE     NOT NULL,
    return_date   DATETIME NULL,
    renewals      TINYINT  NOT NULL DEFAULT 0 CHECK (renewals BETWEEN 0 AND 5),
    channel       ENUM('DESK','SELF_CHECK','ONLINE') NOT NULL DEFAULT 'DESK',
    CONSTRAINT fk_loan_copy   FOREIGN KEY (copy_id)   REFERENCES copies(copy_id),
    CONSTRAINT fk_loan_member FOREIGN KEY (member_id) REFERENCES members(member_id),
    CONSTRAINT fk_loan_branch FOREIGN KEY (branch_id) REFERENCES branches(branch_id),
    CONSTRAINT chk_due CHECK (due_date >= DATE(checkout_date)),
    INDEX idx_loan_dates (checkout_date),
    INDEX idx_loan_open (return_date)
) ENGINE=InnoDB;

CREATE TABLE fines (
    fine_id       INT AUTO_INCREMENT PRIMARY KEY,
    loan_id       INT          NOT NULL,
    member_id     INT          NOT NULL,
    amount        DECIMAL(8,2) NOT NULL CHECK (amount >= 0),
    reason        ENUM('OVERDUE','LOST','DAMAGED') NOT NULL,
    assessed_date DATE         NOT NULL,
    paid_date     DATE         NULL,
    waived        BOOLEAN      NOT NULL DEFAULT FALSE,
    CONSTRAINT fk_fine_loan   FOREIGN KEY (loan_id)   REFERENCES loans(loan_id),
    CONSTRAINT fk_fine_member FOREIGN KEY (member_id) REFERENCES members(member_id)
) ENGINE=InnoDB;

CREATE TABLE holds (
    hold_id        INT AUTO_INCREMENT PRIMARY KEY,
    title_id       INT  NOT NULL,
    member_id      INT  NOT NULL,
    pickup_branch_id INT NOT NULL,
    request_date   DATE NOT NULL,
    fulfilled_date DATE NULL,
    status         ENUM('WAITING','READY','FULFILLED','CANCELLED','EXPIRED') NOT NULL DEFAULT 'WAITING',
    CONSTRAINT fk_hold_title  FOREIGN KEY (title_id)  REFERENCES titles(title_id),
    CONSTRAINT fk_hold_member FOREIGN KEY (member_id) REFERENCES members(member_id),
    CONSTRAINT fk_hold_branch FOREIGN KEY (pickup_branch_id) REFERENCES branches(branch_id)
) ENGINE=InnoDB;

CREATE TABLE audit_log (
    audit_id   BIGINT AUTO_INCREMENT PRIMARY KEY,
    table_name VARCHAR(40) NOT NULL,
    record_id  INT         NOT NULL,
    action     VARCHAR(20) NOT NULL,
    details    VARCHAR(255),
    logged_at  TIMESTAMP   DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB;
