-- ============================================================
-- End-to-end connectivity test — run this from SQL Workshop > SQL
-- Commands (needs APEX session context for apex_web_service /
-- apex_credential to work) BEFORE building any APEX page.
--
-- If this script passes, every piece is wired correctly:
-- ACL -> Web Credential -> config table -> package -> API -> back.
-- ============================================================

SET SERVEROUTPUT ON SIZE UNLIMITED

-- ── Test 1: Health check ────────────────────────────────────────────────────
DECLARE
    l_health VARCHAR2(500);
BEGIN
    l_health := pkg_generator_api_client.health_check;
    dbms_output.put_line('=== Test 1: Health Check ===');
    dbms_output.put_line(l_health);
    IF l_health LIKE 'healthy%' THEN
        dbms_output.put_line('PASS');
    ELSE
        dbms_output.put_line('FAIL — check ACL grants and API_BASE_URL in generator_api_config');
    END IF;
END;
/

-- ── Test 2: Offline generation using the bundled example JSON ──────────────
-- Paste the contents of examples/offline_employees.json below, or load it
-- into a CLOB via a table if it's too large to paste directly.
DECLARE
    l_json   CLOB := '{"table_metadata":{"schema_name":"HR","table_name":"EMPLOYEES","pk_column":"EMPLOYEE_ID","pk_type":"NUMBER(6,0)","columns":[{"column_id":1,"column_name":"EMPLOYEE_ID","data_type":"NUMBER","data_length":null,"data_precision":6,"data_scale":0,"nullable":false,"is_pk":true,"is_fk":false,"has_default":false,"char_used":null},{"column_id":2,"column_name":"SALARY","data_type":"NUMBER","data_length":null,"data_precision":8,"data_scale":2,"nullable":true,"is_pk":false,"is_fk":false,"has_default":false,"char_used":null}]},"structured_rules":[{"rule_id":1,"table_id":1,"dept_id":1,"table_name":"EMPLOYEES","dept_code":"HR","rule_name":"CHK_SALARY_POSITIVE","rule_type":"STRUCTURED","rule_description":"Salary must be positive","rule_condition":"p_salary > 0","error_message":"Salary must be positive","priority":10,"rule_status":"ACTIVE","validated_fragment":null,"is_active":true}],"freeform_rules":[]}';
    l_result pkg_generator_api_client.t_generation_result;
BEGIN
    dbms_output.put_line('=== Test 2: Offline Generation ===');
    l_result := pkg_generator_api_client.generate_offline(l_json);

    IF l_result.success THEN
        dbms_output.put_line('PASS');
        dbms_output.put_line('  request_id  : ' || l_result.request_id);
        dbms_output.put_line('  status      : ' || l_result.status);
        dbms_output.put_line('  object_name : ' || l_result.object_name);
        dbms_output.put_line('  log_id      : ' || l_result.log_id);
        dbms_output.put_line('  time_ms     : ' || l_result.generation_time_ms);

        -- ── Test 3: Download the file we just generated ─────────────────────
        DECLARE
            l_sql CLOB;
        BEGIN
            dbms_output.put_line('=== Test 3: Download Generated SQL ===');
            l_sql := pkg_generator_api_client.download_sql(l_result.log_id);
            IF l_sql LIKE '-- Error%' THEN
                dbms_output.put_line('FAIL: ' || l_sql);
            ELSE
                dbms_output.put_line('PASS — first 200 chars:');
                dbms_output.put_line(SUBSTR(l_sql, 1, 200));
            END IF;
        END;
    ELSE
        dbms_output.put_line('FAIL');
        dbms_output.put_line('  ' || pkg_generator_api_client.friendly_error_message(l_result));
    END IF;
END;
/
