-- 1. Create the database (filing cabinet)
CREATE DATABASE IF NOT EXISTS ai_ab_experiment_db;
USE ai_ab_experiment_db;

-- Optional safety reset: if you ever want to start fresh, uncomment the 5 lines below
-- DROP TABLE IF EXISTS orders;
-- DROP TABLE IF EXISTS assistant_telemetry;
-- DROP TABLE IF EXISTS sessions;
-- DROP TABLE IF EXISTS assignments;
-- DROP TABLE IF EXISTS users;

-- 2. USERS: One row per shopper
CREATE TABLE IF NOT EXISTS users (
    user_id INT PRIMARY KEY,
    signup_date DATE NOT NULL,
    user_type VARCHAR(20) NOT NULL,          -- 'new' or 'returning'
    device_os VARCHAR(20) NOT NULL,          -- 'Desktop_Web', 'Android', or 'iOS'
    pre_exp_sessions_30d INT NOT NULL,       -- Visits in the 30 days BEFORE the test
    pre_exp_revenue_90d DECIMAL(10, 2) NOT NULL  -- Past spending BEFORE test (for CUPED!)
);

-- 3. ASSIGNMENTS: Which wristband (A, B, or C) each shopper received
CREATE TABLE IF NOT EXISTS assignments (
    assignment_id INT PRIMARY KEY,
    user_id INT NOT NULL,
    variant VARCHAR(20) NOT NULL,            -- 'A_control', 'B_smart_ai', 'C_budget_ai'
    assigned_at DATETIME NOT NULL,
    exposure_channel VARCHAR(10) NOT NULL,   -- 'web' or 'app'
    FOREIGN KEY (user_id) REFERENCES users(user_id)
);

-- 4. SESSIONS: One row per store visit during Nov 2 - Nov 15, 2026
CREATE TABLE IF NOT EXISTS sessions (
    session_id INT PRIMARY KEY,
    user_id INT NOT NULL,
    session_start DATETIME NOT NULL,
    session_date DATE NOT NULL,
    used_assistant TINYINT NOT NULL,         -- 1 = used search/AI, 0 = did not
    added_to_cart TINYINT NOT NULL,          -- 1 = added item to cart, 0 = did not
    FOREIGN KEY (user_id) REFERENCES users(user_id)
);

-- 5. ASSISTANT_TELEMETRY: Health & cost tracker per search/AI question
CREATE TABLE IF NOT EXISTS assistant_telemetry (
    query_id INT PRIMARY KEY,
    session_id INT NOT NULL,
    user_id INT NOT NULL,
    query_timestamp DATETIME NOT NULL,
    query_length_type VARCHAR(10) NOT NULL,  -- 'short', 'medium', or 'long'
    prompt_tokens INT NOT NULL,              -- Word-chunks sent IN (includes catalog context)
    completion_tokens INT NOT NULL,          -- Word-chunks AI wrote OUT
    latency_ms INT NOT NULL,                 -- Wait time in milliseconds (2500 ms = 2.5 sec)
    api_cost_usd DECIMAL(10, 5) NOT NULL,    -- Exact API bill for this single question
    is_error TINYINT NOT NULL,               -- 1 = timeout/refusal/error, 0 = succeeded
    is_retry TINYINT NOT NULL,               -- 1 = shopper re-asked, 0 = satisfied/moved on
    FOREIGN KEY (session_id) REFERENCES sessions(session_id),
    FOREIGN KEY (user_id) REFERENCES users(user_id)
);

-- 6. ORDERS: Completed checkout receipts
CREATE TABLE IF NOT EXISTS orders (
    order_id INT PRIMARY KEY,
    session_id INT NOT NULL,
    user_id INT NOT NULL,
    order_timestamp DATETIME NOT NULL,
    items_count INT NOT NULL,
    order_value_usd DECIMAL(10, 2) NOT NULL,
    gross_margin_usd DECIMAL(10, 2) NOT NULL, -- 40% of order value
    FOREIGN KEY (session_id) REFERENCES sessions(session_id),
    FOREIGN KEY (user_id) REFERENCES users(user_id)
);

-- 7. Indexes to keep Step 3 SQL queries fast
CREATE INDEX idx_assignments_user ON assignments(user_id);
CREATE INDEX idx_assignments_variant ON assignments(variant);
CREATE INDEX idx_sessions_user ON sessions(user_id);
CREATE INDEX idx_sessions_date ON sessions(session_date);
CREATE INDEX idx_telemetry_session ON assistant_telemetry(session_id);
CREATE INDEX idx_telemetry_user ON assistant_telemetry(user_id);
CREATE INDEX idx_orders_session ON orders(session_id);
CREATE INDEX idx_orders_user ON orders(user_id);
