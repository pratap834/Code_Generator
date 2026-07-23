# Oracle APEX Integration Guide
## PL/SQL Code Generator REST API

This guide explains how to call the Code Generator REST API from Oracle APEX.

---

## 1. Deployment Decision — CRITICAL: APEX Cannot Reach `localhost`

> **[!CAUTION]**
> If your Oracle DB or APEX workspace runs on Oracle Cloud (Autonomous Database,
> APEX on Oracle Cloud, or any remote Oracle instance), it **cannot reach
> `http://localhost:8000`** — that address resolves to the DB server itself, not
> your development machine.

You must expose the API on a routable address before end-to-end testing works.

### Option A — ngrok (recommended for development)
```powershell
# Install ngrok: https://ngrok.com/download
# Then in a separate terminal:
ngrok http 8000
# ngrok will print a URL like: https://abc123.ngrok-free.app
# Use that URL in all ACL and APEX examples below
```

### Option B — Cloud deployment (production)
Deploy the API on any cloud host:
- Azure App Service / AWS EC2 / GCP Cloud Run
- The server command: `uvicorn generator.api.app:app --host 0.0.0.0 --port 8000`
- Set `GENERATOR_API_KEY` and `GROQ_API_KEY` as environment variables on the host

**Throughout this document, replace `https://YOUR-API-HOST` with your actual URL.**

---

## 2. Oracle Network ACL Setup

Oracle DB requires explicit permission before it can make outbound HTTP calls.
Run these statements as a DBA (or APEX administrator with ACL privileges):

```sql
-- Grant APEX_PUBLIC_USER (or your APEX schema) permission to reach the API host.
-- Replace 'YOUR-API-HOST.example.com' with your actual hostname.
-- For ngrok: use the hostname from the ngrok URL (e.g. abc123.ngrok-free.app)

BEGIN
    DBMS_NETWORK_ACL_ADMIN.APPEND_HOST_ACE(
        host        => 'YOUR-API-HOST.example.com',
        lower_port  => 443,   -- HTTPS
        upper_port  => 443,
        ace         => xs$ace_type(
            privilege_list => xs$name_list('connect','resolve'),
            principal_name => 'APEX_PUBLIC_USER',
            principal_type => xs_acl.ptype_db
        )
    );
    COMMIT;
END;
/

-- Also grant to your APEX parsing schema if different from APEX_PUBLIC_USER:
BEGIN
    DBMS_NETWORK_ACL_ADMIN.APPEND_HOST_ACE(
        host        => 'YOUR-API-HOST.example.com',
        lower_port  => 443,
        upper_port  => 443,
        ace         => xs$ace_type(
            privilege_list => xs$name_list('connect','resolve'),
            principal_name => 'YOUR_APEX_SCHEMA',  -- e.g. 'WKSP_MYWORKSPACE'
            principal_type => xs_acl.ptype_db
        )
    );
    COMMIT;
END;
/

-- Verify the ACL is in place:
SELECT host, lower_port, upper_port, principal, privilege
FROM   dba_network_acl_privileges
WHERE  host = 'YOUR-API-HOST.example.com';
```

> **For ngrok**: The hostname changes every session on the free tier. Either
> upgrade to a paid static domain or re-run the ACL grant each session.
> For production, use a stable domain and set the ACL once.

---

## 3. APEX Web Credential Setup

Store the API key as an APEX Web Credential (never hardcode it in PL/SQL):

1. Navigate to **APEX Builder → Workspace Utilities → Web Credentials**
2. Click **Create**
3. Fill in:
   - **Name**: `PLSQL_GENERATOR_API_KEY`
   - **Authentication Type**: `HTTP Header`
   - **Credential Name (Header)**: `X-API-Key`
   - **Credential Secret (Value)**: `plsql-gen-dev-key-2026` (your `GENERATOR_API_KEY` value)
4. Save

---

## 4. APEX Page Setup for Code Generation

### 4.1 Page Items You Need

| Item Name | Type | Purpose |
|---|---|---|
| `P10_TABLE_NAME` | Text Field | Table to generate for |
| `P10_DEPT_CODE` | Select List | Department (HR/FINANCE/SALES) |
| `P10_STATUS` | Display Only | Generation status |
| `P10_OBJECT_NAME` | Display Only | Generated object name |
| `P10_LOG_ID` | Hidden | Stores log_id for download |
| `P10_GENERATION_TIME` | Display Only | Time taken (ms) |
| `P10_REQUEST_ID` | Hidden | For error correlation |
| `P10_ERROR_MSG` | Display Only | Error detail if failed |

### 4.2 CLOB Handling Decision (Approach 3 — Download Endpoint)

Generated SQL packages for wide tables can exceed the ~32KB limit of a
VARCHAR2-backed APEX page item. This integration uses **Approach 3**:

- The JSON response carries **only metadata** (`log_id`, `status`, `object_name`, etc.)
- The actual SQL is fetched via `GET /api/v1/logs/{log_id}/download`
- An **APEX Code Editor region** (CLOB-backed, supports syntax highlighting)
  is sourced from a PL/SQL function that calls the download endpoint
- A **Download** button links directly to the download URL

This avoids the 32K limit entirely.

### 4.3 Code Editor Region (to display generated SQL)

Add an **APEX Code Editor** region with:
- **Source Type**: PL/SQL Function Body Returning CLOB
- **PL/SQL Function Body**:

```plsql
DECLARE
    l_log_id     NUMBER  := TO_NUMBER(NVL(:P10_LOG_ID, '0'));
    l_response   CLOB;
    l_request    apex_web_service.param_t;
BEGIN
    IF l_log_id = 0 THEN
        RETURN '-- No SQL generated yet. Run generation first.';
    END IF;

    apex_web_service.g_request_headers(1).name  := 'X-API-Key';
    apex_web_service.g_request_headers(1).value :=
        apex_credential.get_credential_attribute(
            p_credential_static_id => 'PLSQL_GENERATOR_API_KEY',
            p_attribute_name       => 'credential_secret'
        );

    l_response := apex_web_service.make_rest_request(
        p_url              => 'https://YOUR-API-HOST/api/v1/logs/' || l_log_id || '/download',
        p_http_method      => 'GET',
        p_wallet_path      => NULL,
        p_transfer_timeout => 30
    );

    IF apex_web_service.g_status_code = 200 THEN
        RETURN l_response;
    ELSE
        RETURN '-- Error fetching SQL: HTTP ' || apex_web_service.g_status_code;
    END IF;
END;
```

- **Language**: SQL (set to PL/SQL block mode in Code Editor settings)

---

## 5. PL/SQL Process: Generate Hybrid SQL

Add a **PL/SQL Process** on the page (triggered by a Generate button):

```plsql
DECLARE
    -- ── Request construction ──────────────────────────────────────────────────
    l_url          VARCHAR2(500);
    l_body         CLOB;
    l_response     CLOB;
    l_status_code  NUMBER;

    -- ── Response fields ────────────────────────────────────────────────────────
    l_request_id   VARCHAR2(100);
    l_status       VARCHAR2(20);
    l_log_id       NUMBER;
    l_object_name  VARCHAR2(200);
    l_time_ms      NUMBER;
    l_error        VARCHAR2(500);
    l_detail       VARCHAR2(4000);

BEGIN
    -- Set the API key from the APEX Web Credential (never hardcoded)
    apex_web_service.g_request_headers(1).name  := 'X-API-Key';
    apex_web_service.g_request_headers(1).value :=
        apex_credential.get_credential_attribute(
            p_credential_static_id => 'PLSQL_GENERATOR_API_KEY',
            p_attribute_name       => 'credential_secret'
        );
    apex_web_service.g_request_headers(2).name  := 'Content-Type';
    apex_web_service.g_request_headers(2).value := 'application/json';

    -- Build the request body for POST /api/v1/generate/hybrid
    l_url  := 'https://YOUR-API-HOST/api/v1/generate/hybrid';
    l_body := apex_json.stringify(apex_json.object(
        'table_name', :P10_TABLE_NAME,
        'dept_code',  :P10_DEPT_CODE,
        'schema_name', NVL(:P10_SCHEMA_NAME, NULL)
    ));

    -- Make the REST call.
    -- p_transfer_timeout = 110 seconds — deliberately above the server-side
    -- 90-second generation timeout so APEX doesn't give up before the API does.
    l_response := apex_web_service.make_rest_request(
        p_url              => l_url,
        p_http_method      => 'POST',
        p_body             => l_body,
        p_wallet_path      => NULL,
        p_transfer_timeout => 110
    );

    l_status_code := apex_web_service.g_status_code;

    -- ── Parse the response ─────────────────────────────────────────────────────
    apex_json.parse(l_response);

    -- Every response (success AND error) includes request_id for correlation.
    l_request_id := apex_json.get_varchar2(p_path => 'request_id');
    :P10_REQUEST_ID := l_request_id;

    IF l_status_code = 200 THEN
        -- ── Success ──────────────────────────────────────────────────────────
        l_status      := apex_json.get_varchar2(p_path => 'status');
        l_log_id      := apex_json.get_number (p_path => 'log_id');
        l_object_name := apex_json.get_varchar2(p_path => 'object_name');
        l_time_ms     := apex_json.get_number (p_path => 'generation_time_ms');

        :P10_STATUS          := l_status;
        :P10_LOG_ID          := l_log_id;
        :P10_OBJECT_NAME     := l_object_name;
        :P10_GENERATION_TIME := l_time_ms || ' ms';
        :P10_ERROR_MSG       := NULL;

        -- Refresh the Code Editor region (it will call /logs/{log_id}/download)
        apex_application.g_print_success_message :=
            'Generated: ' || l_object_name ||
            ' | Status: ' || l_status ||
            ' | Time: ' || l_time_ms || 'ms';

    ELSE
        -- ── Error — map status codes to readable messages ─────────────────────
        l_error  := apex_json.get_varchar2(p_path => 'error');
        l_detail := apex_json.get_varchar2(p_path => 'detail');

        :P10_STATUS := 'FAILED';
        :P10_ERROR_MSG := CASE l_status_code
            WHEN 401 THEN
                'Authentication failed: API key is missing or incorrect. '
                || 'Check the PLSQL_GENERATOR_API_KEY Web Credential.'
            WHEN 422 THEN
                'Request validation failed: ' || l_detail
                || ' | Ref: ' || l_request_id
            WHEN 429 THEN
                'Rate limit exceeded: too many requests. Wait 60 seconds and retry.'
                || ' | Ref: ' || l_request_id
            WHEN 500 THEN
                'Server error: an unexpected error occurred on the API server. '
                || 'Reference ID: ' || l_request_id || ' (check server logs).'
            WHEN 503 THEN
                'Groq AI service is temporarily unavailable. '
                || 'Retry in a few minutes. | Ref: ' || l_request_id
            WHEN 504 THEN
                'Generation timed out (exceeded 90 seconds). The table may have '
                || 'too many complex freeform rules. Retry or simplify rules. '
                || '| Ref: ' || l_request_id
            ELSE
                'HTTP ' || l_status_code || ': ' || l_detail
                || ' | Ref: ' || l_request_id
        END;

        raise_application_error(-20001, :P10_ERROR_MSG);
    END IF;

EXCEPTION
    WHEN OTHERS THEN
        :P10_STATUS    := 'ERROR';
        :P10_ERROR_MSG := 'Unexpected error: ' || SQLERRM;
        RAISE;
END;
```

---

## 6. PL/SQL Process: Generate Offline (from JSON input in page item)

For cases where you want to pass full table metadata from APEX page items
(e.g. an Interactive Grid of columns + a rule-builder IG):

```plsql
DECLARE
    l_url         VARCHAR2(500);
    l_body        CLOB;
    l_response    CLOB;
    l_status_code NUMBER;
    l_log_id      NUMBER;
    l_status      VARCHAR2(20);
    l_request_id  VARCHAR2(100);
BEGIN
    apex_web_service.g_request_headers(1).name  := 'X-API-Key';
    apex_web_service.g_request_headers(1).value :=
        apex_credential.get_credential_attribute(
            p_credential_static_id => 'PLSQL_GENERATOR_API_KEY',
            p_attribute_name       => 'credential_secret'
        );
    apex_web_service.g_request_headers(2).name  := 'Content-Type';
    apex_web_service.g_request_headers(2).value := 'application/json';

    -- Build body: the JSON shape is identical to examples/offline_employees.json.
    -- P10_JSON_INPUT is a CLOB-backed page item holding the JSON.
    -- If you store the input in a CLOB page item, pass it directly:
    l_body := :P10_JSON_INPUT;

    l_url := 'https://YOUR-API-HOST/api/v1/generate/offline';

    l_response := apex_web_service.make_rest_request(
        p_url              => l_url,
        p_http_method      => 'POST',
        p_body             => l_body,
        p_wallet_path      => NULL,
        p_transfer_timeout => 110
    );

    l_status_code := apex_web_service.g_status_code;
    apex_json.parse(l_response);
    l_request_id := apex_json.get_varchar2(p_path => 'request_id');

    IF l_status_code = 200 THEN
        l_status  := apex_json.get_varchar2(p_path => 'status');
        l_log_id  := apex_json.get_number(p_path  => 'log_id');
        :P10_LOG_ID    := l_log_id;
        :P10_STATUS    := l_status;
        :P10_REQUEST_ID := l_request_id;
    ELSE
        raise_application_error(-20001,
            'Generation failed (HTTP ' || l_status_code || '): '
            || apex_json.get_varchar2(p_path => 'detail')
            || ' | Ref: ' || l_request_id
        );
    END IF;
END;
```

---

## 7. Download Button Setup

Add a **Button** with:
- **Label**: `Download .sql`
- **Action**: Redirect to URL
- **URL**: `https://YOUR-API-HOST/api/v1/logs/&P10_LOG_ID./download`
  - Note: This direct link lacks the API key header — see note below.

> **[!IMPORTANT]**
> Browser direct-link downloads cannot send custom headers. Two options:
>
> **Option 1** (simpler): Create a PL/SQL process that fetches the file and
> streams it using `htp.p()` + `owa_util.mime_header('text/plain')` with a
> hidden APEX page as a "proxy download page".
>
> **Option 2** (cleanest): Add the API key as a query parameter on the
> download endpoint (e.g. `?api_key=...`), though this exposes the key in
> browser history. Not recommended for production.
>
> **Option 3** (recommended for APEX): Create a separate APEX page with
> a Before Header PL/SQL process that fetches the CLOB and uses
> `apex_application.stop_apex_engine` + `owa_util.mime_header` + `htp.prn`
> to send the file. The `P10_LOG_ID` is passed as a URL parameter.

### Sample APEX Proxy Download Page (Page 11)
```plsql
-- Page 11 Before Header process:
DECLARE
    l_log_id   NUMBER  := TO_NUMBER(:P11_LOG_ID);
    l_response CLOB;
BEGIN
    apex_web_service.g_request_headers(1).name  := 'X-API-Key';
    apex_web_service.g_request_headers(1).value :=
        apex_credential.get_credential_attribute(
            p_credential_static_id => 'PLSQL_GENERATOR_API_KEY',
            p_attribute_name       => 'credential_secret'
        );

    l_response := apex_web_service.make_rest_request(
        p_url         => 'https://YOUR-API-HOST/api/v1/logs/' || l_log_id || '/download',
        p_http_method => 'GET',
        p_transfer_timeout => 30
    );

    IF apex_web_service.g_status_code = 200 THEN
        owa_util.mime_header('text/plain', FALSE);
        htp.p('Content-Disposition: attachment; filename="generated_' || l_log_id || '.sql"');
        owa_util.http_header_close;
        htp.prn(l_response);
        apex_application.stop_apex_engine;
    ELSE
        htp.prn('Error: HTTP ' || apex_web_service.g_status_code);
    END IF;
END;
```

Then your Download button on Page 10 redirects to:
`f?p=&APP_ID.:11:&APP_SESSION.::NO::P11_LOG_ID:&P10_LOG_ID.`

---

## 8. Error Code Reference for APEX Handlers

| HTTP Code | `error` field | What happened | APEX action |
|---|---|---|---|
| 200 | — | Success | Show result |
| 400 | `INVALID_JSON` | Malformed JSON body | Check body construction |
| 401 | `UNAUTHORIZED` | Missing/wrong API key | Check Web Credential |
| 422 | `VALIDATION_ERROR` | Schema violation | Check field values |
| 429 | `RATE_LIMITED` | Too many requests | Wait 60s, retry |
| 500 | `INTERNAL_ERROR` | Server error | Log `request_id`, check API server logs |
| 503 | `GROQ_UNAVAILABLE` | Groq AI down | Retry in minutes |
| 504 | `GENERATION_TIMEOUT` | 90s timeout hit | Retry or simplify rules |

Every response (including errors) includes `request_id` — this is the join key
to correlate: APEX error → API access log → generation log → `.sql` output file.

---

## 9. API Endpoints Quick Reference

| Method | Endpoint | Auth | Body | Returns |
|---|---|---|---|---|
| GET | `/api/v1/health` | None | — | Health status JSON |
| POST | `/api/v1/generate/offline` | X-API-Key | `OfflineGenerateRequest` JSON | `GenerationResponse` |
| POST | `/api/v1/generate/hybrid` | X-API-Key | `{"table_name","dept_code","schema_name"}` | `GenerationResponse` |
| GET | `/api/v1/logs?limit=N` | X-API-Key | — | Array of log entries |
| GET | `/api/v1/logs/{log_id}/download` | X-API-Key | — | `.sql` file download |

**Swagger UI** (for manual testing): `http://localhost:8000/docs`

---

## 10. Running the API Server

```powershell
# Navigate to project root
cd D:\Matrix\Code_generator\Sample_VSCODE

# Activate venv
.venv\Scripts\Activate.ps1

# Development (auto-reload on file changes)
uvicorn generator.api.app:app --reload --host 0.0.0.0 --port 8000

# Production (no reload, multiple workers)
uvicorn generator.api.app:app --host 0.0.0.0 --port 8000 --workers 2
```

**Environment variables** (in `.env` or OS env):

| Variable | Required | Description |
|---|---|---|
| `GROQ_API_KEY` | Yes | Your Groq API key |
| `GENERATOR_API_KEY` | Yes | API key for X-API-Key header |
| `ORACLE_DSN` | For hybrid only | Oracle DB connection string |
| `ORACLE_USER` | For hybrid only | Oracle username |
| `ORACLE_PASSWORD` | For hybrid only | Oracle password |
| `ORACLE_TARGET_SCHEMA` | For hybrid only | Schema owning tables |
| `OUTPUT_DIR` | Optional | Where `.sql` files are written |
| `SQLITE_PATH` | Optional | Control store DB path |

---

## 11. Quick curl Test

```bash
# Health check (no auth needed)
curl http://localhost:8000/api/v1/health

# Generate from existing example file
curl -X POST http://localhost:8000/api/v1/generate/offline \
     -H "Content-Type: application/json" \
     -H "X-API-Key: plsql-gen-dev-key-2026" \
     --data-binary @examples/offline_employees.json

# List recent logs
curl -H "X-API-Key: plsql-gen-dev-key-2026" \
     "http://localhost:8000/api/v1/logs?limit=5"

# Download a generated file (replace 1 with your log_id)
curl -H "X-API-Key: plsql-gen-dev-key-2026" \
     "http://localhost:8000/api/v1/logs/1/download" \
     --output generated.sql
```
