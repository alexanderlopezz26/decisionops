# DecisionOps

DecisionOps is a local operations tool for importing synthetic cases, inspecting invalid rows, ranking the backlog and comparing capacity allocation policies. A coordinator can review both policies, inspect individual scores, publish a day to an operational queue, and track execution against the original plan.

## Run locally

Use Python 3.15 with the latest security patch and a local PostgreSQL server. The verified Windows setup uses Python 3.15.2, Django 6.1.3 and PostgreSQL 18.6. For a fresh checkout, create a local PostgreSQL role named `decisionops` and a database of the same name owned by that role. Give the local role `CREATEDB` if it will run pytest. Adjust the connection variables below for your own instance.

If you are upgrading an existing checkout, move the old `.venv` aside before creating the new one. In VS Code, select `.venv\Scripts\python.exe` after rebuilding it.

```powershell
py -3.15 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:PGHOST = '127.0.0.1'
$env:PGPORT = '5432'
$env:PGDATABASE = 'decisionops'
$env:PGUSER = 'decisionops'
$env:PGPASSWORD = Read-Host 'Local database password' -MaskInput
$env:DJANGO_SECRET_KEY = [Convert]::ToHexString([System.Security.Cryptography.RandomNumberGenerator]::GetBytes(32))
$env:DJANGO_DEBUG = '1'
& .\.venv\Scripts\python.exe manage.py migrate
& .\.venv\Scripts\python.exe manage.py createsuperuser
& .\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

In the original Windows workspace, use `55432` and load the existing local password with `$env:PGPASSWORD = Get-Content -Raw .env.pgpassword`. If that dedicated PostgreSQL instance was stopped, start it from the project root with `& 'C:/Program Files/PostgreSQL/18/bin/pg_ctl.exe' start -D .pgdata -l .pgdata/server.log -w`. Use a recognized interpreter path in the venv command if the Windows aliases are unavailable.

## Demo

In a second terminal, generate a fixture. The output command protects existing files from being overwritten.

```powershell
& .\.venv\Scripts\python.exe manage.py generate_cases data/demo-cases.csv --seed 7
Add-Content -LiteralPath data/demo-cases.csv -Value 'invalid,review,2026-01-01T09:00:00Z,2026-01-03T09:00:00Z,bad,30,open'
```

1. Sign in at `http://127.0.0.1:8000/`, then upload the file under **Imports**. Show the 1,000 accepted rows and the `invalid_impact` rejection. Submit the same file again and verify the batch ID is reused.
2. Open **Backlog**, filter by `open`, and navigate to the next page.
3. Open **Simulations**. Set the reference to `2026-01-15 09:00` UTC, daily capacity to `480` minutes and horizon to `10` days. Use a backlog containing only the seed-7 normal scenario to reproduce the sample metrics below.
4. Compare volume, SLA and impact, switch rankings, expand a weighted score and download the work queue for the selected policy.
5. Choose a simulation day and select **Publish**. Take a case, log its actual minutes and complete it. Alternatively, return a case to make it available to another operator or defer it with a reason. **Work queues** shows history, completion, SLA outcomes and planned versus actual minutes for completed cases. Use the backlog's **Closed** filter to verify the completion.

Publishing reserves only open, unreserved cases on the selected day. The same simulation day can be published once and keeps its chosen policy. Deferring frees the case for a new plan. Completing closes it for future simulations. The original comparison remains available for analysis. Actual SLA uses the recorded completion time and the deadline saved in the published plan. The daily capacity governs planning. Logged effort reflects operational work and can exceed the estimate.

The CSV header is `external_id,category,created_at,due_at,impact,estimated_effort_minutes,status`. Use UTF-8, timezone-aware ISO timestamps, impact from 0 to 100, positive integer effort and status `open` or `closed`. A batch is limited to 2 MiB and 10,000 rows.

## API

The session-authenticated JSON API uses Django's CSRF checks on requests that modify data. Use `multipart/form-data` with field `file` for imports. For simulations, send JSON with `as_of`, `capacity` and `days`. List responses use pages of 25 items.

| Method | Endpoint | Use |
| --- | --- | --- |
| GET | `/api/v1/cases/` and `/api/v1/cases/{id}/` | Backlog and details. List filters include `status`, `category` and `due_before` (inclusive UTC date). |
| GET, POST | `/api/v1/imports/` | Import history and submission. A repeated file returns the existing batch. |
| GET | `/api/v1/imports/{id}/` | Batch counts and paginated rejection details. |
| GET, POST | `/api/v1/simulations/` | Comparison history and creation. |
| GET | `/api/v1/simulations/{id}/` | Scenario, policy versions, daily minutes and metrics. |
| GET | `/api/v1/simulations/{id}/results/` and `/api/v1/simulations/{id}/export/` | Rankings and scheduled CSV. Select `?policy=fifo` or `?policy=weighted`. |

## Tests and evaluation

```powershell
& .\.venv\Scripts\python.exe manage.py check
& .\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
& .\.venv\Scripts\python.exe -m pytest --cov=operations --cov-fail-under=80
& .\.venv\Scripts\python.exe manage.py evaluate_policies
```

The evaluation uses seeds 7, 42 and 103 across normal, near-SLA and long-case distributions. Each pair shares the same 1,000 cases, reference time and 480-minute daily budget over 10 days. The command emits all 18 runs as CSV, including allocation, SLA, impact, delay, waiting time and engine timing. The benchmark evaluates an existing backlog with no arrivals during the horizon.

| Normal scenario, seed 7 | FIFO | Weighted |
| --- | ---: | ---: |
| Cases processed | 77 | 97 |
| Completed within SLA | 37.66% | 4.12% |
| Impact processed | 3,973 | 7,652 |
| Capacity used | 99.52% | 99.21% |
| P95 wait (minutes) | 41,383 | 37,365 |

In all nine pairs, weighted scoring processed more cases and impact and had a lower SLA completion rate. In the long-case scenarios it also left 3 to 6 more eligible long cases pending. The urgency component gives due and overdue cases the same maximum contribution. This reduces discrimination between cases that could still meet their SLA and those that have already missed it.

On the development Windows machine, an AMD64 host, the engine took 3.8–4.9 ms per FIFO run and 6.7–9.1 ms per weighted run in one evaluation sample. One local Chromium run measured 2.14 s from upload to the batch detail page and 0.41 s from submission to the saved comparison page. These include browser navigation and local database work. They are measurements from one environment with synthetic data.

## Scope and licenses

This deployment is for local use. A signed-in operator can see all records in the single workspace. The simulator assumes one capacity pool and no case preemption. Source data is generated locally. Django and pytest-django use BSD-3-Clause, psycopg uses LGPL-3.0-only, and pytest and pytest-cov use MIT. The DecisionOps source is private.

## Portfolio highlights

- Built transactional CSV ingestion in Django and PostgreSQL with traceable row rejection and idempotent retries. Verified a batch of 1,000 synthetic cases and concurrent imports with overlapping IDs.
- Implemented versioned FIFO and weighted ranking with per-case explanations and immutable comparison snapshots. Measured volume, SLA and long-case deferral across nine paired synthetic scenarios.
- Delivered a session-authenticated API and operator interface from file upload to spreadsheet-safe work queue. Verified the browser workflow and 17 PostgreSQL-backed and unit tests.

See [architecture](ARCHITECTURE.md), [the project plan](PROJECT_PLAN.md) and [current status](TASKS.md).
