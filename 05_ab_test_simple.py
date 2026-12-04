# STEP 5 (simple version): A/B test of the new-user cashback offer
# Run Step 4 first (this file reads outputs_step4/channel_ecv.csv).
# Run:  python 05_ab_test_simple.py

import getpass
import numpy as np
import pandas as pd
from scipy import stats
from statsmodels.stats.proportion import proportions_ztest
from sqlalchemy import create_engine
from sqlalchemy.engine import URL

pd.set_option("display.width", 200)

# ---------- 1. Connect ----------
DB_NAME = "fintech_growth_analytics"      # change if your database name is different
password = getpass.getpass("PostgreSQL password: ")
engine = create_engine(URL.create("postgresql+psycopg2", username="postgres", password=password,
                                  host="localhost", port=5432, database=DB_NAME))

# ---------- 2. Load one row per experiment user ----------
# converted = made a first successful transaction within 30 days of signup
query = """
SELECT e.user_id, e.variant, u.acquisition_channel AS channel,
       CASE WHEN f.first_ts::date <= e.assigned_date + 30 THEN 1 ELSE 0 END AS converted,
       COALESCE(f.cashback_amount, 0)  AS cashback,
       COALESCE(f.is_fraud_flag, 0)    AS first_txn_fraud
FROM experiment_assignments e
JOIN users u USING (user_id)
LEFT JOIN (
    SELECT DISTINCT ON (user_id) user_id, txn_ts AS first_ts, cashback_amount, is_fraud_flag
    FROM transactions
    WHERE status = 'success'
    ORDER BY user_id, txn_ts
) f USING (user_id)
"""
exp = pd.read_sql(query, engine)
treat = exp[exp.variant == "treatment"]
control = exp[exp.variant == "control"]
n_t, n_c = len(treat), len(control)

# ---------- 3. Check the split is fair (sample ratio check) ----------
chi, p_srm = stats.chisquare([n_t, n_c])          # expects a 50/50 split
print(f"Users: treatment {n_t:,} | control {n_c:,} | split check p = {p_srm:.2f} "
      f"({'OK' if p_srm > 0.01 else 'PROBLEM'})\n")

# ---------- 4. Main result: activation rate ----------
p_t, p_c = treat.converted.mean(), control.converted.mean()
diff = p_t - p_c
se = np.sqrt(p_t * (1 - p_t) / n_t + p_c * (1 - p_c) / n_c)
low, high = diff - 1.96 * se, diff + 1.96 * se
z, p_value = proportions_ztest([treat.converted.sum(), control.converted.sum()], [n_t, n_c])

print("MAIN RESULT: 30-day activation")
print(f"  control {p_c:.1%}  ->  treatment {p_t:.1%}")
print(f"  lift {diff * 100:+.1f} percentage points (95% CI {low * 100:+.1f} to {high * 100:+.1f})")
print(f"  p-value {p_value:.1g} -> {'significant' if p_value < 0.05 else 'NOT significant'}\n")

# ---------- 5. Guardrail: fraud on the first transaction (among activated users) ----------
t_conv = treat[treat.converted == 1]
c_conv = control[control.converted == 1]
f_t, f_c = t_conv.first_txn_fraud.mean(), c_conv.first_txn_fraud.mean()
z2, p_fraud = proportions_ztest([t_conv.first_txn_fraud.sum(), c_conv.first_txn_fraud.sum()],
                                [len(t_conv), len(c_conv)])
print("GUARDRAIL: first-transaction fraud rate among activated users")
print(f"  control {f_c:.1%}  ->  treatment {f_t:.1%}  (p-value {p_fraud:.1g})\n")

# ---------- 6. Lift by channel (simple view, small groups so treat with care) ----------
by_channel = exp.pivot_table(index="channel", columns="variant", values="converted", aggfunc="mean")
by_channel["lift_pp"] = (by_channel.treatment - by_channel.control) * 100
print("Activation by channel:")
print((by_channel * [100, 100, 1]).round(1), "\n")

# ---------- 7. Is the lift worth the cashback? ----------
ecv_by_channel = pd.read_csv("outputs_step4/channel_ecv.csv").set_index("channel").ecv_inr
mix = c_conv.channel.value_counts(normalize=True)          # channel mix of activated users
ecv = (mix * ecv_by_channel).sum()                          # average value of one activated user

extra_users = diff * n_t                                    # users who activated only because of the offer
cashback_paid = treat.cashback.sum()                        # cashback goes to ALL treated activated users
cost_per_extra_user = cashback_paid / extra_users
value_per_treated_user = diff * ecv - cashback_paid / n_t
breakeven_cashback = diff * ecv / p_t

print("ECONOMICS")
print(f"  Extra activated users because of the offer: {extra_users:,.0f} (out of {len(t_conv):,} treated activations)")
print(f"  Cashback paid: Rs {cashback_paid:,.0f}  ->  Rs {cost_per_extra_user:,.0f} per extra activated user")
print(f"  Value (ECV) of one activated user: Rs {ecv:,.0f}")
print(f"  Net value per treated user: Rs {value_per_treated_user:,.1f}")
print(f"  Break-even cashback: about Rs {breakeven_cashback:,.0f} (tested Rs 75)\n")

# ---------- 8. Decision ----------
print("DECISION:")
if p_value < 0.05 and value_per_treated_user > 0:
    print("  Lift is real and profitable -> roll out.")
elif p_value < 0.05:
    print("  Lift is real but the offer loses money at this size -> do NOT roll out as is.")
else:
    print("  No clear lift -> do not roll out.")