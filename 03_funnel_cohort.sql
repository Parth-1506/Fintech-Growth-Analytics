-- =====================================================================
-- STEP 3: FUNNEL + COHORT ANALYSIS  |  PayWave Growth Analytics (PostgreSQL)
-- Run one query at a time (select it, then Ctrl+E Ctrl+E).
-- =====================================================================


-- =====================================================================
-- PART A: FUNNEL
-- Funnel order: install > signup > kyc_complete > add_money > first_txn > repeat_txn
-- =====================================================================

-- ---------------------------------------------------------------------
-- F1. Overall funnel with step conversion and drop-off
-- Business question: Where do we lose the most users?
-- Skills: CASE for step order, LAG for the previous step, window over the whole set
-- ---------------------------------------------------------------------
WITH step_counts AS (
    SELECT event_name, COUNT(DISTINCT user_id) AS users
    FROM app_events
    GROUP BY event_name
),
ordered AS (
    SELECT CASE event_name
               WHEN 'install'      THEN 1
               WHEN 'signup'       THEN 2
               WHEN 'kyc_complete' THEN 3
               WHEN 'add_money'    THEN 4
               WHEN 'first_txn'    THEN 5
               WHEN 'repeat_txn'   THEN 6
           END AS step_no,
           event_name AS step,
           users
    FROM step_counts
)
SELECT step_no,
       step,
       users,
       ROUND(100.0 * users / FIRST_VALUE(users) OVER (ORDER BY step_no), 1)       AS pct_of_installs,
       ROUND(100.0 * users / LAG(users) OVER (ORDER BY step_no), 1)               AS step_conversion_pct,
       LAG(users) OVER (ORDER BY step_no) - users                                  AS users_lost_at_step
FROM ordered
ORDER BY step_no;


-- ---------------------------------------------------------------------
-- F2. Funnel by acquisition channel (signup onward)
-- Business question: Which channels bring users who actually convert?
-- Note: app_events has no channel for installs that never signed up, so we
-- start at signup. Install-to-signup by channel is in F3 (uses channel_spend).
-- ---------------------------------------------------------------------
WITH user_steps AS (
    SELECT u.user_id,
           u.acquisition_channel,
           BOOL_OR(e.event_name = 'kyc_complete') AS did_kyc,
           BOOL_OR(e.event_name = 'add_money')    AS did_add,
           BOOL_OR(e.event_name = 'first_txn')    AS did_first,
           BOOL_OR(e.event_name = 'repeat_txn')   AS did_repeat
    FROM users u
    LEFT JOIN app_events e ON e.user_id = u.user_id
    GROUP BY u.user_id, u.acquisition_channel
)
SELECT acquisition_channel,
       COUNT(*)                                                     AS signups,
       ROUND(100.0 * COUNT(*) FILTER (WHERE did_kyc)    / COUNT(*), 1) AS kyc_pct,
       ROUND(100.0 * COUNT(*) FILTER (WHERE did_add)    / COUNT(*), 1) AS add_money_pct,
       ROUND(100.0 * COUNT(*) FILTER (WHERE did_first)  / COUNT(*), 1) AS first_txn_pct,
       ROUND(100.0 * COUNT(*) FILTER (WHERE did_repeat) / COUNT(*), 1) AS repeat_pct,
       ROUND(100.0 * COUNT(*) FILTER (WHERE did_repeat)
                   / NULLIF(COUNT(*) FILTER (WHERE did_first), 0), 1)  AS repeat_given_first_pct
FROM user_steps
GROUP BY acquisition_channel
ORDER BY first_txn_pct DESC;


-- ---------------------------------------------------------------------
-- F3. Install to signup by channel (installs come from channel_spend)
-- ---------------------------------------------------------------------
SELECT i.acquisition_channel,
       i.installs,
       s.signups,
       ROUND(100.0 * s.signups / i.installs, 1) AS install_to_signup_pct
FROM (SELECT acquisition_channel, SUM(installs) AS installs
      FROM channel_spend GROUP BY acquisition_channel) i
JOIN (SELECT acquisition_channel, COUNT(*) AS signups
      FROM users GROUP BY acquisition_channel) s
  USING (acquisition_channel)
ORDER BY install_to_signup_pct DESC;


-- ---------------------------------------------------------------------
-- F4. KYC completion by city tier and device (where is the KYC leak worst?)
-- ---------------------------------------------------------------------
SELECT city_tier,
       device_os,
       COUNT(*)                                   AS signups,
       ROUND(100.0 * AVG(kyc_completed), 1)       AS kyc_completion_pct
FROM users
GROUP BY city_tier, device_os
ORDER BY kyc_completion_pct;


-- ---------------------------------------------------------------------
-- F5. Time between funnel steps (median days)
-- Business question: How fast do converting users move? Where do they stall?
-- Skills: pivoting events with MIN() FILTER, PERCENTILE_CONT (median)
-- ---------------------------------------------------------------------
WITH t AS (
    SELECT user_id,
           MIN(event_timestamp) FILTER (WHERE event_name = 'signup')       AS t_signup,
           MIN(event_timestamp) FILTER (WHERE event_name = 'kyc_complete') AS t_kyc,
           MIN(event_timestamp) FILTER (WHERE event_name = 'add_money')    AS t_add,
           MIN(event_timestamp) FILTER (WHERE event_name = 'first_txn')    AS t_first,
           MIN(event_timestamp) FILTER (WHERE event_name = 'repeat_txn')   AS t_repeat
    FROM app_events
    GROUP BY user_id
)
SELECT 'signup > kyc'        AS step_gap,
       ROUND((PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM t_kyc - t_signup) / 86400))::numeric, 2) AS median_days
FROM t WHERE t_kyc IS NOT NULL
UNION ALL
SELECT 'kyc > add_money',
       ROUND((PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM t_add - t_kyc) / 86400))::numeric, 2)
FROM t WHERE t_add IS NOT NULL
UNION ALL
SELECT 'add_money > first_txn',
       ROUND((PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM t_first - t_add) / 86400))::numeric, 2)
FROM t WHERE t_first IS NOT NULL
UNION ALL
SELECT 'first_txn > repeat_txn',
       ROUND((PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM t_repeat - t_first) / 86400))::numeric, 2)
FROM t WHERE t_repeat IS NOT NULL;


-- =====================================================================
-- PART B: COHORT ANALYSIS
-- Cohort = month of a user's FIRST successful transaction (activation month).
-- month_n = months since that first transaction (0 = the cohort month itself).
-- =====================================================================

-- ---------------------------------------------------------------------
-- C1. Retention heatmap, summary view (months 0, 1, 2, 3, 6, 9, 12)
-- Business question: How quickly do activated users churn, and are newer cohorts better?
-- A user is "retained in month n" if they made at least one successful txn in that month.
-- ---------------------------------------------------------------------
WITH first_txn AS (
    SELECT user_id, DATE_TRUNC('month', MIN(txn_ts))::date AS cohort_month
    FROM transactions
    WHERE status = 'success'
    GROUP BY user_id
),
cohort_size AS (
    SELECT cohort_month, COUNT(*) AS cohort_users
    FROM first_txn GROUP BY cohort_month
),
activity AS (
    SELECT DISTINCT user_id, DATE_TRUNC('month', txn_ts)::date AS active_month
    FROM transactions
    WHERE status = 'success'
),
retention AS (
    SELECT f.cohort_month,
           ((EXTRACT(YEAR FROM a.active_month) * 12 + EXTRACT(MONTH FROM a.active_month))
          - (EXTRACT(YEAR FROM f.cohort_month) * 12 + EXTRACT(MONTH FROM f.cohort_month)))::int AS month_n,
           COUNT(*) AS active_users
    FROM first_txn f
    JOIN activity a USING (user_id)
    GROUP BY 1, 2
)
SELECT r.cohort_month,
       c.cohort_users,
       MAX(CASE WHEN month_n = 1  THEN ROUND(100.0 * active_users / cohort_users, 1) END) AS m1,
       MAX(CASE WHEN month_n = 2  THEN ROUND(100.0 * active_users / cohort_users, 1) END) AS m2,
       MAX(CASE WHEN month_n = 3  THEN ROUND(100.0 * active_users / cohort_users, 1) END) AS m3,
       MAX(CASE WHEN month_n = 6  THEN ROUND(100.0 * active_users / cohort_users, 1) END) AS m6,
       MAX(CASE WHEN month_n = 9  THEN ROUND(100.0 * active_users / cohort_users, 1) END) AS m9,
       MAX(CASE WHEN month_n = 12 THEN ROUND(100.0 * active_users / cohort_users, 1) END) AS m12
FROM retention r
JOIN cohort_size c USING (cohort_month)
GROUP BY r.cohort_month, c.cohort_users
ORDER BY r.cohort_month;
-- NULL = that month has not happened yet for the cohort (not zero retention).
-- For Power BI: remove the pivot and return (cohort_month, month_n, active_users,
-- retention_pct) as rows, which is the long format a heatmap matrix needs.


-- ---------------------------------------------------------------------
-- C2. Month-1 / month-3 / month-6 retention by acquisition channel
-- Business question: Do channels differ in how long users stay?
-- Only users old enough to have been observed at that month are counted.
-- ---------------------------------------------------------------------
WITH last_m AS (
    SELECT DATE_TRUNC('month', MAX(txn_ts))::date AS m FROM transactions
),
f AS (
    SELECT t.user_id, u.acquisition_channel,
           DATE_TRUNC('month', MIN(t.txn_ts))::date AS cohort_month
    FROM transactions t
    JOIN users u USING (user_id)
    WHERE t.status = 'success'
    GROUP BY t.user_id, u.acquisition_channel
),
act AS (
    SELECT DISTINCT user_id, DATE_TRUNC('month', txn_ts)::date AS active_month
    FROM transactions WHERE status = 'success'
)
SELECT f.acquisition_channel,
       COUNT(*) AS activated_users,
       ROUND(100.0 * COUNT(a1.user_id) FILTER (WHERE (f.cohort_month + INTERVAL '1 month')::date <= l.m)
           / NULLIF(COUNT(*) FILTER (WHERE (f.cohort_month + INTERVAL '1 month')::date <= l.m), 0), 1) AS m1_retention_pct,
       ROUND(100.0 * COUNT(a3.user_id) FILTER (WHERE (f.cohort_month + INTERVAL '3 month')::date <= l.m)
           / NULLIF(COUNT(*) FILTER (WHERE (f.cohort_month + INTERVAL '3 month')::date <= l.m), 0), 1) AS m3_retention_pct,
       ROUND(100.0 * COUNT(a6.user_id) FILTER (WHERE (f.cohort_month + INTERVAL '6 month')::date <= l.m)
           / NULLIF(COUNT(*) FILTER (WHERE (f.cohort_month + INTERVAL '6 month')::date <= l.m), 0), 1) AS m6_retention_pct
FROM f
CROSS JOIN last_m l
LEFT JOIN act a1 ON a1.user_id = f.user_id AND a1.active_month = (f.cohort_month + INTERVAL '1 month')::date
LEFT JOIN act a3 ON a3.user_id = f.user_id AND a3.active_month = (f.cohort_month + INTERVAL '3 month')::date
LEFT JOIN act a6 ON a6.user_id = f.user_id AND a6.active_month = (f.cohort_month + INTERVAL '6 month')::date
GROUP BY f.acquisition_channel
ORDER BY m3_retention_pct DESC;


-- ---------------------------------------------------------------------
-- C3. Cumulative net revenue per activated user, by channel (preview of ECV)
-- Net revenue = fee revenue minus cashback paid.
-- Business question: How many months until a user "pays back", and how much is earned by month 6/12?
-- Only users observable at month n are included, so no cohort is penalised for being young.
-- ---------------------------------------------------------------------
WITH last_m AS (
    SELECT DATE_TRUNC('month', MAX(txn_ts))::date AS m FROM transactions
),
fu AS (
    SELECT t.user_id, u.acquisition_channel,
           DATE_TRUNC('month', MIN(t.txn_ts))::date AS cohort_month
    FROM transactions t
    JOIN users u USING (user_id)
    WHERE t.status = 'success'
    GROUP BY t.user_id, u.acquisition_channel
),
um AS (   -- net revenue per user per months-since-activation
    SELECT t.user_id,
           ((EXTRACT(YEAR FROM t.txn_ts) * 12 + EXTRACT(MONTH FROM t.txn_ts))
          - (EXTRACT(YEAR FROM fu.cohort_month) * 12 + EXTRACT(MONTH FROM fu.cohort_month)))::int AS month_n,
           SUM(t.revenue - t.cashback_amount) AS net_rev
    FROM transactions t
    JOIN fu USING (user_id)
    WHERE t.status = 'success'
    GROUP BY 1, 2
),
grid AS (   -- one row per user per month_n they are old enough to have reached
    SELECT fu.user_id, fu.acquisition_channel, n
    FROM fu
    CROSS JOIN last_m l
    CROSS JOIN generate_series(0, 17) AS n
    WHERE (fu.cohort_month + n * INTERVAL '1 month')::date <= l.m
)
SELECT g.acquisition_channel,
       g.n                                                        AS months_since_activation,
       COUNT(DISTINCT g.user_id)                                  AS users_observed,
       ROUND(SUM(COALESCE(um.net_rev, 0)) / COUNT(DISTINCT g.user_id), 1) AS cum_net_revenue_per_user
FROM grid g
LEFT JOIN um ON um.user_id = g.user_id AND um.month_n <= g.n
WHERE g.n IN (0, 1, 3, 6, 9, 12)
GROUP BY g.acquisition_channel, g.n
ORDER BY g.acquisition_channel, g.n;