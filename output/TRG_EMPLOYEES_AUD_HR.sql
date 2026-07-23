-- =============================================================================
-- GENERATED AUDIT TRIGGER: TRG_EMPLOYEES_AUD
-- Table      : HR.EMPLOYEES
-- Department : HR
-- Generated  : 2026-07-22 14:47:07 UTC
-- Method     : TEMPLATE (Path A — deterministic, no LLM)
-- =============================================================================
-- Assumes an audit log table AUD_EMPLOYEES exists (or adapt name as needed).
-- Minimal audit log table DDL (run once manually if needed):
--   CREATE TABLE HR.AUD_EMPLOYEES (
--       audit_id    NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
--       pk_value    VARCHAR2(100),
--       action      VARCHAR2(10),
--       old_values  CLOB,
--       new_values  CLOB,
--       changed_by  VARCHAR2(100) DEFAULT USER,
--       changed_at  TIMESTAMP DEFAULT SYSTIMESTAMP
--   );
-- =============================================================================

CREATE OR REPLACE TRIGGER HR.TRG_EMPLOYEES_AUD
    BEFORE INSERT OR UPDATE OR DELETE
    ON HR.EMPLOYEES
    FOR EACH ROW
DECLARE
    l_action    VARCHAR2(10);
    l_pk_value  VARCHAR2(100);
    l_old_vals  CLOB := EMPTY_CLOB();
    l_new_vals  CLOB := EMPTY_CLOB();
BEGIN
    -- Determine DML action
    IF INSERTING THEN
        l_action   := 'INSERT';
        l_pk_value := TO_CHAR(:new.EMPLOYEE_ID);
    ELSIF UPDATING THEN
        l_action   := 'UPDATE';
        l_pk_value := TO_CHAR(:old.EMPLOYEE_ID);
    ELSE
        l_action   := 'DELETE';
        l_pk_value := TO_CHAR(:old.EMPLOYEE_ID);
    END IF;

    -- Build old-value snapshot (UPDATE and DELETE)
    IF UPDATING OR DELETING THEN
        l_old_vals :=            'FIRST_NAME=' || NVL(TO_CHAR(:old.FIRST_NAME), 'NULL') || '|' ||            'LAST_NAME=' || NVL(TO_CHAR(:old.LAST_NAME), 'NULL') || '|' ||            'EMAIL=' || NVL(TO_CHAR(:old.EMAIL), 'NULL') || '|' ||            'PHONE_NUMBER=' || NVL(TO_CHAR(:old.PHONE_NUMBER), 'NULL') || '|' ||            'HIRE_DATE=' || NVL(TO_CHAR(:old.HIRE_DATE), 'NULL') || '|' ||            'JOB_ID=' || NVL(TO_CHAR(:old.JOB_ID), 'NULL') || '|' ||            'SALARY=' || NVL(TO_CHAR(:old.SALARY), 'NULL') || '|' ||            'COMMISSION_PCT=' || NVL(TO_CHAR(:old.COMMISSION_PCT), 'NULL') || '|' ||            'MANAGER_ID=' || NVL(TO_CHAR(:old.MANAGER_ID), 'NULL') || '|' ||            'DEPARTMENT_ID=' || NVL(TO_CHAR(:old.DEPARTMENT_ID), 'NULL');
    END IF;

    -- Build new-value snapshot (INSERT and UPDATE)
    IF INSERTING OR UPDATING THEN
        l_new_vals :=            'FIRST_NAME=' || NVL(TO_CHAR(:new.FIRST_NAME), 'NULL') || '|' ||            'LAST_NAME=' || NVL(TO_CHAR(:new.LAST_NAME), 'NULL') || '|' ||            'EMAIL=' || NVL(TO_CHAR(:new.EMAIL), 'NULL') || '|' ||            'PHONE_NUMBER=' || NVL(TO_CHAR(:new.PHONE_NUMBER), 'NULL') || '|' ||            'HIRE_DATE=' || NVL(TO_CHAR(:new.HIRE_DATE), 'NULL') || '|' ||            'JOB_ID=' || NVL(TO_CHAR(:new.JOB_ID), 'NULL') || '|' ||            'SALARY=' || NVL(TO_CHAR(:new.SALARY), 'NULL') || '|' ||            'COMMISSION_PCT=' || NVL(TO_CHAR(:new.COMMISSION_PCT), 'NULL') || '|' ||            'MANAGER_ID=' || NVL(TO_CHAR(:new.MANAGER_ID), 'NULL') || '|' ||            'DEPARTMENT_ID=' || NVL(TO_CHAR(:new.DEPARTMENT_ID), 'NULL');
    END IF;

    -- Write audit record
    INSERT INTO HR.AUD_EMPLOYEES
        (pk_value, action, old_values, new_values, changed_by, changed_at)
    VALUES
        (l_pk_value, l_action, l_old_vals, l_new_vals, USER, SYSTIMESTAMP);

EXCEPTION
    WHEN OTHERS THEN
        -- Audit failure must NEVER silently swallow the originating DML.
        -- Log the error and re-raise so the transaction can be investigated.
        RAISE_APPLICATION_ERROR(-20099,
            'TRG_EMPLOYEES_AUD: audit log write failed — ' || SQLERRM);
END TRG_EMPLOYEES_AUD;
/

ALTER TRIGGER HR.TRG_EMPLOYEES_AUD ENABLE;
/

-- End of generated audit trigger
