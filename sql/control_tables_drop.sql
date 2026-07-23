-- =============================================================================
-- FILE : control_tables_drop.sql — ROLLBACK / TEARDOWN
-- =============================================================================
BEGIN
    FOR obj IN (
        SELECT object_name, object_type
        FROM   user_objects
        WHERE  object_name IN (
                   'GENERATED_CODE_LOG','BUSINESS_RULES','COLUMN_METADATA',
                   'TABLE_METADATA','DEPT_MASTER'
               )
        ORDER  BY CASE object_name
                    WHEN 'GENERATED_CODE_LOG' THEN 1
                    WHEN 'BUSINESS_RULES'     THEN 2
                    WHEN 'COLUMN_METADATA'    THEN 3
                    WHEN 'TABLE_METADATA'     THEN 4
                    WHEN 'DEPT_MASTER'        THEN 5
                  END
    ) LOOP
        EXECUTE IMMEDIATE 'DROP TABLE ' || obj.object_name || ' CASCADE CONSTRAINTS PURGE';
        DBMS_OUTPUT.PUT_LINE('Dropped: ' || obj.object_name);
    END LOOP;
END;
/
