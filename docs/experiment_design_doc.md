# Experiment Design Doc: AI Conversational Shopping Assistant (A/B/C Test)

**Status:** Pre-Registered (Locked Before Data Collection)
**Owner:** Data Analytics Team
**Store:** Online Sneaker Store (E-Commerce Web & Mobile)

## 1. Objective & Hypothesis
Replace or supplement the legacy rule-based search/FAQ widget with an LLM-powered conversational shopping assistant to help shoppers find the right pair faster and complete checkout.

- **Hypothesis (Group B vs. A):** The full-capability AI assistant will increase checkout conversion rate by at least +12% relative (+0.48 percentage points, from 4.00% to 4.48%) compared to the legacy search bar, *without* breaching speed, error, or unit-cost guardrails.
- **Hypothesis (Group C vs. A):** A lighter, lower-cost AI assistant will deliver positive net profit per user after subtracting API costs, with faster response times than Group B.

## 2. Experiment Arms & Randomization
- **Randomization Unit:** `user_id` (NOT `session_id`), so returning shoppers stay locked to one experience across repeat visits and never cause crossover contamination.
- **Traffic Split:** Equal 33.3% / 33.3% / 33.3% random assignment.
  - **Group A (Control):** Current rule-based search bar & FAQ widget.
  - **Group B (Smart AI):** Full LLM shopping assistant (est. $0.06/question, avg. 2.5 questions/user = $0.15/user).
  - **Group C (Budget AI):** Lightweight LLM assistant (est. $0.012/question, avg. 2.5 questions/user = $0.03/user).

## 3. Metric Hierarchy
- **Primary Metric (Decision Driver):** Checkout Conversion Rate & Net Revenue per User (after AI inference cost).
- **Guardrail Metrics (Must NOT Break):**
  - `p95 Latency` (speed for the slowest 5% of clicks): At most 2.5 seconds per AI reply.
  - `AI API Cost per User`: Group B must earn enough extra gross profit to clear its $0.15/user cost (break-even lift = +11.0% relative); Group C must clear $0.03/user (break-even lift = +2.2% relative).
  - `Error / Refusal Rate`: Less than 2.0% of total queries.
- **Diagnostic Metrics (Debugging Only):** Follow-up/retry rate, add-to-cart funnel drop-off, desktop vs. mobile split, new vs. returning cohorts, Week 1 vs. Week 2 conversion trend.

## 4. Sample Size, Power & Duration
- **Baseline Conversion Rate:** 4.00% (estimated store baseline)
- **Minimum Detectable Effect (MDE):** +12.0% relative (+0.48 percentage points, target 4.48%)
- **Statistical Power:** 80%
- **Significance Level (Alpha):** 5.0% overall (two-sided), adjusted to **2.5%** per comparison via Bonferroni correction (2 comparisons: B vs. A, C vs. A).
- **Required Sample Size:** **33,496 users per group** (**100,488 total users**).
- **Planned Duration:** Minimum **14 full days** (2 complete Monday–Sunday weekly cycles) at ~7,500 eligible daily shoppers, so weekend shopping surges do not skew results. No early stopping for "good news."

## 5. Pre-Analysis Data Integrity Gates
Before reading conversion lift, the test must pass:
1. **Sample Ratio Mismatch (SRM) Chi-Square Check:** Confirm traffic splits match 33.3/33.3/33.3 (p-value greater than 0.001).
2. **Crossover Check:** Flag/exclude users exposed to multiple arms.
3. **A/A Balance Check:** Confirm pre-experiment spend, device mix, and user tenure are balanced across A, B, and C.
4. **Novelty Check:** Compare Week 1 vs. Week 2 lift separately before concluding results are durable.

## 6. Ship / Hold Decision Rules
- **Ship Globally:** Statistically significant lift above MDE AND positive net profit after AI cost AND zero guardrail breaches.
- **Targeted / Partial Rollout:** Profitable only in specific segments (e.g., desktop or high-intent shoppers) OR guardrail fails only for certain query types.
- **Do Not Ship (Hold / Revert):** Guardrail breached without mitigation, SRM unresolved, or net profit per user is negative.
