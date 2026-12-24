USE ai_ab_experiment_db;

-- ============================================================
-- CHECK 1: CATCH CROSSOVER SHOPPERS (Bug #2)
-- Did anyone accidentally get handed more than 1 wristband?
-- ============================================================
WITH user_variant_counts AS (
    SELECT
        user_id,
        COUNT(DISTINCT variant) AS variants_seen
    FROM assignments
    GROUP BY user_id
)
SELECT
    COUNT(*) AS total_users_assigned,
    SUM(CASE WHEN variants_seen > 1 THEN 1 ELSE 0 END) AS crossover_users,
    ROUND(100.0 * SUM(CASE WHEN variants_seen > 1 THEN 1 ELSE 0 END) / COUNT(*), 3) AS crossover_pct
FROM user_variant_counts;

-- Peek at 10 crossover shoppers to see how their wristband switched
SELECT
    user_id,
    COUNT(DISTINCT variant) AS variants_seen,
    GROUP_CONCAT(variant ORDER BY assigned_at SEPARATOR ' -> ') AS variant_path
FROM assignments
GROUP BY user_id
HAVING COUNT(DISTINCT variant) > 1
LIMIT 10;


-- ============================================================
-- CHECK 2A: OVERALL TRAFFIC SPLIT (SRM Preview - Clean Users)
-- Expected fair marble jar = 33.33% / 33.33% / 33.33%
-- ============================================================
WITH clean_users AS (
    SELECT user_id, MIN(variant) AS variant
    FROM assignments
    GROUP BY user_id
    HAVING COUNT(DISTINCT variant) = 1
)
SELECT
    variant,
    COUNT(*) AS user_count,
    ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 2) AS traffic_share_pct
FROM clean_users
GROUP BY variant
ORDER BY variant;


-- ============================================================
-- CHECK 2B: TRAFFIC SPLIT BY DEVICE OS (Catches Bug #1 on iOS!)
-- Uses a Window Function to calculate % inside each device
-- ============================================================
WITH clean_users AS (
    SELECT user_id, MIN(variant) AS variant
    FROM assignments
    GROUP BY user_id
    HAVING COUNT(DISTINCT variant) = 1
)
SELECT
    u.device_os,
    c.variant,
    COUNT(*) AS user_count,
    ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (PARTITION BY u.device_os), 2) AS device_share_pct
FROM clean_users c
INNER JOIN users u ON c.user_id = u.user_id
GROUP BY u.device_os, c.variant
ORDER BY u.device_os, c.variant;


-- ============================================================
-- CHECK 3: A/A COVARIATE BALANCE CHECK
-- Were Groups A, B, and C equally rich/active BEFORE the test?
-- ============================================================
WITH clean_users AS (
    SELECT user_id, MIN(variant) AS variant
    FROM assignments
    GROUP BY user_id
    HAVING COUNT(DISTINCT variant) = 1
)
SELECT
    c.variant,
    COUNT(*) AS clean_users,
    ROUND(100.0 * AVG(CASE WHEN u.user_type = 'returning' THEN 1 ELSE 0 END), 2) AS returning_pct,
    ROUND(AVG(u.pre_exp_sessions_30d), 2) AS avg_pre_sessions_30d,
    ROUND(AVG(u.pre_exp_revenue_90d), 2) AS avg_pre_revenue_90d
FROM clean_users c
INNER JOIN users u ON c.user_id = u.user_id
GROUP BY c.variant
ORDER BY c.variant;


-- ============================================================
-- CHECK 4A: GUARDRAIL EARLY WARNING (Catches Bug #4!)
-- Uses PERCENT_RANK() Window Function to find exact p95 speed
-- ============================================================
WITH clean_users AS (
    SELECT user_id, MIN(variant) AS variant
    FROM assignments
    GROUP BY user_id
    HAVING COUNT(DISTINCT variant) = 1
),
telemetry_ranked AS (
    SELECT
        c.variant,
        t.latency_ms,
        t.api_cost_usd,
        t.is_error,
        t.is_retry,
        PERCENT_RANK() OVER (PARTITION BY c.variant ORDER BY t.latency_ms) AS pct_rank
    FROM assistant_telemetry t
    INNER JOIN clean_users c ON t.user_id = c.user_id
)
SELECT
    variant,
    COUNT(*) AS total_queries,
    ROUND(AVG(latency_ms), 0) AS avg_latency_ms,
    MIN(CASE WHEN pct_rank >= 0.95 THEN latency_ms END) AS p95_latency_ms,
    ROUND(100.0 * AVG(is_error), 2) AS error_rate_pct,
    ROUND(100.0 * AVG(is_retry), 2) AS retry_rate_pct,
    ROUND(AVG(api_cost_usd), 4) AS avg_cost_per_query_usd
FROM telemetry_ranked
GROUP BY variant
ORDER BY variant;


-- ============================================================
-- CHECK 4B: ZOOM IN BY QUERY LENGTH (Why did Group B break?)
-- ============================================================
WITH clean_users AS (
    SELECT user_id, MIN(variant) AS variant
    FROM assignments
    GROUP BY user_id
    HAVING COUNT(DISTINCT variant) = 1
)
SELECT
    c.variant,
    t.query_length_type,
    COUNT(*) AS total_queries,
    ROUND(AVG(t.prompt_tokens + t.completion_tokens), 0) AS avg_total_tokens,
    ROUND(AVG(t.latency_ms), 0) AS avg_latency_ms,
    ROUND(100.0 * AVG(t.is_error), 2) AS error_rate_pct,
    ROUND(AVG(t.api_cost_usd), 4) AS avg_cost_per_query_usd
FROM assistant_telemetry t
INNER JOIN clean_users c ON t.user_id = c.user_id
GROUP BY c.variant, t.query_length_type
ORDER BY c.variant, FIELD(t.query_length_type, 'short', 'medium', 'long');
