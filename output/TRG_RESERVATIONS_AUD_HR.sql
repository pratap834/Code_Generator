-- =============================================================================
-- GENERATED AUDIT TRIGGER: TRG_RESERVATIONS_AUD
-- Table      : HR.RESERVATIONS
-- Department : HR
-- Generated  : 2026-07-22 10:39:16 UTC
-- Method     : TEMPLATE (Path A — deterministic, no LLM)
-- =============================================================================
-- Assumes an audit log table AUD_RESERVATIONS exists (or adapt name as needed).
-- Minimal audit log table DDL (run once manually if needed):
--   CREATE TABLE HR.AUD_RESERVATIONS (
--       audit_id    NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
--       pk_value    VARCHAR2(100),
--       action      VARCHAR2(10),
--       old_values  CLOB,
--       new_values  CLOB,
--       changed_by  VARCHAR2(100) DEFAULT USER,
--       changed_at  TIMESTAMP DEFAULT SYSTIMESTAMP
--   );
-- =============================================================================

CREATE OR REPLACE TRIGGER HR.TRG_RESERVATIONS_AUD
    BEFORE INSERT OR UPDATE OR DELETE
    ON HR.RESERVATIONS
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
        l_pk_value := TO_CHAR(:new.RESERVATION_ID);
    ELSIF UPDATING THEN
        l_action   := 'UPDATE';
        l_pk_value := TO_CHAR(:old.RESERVATION_ID);
    ELSE
        l_action   := 'DELETE';
        l_pk_value := TO_CHAR(:old.RESERVATION_ID);
    END IF;

    -- Build old-value snapshot (UPDATE and DELETE)
    IF UPDATING OR DELETING THEN
        l_old_vals :=            'CUSTOMER_NAME=' || NVL(TO_CHAR(:old.CUSTOMER_NAME), 'NULL') || '|' ||            'CUSTOMER_PHONE=' || NVL(TO_CHAR(:old.CUSTOMER_PHONE), 'NULL') || '|' ||            'TABLE_NUMBER=' || NVL(TO_CHAR(:old.TABLE_NUMBER), 'NULL') || '|' ||            'RESERVATION_DATE=' || NVL(TO_CHAR(:old.RESERVATION_DATE), 'NULL') || '|' ||            'START_TIME=' || NVL(TO_CHAR(:old.START_TIME), 'NULL') || '|' ||            'END_TIME=' || NVL(TO_CHAR(:old.END_TIME), 'NULL') || '|' ||            'GUEST_COUNT=' || NVL(TO_CHAR(:old.GUEST_COUNT), 'NULL') || '|' ||            'SPECIAL_REQUEST=' || NVL(TO_CHAR(:old.SPECIAL_REQUEST), 'NULL') || '|' ||            'STATUS=' || NVL(TO_CHAR(:old.STATUS), 'NULL');
    END IF;

    -- Build new-value snapshot (INSERT and UPDATE)
    IF INSERTING OR UPDATING THEN
        l_new_vals :=            'CUSTOMER_NAME=' || NVL(TO_CHAR(:new.CUSTOMER_NAME), 'NULL') || '|' ||            'CUSTOMER_PHONE=' || NVL(TO_CHAR(:new.CUSTOMER_PHONE), 'NULL') || '|' ||            'TABLE_NUMBER=' || NVL(TO_CHAR(:new.TABLE_NUMBER), 'NULL') || '|' ||            'RESERVATION_DATE=' || NVL(TO_CHAR(:new.RESERVATION_DATE), 'NULL') || '|' ||            'START_TIME=' || NVL(TO_CHAR(:new.START_TIME), 'NULL') || '|' ||            'END_TIME=' || NVL(TO_CHAR(:new.END_TIME), 'NULL') || '|' ||            'GUEST_COUNT=' || NVL(TO_CHAR(:new.GUEST_COUNT), 'NULL') || '|' ||            'SPECIAL_REQUEST=' || NVL(TO_CHAR(:new.SPECIAL_REQUEST), 'NULL') || '|' ||            'STATUS=' || NVL(TO_CHAR(:new.STATUS), 'NULL');
    END IF;

    -- Write audit record
    INSERT INTO HR.AUD_RESERVATIONS
        (pk_value, action, old_values, new_values, changed_by, changed_at)
    VALUES
        (l_pk_value, l_action, l_old_vals, l_new_vals, USER, SYSTIMESTAMP);

EXCEPTION
    WHEN OTHERS THEN
        -- Audit failure must NEVER silently swallow the originating DML.
        -- Log the error and re-raise so the transaction can be investigated.
        RAISE_APPLICATION_ERROR(-20099,
            'TRG_RESERVATIONS_AUD: audit log write failed — ' || SQLERRM);
END TRG_RESERVATIONS_AUD;
/

ALTER TRIGGER HR.TRG_RESERVATIONS_AUD ENABLE;
/

-- End of generated audit trigger
