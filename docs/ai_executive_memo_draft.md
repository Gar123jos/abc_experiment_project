# AI-Drafted Executive Readout (Pre-Human-QA Draft)

> **Headline:** Hold full rollout of B_smart_ai due to guardrail breaches, but consider C_budget_ai or targeted B_smart_ai deployments after resolving SRM issues.

## Executive Summary
The experiment evaluated two AI assistant variants against a control over 104,650 total users. B_smart_ai showed strong conversion and gross revenue lifts, but breached p95 latency and error rate guardrails. C_budget_ai passed all technical guardrails while delivering positive net profit. CUPED variance reduction achieved 1.46 percent across gross revenue and net profit. The recommended next step is to fix iOS SRM issues and evaluate safer rollout strategies.

## Anomaly Alerts
### [HIGH] Severe SRM Detected on iOS
- **Finding:** iOS showed a significant sample ratio mismatch with a chi2 stat of 612.668 and a p-value of 9.136477925122494e-134.
- **Action:** Exclude iOS from the primary cohort and audit the routing/assignment code for mobile devices.

### [HIGH] B_smart_ai Guardrail Breaches
- **Finding:** B_smart_ai breached p95 latency at 4520.0 ms and error rate at 2.28 percent.
- **Action:** Do not roll out B_smart_ai to 100% traffic until performance and stability issues are resolved.

### [MEDIUM] Novelty Decay on B_smart_ai
- **Finding:** B_smart_ai experienced a statistically significant conversion drop from Week 1 to Week 2 of -0.62 percentage points with a p-value of 0.02272.
- **Action:** Monitor returning user engagement over a longer duration to measure true steady-state lift.

## Draft Slack Update (Product & Engineering)
```text
AI Assistant A/B/C Test update: B_smart_ai shows great conversion lift but breaches latency (4520ms) and error (2.28%) guardrails. C_budget_ai is safe and profitable. iOS showed severe SRM (p < 1e-130), so primary analysis relies on the Desktop+Android SRM-Clean cohort (75,269 users). Hold global B_smart_ai; consider C_budget_ai or targeted desktop pilot.
```

## Caveats & Limitations
- Caveat about excluding iOS from the primary cohort due to SRM
- Caveat about Week 1 novelty decay on returning users
- Caveat that rollout unit economics use Android as an unbiased proxy for Mobile
- Disclosure that the dataset is Python-simulated for portfolio demonstration

## Automated Caveat Screen (Keyword Sanity Check)
- PASS: iOS SRM root cause & exclusion
- PASS: Week 1 novelty decay
- MISSING - ADD MANUALLY: Long-query speed/error breach
- PASS: Cautions against global B_smart_ai launch
- PASS: Discloses simulated/synthetic data