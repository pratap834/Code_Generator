-- ============================================================
-- Scripted APEX Web Credential creation.
-- Run this from SQL Workshop > SQL Commands within your APEX workspace
-- (must run in an APEX session context, not plain SQL*Plus).
--
-- This does the same thing as manually going to
-- Workspace Utilities > Web Credentials > Create — scripted here so it's
-- repeatable and can be re-run when you rotate the API key.
-- ============================================================

BEGIN
    -- If a credential with this static ID already exists, drop it first
    -- so this script is safely re-runnable when rotating keys.
    BEGIN
        apex_credential.remove_credential(p_static_id => 'plsql-gen-dev-key-2026');
    EXCEPTION
        WHEN OTHERS THEN NULL;  -- didn't exist yet, that's fine
    END;

    apex_credential.create_credential(
        p_static_id            => 'plsql-gen-dev-key-2026',
        p_name                 => 'plsql-gen-dev-key-2026',
        p_authentication_type  => apex_credential.c_authentication_http_header,
        p_credential_attr01    => 'plsql-gen-dev-key-2026',           -- header name
        p_credential_attr02    => 'plsql-gen-dev-key-2026'  -- header value = your GENERATOR_API_KEY from .env
    );
    COMMIT;
END;
/

-- Verify it was created (this does NOT expose the secret value):
SELECT static_id, credential_name, authentication_type
FROM   apex_credentials
WHERE  static_id = 'plsql-gen-dev-key-2026';

-- To rotate the key later: update your API's GENERATOR_API_KEY env var,
-- restart the API, then re-run this whole script with the new value in
-- p_credential_attr02. The static_id stays the same, so no PL/SQL calling
-- code needs to change.
