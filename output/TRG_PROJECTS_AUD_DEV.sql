-- =============================================================================
-- GENERATED AUDIT TRIGGER: TRG_PROJECTS_AUD
-- Table      : DEV.PROJECTS
-- Department : DEV
-- Generated  : 2026-07-22 10:27:41 UTC
-- Method     : TEMPLATE (Path A — deterministic, no LLM)
-- =============================================================================
-- Assumes an audit log table AUD_PROJECTS exists (or adapt name as needed).
-- Minimal audit log table DDL (run once manually if needed):
--   CREATE TABLE DEV.AUD_PROJECTS (
--       audit_id    NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
--       pk_value    VARCHAR2(100),
--       action      VARCHAR2(10),
--       old_values  CLOB,
--       new_values  CLOB,
--       changed_by  VARCHAR2(100) DEFAULT USER,
--       changed_at  TIMESTAMP DEFAULT SYSTIMESTAMP
--   );
-- =============================================================================

CREATE OR REPLACE TRIGGER DEV.TRG_PROJECTS_AUD
    BEFORE INSERT OR UPDATE OR DELETE
    ON DEV.PROJECTS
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
        l_pk_value := TO_CHAR(:new.PROJECT_ID);
    ELSIF UPDATING THEN
        l_action   := 'UPDATE';
        l_pk_value := TO_CHAR(:old.PROJECT_ID);
    ELSE
        l_action   := 'DELETE';
        l_pk_value := TO_CHAR(:old.PROJECT_ID);
    END IF;

    -- Build old-value snapshot (UPDATE and DELETE)
    IF UPDATING OR DELETING THEN
        l_old_vals :=            'PROJECT_NAME=' || NVL(TO_CHAR(:old.PROJECT_NAME), 'NULL') || '|' ||            'REPO_URL=' || NVL(TO_CHAR(:old.REPO_URL), 'NULL') || '|' ||            'TECH_STACK=' || NVL(TO_CHAR(:old.TECH_STACK), 'NULL') || '|' ||            'STATUS=' || NVL(TO_CHAR(:old.STATUS), 'NULL') || '|' ||            'START_DATE=' || NVL(TO_CHAR(:old.START_DATE), 'NULL') || '|' ||            'TARGET_RELEASE_DATE=' || NVL(TO_CHAR(:old.TARGET_RELEASE_DATE), 'NULL') || '|' ||            'LEAD_DEVELOPER_ID=' || NVL(TO_CHAR(:old.LEAD_DEVELOPER_ID), 'NULL') || '|' ||            'PRIORITY=' || NVL(TO_CHAR(:old.PRIORITY), 'NULL') || '|' ||            'BUDGET_HOURS=' || NVL(TO_CHAR(:old.BUDGET_HOURS), 'NULL');
    END IF;

    -- Build new-value snapshot (INSERT and UPDATE)
    IF INSERTING OR UPDATING THEN
        l_new_vals :=            'PROJECT_NAME=' || NVL(TO_CHAR(:new.PROJECT_NAME), 'NULL') || '|' ||            'REPO_URL=' || NVL(TO_CHAR(:new.REPO_URL), 'NULL') || '|' ||            'TECH_STACK=' || NVL(TO_CHAR(:new.TECH_STACK), 'NULL') || '|' ||            'STATUS=' || NVL(TO_CHAR(:new.STATUS), 'NULL') || '|' ||            'START_DATE=' || NVL(TO_CHAR(:new.START_DATE), 'NULL') || '|' ||            'TARGET_RELEASE_DATE=' || NVL(TO_CHAR(:new.TARGET_RELEASE_DATE), 'NULL') || '|' ||            'LEAD_DEVELOPER_ID=' || NVL(TO_CHAR(:new.LEAD_DEVELOPER_ID), 'NULL') || '|' ||            'PRIORITY=' || NVL(TO_CHAR(:new.PRIORITY), 'NULL') || '|' ||            'BUDGET_HOURS=' || NVL(TO_CHAR(:new.BUDGET_HOURS), 'NULL');
    END IF;

    -- Write audit record
    INSERT INTO DEV.AUD_PROJECTS
        (pk_value, action, old_values, new_values, changed_by, changed_at)
    VALUES
        (l_pk_value, l_action, l_old_vals, l_new_vals, USER, SYSTIMESTAMP);

EXCEPTION
    WHEN OTHERS THEN
        -- Audit failure must NEVER silently swallow the originating DML.
        -- Log the error and re-raise so the transaction can be investigated.
        RAISE_APPLICATION_ERROR(-20099,
            'TRG_PROJECTS_AUD: audit log write failed — ' || SQLERRM);
END TRG_PROJECTS_AUD;
/

ALTER TRIGGER DEV.TRG_PROJECTS_AUD ENABLE;
/

-- End of generated audit trigger
