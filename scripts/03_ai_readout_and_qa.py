import json
import os
import re
import sys
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv
from google import genai
from google.genai import types
from google.genai.errors import APIError

# ---------------------------------------------------------
# 1. SETUP PATHS, ENV & STEP 4 GROUND TRUTH
# ---------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent
PROCESSED_DIR = PROJECT_ROOT / "data" / "processed"
DOCS_DIR = PROJECT_ROOT / "docs"
DOCS_DIR.mkdir(parents=True, exist_ok=True)

load_dotenv(PROJECT_ROOT / ".env")

api_key = os.getenv("GEMINI_API_KEY", "").strip()
model_name = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()

if not api_key or api_key == "your_actual_gemini_api_key":
    print("ERROR: Missing GEMINI_API_KEY in .env. Add your key and re-run.")
    sys.exit(1)

ground_truth_path = PROCESSED_DIR / "experiment_summary_for_ai.json"
if not ground_truth_path.exists():
    print(f"ERROR: Could not find {ground_truth_path}. Run Step 4 first.")
    sys.exit(1)

with open(ground_truth_path, "r", encoding="utf-8") as f:
    ground_truth = json.load(f)

valid_sections = list(ground_truth.keys())

# ---------------------------------------------------------
# 2. BUILD STRICT GROUNDED PROMPT FOR GEMINI
# ---------------------------------------------------------
prompt = f"""
You are a senior analytics writer drafting a concise stakeholder update for an e-commerce Product & Engineering team.
NOTE: This experiment uses Python-simulated telemetry for an analytics portfolio project. Mention that clearly in caveats.

STRICT GROUNDING RULES:
1. Rely ONLY on numbers present inside GROUND_TRUTH_JSON below. Do not invent, guess, or compute new unsupported metrics.
2. Preserve exact negative signs for losses (for example, -41200, NOT 41200).
3. Do NOT recommend shipping B_smart_ai to 100% of traffic while p95 latency and error guardrails breach limits.
4. Keep numbers faithful to the exact device/segment/strategy row they came from.
5. In "claims_to_verify", list 10 to 15 important single-number claims used in your memo, using exact top-level keys from this list for "source_section": {valid_sections}.

Return ONLY valid JSON matching this exact structure:
{{
  "executive_headline": "One clear sentence giving the ship/hold recommendation.",
  "executive_summary": "3 to 4 plain-English sentences summarizing conversion, CUPED, net profit after AI cost, guardrails, and next step.",
  "anomaly_alerts": [
    {{
      "severity": "HIGH | MEDIUM | LOW",
      "title": "Short issue title",
      "finding": "Plain-English explanation citing exact numbers from GROUND_TRUTH_JSON",
      "action": "Specific next step for engineering or product"
    }}
  ],
  "slack_update_message": "Concise Slack-ready update (under 150 words) for Product & Engineering leads.",
  "caveats_and_limitations": [
    "Caveat about excluding iOS from the primary cohort due to SRM",
    "Caveat about Week 1 novelty decay on returning users",
    "Caveat that rollout unit economics use Android as an unbiased proxy for Mobile",
    "Disclosure that the dataset is Python-simulated for portfolio demonstration"
  ],
  "claims_to_verify": [
    {{
      "claim_text": "Short sentence containing ONE numeric value",
      "reported_value": -41200,
      "source_section": "rollout_unit_economics",
      "source_field": "annual_incremental_net_profit_usd",
      "row_context": "Strategy 1: Global B_smart_ai"
    }}
  ]
}}

GROUND_TRUTH_JSON:
{json.dumps(ground_truth, indent=2)}
"""

# ---------------------------------------------------------
# 3. CALL GEMINI API (LOW TEMPERATURE + JSON MODE)
# ---------------------------------------------------------
def clean_json_text(raw_text):
    if not raw_text or not raw_text.strip():
        raise ValueError("Model returned an empty response.")
    cleaned = raw_text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


print(f"Sending Step 4 summary JSON to {model_name}...")
client = genai.Client(api_key=api_key)

try:
    response = client.models.generate_content(
        model=model_name,
        contents=prompt,
        config=types.GenerateContentConfig(
            temperature=0.1,
            response_mime_type="application/json",
        ),
    )
    ai_readout = json.loads(clean_json_text(response.text))
except APIError as err:
    print(f"Gemini APIError: {err}")
    print("Tip: Check GEMINI_API_KEY, wait ~60s if you hit a 429 rate limit, or verify GEMINI_MODEL in AI Studio.")
    sys.exit(1)
except json.JSONDecodeError as err:
    print(f"JSON parsing failed: {err}")
    print("Raw output snippet:", (response.text or "")[:400])
    sys.exit(1)

# Save raw structured AI output
readout_path = PROCESSED_DIR / "ai_executive_readout.json"
with open(readout_path, "w", encoding="utf-8") as f:
    json.dump(ai_readout, f, indent=2)

# ---------------------------------------------------------
# 4. AUTOMATED FACT-CHECKER (CLAIMS vs. GROUND TRUTH)
# ---------------------------------------------------------
ID_KEYS = ("scope", "covariate", "comparison", "metric", "segment", "variant", "strategy")


def parse_number(val):
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    cleaned = str(val).replace(",", "").replace("$", "").replace("%", "").strip()
    try:
        return float(cleaned)
    except ValueError:
        return None


def extract_candidates(gt_dict, section, field):
    """Return list of (float_val, row_hint) for gt_dict[section][field]."""
    if section not in gt_dict:
        return []
    obj = gt_dict[section]
    if isinstance(obj, (int, float)) and not isinstance(obj, bool):
        return [(float(obj), section)]
    if isinstance(obj, dict):
        v = obj.get(field)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return [(float(v), f"{section}.{field}")]
        return []
    if isinstance(obj, list):
        matches = []
        for row in obj:
            if isinstance(row, dict) and field in row:
                v = row[field]
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    hints = [f"{k}={row[k]}" for k in ID_KEYS if k in row]
                    matches.append((float(v), " | ".join(hints) if hints else "row"))
        return matches
    return []


def tolerance_for_field(field_name, gt_val):
    fl = field_name.lower()
    if any(k in fl for k in ("p_value", "q_bh", "p_raw", "alpha")):
        return max(0.0005, abs(gt_val) * 0.02)
    if "pct" in fl:
        return 0.1
    if "usd" in fl and abs(gt_val) < 5:
        return 0.01
    return max(1.0, abs(gt_val) * 0.005)


audit_rows = []
for idx, claim in enumerate(ai_readout.get("claims_to_verify", []), start=1):
    claim_text = str(claim.get("claim_text", ""))
    reported_raw = claim.get("reported_value")
    reported_num = parse_number(reported_raw)
    section = str(claim.get("source_section", "")).strip()
    field = str(claim.get("source_field", "")).strip()
    ai_row_ctx = str(claim.get("row_context", "")).strip()

    if reported_num is None:
        audit_rows.append({
            "claim_id": idx,
            "status": "MANUAL_CHECK (Non-numeric)",
            "claim_text": claim_text,
            "reported_value": reported_raw,
            "nearest_gt_value": None,
            "diff": None,
            "source_section": section,
            "source_field": field,
            "ai_row_context": ai_row_ctx,
            "matched_gt_row": "",
        })
        continue

    candidates = extract_candidates(ground_truth, section, field)
    if not candidates:
        audit_rows.append({
            "claim_id": idx,
            "status": "FAIL (Section/Field Not Found)",
            "claim_text": claim_text,
            "reported_value": reported_num,
            "nearest_gt_value": None,
            "diff": None,
            "source_section": section,
            "source_field": field,
            "ai_row_context": ai_row_ctx,
            "matched_gt_row": "",
        })
        continue

    best_gt, best_hint = min(candidates, key=lambda pair: abs(reported_num - pair[0]))
    diff = abs(reported_num - best_gt)
    abs_diff = abs(abs(reported_num) - abs(best_gt))
    tol = tolerance_for_field(field, best_gt)

    if diff <= 1e-4:
        status = "PASS (Exact)"
    elif diff <= tol:
        status = "CHECK (Rounding)"
    elif abs_diff <= tol:
        status = "FAIL (Sign Mismatch!)"
    else:
        status = "FAIL (Mismatch - Verify!)"

    audit_rows.append({
        "claim_id": idx,
        "status": status,
        "claim_text": claim_text,
        "reported_value": reported_num,
        "nearest_gt_value": best_gt,
        "diff": round(reported_num - best_gt, 5),
        "source_section": section,
        "source_field": field,
        "ai_row_context": ai_row_ctx,
        "matched_gt_row": best_hint,
    })

audit_df = pd.DataFrame(audit_rows)
audit_path = PROCESSED_DIR / "ai_qa_audit.csv"
audit_df.to_csv(audit_path, index=False)

# Quick keyword caveat check (sanity screen only—human review still required!)
combined_text = " ".join([
    str(ai_readout.get("executive_headline", "")),
    str(ai_readout.get("executive_summary", "")),
    str(ai_readout.get("slack_update_message", "")),
    " ".join(
        f"{a.get('title', '')} {a.get('finding', '')}"
        for a in ai_readout.get("anomaly_alerts", [])
    ),
    " ".join(str(c) for c in ai_readout.get("caveats_and_limitations", [])),
]).lower()

caveat_checks = [
    ("iOS SRM root cause & exclusion", ("ios" in combined_text) and any(k in combined_text for k in ("srm", "sample ratio", "mismatch", "split"))),
    ("Week 1 novelty decay", any(k in combined_text for k in ("novelty", "week 1", "week 2"))),
    ("Long-query speed/error breach", ("long" in combined_text) and any(k in combined_text for k in ("latency", "slow", "error", "timeout"))),
    ("Cautions against global B_smart_ai launch", any(k in combined_text for k in ("do not ship", "don't ship", "hold", "not launch", "not ship", "hybrid", "targeted"))),
    ("Discloses simulated/synthetic data", any(k in combined_text for k in ("simulat", "synthetic"))),
]

# ---------------------------------------------------------
# 5. WRITE READABLE MARKDOWN MEMO DRAFT FOR STAKEHOLDERS
# ---------------------------------------------------------
memo_lines = [
    "# AI-Drafted Executive Readout (Pre-Human-QA Draft)",
    "",
    f"> **Headline:** {ai_readout.get('executive_headline', '')}",
    "",
    "## Executive Summary",
    str(ai_readout.get("executive_summary", "")),
    "",
    "## Anomaly Alerts",
]

for alert in ai_readout.get("anomaly_alerts", []):
    sev = alert.get("severity", "INFO")
    title = alert.get("title", "Alert")
    finding = alert.get("finding", "")
    action = alert.get("action", "")
    memo_lines.extend([
        f"### [{sev}] {title}",
        f"- **Finding:** {finding}",
        f"- **Action:** {action}",
        "",
    ])

memo_lines.extend([
    "## Draft Slack Update (Product & Engineering)",
    "```text",
    str(ai_readout.get("slack_update_message", "")),
    "```",
    "",
    "## Caveats & Limitations",
])
for cav in ai_readout.get("caveats_and_limitations", []):
    memo_lines.append(f"- {cav}")

memo_lines.extend(["", "## Automated Caveat Screen (Keyword Sanity Check)"])
for label, passed in caveat_checks:
    memo_lines.append(f"- {'PASS' if passed else 'MISSING - ADD MANUALLY'}: {label}")

memo_path = DOCS_DIR / "ai_executive_memo_draft.md"
memo_path.write_text("\n".join(memo_lines), encoding="utf-8")

# ---------------------------------------------------------
# 6. PRINT TERMINAL SUMMARY
# ---------------------------------------------------------
print("\n" + "=" * 65)
print("STEP 5 COMPLETE: AI DRAFT + AUTOMATED QA AUDIT")
print("=" * 65)
print("Headline:", ai_readout.get("executive_headline", ""))
print("\nClaim Audit Counts:")
if not audit_df.empty:
    print(audit_df["status"].value_counts().to_string())
else:
    print("WARNING: AI returned 0 claims_to_verify rows.")

print("\nAutomated Caveat Screen:")
for label, passed in caveat_checks:
    print(f"  [{'PASS' if passed else 'MISSING'}] {label}")

print(f"\nSaved files:\n  - {readout_path}\n  - {audit_path}\n  - {memo_path}")
