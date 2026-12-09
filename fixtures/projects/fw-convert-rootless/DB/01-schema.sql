-- Parcel tables (applied by the DBA team; no build reads this folder).
CREATE TABLE TB_PARCEL (
    PARCEL_NO  VARCHAR(20) PRIMARY KEY,
    DEPOT      VARCHAR(20) NOT NULL,
    GRAMS      INT NOT NULL
);
