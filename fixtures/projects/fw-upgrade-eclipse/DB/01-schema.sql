-- Ledger tables (applied by the DBA team; no build reads this folder).
CREATE TABLE LEDGER_ENTRY (
    ENTRY_NO   VARCHAR(20) PRIMARY KEY,
    ACCOUNT    VARCHAR(20) NOT NULL,
    AMOUNT     DECIMAL(15, 2) NOT NULL,
    STATUS     CHAR(1) DEFAULT 'O' NOT NULL
);
