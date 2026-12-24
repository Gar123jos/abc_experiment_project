import os
from pathlib import Path
from urllib.parse import quote_plus

import numpy as np
import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

# ---------------------------------------------------------
# 1. SETUP PATHS & FIXED RANDOM SEED (Reproducibility!)
# ---------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = PROJECT_ROOT / "data" / "raw"
RAW_DIR.mkdir(parents=True, exist_ok=True)

load_dotenv(PROJECT_ROOT / ".env")

SEED = 42
rng = np.random.default_rng(SEED)

N_USERS = 105_000  # Exceeds our Step 1 Excel target of 100,488 users
START_DATE = pd.Timestamp("2026-11-02")  # Monday (Week 1 starts)
END_CAP = pd.Timestamp("2026-11-15 23:59:59")  # Sunday (Week 2 ends)

print("Generating simulated A/B/C experiment data...")

# ---------------------------------------------------------
# 2. GENERATE USERS TABLE (Pre-experiment background info)
# ---------------------------------------------------------
user_ids = np.arange(1, N_USERS + 1)
device_os = rng.choice(["Desktop_Web", "Android", "iOS"], size=N_USERS, p=[0.40, 0.32, 0.28])
user_type = rng.choice(["returning", "new"], size=N_USERS, p=[0.55, 0.45])

signup_offsets = np.where(
    user_type == "returning",
    rng.integers(31, 731, size=N_USERS),
    rng.integers(0, 15, size=N_USERS),
)
signup_dates = (START_DATE - pd.to_timedelta(signup_offsets, unit="D")).date

pre_exp_sessions_30d = np.where(
    user_type == "returning",
    rng.poisson(4.2, size=N_USERS) + 1,
    rng.choice([0, 1, 2], size=N_USERS, p=[0.60, 0.30, 0.10]),
)

# Correlate past 90-day spend with future buying so CUPED works in Step 4
is_prior_buyer = np.where(
    user_type == "returning",
    rng.random(N_USERS) < 0.45,
    rng.random(N_USERS) < 0.08,
)
raw_pre_rev = rng.gamma(shape=2.5, scale=42.0, size=N_USERS)
pre_exp_revenue_90d = np.where(is_prior_buyer, np.round(raw_pre_rev, 2), 0.0)

users_df = pd.DataFrame({
    "user_id": user_ids,
    "signup_date": signup_dates,
    "user_type": user_type,
    "device_os": device_os,
    "pre_exp_sessions_30d": pre_exp_sessions_30d,
    "pre_exp_revenue_90d": pre_exp_revenue_90d,
})

# ---------------------------------------------------------
# 3. RANDOM ASSIGNMENT + PLANT BUG #1 (SRM on iOS)
# ---------------------------------------------------------
initial_variant = rng.choice(
    ["A_control", "B_smart_ai", "C_budget_ai"],
    size=N_USERS,
    p=[1 / 3, 1 / 3, 1 / 3],
)

# Bug #1: ~18% of iOS users in B_smart_ai silently fall back to A_control
ios_bug_mask = (device_os == "iOS") & (initial_variant == "B_smart_ai") & (rng.random(N_USERS) < 0.18)
primary_variant = np.where(ios_bug_mask, "A_control", initial_variant)

# ---------------------------------------------------------
# 4. GENERATE SESSIONS TABLE (14 days with weekend surges)
# ---------------------------------------------------------
n_sessions_per_user = rng.choice([1, 2, 3, 4], size=N_USERS, p=[0.60, 0.25, 0.10, 0.05])
sess_user_idx = np.repeat(np.arange(N_USERS), n_sessions_per_user)
n_sess = len(sess_user_idx)

# Higher weights on Fri/Sat/Sun for realistic e-commerce traffic
day_weights = np.array([0.90, 0.90, 0.95, 1.00, 1.10, 1.15, 1.20] * 2)
day_probs = day_weights / day_weights.sum()
first_day = rng.choice(np.arange(14), size=N_USERS, p=day_probs)

is_first_sess = np.zeros(n_sess, dtype=bool)
first_positions = np.concatenate(([0], np.cumsum(n_sessions_per_user[:-1])))
is_first_sess[first_positions] = True

user_first_day = first_day[sess_user_idx]
remaining_days = 13 - user_first_day
rand_day_add = np.floor(rng.random(n_sess) * (remaining_days + 1)).astype(int)
sess_day = np.where(is_first_sess, user_first_day, user_first_day + rand_day_add)

sess_seconds = rng.integers(0, 86400, size=n_sess)
session_start = START_DATE + pd.to_timedelta(sess_day, unit="D") + pd.to_timedelta(sess_seconds, unit="s")
session_date = session_start.date

# Pull helper attributes aligned with each session (kept in RAM, NOT stored redundantly in sessions)
sess_variant = primary_variant[sess_user_idx]
sess_device = device_os[sess_user_idx]
sess_user_type = user_type[sess_user_idx]
sess_pre_rev = pre_exp_revenue_90d[sess_user_idx]
is_week1 = sess_day < 7  # Days 0-6 = Nov 2-8 (Week 1), Days 7-13 = Nov 9-15 (Week 2)

# Assistant usage probability (chat widget draws slightly more clicks than old FAQ bar)
used_prob = np.where(
    sess_variant == "A_control", 0.58,
    np.where(sess_variant == "B_smart_ai", 0.72, 0.70),
)
used_assistant = (rng.random(n_sess) < used_prob).astype(int)

# Conversion probability + PLANT BUG #3 (Week 1 Novelty Effect on returning users)
base_p_sess = np.where(
    sess_device == "Desktop_Web", 0.029,
    np.where(sess_device == "Android", 0.022, 0.023),
)

raw_cov = 0.72 + np.clip(sess_pre_rev / 100.0, 0.0, 1.8)
cov_mult = raw_cov / raw_cov.mean()  # Keeps overall baseline conversion centered near ~4.0%

b_mult = np.where(sess_device == "Desktop_Web", 1.20, 1.01) + np.where(
    is_week1 & (sess_user_type == "returning"), 0.24, 0.0
)
c_mult = np.where(sess_device == "Desktop_Web", 1.08, 1.06) + np.where(
    is_week1 & (sess_user_type == "returning"), 0.03, 0.0
)

var_mult = np.where(
    sess_variant == "A_control", 1.00,
    np.where(sess_variant == "B_smart_ai", b_mult, c_mult),
)

p_conv = np.clip(base_p_sess * cov_mult * var_mult, 0.001, 0.95)
is_order = rng.random(n_sess) < p_conv
added_to_cart = np.where(is_order, 1, (rng.random(n_sess) < 0.10).astype(int))

sessions_df = pd.DataFrame({
    "session_id": np.arange(1, n_sess + 1),
    "user_id": user_ids[sess_user_idx],
    "session_start": session_start,
    "session_date": session_date,
    "used_assistant": used_assistant,
    "added_to_cart": added_to_cart,
})

# ---------------------------------------------------------
# 5. BUILD ASSIGNMENTS TABLE + PLANT BUG #2 (Crossover)
# ---------------------------------------------------------
primary_assigned_at = (
    sessions_df.groupby("user_id")["session_start"].min().reindex(user_ids).values
)
exposure_channel = np.where(
    device_os == "Desktop_Web",
    "web",
    np.where(rng.random(N_USERS) < 0.60, "app", "web"),
)

base_assignments = pd.DataFrame({
    "user_id": user_ids,
    "variant": primary_variant,
    "assigned_at": primary_assigned_at,
    "exposure_channel": exposure_channel,
})

# Bug #2: 350 users clear cookies/switch devices and see a SECOND variant later
crossover_idx = rng.choice(N_USERS, size=350, replace=False)
other_variant_map = {
    "A_control": ["B_smart_ai", "C_budget_ai"],
    "B_smart_ai": ["A_control", "C_budget_ai"],
    "C_budget_ai": ["A_control", "B_smart_ai"],
}
cross_variants = [
    other_variant_map[primary_variant[i]][rng.integers(0, 2)] for i in crossover_idx
]
cross_times = pd.to_datetime(primary_assigned_at[crossover_idx]) + pd.to_timedelta(
    rng.integers(3600, 172800, size=350), unit="s"
)
cross_times = pd.Series(cross_times).clip(upper=END_CAP).values

crossover_assignments = pd.DataFrame({
    "user_id": user_ids[crossover_idx],
    "variant": cross_variants,
    "assigned_at": cross_times,
    "exposure_channel": np.where(exposure_channel[crossover_idx] == "app", "web", "app"),
})

assignments_df = pd.concat([base_assignments, crossover_assignments], ignore_index=True)
assignments_df = assignments_df.sort_values("assigned_at").reset_index(drop=True)
assignments_df.insert(0, "assignment_id", np.arange(1, len(assignments_df) + 1))

# ---------------------------------------------------------
# 6. ASSISTANT TELEMETRY + PLANT BUG #4 (Token & Latency Creep)
# ---------------------------------------------------------
assist_idx = np.where(used_assistant == 1)[0]
n_queries_per_sess = rng.choice([1, 2, 3, 4], size=len(assist_idx), p=[0.35, 0.32, 0.21, 0.12])
q_sess_pos = np.repeat(assist_idx, n_queries_per_sess)
n_q = len(q_sess_pos)

q_variant = sess_variant[q_sess_pos]
q_device = sess_device[q_sess_pos]
q_timestamp = session_start[q_sess_pos] + pd.to_timedelta(
    rng.integers(10, 600, size=n_q), unit="s"
)
q_len = rng.choice(["short", "medium", "long"], size=n_q, p=[0.60, 0.25, 0.15])

# Realistic RAG prompt + completion token counts
prompt_tokens = np.zeros(n_q, dtype=int)
completion_tokens = np.zeros(n_q, dtype=int)

b_short = (q_variant == "B_smart_ai") & (q_len == "short")
b_med = (q_variant == "B_smart_ai") & (q_len == "medium")
b_long = (q_variant == "B_smart_ai") & (q_len == "long")

c_short = (q_variant == "C_budget_ai") & (q_len == "short")
c_med = (q_variant == "C_budget_ai") & (q_len == "medium")
c_long = (q_variant == "C_budget_ai") & (q_len == "long")

prompt_tokens[b_short] = rng.integers(1700, 2300, size=b_short.sum())
completion_tokens[b_short] = rng.integers(550, 850, size=b_short.sum())
prompt_tokens[b_med] = rng.integers(3600, 4800, size=b_med.sum())
completion_tokens[b_med] = rng.integers(1100, 1700, size=b_med.sum())
prompt_tokens[b_long] = rng.integers(8000, 11000, size=b_long.sum())
completion_tokens[b_long] = rng.integers(3000, 4600, size=b_long.sum())

prompt_tokens[c_short] = rng.integers(1700, 2300, size=c_short.sum())
completion_tokens[c_short] = rng.integers(550, 850, size=c_short.sum())
prompt_tokens[c_med] = rng.integers(3600, 4800, size=c_med.sum())
completion_tokens[c_med] = rng.integers(1100, 1700, size=c_med.sum())
prompt_tokens[c_long] = rng.integers(6000, 8400, size=c_long.sum())
completion_tokens[c_long] = rng.integers(2000, 3200, size=c_long.sum())

# API pricing: Group B ($0.010/$0.030 per 1k tokens), Group C ($0.0015/$0.006 per 1k)
api_cost_usd = np.where(
    q_variant == "B_smart_ai",
    (prompt_tokens / 1000.0) * 0.010 + (completion_tokens / 1000.0) * 0.030,
    np.where(
        q_variant == "C_budget_ai",
        (prompt_tokens / 1000.0) * 0.0015 + (completion_tokens / 1000.0) * 0.006,
        0.0,
    ),
)
api_cost_usd = np.round(api_cost_usd, 5)

# Latency in ms (mobile networks are ~18% slower; Group B long queries blow past 2500ms)
mobile_mult = np.where(q_device != "Desktop_Web", 1.18, 1.0)
latency_ms = rng.normal(180, 45, size=n_q)  # Baseline for A_control

latency_ms[b_short] = rng.normal(1150, 240, size=b_short.sum()) * mobile_mult[b_short]
latency_ms[b_med] = rng.normal(1850, 380, size=b_med.sum()) * mobile_mult[b_med]
latency_ms[b_long] = rng.normal(3800, 650, size=b_long.sum()) * mobile_mult[b_long]

latency_ms[c_short] = rng.normal(650, 140, size=c_short.sum()) * mobile_mult[c_short]
latency_ms[c_med] = rng.normal(950, 200, size=c_med.sum()) * mobile_mult[c_med]
latency_ms[c_long] = rng.normal(1450, 300, size=c_long.sum()) * mobile_mult[c_long]

latency_ms = np.clip(latency_ms, 60, None).astype(int)

# Error/refusal rate (Group B long queries time out more often -> breaches 2.0% cap)
err_prob = np.where(
    q_variant == "A_control", 0.003,
    np.where(
        q_variant == "C_budget_ai", 0.011,
        np.where(q_len == "long", 0.068, np.where(q_len == "medium", 0.016, 0.014)),
    ),
)
is_error = (rng.random(n_q) < err_prob).astype(int)

retry_prob = np.where(
    q_variant == "A_control", 0.18,
    np.where(q_variant == "B_smart_ai", 0.09, 0.11),
)
is_retry = (rng.random(n_q) < retry_prob).astype(int)

telemetry_df = pd.DataFrame({
    "query_id": np.arange(1, n_q + 1),
    "session_id": sessions_df["session_id"].values[q_sess_pos],
    "user_id": sessions_df["user_id"].values[q_sess_pos],
    "query_timestamp": q_timestamp,
    "query_length_type": q_len,
    "prompt_tokens": prompt_tokens,
    "completion_tokens": completion_tokens,
    "latency_ms": latency_ms,
    "api_cost_usd": api_cost_usd,
    "is_error": is_error,
    "is_retry": is_retry,
})

# ---------------------------------------------------------
# 7. GENERATE ORDERS TABLE (~$85 AOV, 40% gross margin)
# ---------------------------------------------------------
ord_idx = np.where(is_order)[0]
n_ord = len(ord_idx)
items_count = rng.choice([1, 2, 3], size=n_ord, p=[0.74, 0.20, 0.06])
order_pre_rev = sess_pre_rev[ord_idx]

raw_aov = (
    47.5
    + (items_count - 1) * 42.0
    + rng.gamma(shape=3.0, scale=7.0, size=n_ord)
    + np.clip(order_pre_rev * 0.06, 0.0, 15.0)
)
order_value_usd = np.round(np.clip(raw_aov, 35.0, 350.0), 2)
gross_margin_usd = np.round(order_value_usd * 0.40, 2)
order_timestamp = session_start[ord_idx] + pd.to_timedelta(
    rng.integers(180, 2400, size=n_ord), unit="s"
)

orders_df = pd.DataFrame({
    "order_id": np.arange(1, n_ord + 1),
    "session_id": sessions_df["session_id"].values[ord_idx],
    "user_id": sessions_df["user_id"].values[ord_idx],
    "order_timestamp": order_timestamp,
    "items_count": items_count,
    "order_value_usd": order_value_usd,
    "gross_margin_usd": gross_margin_usd,
})

# ---------------------------------------------------------
# 8. SAVE CSV BACKUPS (Close CSVs in Excel before re-running!)
# ---------------------------------------------------------
print("Saving CSV backups to data/raw/...")
users_df.to_csv(RAW_DIR / "users.csv", index=False)
assignments_df.to_csv(RAW_DIR / "assignments.csv", index=False)
sessions_df.to_csv(RAW_DIR / "sessions.csv", index=False)
telemetry_df.to_csv(RAW_DIR / "assistant_telemetry.csv", index=False)
orders_df.to_csv(RAW_DIR / "orders.csv", index=False)

# ---------------------------------------------------------
# 9. LOAD INTO LOCAL MYSQL (Parent tables first!)
# ---------------------------------------------------------
db_user = os.getenv("MYSQL_USER", "root")
db_pass = quote_plus(os.getenv("MYSQL_PASSWORD", ""))  # Safely handles @, #, :, etc.
db_host = os.getenv("MYSQL_HOST", "localhost")
db_port = os.getenv("MYSQL_PORT", "3306")
db_name = os.getenv("MYSQL_DB", "ai_ab_experiment_db")

engine = create_engine(f"mysql+pymysql://{db_user}:{db_pass}@{db_host}:{db_port}/{db_name}")

with engine.connect() as conn:
    existing = conn.execute(text("SELECT COUNT(*) FROM users")).scalar()
    if existing and existing > 0:
        raise RuntimeError(
            f"MySQL table 'users' already has {existing:,} rows. "
            "Run the DROP TABLE lines in sql/01_create_schema.sql first before reloading."
        )

tables_in_order = [
    ("users", users_df),
    ("assignments", assignments_df),
    ("sessions", sessions_df),
    ("assistant_telemetry", telemetry_df),
    ("orders", orders_df),
]

for table_name, df in tables_in_order:
    print(f"Loading {len(df):,} rows into MySQL table `{table_name}`...")
    df.to_sql(
        name=table_name,
        con=engine,
        if_exists="append",
        index=False,
        chunksize=2000,
        method="multi",
    )

print("\nDone! Step 2 summary:")
print(f"  users:               {len(users_df):,}")
print(f"  assignments:         {len(assignments_df):,} (includes 350 crossover rows)")
print(f"  sessions:            {len(sessions_df):,}")
print(f"  assistant_telemetry: {len(telemetry_df):,}")
print(f"  orders:              {len(orders_df):,} (avg order value: ${orders_df['order_value_usd'].mean():.2f})")
