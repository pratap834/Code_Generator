CREATE OR REPLACE PACKAGE pkg_generator_api_client AS
    /*
    ============================================================
    PKG_GENERATOR_API_CLIENT

    Single reusable entry point for every APEX page/process that needs
    to talk to the PL/SQL Code Generator REST API. Nothing outside this
    package should call APEX_WEB_SERVICE directly for generator calls —
    same "one code path" principle as the Python side's generation_service.

    Reads connection details from GENERATOR_API_CONFIG (base URL) and
    the PLSQL_GENERATOR_API_KEY Web Credential (API key) — nothing is
    hardcoded here, so moving between dev/ngrok/production is a config
    row update, not a code change.
    ============================================================
    */

    -- Mirrors the API's GenerationResponse/ErrorResponse shape.
    -- success = TRUE only for HTTP 200; check `status` for SUCCESS/PARTIAL
    -- even on success=TRUE, since PARTIAL means some rules need review.
    TYPE t_generation_result IS RECORD (
        success             BOOLEAN,
        http_status         NUMBER,
        request_id          VARCHAR2(100),
        status              VARCHAR2(20),    -- SUCCESS | PARTIAL | FAILED (on success)
        object_name         VARCHAR2(200),
        generation_method   VARCHAR2(20),
        log_id              NUMBER,
        generation_time_ms  NUMBER,
        error_code          VARCHAR2(50),    -- e.g. UNAUTHORIZED, VALIDATION_ERROR (on failure)
        error_detail        VARCHAR2(4000)
    );

    -- GET /api/v1/health — returns 'healthy' or a description of what's wrong.
    -- Does not raise on failure; always returns a human-readable string,
    -- since this is meant for quick diagnostic display on an admin page.
    FUNCTION health_check RETURN VARCHAR2;

    -- POST /api/v1/generate/hybrid — DB-backed generation via Oracle introspection.
    FUNCTION generate_hybrid(
        p_table_name  IN VARCHAR2,
        p_dept_code   IN VARCHAR2,
        p_schema_name IN VARCHAR2 DEFAULT NULL
    ) RETURN t_generation_result;

    -- POST /api/v1/generate/offline — pass a full JSON body matching the
    -- same shape as examples/offline_employees.json (table_metadata +
    -- structured_rules + freeform_rules).
    FUNCTION generate_offline(
        p_json_body IN CLOB
    ) RETURN t_generation_result;

    -- GET /api/v1/logs/{log_id}/download — returns the generated .sql text.
    -- On failure, returns a CLOB containing an explanatory SQL comment
    -- rather than raising, so it's safe to use directly as an APEX Code
    -- Editor region's PL/SQL Function Body Returning CLOB source.
    FUNCTION download_sql(
        p_log_id IN NUMBER
    ) RETURN CLOB;

    -- Turns a t_generation_result's error fields into the same
    -- human-readable messages documented in apex_integration.md section 8,
    -- so every page shows consistent error text without duplicating the
    -- CASE statement per page process.
    FUNCTION friendly_error_message(
        p_result IN t_generation_result
    ) RETURN VARCHAR2;

END pkg_generator_api_client;
/
