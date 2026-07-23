-- =============================================================================
-- GENERATED VALIDATION PROCEDURE: PRC_RESERVATIONS_VAL
-- Table      : HR.RESERVATIONS
-- Department : HR
-- Generated  : 2026-07-22 10:39:17 UTC
-- Method     : HYBRID
-- Rules      : #1 CHK_GUEST_COUNT_POSITIVE, #2 CHK_END_AFTER_START
-- =============================================================================
-- IMPORTANT (LLM-generated sections):
--   Sections tagged [LLM-GENERATED] have passed syntax validation but
--   REQUIRE human review for business-logic correctness.
--   "Compiled without error" != "logically correct".
-- =============================================================================

CREATE OR REPLACE PROCEDURE HR.PRC_RESERVATIONS_VAL (
    p_action  IN VARCHAR2  -- 'INSERT' | 'UPDATE',
    p_customer_name                     IN HR.RESERVATIONS.CUSTOMER_NAME%TYPE,
    p_customer_phone                    IN HR.RESERVATIONS.CUSTOMER_PHONE%TYPE,
    p_table_number                      IN HR.RESERVATIONS.TABLE_NUMBER%TYPE,
    p_reservation_date                  IN HR.RESERVATIONS.RESERVATION_DATE%TYPE,
    p_start_time                        IN HR.RESERVATIONS.START_TIME%TYPE,
    p_end_time                          IN HR.RESERVATIONS.END_TIME%TYPE,
    p_guest_count                       IN HR.RESERVATIONS.GUEST_COUNT%TYPE,
    p_special_request                   IN HR.RESERVATIONS.SPECIAL_REQUEST%TYPE,
    p_status                            IN HR.RESERVATIONS.STATUS%TYPE) AS
    gc_proc  CONSTANT VARCHAR2(100) := 'HR.PRC_RESERVATIONS_VAL';
BEGIN

    -- =========================================================================
    -- STRUCTURED VALIDATIONS  (Path A — Template Engine, deterministic)
    -- =========================================================================
    -- Rule #1: CHK_GUEST_COUNT_POSITIVE [STRUCTURED]
    -- Guest count must be at least 1
    IF NOT (p_guest_count >= 1) THEN
        RAISE_APPLICATION_ERROR(-20001,
            'Guest count must be at least 1');
    END IF;

    -- Rule #2: CHK_END_AFTER_START [STRUCTURED]
    -- End time must be after start time
    IF NOT (p_end_time > p_start_time) THEN
        RAISE_APPLICATION_ERROR(-20001,
            'End time must be after start time');
    END IF;


    -- =========================================================================
    -- CUSTOM / LLM VALIDATIONS  (Path B slot — substituted by generate_hybrid)
    -- =========================================================================
    -- If generation_method = TEMPLATE, this block is empty.
    -- If generation_method = HYBRID, LLM-generated and validated fragments
    -- are inserted here. Each is tagged [LLM-GENERATED] and requires human review.
    -- =========================================================================
    -- Rule #3: CHK_STATUS_ALLOWED_VALUES [LLM-GENERATED]
    -- Source: status should only be one of BOOKED, SEATED, COMPLETED, or CANCELLED
    IF p_status NOT IN ('BOOKED', 'SEATED', 'COMPLETED', 'CANCELLED') THEN
  RAISE_APPLICATION_ERROR(-20001, 'Reservation status is invalid');
END IF;


    -- =========================================================================
    -- END OF VALIDATIONS
    -- =========================================================================

EXCEPTION
    WHEN OTHERS THEN
        -- Surface the error with context — never swallow silently.
        RAISE_APPLICATION_ERROR(-20099,
            gc_proc || ': unexpected validation error — ' || SQLERRM);
END PRC_RESERVATIONS_VAL;
/

-- End of generated validation procedure
