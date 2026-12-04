-- Day-to-day admin queries for the Data Analysis Agent.
-- Run as CHARTER on DEV EDW (dedw), where the DAA_* tables live.
-- Every activity row carries ENV_CODE / DB_CODE = the database that was queried.

-- Activity by environment, last 7 days (one row per question)
SELECT asked_at, email, env_code, db_code, question, cost_usd, queries_run, queries_blocked, rating
  FROM daa_v_activity
 WHERE asked_at > SYSDATE - 7
 ORDER BY asked_at DESC;

-- Questions and spend per environment / database, last 30 days
SELECT env_code, db_code, COUNT(*) AS questions, ROUND(SUM(cost_usd), 2) AS est_cost_usd,
       SUM(queries_run) AS queries, SUM(queries_blocked) AS blocked
  FROM daa_v_activity
 WHERE asked_at > SYSDATE - 30
 GROUP BY env_code, db_code ORDER BY env_code, db_code;

-- Who touched PROD this week, and what SQL ran
SELECT executed_at, email, db_code, status, row_count, elapsed_ms, DBMS_LOB.SUBSTR(sql_text, 300, 1) AS sql_start
  FROM daa_v_query_log
 WHERE env_code = 'PROD' AND executed_at > SYSDATE - 7
 ORDER BY executed_at DESC;

-- Anything the guard blocked, any environment, this week
SELECT executed_at, email, env_code, db_code, error_text, DBMS_LOB.SUBSTR(sql_text, 500, 1) AS sql_start
  FROM daa_v_query_log
 WHERE status = 'GUARD_BLOCKED' AND executed_at > SYSDATE - 7
 ORDER BY executed_at DESC;

-- Accounts: activation and Claude token status (never the token itself)
SELECT user_id, email, display_name, is_active,
       CASE WHEN claude_token_enc IS NULL THEN 'no token' ELSE 'token on file' END AS claude,
       token_added_at, token_last_ok_at, last_login_at
  FROM daa_users ORDER BY is_active, created_at;

-- Activate an account (or use scripts/activate_user.py)
UPDATE daa_users SET is_active = 'Y' WHERE email = 'name@cox.com';
COMMIT;

-- Negative feedback with the answer it was about
SELECT u.email, f.env_code, f.db_code, f.created_at, f.comment_text, DBMS_LOB.SUBSTR(m.content, 400, 1) AS answer_start
  FROM daa_feedback f
  JOIN daa_messages m ON m.message_id = f.message_id
  JOIN daa_users u ON u.user_id = f.user_id
 WHERE f.rating = -1 ORDER BY f.created_at DESC;

-- Targets the UI currently offers (mirrored from the cfg at startup)
SELECT env_code, db_code, display_name, allowed_schemas, row_cap, is_enabled FROM daa_targets ORDER BY sort_order;

-- Archive query log older than 12 months
DELETE FROM daa_query_log WHERE executed_at < ADD_MONTHS(SYSDATE, -12);
COMMIT;
