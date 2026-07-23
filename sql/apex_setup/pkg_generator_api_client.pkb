CREATE OR REPLACE PACKAGE BODY pkg_generator_api_client AS

    -- ── Internal helpers ────────────────────────────────────────────────────

    FUNCTION _config(p_key IN VARCHAR2) RETURN VARCHAR2 IS
        l_value generator_api_config.config_value%TYPE;
    BEGIN
        SELECT config_value INTO l_value
        FROM   generator_api_config
        WHERE  config_key = p_key;
        RETURN l_value;
    EXCEPTION
        WHEN NO_DATA_FOUND THEN
            raise_application_error(
                -20010,
                'Generator API config key not found: ' || p_key ||
                '. Run apex_setup/00_config_table.sql first.'
            );
    END _config;

    PROCEDURE _set_auth_header IS
    BEGIN
        apex_web_service.g_request_headers.DELETE;
        apex_web_service.g_request_headers(1).name  := 'X-API-Key';
        apex_web_service.g_request_headers(1).value :=
            apex_credential.get_credential_attribute(
                p_credential_static_id => _config('API_KEY_CREDENTIAL_STATIC_ID'),
                p_attribute_name       => 'credential_secret'
            );
        apex_web_service.g_request_headers(2).name  := 'Content-Type';
        apex_web_service.g_request_headers(2).value := 'application/json';
    END _set_auth_header;

    -- Shared response parsing for both generate_hybrid and generate_offline —
    -- one place implements the GenerationResponse/ErrorResponse contract.
    FUNCTION _parse_generation_response(
        p_response    IN CLOB,
        p_status_code IN NUMBER
    ) RETURN t_generation_result IS
        l_result t_generation_result;
    BEGIN
        apex_json.parse(p_response);
        l_result.http_status := p_status_code;
        l_result.request_id  := apex_json.get_varchar2(p_path => 'request_id');

        IF p_status_code = 200 THEN
            l_result.success            := TRUE;
            l_result.status             := apex_json.get_varchar2(p_path => 'status');
            l_result.object_name        := apex_json.get_varchar2(p_path => 'object_name');
            l_result.generation_method  := apex_json.get_varchar2(p_path => 'generation_method');
            l_result.log_id             := apex_json.get_number (p_path => 'log_id');
            l_result.generation_time_ms := apex_json.get_number (p_path => 'generation_time_ms');
        ELSE
            l_result.success      := FALSE;
            l_result.status       := 'FAILED';
            l_result.error_code   := apex_json.get_varchar2(p_path => 'error');
            l_result.error_detail := apex_json.get_varchar2(p_path => 'detail');
        END IF;

        RETURN l_result;
    EXCEPTION
        -- A response that isn't valid JSON at all (network-layer failure,
        -- proxy error page, etc.) — never let this bubble up as an
        -- unhandled exception to the calling APEX page.
        WHEN OTHERS THEN
            l_result.success       := FALSE;
            l_result.http_status   := p_status_code;
            l_result.status        := 'FAILED';
            l_result.error_code    := 'CLIENT_PARSE_ERROR';
            l_result.error_detail  := 'Could not parse API response: ' || SQLERRM;
            RETURN l_result;
    END _parse_generation_response;

    -- ── Public functions ────────────────────────────────────────────────────

    FUNCTION health_check RETURN VARCHAR2 IS
        l_response CLOB;
        l_status   NUMBER;
    BEGIN
        l_response := apex_web_service.make_rest_request(
            p_url              => _config('API_BASE_URL') || '/api/v1/health',
            p_http_method      => 'GET',
            p_transfer_timeout => 15
        );
        l_status := apex_web_service.g_status_code;

        IF l_status != 200 THEN
            RETURN 'UNREACHABLE (HTTP ' || l_status || ')';
        END IF;

        apex_json.parse(l_response);
        RETURN 'healthy'  || ' | version=' || apex_json.get_varchar2(p_path => 'version')
                           || ' | groq='    || apex_json.get_varchar2(p_path => 'groq')
                           || ' | database='|| apex_json.get_varchar2(p_path => 'database');
    EXCEPTION
        WHEN OTHERS THEN
            RETURN 'UNREACHABLE: ' || SQLERRM;
    END health_check;

    FUNCTION generate_hybrid(
        p_table_name  IN VARCHAR2,
        p_dept_code   IN VARCHAR2,
        p_schema_name IN VARCHAR2 DEFAULT NULL
    ) RETURN t_generation_result IS
        l_body     CLOB;
        l_response CLOB;
        l_result   t_generation_result;
    BEGIN
        _set_auth_header;

        l_body := apex_json.stringify(apex_json.object(
            'table_name',  p_table_name,
            'dept_code',   p_dept_code,
            'schema_name', p_schema_name
        ));

        -- 110s client timeout — deliberately above the API's own 90s
        -- server-side generation timeout, so APEX doesn't give up first.
        l_response := apex_web_service.make_rest_request(
            p_url              => _config('API_BASE_URL') || '/api/v1/generate/hybrid',
            p_http_method      => 'POST',
            p_body              => l_body,
            p_transfer_timeout => 110
        );

        RETURN _parse_generation_response(l_response, apex_web_service.g_status_code);
    EXCEPTION
        WHEN OTHERS THEN
            l_result.success      := FALSE;
            l_result.status       := 'FAILED';
            l_result.error_code   := 'CLIENT_REQUEST_ERROR';
            l_result.error_detail := SQLERRM;
            RETURN l_result;
    END generate_hybrid;

    FUNCTION generate_offline(
        p_json_body IN CLOB
    ) RETURN t_generation_result IS
        l_response CLOB;
        l_result   t_generation_result;
    BEGIN
        _set_auth_header;

        l_response := apex_web_service.make_rest_request(
            p_url              => _config('API_BASE_URL') || '/api/v1/generate/offline',
            p_http_method      => 'POST',
            p_body              => p_json_body,
            p_transfer_timeout => 110
        );

        RETURN _parse_generation_response(l_response, apex_web_service.g_status_code);
    EXCEPTION
        WHEN OTHERS THEN
            l_result.success      := FALSE;
            l_result.status       := 'FAILED';
            l_result.error_code   := 'CLIENT_REQUEST_ERROR';
            l_result.error_detail := SQLERRM;
            RETURN l_result;
    END generate_offline;

    FUNCTION download_sql(
        p_log_id IN NUMBER
    ) RETURN CLOB IS
        l_response CLOB;
        l_status   NUMBER;
    BEGIN
        IF p_log_id IS NULL THEN
            RETURN '-- No SQL generated yet. Run generation first.';
        END IF;

        _set_auth_header;

        l_response := apex_web_service.make_rest_request(
            p_url              => _config('API_BASE_URL') || '/api/v1/logs/' || p_log_id || '/download',
            p_http_method      => 'GET',
            p_transfer_timeout => 30
        );
        l_status := apex_web_service.g_status_code;

        IF l_status = 200 THEN
            RETURN l_response;
        ELSE
            RETURN '-- Error fetching generated SQL (HTTP ' || l_status || ' for log_id ' || p_log_id || ')';
        END IF;
    EXCEPTION
        WHEN OTHERS THEN
            RETURN '-- Error fetching generated SQL: ' || SQLERRM;
    END download_sql;

    FUNCTION friendly_error_message(
        p_result IN t_generation_result
    ) RETURN VARCHAR2 IS
    BEGIN
        RETURN CASE p_result.http_status
            WHEN 400 THEN
                'Invalid request: the request body was not valid JSON. | Ref: ' || p_result.request_id
            WHEN 401 THEN
                'Authentication failed: API key is missing or incorrect. '
                || 'Check the PLSQL_GENERATOR_API_KEY Web Credential.'
            WHEN 404 THEN
                'Not found: ' || p_result.error_detail || ' | Ref: ' || p_result.request_id
            WHEN 413 THEN
                'Request too large: reduce the number of rules or columns and retry. '
                || '| Ref: ' || p_result.request_id
            WHEN 422 THEN
                'Request validation failed: ' || p_result.error_detail
                || ' | Ref: ' || p_result.request_id
            WHEN 429 THEN
                'Rate limit exceeded: too many requests. Wait 60 seconds and retry.'
                || ' | Ref: ' || p_result.request_id
            WHEN 500 THEN
                'Server error: an unexpected error occurred on the API server. '
                || 'Reference ID: ' || p_result.request_id || ' (check server logs).'
            WHEN 503 THEN
                'Groq AI service is temporarily unavailable. '
                || 'Retry in a few minutes. | Ref: ' || p_result.request_id
            WHEN 504 THEN
                'Generation timed out (exceeded 90 seconds). The table may have '
                || 'too many complex freeform rules. Retry or simplify rules. '
                || '| Ref: ' || p_result.request_id
            ELSE
                'HTTP ' || p_result.http_status || ': ' || p_result.error_detail
                || ' | Ref: ' || p_result.request_id
        END;
    END friendly_error_message;

END pkg_generator_api_client;
/
