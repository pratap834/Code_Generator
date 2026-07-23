-- ============================================================
-- Network ACL grant — allows the Oracle DB to make outbound HTTPS
-- calls to the generator API. Run once, as a DBA-privileged user
-- (NOT as your APEX parsing schema).
--
-- Replace 'YOUR-API-HOST.example.com' with your actual API hostname
-- (no https://, no path — just the hostname, e.g. abc123.ngrok-free.app).
-- ============================================================

BEGIN
    DBMS_NETWORK_ACL_ADMIN.APPEND_HOST_ACE(
        host        => 'glitzy-decent-monastery.ngrok-free.dev',
        lower_port  => 443,
        upper_port  => 443,
        ace         => xs$ace_type(
            privilege_list => xs$name_list('connect', 'resolve'),
            principal_name => 'APEX_PUBLIC_USER',
            principal_type => xs_acl.ptype_db
        )
    );
    COMMIT;
END;
/

-- Also grant to your APEX parsing schema if it differs from APEX_PUBLIC_USER
-- (this is the schema you connect PL/SQL Workshop to / your workspace's
-- parsing schema — check Workspace Utilities > Manage Workspace if unsure):
BEGIN
    DBMS_NETWORK_ACL_ADMIN.APPEND_HOST_ACE(
        host        => 'glitzy-decent-monastery.ngrok-free.dev',
        lower_port  => 443,
        upper_port  => 443,
        ace         => xs$ace_type(
            privilege_list => xs$name_list('connect', 'resolve'),
            principal_name => 'WKSP_PR4T',  -- e.g. 'WKSP_MYWORKSPACE'
            principal_type => xs_acl.ptype_db
        )
    );
    COMMIT;
END;
/

-- Verify both grants are in place:
SELECT host, lower_port, upper_port, principal, privilege
FROM   dba_network_acl_privileges
WHERE  host = 'glitzy-decent-monastery.ngrok-free.dev';

-- If you're on ngrok's free tier, the hostname changes every session —
-- re-run this script (with the new hostname) each time you restart ngrok,
-- or upgrade to a static domain to avoid this entirely.
