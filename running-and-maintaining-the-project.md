# Running & Maintaining the PL/SQL Code Generator — Command Reference

Everything below assumes your terminal is at the project root (`Sample_VSCODE/` — the folder containing `main.py`, `.env`, `requirements.txt`). Windows PowerShell commands are shown first where they differ from macOS/Linux; a Linux/Mac equivalent follows in parentheses where needed.

---

## 1. First-time setup (run once)

```powershell
# Create a virtual environment
python -m venv .venv

# Activate it
.venv\Scripts\Activate.ps1                 # Windows PowerShell
# source .venv/bin/activate                # macOS/Linux

# Install all dependencies
pip install -r requirements.txt
```

If `python-oracledb` fails to install (some environments need a C build tool), install everything else first, then retry it alone:
```powershell
pip install -r requirements.txt --no-deps
pip install python-oracledb
```

**Configure `.env`** (edit the file, don't run this as a command) — make sure these are set:
```
GROQ_API_KEY=your_real_groq_key
GENERATOR_API_KEY=pick_a_strong_random_string
ORACLE_DSN=localhost:1521/XEPDB1
ORACLE_USER=hr
ORACLE_PASSWORD=your_real_password
ORACLE_TARGET_SCHEMA=HR
```
Delete any stray malformed lines (like a leftover `groq API=...` without underscores) — they're redundant once `GROQ_API_KEY` is set correctly and just trigger a harmless parser warning on every startup.

---

## 2. Starting the project (every session)

```powershell
# 1. Activate the venv
.venv\Scripts\Activate.ps1                 # Windows
# source .venv/bin/activate                # macOS/Linux

# 2. Confirm dependencies are current (only needed after pulling changes)
pip install -r requirements.txt
```

The SQLite control store (`generator_control.db`) and the `output/` folder are created automatically the first time you run any command — no separate "start the database" step needed unless you're using Oracle as the control store (`CONTROL_DB_TYPE=oracle` in `.env`), in which case run `sql/control_tables_ddl.sql` once via SQL Workshop or `sqlplus` first.

---

## 3. Running the CLI (generation without the API)

```powershell
# Generate from an existing JSON input file (no Oracle needed)
python main.py generate-offline --input examples/offline_employees.json

# Interactive wizard (prompts for everything, can save output as a new JSON file)
python main.py wizard

# DB-backed generation (needs real Oracle connection in .env)
python main.py generate-hybrid --table EMPLOYEES --dept HR

# Template-only generation (no LLM/business rules, just CRUD/trigger structure)
python main.py generate-template --table EMPLOYEES --dept HR

# View recent generation log entries
python main.py show-logs --limit 10
```

Generated `.sql` files land in `output/`.

---

## 4. Running the API server

```powershell
# Development (auto-reloads when you edit code — use this while building)
uvicorn generator.api.app:app --reload --host 0.0.0.0 --port 8000

# Production-style (no reload, handles more concurrent requests)
uvicorn generator.api.app:app --host 0.0.0.0 --port 8000 --workers 2
```

Leave this running in its own terminal window/tab. Swagger UI for manual testing: **http://localhost:8000/docs**

### Quick health/smoke test in a second terminal
```powershell
curl http://localhost:8000/api/v1/health

curl -X POST http://localhost:8000/api/v1/generate/offline `
     -H "Content-Type: application/json" `
     -H "X-API-Key: your_generator_api_key" `
     --data-binary "@examples/offline_employees.json"
```
(macOS/Linux: replace the trailing backtick line-continuations with `\`)

### Stopping the server
Press `Ctrl+C` in the terminal running uvicorn. If it's backgrounded/detached and you need to force-stop it:
```powershell
# Windows: find the process on port 8000, then kill it
netstat -ano | findstr :8000
taskkill /PID <the_pid_from_above> /F
```
```bash
# macOS/Linux
lsof -i :8000
kill -9 <the_pid_from_above>
```

---

## 5. Exposing the API to Oracle APEX (if APEX is remote/cloud)

```powershell
# In a separate terminal, with the API already running on port 8000:
ngrok http 8000
```
Copy the `https://xxxxx.ngrok-free.app` URL it prints, then update it in Oracle:
```sql
UPDATE generator_api_config
SET config_value = 'https://xxxxx.ngrok-free.app'
WHERE config_key = 'API_BASE_URL';
COMMIT;
```
Re-run `sql/apex_setup/01_network_acl.sql` with the new hostname if it changed since your last ngrok session (free tier gives you a new URL every restart).

---

## 6. One-time Oracle/APEX-side setup

Run these once, in this order, from SQL Workshop → SQL Commands (steps marked ★ specifically need an APEX session, not plain SQL*Plus):

```sql
-- as your app schema
@sql/control_tables_ddl.sql                      -- only if CONTROL_DB_TYPE=oracle
@sql/apex_setup/00_config_table.sql

-- as a DBA user
@sql/apex_setup/01_network_acl.sql

-- ★ as an APEX workspace session
@sql/apex_setup/02_web_credential.sql

-- as your app schema
@sql/apex_setup/pkg_generator_api_client.pks
@sql/apex_setup/pkg_generator_api_client.pkb

-- ★ as an APEX workspace session
@sql/apex_setup/03_test_connection.sql
```

---

## 7. Maintenance commands

```powershell
# Clear stale bytecode cache after pulling code changes (safety measure)
Get-ChildItem -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force   # Windows
# find . -type d -name "__pycache__" -exec rm -rf {} +                                  # macOS/Linux

# Update dependencies to latest allowed versions
pip install -r requirements.txt --upgrade

# Freeze current exact versions (do this after confirming everything works,
# to lock in a known-good state)
pip freeze > requirements.lock.txt

# Back up the control-store database before any risky change
Copy-Item generator_control.db generator_control.db.bak            # Windows
# cp generator_control.db generator_control.db.bak                 # macOS/Linux

# Inspect recent LLM calls (prompt/response/validation result per attempt)
Get-Content output/llm_audit.jsonl -Tail 20                        # Windows
# tail -n 20 output/llm_audit.jsonl                                 # macOS/Linux

# Inspect recent API access log (request_id, endpoint, status, timing)
Get-Content output/api_access.log -Tail 20                         # Windows
# tail -n 20 output/api_access.log                                  # macOS/Linux

# Reset the control store from scratch (drops and recreates all tables —
# only if CONTROL_DB_TYPE=oracle; SQLite just delete the file instead)
@sql/control_tables_drop.sql
@sql/control_tables_ddl.sql
```
```powershell
# SQLite reset equivalent — just delete the file, it's auto-recreated on next run
Remove-Item generator_control.db                                    # Windows
# rm generator_control.db                                            # macOS/Linux
```

---

## 8. Quick daily checklist

```powershell
.venv\Scripts\Activate.ps1
uvicorn generator.api.app:app --reload --host 0.0.0.0 --port 8000
# (in a second terminal, if APEX needs to reach it remotely)
ngrok http 8000
```
That's the full loop for active development — CLI commands (`generate-offline`, `wizard`, etc.) can run in a third terminal at any time without needing the API server up, since they call the same underlying `generation_service` directly.
