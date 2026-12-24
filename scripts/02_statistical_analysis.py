import json
import os
from pathlib import Path
from urllib.parse import quote_plus

import numpy as np
import pandas as pd
from dotenv import load_dotenv
from scipy import stats
from sqlalchemy import create_engine
from statsmodels.stats.multitest import multipletests
from statsmodels.stats.proportion import proportions_ztest

# ---------------------------------------------------------
# 1. CONNECT TO MYSQL & LOAD OUR STEP 3 VIEWS
# ---------------------------------------------------------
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

print("Loading Step 3 views from MySQL...")
users_df = pd.read_sql("SELECT * FROM vw_user_experiment_summary", engine)
daily_df = pd.read_sql("SELECT * FROM vw_daily_funnel_trend", engine)
telemetry_df = pd.read_sql(
    """
    SELECT
        c.variant,
        c.device_os,
        t.query_length_type,
        t.prompt_tokens,
        t.completion_tokens,
        t.latency_ms,
        t.api_cost_usd,
        t.is_error,
        t.is_retry
    FROM assistant_telemetry t
    INNER JOIN vw_clean_assignments c ON t.user_id = c.user_id
    """,
    engine,
)

# Cast MySQL DECIMAL columns cleanly to float so NumPy/SciPy math never hits type errors
float_cols = [
    "pre_exp_revenue_90d",
    "gross_revenue_usd",
    "gross_margin_usd",
    "total_api_cost_usd",
    "net_profit_usd",
]
for col in float_cols:
    users_df[col] = users_df[col].astype(float)

telemetry_df["api_cost_usd"] = telemetry_df["api_cost_usd"].astype(float)

# Experiment parameters locked in Step 1
BONFERRONI_ALPHA = 0.025  # 0.05 overall / 2 primary comparisons (B vs A, C vs A)
ANNUAL_TRAFFIC = 1_000_000
P95_LATENCY_CAP_MS = 2500.0
ERROR_RATE_CAP_PCT = 2.0


# ---------------------------------------------------------
# HELPER FUNCTIONS (Clean, Reusable Math Referees)
# ---------------------------------------------------------
def two_prop_test(treat_flags, ctrl_flags, alpha=0.05):
    """Two-proportion z-test + 95% confidence interval for conversion lift."""
    t_n, c_n = len(treat_flags), len(ctrl_flags)
    t_conv, c_conv = int(treat_flags.sum()), int(ctrl_flags.sum())
    p_t, p_c = t_conv / t_n, c_conv / c_n

    z_stat, p_val = proportions_ztest(
        count=np.array([t_conv, c_conv]),
        nobs=np.array([t_n, c_n]),
        alternative="two-sided",
    )
    diff = p_t - p_c
    se = np.sqrt(p_t * (1 - p_t) / t_n + p_c * (1 - p_c) / c_n)
    z_crit = stats.norm.ppf(1 - alpha / 2)
    return {
        "ctrl_mean": float(p_c),
        "treat_mean": float(p_t),
        "abs_diff": float(diff),
        "rel_lift_pct": float((diff / p_c) * 100.0) if p_c > 0 else np.nan,
        "ci_low": float(diff - z_crit * se),
        "ci_high": float(diff + z_crit * se),
        "stat": float(z_stat),
        "p_value": float(p_val),
    }


def welch_test(treat_vals, ctrl_vals, alpha=0.05):
    """Welch's two-sample t-test + 95% CI for continuous dollar metrics."""
    x = np.asarray(treat_vals, dtype=float)
    y = np.asarray(ctrl_vals, dtype=float)
    t_stat, p_val = stats.ttest_ind(x, y, equal_var=False)

    diff = x.mean() - y.mean()
    vx, vy = x.var(ddof=1), y.var(ddof=1)
    nx, ny = len(x), len(y)
    se = np.sqrt(vx / nx + vy / ny)

    # Welch-Satterthwaite degrees of freedom
    df_w = (vx / nx + vy / ny) ** 2 / (
        ((vx / nx) ** 2) / (nx - 1) + ((vy / ny) ** 2) / (ny - 1)
    )
    t_crit = stats.t.ppf(1 - alpha / 2, df=df_w)
    return {
        "ctrl_mean": float(y.mean()),
        "treat_mean": float(x.mean()),
        "abs_diff": float(diff),
        "rel_lift_pct": float((diff / y.mean()) * 100.0) if y.mean() != 0 else np.nan,
        "ci_low": float(diff - t_crit * se),
        "ci_high": float(diff + t_crit * se),
        "stat": float(t_stat),
        "p_value": float(p_val),
    }


def apply_cuped(df_subset, y_col, x_col="pre_exp_revenue_90d"):
    """Compute CUPED-adjusted metric using pooled theta so group labels never leak."""
    y = df_subset[y_col].to_numpy(dtype=float)
    x = df_subset[x_col].to_numpy(dtype=float)

    var_x = np.var(x, ddof=1)
    cov_yx = np.cov(y, x, ddof=1)[0, 1]
    theta = cov_yx / var_x if var_x > 0 else 0.0

    y_cuped = y - theta * (x - np.mean(x))
    var_raw = np.var(y, ddof=1)
    var_adj = np.var(y_cuped, ddof=1)
    var_reduction_pct = (1.0 - var_adj / var_raw) * 100.0 if var_raw > 0 else 0.0
    return y_cuped, float(theta), float(var_reduction_pct)


# ---------------------------------------------------------
# MODULE 1: SRM CHI-SQUARE CHECK (OVERALL + BY DEVICE OS)
# ---------------------------------------------------------
print("\n" + "=" * 65)
print("MODULE 1: SAMPLE RATIO MISMATCH (SRM) CHI-SQUARE CHECK")
print("=" * 65)

variants_order = ["A_control", "B_smart_ai", "C_budget_ai"]
srm_rows = []


def run_srm_check(sub_df, scope_label):
    counts = sub_df["variant"].value_counts().reindex(variants_order, fill_value=0)
    total = int(counts.sum())
    expected = np.array([total / 3.0] * 3)
    chi2_stat, p_val = stats.chisquare(f_obs=counts.values, f_exp=expected)
    status = "FAIL (SRM Detected)" if p_val < 0.001 else "PASS"
    return {
        "scope": scope_label,
        "total_users": total,
        "A_control_n": int(counts["A_control"]),
        "B_smart_ai_n": int(counts["B_smart_ai"]),
        "C_budget_ai_n": int(counts["C_budget_ai"]),
        "A_share_pct": round(100.0 * counts["A_control"] / total, 2),
        "B_share_pct": round(100.0 * counts["B_smart_ai"] / total, 2),
        "C_share_pct": round(100.0 * counts["C_budget_ai"] / total, 2),
        "chi2_stat": round(float(chi2_stat), 3),
        "p_value": float(p_val),
        "status": status,
    }


srm_rows.append(run_srm_check(users_df, "Overall (All Devices)"))
for dev in ["Desktop_Web", "Android", "iOS"]:
    srm_rows.append(run_srm_check(users_df[users_df["device_os"] == dev], dev))

# Analytical decision: isolate the unbiased SRM-clean cohort (Desktop_Web + Android)
srm_clean_df = users_df[users_df["device_os"].isin(["Desktop_Web", "Android"])].copy()
srm_rows.append(run_srm_check(srm_clean_df, "SRM-Clean Cohort (Desktop + Android)"))

srm_df = pd.DataFrame(srm_rows)
print(
    srm_df[["scope", "total_users", "A_share_pct", "B_share_pct", "C_share_pct", "p_value", "status"]]
    .to_string(index=False)
)

# ---------------------------------------------------------
# MODULE 2: A/A COVARIATE BALANCE CHECK (ANOVA ON SRM-CLEAN)
# ---------------------------------------------------------
print("\n" + "=" * 65)
print("MODULE 2: A/A PRE-EXPERIMENT BALANCE CHECK (SRM-CLEAN COHORT)")
print("=" * 65)

aa_checks = []
for cov_col in ["pre_exp_sessions_30d", "pre_exp_revenue_90d"]:
    groups = [srm_clean_df.loc[srm_clean_df["variant"] == v, cov_col] for v in variants_order]
    f_stat, p_val = stats.f_oneway(*groups)
    aa_checks.append({
        "covariate": cov_col,
        "A_mean": round(float(groups[0].mean()), 2),
        "B_mean": round(float(groups[1].mean()), 2),
        "C_mean": round(float(groups[2].mean()), 2),
        "f_stat": round(float(f_stat), 4),
        "p_value": round(float(p_val), 4),
        "balanced": "YES (p > 0.05)" if p_val > 0.05 else "CHECK IMBALANCE",
    })

aa_df = pd.DataFrame(aa_checks)
print(aa_df.to_string(index=False))

# ---------------------------------------------------------
# MODULE 3 & 4: PRIMARY METRICS + CUPED VARIANCE REDUCTION
# ---------------------------------------------------------
print("\n" + "=" * 65)
print("MODULE 3 & 4: PRIMARY TESTS & CUPED (SRM-CLEAN COHORT)")
print("=" * 65)

# Apply CUPED on pooled SRM-clean cohort
srm_clean_df["gross_rev_cuped"], theta_rev, var_red_rev = apply_cuped(
    srm_clean_df, "gross_revenue_usd", "pre_exp_revenue_90d"
)
srm_clean_df["net_profit_cuped"], theta_net, var_red_net = apply_cuped(
    srm_clean_df, "net_profit_usd", "pre_exp_revenue_90d"
)

print(f"CUPED Gross Revenue -> theta = {theta_rev:.5f}, variance reduced by {var_red_rev:.2f}%")
print(f"CUPED Net Profit    -> theta = {theta_net:.5f}, variance reduced by {var_red_net:.2f}%\n")

primary_rows = []
ctrl = srm_clean_df[srm_clean_df["variant"] == "A_control"]

for treat_name in ["B_smart_ai", "C_budget_ai"]:
    treat = srm_clean_df[srm_clean_df["variant"] == treat_name]

    # 1. Conversion Rate (Two-Proportion z-test)
    res_conv = two_prop_test(treat["converted_flag"], ctrl["converted_flag"])
    primary_rows.append({
        "comparison": f"{treat_name} vs A_control",
        "metric": "Checkout Conversion Rate",
        "test_method": "Two-Proportion z-test",
        "ctrl_mean": round(res_conv["ctrl_mean"] * 100, 3),
        "treat_mean": round(res_conv["treat_mean"] * 100, 3),
        "abs_diff": round(res_conv["abs_diff"] * 100, 3),
        "unit": "pct_pts",
        "rel_lift_pct": round(res_conv["rel_lift_pct"], 2),
        "ci_95_low": round(res_conv["ci_low"] * 100, 3),
        "ci_95_high": round(res_conv["ci_high"] * 100, 3),
        "ci_width": round((res_conv["ci_high"] - res_conv["ci_low"]) * 100, 3),
        "p_value": round(res_conv["p_value"], 6),
        "sig_bonferroni_025": bool(res_conv["p_value"] < BONFERRONI_ALPHA),
    })

    # 2. Gross Revenue Raw vs CUPED (Welch's t-test)
    for m_label, col_name, method_label in [
        ("Gross Revenue / User (Raw)", "gross_revenue_usd", "Welch t-test"),
        ("Gross Revenue / User (CUPED)", "gross_rev_cuped", "Welch t-test + CUPED"),
        ("Net Profit / User (Raw)", "net_profit_usd", "Welch t-test"),
        ("Net Profit / User (CUPED)", "net_profit_cuped", "Welch t-test + CUPED"),
    ]:
        res = welch_test(treat[col_name], ctrl[col_name])
        primary_rows.append({
            "comparison": f"{treat_name} vs A_control",
            "metric": m_label,
            "test_method": method_label,
            "ctrl_mean": round(res["ctrl_mean"], 4),
            "treat_mean": round(res["treat_mean"], 4),
            "abs_diff": round(res["abs_diff"], 4),
            "unit": "USD",
            "rel_lift_pct": round(res["rel_lift_pct"], 2),
            "ci_95_low": round(res["ci_low"], 4),
            "ci_95_high": round(res["ci_high"], 4),
            "ci_width": round(res["ci_high"] - res["ci_low"], 4),
            "p_value": round(res["p_value"], 6),
            "sig_bonferroni_025": bool(res["p_value"] < BONFERRONI_ALPHA),
        })

primary_df = pd.DataFrame(primary_rows)
print(
    primary_df[
        ["comparison", "metric", "abs_diff", "rel_lift_pct", "ci_95_low", "ci_95_high", "p_value", "sig_bonferroni_025"]
    ].to_string(index=False)
)

# ---------------------------------------------------------
# MODULE 5: SEGMENT SLICES + BENJAMINI-HOCHBERG + NOVELTY
# ---------------------------------------------------------
print("\n" + "=" * 65)
print("MODULE 5: SEGMENT DEEP-DIVE (BENJAMINI-HOCHBERG FDR) & NOVELTY")
print("=" * 65)

segment_defs = [
    ("Device", "Desktop_Web", srm_clean_df["device_os"] == "Desktop_Web"),
    ("Device", "Android", srm_clean_df["device_os"] == "Android"),
    ("User Type", "new", srm_clean_df["user_type"] == "new"),
    ("User Type", "returning", srm_clean_df["user_type"] == "returning"),
]

seg_rows = []
for dim_name, seg_val, mask in segment_defs:
    seg_sub = srm_clean_df[mask]
    c_sub = seg_sub[seg_sub["variant"] == "A_control"]
    for treat_name in ["B_smart_ai", "C_budget_ai"]:
        t_sub = seg_sub[seg_sub["variant"] == treat_name]
        r_conv = two_prop_test(t_sub["converted_flag"], c_sub["converted_flag"])
        r_net = welch_test(t_sub["net_profit_usd"], c_sub["net_profit_usd"])
        seg_rows.append({
            "dimension": dim_name,
            "segment": seg_val,
            "comparison": f"{treat_name} vs A_control",
            "treat_users": int(len(t_sub)),
            "ctrl_conv_pct": round(r_conv["ctrl_mean"] * 100, 2),
            "treat_conv_pct": round(r_conv["treat_mean"] * 100, 2),
            "conv_rel_lift_pct": round(r_conv["rel_lift_pct"], 2),
            "conv_p_raw": float(r_conv["p_value"]),
            "net_profit_diff_usd": round(r_net["abs_diff"], 4),
            "net_profit_p_raw": float(r_net["p_value"]),
        })

seg_df = pd.DataFrame(seg_rows)

# Apply Benjamini-Hochberg FDR correction across all 8 segment tests
_, q_conv, _, _ = multipletests(seg_df["conv_p_raw"], alpha=0.05, method="fdr_bh")
_, q_net, _, _ = multipletests(seg_df["net_profit_p_raw"], alpha=0.05, method="fdr_bh")

seg_df["conv_q_bh"] = np.round(q_conv, 5)
seg_df["conv_sig_bh_05"] = q_conv < 0.05
seg_df["net_profit_q_bh"] = np.round(q_net, 5)
seg_df["net_profit_sig_bh_05"] = q_net < 0.05
seg_df["conv_p_raw"] = seg_df["conv_p_raw"].round(5)
seg_df["net_profit_p_raw"] = seg_df["net_profit_p_raw"].round(5)

print(
    seg_df[
        [
            "segment",
            "comparison",
            "conv_rel_lift_pct",
            "conv_p_raw",
            "conv_q_bh",
            "conv_sig_bh_05",
            "net_profit_diff_usd",
            "net_profit_q_bh",
        ]
    ].to_string(index=False)
)

# Week 1 vs Week 2 Novelty Decay Test (Returning users in SRM-clean devices)
print("\nNovelty Decay Check (Returning Shoppers: Week 1 vs Week 2 Session Conversion):")
ret_daily = daily_df[
    (daily_df["user_type"] == "returning")
    & (daily_df["device_os"].isin(["Desktop_Web", "Android"]))
]
nov_rows = []
for v in variants_order:
    v_sub = ret_daily[ret_daily["variant"] == v]
    w1 = v_sub[v_sub["exp_week"] == "Week 1"]
    w2 = v_sub[v_sub["exp_week"] == "Week 2"]

    o1, s1 = int(w1["daily_orders"].sum()), int(w1["daily_sessions"].sum())
    o2, s2 = int(w2["daily_orders"].sum()), int(w2["daily_sessions"].sum())
    z_nov, p_nov = proportions_ztest(np.array([o1, o2]), np.array([s1, s2]))
    nov_rows.append({
        "variant": v,
        "week1_conv_pct": round(100.0 * o1 / s1, 2),
        "week2_conv_pct": round(100.0 * o2 / s2, 2),
        "w1_to_w2_drop_pts": round(100.0 * (o2 / s2 - o1 / s1), 2),
        "p_value": round(float(p_nov), 5),
        "novelty_decay_detected": bool((o1 / s1 > o2 / s2) and (p_nov < 0.05)),
    })

novelty_df = pd.DataFrame(nov_rows)
print(novelty_df.to_string(index=False))

# ---------------------------------------------------------
# MODULE 6: GUARDRAIL AUDIT & 12-MONTH UNIT ECONOMICS
# ---------------------------------------------------------
print("\n" + "=" * 65)
print("MODULE 6: GUARDRAIL AUDIT & 12-MONTH NET UNIT ECONOMICS")
print("=" * 65)

guard_rows = []
for v in variants_order:
    t_sub = telemetry_df[telemetry_df["variant"] == v]
    u_sub = srm_clean_df[srm_clean_df["variant"] == v]
    p95_ms = float(np.percentile(t_sub["latency_ms"], 95))
    err_pct = float(t_sub["is_error"].mean() * 100.0)
    retry_pct = float(t_sub["is_retry"].mean() * 100.0)
    avg_q_cost = float(t_sub["api_cost_usd"].mean())
    cost_per_user = float(u_sub["total_api_cost_usd"].mean())

    # Long-query subset stats for root-cause proof
    t_long = t_sub[t_sub["query_length_type"] == "long"]
    long_p95_ms = float(np.percentile(t_long["latency_ms"], 95))
    long_err_pct = float(t_long["is_error"].mean() * 100.0)

    p95_pass = p95_ms <= P95_LATENCY_CAP_MS
    err_pass = err_pct < ERROR_RATE_CAP_PCT

    guard_rows.append({
        "variant": v,
        "total_queries": int(len(t_sub)),
        "p95_latency_ms": round(p95_ms, 0),
        "p95_status": "PASS" if p95_pass else "BREACH (>2500ms)",
        "error_rate_pct": round(err_pct, 2),
        "error_status": "PASS" if err_pass else "BREACH (>=2.0%)",
        "retry_rate_pct": round(retry_pct, 2),
        "avg_cost_per_query_usd": round(avg_q_cost, 4),
        "avg_cost_per_user_usd": round(cost_per_user, 4),
        "long_query_p95_ms": round(long_p95_ms, 0),
        "long_query_error_pct": round(long_err_pct, 2),
    })

guard_df = pd.DataFrame(guard_rows)
print(
    guard_df[
        ["variant", "p95_latency_ms", "p95_status", "error_rate_pct", "error_status", "avg_cost_per_user_usd"]
    ].to_string(index=False)
)

# 12-Month Net Unit Economics across 4 rollout options (1M annual shoppers)
# Store device traffic mix: 40% Desktop_Web, 60% Mobile (Android + iOS)
def mean_net_profit(variant_name, device_filter=None):
    sub = srm_clean_df[srm_clean_df["variant"] == variant_name]
    if device_filter is not None:
        sub = sub[sub["device_os"] == device_filter]
    return float(sub["net_profit_usd"].mean())


def mean_api_cost(variant_name, device_filter=None):
    sub = srm_clean_df[srm_clean_df["variant"] == variant_name]
    if device_filter is not None:
        sub = sub[sub["device_os"] == device_filter]
    return float(sub["total_api_cost_usd"].mean())


# Incremental net profit per user vs A_control (using Android as unbiased Mobile proxy)
inc_b_all = mean_net_profit("B_smart_ai") - mean_net_profit("A_control")
inc_c_all = mean_net_profit("C_budget_ai") - mean_net_profit("A_control")

inc_b_desk = mean_net_profit("B_smart_ai", "Desktop_Web") - mean_net_profit("A_control", "Desktop_Web")
inc_b_mob = mean_net_profit("B_smart_ai", "Android") - mean_net_profit("A_control", "Android")
inc_c_desk = mean_net_profit("C_budget_ai", "Desktop_Web") - mean_net_profit("A_control", "Desktop_Web")
inc_c_mob = mean_net_profit("C_budget_ai", "Android") - mean_net_profit("A_control", "Android")

cost_b_desk = mean_api_cost("B_smart_ai", "Desktop_Web")
cost_b_mob = mean_api_cost("B_smart_ai", "Android")
cost_c_desk = mean_api_cost("C_budget_ai", "Desktop_Web")
cost_c_mob = mean_api_cost("C_budget_ai", "Android")

rollout_options = [
    {
        "strategy": "1. Global B_smart_ai (100% Traffic)",
        "annual_api_cost_usd": round((0.40 * cost_b_desk + 0.60 * cost_b_mob) * ANNUAL_TRAFFIC, 0),
        "annual_incremental_net_profit_usd": round((0.40 * inc_b_desk + 0.60 * inc_b_mob) * ANNUAL_TRAFFIC, 0),
        "guardrail_risk": "HIGH (Breaches p95 speed & error caps)",
        "recommendation": "DO NOT SHIP",
    },
    {
        "strategy": "2. Global C_budget_ai (100% Traffic)",
        "annual_api_cost_usd": round((0.40 * cost_c_desk + 0.60 * cost_c_mob) * ANNUAL_TRAFFIC, 0),
        "annual_incremental_net_profit_usd": round((0.40 * inc_c_desk + 0.60 * inc_c_mob) * ANNUAL_TRAFFIC, 0),
        "guardrail_risk": "LOW (Passes all speed & error caps)",
        "recommendation": "SAFE BASELINE SHIP (after iOS SRM fix)",
    },
    {
        "strategy": "3. Targeted B_smart_ai on Desktop (40%) Only",
        "annual_api_cost_usd": round((0.40 * cost_b_desk) * ANNUAL_TRAFFIC, 0),
        "annual_incremental_net_profit_usd": round((0.40 * inc_b_desk) * ANNUAL_TRAFFIC, 0),
        "guardrail_risk": "MEDIUM (Must cap/optimize long queries)",
        "recommendation": "PILOT AFTER LONG-QUERY FIX",
    },
    {
        "strategy": "4. Hybrid: B on Desktop (40%, post-fix) + C on Mobile (60%)",
        "annual_api_cost_usd": round((0.40 * cost_b_desk + 0.60 * cost_c_mob) * ANNUAL_TRAFFIC, 0),
        "annual_incremental_net_profit_usd": round((0.40 * inc_b_desk + 0.60 * inc_c_mob) * ANNUAL_TRAFFIC, 0),
        "guardrail_risk": "MEDIUM (Requires long-query cap on B + iOS SRM fix)",
        "recommendation": "HIGHEST UPSIDE ROADMAP",
    },
]

rollout_df = pd.DataFrame(rollout_options)
print("\n12-Month Projected Unit Economics (1,000,000 Annual Users):")
print(rollout_df.to_string(index=False))

# ---------------------------------------------------------
# SAVE ALL 6 OUTPUT FILES TO data/processed/
# ---------------------------------------------------------
srm_df.to_csv(PROCESSED_DIR / "srm_checks.csv", index=False)
primary_df.to_csv(PROCESSED_DIR / "primary_results_cuped.csv", index=False)
seg_df.to_csv(PROCESSED_DIR / "segment_bh_results.csv", index=False)
guard_df.to_csv(PROCESSED_DIR / "guardrail_summary.csv", index=False)
rollout_df.to_csv(PROCESSED_DIR / "rollout_unit_economics.csv", index=False)

# Save clean ground-truth JSON bundle for Step 5 (AI-Assisted Readout + Human QA)
ai_payload = {
    "experiment_name": "AI Conversational Shopping Assistant A/B/C Test",
    "date_window": "2026-11-02 to 2026-11-15",
    "clean_users_total": int(len(users_df)),
    "srm_clean_users_analyzed": int(len(srm_clean_df)),
    "bonferroni_alpha": BONFERRONI_ALPHA,
    "cuped_variance_reduction_pct": {
        "gross_revenue": round(var_red_rev, 2),
        "net_profit": round(var_red_net, 2),
    },
    "srm_checks": srm_df.to_dict(orient="records"),
    "aa_balance": aa_df.to_dict(orient="records"),
    "primary_results_cuped": primary_df.to_dict(orient="records"),
    "segment_bh_results": seg_df.to_dict(orient="records"),
    "novelty_decay": novelty_df.to_dict(orient="records"),
    "guardrail_summary": guard_df.to_dict(orient="records"),
    "rollout_unit_economics": rollout_df.to_dict(orient="records"),
}

with open(PROCESSED_DIR / "experiment_summary_for_ai.json", "w", encoding="utf-8") as f:
    json.dump(ai_payload, f, indent=2)

print(f"\nSuccess! Saved 6 processed files into: {PROCESSED_DIR}")
