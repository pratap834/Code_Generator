-- =============================================================================
-- GENERATED VALIDATION PROCEDURE: PRC_EMPLOYEES_VAL
-- Table      : HR.EMPLOYEES
-- Department : HR
-- Generated  : 2026-07-17 07:14:24 UTC
-- Method     : HYBRID
-- Rules      : #1 CHK_SALARY_POSITIVE
-- =============================================================================
-- IMPORTANT (LLM-generated sections):
--   Sections tagged [LLM-GENERATED] have passed syntax validation but
--   REQUIRE human review for business-logic correctness.
--   "Compiled without error" != "logically correct".
-- =============================================================================

CREATE OR REPLACE PROCEDURE HR.PRC_EMPLOYEES_VAL (
    p_action  IN VARCHAR2  -- 'INSERT' | 'UPDATE',
    p_first_name                        IN HR.EMPLOYEES.FIRST_NAME%TYPE,
    p_last_name                         IN HR.EMPLOYEES.LAST_NAME%TYPE,
    p_email                             IN HR.EMPLOYEES.EMAIL%TYPE,
    p_phone_number                      IN HR.EMPLOYEES.PHONE_NUMBER%TYPE,
    p_hire_date                         IN HR.EMPLOYEES.HIRE_DATE%TYPE,
    p_job_id                            IN HR.EMPLOYEES.JOB_ID%TYPE,
    p_salary                            IN HR.EMPLOYEES.SALARY%TYPE,
    p_commission_pct                    IN HR.EMPLOYEES.COMMISSION_PCT%TYPE,
    p_manager_id                        IN HR.EMPLOYEES.MANAGER_ID%TYPE,
    p_department_id                     IN HR.EMPLOYEES.DEPARTMENT_ID%TYPE) AS
    gc_proc  CONSTANT VARCHAR2(100) := 'HR.PRC_EMPLOYEES_VAL';
BEGIN

    -- =========================================================================
    -- STRUCTURED VALIDATIONS  (Path A — Template Engine, deterministic)
    -- =========================================================================
    -- Rule #1: CHK_SALARY_POSITIVE [STRUCTURED]
    -- Salary must be positive
    IF NOT (p_salary > 0) THEN
        RAISE_APPLICATION_ERROR(-20001,
            'Salary must be positive');
    END IF;


    -- =========================================================================
    -- CUSTOM / LLM VALIDATIONS  (Path B slot — substituted by generate_hybrid)
    -- =========================================================================
    -- If generation_method = TEMPLATE, this block is empty.
    -- If generation_method = HYBRID, LLM-generated and validated fragments
    -- are inserted here. Each is tagged [LLM-GENERATED] and requires human review.
    -- =========================================================================
    -- Rule #2: CHK_SALARY_JOB_MAX [LLM-GENERATED]
    -- Source: salary cannot exceed the maximum for the employee's job
    IF p_salary > (SELECT max_salary FROM jobs WHERE job_id = p_job_id) THEN
        RAISE_APPLICATION_ERROR(-20001, 'Salary exceeds max salary for job');
    END IF;


    -- =========================================================================
    -- END OF VALIDATIONS
    -- =========================================================================

EXCEPTION
    WHEN OTHERS THEN
        -- Surface the error with context — never swallow silently.
        RAISE_APPLICATION_ERROR(-20099,
            gc_proc || ': unexpected validation error — ' || SQLERRM);
END PRC_EMPLOYEES_VAL;
/

-- End of generated validation procedure
