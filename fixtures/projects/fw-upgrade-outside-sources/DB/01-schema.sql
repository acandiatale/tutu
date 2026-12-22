-- Claims tables (applied by the DBA team; no build reads this folder).
CREATE TABLE CLAIM (
    CLAIM_NO   VARCHAR(20) PRIMARY KEY,
    HOLDER     VARCHAR(20) NOT NULL,
    AMOUNT     DECIMAL(15, 2) NOT NULL,
    STATUS     CHAR(1) DEFAULT 'O' NOT NULL
);
