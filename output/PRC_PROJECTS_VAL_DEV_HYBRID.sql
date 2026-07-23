-- =============================================================================
-- GENERATED VALIDATION PROCEDURE: PRC_PROJECTS_VAL
-- Table      : DEV.PROJECTS
-- Department : DEV
-- Generated  : 2026-07-22 10:27:42 UTC
-- Method     : HYBRID
-- Rules      : #1 CHK_STATUS_VALID, #2 CHK_BUDGET_HOURS_POSITIVE
-- =============================================================================
-- IMPORTANT (LLM-generated sections):
--   Sections tagged [LLM-GENERATED] have passed syntax validation but
--   REQUIRE human review for business-logic correctness.
--   "Compiled without error" != "logically correct".
-- =============================================================================

CREATE OR REPLACE PROCEDURE DEV.PRC_PROJECTS_VAL (
    p_action  IN VARCHAR2  -- 'INSERT' | 'UPDATE',
    p_project_name                      IN DEV.PROJECTS.PROJECT_NAME%TYPE,
    p_repo_url                          IN DEV.PROJECTS.REPO_URL%TYPE,
    p_tech_stack                        IN DEV.PROJECTS.TECH_STACK%TYPE,
    p_status                            IN DEV.PROJECTS.STATUS%TYPE,
    p_start_date                        IN DEV.PROJECTS.START_DATE%TYPE,
    p_target_release_date               IN DEV.PROJECTS.TARGET_RELEASE_DATE%TYPE,
    p_lead_developer_id                 IN DEV.PROJECTS.LEAD_DEVELOPER_ID%TYPE,
    p_priority                          IN DEV.PROJECTS.PRIORITY%TYPE,
    p_budget_hours                      IN DEV.PROJECTS.BUDGET_HOURS%TYPE) AS
    gc_proc  CONSTANT VARCHAR2(100) := 'DEV.PRC_PROJECTS_VAL';
BEGIN

    -- =========================================================================
    -- STRUCTURED VALIDATIONS  (Path A — Template Engine, deterministic)
    -- =========================================================================
    -- Rule #1: CHK_STATUS_VALID [STRUCTURED]
    -- Status must be one of the allowed project states
    IF NOT (p_status IN ('PLANNED','IN_PROGRESS','TESTING','RELEASED','ON_HOLD','CANCELLED')) THEN
        RAISE_APPLICATION_ERROR(-20001,
            'Status must be one of PLANNED, IN_PROGRESS, TESTING, RELEASED, ON_HOLD, CANCELLED');
    END IF;

    -- Rule #2: CHK_BUDGET_HOURS_POSITIVE [STRUCTURED]
    -- Budget hours must be positive when specified
    IF NOT (p_budget_hours IS NULL OR p_budget_hours > 0) THEN
        RAISE_APPLICATION_ERROR(-20001,
            'Budget hours must be greater than zero if provided');
    END IF;


    -- =========================================================================
    -- CUSTOM / LLM VALIDATIONS  (Path B slot — substituted by generate_hybrid)
    -- =========================================================================
    -- If generation_method = TEMPLATE, this block is empty.
    -- If generation_method = HYBRID, LLM-generated and validated fragments
    -- are inserted here. Each is tagged [LLM-GENERATED] and requires human review.
    -- =========================================================================
    -- Rule #3: CHK_TARGET_DATE_AFTER_START [LLM-GENERATED]
    -- Source: target release date, if provided, must be on or after the project's start date
    IF p_target_release_date IS NOT NULL AND p_target_release_date < p_start_date THEN
  RAISE_APPLICATION_ERROR(-20001, 'Target release date cannot be before the project start date');
END IF;

    -- Rule #4: CHK_LEAD_DEVELOPER_ASSIGNED_FOR_ACTIVE [LLM-GENERATED]
    -- Source: a lead developer must be assigned whenever the project status is IN_PROGRESS or TESTING
    IF (p_status IN ('IN_PROGRESS', 'TESTING') AND p_lead_developer_id IS NULL) THEN
  RAISE_APPLICATION_ERROR(-20001, 'Active projects must have a lead developer assigned');
END IF;


    -- =========================================================================
    -- END OF VALIDATIONS
    -- =========================================================================

EXCEPTION
    WHEN OTHERS THEN
        -- Surface the error with context — never swallow silently.
        RAISE_APPLICATION_ERROR(-20099,
            gc_proc || ': unexpected validation error — ' || SQLERRM);
END PRC_PROJECTS_VAL;
/

-- End of generated validation procedure
