-- =====================================================================
-- STEP 2: CORE BUSINESS KPIs  |  PayWave Growth Analytics (PostgreSQL)
-- Rule used everywhere: GMV and revenue count ONLY status = 'success'.
-- Run each query one at a time (select it, then Ctrl+E Ctrl+E in SQLTools).
-- =====================================================================


-- ---------------------------------------------------------------------
-- Q1. Monthly GMV with month-over-month growth
-- Business question: Is the business growing, and is growth slowing?
-- Skills: CTE, LAG window function, NULLIF to avoid divide-by-zero
-- ---------------------------------------------------------------------

WITH monthly AS (
    SELECT DATE_TRUNC('month', txn_ts)::date AS month,
           SUM(amount)  AS gmv,
           SUM(revenue) AS revenue
    FROM transactions
    WHERE status = 'success'
    GROUP BY 1
)
SELECT month,
       ROUND(gmv)                                                      AS gmv_inr,
       ROUND(100.0 * (gmv - LAG(gmv) OVER (ORDER BY month))
             / NULLIF(LAG(gmv) OVER (ORDER BY month), 0), 1)           AS gmv_mom_growth_pct,
       ROUND(SUM(gmv) OVER (ORDER BY month))                           AS cumulative_gmv_inr
FROM monthly
ORDER BY month;


-- ---------------------------------------------------------------------
-- Q2. Monthly active users (MAU), ARPU and transactions per active user
-- Business question: Is growth coming from more users or more usage per user?
-- ---------------------------------------------------------------------
SELECT DATE_TRUNC('month', txn_ts)::date                     AS month,
       COUNT(DISTINCT user_id)                               AS mau,
       ROUND(SUM(amount) / COUNT(DISTINCT user_id))          AS gmv_per_active_user,
       ROUND(SUM(revenue) / COUNT(DISTINCT user_id), 2)      AS arpu_inr,
       ROUND(COUNT(*)::numeric / COUNT(DISTINCT user_id), 1) AS txns_per_active_user
FROM transactions
WHERE status = 'success'
GROUP BY 1
ORDER BY 1;


-- ---------------------------------------------------------------------
-- Q3. GMV, revenue and take rate by transaction type
-- Business question: Which products earn money? (P2P has GMV but zero revenue)
-- ---------------------------------------------------------------------
SELECT txn_type,
       COUNT(*)                                              AS txns,
       ROUND(SUM(amount))                                    AS gmv_inr,
       ROUND(100.0 * SUM(amount) / SUM(SUM(amount)) OVER (), 1)   AS gmv_share_pct,
       ROUND(SUM(revenue))                                   AS revenue_inr,
       ROUND(100.0 * SUM(revenue) / SUM(SUM(revenue)) OVER (), 1) AS revenue_share_pct,
       ROUND(100.0 * SUM(revenue) / SUM(amount), 2)          AS take_rate_pct,
       ROUND(AVG(amount))                                    AS aov_inr
FROM transactions
WHERE status = 'success'
GROUP BY txn_type
ORDER BY revenue_inr DESC;


-- ---------------------------------------------------------------------
-- Q4. GMV by acquisition channel: who brings the value?
-- Business question: Do all channels deserve the same marketing budget?
-- Note: users_acquired counts everyone who signed up, transacting_users only
-- those who ever paid, so GMV per acquired user shows true channel quality.
-- ---------------------------------------------------------------------
SELECT u.acquisition_channel,
       COUNT(DISTINCT u.user_id)                                AS users_acquired,
       COUNT(DISTINCT t.user_id)                                AS transacting_users,
       ROUND(100.0 * COUNT(DISTINCT t.user_id) / COUNT(DISTINCT u.user_id), 1) AS pct_ever_transacted,
       ROUND(COALESCE(SUM(t.amount), 0))                        AS gmv_inr,
       ROUND(COALESCE(SUM(t.revenue), 0))                       AS revenue_inr,
       ROUND(COALESCE(SUM(t.amount), 0) / COUNT(DISTINCT u.user_id)) AS gmv_per_acquired_user,
       ROUND(COALESCE(SUM(t.revenue), 0) / COUNT(DISTINCT u.user_id), 1) AS revenue_per_acquired_user
FROM users u
LEFT JOIN transactions t
       ON t.user_id = u.user_id AND t.status = 'success'
GROUP BY u.acquisition_channel
ORDER BY revenue_per_acquired_user DESC;


-- ---------------------------------------------------------------------
-- Q5. Category mix and the top 10 merchants by GMV
-- Business question: Where should the merchant partnerships team focus?
-- ---------------------------------------------------------------------
-- 5a. Merchant categories
SELECT category,
       COUNT(*)                                  AS txns,
       ROUND(SUM(amount))                        AS gmv_inr,
       ROUND(AVG(amount))                        AS aov_inr
FROM transactions
WHERE status = 'success' AND txn_type = 'merchant_payment'
GROUP BY category
ORDER BY gmv_inr DESC;

-- 5b. Top 10 merchants (RANK window function)
SELECT *
FROM (
    SELECT m.merchant_name,
           m.category,
           ROUND(SUM(t.amount))                          AS gmv_inr,
           COUNT(DISTINCT t.user_id)                     AS unique_customers,
           RANK() OVER (ORDER BY SUM(t.amount) DESC)     AS gmv_rank
    FROM transactions t
    JOIN merchants m ON m.merchant_id = t.merchant_id
    WHERE t.status = 'success'
    GROUP BY m.merchant_name, m.category
) ranked
WHERE gmv_rank <= 10
ORDER BY gmv_rank;


-- ---------------------------------------------------------------------
-- Q6. Payment failure rate by payment method
-- Business question: Is any payment rail hurting the user experience?
-- (Here the denominator is ALL attempted transactions, not just successes.)
-- ---------------------------------------------------------------------
SELECT payment_method,
       COUNT(*)                                                      AS attempts,
       SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END)            AS failed,
       ROUND(100.0 * AVG(CASE WHEN status = 'failed' THEN 1 ELSE 0 END), 2) AS failure_rate_pct
FROM transactions
GROUP BY payment_method
ORDER BY failure_rate_pct DESC;


-- ---------------------------------------------------------------------
-- Q7. Executive KPI summary: one row for the dashboard header cards
-- ---------------------------------------------------------------------
SELECT ROUND(SUM(t.amount))                                      AS total_gmv_inr,
       ROUND(SUM(t.revenue))                                     AS total_revenue_inr,
       ROUND(100.0 * SUM(t.revenue) / SUM(t.amount), 2)          AS overall_take_rate_pct,
       COUNT(DISTINCT t.user_id)                                 AS transacting_users,
       (SELECT COUNT(*) FROM users)                              AS registered_users,
       ROUND(AVG(t.amount))                                      AS aov_inr,
       ROUND(100.0 * SUM(t.is_fraud_flag) / COUNT(*), 2)         AS fraud_flag_rate_pct,
       ROUND(SUM(t.cashback_amount))                             AS total_cashback_cost_inr
FROM transactions t
WHERE t.status = 'success';