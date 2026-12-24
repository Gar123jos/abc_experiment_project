# AI Verification Log (Human-in-the-Loop QA)

**Model Used:** `gemini-3.5-flash-lite` (`temperature=0.1`, JSON mode)
**Ground-Truth Source:** `data/processed/experiment_summary_for_ai.json`
**Reviewer:** Garima Joshi (Data Analyst)

## 1. Automated Audit Summary
- **Total numeric claims checked:** 13
- **Exact matches (`PASS`):** 13
- **Rounding differences (`CHECK`):** 0
- **Sign mismatches / failed claims (`FAIL`):** 0

## 2. Row-Attribution & Context Audit (What Robots Miss)
Review each row of `ai_qa_audit.csv` and verify:
- [x] Every `ai_row_context` matches its `matched_gt_row` (no numbers swapped between `B_smart_ai`, `C_budget_ai`, `Desktop_Web`, or `Android`).
- [x] Profit losses kept their negative sign (`-`) and are described as losses, never gains.
- [x] Significance wording matches our Bonferroni threshold (`p < 0.025`) and Benjamini-Hochberg `q-values` (`q < 0.05`)—no calling a non-significant slice a "winner."
- [x] Draft avoids overconfident absolutes (says "projected annual impact," not "guaranteed profit").
- [x] Draft clearly notes the **Mobile proxy assumption**: because `iOS` failed SRM, 12-month rollout math uses unbiased `Android` performance as a stand-in for all Mobile (60% traffic), which needs re-validation after the `iOS` bug fix.

## 3. Manual Edits Made Before Publishing
- 0 numeric errors across 13 claims. Manual row-attribution and prose review passed with no wording edits needed.

