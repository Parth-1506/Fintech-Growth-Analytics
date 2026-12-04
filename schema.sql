-- =====================================================================
-- PayWave Growth Analytics | PostgreSQL schema + load + smoke test
-- Run:  psql -d paywave -f schema.sql   (from the folder containing /data)
-- MySQL users: replace \copy with LOAD DATA LOCAL INFILE, and DATE/TIMESTAMP types stay the same.
-- =====================================================================

DROP TABLE IF EXISTS app_events, transactions, experiment_assignments,
                     channel_spend, merchants, users CASCADE;

CREATE TABLE users (
    user_id              BIGINT PRIMARY KEY,
    install_date         DATE NOT NULL,
    signup_date          DATE NOT NULL,
    acquisition_channel  VARCHAR(20) NOT NULL,
    city_tier            VARCHAR(10),
    device_os            VARCHAR(10),
    age_group            VARCHAR(10),
    kyc_completed        SMALLINT NOT NULL
);

CREATE TABLE merchants (
    merchant_id    INT PRIMARY KEY,
    merchant_name  VARCHAR(50),
    category       VARCHAR(20),
    city_tier      VARCHAR(10)
);

CREATE TABLE transactions (
    txn_id           BIGINT PRIMARY KEY,
    user_id          BIGINT NOT NULL REFERENCES users(user_id),
    txn_ts           TIMESTAMP NOT NULL,
    txn_type         VARCHAR(20) NOT NULL,   -- merchant_payment | p2p_transfer | bill_payment | recharge
    category         VARCHAR(20),
    merchant_id      INT REFERENCES merchants(merchant_id),
    payment_method   VARCHAR(10),            -- UPI | wallet | card
    amount           NUMERIC(12,2) NOT NULL, -- GMV basis (count only status='success')
    status           VARCHAR(10) NOT NULL,   -- success | failed
    revenue          NUMERIC(12,2) NOT NULL, -- platform fee earned
    cashback_amount  NUMERIC(8,2) NOT NULL,  -- promo cost
    is_fraud_flag    SMALLINT NOT NULL
);

CREATE TABLE app_events (
    event_id         BIGINT PRIMARY KEY,
    user_id          BIGINT NOT NULL,        -- includes installs that never signed up
    event_name       VARCHAR(20) NOT NULL,   -- install | signup | kyc_complete | add_money | first_txn | repeat_txn
    event_timestamp  TIMESTAMP NOT NULL
);

CREATE TABLE experiment_assignments (
    user_id          BIGINT PRIMARY KEY REFERENCES users(user_id),
    experiment_name  VARCHAR(40) NOT NULL,
    variant          VARCHAR(10) NOT NULL,   -- control | treatment
    assigned_date    DATE NOT NULL
);

CREATE TABLE channel_spend (
    month                DATE NOT NULL,
    acquisition_channel  VARCHAR(20) NOT NULL,
    installs             INT NOT NULL,
    spend_inr            NUMERIC(14,0) NOT NULL,
    PRIMARY KEY (month, acquisition_channel)
);

-- ---------- load (order matters because of foreign keys) ----------
\copy users                  FROM 'data/users.csv'                  CSV HEADER
\copy merchants              FROM 'data/merchants.csv'              CSV HEADER
\copy transactions           FROM 'data/transactions.csv'           CSV HEADER
\copy app_events             FROM 'data/app_events.csv'             CSV HEADER
\copy experiment_assignments FROM 'data/experiment_assignments.csv' CSV HEADER
\copy channel_spend          FROM 'data/channel_spend.csv'          CSV HEADER

-- ---------- indexes for the analytical queries ----------
CREATE INDEX idx_txn_user_ts  ON transactions(user_id, txn_ts);
CREATE INDEX idx_txn_ts       ON transactions(txn_ts);
CREATE INDEX idx_evt_user     ON app_events(user_id, event_name);
CREATE INDEX idx_users_signup ON users(signup_date);

-- ---------- smoke test: monthly GMV, revenue, take rate, active users ----------
SELECT DATE_TRUNC('month', txn_ts)::date                    AS month,
       COUNT(*)                                             AS successful_txns,
       COUNT(DISTINCT user_id)                              AS active_users,
       ROUND(SUM(amount))                                   AS gmv_inr,
       ROUND(SUM(revenue))                                  AS revenue_inr,
       ROUND(100.0 * SUM(revenue) / SUM(amount), 2)         AS take_rate_pct,
       ROUND(AVG(amount), 0)                                AS aov_inr
FROM transactions
WHERE status = 'success'
GROUP BY 1
ORDER BY 1;
