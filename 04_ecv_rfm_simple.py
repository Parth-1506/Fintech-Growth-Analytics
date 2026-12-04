# STEP 4 (simple version): ECV by channel + RFM segments
# Run:  python 04_ecv_rfm_simple.py

import os
import getpass
import numpy as np
import pandas as pd
from sqlalchemy import create_engine
from sqlalchemy.engine import URL

pd.set_option("display.width", 200)          # show all columns when printing
pd.set_option("display.max_columns", 20)

# ---------- 1. Connect to PostgreSQL ----------
DB_NAME = "fintech_growth_analytics"      # change if your database name is different
password = getpass.getpass("PostgreSQL password: ")
engine = create_engine(URL.create("postgresql+psycopg2", username="postgres", password=password,
                                  host="localhost", port=5432, database=DB_NAME))

# ---------- 2. Load data ----------
users = pd.read_sql("SELECT user_id, acquisition_channel AS channel FROM users", engine)
tx = pd.read_sql("SELECT user_id, txn_ts, amount, revenue FROM transactions WHERE status = 'success'", engine)
spend = pd.read_sql("SELECT acquisition_channel AS channel, SUM(spend_inr) AS spend "
                    "FROM channel_spend GROUP BY 1", engine)

tx = tx.merge(users, on="user_id")                           # add channel to every transaction
tx["txn_ts"] = pd.to_datetime(tx["txn_ts"])
tx["month"] = tx.txn_ts.dt.year * 12 + tx.txn_ts.dt.month    # month as a number
tx["month_n"] = tx.month - tx.groupby("user_id").month.transform("min")   # months since first txn

# ---------- 3. ECV by channel ----------
# ECV (12 months) = revenue per active month x expected active months x margin
MARGIN = 0.70                                                # assumption: 70% of fee revenue is profit

# use only users who have had at least 12 months to be observed
first_month = tx.groupby("user_id").month.min()
old_users = first_month[first_month <= tx.month.max() - 12].index
old = tx[tx.user_id.isin(old_users) & (tx.month_n <= 12)]

users_per_channel = old.groupby("channel").user_id.nunique()
active = old.groupby(["channel", "month_n"]).user_id.nunique().unstack(0)   # active users per month_n
retention = active / users_per_channel                                      # share still active
print("Retention (share of users active in month n):")
print(retention.loc[[1, 3, 6, 12]].round(2), "\n")

expected_months = retention.sum()                            # active months per user in first year
arpu = old.groupby("channel").revenue.sum() / active.sum()   # fee revenue per active user-month
ecv = arpu * expected_months * MARGIN

# acquisition cost per activated user = marketing spend / users who made a first transaction
activated = tx.groupby("channel").user_id.nunique()
cac = spend.set_index("channel").spend / activated

result = pd.DataFrame({"arpu_per_active_month": arpu, "expected_active_months": expected_months,
                       "ecv_inr": ecv, "cac_inr": cac})
result["ltv_cac"] = result.ecv_inr / result.cac_inr
result = result.sort_values("ecv_inr", ascending=False).round(2)
print("ECV vs CAC by channel:")
print(result, "\n")

os.makedirs("outputs_step4", exist_ok=True)
result.to_csv("outputs_step4/channel_ecv.csv", index_label="channel")

# ---------- 4. RFM segments ----------
today = tx.txn_ts.max().normalize() + pd.Timedelta(days=1)
rfm = tx.groupby("user_id").agg(last_txn=("txn_ts", "max"), frequency=("txn_ts", "size"),
                                monetary=("amount", "sum"), revenue=("revenue", "sum"))
rfm["recency_days"] = (today - rfm.last_txn).dt.days

# scores from 1 to 5 (5 = best)
rfm["R"] = pd.qcut(rfm.recency_days.rank(method="first"), 5, labels=[5, 4, 3, 2, 1]).astype(int)
rfm["F"] = pd.qcut(rfm.frequency.rank(method="first"), 5, labels=[1, 2, 3, 4, 5]).astype(int)

rules = [(rfm.R >= 4) & (rfm.F >= 4),     # recent and frequent
         (rfm.R >= 3) & (rfm.F >= 3),     # fairly recent and frequent
         (rfm.R <= 2) & (rfm.F >= 3),     # frequent in the past, now silent
         (rfm.R >= 3)]                    # recent but low usage
names = ["Champions", "Loyal", "Lapsed high-value", "New / low usage"]
rfm["segment"] = np.select(rules, names, default="Lost")

summary = rfm.groupby("segment").agg(users=("revenue", "size"), avg_recency_days=("recency_days", "mean"),
                                     avg_frequency=("frequency", "mean"), revenue=("revenue", "sum"))
summary["pct_users"] = 100 * summary.users / summary.users.sum()
summary["pct_revenue"] = 100 * summary.revenue / summary.revenue.sum()
print("RFM segments:")
print(summary.sort_values("revenue", ascending=False).round(1))

summary.round(1).to_csv("outputs_step4/rfm_summary.csv")
rfm.join(users.set_index("user_id").channel).drop(columns="last_txn").to_csv("outputs_step4/rfm_users.csv")
print("\nSaved files in the outputs_step4 folder.")