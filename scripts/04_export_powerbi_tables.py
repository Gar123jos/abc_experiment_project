import os
from pathlib import Path
from urllib.parse import quote_plus

import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import create_engine

# 1. Setup paths & MySQL connection
PROJECT_ROOT = Path(__file__).resolve().parent.parent
PROCESSED_DIR = PROJECT_ROOT / "data" / "processed"
PROCESSED_DIR.mkdir(parents=True, exist_ok=True)

load_dotenv(PROJECT_ROOT / ".env")

db_user = os.getenv("MYSQL_USER", "root")
db_pass = quote_plus(os.getenv("MYSQL_PASSWORD", ""))
db_host = os.getenv("MYSQL_HOST", "localhost")
db_port = os.getenv("MYSQL_PORT", "3306")
db_name = os.getenv("MYSQL_DB", "ai_ab_experiment_db")

engine = create_engine(f"mysql+pymysql://{db_user}:{db_pass}@{db_host}:{db_port}/{db_name}")

print("Exporting Power BI helper tables...")

# 2. Daily funnel trend (powers Page 1 Novelty Decay chart)
daily_df = pd.read_sql("SELECT * FROM vw_daily_funnel_trend", engine)
for col in ["daily_revenue_usd", "daily_gross_margin_usd", "daily_session_conv_pct"]:
    daily_df[col] = daily_df[col].astype(float)
daily_df.to_csv(PROCESSED_DIR / "daily_funnel_trend.csv", index=False)

# 3. Checkout funnel (powers Page 2 Funnel table)
funnel_df = pd.read_sql("SELECT * FROM vw_checkout_funnel", engine)
funnel_df.to_csv(PROCESSED_DIR / "checkout_funnel.csv", index=False)

# 4. Tall/long-format SRM table (makes Page 1 bar chart effortless)
srm_path = PROCESSED_DIR / "srm_checks.csv"
if not srm_path.exists():
    raise FileNotFoundError(f"Missing {srm_path}. Run Step 4 first.")

srm_df = pd.read_csv(srm_path)
srm_long = srm_df.melt(
    id_vars=["scope", "status"],
    value_vars=["A_share_pct", "B_share_pct", "C_share_pct"],
    var_name="variant_col",
    value_name="traffic_share_pct",
)
variant_map = {
    "A_share_pct": "A_control",
    "B_share_pct": "B_smart_ai",
    "C_share_pct": "C_budget_ai",
}
srm_long["variant"] = srm_long["variant_col"].map(variant_map)
srm_long = srm_long[["scope", "variant", "traffic_share_pct", "status"]]
srm_long.to_csv(PROCESSED_DIR / "srm_chart_data.csv", index=False)

# 5. Per-user economics by Device & Variant (powers Page 3 What-If sliders!)
user_econ_raw = pd.read_sql(
    """
    SELECT
        device_os,
        variant,
        converted_flag,
        gross_margin_usd,
        total_api_cost_usd,
        net_profit_usd,
        total_queries
    FROM vw_user_experiment_summary
    WHERE device_os IN ('Desktop_Web', 'Android')
    """,
    engine,
)
for col in ["gross_margin_usd", "total_api_cost_usd", "net_profit_usd"]:
    user_econ_raw[col] = user_econ_raw[col].astype(float)

econ_df = user_econ_raw.groupby(["device_os", "variant"], as_index=False).agg(
    users=("converted_flag", "count"),
    conv_rate_pct=("converted_flag", lambda s: round(s.mean() * 100.0, 3)),
    avg_gross_margin_usd=("gross_margin_usd", "mean"),
    avg_api_cost_usd=("total_api_cost_usd", "mean"),
    avg_net_profit_usd=("net_profit_usd", "mean"),
    avg_queries_per_user=("total_queries", "mean"),
)

# Attach A_control baseline per device so incremental profit matches Step 4 exactly
ctrl_base = (
    econ_df[econ_df["variant"] == "A_control"][
        ["device_os", "avg_gross_margin_usd", "avg_net_profit_usd"]
    ].rename(
        columns={
            "avg_gross_margin_usd": "ctrl_avg_gm_usd",
            "avg_net_profit_usd": "ctrl_avg_net_usd",
        }
    )
)
econ_df = econ_df.merge(ctrl_base, on="device_os", how="left")
econ_df["inc_gross_margin_per_user_usd"] = (
    econ_df["avg_gross_margin_usd"] - econ_df["ctrl_avg_gm_usd"]
)
econ_df["inc_net_profit_per_user_usd"] = (
    econ_df["avg_net_profit_usd"] - econ_df["ctrl_avg_net_usd"]
)
econ_df = econ_df.drop(columns=["ctrl_avg_gm_usd", "ctrl_avg_net_usd"])
econ_df.to_csv(PROCESSED_DIR / "device_variant_economics.csv", index=False)

print("Done! Exported 4 new Power BI tables to data/processed/:")
print(f"  - daily_funnel_trend.csv       ({len(daily_df):,} rows)")
print(f"  - checkout_funnel.csv          ({len(funnel_df):,} rows)")
print(f"  - srm_chart_data.csv           ({len(srm_long):,} rows)")
print(f"  - device_variant_economics.csv ({len(econ_df):,} rows)")
