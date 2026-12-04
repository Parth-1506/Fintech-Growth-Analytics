# STEP 6a: export clean tables for Power BI
# Run Steps 4 and 5 first (needs outputs_step4/channel_ecv.csv and rfm_users.csv).
# Run:  python 06_export_for_powerbi.py      -> creates the folder powerbi_data/

import os
import getpass
import pandas as pd
from sqlalchemy import create_engine
from sqlalchemy.engine import URL

# ---------- 1. Connect ----------
DB_NAME = "fintech_growth_analytics"      # change if your database name is different
password = getpass.getpass("PostgreSQL password: ")
engine = create_engine(URL.create("postgresql+psycopg2", username="postgres", password=password,
                                  host="localhost", port=5432, database=DB_NAME))
OUT = "powerbi_data"
os.makedirs(OUT, exist_ok=True)

# ---------- 2. One SQL query per table (all channel columns are named "channel") ----------
queries = {
    "fact_transactions": """
        SELECT txn_id, user_id, txn_ts::date AS txn_date, txn_ts, txn_type, category,
               merchant_id, payment_method, amount, status, revenue, cashback_amount, is_fraud_flag
        FROM transactions""",

    "dim_users": """
        SELECT u.user_id, u.install_date, u.signup_date, u.acquisition_channel AS channel,
               u.city_tier, u.device_os, u.age_group, u.kyc_completed, f.first_txn_date
        FROM users u
        LEFT JOIN (SELECT user_id, MIN(txn_ts)::date AS first_txn_date
                   FROM transactions WHERE status = 'success' GROUP BY user_id) f USING (user_id)""",

    "dim_merchants": "SELECT merchant_id, merchant_name, category, city_tier FROM merchants",

    "channel_spend": """
        SELECT month, acquisition_channel AS channel, installs, spend_inr FROM channel_spend""",

    # funnel: installs come from channel_spend, the other steps from app_events
    "funnel_by_channel": """
        SELECT acquisition_channel AS channel, 1 AS step_no, 'install' AS step, SUM(installs) AS users
        FROM channel_spend GROUP BY acquisition_channel
        UNION ALL
        SELECT u.acquisition_channel,
               CASE e.event_name WHEN 'signup' THEN 2 WHEN 'kyc_complete' THEN 3 WHEN 'add_money' THEN 4
                                 WHEN 'first_txn' THEN 5 WHEN 'repeat_txn' THEN 6 END,
               e.event_name, COUNT(DISTINCT e.user_id)
        FROM app_events e JOIN users u USING (user_id)
        WHERE e.event_name <> 'install'
        GROUP BY u.acquisition_channel, e.event_name""",

    # cohort retention in long format (one row per cohort and month_n)
    "cohort_retention": """
        WITH first_txn AS (
            SELECT user_id, DATE_TRUNC('month', MIN(txn_ts))::date AS cohort_month
            FROM transactions WHERE status = 'success' GROUP BY user_id),
        size AS (SELECT cohort_month, COUNT(*) AS cohort_users FROM first_txn GROUP BY cohort_month),
        activity AS (
            SELECT DISTINCT user_id, DATE_TRUNC('month', txn_ts)::date AS active_month
            FROM transactions WHERE status = 'success')
        SELECT f.cohort_month, s.cohort_users,
               ((EXTRACT(YEAR FROM a.active_month) * 12 + EXTRACT(MONTH FROM a.active_month))
              - (EXTRACT(YEAR FROM f.cohort_month) * 12 + EXTRACT(MONTH FROM f.cohort_month)))::int AS month_n,
               COUNT(*) AS active_users
        FROM first_txn f
        JOIN activity a USING (user_id)
        JOIN size s USING (cohort_month)
        GROUP BY f.cohort_month, s.cohort_users, 3
        ORDER BY 1, 3""",

    # A/B test: one row per experiment user (same query as Step 5)
    "ab_user_level": """
        SELECT e.user_id, e.variant, u.acquisition_channel AS channel,
               CASE WHEN f.first_ts::date <= e.assigned_date + 30 THEN 1 ELSE 0 END AS converted,
               COALESCE(f.cashback_amount, 0) AS cashback,
               COALESCE(f.is_fraud_flag, 0)   AS first_txn_fraud
        FROM experiment_assignments e
        JOIN users u USING (user_id)
        LEFT JOIN (SELECT DISTINCT ON (user_id) user_id, txn_ts AS first_ts, cashback_amount, is_fraud_flag
                   FROM transactions WHERE status = 'success'
                   ORDER BY user_id, txn_ts) f USING (user_id)""",
}

tables = {name: pd.read_sql(q, engine) for name, q in queries.items()}

# keep merchant_id as a whole number (blank for P2P, bills and recharges)
tables["fact_transactions"]["merchant_id"] = tables["fact_transactions"]["merchant_id"].astype("Int64")

# ---------- 3. Add the Step 4 results ----------
ecv = pd.read_csv("outputs_step4/channel_ecv.csv")
tables["channel_ecv"] = ecv.drop(columns="ltv_cac")                    # LTV:CAC is calculated in Power BI
tables["ab_user_level"] = tables["ab_user_level"].merge(
    ecv[["channel", "ecv_inr"]].rename(columns={"ecv_inr": "channel_ecv"}), on="channel")
tables["rfm_users"] = pd.read_csv("outputs_step4/rfm_users.csv")

# ---------- 4. Save ----------
for name, df in tables.items():
    df.to_csv(f"{OUT}/{name}.csv", index=False)
    print(f"{name:20s} {len(df):>9,} rows")
print(f"\nSaved in the folder: {OUT}/")