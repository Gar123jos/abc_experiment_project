USE ai_ab_experiment_db;

-- ============================================================
-- VIEW 1: vw_clean_assignments
-- 104,650 clean users (drops the 350 crossover users) + traits
-- ============================================================
CREATE OR REPLACE VIEW vw_clean_assignments AS
WITH single_variant_users AS (
    SELECT
        user_id,
        MIN(variant) AS variant,
        MIN(assigned_at) AS assigned_at,
        MIN(exposure_channel) AS exposure_channel
    FROM assignments
    GROUP BY user_id
    HAVING COUNT(DISTINCT variant) = 1
)
SELECT
    s.user_id,
    s.variant,
    s.assigned_at,
    s.exposure_channel,
    u.signup_date,
    u.user_type,
    u.device_os,
    u.pre_exp_sessions_30d,
    u.pre_exp_revenue_90d
FROM single_variant_users s
INNER JOIN users u ON s.user_id = u.user_id;


-- ============================================================
-- VIEW 2: vw_user_experiment_summary
-- 1 row = 1 clean user (104,650 rows total)
-- Pre-aggregates each table first to prevent fan-out joins!
-- ============================================================
CREATE OR REPLACE VIEW vw_user_experiment_summary AS
WITH sess_agg AS (
    SELECT
        user_id,
        COUNT(*) AS total_sessions,
        MAX(used_assistant) AS used_assistant_flag,
        MAX(added_to_cart) AS added_to_cart_flag
    FROM sessions
    GROUP BY user_id
),
order_agg AS (
    SELECT
        user_id,
        COUNT(*) AS total_orders,
        1 AS converted_flag,
        SUM(order_value_usd) AS gross_revenue_usd,
        SUM(gross_margin_usd) AS gross_margin_usd
    FROM orders
    GROUP BY user_id
),
tel_agg AS (
    SELECT
        user_id,
        COUNT(*) AS total_queries,
        SUM(api_cost_usd) AS total_api_cost_usd,
        AVG(latency_ms) AS avg_latency_ms,
        SUM(is_error) AS error_queries,
        SUM(is_retry) AS retry_queries
    FROM assistant_telemetry
    GROUP BY user_id
)
SELECT
    c.user_id,
    c.variant,
    c.user_type,
    c.device_os,
    c.exposure_channel,
    c.pre_exp_sessions_30d,
    c.pre_exp_revenue_90d,
    COALESCE(s.total_sessions, 0) AS total_sessions,
    COALESCE(s.used_assistant_flag, 0) AS used_assistant_flag,
    COALESCE(s.added_to_cart_flag, 0) AS added_to_cart_flag,
    COALESCE(o.converted_flag, 0) AS converted_flag,
    COALESCE(o.total_orders, 0) AS total_orders,
    COALESCE(o.gross_revenue_usd, 0.00) AS gross_revenue_usd,
    COALESCE(o.gross_margin_usd, 0.00) AS gross_margin_usd,
    COALESCE(t.total_queries, 0) AS total_queries,
    COALESCE(t.total_api_cost_usd, 0.00000) AS total_api_cost_usd,
    ROUND(COALESCE(o.gross_margin_usd, 0.00) - COALESCE(t.total_api_cost_usd, 0.00000), 4) AS net_profit_usd,
    ROUND(t.avg_latency_ms, 1) AS avg_latency_ms,
    COALESCE(t.error_queries, 0) AS error_queries,
    COALESCE(t.retry_queries, 0) AS retry_queries
FROM vw_clean_assignments c
LEFT JOIN sess_agg s ON c.user_id = s.user_id
LEFT JOIN order_agg o ON c.user_id = o.user_id
LEFT JOIN tel_agg t ON c.user_id = t.user_id;


-- ============================================================
-- VIEW 3: vw_daily_funnel_trend
-- Daily + running cumulative totals (spots Week 1 Novelty!)
-- ============================================================
CREATE OR REPLACE VIEW vw_daily_funnel_trend AS
WITH daily_stats AS (
    SELECT
        s.session_date,
        CASE
            WHEN s.session_date <= '2026-11-08' THEN 'Week 1'
            ELSE 'Week 2'
        END AS exp_week,
        c.variant,
        c.device_os,
        c.user_type,
        COUNT(DISTINCT s.session_id) AS daily_sessions,
        SUM(s.used_assistant) AS daily_assistant_sessions,
        SUM(s.added_to_cart) AS daily_cart_sessions,
        COUNT(DISTINCT o.order_id) AS daily_orders,
        COALESCE(SUM(o.order_value_usd), 0.00) AS daily_revenue_usd,
        COALESCE(SUM(o.gross_margin_usd), 0.00) AS daily_gross_margin_usd
    FROM sessions s
    INNER JOIN vw_clean_assignments c ON s.user_id = c.user_id
    LEFT JOIN orders o ON s.session_id = o.session_id
    GROUP BY
        s.session_date,
        CASE WHEN s.session_date <= '2026-11-08' THEN 'Week 1' ELSE 'Week 2' END,
        c.variant,
        c.device_os,
        c.user_type
)
SELECT
    session_date,
    exp_week,
    variant,
    device_os,
    user_type,
    daily_sessions,
    daily_assistant_sessions,
    daily_cart_sessions,
    daily_orders,
    ROUND(100.0 * daily_orders / NULLIF(daily_sessions, 0), 2) AS daily_session_conv_pct,
    daily_revenue_usd,
    daily_gross_margin_usd,
    SUM(daily_sessions) OVER (
        PARTITION BY variant, device_os, user_type
        ORDER BY session_date
    ) AS cum_sessions,
    SUM(daily_orders) OVER (
        PARTITION BY variant, device_os, user_type
        ORDER BY session_date
    ) AS cum_orders
FROM daily_stats;


-- ============================================================
-- VIEW 4: vw_checkout_funnel
-- User-level funnel drop-off sliced by Variant & Device OS
-- ============================================================
CREATE OR REPLACE VIEW vw_checkout_funnel AS
SELECT
    variant,
    device_os,
    COUNT(*) AS assigned_users,
    SUM(used_assistant_flag) AS used_assistant_users,
    SUM(added_to_cart_flag) AS added_to_cart_users,
    SUM(converted_flag) AS converted_users,
    ROUND(100.0 * SUM(used_assistant_flag) / COUNT(*), 2) AS assistant_adoption_pct,
    ROUND(100.0 * SUM(added_to_cart_flag) / COUNT(*), 2) AS cart_rate_pct,
    ROUND(100.0 * SUM(converted_flag) / COUNT(*), 2) AS conversion_rate_pct,
    ROUND(100.0 * SUM(converted_flag) / NULLIF(SUM(added_to_cart_flag), 0), 2) AS cart_to_order_pct
FROM vw_user_experiment_summary
GROUP BY variant, device_os;
