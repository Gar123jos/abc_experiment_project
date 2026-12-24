# AI Shopping Assistant — Multi-Variant A/B/C Experiment & ROI Engine

**Author:** Garima Joshi  
**Tech Stack:** Microsoft Excel · MySQL · Python (`pandas`, `numpy`, `scipy`, `statsmodels`, `sqlalchemy`, `pymysql`, `google-genai`) · Power BI Desktop (DAX)

> ### Executive Recommendation
> **Hold Global `B_smart_ai` (100% traffic).** Although all four modeled rollout strategies generate positive projected net profit before guardrails (~$128K–$267K/year across 1M users), `B_smart_ai` **breaches both operational guardrails** (`4,520 ms` p95 latency vs. `2,500 ms` cap; `2.28%` error rate vs. `< 2.0%` cap), exhibits **Week 1 novelty decay** among returning shoppers, shows a non-significant slight profit drag on Android (`-$0.01`/user, `q = 0.0769`), and is impacted by an **iOS Sample Ratio Mismatch (SRM)**.
>
> **Recommended 3-Step Rollout Plan:**
> 1. **Fix the iOS assignment routing bug** (`A_control` 39% vs. `B_smart_ai` 28%, `p < 0.0001`) and re-validate mobile traffic.
> 2. **Ship `C_budget_ai` as the safe baseline** — passes both speed (`1,751 ms` p95) and error (`1.13%`) guardrails while delivering ~$128K projected annual net profit.
> 3. **Pilot a Hybrid Rollout (`B_smart_ai` on Desktop + `C_budget_ai` on Mobile)** *after* engineering caps/optimizes long-query prompts on `B_smart_ai` — projected to unlock **$267,436–$267,440/year** in net profit (~$359.7K incremental gross margin vs. ~$92.3K API cost), tolerating up to a **390% API cost multiplier** before breaking even.

---

## Dashboard Preview (Power BI)

| Page 1: Health & Integrity | Page 2: Experiment Scorecard | Page 3: Rollout Simulator |
| :---: | :---: | :---: |
| ![Health & Integrity Dashboard](powerbi/page1_health_integrity.png) | ![Experiment Scorecard Dashboard](powerbi/page2_experiment_scorecard.png) | ![Rollout Simulator Dashboard](powerbi/page3_rollout_simulator.png) |

---

## 1. Business Problem & Pre-Registered Design

An online sneaker store wants to replace its rule-based search/FAQ bar (`A_control`) with an LLM-powered conversational shopping assistant. Before committing to a full rollout, leadership needs to test two options against the current baseline while protecting site speed, error rates, and net margin:

* **`A_control`:** Legacy rule-based search bar and FAQ widget.
* **`B_smart_ai`:** Full-capability LLM shopping assistant (pre-test estimate: `$0.06`/query, `~$0.15`/user across 2.5 avg queries).
* **`C_budget_ai`:** Lightweight, lower-cost LLM assistant (pre-test estimate: `$0.012`/query, `~$0.03`/user across 2.5 avg queries).

### Pre-Registration Summary (`docs/experiment_design_doc.md` & `excel/ab_test_sizer_and_roi.xlsx`)
* **Randomization Unit:** `user_id` (not `session_id`) to prevent cross-session crossover contamination.
* **Traffic Allocation:** Equal 33.3% / 33.3% / 33.3% split across arms.
* **Duration:** 14 days / 2 full Monday–Sunday weekly cycles (`2026-11-02` to `2026-11-15`).
* **Sample Size Plan (Excel):** `33,496` users/group (`100,488` total) for `4.00%` baseline conversion, `+12.0%` relative MDE (`+0.48` pct pts → `4.48%`), `80%` power, and Bonferroni-adjusted two-sided `α = 0.025` (`0.05 / 2` comparisons vs. control).
* **Pre-Launch Break-Even Thresholds:** Assuming `$85` AOV and `40%` gross margin (`$34.00` gross profit/order), `B_smart_ai` required `+11.0%` relative lift (`4.44%`) to cover estimated API costs; `C_budget_ai` required `+2.2%` (`4.09%`).
* **Metric Hierarchy:**
  * **Primary:** Checkout Conversion Rate & Net Revenue/Profit per User (after AI inference cost).
  * **Guardrails:** p95 latency ≤ `2,500 ms` · Error/refusal rate `< 2.0%`.
  * **Diagnostics:** Retry rate, checkout funnel drop-off, device & cohort slices, Week 1 vs. Week 2 trend.

> **Data Transparency Note:** Telemetry is **Python-simulated (`SEED = 42`, 105,000 users)** across 5 normalized MySQL tables (`users`, `assignments`, `sessions`, `assistant_telemetry`, `orders`) to reflect realistic production failure modes rather than an idealized toy CSV. Four real-world traps were deliberately seeded: an **iOS SRM routing bug**, **350 crossover users**, a **Week 1 novelty effect** on returning shoppers, and **long-query RAG token/latency/error creep**.

---

## 2. Data Integrity & Experiment Health Checks (MySQL + SciPy)

Before evaluating conversion lift, SQL integrity checks (`sql/02_data_integrity_checks.sql`) and Chi-Square SRM tests (`notebooks/02_statistical_analysis.py`) audited traffic trustworthiness:

* **Crossover Contamination:** Detected and excluded **350 users (`0.333%`)** exposed to more than one variant, leaving **104,650** single-variant users.
* **Sample Ratio Mismatch (SRM) Audit (Pass Gate: `p > 0.001`):**

| Scope | Clean Users | `A_control` | `B_smart_ai` | `C_budget_ai` | Chi² Stat | p-value | Status |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| **Overall (All Devices)** | 104,650 | 35% | 32% | 33% | 170.28 | 0.0000 | **FAIL (SRM Detected)** |
| **iOS** | 29,381 | 39% | 28% | 33% | 612.67 | 0.0000 | **FAIL (SRM Detected)** |
| **Desktop_Web** | 41,576 | 33% | 34% | 33% | 0.94 | 0.6254 | **PASS** |
| **Android** | 33,693 | 34% | 33% | 33% | 0.97 | 0.6169 | **PASS** |
| **SRM-Clean Cohort (Desktop + Android)** | **75,269** | **33%** | **33%** | **33%** | **0.91** | **0.6355** | **PASS** |

* **Analytical Decision:** Because `iOS` failed SRM, it was excluded from primary lift and unit-economics estimation. All downstream statistical testing uses the unbiased **75,269-user SRM-Clean Cohort (`Desktop_Web` + `Android`)**.
* **Pre-Experiment Balance & Fan-Out Prevention:** Pre-aggregated MySQL CTEs and views (`vw_clean_assignments`, `vw_user_experiment_summary`, `vw_daily_funnel_trend`, `vw_checkout_funnel`) ensure 1 row per user with no join multiplication, while one-way ANOVA checks verified balanced pre-experiment sessions and 90-day spend across arms.
* **Novelty Decay:** Returning shoppers on `B_smart_ai` showed elevated Week 1 conversion (Nov 2–8) that tapered noticeably across Week 2 (Nov 9–15), underscoring why a 14-day minimum window matters.

---

## 3. Key Experiment Findings

### A. Guardrail Performance
| Variant | p95 Latency (Cap: ≤ 2,500 ms) | Latency Status | Error Rate (Cap: < 2.0%) | Error Status |
| :--- | ---: | :--- | ---: | :--- |
| **`B_smart_ai`** | **4,520 ms** | **BREACH** | **2.28%** | **BREACH** |
| **`C_budget_ai`** | **1,751 ms** | **PASS** | **1.13%** | **PASS** |

Long, multi-constraint product queries drive `B_smart_ai`'s latency and error breaches via expanded RAG prompt/completion token payloads.

### B. Primary Lift & CUPED Variance Reduction
Using the 75,269-user SRM-Clean Cohort (`two-proportion z-test` for conversion, `Welch's t-test` for dollar metrics, and **CUPED** covariate adjustment on `pre_exp_revenue_90d`):
* Both `B_smart_ai` and `C_budget_ai` delivered positive per-user **Gross Revenue** and **Net Profit** lift with 95% confidence intervals remaining above `$0.00` (see Page 2 left chart in Power BI; full raw vs. CUPED stats saved in `data/processed/primary_results_cuped.csv`).
* **CUPED** tightened confidence-interval widths relative to raw Welch tests by adjusting for predictable baseline spending differences.

### C. Segment Deep-Dive (Benjamini-Hochberg FDR, `q < 0.05`)
To control false discoveries across 8 segment slices, raw p-values were adjusted using the Benjamini-Hochberg procedure:

| Segment | Comparison | Conv Rel. Lift (%) | BH q-value | Sig (`q < 0.05`) | Net Profit Diff / User |
| :--- | :--- | ---: | ---: | :---: | ---: |
| **Desktop_Web** | `B_smart_ai vs A_control` | +49.0% | 0.0000 | **TRUE** | **+$0.53** |
| **Desktop_Web** | `C_budget_ai vs A_control` | +13.5% | 0.0463 | **TRUE** | +$0.18 |
| **Android** | `B_smart_ai vs A_control` | +13.9% | 0.0769 | FALSE | **-$0.01** |
| **Android** | `C_budget_ai vs A_control` | +10.7% | 0.1401 | FALSE | +$0.09 |
| **new** | `B_smart_ai vs A_control` | +24.6% | 0.0055 | **TRUE** | +$0.04 |
| **new** | `C_budget_ai vs A_control` | +16.9% | 0.0499 | **TRUE** | +$0.16 |
| **returning** | `B_smart_ai vs A_control` | +40.8% | 0.0000 | **TRUE** | +$0.49 |
| **returning** | `C_budget_ai vs A_control` | +10.0% | 0.0892 | FALSE | +$0.13 |

### D. 12-Month Projected Unit Economics (1,000,000 Annual Users)
Scaled assuming a **40% Desktop / 60% Mobile** traffic split (using unbiased `Android` as proxy for Mobile pending the `iOS` SRM fix):

| Rollout Strategy | Projected Annual Net Profit | Guardrail Risk | Recommendation |
| :--- | ---: | :--- | :--- |
| **4. Hybrid: `B` on Desktop (40%, post-fix) + `C` on Mobile (60%)** | **~$267K** (`$267,436` CSV / `$267,440` DAX) | Medium (cap long queries + iOS fix) | **Highest-upside roadmap** |
| **3. Targeted `B_smart_ai` on Desktop (40%) Only** | **~$212K** | Medium (cap long queries on `B`) | Pilot after long-query optimization |
| **1. Global `B_smart_ai` (100% Traffic)** | **~$203K** | **High (breaches latency & error caps)** | **Do not ship** |
| **2. Global `C_budget_ai` (100% Traffic)** | **~$128K** | **Low (passes all guardrails)** | **Safe baseline ship** (post-iOS fix) |

*Note the key business insight:* **Desktop-only `B_smart_ai` (~$212K) outperforms Global `B_smart_ai` (~$203K)** by roughly ~$9K/year — rolling `B_smart_ai` out to Mobile adds API cost without positive marginal profit.

---

## 4. Verified AI-Assisted Readout (`notebooks/03_ai_readout_and_qa.py`)

Rather than copying LLM prose unchecked, `experiment_summary_for_ai.json` was passed to **`gemini-3.5-flash-lite`** (`temperature=0.1`, structured JSON mode) to draft stakeholder alerts and a Slack update, then verified by an automated claim checker (`data/processed/ai_qa_audit.csv`) plus manual human review (`docs/ai_verification_log.md`):

* **Numeric claims audited:** `13`
* **Exact matches (`PASS`):** `13 / 13`
* **Rounding discrepancies (`CHECK`):** `0`
* **Sign mismatches / failed claims (`FAIL`):** `0`

---

## 5. Repository Structure

```text
ai_assistant_ab_experiment/
├── docs/
│   ├── experiment_design_doc.md       # Pre-registered hypotheses, power inputs & guardrails
│   ├── ai_executive_memo_draft.md     # AI-drafted stakeholder memo & Slack update
│   └── ai_verification_log.md         # Human-in-the-loop QA log (13/13 claims audited)
├── excel/
│   └── ab_test_sizer_and_roi.xlsx     # Sample Size Sizer & Break-Even ROI Calculator
├── sql/
│   ├── 01_create_schema.sql           # 5 normalized tables + indexes
│   ├── 02_data_integrity_checks.sql   # Crossover, SRM, A/A balance & guardrail queries
│   └── 03_build_analysis_views.sql    # 4 reusable SQL views (fan-out safe)
├── notebooks/
│   ├── 01_generate_and_load.py        # Synthetic telemetry generator & MySQL loader
│   ├── 02_statistical_analysis.py     # SRM Chi², ANOVA, CUPED, Welch/z-tests, BH FDR, ROI
│   ├── 03_ai_readout_and_qa.py        # Grounded Gemini readout + automated claim auditor
│   └── 04_export_powerbi_tables.py    # Exports Power BI helper tables
├── data/
│   └── processed/                     # Aggregated CSVs & JSON summaries (raw CSVs gitignored)
├── powerbi/
│   ├── ai_assistant_ab_scorecard.pbix # 3-page dashboard with DAX What-If sliders
│   ├── page1_health_integrity.png
│   ├── page2_experiment_scorecard.png
│   └── page3_rollout_simulator.png
├── requirements.txt
├── .gitignore
└── README.md
```

---

## 6. How to Reproduce Locally

1. **Clone & install dependencies** (Python 3.10+ and local MySQL 8+ required):
   ```powershell
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   ```
2. **Create a `.env` file** in the project root (already excluded via `.gitignore`):
   ```env
   MYSQL_HOST=localhost
   MYSQL_PORT=3306
   MYSQL_USER=root
   MYSQL_PASSWORD=your_mysql_password
   MYSQL_DB=ai_ab_experiment_db
   GEMINI_API_KEY=your_gemini_api_key
   GEMINI_MODEL=gemini-3.5-flash-lite
   ```
3. **Create the MySQL schema & populate data:**
   * Run `sql/01_create_schema.sql` in MySQL Workbench.
   * Run `python notebooks\01_generate_and_load.py` (loads 105,000 simulated users with `SEED = 42`).
4. **Run SQL checks & build views:**
   * Execute `sql/02_data_integrity_checks.sql` and `sql/03_build_analysis_views.sql`.
5. **Run statistical tests, AI readout & Power BI exports:**
   ```powershell
   python notebooks\02_statistical_analysis.py
   python notebooks\03_ai_readout_and_qa.py
   python notebooks\04_export_powerbi_tables.py
   ```
6. **Open the dashboard:** Launch `powerbi/ai_assistant_ab_scorecard.pbix` in Power BI Desktop and point the CSV sources in Power Query to your local `data/processed/` folder if prompted.

---

## 7. Limitations & Reconciliation Notes

* **Simulated Telemetry:** Synthetic data models realistic e-commerce trade-offs for portfolio methodology; it does not reflect live store performance.
* **Mobile Proxy Assumption:** Because `iOS` failed SRM, 12-month rollout projections treat unbiased `Android` economics as a proxy for all Mobile traffic (60%) pending the `iOS` routing fix.
* **$4 Rounding Variance (CSV vs. Power BI):** Projected Hybrid annual net profit reads **`$267,436`** in `rollout_unit_economics.csv` vs. **`$267,440`** in Power BI DAX (`$359,708 − $92,268`). The `$4` (`0.0015%`) difference stems from per-user 4-decimal rounding in SQL's `vw_user_experiment_summary.net_profit_usd` vs. unrounded 5-decimal API costs aggregated in DAX across 1M annual users.
* **Novelty Horizon:** Two-week experiments surface initial cooling among returning users; a longer post-launch holdout is recommended to confirm steady-state retention and repeat purchase behavior.
* **Security:** `.env`, `.venv/`, and `data/raw/*.csv` are excluded via `.gitignore`.
