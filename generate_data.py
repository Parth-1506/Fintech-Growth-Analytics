"""
Fintech Growth Analytics - synthetic data generator
---------------------------------------------------
Business: a UPI / wallet payments app ("PayWave").
Period  : 2025-01-01 -> 2026-06-30 (18 months)

Tables written to ./data :
  users.csv                 one row per signed-up user
  app_events.csv            funnel events (install, signup, kyc_complete, add_money, first_txn, repeat_txn)
  transactions.csv          payments (GMV, revenue, cashback, fraud flag)
  merchants.csv             merchant dimension
  experiment_assignments.csv  A/B test: new_user_cashback_v1
  channel_spend.csv         monthly marketing spend per channel (for CAC)

Planted patterns (what your analysis should "discover"):
  * Install volume grows ~2x over 18 months, with seasonality + Oct/Nov festive spike
  * Referral users are best quality (high KYC, long life); paid_social the worst
  * KYC is the biggest funnel leak (~58% of signups complete it)
  * Cashback treatment (Feb-Mar 2026 signups) lifts signup->first_txn conversion
    but also raises early fraud / promo-abuse and costs Rs 75 per user
  * Retention decays by cohort; activity is higher in festive months

Usage:  python generate_data.py --installs 130000 --seed 42
"""
import argparse
import os
import numpy as np
import pandas as pd

parser = argparse.ArgumentParser()
parser.add_argument("--installs", type=int, default=130_000)
parser.add_argument("--seed", type=int, default=42)
parser.add_argument("--out", type=str, default="data")
args = parser.parse_args()

rng = np.random.default_rng(args.seed)
os.makedirs(args.out, exist_ok=True)

START = pd.Timestamp("2025-01-01")
END = pd.Timestamp("2026-06-30 23:59:59")
EXP_START, EXP_END = pd.Timestamp("2026-02-01"), pd.Timestamp("2026-03-31")
CASHBACK = 75  # Rs per treated user, paid on first successful transaction
N = args.installs

# ------------------------------------------------------------------ channels
channels = ["organic", "paid_social", "search_ads", "referral", "influencer"]
ch_mix = [0.30, 0.25, 0.15, 0.18, 0.12]
p_signup = {"organic": .78, "paid_social": .62, "search_ads": .70, "referral": .85, "influencer": .66}
kyc_factor = {"organic": 1.00, "paid_social": .90, "search_ads": .98, "referral": 1.12, "influencer": .93}
life_mean = {"organic": 200, "paid_social": 110, "search_ads": 150, "referral": 260, "influencer": 130}
cpi = {"organic": 0, "paid_social": 85, "search_ads": 110, "referral": 60, "influencer": 95}

# ------------------------------------------------------------------ installs
days = pd.date_range(START, END.normalize())
w = np.linspace(1.0, 2.2, len(days))
w *= 1 + 0.15 * np.sin(2 * np.pi * (days.dayofyear.values - 60) / 365)
w *= np.where(days.month.isin([10, 11]), 1.25, 1.0)
w /= w.sum()

user_id = np.arange(100_001, 100_001 + N)
install_day = rng.choice(days.values, size=N, p=w)
install_ts = pd.to_datetime(install_day) + pd.to_timedelta(rng.integers(0, 86_400, N), unit="s")
channel = rng.choice(channels, size=N, p=ch_mix)

df = pd.DataFrame({"user_id": user_id, "install_ts": install_ts, "channel": channel})
df["city_tier"] = rng.choice(["Tier 1", "Tier 2", "Tier 3"], N, p=[.38, .36, .26])
df["device_os"] = rng.choice(["Android", "iOS"], N, p=[.82, .18])
df["age_group"] = rng.choice(["18-24", "25-34", "35-44", "45+"], N, p=[.28, .40, .21, .11])

# ------------------------------------------------------------------ funnel
def td(mean, unit):
    return pd.to_timedelta(rng.exponential(mean, N), unit=unit)

df["p_signup"] = df.channel.map(p_signup)
signed = rng.random(N) < df.p_signup.values
df["signup_ts"] = df.install_ts + td(25, "m")
signed &= (df.signup_ts <= END).values

# experiment assignment (only users who sign up inside the test window)
sd = df.signup_ts.dt.normalize()
in_window = signed & (sd >= EXP_START).values & (sd <= EXP_END).values
is_treat = in_window & (rng.random(N) < 0.5)
variant = np.where(in_window, np.where(is_treat, "treatment", "control"), None)

# conditional probabilities along the funnel
p_kyc = np.clip(0.58 * df.channel.map(kyc_factor).values, 0, 0.95)
p_add = np.where(is_treat, 0.84, 0.80)
p_first = np.where(is_treat, 0.85, 0.78)

df["kyc_ts"] = df.signup_ts + td(1.0, "D")
df["add_ts"] = df.kyc_ts + td(0.8, "D")
df["first_ts"] = df.add_ts + td(1.2, "D")

kyc = signed & (rng.random(N) < p_kyc) & (df.kyc_ts <= END).values
add = kyc & (rng.random(N) < p_add) & (df.add_ts <= END).values
first = add & (rng.random(N) < p_first) & (df.first_ts <= END).values

# ------------------------------------------------------------------ users
users = df.loc[signed, ["user_id", "install_ts", "signup_ts", "channel", "city_tier", "device_os", "age_group"]].copy()
users["install_date"] = users.install_ts.dt.date
users["signup_date"] = users.signup_ts.dt.date
users["kyc_completed"] = kyc[signed].astype(int)
users = users.rename(columns={"channel": "acquisition_channel"})
users[["user_id", "install_date", "signup_date", "acquisition_channel", "city_tier",
       "device_os", "age_group", "kyc_completed"]].to_csv(f"{args.out}/users.csv", index=False)

exp = pd.DataFrame({"user_id": df.user_id[in_window], "variant": variant[in_window]})
exp["experiment_name"] = "new_user_cashback_v1"
exp["assigned_date"] = df.signup_ts[in_window].dt.date.values
exp[["user_id", "experiment_name", "variant", "assigned_date"]].to_csv(
    f"{args.out}/experiment_assignments.csv", index=False)

# ------------------------------------------------------------------ merchants
cats = ["food", "grocery", "travel", "shopping", "entertainment", "fuel", "health"]
cat_amt = {"food": 5.7, "grocery": 6.2, "travel": 7.2, "shopping": 7.0,
           "entertainment": 6.0, "fuel": 6.9, "health": 6.4}
M = 600
merchants = pd.DataFrame({
    "merchant_id": np.arange(5001, 5001 + M),
    "merchant_name": [f"Merchant_{i}" for i in range(1, M + 1)],
    "category": rng.choice(cats, M, p=[.24, .22, .08, .18, .08, .10, .10]),
    "city_tier": rng.choice(["Tier 1", "Tier 2", "Tier 3"], M, p=[.45, .35, .20]),
})
merchants.to_csv(f"{args.out}/merchants.csv", index=False)

# ------------------------------------------------------------------ transactions
fu = df.loc[first, ["user_id", "first_ts", "channel"]].reset_index(drop=True)
fu["treat"] = is_treat[first]
life = rng.exponential(fu.channel.map(life_mean).values)
lam = rng.gamma(2.0, 0.13, len(fu))                       # txns / active day
window = np.clip(np.minimum(life, (END - fu.first_ts).dt.total_seconds() / 86_400), 0, None)
n_rep = rng.poisson(lam * window)

rep_uid = np.repeat(fu.user_id.values, n_rep)
rep_ts = np.repeat(fu.first_ts.values, n_rep) + pd.to_timedelta(
    rng.random(n_rep.sum()) * np.repeat(window, n_rep), unit="D").values
rep_ts = pd.to_datetime(rep_ts)
season = pd.Series({1: .85, 2: .85, 3: .85, 4: .85, 5: .85, 6: .85, 7: .85, 8: .88,
                    9: .90, 10: 1.0, 11: 1.0, 12: .95})
keep = rng.random(len(rep_ts)) < season.reindex(rep_ts.month).values
rep = pd.DataFrame({"user_id": rep_uid[keep], "txn_ts": rep_ts[keep], "is_first": 0})
frs = pd.DataFrame({"user_id": fu.user_id, "txn_ts": fu.first_ts, "is_first": 1})
tx = pd.concat([frs, rep]).sort_values("txn_ts").reset_index(drop=True)
T = len(tx)
tx["txn_id"] = np.arange(10_000_001, 10_000_001 + T)
tx["txn_ts"] = pd.to_datetime(tx.txn_ts).dt.floor("s")

tx["txn_type"] = rng.choice(["merchant_payment", "p2p_transfer", "bill_payment", "recharge"],
                            T, p=[.50, .25, .13, .12])
tx["payment_method"] = rng.choice(["UPI", "wallet", "card"], T, p=[.75, .15, .10])

# merchant + category + amount
tx["merchant_id"] = np.nan
tx["category"] = tx.txn_type.map({"p2p_transfer": "p2p", "bill_payment": "bills", "recharge": "recharge"})
amount = np.zeros(T)
mp = (tx.txn_type == "merchant_payment").values
cat_draw = rng.choice(cats, mp.sum(), p=[.24, .22, .08, .18, .08, .10, .10])
tx.loc[mp, "category"] = cat_draw
mer_by_cat = {c: merchants.loc[merchants.category == c, "merchant_id"].values for c in cats}
tx.loc[mp, "merchant_id"] = [rng.choice(mer_by_cat[c]) for c in cat_draw]
amount[mp] = np.exp(rng.normal([cat_amt[c] for c in cat_draw], 0.7))
amount[(tx.txn_type == "p2p_transfer").values] = np.exp(rng.normal(6.3, 0.9, (tx.txn_type == "p2p_transfer").sum()))
amount[(tx.txn_type == "bill_payment").values] = np.exp(rng.normal(7.0, 0.7, (tx.txn_type == "bill_payment").sum()))
rc = (tx.txn_type == "recharge").values
amount[rc] = rng.choice([149, 199, 299, 399, 599, 799], rc.sum(), p=[.2, .25, .2, .15, .12, .08])
tx["amount"] = np.round(np.clip(amount, 10, 100_000), 2)

# status: first txn is by definition successful
tx["status"] = np.where(rng.random(T) < 0.03, "failed", "success")
tx.loc[tx.is_first == 1, "status"] = "success"

# revenue (take rate by type) on successful txns
rate = tx.txn_type.map({"merchant_payment": .009, "p2p_transfer": 0.0, "bill_payment": .005, "recharge": .020})
tx["revenue"] = np.where(tx.status == "success", np.round(tx.amount * rate, 2), 0.0)

# cashback + fraud (promo abuse) for treated users' first txn
treat_users = set(df.user_id[is_treat])
first_treat = (tx.is_first == 1) & tx.user_id.isin(treat_users)
tx["cashback_amount"] = np.where(first_treat, CASHBACK, 0)
fraud_p = np.full(T, 0.003)
fraud_p[(tx.is_first == 1).values] = 0.005
fraud_p[first_treat.values] = 0.020
tx["is_fraud_flag"] = (rng.random(T) < fraud_p).astype(int)

tx["merchant_id"] = tx["merchant_id"].astype("Int64")  # keep ids as integers (blank for non-merchant txns)
tx[["txn_id", "user_id", "txn_ts", "txn_type", "category", "merchant_id", "payment_method",
    "amount", "status", "revenue", "cashback_amount", "is_fraud_flag"]].to_csv(
    f"{args.out}/transactions.csv", index=False)

# ------------------------------------------------------------------ events
ev = []
def add_ev(mask, col, name):
    ev.append(pd.DataFrame({"user_id": df.user_id[mask], "event_name": name,
                            "event_timestamp": df.loc[mask, col].dt.floor("s")}))
add_ev(np.ones(N, bool), "install_ts", "install")
add_ev(signed, "signup_ts", "signup")
add_ev(kyc, "kyc_ts", "kyc_complete")
add_ev(add, "add_ts", "add_money")
add_ev(first, "first_ts", "first_txn")
ok = tx[tx.status == "success"].copy()
ok["rk"] = ok.groupby("user_id").cumcount()
second = ok[ok.rk == 1]
ev.append(pd.DataFrame({"user_id": second.user_id, "event_name": "repeat_txn",
                        "event_timestamp": second.txn_ts}))
events = pd.concat(ev).sort_values(["event_timestamp", "user_id"]).reset_index(drop=True)
events.insert(0, "event_id", np.arange(1, len(events) + 1))
events.to_csv(f"{args.out}/app_events.csv", index=False)

# ------------------------------------------------------------------ channel spend
inst = df.assign(month=df.install_ts.dt.to_period("M").dt.to_timestamp()).groupby(["month", "channel"]).size()
spend = inst.reset_index(name="installs")
spend["spend_inr"] = np.round(spend.installs * spend.channel.map(cpi) * rng.normal(1, 0.08, len(spend)), 0)
spend = spend.rename(columns={"channel": "acquisition_channel"})
spend["month"] = spend.month.dt.date
spend.to_csv(f"{args.out}/channel_spend.csv", index=False)

# ------------------------------------------------------------------ sanity summary
g = df.loc[in_window].assign(variant=variant[in_window], conv=first[in_window])
print("\n=== SANITY CHECK ===")
print(f"installs {N:,} | signups {signed.sum():,} | kyc {kyc.sum():,} | add_money {add.sum():,} | first_txn {first.sum():,}")
print(f"transactions {T:,} | GMV (success) Rs {tx.loc[tx.status=='success','amount'].sum():,.0f}")
print(f"KYC rate of signups: {kyc.sum()/signed.sum():.1%}")
print("Experiment signup->first_txn conversion:")
print(g.groupby("variant").conv.agg(["count", "mean"]).round(4))