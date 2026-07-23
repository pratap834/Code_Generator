-- =============================================================================
-- FILE        : control_tables_ddl.sql
-- PROJECT     : Department-Aware PL/SQL Code Generator (Python tool)
-- DESCRIPTION : DDL for generator control tables in Oracle.
--               Run this as GEN_OWNER (a schema SEPARATE from the target
--               business schema, e.g. not HR, not SYS).
--               The Python tool uses SQLite by default; use this script only
--               when CONTROL_DB_TYPE=oracle is configured.
--
-- KEEPING CONTROL SCHEMA SEPARATE FROM TARGET SCHEMA:
--   A bug in the generator cannot directly corrupt HR/business data because
--   it owns none of those tables. GEN_OWNER needs only SELECT on ALL_TAB_COLUMNS
--   etc. (via public synonyms), not DML on business tables.
-- =============================================================================

-- ---------------------------------------------------------------------------
-- dept_master
-- ---------------------------------------------------------------------------
CREATE TABLE dept_master (
    dept_id     NUMBER          GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dept_code   VARCHAR2(20  CHAR) NOT NULL,
    dept_name   VARCHAR2(100 CHAR) NOT NULL,
    description VARCHAR2(500 CHAR),
    is_active   NUMBER(1)         NOT NULL DEFAULT 1
                    CHECK (is_active IN (0, 1)),
    created_at  TIMESTAMP         NOT NULL DEFAULT SYSTIMESTAMP,
    CONSTRAINT uk_dept_code UNIQUE (dept_code)
);

COMMENT ON TABLE  dept_master           IS 'Generator control: department registry';
COMMENT ON COLUMN dept_master.dept_code IS 'Short code used in CLI and templates, e.g. HR, FINANCE';

-- ---------------------------------------------------------------------------
-- table_metadata (generator registration, NOT ALL_TAB_COLUMNS)
-- ---------------------------------------------------------------------------
CREATE TABLE table_metadata (
    table_id      NUMBER          GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dept_id       NUMBER          NOT NULL
                      REFERENCES dept_master(dept_id),
    schema_name   VARCHAR2(128 CHAR) NOT NULL,
    table_name    VARCHAR2(128 CHAR) NOT NULL,
    display_name  VARCHAR2(200 CHAR),
    pk_column     VARCHAR2(128 CHAR),
    pk_data_type  VARCHAR2(100 CHAR),
    is_active     NUMBER(1)          NOT NULL DEFAULT 1
                      CHECK (is_active IN (0, 1)),
    created_at    TIMESTAMP          NOT NULL DEFAULT SYSTIMESTAMP,
    CONSTRAINT uk_table_dept UNIQUE (dept_id, schema_name, table_name)
);

-- ---------------------------------------------------------------------------
-- column_metadata (generator annotations, augments ALL_TAB_COLUMNS)
-- ---------------------------------------------------------------------------
CREATE TABLE column_metadata (
    col_meta_id    NUMBER          GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    table_id       NUMBER          NOT NULL
                       REFERENCES table_metadata(table_id),
    column_name    VARCHAR2(128 CHAR) NOT NULL,
    display_label  VARCHAR2(200 CHAR),
    validation_hint VARCHAR2(500 CHAR),
    is_audited     NUMBER(1)          NOT NULL DEFAULT 1 CHECK (is_audited IN (0,1)),
    is_sensitive   NUMBER(1)          NOT NULL DEFAULT 0 CHECK (is_sensitive IN (0,1)),
    created_at     TIMESTAMP          NOT NULL DEFAULT SYSTIMESTAMP,
    CONSTRAINT uk_col_meta UNIQUE (table_id, column_name)
);

-- ---------------------------------------------------------------------------
-- business_rules
-- ---------------------------------------------------------------------------
CREATE TABLE business_rules (
    rule_id             NUMBER          GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    table_id            NUMBER          NOT NULL REFERENCES table_metadata(table_id),
    dept_id             NUMBER          NOT NULL REFERENCES dept_master(dept_id),
    rule_name           VARCHAR2(100 CHAR) NOT NULL,
    rule_type           VARCHAR2(20  CHAR) NOT NULL
                            CHECK (rule_type IN ('STRUCTURED', 'FREEFORM')),
    rule_description    VARCHAR2(4000 CHAR) NOT NULL,
    rule_condition      VARCHAR2(4000 CHAR),    -- PL/SQL condition for STRUCTURED
    error_message       VARCHAR2(500 CHAR) NOT NULL,
    priority            NUMBER             NOT NULL DEFAULT 100,
    rule_status         VARCHAR2(30  CHAR) NOT NULL DEFAULT 'ACTIVE'
                            CHECK (rule_status IN ('ACTIVE','NEEDS_MANUAL_REVIEW','DISABLED')),
    validated_fragment  CLOB,                   -- LLM fragment after Phase 4 validation
    is_active           NUMBER(1)          NOT NULL DEFAULT 1 CHECK (is_active IN (0,1)),
    created_at          TIMESTAMP          NOT NULL DEFAULT SYSTIMESTAMP,
    modified_at         TIMESTAMP
);

-- ---------------------------------------------------------------------------
-- generated_code_log
-- ---------------------------------------------------------------------------
CREATE TABLE generated_code_log (
    log_id             NUMBER          GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    table_name         VARCHAR2(128 CHAR) NOT NULL,
    schema_name        VARCHAR2(128 CHAR) NOT NULL,
    dept_code          VARCHAR2(20  CHAR) NOT NULL,
    generation_method  VARCHAR2(20  CHAR) NOT NULL
                           CHECK (generation_method IN ('TEMPLATE', 'LLM', 'HYBRID')),
    generated_file     VARCHAR2(1000 CHAR) NOT NULL,
    generation_status  VARCHAR2(20  CHAR) NOT NULL,
    rules_applied      VARCHAR2(4000 CHAR),
    error_detail       VARCHAR2(4000 CHAR),
    generated_at       TIMESTAMP          NOT NULL DEFAULT SYSTIMESTAMP
);

-- Seed departments
BEGIN
    INSERT INTO dept_master (dept_code, dept_name, description)
    SELECT 'HR',      'Human Resources', 'Employee and org data'
    FROM   dual WHERE NOT EXISTS (SELECT 1 FROM dept_master WHERE dept_code='HR');

    INSERT INTO dept_master (dept_code, dept_name, description)
    SELECT 'FINANCE', 'Finance', 'Payroll and budget data'
    FROM   dual WHERE NOT EXISTS (SELECT 1 FROM dept_master WHERE dept_code='FINANCE');

    INSERT INTO dept_master (dept_code, dept_name, description)
    SELECT 'SALES',   'Sales', 'Customer and revenue data'
    FROM   dual WHERE NOT EXISTS (SELECT 1 FROM dept_master WHERE dept_code='SALES');

    COMMIT;
END;
/

-- =============================================================================
-- END OF FILE
-- =============================================================================
