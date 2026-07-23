-- ============================================================
-- Generator API — connection config
-- Single source of truth for the API base URL, so it's never
-- hardcoded into individual page processes or the client package.
-- ============================================================

CREATE TABLE generator_api_config (
    config_key   VARCHAR2(100) PRIMARY KEY,
    config_value VARCHAR2(500) NOT NULL,
    updated_at   TIMESTAMP DEFAULT SYSTIMESTAMP NOT NULL
);

-- Seed — UPDATE these two rows after deployment, nothing else needs editing.
INSERT INTO generator_api_config (config_key, config_value) VALUES
    ('API_BASE_URL', 'https://YOUR-API-HOST');   -- e.g. your ngrok URL or cloud host, NO trailing slash

INSERT INTO generator_api_config (config_key, config_value) VALUES
    ('API_KEY_CREDENTIAL_STATIC_ID', 'PLSQL_GENERATOR_API_KEY');  -- matches the Web Credential static ID

COMMIT;

-- To change environments later (e.g. move from ngrok to a real deployed host),
-- update one row — no PL/SQL code or APEX page needs to change:
--   UPDATE generator_api_config SET config_value = 'https://your-real-host.com'
--   WHERE config_key = 'API_BASE_URL';
--   COMMIT;
