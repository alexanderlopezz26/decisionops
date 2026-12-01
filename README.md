# DecisionOps

DecisionOps helps an operations coordinator decide which cases fit into a limited workday and check how the team executed the plan. Import a CSV, review invalid rows, compare scheduling strategies, publish a day to a shared queue and record what operators actually completed. Django serves the web interface and JSON API, PostgreSQL stores the plan and its audit trail, and the scheduling engine uses Python.

**Current candidate** is `0.3.0-rc.4`. Read the [architecture](ARCHITECTURE.md), open the [offline architecture map](architecture-map.html) from a checkout, or follow the [Spanish interview guide](PORTFOLIO_GUIDE.md).

## Run locally

Use PowerShell 7, Windows x64, Python 3.15 with the latest security patch and a local PostgreSQL server. Use PostgreSQL 18.7 or a later supported security patch of the 18 series. The historical v0.2.0 database tests ran on 18.6. In a PostgreSQL administration session, create a non-superuser role named `decisionops` with a password of your choice and create a database of the same name owned by that role. Grant `CREATEDB` to a dedicated local test role if it will run pytest. Adjust the connection variables below for your own instance. See [the environment example](.env.example) for the names and defaults. [PostgreSQL 18.7 security release](https://www.postgresql.org/about/news/postgresql-187-1712-1616-1520-1425-and-19-rc-2-released-3442/)

If you are upgrading an existing checkout, move the old `.venv` aside before creating the new one. In VS Code, select `.venv\Scripts\python.exe` after rebuilding it.

```powershell
py -3.15 -m venv .venv
if ($LASTEXITCODE -ne 0) { throw 'Could not create the virtual environment.' }
& .\.venv\Scripts\python.exe -m pip --isolated install --index-url https://pypi.org/simple --only-binary=:all: --require-hashes -r requirements-windows.lock
if ($LASTEXITCODE -ne 0) { throw 'Could not install the locked dependencies.' }
$env:PGHOST = '127.0.0.1'
$env:PGPORT = '5432'
$env:PGDATABASE = 'decisionops'
$env:PGUSER = 'decisionops'
$env:PGPASSWORD = Read-Host 'Local database password' -MaskInput
$env:DJANGO_SECRET_KEY = [Convert]::ToHexString([System.Security.Cryptography.RandomNumberGenerator]::GetBytes(32))
$env:DJANGO_DEBUG = '1'
& .\.venv\Scripts\python.exe manage.py check_local_database
if ($LASTEXITCODE -ne 0) { throw 'Resolve the database check before continuing.' }
& .\.venv\Scripts\python.exe manage.py migrate
if ($LASTEXITCODE -ne 0) { throw 'Could not apply the database migrations.' }
& .\.venv\Scripts\python.exe manage.py createsuperuser
if ($LASTEXITCODE -ne 0) { throw 'Could not create the local operator account.' }
& .\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

Open `http://127.0.0.1:8000/` and sign in with the account you just created. Keep the development server on loopback. Press `Ctrl+C` to stop it and run the same `runserver` command to restart it. Reuse your private `DJANGO_SECRET_KEY` to preserve signed sessions across restarts and enter a fresh local key for a new installation.

If `py` is unavailable, use the full path to your Windows Python 3.15 executable in the venv command. `check_local_database` checks the configured loopback connection and reads the server's actual version before migrations. If the check fails, stop and resolve the reported blocker before continuing. For connection errors, check the service, database, role, password, port and local network access. For patch-level errors, follow the PostgreSQL security release instructions and rerun the check. If the test suite cannot create its database, switch to your dedicated local test role with `CREATEDB`. A missing dependency or hash mismatch calls for checking the architecture and source of the wheel. The reference lock targets Windows x64 specifically.

CPython 3.15 is the reference setup and is recommended for reproducing this checkout on Windows x64. The suite was run on 3.15.2 with the existing hash-locked environment. Django 6.1.3 sets a dependency floor of 3.12 and declares compatibility with 3.12–3.15. The psycopg binary wheel also needs a match for the Python ABI and OS. The pinned driver publishes Windows and Linux x86-64 wheels for those series. Python 3.12–3.14 and Linux remain portability candidates. A reproducible install there needs its own reviewed wheel lock. [Django compatibility](https://docs.djangoproject.com/en/6.1/releases/6.1/#python-compatibility) · [Driver release files](https://pypi.org/project/psycopg-binary/3.3.9/#files)

To install offline on a compatible Windows x64 machine, first acquire the verified wheels on a machine with public PyPI access. Run the following commands in their respective environments. Wheel files belong in a local directory outside the tracked source tree. The application uses PostgreSQL on loopback during normal use.

```powershell
# Acquire wheels from the public package index.
py -3.15 -m pip --isolated download --index-url https://pypi.org/simple --only-binary=:all: --require-hashes --dest data/wheels -r requirements-windows.lock
# Install from the local wheel directory.
& .\.venv\Scripts\python.exe -m pip --isolated install --no-index --find-links data/wheels --only-binary=:all: --require-hashes -r requirements-windows.lock
```

## Backup and restore

Use patched PostgreSQL 18 client tools that match your server (18.7 or later). Stop the app and pause other writers from the source manifest through the end of the dump so both describe the same data. Create a separate, empty `decisionops_restore` database owned by the operator role. Keep the archive and both manifests local, out of Git and in a directory with restricted access. The archive can contain password hashes. Restore only archives you trust. [PostgreSQL dump and restore documentation](https://www.postgresql.org/docs/18/backup-dump.html)

```powershell
New-Item -ItemType Directory -Force data/backups | Out-Null
$backup = 'data/backups/decisionops-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.dump'
$before = "$backup.before.json"
$after = "$backup.after.json"
$source = $env:PGDATABASE
$restore = 'decisionops_restore'
if (!$source -or $source -eq $restore) { throw 'Select a source database distinct from the empty restore database.' }
foreach ($file in $backup, $before, $after) {
    if (Test-Path -LiteralPath $file) { throw 'Choose a new backup filename.' }
}
$python = '.\.venv\Scripts\python.exe'
& $python manage.py check_local_database
if ($LASTEXITCODE -ne 0) { throw 'Resolve the database check before backing up.' }
& $python manage.py recovery_manifest > $before
if ($LASTEXITCODE -ne 0) { throw 'Could not capture the source manifest.' }
pg_dump --format=custom --file $backup
if ($LASTEXITCODE -ne 0) { throw 'Backup failed.' }
pg_restore --no-owner --single-transaction --dbname $restore $backup
if ($LASTEXITCODE -ne 0) { throw 'Restore failed.' }
try {
    $env:PGDATABASE = $restore
    & $python manage.py migrate --check
    if ($LASTEXITCODE -ne 0) { throw 'Restored schema check failed.' }
    & $python manage.py recovery_manifest > $after
    if ($LASTEXITCODE -ne 0) { throw 'Could not capture the restored manifest.' }
    if ((Get-FileHash -LiteralPath $before).Hash -ne (Get-FileHash -LiteralPath $after).Hash) {
        throw 'Restored DecisionOps data differs from the source manifest.'
    }
    'Restored DecisionOps tables match the source manifest.'
} finally {
    $env:PGDATABASE = $source
}
```

The manifest reports table names, row counts and digests for DecisionOps models, including case status, queue assignments and audit events. It excludes authentication tables, sessions and PostgreSQL sequence state. Use the restored database separately to verify sign-in, inspect a completed case and queue, and create a new synthetic case to exercise the restored sequence. Point `PGDATABASE` back to the original database before resuming normal use.

## Demo

In a second terminal, generate a fixture. The output command protects existing files from being overwritten.

```powershell
& .\.venv\Scripts\python.exe manage.py generate_cases data/demo-cases.csv --seed 7
if ($LASTEXITCODE -ne 0) { throw 'Choose a new fixture path before appending the example rejection.' }
Add-Content -LiteralPath data/demo-cases.csv -Value 'invalid,review,2026-01-01T09:00:00Z,2026-01-03T09:00:00Z,bad,30,open'
```

1. Sign in at `http://127.0.0.1:8000/`, then upload the file under **Imports**. Show the 1,000 accepted rows and the `invalid_impact` rejection. Submit the same file again and verify the batch ID is reused.
2. Open **Backlog**, filter by `open`, and navigate to the next page.
3. Open **Simulations**. Set the reference to `2026-01-15 09:00` UTC, daily capacity to `480` minutes and horizon to `10` days. Use a backlog containing only the seed-7 normal scenario to reproduce the sample metrics below.
4. Compare volume, SLA and impact, switch rankings, expand a weighted score and download the work queue for the selected policy.
5. Choose a simulation day and select **Publish**. Use **Available** to find unassigned work and **My work** to resume your in-progress cases. Take a case, log its actual minutes and complete it. Alternatively, return a case or defer it with a reason. The queue summary covers all published cases even when the list is filtered. Use the backlog's **Closed** filter to verify the completion.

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

After installing the locked dependencies, run `& ./scripts/verify.ps1 -OfflineTests` for an in-memory SQLite rehearsal. The offline run excludes three PostgreSQL concurrency variants, one for imports and two for publication and claims. Native verification of the candidate's shared-capacity races and PostgreSQL restoration remains pending. See the [multi-window benchmark and validation evidence](docs/MULTI_WINDOW_BENCHMARK.md).

Run the verification script after migrating. It runs the local database check first among the Django commands, then verifies system setup, migrations and the test suite.

```powershell
& ./scripts/verify.ps1
& .\.venv\Scripts\python.exe manage.py evaluate_policies
```

The historical FIFO/Weighted evaluation uses seeds 7, 42 and 103 across normal, near-SLA and long-case distributions. Each pair shares the same 1,000 cases, reference time and 480-minute daily budget over 10 days. The command emits all 18 runs as CSV, including allocation, SLA, impact, delay, waiting time and engine timing. The benchmark evaluates an existing backlog with no arrivals during the horizon.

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

This deployment is for local use. A signed-in operator can see all records in the single workspace. Queue views are filters within that workspace. The simulator assumes one capacity pool and no case preemption. Source data is generated locally and the interface uses system fonts. The Windows lock records package versions and hashes. Dependency redistribution remains subject to the notices shipped with the wheels. The DecisionOps source is private and has no public redistribution grant.

## Engineering takeaways

- File checksums identify exact upload retries. The unique external case ID protects the backlog when different files contain the same case.
- A frozen input snapshot makes strategies comparable. Exact first-day optima depend on which objective the coordinator chooses and on the documented minute budget.
- Publication rechecks live availability and shared capacity. Execution records actual completion and effort separately so the original plan stays available for analysis.

## First-day capacity planning

Create a simulation and open **Explore first-day capacity** from its results. Enter an alternative daily budget and choose an objective. The comparison plots impact against the number of on-time completions for FIFO, Weighted, Maximum impact and Protect deadlines. The timeline shows the selected cases in execution order.

**Maximum impact** maximizes points within the minute budget and minimizes effort on ties. It schedules selected cases in FIFO order. **Protect deadlines** maximizes the count of on-time cases, then impact, then minimizes effort. It schedules the chosen cases by earliest deadline. Deadlines are mandatory for every selected case in that objective. Both methods apply to a single capacity pool, whole cases and known durations. Individual calendars, costs and task dependencies require additional inputs.

To publish an optimized plan, review the timeline at the saved capacity and select **Publish**. To publish an alternative capacity, save a new simulation with that capacity first. Each comparison has one queue per day. If any selected case is closed, reserved, changed, or can no longer finish on time under Protect deadlines, refresh the source data and review a new simulation. FIFO and Weighted remain available through the original publication form.

All queues share the same capacity pool. Publication rejects overlapping planned intervals across comparisons, even when the cases differ. Intervals can meet at a boundary. Deferring active work releases its planned time. Completing a case preserves its interval in the published schedule. Review a different reference time if a new plan conflicts with completed work.

The queue compares simulated finish and logged completion in UTC. **Active past due** counts queued or in-progress cases whose frozen SLA has elapsed. **Logged versus planned** compares minutes only for completed cases. Operator actions and actual elapsed times can differ from the simulation.

Once two or more cases are complete, the queue also reports how many changed position and shows each case's planned and logged position. Both positions use the same completed cases from the whole queue, including when a filter or page is selected. Logged order uses completion timestamps with item ID as a deterministic tie-break. An unfinished case does not create a deviation in this comparison.

To reproduce a capacity conflict, save the following as `capacity-demo.csv` and import it into a separate demo database with an empty backlog and no published queues.

```csv
external_id,category,created_at,due_at,impact,estimated_effort_minutes,status
DEMO-A,review,2026-01-01T08:00:00Z,2026-01-02T09:45:00Z,30,30,open
DEMO-B,review,2026-01-01T08:00:00Z,2026-01-02T09:45:00Z,40,30,open
DEMO-C,review,2026-01-01T08:00:00Z,2026-01-02T09:45:00Z,95,30,open
```

Create two one-day comparisons at `2026-01-02 09:00` UTC, one with 60 minutes and one with 30. Publish FIFO from the 60-minute comparison. It reserves **DEMO-A** and **DEMO-B** from 09:00 to 10:00. Retry FIFO on the same day to get the same queue. Attempt to publish Weighted from the 30-minute comparison. **DEMO-C** is available, but its planned slot from 09:00 to 09:30 overlaps the published queue. Expect HTTP 409 and no second queue.

Run the synthetic benchmark after installing the locked environment.

```powershell
& ./.venv/Scripts/python.exe manage.py benchmark_day --settings=config.test_sqlite
```

## Preview replanning after an interruption

From a published queue, open **Preview replanning**. Set a resume time within its original daily window, then pick a strategy. The preview compares the published finish, logged completion and any proposed finish for each case. It considers only open cases deferred from that queue and excludes cases that already have another active reservation.

The preview subtracts active and completed bookings from all queues. By default it proposes work in the largest continuous free gap. **Free minutes** sums whole minutes across all gaps. A case can remain pending even when that total exceeds its effort.

To compare against the largest gap, select **Maximum impact** or **Protect deadlines** and check **Use multiple free gaps**. The exact search assigns up to eight eligible cases to up to three gaps of at least one minute. Each case must fit wholly inside one gap. Maximum impact maximizes impact and then minimizes minutes. Protect deadlines requires every proposed case to finish on time and maximizes count, then impact, then minimizes minutes. Clear the checkbox for larger queues or for FIFO and Weighted. Both previews are read-only.

Run the [multi-window benchmark](docs/MULTI_WINDOW_BENCHMARK.md) to reproduce the solver and in-process request measurements behind that limit.

For a pending case due within the published day, **No free slot before deadline** means the whole case cannot fit on time in any free gap. **No finish proposed** leaves the SLA outcome open. The check evaluates individual cases against the existing bookings.

To try it with the three-case CSV above, publish FIFO at 60 minutes, complete **DEMO-B** and defer **DEMO-A**. Open the preview and set the resume time to `2026-01-02 09:00` UTC. The first 30 minutes are available for **DEMO-A**. **DEMO-B** keeps its published interval and shows the logged finish. This example uses the current recorded progress with a fixed scenario time.
